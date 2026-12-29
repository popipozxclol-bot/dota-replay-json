"""Touch-friendly Kivy mobile UI for Android (and cross-platform mobile testing)."""

from __future__ import annotations

import os
import shutil
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from dota_json.mobile_compat import install_mobile_compat

install_mobile_compat()

from dota_json import __version__  # noqa: E402
from dota_json.fetcher import CancelledError  # noqa: E402
from dota_json.mobile_compat import (  # noqa: E402
    get_default_cache_dir,
    get_default_downloads_dir,
    is_android,
    load_user_settings,
    open_android_document_picker,
    publish_to_android_downloads,
    save_user_settings,
)
from dota_json.parser_engine import ExportOptions, ExportSummary  # noqa: E402
from dota_json.pipeline import process_replay  # noqa: E402
from dota_json.presets import (  # noqa: E402
    PRESET_DESCRIPTIONS,
    PRESET_LABELS,
    build_ai_coaching_prompt,
    build_preset_options,
)


def _request_android_permissions() -> None:
    if not is_android():
        return
    try:
        from android.permissions import Permission, request_permissions  # type: ignore[import-not-found]

        perms = [
            Permission.INTERNET,
            Permission.ACCESS_NETWORK_STATE,
            Permission.READ_EXTERNAL_STORAGE,
            Permission.WRITE_EXTERNAL_STORAGE,
        ]
        request_permissions(perms)
    except Exception:
        pass


def _share_or_copy_path(path: Path, share_uri: str | None = None) -> str:
    """Open Android share sheet (preferring MediaStore content:// URI) or copy file path."""
    if is_android():
        try:
            from jnius import autoclass  # type: ignore[import-not-found]

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")
            ClipData = autoclass("android.content.ClipData")

            uri = Uri.parse(share_uri) if share_uri else None
            if uri is None:
                File = autoclass("java.io.File")
                StrictMode = autoclass("android.os.StrictMode")
                VmPolicyBuilder = autoclass("android.os.StrictMode$VmPolicy$Builder")
                StrictMode.setVmPolicy(VmPolicyBuilder().build())
                uri = Uri.fromFile(File(str(path)))

            mime = (
                "application/zstd"
                if path.name.endswith(".zst")
                else "application/gzip"
                if path.name.endswith(".gz")
                else "application/json"
            )
            intent = Intent(Intent.ACTION_SEND)
            intent.setType(mime)
            intent.putExtra(Intent.EXTRA_STREAM, uri)
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            try:
                intent.setClipData(ClipData.newRawUri("JSON", uri))
            except Exception:
                pass
            chooser = Intent.createChooser(intent, "Отправить JSON реплея")
            PythonActivity.mActivity.startActivity(chooser)
            return "Открыто системное меню отправки."
        except Exception:
            pass
    try:
        from kivy.core.clipboard import Clipboard

        Clipboard.copy(str(path))
        return f"Путь скопирован: {path}"
    except Exception:
        return f"Файл: {path}"


def launch_mobile_app(initial_input: str = "") -> None:
    """Start the Kivy mobile interface."""
    from kivy.app import App
    from kivy.clock import Clock
    from kivy.core.window import Window
    from kivy.metrics import dp, sp
    from kivy.uix.boxlayout import BoxLayout
    from kivy.uix.button import Button
    from kivy.uix.filechooser import FileChooserListView
    from kivy.uix.gridlayout import GridLayout
    from kivy.uix.label import Label
    from kivy.uix.popup import Popup
    from kivy.uix.progressbar import ProgressBar
    from kivy.uix.scrollview import ScrollView
    from kivy.uix.switch import Switch
    from kivy.uix.textinput import TextInput

    Window.clearcolor = (0.055, 0.067, 0.086, 1)

    _CARD = (0.086, 0.106, 0.133, 1)
    _ACCENT = (0.839, 0.251, 0.180, 1)
    _MINMAX = (0.620, 0.353, 0.063, 1)
    _MIN = (0.122, 0.227, 0.373, 1)
    _SEC = (0.129, 0.149, 0.176, 1)
    _GREEN = (0.180, 0.627, 0.263, 1)

    class DotaMobileApp(App):
        title = f"Dota 2 Replay → JSON v{__version__}"

        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self._preset_id = "minmax"
            self._cancel_event = threading.Event()
            self._worker: threading.Thread | None = None
            self._dict_worker: threading.Thread | None = None
            self._started_at: float | None = None
            self._timer_ev: Any = None
            self._last_status_msg: str = "Обработка..."
            self._last_output: Path | None = None
            self._last_summary: ExportSummary | None = None
            self._last_compact_v2: bool = True
            self._last_share_uri: str | None = None
            self._cache_dir = get_default_cache_dir()
            self._auto_out_dir_str = ""
            self._switches: dict[str, Switch] = {}
            self._preset_btns: dict[str, Button] = {}

        def on_pause(self) -> bool:
            return True

        def on_resume(self) -> None:
            self._refresh_cache_label()
            if not self._is_busy() and hasattr(self, "out_box") and self.out_box.text == self._auto_out_dir_str:
                new_dl = str(self._resolve_initial_out_dir())
                if new_dl != self._auto_out_dir_str:
                    self.out_box.text = new_dl
                    self._auto_out_dir_str = new_dl

        def build(self) -> ScrollView:
            _request_android_permissions()
            scroll = ScrollView(do_scroll_x=False, bar_width=dp(5))
            root = BoxLayout(
                orientation="vertical",
                padding=[dp(14), dp(14), dp(14), dp(24)],
                spacing=dp(10),
                size_hint_y=None,
            )
            root.bind(minimum_height=root.setter("height"))

            # Header
            header = Label(
                text=f"[b]Dota 2 Replay → Detailed JSON v{__version__}[/b]\n[color=#8b949e]Мобильная версия (Android / Kivy)[/color]",
                markup=True,
                font_size=sp(18),
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(52),
            )
            header.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
            root.add_widget(header)

            # Input section
            root.add_widget(self._section_title("Матч (ID, ссылка или .dem)"))
            in_row = BoxLayout(spacing=dp(6), size_hint_y=None, height=dp(46))
            self.input_box = TextInput(
                text=initial_input,
                hint_text="Например: 9125338298 или путь к .dem",
                multiline=False,
                font_size=sp(15),
                background_color=(0.043, 0.055, 0.075, 1),
                foreground_color=(0.90, 0.93, 0.95, 1),
                cursor_color=(0.9, 0.3, 0.2, 1),
                padding=[dp(10), dp(12), dp(10), dp(10)],
            )
            paste_btn = Button(
                text="Вставить",
                background_normal="",
                background_color=_SEC,
                font_size=sp(13),
                size_hint_x=0.30,
            )
            paste_btn.bind(on_release=lambda *_: self._on_paste())
            in_row.add_widget(self.input_box)
            in_row.add_widget(paste_btn)
            root.add_widget(in_row)

            file_row = BoxLayout(spacing=dp(8), size_hint_y=None, height=dp(42))
            self.pick_btn = Button(text="Выбрать .dem", background_normal="", background_color=_SEC, font_size=sp(13))
            self.pick_btn.bind(on_release=lambda *_: self._open_file_picker())
            self.dict_btn = Button(text="Обновить фразы", background_normal="", background_color=_SEC, font_size=sp(13))
            self.dict_btn.bind(on_release=lambda *_: self._on_update_dicts())
            self.clear_btn = Button(text="Очистить кэш", background_normal="", background_color=_SEC, font_size=sp(13))
            self.clear_btn.bind(on_release=lambda *_: self._on_clear_cache())
            file_row.add_widget(self.pick_btn)
            file_row.add_widget(self.dict_btn)
            file_row.add_widget(self.clear_btn)
            root.add_widget(file_row)

            self.cache_lbl = Label(
                text="",
                font_size=sp(12),
                color=(0.55, 0.58, 0.62, 1),
                halign="left",
                size_hint_y=None,
                height=dp(22),
            )
            self.cache_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
            root.add_widget(self.cache_lbl)

            # Output dir
            root.add_widget(self._section_title("Папка сохранения"))
            self.out_box = TextInput(
                text=str(self._resolve_initial_out_dir()),
                multiline=False,
                font_size=sp(13),
                size_hint_y=None,
                height=dp(40),
                background_color=(0.043, 0.055, 0.075, 1),
                foreground_color=(0.90, 0.93, 0.95, 1),
                padding=[dp(10), dp(10), dp(10), dp(8)],
            )
            root.add_widget(self.out_box)

            # 3 Presets
            root.add_widget(self._section_title("Пресет (Min-Max — стандарт по умолчанию)"))
            preset_row = GridLayout(cols=3, spacing=dp(6), size_hint_y=None, height=dp(44))
            for pid, short_title in (
                ("minmax", "Min-Max"),
                ("max", "Максимум"),
                ("min", "Минимум"),
            ):
                btn = Button(
                    text=short_title,
                    background_normal="",
                    background_color=_MINMAX if pid == "minmax" else _SEC,
                    font_size=sp(14),
                    bold=True,
                )
                btn.bind(on_release=lambda _b, k=pid: self._select_preset(k))
                self._preset_btns[pid] = btn
                preset_row.add_widget(btn)
            root.add_widget(preset_row)

            self.preset_desc_lbl = Label(
                text=PRESET_DESCRIPTIONS["minmax"],
                font_size=sp(12),
                color=(0.75, 0.80, 0.86, 1),
                halign="left",
                valign="top",
                size_hint_y=None,
                height=dp(58),
            )
            self.preset_desc_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
            root.add_widget(self.preset_desc_lbl)

            # Detail toggles
            root.add_widget(self._section_title("Настройка конкретики и опций"))
            toggles = [
                ("match_profile", "Профиль матча: ранги, тиры Dota+, пати, MVP"),
                ("fetch_ranks", "Докачивать ранги OpenDota (если нет в .dem)"),
                ("fight_kill_feed", "Убийства и байбеки в драках"),
                ("minute_milestones", "Поминутный фарм и урон (lh/dn/xp/dmg)"),
                ("player_breakdowns", "Типы урона и источники золота/XP"),
                ("key_events", "Ключевые события (key_events)"),
                ("position_log", "Позиции героев на карте (pos_grid)"),
                ("compact_v2", "Сжатие Variant B lossless v2 (_v2)"),
                ("gzip", "Сжать результат в .json.gz"),
                ("delete_dem", "Удалять .dem из кэша после парсинга"),
            ]
            for key, caption in toggles:
                row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(8))
                lbl = Label(text=caption, font_size=sp(13), halign="left", valign="middle")
                lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
                sw = Switch(active=False, size_hint_x=None, width=dp(64))
                self._switches[key] = sw
                row.add_widget(lbl)
                row.add_widget(sw)
                root.add_widget(row)
            self._switches["match_profile"].bind(
                active=lambda _s, val: setattr(self._switches["fetch_ranks"], "disabled", not val)
            )

            # Action buttons
            act_row = BoxLayout(spacing=dp(8), size_hint_y=None, height=dp(50))
            self.start_btn = Button(
                text="Скачать и распарсить",
                background_normal="",
                background_color=_ACCENT,
                font_size=sp(15),
                bold=True,
            )
            self.start_btn.bind(on_release=lambda *_: self._on_start())
            self.cancel_btn = Button(
                text="Отмена",
                background_normal="",
                background_color=_SEC,
                font_size=sp(14),
                size_hint_x=0.35,
                disabled=True,
            )
            self.cancel_btn.bind(on_release=lambda *_: self._on_cancel())
            act_row.add_widget(self.start_btn)
            act_row.add_widget(self.cancel_btn)
            root.add_widget(act_row)

            # Progress
            self.status_lbl = Label(
                text="Готов к запуску.",
                font_size=sp(13),
                halign="left",
                size_hint_y=None,
                height=dp(26),
            )
            self.status_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
            root.add_widget(self.status_lbl)

            self.progress = ProgressBar(max=100, value=0, size_hint_y=None, height=dp(14))
            root.add_widget(self.progress)

            self.share_btn = Button(
                text="Поделиться / Скопировать путь",
                background_normal="",
                background_color=_GREEN,
                font_size=sp(14),
                bold=True,
                size_hint_y=None,
                height=dp(44),
                disabled=True,
            )
            self.share_btn.bind(on_release=lambda *_: self._on_share())
            root.add_widget(self.share_btn)

            # Log console
            root.add_widget(self._section_title("Лог выполнения"))
            self.log_box = TextInput(
                text="",
                readonly=True,
                font_size=sp(12),
                size_hint_y=None,
                height=dp(170),
                background_color=(0.043, 0.055, 0.075, 1),
                foreground_color=(0.82, 0.86, 0.90, 1),
            )
            root.add_widget(self.log_box)

            util_row = BoxLayout(spacing=dp(8), size_hint_y=None, height=dp(40))
            self.ai_prompt_btn = Button(
                text="Промпт ИИ",
                background_normal="",
                background_color=_MIN,
                font_size=sp(13),
                disabled=True,
            )
            self.ai_prompt_btn.bind(on_release=lambda *_: self._on_copy_ai_prompt())
            copy_log_btn = Button(
                text="Копировать лог",
                background_normal="",
                background_color=_SEC,
                font_size=sp(13),
            )
            copy_log_btn.bind(on_release=lambda *_: self._on_copy_log())
            util_row.add_widget(self.ai_prompt_btn)
            util_row.add_widget(copy_log_btn)
            root.add_widget(util_row)

            self._select_preset("minmax")
            prefs = load_user_settings()
            self._auto_out_dir_str = str(self._resolve_initial_out_dir())
            saved_out = prefs.get("last_out_dir")
            if isinstance(saved_out, str) and saved_out.strip() and hasattr(self, "out_box"):
                self.out_box.text = saved_out.strip()
            elif hasattr(self, "out_box"):
                self.out_box.text = self._auto_out_dir_str
            if isinstance(prefs.get("delete_dem"), bool):
                self._switches["delete_dem"].active = bool(prefs["delete_dem"])
            self._refresh_cache_label()
            scroll.add_widget(root)
            return scroll

        def _section_title(self, text: str) -> Label:
            lbl = Label(
                text=f"[b]{text}[/b]",
                markup=True,
                font_size=sp(14),
                color=(0.94, 0.72, 0.41, 1),
                halign="left",
                size_hint_y=None,
                height=dp(26),
            )
            lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
            return lbl

        def _resolve_initial_out_dir(self) -> Path:
            dl = get_default_downloads_dir()
            if is_android():
                try:
                    dl.mkdir(parents=True, exist_ok=True)
                    return dl
                except OSError:
                    fallback = Path(self.user_data_dir) / "exports"
                    fallback.mkdir(parents=True, exist_ok=True)
                    return fallback
            return dl

        def _log(self, msg: str) -> None:
            stamp = time.strftime("%H:%M:%S")
            new_text = self.log_box.text + f"[{stamp}] {msg}\n"
            if len(new_text) > 12000:
                new_text = new_text[-10000:]
            self.log_box.text = new_text
            try:
                self.log_box.cursor = (0, len(self.log_box._lines))
            except Exception:
                pass

        def _is_busy(self) -> bool:
            return bool(
                (self._worker and self._worker.is_alive())
                or (self._dict_worker and self._dict_worker.is_alive())
            )

        def _refresh_cache_label(self) -> None:
            if self._cache_dir.exists():
                files = [
                    f
                    for pat in ("*.dem", "*.dem.bz2", "*.dem.zst")
                    for f in self._cache_dir.glob(pat)
                    if f.is_file()
                ]
            else:
                files = []
            mb = sum(f.stat().st_size for f in files) / (1024 * 1024)
            self.cache_lbl.text = f"Кэш реплеев: {len(files)} файл(ов), {mb:.1f} МБ"

        def _select_preset(self, preset_id: str) -> None:
            self._preset_id = preset_id
            opts = build_preset_options(preset_id)
            for pid, btn in self._preset_btns.items():
                if pid == preset_id:
                    btn.background_color = _MINMAX if pid == "minmax" else (_ACCENT if pid == "max" else _MIN)
                else:
                    btn.background_color = _SEC
            self.preset_desc_lbl.text = PRESET_DESCRIPTIONS[preset_id]
            self._switches["match_profile"].active = opts.include_match_profile
            self._switches["fetch_ranks"].active = opts.fetch_ranks
            self._switches["fetch_ranks"].disabled = not opts.include_match_profile
            self._switches["fight_kill_feed"].active = opts.include_fight_kill_feed
            self._switches["minute_milestones"].active = opts.include_minute_milestones
            self._switches["player_breakdowns"].active = opts.include_player_breakdowns
            self._switches["key_events"].active = opts.include_key_events
            self._switches["position_log"].active = opts.include_position_log
            self._switches["compact_v2"].active = opts.ultra_compact_v2
            self._switches["gzip"].active = opts.compress_format == "gzip"
            self._log(f"Пресет: {PRESET_LABELS[preset_id]}")

        def _build_export_options(self) -> ExportOptions:
            base = build_preset_options(self._preset_id)
            mp = self._switches["match_profile"].active
            return replace(
                base,
                include_match_profile=mp,
                fetch_ranks=(mp and self._switches["fetch_ranks"].active),
                include_fight_kill_feed=self._switches["fight_kill_feed"].active,
                include_minute_milestones=self._switches["minute_milestones"].active,
                include_player_breakdowns=self._switches["player_breakdowns"].active,
                include_key_events=self._switches["key_events"].active,
                include_position_log=self._switches["position_log"].active,
                ultra_compact_v2=self._switches["compact_v2"].active,
                compress_format="gzip" if self._switches["gzip"].active else "none",
            )

        def _open_file_picker(self) -> None:
            if open_android_document_picker(
                self._cache_dir,
                on_picked=lambda path: Clock.schedule_once(
                    lambda *_, p=path: (
                        setattr(self.input_box, "text", p),
                        self._log(f"Файл скопирован в кэш: {Path(p).name}"),
                        self._refresh_cache_label(),
                    ),
                    0,
                ),
                on_error=lambda err: Clock.schedule_once(
                    lambda *_, e=err: self._log(f"Ошибка выбора файла: {e}"),
                    0,
                ),
            ):
                return

            start_dir = str(self._resolve_initial_out_dir())
            if not Path(start_dir).exists():
                start_dir = str(Path.cwd())
            box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(8))
            fc = FileChooserListView(path=start_dir, filters=["*.dem", "*.bz2", "*.zst"])
            btn_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
            ok_btn = Button(text="Выбрать", background_normal="", background_color=_ACCENT)
            no_btn = Button(text="Отмена", background_normal="", background_color=_SEC)
            btn_row.add_widget(ok_btn)
            btn_row.add_widget(no_btn)
            box.add_widget(fc)
            box.add_widget(btn_row)
            popup = Popup(title="Выберите .dem файл", content=box, size_hint=(0.95, 0.85))

            def _choose(*_a: Any) -> None:
                if fc.selection:
                    self.input_box.text = fc.selection[0]
                popup.dismiss()

            ok_btn.bind(on_release=_choose)
            no_btn.bind(on_release=lambda *_: popup.dismiss())
            popup.open()

        def _on_clear_cache(self) -> None:
            if self._is_busy():
                self._log("Дождитесь завершения текущей операции.")
                return
            if not self._cache_dir.exists():
                self._log("Кэш уже пуст.")
                return
            cnt = 0
            for item in self._cache_dir.iterdir():
                if item.is_file():
                    item.unlink(missing_ok=True)
                    cnt += 1
                elif item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                    cnt += 1
            self._refresh_cache_label()
            self._log(f"Кэш очищен ({cnt} объектов).")

        def _set_action_buttons(self, busy: bool, *, allow_cancel: bool = False) -> None:
            self.start_btn.disabled = busy
            self.pick_btn.disabled = busy
            self.dict_btn.disabled = busy
            self.clear_btn.disabled = busy
            self.cancel_btn.disabled = not (busy and allow_cancel)

        def _on_paste(self) -> None:
            try:
                from kivy.core.clipboard import Clipboard

                txt = (Clipboard.paste() or "").strip()
                if txt:
                    self.input_box.text = txt
            except Exception as exc:
                self._log(f"Не удалось вставить: {exc}")

        def _on_copy_log(self) -> None:
            try:
                from kivy.core.clipboard import Clipboard

                Clipboard.copy(self.log_box.text or "")
                self.status_lbl.text = "Лог скопирован в буфер."
            except Exception as exc:
                self._log(f"Не удалось скопировать лог: {exc}")

        def _on_copy_ai_prompt(self) -> None:
            prompt = build_ai_coaching_prompt(
                self._last_summary,
                is_compact_v2=self._last_compact_v2,
            )
            try:
                from kivy.core.clipboard import Clipboard

                Clipboard.copy(prompt)
                self.status_lbl.text = "Промпт для ИИ скопирован."
                self._log("Промпт для ИИ скопирован в буфер обмена.")
            except Exception as exc:
                self._log(f"Не удалось скопировать промпт: {exc}")

        def _on_update_dicts(self) -> None:
            if self._is_busy():
                self.status_lbl.text = "Дождитесь завершения текущей операции."
                self._log("Дождитесь завершения текущей операции.")
                return
            self._set_action_buttons(True, allow_cancel=False)
            self.status_lbl.text = "Обновление словарей фраз..."
            self._log("Обновление словарей фраз из Valve GitHub...")

            def _finish(status_msg: str, log_msg: str) -> None:
                self._set_action_buttons(False)
                self.status_lbl.text = status_msg
                self._log(log_msg)

            def _w() -> None:
                from dota_json.dict_updater import update_dictionaries

                try:
                    st = update_dictionaries(
                        log=lambda m: Clock.schedule_once(lambda *_, msg=m: self._log(msg), 0)
                    )
                    done_msg = f"Словари обновлены: chat_wheel={st['chat_wheel_total']} (+{st['chat_wheel_added']})"
                    Clock.schedule_once(lambda *_, msg=done_msg: _finish("Словари обновлены.", msg), 0)
                except Exception as exc:
                    err_msg = f"Ошибка словаря: {exc}"
                    Clock.schedule_once(lambda *_, msg=err_msg: _finish("Ошибка обновления словаря.", msg), 0)

            self._dict_worker = threading.Thread(target=_w, daemon=True)
            self._dict_worker.start()

        def _tick_elapsed(self, _dt: float) -> None:
            if self._started_at is not None and self._worker and self._worker.is_alive():
                elapsed = int(time.monotonic() - self._started_at)
                self.status_lbl.text = f"[{elapsed // 60:02d}:{elapsed % 60:02d}] {self._last_status_msg}"

        def _stop_elapsed_timer(self) -> None:
            if self._timer_ev is not None:
                try:
                    self._timer_ev.cancel()
                except Exception:
                    pass
                self._timer_ev = None

        def _on_start(self) -> None:
            if self._is_busy():
                self.status_lbl.text = "Дождитесь завершения текущей операции."
                self._log("Дождитесь завершения текущей операции.")
                return
            raw = self.input_box.text.strip()
            if not raw:
                self.status_lbl.text = "Введите ID матча или выберите .dem файл."
                self._log("Введите ID матча или выберите .dem файл.")
                return
            out_dir = Path(self.out_box.text.strip() or str(self._resolve_initial_out_dir()))
            opts = self._build_export_options()
            delete_dem = self._switches["delete_dem"].active
            prefs = load_user_settings()
            prefs["last_out_dir"] = str(out_dir)
            prefs["delete_dem"] = bool(delete_dem)
            save_user_settings(prefs)

            self._cancel_event.clear()
            self._started_at = time.monotonic()
            self._last_status_msg = "Подготовка..."
            self._last_output = None
            self._last_summary = None
            self._last_compact_v2 = bool(opts.ultra_compact_v2)
            self._last_share_uri = None
            self._set_action_buttons(True, allow_cancel=True)
            self.share_btn.disabled = True
            self.ai_prompt_btn.disabled = True
            self.progress.value = 0
            self._stop_elapsed_timer()
            self._timer_ev = Clock.schedule_interval(self._tick_elapsed, 1.0)
            self._log(f"Старт: {raw} (пресет {PRESET_LABELS[self._preset_id]})")

            def _progress(stage: str, pct: float | None, msg: str) -> None:
                def _ui(*_a: Any, p: float | None = pct, m: str = msg) -> None:
                    self._last_status_msg = m
                    elapsed = int(time.monotonic() - (self._started_at or time.monotonic()))
                    self.status_lbl.text = f"[{elapsed // 60:02d}:{elapsed % 60:02d}] {m}"
                    if p is not None:
                        self.progress.value = round(p * 100, 1)
                    if p is None:
                        self._log(m)

                Clock.schedule_once(_ui, 0)

            def _worker() -> None:
                try:
                    summary = process_replay(
                        raw,
                        output_dir=out_dir,
                        cache_dir=self._cache_dir,
                        options=opts,
                        delete_dem_after=delete_dem,
                        on_progress=_progress,
                        is_cancelled=self._cancel_event.is_set,
                    )
                    share_uri = publish_to_android_downloads(summary.output_path)
                    Clock.schedule_once(
                        lambda *_, s=summary, u=share_uri: self._on_done(s, u),
                        0,
                    )
                except CancelledError as exc:
                    cancel_msg = f"Отменено: {exc}"
                    Clock.schedule_once(lambda *_, m=cancel_msg: self._on_fail(m), 0)
                except Exception as exc:
                    err_msg = f"Ошибка: {exc}"
                    Clock.schedule_once(lambda *_, m=err_msg: self._on_fail(m), 0)

            self._worker = threading.Thread(target=_worker, daemon=True)
            self._worker.start()

        def _on_done(self, summary: ExportSummary, share_uri: str | None = None) -> None:
            self._stop_elapsed_timer()
            self.progress.value = 100
            self._set_action_buttons(False)
            self._last_output = summary.output_path
            self._last_summary = summary
            self._last_share_uri = share_uri
            self.share_btn.disabled = False
            self.ai_prompt_btn.disabled = False
            self._refresh_cache_label()
            kb = summary.file_size_bytes / 1024
            self.status_lbl.text = f"Готово за {summary.total_seconds:.1f}с • {kb:.1f} КБ"
            if share_uri:
                self._log(f"УСПЕХ: Download/DotaReplayJSON/{summary.output_path.name} ({kb:.1f} КБ)")
            else:
                self._log(f"УСПЕХ: {summary.output_path} ({kb:.1f} КБ)")

        def _on_fail(self, msg: str) -> None:
            self._stop_elapsed_timer()
            self.progress.value = 0
            self._set_action_buttons(False)
            self.status_lbl.text = msg
            self._log(msg)

        def _on_cancel(self) -> None:
            self._cancel_event.set()
            self.cancel_btn.disabled = True
            self.status_lbl.text = "Отмена..."

        def _on_share(self) -> None:
            if self._last_output and self._last_output.exists():
                msg = _share_or_copy_path(self._last_output, share_uri=self._last_share_uri)
                self._log(msg)

    DotaMobileApp().run()
