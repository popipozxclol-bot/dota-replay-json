"""Android background foreground-service runner and cross-platform job status store."""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from dota_json.mobile_compat import install_mobile_compat

install_mobile_compat()

from dota_json.fetcher import CancelledError  # noqa: E402
from dota_json.mobile_compat import is_android, publish_to_android_downloads  # noqa: E402
from dota_json.parser_engine import ExportOptions, ExportSummary  # noqa: E402
from dota_json.pipeline import process_replay  # noqa: E402

_MAX_LOG_LINES = 80


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)


def _summary_to_dict(summary: ExportSummary) -> dict[str, Any]:
    raw = asdict(summary)
    raw["output_path"] = str(summary.output_path)
    return raw


def summary_from_dict(data: dict[str, Any]) -> ExportSummary:
    """Reconstruct ``ExportSummary`` from serialized background job status."""
    return ExportSummary(
        match_id=int(data.get("match_id", 0)),
        output_path=Path(str(data.get("output_path", ""))),
        file_size_bytes=int(data.get("file_size_bytes", 0)),
        duration_s=int(data.get("duration_s", 0)),
        radiant_win=data.get("radiant_win"),
        radiant_score=int(data.get("radiant_score", 0)),
        dire_score=int(data.get("dire_score", 0)),
        radiant_team=str(data.get("radiant_team", "Radiant")),
        dire_team=str(data.get("dire_team", "Dire")),
        parse_seconds=float(data.get("parse_seconds", 0.0)),
        total_seconds=float(data.get("total_seconds", 0.0)),
        combat_log_count=int(data.get("combat_log_count", 0)),
        fights_count=int(data.get("fights_count", 0)),
        players_summary=list(data.get("players_summary") or []),
    )


class _AndroidBgNotifier:
    """Best-effort Android WakeLock + progress/completion notifications for foreground service."""

    def __init__(self) -> None:
        self._service: Any = None
        self._wake_lock: Any = None
        self._nm: Any = None
        self._icon_id: int = 0
        self._last_notif_ts: float = 0.0

    def start(self) -> None:
        if not is_android():
            return
        try:
            from jnius import autoclass  # type: ignore[import-not-found]

            PythonService = autoclass("org.kivy.android.PythonService")
            Context = autoclass("android.content.Context")
            PowerManager = autoclass("android.os.PowerManager")
            BuildVersion = autoclass("android.os.Build$VERSION")

            service = getattr(PythonService, "mService", None)
            if service is None:
                return
            self._service = service
            self._icon_id = int(service.getApplicationInfo().icon)

            pm = service.getSystemService(Context.POWER_SERVICE)
            if pm is not None:
                wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "DotaReplayJSON:BgParse")
                wl.acquire()
                self._wake_lock = wl

            nm = service.getSystemService(Context.NOTIFICATION_SERVICE)
            self._nm = nm
            if nm is not None and int(BuildVersion.SDK_INT) >= 26:
                NotificationChannel = autoclass("android.app.NotificationChannel")
                NotificationManager = autoclass("android.app.NotificationManager")
                ch_prog = NotificationChannel(
                    "dotareplay_bg_progress",
                    "Фоновая обработка реплеев",
                    NotificationManager.IMPORTANCE_LOW,
                )
                ch_done = NotificationChannel(
                    "dotareplay_bg_done",
                    "Готовые реплеи JSON",
                    NotificationManager.IMPORTANCE_DEFAULT,
                )
                nm.createNotificationChannel(ch_prog)
                nm.createNotificationChannel(ch_done)
        except Exception:
            pass

    def update_progress(self, title: str, text: str, pct: float | None, *, force: bool = False) -> None:
        if self._service is None or self._nm is None:
            return
        now = time.monotonic()
        if not force and (now - self._last_notif_ts) < 0.9:
            return
        self._last_notif_ts = now
        try:
            from jnius import autoclass  # type: ignore[import-not-found]

            NotificationBuilder = autoclass("android.app.Notification$Builder")
            BuildVersion = autoclass("android.os.Build$VERSION")
            if int(BuildVersion.SDK_INT) >= 26:
                builder = NotificationBuilder(self._service, "dotareplay_bg_progress")
            else:
                builder = NotificationBuilder(self._service)
            builder.setContentTitle(title)
            builder.setContentText(text)
            if self._icon_id:
                builder.setSmallIcon(self._icon_id)
            builder.setOngoing(True)
            builder.setOnlyAlertOnce(True)
            if pct is None:
                builder.setProgress(100, 0, True)
            else:
                builder.setProgress(100, max(0, min(100, int(round(pct * 100)))), False)
            self._nm.notify(1002, builder.build())
        except Exception:
            pass

    def finish(self, title: str, text: str) -> None:
        if self._nm is not None:
            try:
                self._nm.cancel(1002)
            except Exception:
                pass
            if self._service is not None:
                try:
                    from jnius import autoclass  # type: ignore[import-not-found]

                    NotificationBuilder = autoclass("android.app.Notification$Builder")
                    BuildVersion = autoclass("android.os.Build$VERSION")
                    if int(BuildVersion.SDK_INT) >= 26:
                        builder = NotificationBuilder(self._service, "dotareplay_bg_done")
                    else:
                        builder = NotificationBuilder(self._service)
                    builder.setContentTitle(title)
                    builder.setContentText(text)
                    if self._icon_id:
                        builder.setSmallIcon(self._icon_id)
                    builder.setAutoCancel(True)
                    self._nm.notify(1003, builder.build())
                except Exception:
                    pass
        self.cleanup()

    def cleanup(self) -> None:
        if self._wake_lock is not None:
            try:
                if self._wake_lock.isHeld():
                    self._wake_lock.release()
            except Exception:
                pass
            self._wake_lock = None
        if self._service is not None:
            try:
                self._service.stopSelf()
            except Exception:
                pass
            self._service = None


def run_background_job_file(job_path: Path) -> int:
    """Execute a queued replay export job described by ``job_path`` JSON."""
    spec = json.loads(job_path.read_text(encoding="utf-8"))
    job_id = str(spec["job_id"])
    raw_input = str(spec["raw_input"])
    output_dir = Path(str(spec["output_dir"]))
    cache_dir = Path(str(spec["cache_dir"]))
    status_path = Path(str(spec["status_path"]))
    cancel_path = Path(str(spec["cancel_path"]))
    delete_dem = bool(spec.get("delete_dem", False))

    opts_raw = dict(spec.get("options") or {})
    valid_fields = set(ExportOptions.__dataclass_fields__.keys())
    opts = ExportOptions(**{k: v for k, v in opts_raw.items() if k in valid_fields})

    started_at = time.time()
    log_lines: list[str] = [f"[{time.strftime('%H:%M:%S')}] Фоновый сервис запущен: {raw_input}"]
    last_stage = ""
    last_write_ts = 0.0

    notifier = _AndroidBgNotifier()
    notifier.start()
    notifier.update_progress("Dota 2 Replay → JSON", "Запуск фонового разбора...", None, force=True)

    def _flush_status(
        state: str,
        stage: str,
        pct: float | None,
        msg: str,
        *,
        summary: ExportSummary | None = None,
        share_uri: str | None = None,
        error: str = "",
        force: bool = False,
    ) -> None:
        nonlocal last_write_ts
        now = time.monotonic()
        if not force and state == "running" and (now - last_write_ts) < 0.25:
            return
        last_write_ts = now
        payload: dict[str, Any] = {
            "job_id": job_id,
            "state": state,
            "stage": stage,
            "pct": pct,
            "msg": msg,
            "started_at": started_at,
            "updated_at": time.time(),
            "log_lines": log_lines[-_MAX_LOG_LINES:],
            "summary": _summary_to_dict(summary) if summary is not None else None,
            "share_uri": share_uri,
            "error": error,
        }
        _write_json_atomic(status_path, payload)

    _flush_status("running", "init", None, "Подготовка...", force=True)

    def _on_progress(stage: str, pct: float | None, msg: str) -> None:
        nonlocal last_stage
        is_new_line = stage != last_stage or pct is None
        if is_new_line:
            log_lines.append(f"[{time.strftime('%H:%M:%S')}] {msg}")
            last_stage = stage
        _flush_status("running", stage, pct, msg, force=is_new_line)
        notifier.update_progress("Dota 2 Replay → JSON", msg, pct, force=is_new_line)

    try:
        summary = process_replay(
            raw_input,
            output_dir=output_dir,
            cache_dir=cache_dir,
            options=opts,
            delete_dem_after=delete_dem,
            on_progress=_on_progress,
            is_cancelled=cancel_path.exists,
        )
        share_uri = publish_to_android_downloads(summary.output_path)
        kb = summary.file_size_bytes / 1024
        done_msg = f"Готово: {summary.output_path.name} ({kb:.1f} КБ)"
        log_lines.append(f"[{time.strftime('%H:%M:%S')}] УСПЕХ: {summary.output_path} ({kb:.1f} КБ)")
        _flush_status(
            "done",
            "done",
            1.0,
            done_msg,
            summary=summary,
            share_uri=share_uri,
            force=True,
        )
        notifier.finish("Реплей разобран", f"{summary.output_path.name} ({kb:.1f} КБ)")
        return 0
    except CancelledError as exc:
        msg = f"Отменено: {exc}"
        log_lines.append(f"[{time.strftime('%H:%M:%S')}] {msg}")
        _flush_status("cancelled", "cancelled", 0.0, msg, error=str(exc), force=True)
        notifier.finish("Разбор отменён", str(exc))
        return 2
    except Exception as exc:
        msg = f"Ошибка: {exc}"
        log_lines.append(f"[{time.strftime('%H:%M:%S')}] {msg}")
        _flush_status("error", "error", 0.0, msg, error=str(exc), force=True)
        notifier.finish("Ошибка разбора реплея", str(exc))
        return 1


def main() -> int:
    arg = os.environ.get("ANDROID_ARGUMENT", "").strip()
    if not arg:
        return 1
    job_path = Path(arg)
    if not job_path.exists():
        return 1
    return run_background_job_file(job_path)


if __name__ == "__main__":
    raise SystemExit(main())
