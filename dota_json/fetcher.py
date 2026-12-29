"""Replay resolution, downloading, and decompression utilities."""

from __future__ import annotations

import bz2
import io
import json
import os
import re
import shutil
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

try:
    import zstandard
except ImportError:  # Android / minimal pure-Python environments without C zstandard
    zstandard = None  # type: ignore[assignment]

from dota_json import __version__
from dota_json.mobile_compat import get_default_downloads_dir

OPENDOTA_API_BASE = "https://api.opendota.com/api"
DEFAULT_DOWNLOADS_DIR = get_default_downloads_dir()
_USER_AGENT = f"DotaReplayJSON/{__version__}"
_STEAM64_OFFSET = 76561197960265728
_OPENDOTA_ANONYMOUS_ACCOUNT_IDS = frozenset({0, 4294967295})
_TL_ODOTA = threading.local()

_BZIP2_MAGIC = b"BZh"
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_S2_DEMO_MAGIC = b"PBDEMS2\x00"

_MATCH_URL_RE = re.compile(
    r"(?:opendota\.com/matches|dotabuff\.com/matches|stratz\.com/matches)/(\d+)",
    re.IGNORECASE,
)


class CancelledError(Exception):
    """Raised when the user cancels a download or parse operation."""


class ReplayFetchError(Exception):
    """Raised when a replay cannot be located or downloaded."""


@dataclass(slots=True)
class ReplaySource:
    """Resolved input ready for parsing."""

    dem_path: Path
    match_id: int | None
    replay_url: str | None = None
    opendota_match: dict[str, Any] | None = None
    downloaded: bool = False


ProgressCallback = Callable[[str, float | None, str], None]
CancelCheck = Callable[[], bool]


def parse_input_target(raw_input: str) -> tuple[str, int | Path]:
    """Parse user input into either a match ID or a local file path.

    Accepts:
        - Numeric match ID (e.g. ``9111965774``)
        - OpenDota / Dotabuff / Stratz match URL
        - Path to a local ``.dem`` or ``.dem.bz2`` / ``.dem.zst`` file
    """
    text = raw_input.strip().strip('"').strip("'")
    if not text:
        raise ValueError("Введите ID матча Dota 2, ссылку на матч или путь к файлу .dem.")

    if text.isdigit():
        match_id = int(text)
        if match_id <= 0:
            raise ValueError("ID матча должен быть положительным числом.")
        return ("match_id", match_id)

    url_match = _MATCH_URL_RE.search(text)
    if url_match:
        return ("match_id", int(url_match.group(1)))

    # Handle bare URLs ending in digits
    if text.startswith(("http://", "https://")):
        parsed = urlparse(text)
        last_seg = parsed.path.rstrip("/").split("/")[-1]
        if last_seg.isdigit():
            return ("match_id", int(last_seg))
        raise ValueError(f"Не удалось извлечь ID матча из ссылки: {text}")

    path = Path(text)
    if path.exists() and path.is_file():
        return ("file", path)

    raise ValueError(
        f"Некорректный ввод: «{text}». Укажите числовой ID матча (например, 9111965774), "
        "ссылку OpenDota/Dotabuff/Stratz или существующий файл .dem."
    )


def _check_cancel(is_cancelled: CancelCheck | None) -> None:
    if is_cancelled is not None and is_cancelled():
        raise CancelledError("Операция отменена пользователем.")


def _sleep_cancellable(wait_s: float, is_cancelled: CancelCheck | None) -> None:
    """Sleep in short slices so cancellation interrupts backoff immediately."""
    if wait_s <= 0:
        _check_cancel(is_cancelled)
        return
    deadline = time.monotonic() + wait_s
    while True:
        _check_cancel(is_cancelled)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.2, remaining))


def _retry_delay_from_response(resp: requests.Response, default_wait: float) -> float:
    ra = resp.headers.get("Retry-After")
    if ra:
        try:
            return max(0.5, min(30.0, float(ra.strip())))
        except ValueError:
            pass
    return default_wait


def _request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    timeout: int = 20,
    max_retries: int = 4,
    is_cancelled: CancelCheck | None = None,
) -> requests.Response:
    """Execute an HTTP request with exponential backoff on rate limits / transient errors."""
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        _check_cancel(is_cancelled)
        try:
            resp = session.request(method, url, timeout=timeout)
            if resp.status_code in (429, 502, 503, 504):
                if attempt == max_retries - 1:
                    return resp
                wait_s = _retry_delay_from_response(resp, min(20.0, 2.0 * (2**attempt)))
                _sleep_cancellable(wait_s, is_cancelled)
                continue
            return resp
        except requests.RequestException as exc:
            last_exc = exc
            if attempt == max_retries - 1:
                raise ReplayFetchError(f"Ошибка сети при обращении к {url}: {exc}") from exc
            _sleep_cancellable(min(10.0, 1.5 * (2**attempt)), is_cancelled)
    raise ReplayFetchError(f"Не удалось выполнить запрос к {url}: {last_exc}")


def _build_valve_cdn_url(match_id: int, cluster: int, replay_salt: int) -> str:
    """Build replay CDN URL from cluster and replay_salt."""
    # China (Perfect World) clusters typically host on dota2.com.cn
    if 220 <= cluster <= 240 or cluster == 417:
        return f"http://replay{cluster}.dota2.com.cn/570/{match_id}_{replay_salt}.dem.bz2"
    return f"http://replay{cluster}.valve.net/570/{match_id}_{replay_salt}.dem.bz2"


def prune_replay_cache(cache_dir: Path, *, max_bytes: int = 2 * 1024 * 1024 * 1024) -> None:
    """Remove stale temp/part files (>1h) and evict oldest ``.dem`` files if cache exceeds ``max_bytes``."""
    if not cache_dir.exists():
        return
    now = time.time()
    dem_files: list[tuple[float, int, Path]] = []
    total = 0
    for item in cache_dir.iterdir():
        if not item.is_file():
            continue
        name = item.name.lower()
        try:
            st = item.stat()
        except OSError:
            continue
        if name.endswith((".tmp", ".part")) and (now - st.st_mtime) > 3600:
            item.unlink(missing_ok=True)
            continue
        if name.endswith(".dem"):
            total += st.st_size
            dem_files.append((st.st_mtime, st.st_size, item))
    if max_bytes > 0 and total > max_bytes:
        dem_files.sort(key=lambda r: r[0])
        for _mtime, sz, fpath in dem_files:
            if total <= max_bytes:
                break
            try:
                fpath.unlink(missing_ok=True)
                total -= sz
            except OSError:
                pass


def fetch_match_and_replay_url(
    match_id: int,
    *,
    on_progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
    poll_timeout_s: float = 90.0,
) -> tuple[str, dict[str, Any]]:
    """Fetch OpenDota match data and resolve the replay CDN URL.

    If OpenDota has not yet retrieved ``replay_url`` / ``replay_salt``, submits
    a parse request to ``POST /api/request/{match_id}`` and polls until ready.
    """
    with requests.Session() as session:
        session.headers.update({"User-Agent": _USER_AGENT})

        match_url = f"{OPENDOTA_API_BASE}/matches/{match_id}"
        if on_progress:
            on_progress("fetch_meta", None, f"Запрос метаданных матча {match_id} в OpenDota...")

        resp = _request_with_retry(session, "GET", match_url, is_cancelled=is_cancelled)
        if resp.status_code == 404:
            data: dict[str, Any] = {}
        elif resp.status_code >= 400:
            raise ReplayFetchError(
                f"OpenDota API вернул ошибку HTTP {resp.status_code} для матча {match_id}."
            )
        else:
            try:
                data = resp.json() if resp.content else {}
            except ValueError as exc:
                raise ReplayFetchError(
                    f"OpenDota API вернул некорректный JSON для матча {match_id}."
                ) from exc

        def _extract_url(payload: dict[str, Any]) -> str | None:
            url = payload.get("replay_url")
            if url:
                return str(url)
            cluster = payload.get("cluster")
            salt = payload.get("replay_salt")
            if cluster and salt:
                return _build_valve_cdn_url(match_id, int(cluster), int(salt))
            return None

        replay_url = _extract_url(data)
        if replay_url:
            return replay_url, data

        # Trigger OpenDota GC lookup/parse request
        if on_progress:
            on_progress(
                "fetch_meta",
                None,
                f"У OpenDota ещё нет ссылки на реплей {match_id}. Отправляю запрос на получение от Steam...",
            )
        req_resp = _request_with_retry(
            session,
            "POST",
            f"{OPENDOTA_API_BASE}/request/{match_id}",
            is_cancelled=is_cancelled,
        )
        if req_resp.status_code >= 400:
            raise ReplayFetchError(
                f"Не удалось получить ссылку на реплей матча {match_id} "
                f"(OpenDota /request вернул HTTP {req_resp.status_code})."
            )

        deadline = time.monotonic() + poll_timeout_s
        attempt = 0
        while time.monotonic() < deadline:
            _check_cancel(is_cancelled)
            attempt += 1
            if on_progress:
                remaining = max(0, int(deadline - time.monotonic()))
                on_progress(
                    "fetch_meta",
                    None,
                    f"Ожидание ссылки от OpenDota/Steam (попытка {attempt}, осталось ~{remaining}с)...",
                )

            _sleep_cancellable(4.0, is_cancelled)

            resp = _request_with_retry(session, "GET", match_url, is_cancelled=is_cancelled)
            if resp.status_code == 200 and resp.content:
                try:
                    data = resp.json()
                except ValueError:
                    continue
                replay_url = _extract_url(data)
                if replay_url:
                    return replay_url, data

        raise ReplayFetchError(
            f"Не удалось получить replay_url для матча {match_id}. "
            "Возможные причины: матч приватный, слишком старый (>14 дней, удалён с серверов Valve) "
            "или очередь OpenDota перегружена. Вы также можете выбрать локальный файл .dem."
        )


def decompress_archive_to_file(
    archive_path: Path,
    dest_dem_path: Path,
    *,
    on_progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> Path:
    """Decompress a ``.dem.bz2`` or ``.dem.zst`` (or raw ``.dem``) file to ``dest_dem_path``."""
    with archive_path.open("rb") as src:
        magic = src.read(8)
        src.seek(0)

        if magic == _S2_DEMO_MAGIC:
            if archive_path.resolve() != dest_dem_path.resolve():
                tmp_copy = dest_dem_path.with_name(f".{dest_dem_path.name}.{os.getpid()}.tmp")
                try:
                    with tmp_copy.open("wb") as dst:
                        shutil.copyfileobj(src, dst, length=1024 * 1024)
                    tmp_copy.replace(dest_dem_path)
                except Exception:
                    tmp_copy.unlink(missing_ok=True)
                    raise
            return dest_dem_path

        total_size = archive_path.stat().st_size
        tmp_path = dest_dem_path.with_name(f".{dest_dem_path.name}.{os.getpid()}.tmp")

        if magic.startswith(_BZIP2_MAGIC):
            if on_progress:
                on_progress("decompress", 0.0, "Распаковка архива (bzip2)...")
            decompressor = bz2.BZ2Decompressor()
            read_bytes = 0
            try:
                with tmp_path.open("wb") as dst:
                    while True:
                        _check_cancel(is_cancelled)
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        read_bytes += len(chunk)
                        out = decompressor.decompress(chunk)
                        if out:
                            dst.write(out)
                        if on_progress and total_size > 0:
                            on_progress(
                                "decompress",
                                min(1.0, read_bytes / total_size),
                                f"Распаковка bzip2: {read_bytes / (1024 * 1024):.1f} / {total_size / (1024 * 1024):.1f} МБ",
                            )
                if not decompressor.eof:
                    raise ReplayFetchError("Архив .dem.bz2 обрезан или повреждён (отсутствует маркер EOF).")
                tmp_path.replace(dest_dem_path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
            return dest_dem_path

        if magic.startswith(_ZSTD_MAGIC):
            if zstandard is None:
                raise ReplayFetchError(
                    "Формат .dem.zst требует модуль zstandard, недоступный в этой сборке. Используйте .dem или .dem.bz2."
                )
            if on_progress:
                on_progress("decompress", 0.0, "Распаковка архива (Zstandard)...")
            dctx = zstandard.ZstdDecompressor()
            try:
                with dctx.stream_reader(src) as reader, tmp_path.open("wb") as dst:
                    while True:
                        _check_cancel(is_cancelled)
                        chunk = reader.read(1024 * 1024)
                        if not chunk:
                            break
                        dst.write(chunk)
                        if on_progress and total_size > 0:
                            pos = src.tell()
                            on_progress(
                                "decompress",
                                min(1.0, pos / total_size),
                                f"Распаковка zstd: {pos / (1024 * 1024):.1f} / {total_size / (1024 * 1024):.1f} МБ",
                            )
                tmp_path.replace(dest_dem_path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
            return dest_dem_path

    raise ReplayFetchError(
        f"Неизвестный формат файла реплея (magic: {magic[:4].hex(' ')}). Ожидается .dem, bzip2 или zstd."
    )


def download_replay(
    match_id: int,
    replay_url: str,
    cache_dir: Path,
    *,
    on_progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> Path:
    """Download and decompress a replay into ``cache_dir/<match_id>.dem``."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    prune_replay_cache(cache_dir)
    dem_path = cache_dir / f"{match_id}.dem"
    if dem_path.exists() and dem_path.stat().st_size > 0:
        magic_ok = False
        try:
            with dem_path.open("rb") as fh:
                magic_ok = fh.read(8) == _S2_DEMO_MAGIC
        except OSError:
            magic_ok = False
        else:
            if magic_ok:
                if on_progress:
                    on_progress("download", 1.0, f"Используется кэшированный реплей: {dem_path.name}")
                return dem_path
            dem_path.unlink(missing_ok=True)

    candidate_urls = [replay_url]
    if replay_url.lower().endswith(".dem.bz2"):
        candidate_urls.append(replay_url[:-4] + ".zst")
    elif replay_url.lower().endswith(".dem.zst"):
        candidate_urls.append(replay_url[:-4] + ".bz2")

    archive_path = cache_dir / f".{match_id}.{os.getpid()}.archive.part"
    if on_progress:
        on_progress("download", 0.0, f"Скачивание реплея: {replay_url}")

    downloaded_ok = False
    last_exc: Exception | None = None
    for url_cand in candidate_urls:
        archive_path.unlink(missing_ok=True)
        if url_cand != replay_url and on_progress:
            on_progress("download", 0.0, f"Повтор через альтернативный формат: {url_cand}")
        for attempt in range(3):
            _check_cancel(is_cancelled)
            existing_bytes = archive_path.stat().st_size if archive_path.exists() else 0
            headers = {"User-Agent": _USER_AGENT}
            if existing_bytes > 0:
                headers["Range"] = f"bytes={existing_bytes}-"
            try:
                with requests.get(
                    url_cand,
                    headers=headers,
                    stream=True,
                    timeout=(15, 60),
                ) as resp:
                    if resp.status_code == 404:
                        last_exc = ReplayFetchError(
                            f"Сервер Valve вернул 404 для матча {match_id}. "
                            "Valve хранит файлы реплеев около 14 дней после матча."
                        )
                        archive_path.unlink(missing_ok=True)
                        break  # try next candidate URL extension
                    if resp.status_code == 416:
                        archive_path.unlink(missing_ok=True)
                        continue
                    resp.raise_for_status()

                    resuming = resp.status_code == 206 and existing_bytes > 0
                    mode = "ab" if resuming else "wb"
                    downloaded = existing_bytes if resuming else 0
                    cl_val = int(resp.headers.get("Content-Length") or 0)
                    total_bytes = (existing_bytes + cl_val) if (resuming and cl_val > 0) else cl_val
                    t0 = time.monotonic()
                    with archive_path.open(mode) as out:
                        for chunk in resp.iter_content(chunk_size=256 * 1024):
                            _check_cancel(is_cancelled)
                            if not chunk:
                                continue
                            out.write(chunk)
                            downloaded += len(chunk)
                            if on_progress:
                                elapsed = max(0.001, time.monotonic() - t0)
                                speed_mb = (downloaded / (1024 * 1024)) / elapsed
                                if total_bytes > 0:
                                    pct = min(1.0, downloaded / total_bytes)
                                    msg = (
                                        f"Скачивание: {downloaded / (1024 * 1024):.1f} / "
                                        f"{total_bytes / (1024 * 1024):.1f} МБ ({speed_mb:.1f} МБ/с)"
                                    )
                                else:
                                    pct = None
                                    msg = f"Скачивание: {downloaded / (1024 * 1024):.1f} МБ ({speed_mb:.1f} МБ/с)"
                                on_progress("download", pct, msg)
                    if total_bytes > 0 and downloaded != total_bytes:
                        raise ReplayFetchError(
                            f"Реплей {match_id} скачан не полностью ({downloaded} из {total_bytes} байт)."
                        )
                downloaded_ok = True
                break
            except CancelledError:
                archive_path.unlink(missing_ok=True)
                raise
            except (requests.RequestException, ReplayFetchError) as exc:
                last_exc = exc
                if attempt < 2:
                    _sleep_cancellable(1.5 * (attempt + 1), is_cancelled)
                    continue
        if downloaded_ok:
            break

    if not downloaded_ok:
        archive_path.unlink(missing_ok=True)
        if isinstance(last_exc, ReplayFetchError):
            raise last_exc
        raise ReplayFetchError(f"Не удалось скачать реплей {match_id}: {last_exc}") from last_exc

    try:
        decompress_archive_to_file(
            archive_path,
            dem_path,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )
    finally:
        archive_path.unlink(missing_ok=True)

    return dem_path


def resolve_replay_source(
    raw_input: str,
    cache_dir: Path,
    *,
    fetch_opendota_meta: bool = True,
    fast_meta_only: bool = False,
    on_progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> ReplaySource:
    """Resolve user input (match ID, URL, or local file) to a ready ``.dem`` path."""
    kind, value = parse_input_target(raw_input)

    if kind == "match_id":
        match_id = int(value)
        cached_dem = cache_dir / f"{match_id}.dem"
        opendota_match: dict[str, Any] | None = None
        replay_url: str | None = None

        cached_valid = False
        if cached_dem.exists() and cached_dem.stat().st_size > 0:
            try:
                with cached_dem.open("rb") as fh:
                    cached_valid = fh.read(8) == _S2_DEMO_MAGIC
            except OSError:
                cached_valid = False
            else:
                if not cached_valid:
                    cached_dem.unlink(missing_ok=True)

        if cached_valid:
            if on_progress:
                on_progress("fetch_meta", 1.0, f"Найден кэш реплея: {cached_dem.name}")
            if fetch_opendota_meta:
                try:
                    with requests.Session() as session:
                        session.headers.update({"User-Agent": _USER_AGENT})
                        resp = _request_with_retry(
                            session,
                            "GET",
                            f"{OPENDOTA_API_BASE}/matches/{match_id}",
                            timeout=4 if fast_meta_only else 20,
                            max_retries=1 if fast_meta_only else 2,
                            is_cancelled=is_cancelled,
                        )
                        if resp.status_code == 200 and resp.content:
                            opendota_match = resp.json()
                            replay_url = opendota_match.get("replay_url")
                except CancelledError:
                    raise
                except Exception:
                    pass
            return ReplaySource(
                dem_path=cached_dem,
                match_id=match_id,
                replay_url=replay_url,
                opendota_match=opendota_match,
                downloaded=False,
            )

        replay_url, opendota_match = fetch_match_and_replay_url(
            match_id,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )
        dem_path = download_replay(
            match_id,
            replay_url,
            cache_dir,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )
        return ReplaySource(
            dem_path=dem_path,
            match_id=match_id,
            replay_url=replay_url,
            opendota_match=opendota_match,
            downloaded=True,
        )

    local_path = Path(value)
    with local_path.open("rb") as f:
        magic = f.read(8)

    if magic == _S2_DEMO_MAGIC:
        stem_id = local_path.stem.strip()
        local_mid = int(stem_id) if stem_id.isdigit() else None
        return ReplaySource(dem_path=local_path, match_id=local_mid, downloaded=False)

    if magic.startswith(_BZIP2_MAGIC) or magic.startswith(_ZSTD_MAGIC):
        cache_dir.mkdir(parents=True, exist_ok=True)
        stem = local_path.name
        for sfx in (".bz2", ".zst", ".dem"):
            if stem.lower().endswith(sfx):
                stem = stem[: -len(sfx)]
        if not stem:
            stem = local_path.stem
        dest_dem = cache_dir / f"{stem}.dem"
        decompress_archive_to_file(
            local_path,
            dest_dem,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )
        match_id = int(stem) if stem.isdigit() else None
        return ReplaySource(dem_path=dest_dem, match_id=match_id, downloaded=False)

    raise ReplayFetchError(
        f"Файл {local_path.name} не является корректным реплеем Dota 2 (.dem / .dem.bz2)."
    )


def steam64_to_account_id(steam_id: int | None) -> int | None:
    """Convert Steam64 or 32-bit account ID into a valid public Dota 2 ``account_id``."""
    if not isinstance(steam_id, int) or isinstance(steam_id, bool) or steam_id <= 0:
        return None
    aid = steam_id - _STEAM64_OFFSET if steam_id > _STEAM64_OFFSET else steam_id
    if aid <= 0 or aid in _OPENDOTA_ANONYMOUS_ACCOUNT_IDS:
        return None
    return aid


class _OpenDotaRankStatusError(requests.RequestException):
    """Transient OpenDota profile fetch failure (429 / 5xx / bad JSON) that must not be negative-cached."""

    def __init__(self, status_code_tag: str, message: str = "") -> None:
        super().__init__(message or status_code_tag)
        self.status_code_tag = status_code_tag


def _get_opendota_thread_session() -> requests.Session:
    sess = getattr(_TL_ODOTA, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update({"User-Agent": _USER_AGENT})
        _TL_ODOTA.session = sess
    return sess


def _query_opendota_player_profile(
    account_id: int,
    *,
    timeout_s: float | tuple[float, float] = (4.0, 8.0),
) -> dict[str, int]:
    """Fetch ``rank_tier`` and ``leaderboard_rank`` for one player profile from OpenDota.

    Raises ``_OpenDotaRankStatusError`` (or ``requests.RequestException``) on transient
    HTTP 429 / 5xx / network errors so callers never negative-cache failed lookups.
    """
    url = f"{OPENDOTA_API_BASE}/players/{account_id}"
    sess = _get_opendota_thread_session()
    for attempt in range(3):
        resp = sess.get(url, timeout=timeout_s)
        if resp.status_code == 429:
            if attempt < 2:
                wait_s = _retry_delay_from_response(resp, 1.5 * (attempt + 1))
                time.sleep(min(wait_s, 10.0))
                continue
            raise _OpenDotaRankStatusError("opendota_rate_limited", "HTTP 429")
        if resp.status_code == 404:
            return {}
        if resp.status_code >= 500 or resp.status_code >= 400:
            if attempt == 0 and resp.status_code >= 500:
                time.sleep(1.0)
                continue
            raise _OpenDotaRankStatusError("opendota_error", f"HTTP {resp.status_code}")
        if not resp.content:
            return {}
        try:
            data = resp.json()
        except ValueError as exc:
            raise _OpenDotaRankStatusError("opendota_error", "invalid json") from exc
        if not isinstance(data, dict):
            return {}
        rt = data.get("rank_tier")
        lb = data.get("leaderboard_rank")
        out: dict[str, int] = {}
        if isinstance(rt, (int, float)) and rt > 0:
            out["rank_tier"] = int(round(rt))
        if isinstance(lb, (int, float)) and lb > 0:
            out["leaderboard_rank"] = int(round(lb))
        return out
    raise _OpenDotaRankStatusError("opendota_error", "exhausted retries")


def _unpack_profile_result(raw: Any) -> tuple[str, dict[str, int]]:
    if isinstance(raw, tuple) and len(raw) == 2:
        return str(raw[0]), dict(raw[1] or {})
    if isinstance(raw, dict):
        return "ok", raw
    return "ok", {}


def fetch_opendota_player_ranks(
    account_ids_by_pid: dict[int, int],
    *,
    cache_dir: Path | None = None,
    cache_ttl_s: int = 6 * 3600,
    unranked_cache_ttl_s: int = 15 * 60,
    timeout_s: float | tuple[float, float] = (4.0, 8.0),
    on_progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> tuple[dict[int, dict[str, int]], str]:
    """Fetch per-player ``rank_tier`` and ``leaderboard_rank`` from OpenDota player profiles."""
    valid_pids: dict[int, int] = {}
    for pid, raw_aid in account_ids_by_pid.items():
        aid = steam64_to_account_id(raw_aid)
        if aid is not None:
            valid_pids[pid] = aid
    if not valid_pids:
        return ({}, "no_public_account_ids")

    cache_path = (cache_dir / "_opendota_player_ranks.json") if cache_dir else None
    cache_data: dict[str, dict[str, Any]] = {}
    if cache_path and cache_path.exists():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cache_data = loaded
        except Exception:
            cache_data = {}

    now = time.time()
    ranks_by_aid: dict[int, dict[str, int]] = {}
    to_fetch: list[int] = []
    for aid in dict.fromkeys(valid_pids.values()):
        c_row = cache_data.get(str(aid))
        if isinstance(c_row, dict) and isinstance(c_row.get("ts"), (int, float)):
            rt_cached = int(c_row.get("rank_tier") or 0)
            ttl = cache_ttl_s if rt_cached > 0 else unranked_cache_ttl_s
            if now - float(c_row["ts"]) < ttl:
                row: dict[str, int] = {}
                if rt_cached > 0:
                    row["rank_tier"] = rt_cached
                lb_cached = int(c_row.get("leaderboard_rank") or 0)
                if lb_cached > 0:
                    row["leaderboard_rank"] = lb_cached
                ranks_by_aid[aid] = row
                continue
        to_fetch.append(aid)

    status = "cached"
    cache_dirty = False
    if to_fetch:
        _check_cancel(is_cancelled)
        if on_progress:
            on_progress(
                "fetch_ranks",
                None,
                f"Запрос рангов OpenDota по профилям ({len(to_fetch)} игроков)...",
            )
        # Fast connectivity/rate-limit probe on the first profile before fanning out
        first_aid = to_fetch[0]
        probe_ok = False
        ok_count = 0
        fail_count = 0
        rate_limited = False
        try:
            p_state, first_res = _unpack_profile_result(
                _query_opendota_player_profile(first_aid, timeout_s=timeout_s)
            )
            if p_state == "ok":
                probe_ok = True
                ok_count += 1
                ranks_by_aid[first_aid] = first_res
                cache_data[str(first_aid)] = {
                    "rank_tier": first_res.get("rank_tier", 0),
                    "leaderboard_rank": first_res.get("leaderboard_rank", 0),
                    "ts": now,
                }
                cache_dirty = True
            elif p_state == "rate_limited":
                rate_limited = True
                status = "opendota_rate_limited"
                if on_progress:
                    on_progress(
                        "fetch_ranks",
                        None,
                        "OpenDota ограничила частоту запросов (HTTP 429) — ранги профилей пропущены.",
                    )
            else:
                status = "opendota_error"
                if on_progress:
                    on_progress(
                        "fetch_ranks",
                        None,
                        "OpenDota вернула ошибку при запросе профиля — ранги пропущены.",
                    )
        except _OpenDotaRankStatusError as exc:
            rate_limited = exc.status_code_tag == "opendota_rate_limited"
            status = exc.status_code_tag
            if on_progress:
                msg = (
                    "OpenDota ограничила частоту запросов (HTTP 429) — ранги профилей пропущены."
                    if rate_limited
                    else f"OpenDota вернула ошибку ({exc}) — ранги профилей пропущены."
                )
                on_progress("fetch_ranks", None, msg)
        except requests.RequestException as exc:
            status = f"opendota_unreachable:{type(exc).__name__}"
            if on_progress:
                on_progress(
                    "fetch_ranks",
                    None,
                    f"OpenDota недоступна ({type(exc).__name__}) — ранги профилей пропущены.",
                )

        try:
            if probe_ok and len(to_fetch) > 1:
                rest = to_fetch[1:]
                pool = ThreadPoolExecutor(max_workers=2)
                futures: dict[Any, int] = {}
                try:
                    for idx_r, aid in enumerate(rest):
                        _check_cancel(is_cancelled)
                        if idx_r > 0:
                            _sleep_cancellable(0.2, is_cancelled)
                        futures[pool.submit(_query_opendota_player_profile, aid, timeout_s=timeout_s)] = aid
                    for fut in as_completed(futures):
                        _check_cancel(is_cancelled)
                        aid = futures[fut]
                        try:
                            state, res = _unpack_profile_result(fut.result())
                        except _OpenDotaRankStatusError as exc:
                            if exc.status_code_tag == "opendota_rate_limited":
                                rate_limited = True
                            fail_count += 1
                            continue
                        except requests.RequestException:
                            fail_count += 1
                            continue
                        if state == "ok":
                            ok_count += 1
                            ranks_by_aid[aid] = res
                            cache_data[str(aid)] = {
                                "rank_tier": res.get("rank_tier", 0),
                                "leaderboard_rank": res.get("leaderboard_rank", 0),
                                "ts": now,
                            }
                            cache_dirty = True
                        elif state == "rate_limited":
                            rate_limited = True
                            fail_count += 1
                        else:
                            fail_count += 1
                finally:
                    pool.shutdown(wait=False, cancel_futures=True)
                if fail_count == 0 and not rate_limited:
                    status = f"fetched:{len(to_fetch)}"
                else:
                    status = f"fetched:{ok_count}/{len(to_fetch)}"
                    if rate_limited:
                        status += ";rate_limited"
                    elif fail_count:
                        status += f";failed={fail_count}"
            elif probe_ok:
                status = "fetched:1"
        finally:
            if cache_path and cache_dirty:
                # Prune stale unranked cache entries (> 7 days) to prevent unbounded file growth
                cleaned_cache = {
                    k: v
                    for k, v in cache_data.items()
                    if isinstance(v, dict) and (now - float(v.get("ts") or 0)) < 7 * 86400
                }
                tmp_cache = cache_path.with_name(f".{cache_path.name}.{os.getpid()}.tmp")
                try:
                    cache_path.parent.mkdir(parents=True, exist_ok=True)
                    tmp_cache.write_text(json.dumps(cleaned_cache, ensure_ascii=False), encoding="utf-8")
                    tmp_cache.replace(cache_path)
                except Exception:
                    tmp_cache.unlink(missing_ok=True)

    ranks_by_pid: dict[int, dict[str, int]] = {}
    for pid, aid in valid_pids.items():
        r_info = ranks_by_aid.get(aid)
        if r_info and r_info.get("rank_tier", 0) > 0:
            ranks_by_pid[pid] = dict(r_info)
    if status.startswith(("fetched", "cached")):
        status = f"{status};resolved={len(ranks_by_pid)}/{len(valid_pids)}"
    return (ranks_by_pid, status)
