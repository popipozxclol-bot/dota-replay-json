"""Touch-friendly Kivy mobile UI for Android (and cross-platform mobile testing)."""

from __future__ import annotations

import gzip
import json
import os
import shutil
import threading
import time
from dataclasses import asdict, fields, replace
from pathlib import Path
from typing import Any

from dota_json.mobile_compat import install_mobile_compat

install_mobile_compat()

from dota_json import __version__  # noqa: E402
from dota_json.android_bg_service import summary_from_dict  # noqa: E402
from dota_json.decoder import decode_compact_v2  # noqa: E402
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
from dota_json.parser_engine import ExportOptions, ExportSummary, write_json_file  # noqa: E402
from dota_json.pipeline import process_replay  # noqa: E402
from dota_json.presets import (  # noqa: E402
    PRESET_DESCRIPTIONS,
    PRESET_LABELS,
    build_ai_coaching_prompt,
    build_preset_options,
)

try:
    import zstandard as zstd  # type: ignore
except ImportError:
    zstd = None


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
        post_notif = getattr(Permission, "POST_NOTIFICATIONS", None)
        if post_notif:
            perms.append(post_notif)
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


def _read_json_any_compression(src_path: Path) -> dict[str, Any]:
    low = src_path.name.lower()
    if low.endswith(".gz"):
        with gzip.open(src_path, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    if low.endswith(".zst"):
        if zstd is None:
            raise RuntimeError("Для .json.zst нужен модуль zstandard.")
        with src_path.open("rb") as fh:
            data = zstd.ZstdDecompressor().decompress(fh.read())
        return json.loads(data.decode("utf-8"))
    return json.loads(src_path.read_text(encoding="utf-8"))


_OPTION_GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "Основное",
        [
            ("adaptive_tight", "Строгий адаптивный шаг (1с в драках ↔ 6с/15с/60с)"),
            ("optimize_size", "Оптимизация размера (убрать сырой combat_log и дампы)"),
            ("include_match_profile", "Профиль матча: ранги, тиры Dota+, пати, роли"),
            ("fetch_ranks", "Докачивать ранги OpenDota (если нет в .dem)"),
            ("include_fight_kill_feed", "Хронология убийств и байбеков в драках"),
            ("include_minute_milestones", "Поминутный фарм и урон (lh/dn/xp/hero_dmg)"),
            ("include_player_breakdowns", "Типы урона и источники золота/XP"),
            ("include_key_events", "Ключевые события (БКБ, смоки, байбеки, шрайны)"),
            ("include_position_log", "Позиции героев на карте (position_log / pos_grid)"),
            ("drop_minute_arrays", "Убрать поминутные дубли (*_t_min)"),
            ("minute_only_timeseries", "Только поминутные массивы (без *_t)"),
            ("strip_empty_fields", "Убрать пустые поля (null, \"\", [], {})"),
            ("pretty", "Отступы в JSON (indent=2, файл больше ~2x)"),
        ],
    ),
    (
        "Slim / v2",
        [
            ("ultra_compact_v2", "Сжатие Variant B lossless v2 (_v2, дельты, ключи)"),
            ("slim_event_logs", "Сжать kills_log / purchase_log / runes / buybacks"),
            ("slim_gold_ledger", "Убрать нулевые категории в gold_ledger"),
            ("slim_fights", "Сжать fights и убрать opendota_teamfights"),
            ("compact_user_events", "Сжать user_events (без waypoint_path)"),
            ("compact_vision_and_runes", "Сжать vision_modifiers и runes"),
            ("strip_npc_prefixes", "Сократить префиксы npc_dota_hero_, item_"),
            ("dedup_shared_data", "Убрать дубли (общий timeline_s, варды)"),
            ("compact_tuples", "Табличный вид списков ([время, ...])"),
            ("kills_important_only", "В kills_log только герои, башни, Рошан, Торментор"),
            ("skip_consumable_purchases", "Убрать расходники (варды, TP) из покупок"),
            ("damage_important_only", "В damage / killed только герои и объекты"),
            ("grid_coordinates", "Координаты в сетке 0..256 (//128)"),
            ("delta_pos_grid", "Дельта-кодирование координат"),
            ("sparse_max_hp", "Сжать max_hp_t / max_mana_t в точки изменения"),
            ("keep_net_worth_only", "Из экономики оставить только net_worth_t"),
            ("gold_ledger_final_only", "В gold_ledger оставить только итог"),
            ("drop_economy_arrays", "Убрать всю посекундную экономику"),
            ("drop_player_tech_ids", "Убрать тех. поля (steam_id, lane_pos, reasons)"),
        ],
    ),
    (
        "Фильтры",
        [
            ("include_combat_log", "Включать combat_log"),
            ("adaptive_combat_log", "Контекстный фильтр combat_log (со счётчиком)"),
            ("combat_log_key_only", "Combat Log: только ключевые события"),
            ("combat_log_damage", "Combat Log: урон (DAMAGE)"),
            ("combat_log_heal", "Combat Log: лечение (HEAL)"),
            ("combat_log_modifiers", "Combat Log: баффы и дебаффы"),
            ("combat_log_casts", "Combat Log: касты скиллов/предметов"),
            ("combat_log_heroes_only", "Combat Log: только события героев"),
            ("include_fight_timelines", "Пошаговые таймлайны боёв (fight_timelines)"),
            ("include_hero_visibility", "Видимость героев (hero_visibility_events)"),
            ("include_entity_visibility", "Видимость сущностей"),
            ("include_neutral_creeps", "Нейтральные крипы и стаки"),
            ("include_chat", "Чат, колесо чата и типы"),
            ("include_chat_wheel_dict", "Словарь фраз chat_wheel"),
            ("include_pings", "Пинги на карте, глифы и сканы"),
            ("include_map_lines", "Рисунки на миникарте после горна"),
            ("include_disconnects", "Дисконнекты и реконнекты"),
            ("include_draft", "Пики и баны (draft)"),
            ("adaptive_user_events", "Адаптивный фильтр user_events (±10с)"),
            ("include_courier_snapshots", "Снимки курьеров"),
            ("include_ability_snapshots", "Сырые снимки способностей"),
            ("include_embedded_proto", "Встроенные protobuf (match_details)"),
            ("include_opendota_api", "Метаданные OpenDota API"),
        ],
    ),
    (
        "Аналитика",
        [
            ("include_summary", "Секция summary в начале JSON"),
            ("add_time_strings", "Игровое время MM:SS к событиям"),
            ("resolve_human_names", "Понятные названия героев и предметов"),
            ("add_map_regions", "Регионы карты (gem.region_of)"),
            ("extract_ability_build", "Хронология прокачки скиллов"),
            ("include_analysis_pregame", "Подробно до горна (analysis.pregame)"),
            ("include_analysis_smoke", "Анализ смоков (analysis.smoke)"),
            ("include_analysis_roshan", "Конверсия Рошанов"),
            ("include_analysis_farming", "Маршруты фарма"),
            ("include_analysis_fight_pos", "Позиционка в боях"),
            ("include_key_item_timings", "Тайминги ключевых предметов"),
            ("include_tower_timings", "Тайминги башен и бараков"),
            ("include_laning_summary", "Сводка по лайнингу (0–10 мин)"),
            ("include_vision_summary", "Сводка по вижну (vision_summary)"),
            ("include_uptime_stats", "Статистика состояния (мёртв/база/фулл)"),
            ("include_phase_breakdown", "Разбивка по стадиям (0–10, 10–20...)"),
        ],
    ),
]


def count_option_diffs(opts: ExportOptions, base: ExportOptions) -> int:
    """Count how many ``ExportOptions`` fields differ from ``base``."""
    return sum(1 for f in fields(ExportOptions) if getattr(opts, f.name) != getattr(base, f.name))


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
    from kivy.uix.tabbedpanel import TabbedPanel, TabbedPanelItem
    from kivy.uix.textinput import TextInput
    from kivy.uix.togglebutton import ToggleButton

    Window.clearcolor = (0.055, 0.067, 0.086, 1)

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
            self._options: ExportOptions = build_preset_options("minmax")
            self._cancel_event = threading.Event()
            self._worker: threading.Thread | None = None
            self._dict_worker: threading.Thread | None = None
            self._started_at: float | None = None
            self._timer_ev: Any = None
            self._bg_poll_ev: Any = None
            self._bg_job_id: str | None = None
            self._bg_seen_logs: int = 0
            self._last_status_msg: str = "Обработка..."
            self._last_output: Path | None = None
            self._last_summary: ExportSummary | None = None
            self._last_compact_v2: bool = True
            self._last_share_uri: str | None = None
            self._cache_dir = get_default_cache_dir()
            self._status_path = self._cache_dir / "bg_job_status.json"
            self._cancel_path = self._cache_dir / "bg_job_cancel.flag"
            self._out_dir_str: str = ""
            self._auto_out_dir_str: str = ""
            self._preset_btns: dict[str, Button] = {}

        def on_pause(self) -> bool:
            return True

        def on_resume(self) -> None:
            self._refresh_cache_label()
            if self._bg_job_id is not None:
                self._poll_bg_status(0.0)
            elif not self._is_busy() and self._out_dir_str == self._auto_out_dir_str:
                new_dl = str(self._resolve_initial_out_dir())
                if new_dl != self._auto_out_dir_str:
                    self._out_dir_str = new_dl
                    self._auto_out_dir_str = new_dl

        def build(self) -> ScrollView:
            _request_android_permissions()
            scroll = ScrollView(do_scroll_x=False, bar_width=dp(5))
            root = BoxLayout(
                orientation="vertical",
                padding=[dp(14), dp(14), dp(14), dp(24)],
                spacing=dp(9),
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
                height=dp(50),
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

            file_row = BoxLayout(spacing=dp(8), size_hint_y=None, height=dp(40))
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
                height=dp(20),
            )
            self.cache_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
            root.add_widget(self.cache_lbl)

            # 3 Presets + compact Settings modal button
            root.add_widget(self._section_title("Пресет и настройки"))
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

            self.mode_badge_lbl = Label(
                text="",
                font_size=sp(12),
                color=(0.94, 0.72, 0.41, 1),
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(22),
            )
            self.mode_badge_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
            root.add_widget(self.mode_badge_lbl)

            self.preset_desc_lbl = Label(
                text=PRESET_DESCRIPTIONS["minmax"],
                font_size=sp(12),
                color=(0.75, 0.80, 0.86, 1),
                halign="left",
                valign="top",
                size_hint_y=None,
                height=dp(48),
            )
            self.preset_desc_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
            root.add_widget(self.preset_desc_lbl)

            self.settings_btn = Button(
                text="Настроить подробно (4 вкладки: все 45+ параметров)...",
                background_normal="",
                background_color=_MIN,
                font_size=sp(13),
                bold=True,
                size_hint_y=None,
                height=dp(42),
            )
            self.settings_btn.bind(on_release=lambda *_: self._open_settings_modal())
            root.add_widget(self.settings_btn)

            # Only 2 key operational toggles on main screen
            self.bg_switch = self._add_switch_row(root, "Работа в фоне (сервис + уведомление)", active=is_android())
            self.del_switch = self._add_switch_row(root, "Удалять .dem из кэша после парсинга", active=False)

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
                height=dp(160),
                background_color=(0.043, 0.055, 0.075, 1),
                foreground_color=(0.82, 0.86, 0.90, 1),
            )
            root.add_widget(self.log_box)

            util_row = BoxLayout(spacing=dp(6), size_hint_y=None, height=dp(40))
            self.ai_prompt_btn = Button(
                text="Промпт ИИ",
                background_normal="",
                background_color=_MIN,
                font_size=sp(13),
                disabled=True,
            )
            self.ai_prompt_btn.bind(on_release=lambda *_: self._on_copy_ai_prompt())
            self.decode_btn = Button(
                text="Декодировать v2",
                background_normal="",
                background_color=_SEC,
                font_size=sp(13),
            )
            self.decode_btn.bind(on_release=lambda *_: self._on_decode_v2())
            copy_log_btn = Button(
                text="Копировать лог",
                background_normal="",
                background_color=_SEC,
                font_size=sp(13),
            )
            copy_log_btn.bind(on_release=lambda *_: self._on_copy_log())
            util_row.add_widget(self.ai_prompt_btn)
            util_row.add_widget(self.decode_btn)
            util_row.add_widget(copy_log_btn)
            root.add_widget(util_row)

            self._init_persisted_state()
            self._refresh_cache_label()
            scroll.add_widget(root)
            return scroll

        def _add_switch_row(self, parent: BoxLayout, caption: str, *, active: bool) -> Switch:
            row = BoxLayout(size_hint_y=None, height=dp(38), spacing=dp(8))
            lbl = Label(text=caption, font_size=sp(13), halign="left", valign="middle")
            lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
            sw = Switch(active=active, size_hint_x=None, width=dp(64))
            row.add_widget(lbl)
            row.add_widget(sw)
            parent.add_widget(row)
            return sw

        def _section_title(self, text: str) -> Label:
            lbl = Label(
                text=f"[b]{text}[/b]",
                markup=True,
                font_size=sp(14),
                color=(0.94, 0.72, 0.41, 1),
                halign="left",
                size_hint_y=None,
                height=dp(24),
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

        def _init_persisted_state(self) -> None:
            prefs = load_user_settings()
            self._auto_out_dir_str = str(self._resolve_initial_out_dir())
            saved_out = prefs.get("last_out_dir")
            self._out_dir_str = saved_out.strip() if isinstance(saved_out, str) and saved_out.strip() else self._auto_out_dir_str
            if isinstance(prefs.get("delete_dem"), bool):
                self.del_switch.active = bool(prefs["delete_dem"])
            if isinstance(prefs.get("bg_mode"), bool):
                self.bg_switch.active = bool(prefs["bg_mode"])

            pid = str(prefs.get("mobile_preset_id") or "minmax")
            if pid not in PRESET_LABELS:
                pid = "minmax"
            self._preset_id = pid
            base = build_preset_options(pid)
            saved_opts = prefs.get("mobile_custom_options")
            if isinstance(saved_opts, dict):
                valid = {f.name for f in fields(ExportOptions)}
                self._options = replace(base, **{k: v for k, v in saved_opts.items() if k in valid})
            else:
                self._options = base
            self._sync_preset_visuals(log_change=False)

        def _save_mobile_prefs(self) -> None:
            prefs = load_user_settings()
            prefs["last_out_dir"] = self._out_dir_str or self._auto_out_dir_str
            prefs["delete_dem"] = bool(self.del_switch.active)
            prefs["bg_mode"] = bool(self.bg_switch.active)
            prefs["mobile_preset_id"] = self._preset_id
            prefs["mobile_custom_options"] = asdict(self._options)
            save_user_settings(prefs)

        def _sync_preset_visuals(self, *, log_change: bool = True) -> None:
            for pid, btn in self._preset_btns.items():
                if pid == self._preset_id:
                    btn.background_color = _MINMAX if pid == "minmax" else (_ACCENT if pid == "max" else _MIN)
                else:
                    btn.background_color = _SEC
            self.preset_desc_lbl.text = PRESET_DESCRIPTIONS[self._preset_id]
            diffs = count_option_diffs(self._options, build_preset_options(self._preset_id))
            comp = self._options.compress_format
            comp_txt = f" • {comp.upper()}" if comp != "none" else ""
            if diffs == 0:
                self.mode_badge_lbl.text = f"Режим: {PRESET_LABELS[self._preset_id]}{comp_txt}"
            else:
                self.mode_badge_lbl.text = f"Режим: Свой (от {PRESET_LABELS[self._preset_id]}, изм. {diffs}){comp_txt}"
            if log_change:
                self._log(f"Пресет: {PRESET_LABELS[self._preset_id]}")

        def _select_preset(self, preset_id: str) -> None:
            self._preset_id = preset_id
            self._options = build_preset_options(preset_id)
            self._sync_preset_visuals(log_change=True)
            self._save_mobile_prefs()

        def _build_export_options(self) -> ExportOptions:
            return replace(self._options)

        def _open_settings_modal(self) -> None:
            if self._is_busy():
                self._log("Дождитесь завершения текущей операции.")
                return

            draft: dict[str, Any] = asdict(self._options)
            sw_map: dict[str, Switch] = {}

            wrapper = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(8))
            tabs = TabbedPanel(do_default_tab=False, tab_height=dp(38), tab_width=dp(82))

            # Tab helpers
            def _make_scroll_box() -> tuple[ScrollView, BoxLayout]:
                sv = ScrollView(do_scroll_x=False, bar_width=dp(4))
                bx = BoxLayout(orientation="vertical", spacing=dp(6), padding=[dp(4), dp(6)], size_hint_y=None)
                bx.bind(minimum_height=bx.setter("height"))
                sv.add_widget(bx)
                return sv, bx

            def _add_opt_switch(parent: BoxLayout, key: str, caption: str) -> Switch:
                row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(8))
                lbl = Label(text=caption, font_size=sp(12.5), halign="left", valign="middle")
                lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
                sw = Switch(active=bool(draft.get(key, False)), size_hint_x=None, width=dp(62))
                sw.bind(active=lambda _s, val, k=key: draft.__setitem__(k, bool(val)))
                sw_map[key] = sw
                row.add_widget(lbl)
                row.add_widget(sw)
                parent.add_widget(row)
                return sw

            out_input_ref: list[TextInput] = []

            for tab_title, items in _OPTION_GROUPS:
                tab_item = TabbedPanelItem(text=tab_title)
                sv, bx = _make_scroll_box()

                if tab_title == "Основное":
                    bx.add_widget(self._section_title("Папка сохранения"))
                    out_in = TextInput(
                        text=self._out_dir_str,
                        multiline=False,
                        font_size=sp(12.5),
                        size_hint_y=None,
                        height=dp(38),
                        background_color=(0.043, 0.055, 0.075, 1),
                        foreground_color=(0.90, 0.93, 0.95, 1),
                        padding=[dp(8), dp(8), dp(8), dp(8)],
                    )
                    out_input_ref.append(out_in)
                    bx.add_widget(out_in)

                    bx.add_widget(self._section_title("Сжатие файла"))
                    comp_row = GridLayout(cols=3, spacing=dp(4), size_hint_y=None, height=dp(36))
                    for cid, clabel in (("none", ".json"), ("gzip", ".json.gz"), ("zstd", ".json.zst")):
                        tb = ToggleButton(
                            text=clabel,
                            group="mob_compress",
                            allow_no_selection=False,
                            state="down" if draft["compress_format"] == cid else "normal",
                            font_size=sp(12.5),
                        )
                        tb.bind(
                            state=lambda _b, st, v=cid: draft.__setitem__("compress_format", v) if st == "down" else None
                        )
                        comp_row.add_widget(tb)
                    bx.add_widget(comp_row)

                    bx.add_widget(self._section_title("Шаг графиков (ХП / мана / позиции)"))
                    step_row = GridLayout(cols=3, spacing=dp(4), size_hint_y=None, height=dp(72))
                    cur_step = "auto" if draft["adaptive_timeseries"] else str(draft["sample_interval_s"])
                    for sid, slabel in (
                        ("auto", "Авто 1↔60с"),
                        ("1", "1 сек"),
                        ("5", "5 сек"),
                        ("10", "10 сек"),
                        ("30", "30 сек"),
                        ("60", "60 сек"),
                    ):
                        tb = ToggleButton(
                            text=slabel,
                            group="mob_step",
                            allow_no_selection=False,
                            state="down" if cur_step == sid else "normal",
                            font_size=sp(12),
                        )

                        def _on_step(_b: object, st: str, val: str = sid) -> None:
                            if st != "down":
                                return
                            if val == "auto":
                                draft["adaptive_timeseries"] = True
                            else:
                                draft["adaptive_timeseries"] = False
                                draft["sample_interval_s"] = int(val)

                        tb.bind(state=_on_step)
                        step_row.add_widget(tb)
                    bx.add_widget(step_row)

                for key, caption in items:
                    _add_opt_switch(bx, key, caption)

                if tab_title == "Основное" and "include_match_profile" in sw_map and "fetch_ranks" in sw_map:
                    sw_map["fetch_ranks"].disabled = not sw_map["include_match_profile"].active
                    sw_map["include_match_profile"].bind(
                        active=lambda _s, val: setattr(sw_map["fetch_ranks"], "disabled", not val)
                    )

                tab_item.add_widget(sv)
                tabs.add_widget(tab_item)

            wrapper.add_widget(tabs)

            btn_row = BoxLayout(spacing=dp(8), size_hint_y=None, height=dp(44))
            reset_btn = Button(
                text=f"Сброс к {PRESET_LABELS[self._preset_id].split(' ')[0]}",
                background_normal="",
                background_color=_SEC,
                font_size=sp(13),
            )
            save_btn = Button(
                text="Готово",
                background_normal="",
                background_color=_GREEN,
                font_size=sp(14),
                bold=True,
            )
            btn_row.add_widget(reset_btn)
            btn_row.add_widget(save_btn)
            wrapper.add_widget(btn_row)

            popup = Popup(title="Настройки экспорта", content=wrapper, size_hint=(0.96, 0.92))

            def _do_reset(*_a: object) -> None:
                self._options = build_preset_options(self._preset_id)
                self._sync_preset_visuals(log_change=False)
                self._save_mobile_prefs()
                popup.dismiss()
                self._open_settings_modal()

            def _do_save(*_a: object) -> None:
                if not draft.get("include_match_profile", True):
                    draft["fetch_ranks"] = False
                if out_input_ref:
                    txt = out_input_ref[0].text.strip()
                    if txt:
                        self._out_dir_str = txt
                valid = {f.name for f in fields(ExportOptions)}
                self._options = ExportOptions(**{k: v for k, v in draft.items() if k in valid})
                self._sync_preset_visuals(log_change=False)
                self._save_mobile_prefs()
                popup.dismiss()

            reset_btn.bind(on_release=_do_reset)
            save_btn.bind(on_release=_do_save)
            popup.open()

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
                or (self._bg_job_id is not None)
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

        def _set_action_buttons(self, busy: bool, *, allow_cancel: bool = False) -> None:
            self.start_btn.disabled = busy
            self.pick_btn.disabled = busy
            self.dict_btn.disabled = busy
            self.clear_btn.disabled = busy
            self.settings_btn.disabled = busy
            self.decode_btn.disabled = busy
            self.cancel_btn.disabled = not (busy and allow_cancel)

        def _open_file_picker(self, *, on_selected: Any = None, filters: list[str] | None = None, title: str = "Выберите .dem файл") -> None:
            if open_android_document_picker(
                self._cache_dir,
                on_picked=lambda path: Clock.schedule_once(
                    lambda *_, p=path: (
                        on_selected(p)
                        if on_selected
                        else (
                            setattr(self.input_box, "text", p),
                            self._log(f"Файл скопирован в кэш: {Path(p).name}"),
                            self._refresh_cache_label(),
                        )
                    ),
                    0,
                ),
                on_error=lambda err: Clock.schedule_once(
                    lambda *_, e=err: self._log(f"Ошибка выбора файла: {e}"),
                    0,
                ),
            ):
                return

            start_dir = self._out_dir_str or str(self._resolve_initial_out_dir())
            if not Path(start_dir).exists():
                start_dir = str(Path.cwd())
            box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(8))
            fc = FileChooserListView(path=start_dir, filters=filters or ["*.dem", "*.bz2", "*.zst"])
            btn_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
            ok_btn = Button(text="Выбрать", background_normal="", background_color=_ACCENT)
            no_btn = Button(text="Отмена", background_normal="", background_color=_SEC)
            btn_row.add_widget(ok_btn)
            btn_row.add_widget(no_btn)
            box.add_widget(fc)
            box.add_widget(btn_row)
            popup = Popup(title=title, content=box, size_hint=(0.95, 0.85))

            def _choose(*_a: Any) -> None:
                if fc.selection:
                    if on_selected:
                        on_selected(fc.selection[0])
                    else:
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

        def _on_decode_v2(self) -> None:
            if self._is_busy():
                self._log("Дождитесь завершения текущей операции.")
                return

            def _picked(path_str: str) -> None:
                src_path = Path(path_str)
                out_dir = Path(self._out_dir_str or str(self._resolve_initial_out_dir()))
                self._set_action_buttons(True, allow_cancel=False)
                self.status_lbl.text = f"Декодирование {src_path.name}..."
                self._log(f"Декодирование compact_v2: {src_path.name}")

                def _w() -> None:
                    try:
                        raw = _read_json_any_compression(src_path)
                        decoded = decode_compact_v2(raw)
                        stem = src_path.name
                        for ext in (".json.gz", ".json.zst", ".json"):
                            if stem.lower().endswith(ext):
                                stem = stem[: -len(ext)]
                                break
                        out_path, sz = write_json_file(
                            decoded,
                            out_dir / f"{stem}_decoded.json",
                            pretty=self._options.pretty,
                            compress_format="none",
                        )
                        share_uri = publish_to_android_downloads(out_path)
                        Clock.schedule_once(
                            lambda *_, p=out_path, s=sz, u=share_uri: self._on_decode_done(p, s, u),
                            0,
                        )
                    except Exception as exc:
                        Clock.schedule_once(lambda *_, e=str(exc): self._on_fail(f"Ошибка декодирования: {e}"), 0)

                self._dict_worker = threading.Thread(target=_w, daemon=True)
                self._dict_worker.start()

            self._open_file_picker(
                on_selected=_picked,
                filters=["*.json", "*.gz", "*.zst"],
                title="Выберите compact_v2 JSON",
            )

        def _on_decode_done(self, out_path: Path, size_b: int, share_uri: str | None) -> None:
            self._set_action_buttons(False)
            self._last_output = out_path
            self._last_share_uri = share_uri
            self.share_btn.disabled = False
            kb = size_b / 1024
            self.status_lbl.text = f"Декодирован: {out_path.name} ({kb:.1f} КБ)"
            self._log(f"УСПЕХ декодирования: {out_path} ({kb:.1f} КБ)")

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
            if self._started_at is not None and (self._worker and self._worker.is_alive() or self._bg_job_id):
                elapsed = int(time.monotonic() - self._started_at)
                self.status_lbl.text = f"[{elapsed // 60:02d}:{elapsed % 60:02d}] {self._last_status_msg}"

        def _stop_timers(self) -> None:
            for attr in ("_timer_ev", "_bg_poll_ev"):
                ev = getattr(self, attr, None)
                if ev is not None:
                    try:
                        ev.cancel()
                    except Exception:
                        pass
                    setattr(self, attr, None)

        def _start_android_bg_service(self, raw: str, out_dir: Path, opts: ExportOptions, delete_dem: bool) -> bool:
            if not is_android():
                return False
            try:
                from jnius import autoclass  # type: ignore[import-not-found]

                PythonActivity = autoclass("org.kivy.android.PythonActivity")
                activity = PythonActivity.mActivity
                pkg = str(activity.getPackageName())
                ServiceCls = autoclass(f"{pkg}.ServiceReplaybg")

                self._cache_dir.mkdir(parents=True, exist_ok=True)
                self._cancel_path.unlink(missing_ok=True)
                self._status_path.unlink(missing_ok=True)

                job_id = f"{int(time.time() * 1000)}"
                job_path = self._cache_dir / "bg_job.json"
                job_spec = {
                    "job_id": job_id,
                    "raw_input": raw,
                    "output_dir": str(out_dir),
                    "cache_dir": str(self._cache_dir),
                    "status_path": str(self._status_path),
                    "cancel_path": str(self._cancel_path),
                    "delete_dem": delete_dem,
                    "options": asdict(opts),
                }
                job_path.write_text(json.dumps(job_spec, ensure_ascii=False), encoding="utf-8")

                ServiceCls.start(activity, str(job_path))
                self._bg_job_id = job_id
                self._bg_seen_logs = 0
                self._bg_poll_ev = Clock.schedule_interval(self._poll_bg_status, 0.4)
                return True
            except Exception as exc:
                self._bg_job_id = None
                self._log(f"Фоновый сервис недоступен ({exc}), запуск внутри приложения...")
                return False

        def _poll_bg_status(self, _dt: float) -> None:
            if self._bg_job_id is None or not self._status_path.exists():
                return
            try:
                data = json.loads(self._status_path.read_text(encoding="utf-8"))
            except Exception:
                return
            if data.get("job_id") != self._bg_job_id:
                return

            lines = data.get("log_lines") or []
            if len(lines) > self._bg_seen_logs:
                for ln in lines[self._bg_seen_logs :]:
                    new_text = self.log_box.text + f"{ln}\n"
                    self.log_box.text = new_text[-10000:] if len(new_text) > 12000 else new_text
                self._bg_seen_logs = len(lines)

            msg = str(data.get("msg") or "")
            if msg:
                self._last_status_msg = msg
                elapsed = int(time.monotonic() - (self._started_at or time.monotonic()))
                self.status_lbl.text = f"[{elapsed // 60:02d}:{elapsed % 60:02d}] {msg}"
            pct = data.get("pct")
            if isinstance(pct, (int, float)):
                self.progress.value = round(float(pct) * 100, 1)

            state = str(data.get("state") or "running")
            if state == "done" and isinstance(data.get("summary"), dict):
                self._bg_job_id = None
                summary = summary_from_dict(data["summary"])
                self._on_done(summary, data.get("share_uri"))
            elif state in ("cancelled", "error"):
                self._bg_job_id = None
                self._on_fail(msg or str(data.get("error") or "Ошибка"))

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
            out_dir = Path(self._out_dir_str or str(self._resolve_initial_out_dir()))
            opts = self._build_export_options()
            delete_dem = self.del_switch.active
            self._save_mobile_prefs()

            self._cancel_event.clear()
            self._cancel_path.unlink(missing_ok=True)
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
            self._stop_timers()
            self._timer_ev = Clock.schedule_interval(self._tick_elapsed, 1.0)
            self._log(f"Старт: {raw} (пресет {PRESET_LABELS[self._preset_id]})")

            if self.bg_switch.active and self._start_android_bg_service(raw, out_dir, opts, delete_dem):
                self._log("Работа передана фоновому Android-сервису (можно свернуть приложение).")
                return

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
            self._stop_timers()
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
            self._stop_timers()
            self.progress.value = 0
            self._set_action_buttons(False)
            self.status_lbl.text = msg
            self._log(msg)

        def _on_cancel(self) -> None:
            self._cancel_event.set()
            try:
                self._cache_dir.mkdir(parents=True, exist_ok=True)
                self._cancel_path.write_text("1", encoding="utf-8")
            except OSError:
                pass
            self.cancel_btn.disabled = True
            self.status_lbl.text = "Отмена..."

        def _on_share(self) -> None:
            if self._last_output and self._last_output.exists():
                msg = _share_or_copy_path(self._last_output, share_uri=self._last_share_uri)
                self._log(msg)

    DotaMobileApp().run()
