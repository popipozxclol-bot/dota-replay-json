"""Dark-themed tabbed Tkinter desktop GUI for Dota 2 replay -> JSON conversion."""

from __future__ import annotations

import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from dota_json import __version__
from dota_json.fetcher import DEFAULT_DOWNLOADS_DIR, CancelledError
from dota_json.mobile_compat import get_default_cache_dir, load_user_settings, save_user_settings
from dota_json.parser_engine import ExportOptions, ExportSummary
from dota_json.pipeline import process_replay
from dota_json.presets import PRESET_DESCRIPTIONS, build_ai_coaching_prompt, build_preset_options

_UI_FONT = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
_MONO_FONT = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"

_BG = "#0e1116"
_CARD = "#161b22"
_INPUT_BG = "#0b0e13"
_BORDER = "#2a3240"
_FG = "#e6edf3"
_MUTED = "#8b949e"
_ACCENT = "#d6402e"
_ACCENT_HOVER = "#ea523f"
_SUCCESS = "#2ea043"
_BTN_SEC = "#21262d"

_INTERVAL_CHOICES: dict[str, int] = {
    "1 сек (полный)": 1,
    "5 сек": 5,
    "10 сек": 10,
    "30 сек": 30,
    "1 мин (60 сек)": 60,
}

_COMPRESS_CHOICES: dict[str, str] = {
    "Без сжатия (.json)": "none",
    "GZIP (.json.gz)": "gzip",
    "Zstandard (.json.zst)": "zstd",
}


class DotaReplayApp:
    """Desktop window for converting Dota 2 match IDs / replays to configurable JSON."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"Dota 2 Replay → Detailed JSON v{__version__}")
        self.root.geometry("1020x900")
        self.root.minsize(900, 780)
        self.root.configure(bg=_BG)

        self._cache_dir = get_default_cache_dir()
        self._events: queue.Queue[tuple[str, object]] = queue.Queue()
        self._cancel_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._dict_worker: threading.Thread | None = None
        self._started_at: float | None = None
        self._last_pct: float | None = None
        self._last_output_path: Path | None = None
        self._last_summary: ExportSummary | None = None
        self._last_compact_v2: bool = True
        self._last_stage: str = ""
        self._active_preset: str = "minmax"
        self._applying_preset: bool = False
        self._preset_btns: dict[str, tk.Button] = {}
        self._cl_child_checks: list[tk.Checkbutton] = []
        self._in_tray: bool = False
        self._quitting: bool = False
        self._tray_icon: object = None
        self._tk_icon_photo: object = None

        self._init_vars()
        self._configure_styles()
        self._apply_window_icon()
        self._build_ui()
        self._apply_preset_minmax()
        self._load_persisted_prefs()
        self._refresh_cache_label()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_window)
        self.root.bind("<Unmap>", self._on_window_unmap)
        self.root.after(100, self._poll_events)

    def _init_vars(self) -> None:
        self.input_var = tk.StringVar()
        self.out_dir_var = tk.StringVar(value=str(DEFAULT_DOWNLOADS_DIR))
        self.var_minimize_to_tray = tk.BooleanVar(value=False)

        # Section 1: Compression & sampling
        self.var_optimize = tk.BooleanVar(value=False)
        self.var_adaptive_series = tk.BooleanVar(value=False)
        self.var_adaptive_tight = tk.BooleanVar(value=False)
        self.var_interval_label = tk.StringVar(value="1 сек (полный)")
        self.var_compress_label = tk.StringVar(value="Без сжатия (.json)")
        self.var_position_log = tk.BooleanVar(value=True)
        self.var_drop_minute = tk.BooleanVar(value=False)
        self.var_minute_only = tk.BooleanVar(value=False)
        self.var_strip_empty = tk.BooleanVar(value=False)
        self.var_pretty = tk.BooleanVar(value=False)
        self.var_delete_dem = tk.BooleanVar(value=False)

        # Section 2: Combat log
        self.var_combat_log = tk.BooleanVar(value=True)
        self.var_adaptive_log = tk.BooleanVar(value=False)
        self.var_adaptive_ue = tk.BooleanVar(value=False)
        self.var_cl_key_only = tk.BooleanVar(value=False)
        self.var_cl_damage = tk.BooleanVar(value=True)
        self.var_cl_heal = tk.BooleanVar(value=True)
        self.var_cl_modifiers = tk.BooleanVar(value=True)
        self.var_cl_casts = tk.BooleanVar(value=True)
        self.var_cl_heroes_only = tk.BooleanVar(value=False)

        # Section 3: Replay blocks
        self.var_timelines = tk.BooleanVar(value=True)
        self.var_hero_vis = tk.BooleanVar(value=True)
        self.var_entity_vis = tk.BooleanVar(value=True)
        self.var_neutrals = tk.BooleanVar(value=True)
        self.var_chat = tk.BooleanVar(value=True)
        self.var_pings = tk.BooleanVar(value=True)
        self.var_map_lines = tk.BooleanVar(value=True)
        self.var_disconnects = tk.BooleanVar(value=True)
        self.var_draft = tk.BooleanVar(value=True)
        self.var_cw_dict = tk.BooleanVar(value=True)
        self.var_courier_snaps = tk.BooleanVar(value=True)
        self.var_ability_snaps = tk.BooleanVar(value=True)
        self.var_embedded_proto = tk.BooleanVar(value=True)
        self.var_opendota = tk.BooleanVar(value=True)

        # Section 4: Enrichments & analysis
        self.var_summary = tk.BooleanVar(value=True)
        self.var_time_strings = tk.BooleanVar(value=True)
        self.var_human_names = tk.BooleanVar(value=True)
        self.var_map_regions = tk.BooleanVar(value=True)
        self.var_ability_build = tk.BooleanVar(value=True)
        self.var_an_pregame = tk.BooleanVar(value=True)
        self.var_an_smoke = tk.BooleanVar(value=True)
        self.var_an_roshan = tk.BooleanVar(value=True)
        self.var_an_farming = tk.BooleanVar(value=True)
        self.var_an_fight_pos = tk.BooleanVar(value=True)

        # Section 5: Advanced analytics
        self.var_key_items = tk.BooleanVar(value=True)
        self.var_tower_timings = tk.BooleanVar(value=True)
        self.var_laning = tk.BooleanVar(value=True)
        self.var_vision_summary = tk.BooleanVar(value=True)
        self.var_uptime = tk.BooleanVar(value=True)
        self.var_phases = tk.BooleanVar(value=True)

        # Section 6: Ultra-Slim / Lossless optimizations
        self.var_slim_logs = tk.BooleanVar(value=False)
        self.var_kills_important = tk.BooleanVar(value=False)
        self.var_skip_consumables = tk.BooleanVar(value=False)
        self.var_slim_ledger = tk.BooleanVar(value=False)
        self.var_slim_fights = tk.BooleanVar(value=False)
        self.var_compact_ue = tk.BooleanVar(value=False)
        self.var_compact_vis_runes = tk.BooleanVar(value=False)
        self.var_grid_coords = tk.BooleanVar(value=False)
        self.var_delta_pos = tk.BooleanVar(value=False)
        self.var_strip_prefixes = tk.BooleanVar(value=False)
        self.var_dedup_shared = tk.BooleanVar(value=False)
        self.var_sparse_max_hp = tk.BooleanVar(value=False)
        self.var_compact_tuples = tk.BooleanVar(value=False)
        self.var_drop_economy = tk.BooleanVar(value=False)
        self.var_keep_nw_only = tk.BooleanVar(value=False)
        self.var_gl_final_only = tk.BooleanVar(value=False)
        self.var_drop_tech_ids = tk.BooleanVar(value=False)
        self.var_damage_important = tk.BooleanVar(value=False)
        self.var_fight_kill_feed = tk.BooleanVar(value=False)
        self.var_minute_milestones = tk.BooleanVar(value=False)
        self.var_player_breakdowns = tk.BooleanVar(value=False)
        self.var_key_events = tk.BooleanVar(value=False)
        self.var_match_profile = tk.BooleanVar(value=True)
        self.var_fetch_ranks = tk.BooleanVar(value=True)
        self.var_compact_v2 = tk.BooleanVar(value=True)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "Dota.Horizontal.TProgressbar",
            troughcolor=_INPUT_BG,
            background=_ACCENT,
            bordercolor=_BORDER,
            lightcolor=_ACCENT,
            darkcolor=_ACCENT,
            thickness=14,
        )
        style.configure("Dota.TNotebook", background=_BG, borderwidth=0)
        style.configure(
            "Dota.TNotebook.Tab",
            background=_BTN_SEC,
            foreground=_MUTED,
            padding=(12, 6),
            font=(_UI_FONT, 9, "bold"),
        )
        style.map(
            "Dota.TNotebook.Tab",
            background=[("selected", _CARD)],
            foreground=[("selected", _FG)],
        )
        style.configure(
            "Dota.TCombobox",
            fieldbackground=_INPUT_BG,
            background=_BTN_SEC,
            foreground=_FG,
            arrowcolor=_FG,
            bordercolor=_BORDER,
        )
        style.map(
            "Dota.TCombobox",
            fieldbackground=[("readonly", _INPUT_BG)],
            foreground=[("readonly", _FG)],
            selectbackground=[("readonly", _INPUT_BG)],
            selectforeground=[("readonly", _FG)],
        )

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=_BG, padx=18, pady=14)
        outer.pack(fill="both", expand=True)

        # Header
        header = tk.Frame(outer, bg=_BG)
        header.pack(fill="x", pady=(0, 10))
        header_left = tk.Frame(header, bg=_BG)
        header_left.pack(side="left", fill="x", expand=True)
        tk.Label(
            header_left,
            text=f"Dota 2 Replay → Detailed JSON v{__version__}",
            font=(_UI_FONT, 17, "bold"),
            fg=_FG,
            bg=_BG,
        ).pack(anchor="w")
        tk.Label(
            header_left,
            text="Введите ID матча (или несколько через запятую) — приложение скачает реплеи и сохранит JSON",
            font=(_UI_FONT, 9),
            fg=_MUTED,
            bg=_BG,
        ).pack(anchor="w", pady=(2, 0))

        header_right = tk.Frame(header, bg=_BG)
        header_right.pack(side="right", anchor="ne")
        self.tray_btn = self._make_button(
            header_right, "Свернуть в трей", self._hide_to_tray, bg=_BTN_SEC, padx=10, pady=4
        )
        self.tray_btn.pack(anchor="e")
        tk.Checkbutton(
            header_right,
            text="Сворачивать в трей",
            variable=self.var_minimize_to_tray,
            command=lambda: self._save_persisted_prefs(),
            bg=_BG,
            fg=_MUTED,
            selectcolor=_INPUT_BG,
            activebackground=_BG,
            activeforeground=_FG,
            font=(_UI_FONT, 8),
        ).pack(anchor="e", pady=(2, 0))

        # Input card
        input_card = tk.Frame(
            outer, bg=_CARD, highlightbackground=_BORDER, highlightthickness=1, padx=14, pady=10
        )
        input_card.pack(fill="x", pady=(0, 10))

        tk.Label(
            input_card,
            text="ID матча Dota 2 (или ссылки через запятую / путь к .dem)",
            font=("Segoe UI", 9, "bold"),
            fg=_FG,
            bg=_CARD,
        ).pack(anchor="w")

        row1 = tk.Frame(input_card, bg=_CARD)
        row1.pack(fill="x", pady=(4, 8))
        self.input_entry = tk.Entry(
            row1,
            textvariable=self.input_var,
            font=("Segoe UI", 11),
            bg=_INPUT_BG,
            fg=_FG,
            insertbackground=_FG,
            relief="flat",
            highlightbackground=_BORDER,
            highlightthickness=1,
        )
        self.input_entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        self.input_entry.bind("<Return>", lambda _e: self._on_start())
        self.input_entry.focus_set()
        self._make_button(row1, "Вставить", self._on_paste_input, bg=_BTN_SEC).pack(
            side="right", padx=(6, 0)
        )
        self._make_button(row1, "Выбрать .dem...", self._on_browse_dem, bg=_BTN_SEC).pack(
            side="right"
        )

        row2 = tk.Frame(input_card, bg=_CARD)
        row2.pack(fill="x")
        tk.Label(
            row2,
            text="Папка:",
            font=("Segoe UI", 9, "bold"),
            fg=_FG,
            bg=_CARD,
        ).pack(side="left", padx=(0, 8))
        self.out_entry = tk.Entry(
            row2,
            textvariable=self.out_dir_var,
            font=("Segoe UI", 9),
            bg=_INPUT_BG,
            fg=_FG,
            insertbackground=_FG,
            relief="flat",
            highlightbackground=_BORDER,
            highlightthickness=1,
        )
        self.out_entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))
        self._make_button(row2, "Обзор...", self._on_browse_out, bg=_BTN_SEC).pack(
            side="left", padx=(0, 6)
        )
        self._make_button(row2, "Открыть папку", self._on_open_out_dir, bg=_BTN_SEC).pack(
            side="left"
        )

        # Tabbed options notebook
        notebook = ttk.Notebook(outer, style="Dota.TNotebook")
        notebook.pack(fill="x", pady=(0, 10))

        tab_main = tk.Frame(notebook, bg=_CARD, padx=14, pady=10)
        tab_slim = tk.Frame(notebook, bg=_CARD, padx=14, pady=10)
        tab_filters = tk.Frame(notebook, bg=_CARD, padx=14, pady=10)
        tab_analytics = tk.Frame(notebook, bg=_CARD, padx=14, pady=10)
        notebook.add(tab_main, text="Основные и сжатие")
        notebook.add(tab_slim, text="Ультра-сжатие (Slim)")
        notebook.add(tab_filters, text="Фильтры данных и Combat Log")
        notebook.add(tab_analytics, text="Аналитика и формат")

        self._build_tab_main(tab_main)
        self._build_tab_slim(tab_slim)
        self._build_tab_filters(tab_filters)
        self._build_tab_analytics(tab_analytics)

        # Action row
        action_row = tk.Frame(outer, bg=_BG)
        action_row.pack(fill="x", pady=(0, 8))

        self.start_btn = self._make_button(
            action_row,
            "Скачать реплей и создать JSON",
            self._on_start,
            bg=_ACCENT,
            hover_bg=_ACCENT_HOVER,
            font=("Segoe UI", 11, "bold"),
            padx=18,
            pady=7,
        )
        self.start_btn.pack(side="left")

        self.cancel_btn = self._make_button(
            action_row, "Отмена", self._on_cancel, bg=_BTN_SEC, padx=14, pady=7
        )
        self.cancel_btn.configure(state="disabled")
        self.cancel_btn.pack(side="left", padx=(8, 0))

        cache_box = tk.Frame(action_row, bg=_BG)
        cache_box.pack(side="right")
        self.cache_label = tk.Label(cache_box, text="", font=("Segoe UI", 9), fg=_MUTED, bg=_BG)
        self.cache_label.pack(side="left", padx=(0, 8))
        self.decode_v2_btn = self._make_button(
            cache_box, "Декодировать v2...", self._on_decode_v2_file, bg=_BTN_SEC
        )
        self.decode_v2_btn.pack(side="left", padx=(0, 6))
        self.update_dict_btn = self._make_button(
            cache_box, "Обновить словари", self._on_update_dict, bg=_BTN_SEC
        )
        self.update_dict_btn.pack(side="left", padx=(0, 6))
        self.clear_cache_btn = self._make_button(
            cache_box, "Очистить кэш", self._on_clear_cache, bg=_BTN_SEC
        )
        self.clear_cache_btn.pack(side="left")

        # Progress & log card
        prog_card = tk.Frame(
            outer, bg=_CARD, highlightbackground=_BORDER, highlightthickness=1, padx=14, pady=10
        )
        prog_card.pack(fill="both", expand=True)

        status_row = tk.Frame(prog_card, bg=_CARD)
        status_row.pack(fill="x")
        self.status_var = tk.StringVar(value="Готов к работе.")
        tk.Label(
            status_row,
            textvariable=self.status_var,
            font=("Segoe UI", 10, "bold"),
            fg=_FG,
            bg=_CARD,
        ).pack(side="left")

        self.timer_var = tk.StringVar(value="")
        tk.Label(
            status_row,
            textvariable=self.timer_var,
            font=("Segoe UI", 9),
            fg=_MUTED,
            bg=_CARD,
        ).pack(side="right")

        self.progressbar = ttk.Progressbar(
            prog_card,
            style="Dota.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progressbar.pack(fill="x", pady=(6, 8))

        self.log_text = tk.Text(
            prog_card,
            height=8,
            bg=_INPUT_BG,
            fg=_FG,
            insertbackground=_FG,
            font=(_MONO_FONT, 9),
            relief="flat",
            highlightbackground=_BORDER,
            highlightthickness=1,
            state="disabled",
            wrap="word",
        )
        self.log_text.pack(fill="both", expand=True)

        self.result_bar = tk.Frame(prog_card, bg=_CARD)
        self.result_bar.pack(fill="x", pady=(8, 0))
        self.result_label = tk.Label(
            self.result_bar, text="", font=("Segoe UI", 9, "bold"), fg=_SUCCESS, bg=_CARD
        )
        self.result_label.pack(side="left")

        self.open_json_btn = self._make_button(
            self.result_bar, "Открыть файл", self._on_open_json, bg=_SUCCESS
        )
        self.show_file_btn = self._make_button(
            self.result_bar, "Показать в папке", self._on_show_in_explorer, bg=_BTN_SEC
        )
        self.ai_prompt_btn = self._make_button(
            self.result_bar, "Копировать промпт для ИИ", self._on_copy_ai_prompt, bg="#1f3a5f"
        )
        self.ai_hero_var = tk.StringVar(value="Все игроки (общий разбор)")
        self.ai_hero_combo = ttk.Combobox(
            self.result_bar,
            textvariable=self.ai_hero_var,
            values=["Все игроки (общий разбор)"],
            state="readonly",
            width=26,
            style="Dota.TCombobox",
        )

    def _make_check(
        self,
        parent: tk.Widget,
        text: str,
        var: tk.BooleanVar,
        *,
        fg: str = _FG,
        font: tuple[str, int, str] | tuple[str, int] = ("Segoe UI", 9),
        command: object = None,
        wraplength: int = 0,
    ) -> tk.Checkbutton:
        kwargs: dict[str, object] = {
            "text": text,
            "variable": var,
            "command": command,
            "bg": _CARD,
            "fg": fg,
            "selectcolor": _INPUT_BG,
            "activebackground": _CARD,
            "activeforeground": fg,
            "font": font,
            "anchor": "w",
            "justify": "left",
        }
        if wraplength > 0:
            kwargs["wraplength"] = wraplength
        return tk.Checkbutton(parent, **kwargs)  # type: ignore[arg-type]

    def _build_tab_main(self, parent: tk.Frame) -> None:
        presets = tk.Frame(parent, bg=_CARD)
        presets.pack(fill="x", pady=(0, 4))
        tk.Label(
            presets, text="Пресеты:", font=("Segoe UI", 9, "bold"), fg=_MUTED, bg=_CARD
        ).pack(side="left", padx=(0, 8))
        btn_minmax = self._make_button(
            presets, "Min-Max (стандарт)", self._apply_preset_minmax, bg="#9e5a10", padx=12, pady=4
        )
        btn_minmax.pack(side="left", padx=(0, 6))
        btn_max = self._make_button(
            presets, "Максимум (всё)", self._apply_preset_max, bg=_BTN_SEC, padx=12, pady=4
        )
        btn_max.pack(side="left", padx=(0, 6))
        btn_min = self._make_button(
            presets, "Минимум (~100–140 КБ)", self._apply_preset_min, bg=_BTN_SEC, padx=12, pady=4
        )
        btn_min.pack(side="left")
        self._preset_btns = {"minmax": btn_minmax, "max": btn_max, "min": btn_min}

        self.preset_desc_label = tk.Label(
            parent,
            text=PRESET_DESCRIPTIONS["minmax"],
            font=("Segoe UI", 8),
            fg=_MUTED,
            bg=_CARD,
            anchor="w",
            justify="left",
            wraplength=920,
        )
        self.preset_desc_label.pack(fill="x", pady=(0, 6))

        minmax_extras = tk.Frame(
            parent, bg=_CARD, highlightbackground="#6e4214", highlightthickness=1, padx=8, pady=5
        )
        minmax_extras.pack(fill="x", pady=(0, 8))
        tk.Label(
            minmax_extras,
            text="Детализация матча (включена в Min-Max по умолчанию, можно снять любую):",
            font=("Segoe UI", 8, "bold"),
            fg="#f0b768",
            bg=_CARD,
        ).pack(anchor="w", pady=(0, 2))
        mm_grid = tk.Frame(minmax_extras, bg=_CARD)
        mm_grid.pack(fill="x")
        self._mm_checks: dict[str, tk.Checkbutton] = {}
        mm_items = [
            ("match_profile", self.var_match_profile, "Профиль матча: ранги, тиры Dota+, пати, роли (~2 КБ)"),
            ("fetch_ranks", self.var_fetch_ranks, "Докачивать ранги OpenDota по профилям (если нет в .dem)"),
            ("fight_kill_feed", self.var_fight_kill_feed, "Хронология убийств и байбеков в драках (~4–7 КБ)"),
            ("minute_milestones", self.var_minute_milestones, "Поминутный фарм и урон: lh / dn / xp / hero_dmg (~5–8 КБ)"),
            ("player_breakdowns", self.var_player_breakdowns, "Типы урона (физ/маг/чист) и источники золота/XP (~2–3 КБ)"),
            ("key_events", self.var_key_events, "Ключевые события: БКБ/смоки/байбеки/руны/стрики (~3–6 КБ)"),
        ]
        for idx, (key, var, label) in enumerate(mm_items):
            chk = self._make_check(
                mm_grid,
                label,
                var,
                command=self._on_manual_option_change,
                wraplength=400,
            )
            chk.grid(row=idx // 2, column=idx % 2, sticky="w", padx=(0, 14), pady=1)
            self._mm_checks[key] = chk
        mm_grid.columnconfigure(0, weight=1)
        mm_grid.columnconfigure(1, weight=1)

        self._make_check(
            parent,
            "Оптимизация размера (~в 10–20x меньше): убрать сырой combat_log и тех. дампы, "
            "оставить ХП, ману, золото, позиции, бои и статистику",
            self.var_optimize,
            fg="#7ee787",
            font=("Segoe UI", 9, "bold"),
            command=self._on_toggle_optimize,
            wraplength=860,
        ).pack(fill="x", pady=(0, 8))

        combos = tk.Frame(parent, bg=_CARD)
        combos.pack(fill="x", pady=(0, 8))

        tk.Label(
            combos, text="Шаг графиков (ХП, мана, золото, позиции):", fg=_FG, bg=_CARD, font=("Segoe UI", 9)
        ).pack(side="left")
        self.interval_combo = ttk.Combobox(
            combos,
            textvariable=self.var_interval_label,
            values=list(_INTERVAL_CHOICES.keys()),
            state="readonly",
            width=16,
            style="Dota.TCombobox",
        )
        self.interval_combo.pack(side="left", padx=(6, 18))

        tk.Label(
            combos, text="Сжатие файла:", fg=_FG, bg=_CARD, font=("Segoe UI", 9)
        ).pack(side="left")
        ttk.Combobox(
            combos,
            textvariable=self.var_compress_label,
            values=list(_COMPRESS_CHOICES.keys()),
            state="readonly",
            width=20,
            style="Dota.TCombobox",
        ).pack(side="left", padx=(6, 0))

        self._make_check(
            parent,
            "Адаптивный шаг ХП/маны/позиций (сам меняет 1с в боях/угрозах ↔ 10с ↔ 60с в покое для каждого героя)",
            self.var_adaptive_series,
            fg="#79c0ff",
            font=("Segoe UI", 9, "bold"),
            command=self._on_toggle_adaptive_series,
            wraplength=860,
        ).pack(fill="x", pady=(0, 6))

        grid = tk.Frame(parent, bg=_CARD)
        grid.pack(fill="x")
        items = [
            (self.var_position_log, "Включать сырые координаты position_log"),
            (self.var_drop_minute, "Убрать поминутные дубли (*_t_min)"),
            (self.var_minute_only, "Только поминутная статистика (без посекундных *_t)"),
            (self.var_strip_empty, "Убрать пустые поля (null, \"\", [], {})"),
            (self.var_pretty, "Отступы в JSON (indent=2, файл больше ~2x)"),
            (self.var_delete_dem, "Удалять кэш .dem после создания JSON"),
        ]
        for idx, (var, label) in enumerate(items):
            self._make_check(grid, label, var).grid(
                row=idx // 2, column=idx % 2, sticky="w", padx=(0, 14), pady=2
            )
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

    def _build_tab_slim(self, parent: tk.Frame) -> None:
        cols = tk.Frame(parent, bg=_CARD)
        cols.pack(fill="x")
        left = tk.Frame(cols, bg=_CARD)
        left.pack(side="left", fill="both", expand=True, padx=(0, 16))
        right = tk.Frame(cols, bg=_CARD)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(
            left, text="Lossless-оптимизация (без потери сути)", font=("Segoe UI", 9, "bold"), fg="#7ee787", bg=_CARD
        ).pack(anchor="w", pady=(0, 4))
        for var, txt in (
            (self.var_slim_logs, "Сжать kills_log / purchase_log / runes_log / buyback_log"),
            (self.var_slim_ledger, "Убрать нулевые категории в gold_ledger"),
            (self.var_slim_fights, "Сжать fights (только активные, без opendota_teamfights)"),
            (self.var_compact_ue, "Сжать user_events (без waypoint_path, штрихи map_lines)"),
            (self.var_compact_vis_runes, "Сжать vision_modifiers и runes (убрать тех. поля)"),
            (self.var_strip_prefixes, "Сократить префиксы (npc_dota_hero_, item_, npc_dota_)"),
            (self.var_dedup_shared, "Убрать дубли (общий timeline_s, дубли вардов/display)"),
            (self.var_compact_v2, "Lossless v2 (Variant B: delta-ряды, кортежи, короткие ключи)"),
            (self.var_compact_tuples, "Табличный вид списков ([время, ...] вместо словарей)"),
        ):
            self._make_check(left, txt, var).pack(anchor="w", pady=1)

        tk.Label(
            right, text="Глубокое сжатие (Slim-фильтры)", font=("Segoe UI", 9, "bold"), fg=_FG, bg=_CARD
        ).pack(anchor="w", pady=(0, 4))
        for var, txt in (
            (self.var_kills_important, "В kills_log только герои, башни, Рошан, курьеры, варды"),
            (self.var_skip_consumables, "Убрать из purchase_log расходники (варды, TP)"),
            (self.var_damage_important, "В damage / killed только герои и объекты (без крипов)"),
            (self.var_grid_coords, "Координаты в сетке 0..256 (//128) вместо float"),
            (self.var_delta_pos, "Дельта-кодирование координат pos_grid ([dx, dy])"),
            (self.var_sparse_max_hp, "Сжать max_hp_t / max_mana_t в точки изменения"),
            (self.var_keep_nw_only, "Из экономики оставить только net_worth_t (без gold/xp/lh/dn_t)"),
            (self.var_gl_final_only, "В gold_ledger оставить только итоговый баланс"),
            (self.var_drop_economy, "Убрать вообще всю посекундную экономику (вкл. net_worth_t)"),
            (self.var_drop_tech_ids, "Убрать тех. поля игрока (steam_id, lane_pos, reasons)"),
            (self.var_adaptive_tight, "Строгий адаптивный шаг (1с в драках ↔ 6с/15с/60с + 3.5% RDP)"),
        ):
            chk = self._make_check(right, txt, var, command=self._on_manual_option_change)
            chk.pack(anchor="w", pady=1)
            if var is self.var_keep_nw_only:
                self._keep_nw_check = chk

    def _build_tab_filters(self, parent: tk.Frame) -> None:
        cols = tk.Frame(parent, bg=_CARD)
        cols.pack(fill="x")
        left = tk.Frame(cols, bg=_CARD)
        left.pack(side="left", fill="both", expand=True, padx=(0, 16))
        right = tk.Frame(cols, bg=_CARD)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(
            left, text="Фильтры Combat Log", font=("Segoe UI", 9, "bold"), fg=_FG, bg=_CARD
        ).pack(anchor="w", pady=(0, 4))
        self._cl_child_checks = []
        for idx, (var, txt) in enumerate(
            (
                (self.var_combat_log, "Включать combat_log"),
                (self.var_adaptive_log, "Адаптивный контекстный фильтр (убирать фоновые касты вне угроз/драк + счётчик)"),
                (self.var_cl_key_only, "Только ключевые события (смерти, покупки, выкупы, руны)"),
                (self.var_cl_damage, "Включать урон (DAMAGE)"),
                (self.var_cl_heal, "Включать лечение (HEAL)"),
                (self.var_cl_modifiers, "Включать баффы/дебаффы (MODIFIER_ADD / REMOVE)"),
                (self.var_cl_casts, "Включать касты способностей/предметов (ABILITY / ITEM)"),
                (self.var_cl_heroes_only, "Только события героев (без крипов и нейтралов)"),
            )
        ):
            chk = self._make_check(left, txt, var, command=self._on_manual_option_change)
            chk.pack(anchor="w", pady=1)
            if idx > 0:
                self._cl_child_checks.append(chk)

        tk.Label(
            right, text="Секции реплея", font=("Segoe UI", 9, "bold"), fg=_FG, bg=_CARD
        ).pack(anchor="w", pady=(0, 4))
        for var, txt in (
            (self.var_timelines, "Пошаговые таймлайны боёв (fight_timelines)"),
            (self.var_hero_vis, "Видимость героев (hero_visibility_events)"),
            (self.var_entity_vis, "Видимость сущностей (entity_visibility_events)"),
            (self.var_neutrals, "Нейтральные крипы и стаки (neutral_creeps, camp_stacks)"),
            (self.var_chat, "Чат, колесо чата и типы"),
            (self.var_cw_dict, "Словарь фраз chat_wheel (chat_wheel_dict)"),
            (self.var_pings, "Расширенные пинги (location, ability, глифы, сканы)"),
            (self.var_map_lines, "Рисунки на миникарте после горна (map_lines)"),
            (self.var_disconnects, "Дисконнекты и реконнекты (disconnects)"),
            (self.var_draft, "Пики и баны (draft)"),
            (self.var_adaptive_ue, "Адаптивный фильтр user_events (рядом с боями/целями ±10с)"),
            (self.var_courier_snaps, "Снимки курьеров (courier_snapshots)"),
            (self.var_ability_snaps, "Сырые снимки способностей (_ability_snapshots)"),
            (self.var_embedded_proto, "Встроенные protobuf (match_details / metadata)"),
            (self.var_opendota, "Метаданные OpenDota API"),
        ):
            self._make_check(right, txt, var).pack(anchor="w", pady=1)

    def _build_tab_analytics(self, parent: tk.Frame) -> None:
        cols = tk.Frame(parent, bg=_CARD)
        cols.pack(fill="x")
        left = tk.Frame(cols, bg=_CARD)
        left.pack(side="left", fill="both", expand=True, padx=(0, 16))
        right = tk.Frame(cols, bg=_CARD)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(
            left, text="Читаемость и analysis", font=("Segoe UI", 9, "bold"), fg=_FG, bg=_CARD
        ).pack(anchor="w", pady=(0, 4))
        for var, txt in (
            (self.var_summary, "Секция summary в начале JSON"),
            (self.var_time_strings, "Добавить игровое время \"MM:SS\" к событиям"),
            (self.var_human_names, "Перевести ID/ключи в понятные названия"),
            (self.var_map_regions, "Добавить регионы карты (gem.region_of)"),
            (self.var_ability_build, "Хронология прокачки скиллов (ability_build)"),
            (self.var_an_pregame, "Подробно до горна (analysis.pregame)"),
            (self.var_an_smoke, "Анализ смоков (analysis.smoke)"),
            (self.var_an_roshan, "Конверсия Рошанов (analysis.roshan_conversions)"),
            (self.var_an_farming, "Маршруты фарма (analysis.farming_routes)"),
            (self.var_an_fight_pos, "Позиционка в боях (analysis.fight_positioning)"),
        ):
            self._make_check(left, txt, var).pack(anchor="w", pady=1)

        tk.Label(
            right, text="Продвинутая аналитика", font=("Segoe UI", 9, "bold"), fg=_FG, bg=_CARD
        ).pack(anchor="w", pady=(0, 4))
        for var, txt in (
            (self.var_key_items, "Тайминги ключевых предметов по игрокам"),
            (self.var_tower_timings, "Тайминги падения башен и бараков (MM:SS)"),
            (self.var_laning, "Сводка по лайнингу (0–10 мин)"),
            (self.var_vision_summary, "Сводка по вижну (ward_vision_impact)"),
            (self.var_uptime, "Статистика состояния (мёртв / фулл ХП и мана / база)"),
            (self.var_phases, "Разбивка по стадиям (0–10, 10–20, 20–30, 30+ мин)"),
        ):
            self._make_check(right, txt, var).pack(anchor="w", pady=1)

    def _on_toggle_adaptive_series(self) -> None:
        self.interval_combo.configure(
            state="disabled" if self.var_adaptive_series.get() else "readonly"
        )
        self._on_manual_option_change()

    def _on_toggle_optimize(self) -> None:
        optimized = self.var_optimize.get()
        self.var_combat_log.set(not optimized)
        self.var_hero_vis.set(not optimized)
        self.var_entity_vis.set(not optimized)
        self.var_timelines.set(not optimized)
        self.var_courier_snaps.set(not optimized)
        self.var_ability_snaps.set(not optimized)
        self.var_an_farming.set(not optimized)
        self.var_an_fight_pos.set(not optimized)
        self._on_manual_option_change()

    def _sync_dependent_states(self) -> None:
        if hasattr(self, "_mm_checks") and "fetch_ranks" in self._mm_checks:
            self._mm_checks["fetch_ranks"].configure(
                state="normal" if self.var_match_profile.get() else "disabled"
            )
        cl_state = "normal" if self.var_combat_log.get() else "disabled"
        for chk in self._cl_child_checks:
            chk.configure(state=cl_state)
        if hasattr(self, "_keep_nw_check"):
            self._keep_nw_check.configure(
                state="disabled" if self.var_drop_economy.get() else "normal"
            )

    def _highlight_preset(self, preset_id: str | None) -> None:
        colors = {"minmax": "#9e5a10", "max": _ACCENT, "min": "#1f3a5f"}
        for pid, btn in self._preset_btns.items():
            btn.configure(bg=colors[pid] if pid == preset_id else _BTN_SEC)
        if hasattr(self, "preset_desc_label"):
            if preset_id in PRESET_DESCRIPTIONS:
                self.preset_desc_label.configure(text=PRESET_DESCRIPTIONS[preset_id])
            else:
                self.preset_desc_label.configure(
                    text="Пользовательская конфигурация (Custom): настройки изменены вручную."
                )

    def _on_manual_option_change(self) -> None:
        self._sync_dependent_states()
        if not self._applying_preset:
            self._active_preset = "custom"
            self._highlight_preset(None)

    def _load_persisted_prefs(self) -> None:
        prefs = load_user_settings()
        saved_out = prefs.get("last_out_dir")
        if isinstance(saved_out, str) and saved_out.strip():
            self.out_dir_var.set(saved_out.strip())
        if isinstance(prefs.get("delete_dem"), bool):
            self.var_delete_dem.set(bool(prefs["delete_dem"]))
        if isinstance(prefs.get("minimize_to_tray"), bool):
            self.var_minimize_to_tray.set(bool(prefs["minimize_to_tray"]))

    def _save_persisted_prefs(self, extra_match: str = "") -> None:
        prefs = load_user_settings()
        prefs["last_out_dir"] = self.out_dir_var.get().strip() or str(DEFAULT_DOWNLOADS_DIR)
        prefs["delete_dem"] = bool(self.var_delete_dem.get())
        prefs["minimize_to_tray"] = bool(self.var_minimize_to_tray.get())
        if extra_match:
            recent = [str(x) for x in prefs.get("recent_matches", []) if isinstance(x, str)]
            if extra_match in recent:
                recent.remove(extra_match)
            recent.insert(0, extra_match)
            prefs["recent_matches"] = recent[:10]
        save_user_settings(prefs)

    @staticmethod
    def _create_tray_image():
        from PIL import Image, ImageDraw  # type: ignore

        img = Image.new("RGBA", (64, 64), (14, 17, 22, 255))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle([4, 4, 60, 60], radius=12, fill=(214, 64, 46, 255))
        draw.polygon([(16, 18), (26, 18), (48, 46), (38, 46)], fill=(255, 240, 232, 255))
        draw.rectangle([16, 38, 25, 47], fill=(255, 240, 232, 255))
        draw.rectangle([39, 17, 48, 26], fill=(255, 240, 232, 255))
        return img

    def _apply_window_icon(self) -> None:
        try:
            from PIL import ImageTk  # type: ignore

            img = self._create_tray_image()
            photo = ImageTk.PhotoImage(img)
            self.root.iconphoto(True, photo)
            self._tk_icon_photo = photo
        except Exception:
            pass

    def _stop_tray_icon(self) -> None:
        icon = self._tray_icon
        self._tray_icon = None
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass

    def _hide_to_tray(self) -> None:
        if self._in_tray or self._quitting:
            return
        try:
            import pystray  # type: ignore

            img = self._create_tray_image()
        except Exception:
            self.root.iconify()
            self._append_log("Модуль системного трея недоступен — окно свёрнуто в панель задач.")
            return

        self._stop_tray_icon()
        self._in_tray = True
        self.root.withdraw()

        def _on_open(_icon: object, _item: object) -> None:
            self.root.after(0, self._restore_from_tray)

        def _on_exit(_icon: object, _item: object) -> None:
            self.root.after(0, self._quit_app)

        menu = pystray.Menu(
            pystray.MenuItem("Открыть окно", _on_open, default=True),
            pystray.MenuItem("Выход", _on_exit),
        )
        icon = pystray.Icon("DotaReplayJSON", img, f"Dota Replay JSON v{__version__}", menu)
        self._tray_icon = icon
        threading.Thread(target=icon.run, daemon=True).start()

    def _restore_from_tray(self) -> None:
        self._in_tray = False
        self._stop_tray_icon()
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            pass

    def _notify_tray(self, text: str) -> None:
        if self._in_tray and self._tray_icon is not None:
            try:
                self._tray_icon.notify(text, "Dota 2 Replay → JSON")  # type: ignore[attr-defined]
            except Exception:
                pass

    def _on_window_unmap(self, _event: object = None) -> None:
        if self._in_tray or self._quitting:
            return
        try:
            if self.var_minimize_to_tray.get() and self.root.state() == "iconic":
                self.root.after(10, self._hide_to_tray)
        except tk.TclError:
            pass

    def _on_close_window(self) -> None:
        if self.var_minimize_to_tray.get() and not self._quitting:
            self._hide_to_tray()
            return
        self._quit_app()

    def _quit_app(self) -> None:
        self._quitting = True
        self._in_tray = False
        self._cancel_event.set()
        self._stop_tray_icon()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _apply_export_options_to_vars(self, opts: ExportOptions) -> None:
        self._applying_preset = True
        try:
            self.var_optimize.set(opts.optimize_size)
            self.var_adaptive_series.set(opts.adaptive_timeseries)
            self.var_adaptive_tight.set(opts.adaptive_tight)
            self._on_toggle_adaptive_series()
            inv_interval = {v: k for k, v in _INTERVAL_CHOICES.items()}
            self.var_interval_label.set(inv_interval.get(opts.sample_interval_s, "1 сек (полный)"))
            inv_compress = {v: k for k, v in _COMPRESS_CHOICES.items()}
            self.var_compress_label.set(inv_compress.get(opts.compress_format, "Без сжатия (.json)"))
            self.var_position_log.set(opts.include_position_log)
            self.var_drop_minute.set(opts.drop_minute_arrays)
            self.var_minute_only.set(opts.minute_only_timeseries)
            self.var_strip_empty.set(opts.strip_empty_fields)
            self.var_pretty.set(opts.pretty)
            self.var_combat_log.set(opts.include_combat_log)
            self.var_adaptive_log.set(opts.adaptive_combat_log)
            self.var_adaptive_ue.set(opts.adaptive_user_events)
            self.var_cl_key_only.set(opts.combat_log_key_only)
            self.var_cl_damage.set(opts.combat_log_damage)
            self.var_cl_heal.set(opts.combat_log_heal)
            self.var_cl_modifiers.set(opts.combat_log_modifiers)
            self.var_cl_casts.set(opts.combat_log_casts)
            self.var_cl_heroes_only.set(opts.combat_log_heroes_only)
            self.var_timelines.set(opts.include_fight_timelines)
            self.var_hero_vis.set(opts.include_hero_visibility)
            self.var_entity_vis.set(opts.include_entity_visibility)
            self.var_neutrals.set(opts.include_neutral_creeps)
            self.var_chat.set(opts.include_chat)
            self.var_cw_dict.set(opts.include_chat_wheel_dict)
            self.var_pings.set(opts.include_pings)
            self.var_map_lines.set(opts.include_map_lines)
            self.var_disconnects.set(opts.include_disconnects)
            self.var_draft.set(opts.include_draft)
            self.var_courier_snaps.set(opts.include_courier_snapshots)
            self.var_ability_snaps.set(opts.include_ability_snapshots)
            self.var_embedded_proto.set(opts.include_embedded_proto)
            self.var_opendota.set(opts.include_opendota_api)
            self.var_an_pregame.set(opts.include_analysis_pregame)
            self.var_an_smoke.set(opts.include_analysis_smoke)
            self.var_an_roshan.set(opts.include_analysis_roshan)
            self.var_an_farming.set(opts.include_analysis_farming)
            self.var_an_fight_pos.set(opts.include_analysis_fight_pos)
            self.var_summary.set(opts.include_summary)
            self.var_time_strings.set(opts.add_time_strings)
            self.var_human_names.set(opts.resolve_human_names)
            self.var_map_regions.set(opts.add_map_regions)
            self.var_ability_build.set(opts.extract_ability_build)
            self.var_key_items.set(opts.include_key_item_timings)
            self.var_tower_timings.set(opts.include_tower_timings)
            self.var_laning.set(opts.include_laning_summary)
            self.var_vision_summary.set(opts.include_vision_summary)
            self.var_uptime.set(opts.include_uptime_stats)
            self.var_phases.set(opts.include_phase_breakdown)
            self.var_slim_logs.set(opts.slim_event_logs)
            self.var_kills_important.set(opts.kills_important_only)
            self.var_skip_consumables.set(opts.skip_consumable_purchases)
            self.var_slim_ledger.set(opts.slim_gold_ledger)
            self.var_slim_fights.set(opts.slim_fights)
            self.var_compact_ue.set(opts.compact_user_events)
            self.var_compact_vis_runes.set(opts.compact_vision_and_runes)
            self.var_grid_coords.set(opts.grid_coordinates)
            self.var_delta_pos.set(opts.delta_pos_grid)
            self.var_strip_prefixes.set(opts.strip_npc_prefixes)
            self.var_dedup_shared.set(opts.dedup_shared_data)
            self.var_sparse_max_hp.set(opts.sparse_max_hp)
            self.var_compact_tuples.set(opts.compact_tuples)
            self.var_drop_economy.set(opts.drop_economy_arrays)
            self.var_keep_nw_only.set(opts.keep_net_worth_only)
            self.var_gl_final_only.set(opts.gold_ledger_final_only)
            self.var_drop_tech_ids.set(opts.drop_player_tech_ids)
            self.var_damage_important.set(opts.damage_important_only)
            self.var_fight_kill_feed.set(opts.include_fight_kill_feed)
            self.var_minute_milestones.set(opts.include_minute_milestones)
            self.var_player_breakdowns.set(opts.include_player_breakdowns)
            self.var_key_events.set(opts.include_key_events)
            self.var_match_profile.set(opts.include_match_profile)
            self.var_fetch_ranks.set(opts.fetch_ranks)
            self.var_compact_v2.set(opts.ultra_compact_v2)
        finally:
            self._applying_preset = False
        self._sync_dependent_states()

    def _apply_preset_max(self) -> None:
        self._active_preset = "max"
        self._apply_export_options_to_vars(build_preset_options("max"))
        self._highlight_preset("max")
        self._append_log("Применён пресет: Максимум (всё + вся конкретика, без сжатия).")

    def _apply_preset_minmax(self) -> None:
        self._active_preset = "minmax"
        self._apply_export_options_to_vars(build_preset_options("minmax"))
        self._highlight_preset("minmax")
        self._append_log(
            "Применён пресет: Min-Max (базовый стандарт: адаптивные ряды + v2 сжатие ~150–220 КБ)."
        )

    def _apply_preset_min(self) -> None:
        self._active_preset = "min"
        self._apply_export_options_to_vars(build_preset_options("min"))
        self._highlight_preset("min")
        self._append_log("Применён пресет: Минимум (~100–140 КБ: summary, ранги, бои, тайминги, key_events).")

    def _make_button(
        self,
        parent: tk.Widget,
        text: str,
        command: object,
        *,
        bg: str,
        hover_bg: str | None = None,
        font: tuple[str, int, str] | tuple[str, int] = ("Segoe UI", 9, "bold"),
        padx: int = 12,
        pady: int = 5,
    ) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=_FG,
            activebackground=hover_bg or bg,
            activeforeground=_FG,
            disabledforeground=_MUTED,
            relief="flat",
            cursor="hand2",
            font=font,
            padx=padx,
            pady=pady,
            bd=0,
        )

    def _append_log(self, line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {line}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _is_busy(self) -> bool:
        return bool(
            (self._worker and self._worker.is_alive())
            or (self._dict_worker and self._dict_worker.is_alive())
        )

    def _open_path_cross_platform(self, path: Path, *, reveal: bool = False) -> None:
        if sys.platform == "win32":
            if reveal:
                subprocess.Popen(["explorer", f"/select,{path}"])
            else:
                os.startfile(str(path))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)] if reveal else ["open", str(path)])
        else:
            target = path.parent if (reveal and path.is_file()) else path
            subprocess.Popen(["xdg-open", str(target)])

    def _refresh_cache_label(self) -> None:
        if not self._cache_dir.exists():
            self.cache_label.configure(text="Кэш .dem: 0 ф., 0.0 МБ")
            return
        try:
            dem_files = [
                f
                for pat in ("*.dem", "*.dem.bz2", "*.dem.zst")
                for f in self._cache_dir.glob(pat)
                if f.is_file()
            ]
            total = sum(f.stat().st_size for f in dem_files)
            self.cache_label.configure(text=f"Кэш .dem: {len(dem_files)} ф., {total / (1024 * 1024):.1f} МБ")
        except OSError:
            self.cache_label.configure(text="Кэш .dem: недоступен")

    def _on_paste_input(self) -> None:
        try:
            text = self.root.clipboard_get().strip()
        except Exception:
            return
        if text:
            self.input_var.set(text)

    def _on_decode_v2_file(self) -> None:
        path_str = filedialog.askopenfilename(
            title="Выберите compact_v2 JSON для восстановления",
            initialdir=self.out_dir_var.get() or str(DEFAULT_DOWNLOADS_DIR),
            filetypes=[("JSON files", "*.json *.json.gz *.json.zst"), ("All files", "*.*")],
        )
        if not path_str:
            return
        src_path = Path(path_str)
        try:
            import gzip
            import json
            from dota_json.decoder import decode_compact_v2
            from dota_json.parser_engine import write_json_file

            low = src_path.name.lower()
            if low.endswith(".gz"):
                with gzip.open(src_path, "rt", encoding="utf-8") as fh:
                    payload = json.load(fh)
            elif low.endswith(".zst"):
                import zstandard as zstd  # type: ignore

                with src_path.open("rb") as fh:
                    payload = json.loads(zstd.ZstdDecompressor().decompress(fh.read()).decode("utf-8"))
            else:
                payload = json.loads(src_path.read_text(encoding="utf-8"))

            decoded = decode_compact_v2(payload)
            stem = src_path.name
            for ext in (".json.gz", ".json.zst", ".json"):
                if stem.lower().endswith(ext):
                    stem = stem[: -len(ext)]
                    break
            out_path, size_b = write_json_file(
                decoded,
                src_path.parent / f"{stem}_decoded.json",
                pretty=self.var_pretty.get(),
                compress_format="none",
            )
            self._last_output_path = out_path
            self.status_var.set("Файл v2 декодирован.")
            self.result_label.configure(text=f"Декодирован: {out_path.name} ({size_b / (1024 * 1024):.2f} МБ)")
            self.open_json_btn.pack(side="right", padx=(6, 0))
            self.show_file_btn.pack(side="right")
            self._append_log(f"v2 декодирован в: {out_path}")
        except Exception as exc:
            messagebox.showerror("Ошибка декодирования", str(exc))

    def _on_copy_ai_prompt(self) -> None:
        hero = self.ai_hero_var.get() if hasattr(self, "ai_hero_var") else None
        prompt = build_ai_coaching_prompt(
            self._last_summary,
            hero_name=hero,
            is_compact_v2=self._last_compact_v2,
        )
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(prompt)
            self.root.update_idletasks()
            self.status_var.set("Промпт для ИИ скопирован в буфер обмена.")
            self._append_log(f"Скопирован промпт для ИИ (фокус: {hero or 'все игроки'}).")
        except Exception as exc:
            messagebox.showerror("Ошибка буфера обмена", str(exc))

    def _on_browse_dem(self) -> None:
        path = filedialog.askopenfilename(
            title="Выберите файл реплея Dota 2",
            filetypes=[("Dota 2 Replays", "*.dem *.bz2 *.zst"), ("All files", "*.*")],
        )
        if path:
            self.input_var.set(path)

    def _on_browse_out(self) -> None:
        folder = filedialog.askdirectory(
            title="Выберите папку для сохранения JSON",
            initialdir=self.out_dir_var.get() or str(DEFAULT_DOWNLOADS_DIR),
        )
        if folder:
            self.out_dir_var.set(folder)

    def _on_open_out_dir(self) -> None:
        folder = Path(self.out_dir_var.get().strip() or DEFAULT_DOWNLOADS_DIR)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self._open_path_cross_platform(folder, reveal=False)
        except Exception as exc:
            messagebox.showerror("Не удалось открыть папку", str(exc))

    def _on_clear_cache(self) -> None:
        if self._is_busy():
            return
        if self._cache_dir.exists():
            shutil.rmtree(self._cache_dir, ignore_errors=True)
        self._refresh_cache_label()
        self._append_log("Кэш скачанных .dem файлов очищен.")

    def _on_update_dict(self) -> None:
        if self._is_busy():
            return
        self.update_dict_btn.configure(state="disabled")
        self.start_btn.configure(state="disabled")
        self.progressbar.stop()
        self.progressbar.configure(mode="indeterminate")
        self.progressbar.start(12)
        self.status_var.set("Обновление словаря фраз...")
        self._append_log("Запуск обновления словаря фраз (chat_wheel / hero_chat_wheel / ability_ids)...")

        def _worker() -> None:
            from dota_json.dict_updater import update_dictionaries

            try:
                stats = update_dictionaries(log=lambda m: self._events.put(("progress", ("dict", None, m))))
                self._events.put(("dict_done", stats))
            except Exception as exc:
                self._events.put(("dict_error", str(exc)))

        self._dict_worker = threading.Thread(target=_worker, daemon=True)
        self._dict_worker.start()

    def _on_open_json(self) -> None:
        if self._last_output_path and self._last_output_path.exists():
            try:
                self._open_path_cross_platform(self._last_output_path, reveal=False)
            except Exception as exc:
                messagebox.showerror("Не удалось открыть файл", str(exc))

    def _on_show_in_explorer(self) -> None:
        if self._last_output_path and self._last_output_path.exists():
            try:
                self._open_path_cross_platform(self._last_output_path, reveal=True)
            except Exception as exc:
                messagebox.showerror("Не удалось открыть проводник", str(exc))

    def _build_export_options(self) -> ExportOptions:
        return ExportOptions(
            optimize_size=self.var_optimize.get(),
            adaptive_timeseries=self.var_adaptive_series.get(),
            adaptive_tight=self.var_adaptive_tight.get(),
            sample_interval_s=_INTERVAL_CHOICES.get(self.var_interval_label.get(), 1),
            include_position_log=self.var_position_log.get(),
            drop_minute_arrays=self.var_drop_minute.get(),
            minute_only_timeseries=self.var_minute_only.get(),
            strip_empty_fields=self.var_strip_empty.get(),
            compress_format=_COMPRESS_CHOICES.get(self.var_compress_label.get(), "none"),
            pretty=self.var_pretty.get(),
            include_combat_log=self.var_combat_log.get(),
            adaptive_combat_log=self.var_adaptive_log.get(),
            adaptive_user_events=self.var_adaptive_ue.get(),
            combat_log_key_only=self.var_cl_key_only.get(),
            combat_log_damage=self.var_cl_damage.get(),
            combat_log_heal=self.var_cl_heal.get(),
            combat_log_modifiers=self.var_cl_modifiers.get(),
            combat_log_casts=self.var_cl_casts.get(),
            combat_log_heroes_only=self.var_cl_heroes_only.get(),
            include_analysis_pregame=self.var_an_pregame.get(),
            include_analysis_smoke=self.var_an_smoke.get(),
            include_analysis_roshan=self.var_an_roshan.get(),
            include_analysis_farming=self.var_an_farming.get(),
            include_analysis_fight_pos=self.var_an_fight_pos.get(),
            include_fight_timelines=self.var_timelines.get(),
            include_neutral_creeps=self.var_neutrals.get(),
            include_hero_visibility=self.var_hero_vis.get(),
            include_entity_visibility=self.var_entity_vis.get(),
            include_chat=self.var_chat.get(),
            include_pings=self.var_pings.get(),
            include_map_lines=self.var_map_lines.get(),
            include_disconnects=self.var_disconnects.get(),
            include_draft=self.var_draft.get(),
            include_chat_wheel_dict=self.var_cw_dict.get(),
            include_courier_snapshots=self.var_courier_snaps.get(),
            include_ability_snapshots=self.var_ability_snaps.get(),
            include_embedded_proto=self.var_embedded_proto.get(),
            include_opendota_api=self.var_opendota.get(),
            add_time_strings=self.var_time_strings.get(),
            resolve_human_names=self.var_human_names.get(),
            add_map_regions=self.var_map_regions.get(),
            include_summary=self.var_summary.get(),
            extract_ability_build=self.var_ability_build.get(),
            include_key_item_timings=self.var_key_items.get(),
            include_tower_timings=self.var_tower_timings.get(),
            include_laning_summary=self.var_laning.get(),
            include_vision_summary=self.var_vision_summary.get(),
            include_uptime_stats=self.var_uptime.get(),
            include_phase_breakdown=self.var_phases.get(),
            slim_event_logs=self.var_slim_logs.get(),
            kills_important_only=self.var_kills_important.get(),
            skip_consumable_purchases=self.var_skip_consumables.get(),
            slim_gold_ledger=self.var_slim_ledger.get(),
            slim_fights=self.var_slim_fights.get(),
            compact_user_events=self.var_compact_ue.get(),
            compact_vision_and_runes=self.var_compact_vis_runes.get(),
            grid_coordinates=self.var_grid_coords.get(),
            delta_pos_grid=self.var_delta_pos.get(),
            strip_npc_prefixes=self.var_strip_prefixes.get(),
            dedup_shared_data=self.var_dedup_shared.get(),
            sparse_max_hp=self.var_sparse_max_hp.get(),
            compact_tuples=self.var_compact_tuples.get(),
            drop_economy_arrays=self.var_drop_economy.get(),
            keep_net_worth_only=self.var_keep_nw_only.get(),
            gold_ledger_final_only=self.var_gl_final_only.get(),
            drop_player_tech_ids=self.var_drop_tech_ids.get(),
            damage_important_only=self.var_damage_important.get(),
            include_fight_kill_feed=self.var_fight_kill_feed.get(),
            include_minute_milestones=self.var_minute_milestones.get(),
            include_player_breakdowns=self.var_player_breakdowns.get(),
            include_key_events=self.var_key_events.get(),
            include_match_profile=self.var_match_profile.get(),
            fetch_ranks=(self.var_match_profile.get() and self.var_fetch_ranks.get()),
            ultra_compact_v2=self.var_compact_v2.get(),
        )

    def _parse_targets(self, raw_input: str) -> list[str]:
        p = Path(raw_input)
        if p.exists():
            return [raw_input]
        return [item.strip() for chunk in raw_input.replace("\n", ",").split(",") for item in [chunk.strip()] if item]

    def _set_busy_controls(self, busy: bool) -> None:
        self.start_btn.configure(state="disabled" if busy else "normal")
        self.update_dict_btn.configure(state="disabled" if busy else "normal")
        self.decode_v2_btn.configure(state="disabled" if busy else "normal")
        self.clear_cache_btn.configure(state="disabled" if busy else "normal")
        self.cancel_btn.configure(state="normal" if busy else "disabled")

    def _on_start(self) -> None:
        if self._is_busy():
            return
        raw_input = self.input_var.get().strip()
        if not raw_input:
            messagebox.showwarning("Нет ID матча", "Введите ID матча Dota 2 или выберите файл .dem.")
            return

        targets = self._parse_targets(raw_input)
        if not targets:
            messagebox.showwarning("Нет ID матча", "Введите корректный ID матча или путь к .dem.")
            return

        out_dir = Path(self.out_dir_var.get().strip() or DEFAULT_DOWNLOADS_DIR)
        opts = self._build_export_options()
        delete_dem = self.var_delete_dem.get()
        self._save_persisted_prefs(targets[0] if len(targets) == 1 else "")

        self._cancel_event.clear()
        self._started_at = time.monotonic()
        self._last_pct = None
        self._last_stage = ""
        self._last_output_path = None
        self._last_summary = None
        self._last_compact_v2 = bool(opts.ultra_compact_v2)
        self.result_label.configure(text="")
        self.open_json_btn.pack_forget()
        self.show_file_btn.pack_forget()
        self.ai_prompt_btn.pack_forget()
        self.ai_hero_combo.pack_forget()
        self._set_busy_controls(True)
        self.progressbar.stop()
        self.progressbar.configure(mode="indeterminate", value=0)
        self.progressbar.start(12)
        self._append_log(
            f"Запуск обработки ({len(targets)}): {raw_input}"
            if len(targets) > 1
            else f"Запуск обработки: {raw_input}"
        )

        def _worker() -> None:
            total = len(targets)
            summaries: list[ExportSummary] = []
            try:
                for idx, target in enumerate(targets, start=1):
                    prefix = f"[{idx}/{total}] " if total > 1 else ""

                    def _progress(stage: str, pct: float | None, msg: str, pref: str = prefix) -> None:
                        self._events.put(("progress", (stage, pct, f"{pref}{msg}")))

                    summary = process_replay(
                        target,
                        output_dir=out_dir,
                        cache_dir=self._cache_dir,
                        options=opts,
                        delete_dem_after=delete_dem,
                        on_progress=_progress,
                        is_cancelled=self._cancel_event.is_set,
                    )
                    summaries.append(summary)
                self._events.put(("done", summaries[-1] if len(summaries) == 1 else summaries))
            except CancelledError as exc:
                self._events.put(("cancelled", str(exc)))
            except Exception as exc:
                self._events.put(("error", str(exc)))

        self._worker = threading.Thread(target=_worker, daemon=True)
        self._worker.start()

    def _on_cancel(self) -> None:
        self._cancel_event.set()
        self.cancel_btn.configure(state="disabled")
        self.status_var.set("Отмена операции...")
        self._append_log("Запрошена отмена...")

    def _poll_events(self) -> None:
        if self._started_at is not None and self._worker and self._worker.is_alive():
            elapsed = int(time.monotonic() - self._started_at)
            eta_txt = ""
            if self._last_pct is not None and 0.05 <= self._last_pct < 0.99:
                eta_s = max(1, int(elapsed * (1.0 - self._last_pct) / self._last_pct))
                eta_txt = f" | ~{eta_s // 60:02d}:{eta_s % 60:02d}"
            self.timer_var.set(f"Прошло: {elapsed // 60:02d}:{elapsed % 60:02d}{eta_txt}")

        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break

            if kind == "progress":
                stage, pct, msg = payload  # type: ignore[misc]
                self._last_pct = pct
                self.status_var.set(msg)
                if pct is None:
                    if str(self.progressbar["mode"]) != "indeterminate":
                        self.progressbar.configure(mode="indeterminate")
                        self.progressbar.start(12)
                else:
                    if str(self.progressbar["mode"]) != "determinate":
                        self.progressbar.stop()
                        self.progressbar.configure(mode="determinate", maximum=100)
                    self.progressbar["value"] = round(pct * 100, 1)

                if stage != self._last_stage or pct is None:
                    self._append_log(msg)
                    self._last_stage = stage

            elif kind == "done":
                summaries = payload if isinstance(payload, list) else [payload]
                summary: ExportSummary = summaries[-1]  # type: ignore[assignment]
                self.progressbar.stop()
                self.progressbar.configure(mode="determinate", value=100)
                self._set_busy_controls(False)
                self._refresh_cache_label()
                self._last_output_path = summary.output_path
                self._last_summary = summary

                hero_choices = ["Все игроки (общий разбор)"] + [
                    f"{p['hero']} ({p['team']})" for p in (summary.players_summary or [])
                ]
                self.ai_hero_combo.configure(values=hero_choices)
                self.ai_hero_var.set(hero_choices[0])

                if len(summaries) > 1:
                    total_mb = sum(s.file_size_bytes for s in summaries) / (1024 * 1024)
                    total_sec = sum(s.total_seconds for s in summaries)
                    info = f"Пакет готов: {len(summaries)} матч(ей) | {total_mb:.2f} МБ | {total_sec:.1f}с"
                    self.status_var.set(f"Готово ({len(summaries)} матчей).")
                    self._append_log(f"УСПЕХ: {info} -> {summary.output_path.parent}")
                else:
                    winner = (
                        "Победа Radiant"
                        if summary.radiant_win is True
                        else "Победа Dire"
                        if summary.radiant_win is False
                        else "Победитель неизвестен"
                    )
                    dur_m, dur_s = divmod(summary.duration_s, 60)
                    size_mb = summary.file_size_bytes / (1024 * 1024)
                    info = (
                        f"Матч {summary.match_id} | {summary.radiant_team} {summary.radiant_score}:"
                        f"{summary.dire_score} {summary.dire_team} | {winner} | {dur_m}:{dur_s:02d} | "
                        f"{size_mb:.2f} МБ"
                    )
                    self.status_var.set(f"Готово за {summary.total_seconds:.1f}с")
                    self._append_log(f"УСПЕХ: {summary.output_path} ({size_mb:.2f} МБ)")

                self.result_label.configure(text=info)
                self.open_json_btn.pack(side="right", padx=(6, 0))
                self.show_file_btn.pack(side="right", padx=(6, 0))
                self.ai_prompt_btn.pack(side="right", padx=(6, 0))
                self.ai_hero_combo.pack(side="right")
                self._notify_tray(f"Готово: {info}")

            elif kind == "cancelled":
                self.progressbar.stop()
                self.progressbar.configure(mode="determinate", value=0)
                self._set_busy_controls(False)
                self.status_var.set("Отменено.")
                self._append_log(f"Отменено: {payload}")

            elif kind == "error":
                self.progressbar.stop()
                self.progressbar.configure(mode="determinate", value=0)
                self._set_busy_controls(False)
                self.status_var.set("Ошибка.")
                self._append_log(f"ОШИБКА: {payload}")
                self._notify_tray(f"Ошибка разбора: {payload}")
                if self._in_tray:
                    self._restore_from_tray()
                messagebox.showerror("Ошибка", str(payload))

            elif kind == "dict_done":
                stats: dict[str, int] = payload  # type: ignore[assignment]
                self.progressbar.stop()
                self.progressbar.configure(mode="determinate", value=100)
                self._set_busy_controls(False)
                msg = (
                    f"Словари обновлены: chat_wheel={stats['chat_wheel_total']} "
                    f"(+{stats['chat_wheel_added']} новых, ~{stats['chat_wheel_updated']} обн.), "
                    f"герои/персоны={stats['hero_lines_total']} ({stats['hero_lines_delta']:+d}), "
                    f"способностей={stats['ability_ids_total']} (+{stats['ability_ids_added']})"
                )
                self.status_var.set("Словари фраз обновлены.")
                self._append_log(msg)

            elif kind == "dict_error":
                self.progressbar.stop()
                self.progressbar.configure(mode="determinate", value=0)
                self._set_busy_controls(False)
                self.status_var.set("Ошибка обновления словаря.")
                self._append_log(f"ОШИБКА обновления словаря: {payload}")
                messagebox.showerror("Ошибка обновления словаря", str(payload))

        self.root.after(100, self._poll_events)


def launch_gui(initial_input: str = "") -> None:
    """Start the Tkinter GUI window."""
    root = tk.Tk()
    app = DotaReplayApp(root)
    if initial_input:
        app.input_var.set(initial_input)
    root.mainloop()
