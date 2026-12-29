"""Updater for bundled Dota 2 chat wheel, hero voice, and ability ID dictionaries."""

from __future__ import annotations

import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from dota_json.mobile_compat import get_writable_data_dir, resolve_data_file

_HEADERS = {"User-Agent": "Mozilla/5.0 (dota-json-updater)"}
_D2VPKR_API_BASE = "https://api.github.com/repos/dotabuff/d2vpkr/contents/dota"
_D2VPKR_RAW_BASE = "https://raw.githubusercontent.com/dotabuff/d2vpkr/master/dota"
_DOTAVOICELINES_URL = "https://raw.githubusercontent.com/zacharyreese/DotaVoiceLines/main/src/voice_lines_simplified.json"
_ODOTA_ABILITY_IDS_URL = "https://raw.githubusercontent.com/odota/dotaconstants/master/build/ability_ids.json"

_SKIP_LOC_FILES = frozenset(
    {
        "abilities_english.txt",
        "hero_lore_english.txt",
        "items_english.txt",
        "leagues_english.txt",
    }
)
_CORE_LOC_PRIORITY = (
    "dota_english.txt",
    "chat_english.txt",
    "hero_chat_wheel_english.txt",
    "teamfandom_english.txt",
)

_LOC_KV_RE = re.compile(r'"([^"]+)"\s+"((?:[^"\\]|\\.)*)"')
_VDF_BLOCK_RE = re.compile(r'"([^"]+)"\s*\{([^{}]*)\}')

ProgressLog = Callable[[str], None]


def _ssl_context() -> ssl.SSLContext | None:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return None


def _request_headers() -> dict[str, str]:
    from dota_json import __version__

    return {
        "User-Agent": f"DotaReplayJSON/{__version__}",
        "Accept": "application/json, text/plain, */*",
    }


def _fetch_text(url: str, timeout: int = 25) -> str:
    ctx = _ssl_context()
    headers = _request_headers()
    last_exc: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                return resp.read().decode("utf-8-sig", errors="replace")
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (429, 502, 503, 504) and attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(1.2 * (attempt + 1))
                continue
            raise
    assert last_exc is not None
    raise last_exc


def _fetch_json(url: str, timeout: int = 25) -> Any:
    return json.loads(_fetch_text(url, timeout=timeout))


def _resolve_token(val: str, loc: dict[str, str]) -> str:
    s = (val or "").strip()
    if s.startswith("#"):
        resolved = loc.get(s[1:].lower())
        if resolved:
            return resolved
    return s


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _load_localizations(log: ProgressLog | None = None) -> dict[str, str]:
    loc_files: list[str] = []
    try:
        items = _fetch_json(f"{_D2VPKR_API_BASE}/resource/localization")
        available = {
            it["name"]: it["download_url"]
            for it in items
            if isinstance(it, dict) and str(it.get("name", "")).endswith("_english.txt")
        }
        # Put non-core event localizations first, then core files so core keys take precedence
        for name, dl_url in sorted(available.items()):
            if name not in _SKIP_LOC_FILES and name not in _CORE_LOC_PRIORITY:
                loc_files.append(dl_url)
        for core_name in _CORE_LOC_PRIORITY:
            if core_name in available:
                loc_files.append(available[core_name])
    except Exception:
        loc_files = [
            f"{_D2VPKR_RAW_BASE}/resource/localization/{name}"
            for name in _CORE_LOC_PRIORITY
        ]

    if log:
        log(f"Загрузка {len(loc_files)} файлов локализации...")

    loc: dict[str, str] = {}
    fetched: dict[str, str] = {}
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_fetch_text, u): u for u in loc_files}
        for fut in as_completed(futs):
            u = futs[fut]
            try:
                fetched[u] = fut.result()
            except Exception as exc:
                errors.append(f"{u.rsplit('/', 1)[-1]}: {exc}")
    for u in loc_files:
        txt = fetched.get(u)
        if txt:
            for k, v in _LOC_KV_RE.findall(txt):
                loc[k.lower()] = v
    if not loc:
        detail = errors[0] if errors else "пустой ответ"
        raise RuntimeError(f"Не удалось загрузить файлы локализации Dota 2 ({detail}).")
    return loc


def _parse_hero_chat_wheel(loc: dict[str, str]) -> dict[str, dict[str, str]]:
    cwh_txt = _fetch_text(f"{_D2VPKR_RAW_BASE}/scripts/chat_wheel_heroes.txt")
    hero_cw: dict[str, dict[str, str]] = {}
    cur_hid: str | None = None
    depth = 0
    in_heroes = False
    cur_entry: dict[str, str] | None = None

    for raw_line in cwh_txt.splitlines():
        s = raw_line.strip()
        if not s or s.startswith("//"):
            continue
        if s == '"hero_messages"':
            in_heroes = True
            continue
        if not in_heroes:
            continue
        if s == "{":
            depth += 1
            continue
        if s == "}":
            if depth == 3 and cur_entry is not None and cur_hid is not None:
                mid = cur_entry.get("message_id", "")
                msg = _resolve_token(cur_entry.get("message") or cur_entry.get("label") or "", loc)
                if mid.isdigit() and msg and not msg.startswith("#"):
                    slot = str(int(mid) % 1000)
                    hero_cw.setdefault(cur_hid, {})[slot] = msg
                cur_entry = None
            elif depth == 2:
                cur_hid = None
            depth -= 1
            if depth == 0:
                in_heroes = False
            continue
        m_key = re.match(r'^"([^"]+)"$', s)
        if m_key:
            if depth == 1 and m_key.group(1).isdigit():
                cur_hid = m_key.group(1)
            elif depth == 2:
                cur_entry = {}
            continue
        m_kv = _LOC_KV_RE.match(s)
        if m_kv and depth == 3 and cur_entry is not None:
            cur_entry[m_kv.group(1)] = m_kv.group(2)

    return {
        hid: dict(sorted(slots.items(), key=lambda kv: int(kv[0])))
        for hid, slots in sorted(hero_cw.items(), key=lambda kv: int(kv[0]))
    }


def _extract_vdf_field(body: str, field: str) -> str:
    m = re.search(rf'"{field}"\s+"((?:[^"\\]|\\.)*)"', body)
    return m.group(1) if m else ""


def _parse_chat_wheel_vdfs(loc: dict[str, str], log: ProgressLog | None = None) -> dict[str, str]:
    urls: list[str] = [f"{_D2VPKR_RAW_BASE}/scripts/chat_wheel.txt"]
    try:
        items = _fetch_json(f"{_D2VPKR_API_BASE}/scripts/chat_wheels")
        urls.extend(
            it["download_url"]
            for it in items
            if isinstance(it, dict) and str(it.get("name", "")).endswith(".txt")
        )
    except Exception:
        pass

    if log:
        log(f"Загрузка {len(urls)} скриптов колеса чата...")

    texts: dict[str, str] = {}
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = {ex.submit(_fetch_text, u): u for u in urls}
        for fut in as_completed(futs):
            u = futs[fut]
            try:
                texts[u] = fut.result()
            except Exception as exc:
                errors.append(f"{u.rsplit('/', 1)[-1]}: {exc}")

    if not texts.get(urls[0]):
        detail = errors[0] if errors else "файл недоступен"
        raise RuntimeError(f"Не удалось загрузить chat_wheel.txt ({detail}).")

    entries: dict[str, str] = {}
    for u in urls:
        txt = texts.get(u)
        if not txt:
            continue
        for key, body in _VDF_BLOCK_RE.findall(txt):
            mid = _extract_vdf_field(body, "message_id")
            if not mid.isdigit():
                continue
            msg = _resolve_token(_extract_vdf_field(body, "message"), loc)
            tr = _resolve_token(_extract_vdf_field(body, "translation"), loc)
            lbl = _resolve_token(_extract_vdf_field(body, "label"), loc)
            src = _resolve_token(_extract_vdf_field(body, "source"), loc)

            phrase = next(
                (cand for cand in (msg, tr, lbl) if cand and not cand.startswith("#")),
                "",
            )
            if not phrase and (_extract_vdf_field(body, "image") or _extract_vdf_field(body, "texture")):
                phrase = f"[Spray] {key.replace('_', ' ')}"
            if phrase:
                if src and not src.startswith("#") and src.lower() not in phrase.lower():
                    entries[mid] = f"{phrase} [{src}]"
                else:
                    entries[mid] = phrase
    return entries


def update_dictionaries(
    data_dir: Path | None = None,
    *,
    log: ProgressLog | None = None,
) -> dict[str, int]:
    """Fetch latest Dota 2 chat wheel, hero voice, and ability IDs into writable dictionary dir."""
    target_dir = data_dir or get_writable_data_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    loc = _load_localizations(log)

    # 1. Update chat_wheel.json
    cw_path = target_dir / "chat_wheel.json"
    cw_read = cw_path if cw_path.exists() else resolve_data_file("chat_wheel.json")
    existing_cw: dict[str, str] = {}
    if cw_read.exists():
        try:
            existing_cw = json.loads(cw_read.read_text(encoding="utf-8"))
        except Exception:
            existing_cw = {}

    vdf_cw = _parse_chat_wheel_vdfs(loc, log)

    # Enrich/preserve team & talent source tags from DotaVoiceLines when VDF omits "source"
    dvl_sources: dict[str, str] = {}
    try:
        vls = _fetch_json(_DOTAVOICELINES_URL).get("voice_lines", [])
        for item in vls:
            mid = item.get("message_id")
            src = (item.get("source") or "").strip()
            msg = (item.get("message") or item.get("label") or "").strip()
            if mid is not None and src:
                dvl_sources[str(mid)] = f"{msg} [{src}]" if msg and src.lower() not in msg.lower() else msg
    except Exception:
        pass

    merged_cw = dict(existing_cw)
    cw_added = 0
    cw_updated = 0
    for mid, new_val in vdf_cw.items():
        old_val = existing_cw.get(mid)
        final_val = new_val
        # Prefer richer attribution from DotaVoiceLines / existing entry when base phrase matches without [source]
        dvl_val = dvl_sources.get(mid)
        if "[" not in new_val:
            if old_val and old_val.startswith(f"{new_val} ["):
                final_val = old_val
            elif dvl_val and dvl_val.startswith(f"{new_val} ["):
                final_val = dvl_val
        if old_val is None:
            cw_added += 1
        elif old_val != final_val:
            cw_updated += 1
        merged_cw[mid] = final_val

    if not vdf_cw:
        raise RuntimeError("Не удалось разобрать фразы колеса чата (пустой результат).")

    cw_sorted = dict(
        sorted(merged_cw.items(), key=lambda kv: (0, int(kv[0])) if kv[0].isdigit() else (1, kv[0]))
    )
    _write_text_atomic(cw_path, json.dumps(cw_sorted, ensure_ascii=False, indent=2) + "\n")

    # 2. Update hero_chat_wheel.json
    hcw_path = target_dir / "hero_chat_wheel.json"
    hcw_read = hcw_path if hcw_path.exists() else resolve_data_file("hero_chat_wheel.json")
    existing_hcw: dict[str, dict[str, str]] = {}
    if hcw_read.exists():
        try:
            existing_hcw = json.loads(hcw_read.read_text(encoding="utf-8"))
        except Exception:
            existing_hcw = {}
    old_hero_lines = sum(len(v) for v in existing_hcw.values())

    if log:
        log("Обновление фраз героев и персон (chat_wheel_heroes.txt)...")
    hero_cw = _parse_hero_chat_wheel(loc)
    if not hero_cw:
        raise RuntimeError("Разбор chat_wheel_heroes.txt вернул 0 героев — обновление прервано, чтобы не затереть словарь.")
    new_hero_lines = sum(len(v) for v in hero_cw.values())
    _write_text_atomic(hcw_path, json.dumps(hero_cw, ensure_ascii=False, indent=2) + "\n")

    # 3. Update ability_ids.json
    ab_path = target_dir / "ability_ids.json"
    ab_read = ab_path if ab_path.exists() else resolve_data_file("ability_ids.json")
    existing_ab: dict[str, str] = {}
    if ab_read.exists():
        try:
            existing_ab = json.loads(ab_read.read_text(encoding="utf-8"))
        except Exception:
            existing_ab = {}
    ab_added = 0
    try:
        raw_ab = _fetch_json(_ODOTA_ABILITY_IDS_URL)
        if not isinstance(raw_ab, dict) or not raw_ab:
            raise RuntimeError("Пустой ответ от OpenDota ability_ids")
        clean_ab = dict(existing_ab)
        for k, v in raw_ab.items():
            for part in str(k).split(","):
                part = part.strip()
                if part.isdigit():
                    if part not in clean_ab:
                        ab_added += 1
                    clean_ab[part] = v
        ab_sorted = dict(sorted(clean_ab.items(), key=lambda kv: int(kv[0])))
        _write_text_atomic(ab_path, json.dumps(ab_sorted, ensure_ascii=False, separators=(",", ":")))
    except Exception as exc:
        if log:
            log(f"Предупреждение: не удалось обновить ability_ids.json ({exc}), оставлен локальный словарь.")
        ab_sorted = existing_ab

    # Clear runtime LRU caches in analytics if already imported
    try:
        from dota_json.analytics import clear_dict_caches

        clear_dict_caches()
    except Exception:
        pass

    return {
        "chat_wheel_total": len(cw_sorted),
        "chat_wheel_added": cw_added,
        "chat_wheel_updated": cw_updated,
        "hero_count": len(hero_cw),
        "hero_lines_total": new_hero_lines,
        "hero_lines_delta": new_hero_lines - old_hero_lines,
        "ability_ids_total": len(ab_sorted),
        "ability_ids_added": ab_added,
    }
