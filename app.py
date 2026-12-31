"""Unified CLI and GUI entry point for Dota 2 Replay -> Detailed JSON."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
from pathlib import Path

from dota_json import __version__
from dota_json.fetcher import DEFAULT_DOWNLOADS_DIR
from dota_json.parser_engine import ExportOptions
from dota_json.pipeline import process_replay
from dota_json.presets import build_ai_coaching_prompt, build_preset_options


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dota-replay-json",
        description=(
            f"Dota 2 Replay -> Detailed JSON v{__version__}. "
            "Скачивает реплей по ID/ссылке (или читает локальный .dem/.dem.bz2/.dem.zst) "
            "и сохраняет компактный JSON для анализа и разбора через ИИ."
        ),
    )
    parser.add_argument(
        "target",
        nargs="*",
        help="Один или несколько ID матчей, ссылок OpenDota/Dotabuff/Stratz или путей к .dem",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    g_out = parser.add_argument_group("Вывод и режимы")
    g_out.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_DOWNLOADS_DIR,
        help=f"Папка для сохранения (по умолчанию: {DEFAULT_DOWNLOADS_DIR})",
    )
    g_out.add_argument(
        "--compress",
        choices=("none", "gzip", "zstd"),
        default="none",
        help="Сжатие выходного файла (.json / .json.gz / .json.zst).",
    )
    g_out.add_argument("--pretty", action="store_true", help="Форматировать JSON с отступами.")
    g_out.add_argument("--no-overwrite", action="store_true", help="Не перезаписывать существующий файл (добавить _1, _2).")
    g_out.add_argument("--delete-dem", action="store_true", help="Удалить .dem из кэша после парсинга.")
    g_out.add_argument("--ai-prompt", action="store_true", help="Вывести готовый промпт для ИИ после экспорта.")
    g_out.add_argument("-q", "--quiet", action="store_true", help="Тихий вывод (только итог и ошибки).")
    g_out.add_argument("--gui", action="store_true", help="Открыть графический интерфейс.")

    g_tools = parser.add_argument_group("Инструменты")
    g_tools.add_argument(
        "--decode",
        type=Path,
        metavar="JSON_PATH",
        help="Восстановить compact_v2 JSON (_v2) в читаемый стандартный JSON и выйти.",
    )
    g_tools.add_argument(
        "--update-dict",
        action="store_true",
        help="Обновить словари фраз (chat_wheel / hero_chat_wheel / ability_ids) из базы Valve и выйти.",
    )

    g_preset = parser.add_argument_group("Пресеты и оптимизация")
    preset_group = g_preset.add_mutually_exclusive_group()
    preset_group.add_argument("--max", action="store_true", help="Пресет Максимум (всё + конкретика, без сжатия).")
    preset_group.add_argument("--minmax", action="store_true", help="Пресет Min-Max (базовый стандарт ~150–220 КБ).")
    preset_group.add_argument("--min", "--ultra", dest="min_preset", action="store_true", help="Пресет Минимум (~100–140 КБ).")
    g_preset.add_argument(
        "-O",
        "--optimize",
        action="store_true",
        help="Убрать сырой combat_log и тех. дампы, оставив ХП, ману, золото, позиции и статистику.",
    )
    g_preset.add_argument("--strip-empty", action="store_true", help="Убрать null, \"\", [], {}.")

    g_sampling = parser.add_argument_group("Семплирование и фильтрация")
    g_sampling.add_argument(
        "--interval",
        type=int,
        choices=(1, 5, 10, 30, 60),
        default=None,
        help="Фиксированный шаг графиков (1, 5, 10, 30, 60 сек; отключает адаптивный шаг).",
    )
    g_sampling.add_argument("--adaptive", action="store_true", help="Включить адаптивные алгоритмы (ряды + контекстный лог + user_events).")
    g_sampling.add_argument("--adaptive-series", action="store_true", help="Адаптивный шаг ХП/маны/позиций (1с ↔ 4с ↔ 10с ↔ 60с + RDP).")
    g_sampling.add_argument("--no-adaptive-series", action="store_true", help="Отключить адаптивный шаг графиков.")
    g_sampling.add_argument("--adaptive-tight", action="store_true", help="Строгий адаптивный шаг (1с в драках ↔ 6с/15с/60с + 3.5%% RDP).")
    g_sampling.add_argument("--adaptive-log", action="store_true", help="Адаптивный контекстный фильтр combat_log со счётчиком и DoT-схлопыванием.")
    g_sampling.add_argument("--adaptive-events", action="store_true", help="Адаптивная фильтрация user_events (рядом с боями/целями ±10с).")
    g_sampling.add_argument("--no-position-log", action="store_true", help="Убрать сырые координаты position_log.")
    g_sampling.add_argument("--drop-minute", action="store_true", help="Убрать поминутные дубли (*_t_min).")
    g_sampling.add_argument("--minute-only", action="store_true", help="Только поминутные массивы (без *_t).")
    g_sampling.add_argument("--no-combat-log", action="store_true", help="Исключить combat_log.")
    g_sampling.add_argument("--combat-key-only", action="store_true", help="Только ключевые события combat_log.")
    g_sampling.add_argument("--combat-heroes-only", action="store_true", help="Только события героев в combat_log.")
    g_sampling.add_argument("--no-visibility", action="store_true", help="Исключить события видимости.")
    g_sampling.add_argument("--no-analysis", action="store_true", help="Не запускать post-parse analysis.")
    g_sampling.add_argument("--no-timelines", action="store_true", help="Не строить таймлайны боёв.")
    g_sampling.add_argument("--no-opendota", action="store_true", help="Не запрашивать OpenDota API метаданные.")
    g_sampling.add_argument("--no-disconnects", action="store_true", help="Не включать дисконнекты/реконнекты.")
    g_sampling.add_argument("--no-draft", action="store_true", help="Не включать пики и баны (draft).")
    g_sampling.add_argument("--no-chat-wheel-dict", action="store_true", help="Не добавлять словарь фраз chat_wheel.")
    g_sampling.add_argument("--no-map-lines", action="store_true", help="Убрать рисунки map_lines после горна.")
    g_sampling.add_argument("--no-pregame", action="store_true", help="Не строить подробную секцию analysis.pregame.")

    g_analytics = parser.add_argument_group("Аналитика и профиль")
    g_analytics.add_argument("--vision-summary", action="store_true", help="Добавить расчёт ward_vision_impact (вкл. по умолчанию).")
    g_analytics.add_argument("--no-vision-summary", action="store_true", help="Отключить расчёт ward_vision_impact (vision_summary).")
    g_analytics.add_argument("--fight-kills", action="store_true", help="Включить хронологию убийств и байбеков внутри драк.")
    g_analytics.add_argument("--no-fight-kills", action="store_true", help="Отключить хронологию убийств внутри драк.")
    g_analytics.add_argument("--minute-milestones", action="store_true", help="Включить поминутный фарм, опыт и урон.")
    g_analytics.add_argument("--no-minute-milestones", action="store_true", help="Отключить поминутные вехи.")
    g_analytics.add_argument("--player-breakdowns", action="store_true", help="Включить типы урона (физ/маг/чист) и источники золота/XP.")
    g_analytics.add_argument("--no-player-breakdowns", action="store_true", help="Отключить разбивку урона и золота/XP.")
    g_analytics.add_argument("--key-events", action="store_true", help="Включить ключевые события матча.")
    g_analytics.add_argument("--no-key-events", action="store_true", help="Отключить ключевые события матча.")
    g_analytics.add_argument("--no-match-profile", action="store_true", help="Не добавлять профиль матча/игроков (ранги, тиры Dota+, пати, MVP).")
    g_analytics.add_argument("--fetch-ranks", action="store_true", help="Запрашивать ранги по профилям OpenDota при отсутствии в .dem (вкл. по умолчанию).")
    g_analytics.add_argument("--no-ranks", action="store_true", help="Не запрашивать ранги по профилям OpenDota (только данные из .dem).")

    g_slim = parser.add_argument_group("Slim и Variant B (compact_v2)")
    g_slim.add_argument("--slim-logs", action="store_true", help="Сжать kills_log/purchase_log/runes_log/buyback_log.")
    g_slim.add_argument("--kills-important", action="store_true", help="В kills_log только герои и объекты.")
    g_slim.add_argument("--skip-consumables", action="store_true", help="Убрать варды/TP из purchase_log.")
    g_slim.add_argument("--slim-ledger", action="store_true", help="Убрать нулевые поля в gold_ledger.")
    g_slim.add_argument("--slim-fights", action="store_true", help="Сжать fights и убрать opendota_teamfights.")
    g_slim.add_argument("--no-slim-fights", action="store_true", help="Не сжимать fights (оставить полные объекты драк).")
    g_slim.add_argument("--compact-user-events", action="store_true", help="Сжать user_events (без waypoint_path, штрихи map_lines).")
    g_slim.add_argument("--compact-vision-runes", action="store_true", help="Сжать vision_modifiers и runes.")
    g_slim.add_argument("--grid", action="store_true", help="Координаты в сетке карты 0..256 (//128).")
    g_slim.add_argument("--no-grid", action="store_true", help="Сохранять точные float-координаты вместо сетки //128.")
    g_slim.add_argument("--delta-pos", action="store_true", help="Дельта-кодирование координат.")
    g_slim.add_argument("--no-delta-pos", action="store_true", help="Отключить дельта-кодирование координат.")
    g_slim.add_argument("--strip-prefixes", action="store_true", help="Сократить префиксы npc_dota_hero_, item_, npc_dota_.")
    g_slim.add_argument("--dedup", action="store_true", help="Убрать дубли (общий timeline_s, дубли вардов и др.).")
    g_slim.add_argument("--no-dedup", action="store_true", help="Не дедуплицировать общие поля и timeline_s.")
    g_slim.add_argument("--sparse-max-hp", action="store_true", help="Сжать max_hp_t в точки изменения.")
    g_slim.add_argument("--compact-tuples", action="store_true", help="Табличный вид списков ([время, ...]).")
    g_slim.add_argument("--no-compact-tuples", action="store_true", help="Сохранять списки событий в виде словарей вместо кортежей.")
    g_slim.add_argument("--drop-economy", action="store_true", help="Убрать посекундные массивы экономики.")
    g_slim.add_argument("--net-worth-only", action="store_true", help="Из экономики оставить только net_worth_t.")
    g_slim.add_argument("--ledger-final-only", action="store_true", help="В gold_ledger оставить только итоговый баланс.")
    g_slim.add_argument("--drop-tech-ids", action="store_true", help="Убрать тех. поля игрока (steam_id, lane_pos, reasons).")
    g_slim.add_argument("--damage-important", action="store_true", help="В damage/killed только герои и объекты.")
    g_slim.add_argument("--compact-v2", action="store_true", help="Включить сжатие Variant B lossless v2 (delta, таблицы, короткие ключи).")
    g_slim.add_argument("--no-compact-v2", action="store_true", help="Отключить сжатие Variant B lossless v2 (оставить полные имена ключей).")
    return parser


def _build_cli_export_options(args: argparse.Namespace) -> ExportOptions:
    """Resolve CLI flags on top of one of the 3 unified presets (default: ``minmax``)."""
    preset_id = "max" if args.max else ("min" if args.min_preset else "minmax")
    opts = build_preset_options(preset_id)

    if args.optimize:
        opts.optimize_size = True
        opts.include_combat_log = False
        opts.include_hero_visibility = False
        opts.include_entity_visibility = False
        opts.include_fight_timelines = False
        opts.include_courier_snapshots = False
        opts.include_ability_snapshots = False
        opts.include_analysis_farming = False
        opts.include_analysis_fight_pos = False
    if args.no_adaptive_series:
        opts.adaptive_timeseries = False
    elif args.adaptive or args.adaptive_series:
        opts.adaptive_timeseries = True
    if args.adaptive_tight:
        opts.adaptive_tight = True
    if args.adaptive or args.adaptive_log:
        opts.adaptive_combat_log = True
        opts.include_combat_log = True
    if args.adaptive or args.adaptive_events:
        opts.adaptive_user_events = True

    if args.interval is not None:
        opts.sample_interval_s = args.interval
        if not (args.adaptive or args.adaptive_series):
            opts.adaptive_timeseries = False
    if args.compress != "none":
        opts.compress_format = args.compress
    if args.pretty:
        opts.pretty = True
    if args.strip_empty:
        opts.strip_empty_fields = True
    if args.no_position_log:
        opts.include_position_log = False
    if args.drop_minute:
        opts.drop_minute_arrays = True
    if args.minute_only:
        opts.minute_only_timeseries = True
    if args.no_combat_log:
        opts.include_combat_log = False
    if args.combat_key_only:
        opts.combat_log_key_only = True
    if args.combat_heroes_only:
        opts.combat_log_heroes_only = True
    if args.no_visibility:
        opts.include_hero_visibility = False
        opts.include_entity_visibility = False
    if args.no_analysis:
        opts.include_analysis_pregame = False
        opts.include_analysis_smoke = False
        opts.include_analysis_roshan = False
        opts.include_analysis_farming = False
        opts.include_analysis_fight_pos = False
    if args.no_timelines:
        opts.include_fight_timelines = False
    if args.no_opendota:
        opts.include_opendota_api = False
    if args.no_disconnects:
        opts.include_disconnects = False
    if args.no_draft:
        opts.include_draft = False
    if args.no_chat_wheel_dict:
        opts.include_chat_wheel_dict = False
    if args.no_map_lines:
        opts.include_map_lines = False
    if args.no_pregame:
        opts.include_analysis_pregame = False
    if args.vision_summary:
        opts.include_vision_summary = True
    if args.no_vision_summary:
        opts.include_vision_summary = False

    if args.slim_logs:
        opts.slim_event_logs = True
    if args.kills_important:
        opts.kills_important_only = True
    if args.skip_consumables:
        opts.skip_consumable_purchases = True
    if args.slim_ledger:
        opts.slim_gold_ledger = True
    if args.no_slim_fights:
        opts.slim_fights = False
    elif args.slim_fights:
        opts.slim_fights = True
    if args.compact_user_events:
        opts.compact_user_events = True
    if args.compact_vision_runes:
        opts.compact_vision_and_runes = True
    if args.no_grid:
        opts.grid_coordinates = False
    elif args.grid:
        opts.grid_coordinates = True
    if args.no_delta_pos:
        opts.delta_pos_grid = False
    elif args.delta_pos:
        opts.delta_pos_grid = True
    if args.strip_prefixes:
        opts.strip_npc_prefixes = True
    if args.no_dedup:
        opts.dedup_shared_data = False
    elif args.dedup:
        opts.dedup_shared_data = True
    if args.sparse_max_hp:
        opts.sparse_max_hp = True
    if args.no_compact_tuples:
        opts.compact_tuples = False
    elif args.compact_tuples:
        opts.compact_tuples = True
    if args.drop_economy:
        opts.drop_economy_arrays = True
    if args.net_worth_only:
        opts.keep_net_worth_only = True
    if args.ledger_final_only:
        opts.gold_ledger_final_only = True
    if args.drop_tech_ids:
        opts.drop_player_tech_ids = True
    if args.damage_important:
        opts.damage_important_only = True

    if args.fight_kills:
        opts.include_fight_kill_feed = True
    if args.no_fight_kills:
        opts.include_fight_kill_feed = False
    if args.minute_milestones:
        opts.include_minute_milestones = True
    if args.no_minute_milestones:
        opts.include_minute_milestones = False
    if args.player_breakdowns:
        opts.include_player_breakdowns = True
    if args.no_player_breakdowns:
        opts.include_player_breakdowns = False
    if args.key_events:
        opts.include_key_events = True
    if args.no_key_events:
        opts.include_key_events = False
    if args.no_match_profile:
        opts.include_match_profile = False
        opts.fetch_ranks = False
    if args.no_ranks:
        opts.fetch_ranks = False
    elif args.fetch_ranks:
        opts.fetch_ranks = opts.include_match_profile
    if args.no_compact_v2:
        opts.ultra_compact_v2 = False
    elif args.compact_v2:
        opts.ultra_compact_v2 = True

    return opts


def _configure_stdio() -> None:
    """Avoid cp1251/cp866 crashes when printing Unicode symbols in Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _detach_windows_console_for_gui() -> None:
    """Hide/detach the inherited Windows console window when launching frozen GUI mode."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if hwnd:
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
        kernel32.FreeConsole()
    except Exception:
        pass


def _read_json_any_compression(src_path: Path) -> dict:
    """Read raw, .gz, or .zst JSON into a Python dict."""
    import gzip

    low = src_path.name.lower()
    if low.endswith(".gz"):
        with gzip.open(src_path, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    if low.endswith(".zst"):
        try:
            import zstandard as zstd  # type: ignore

            with src_path.open("rb") as fh:
                data = zstd.ZstdDecompressor().decompress(fh.read())
            return json.loads(data.decode("utf-8"))
        except Exception:
            pass
    return json.loads(src_path.read_text(encoding="utf-8"))


def _run_decode_command(src_path: Path, out_dir: Path, *, pretty: bool, quiet: bool) -> int:
    from dota_json.decoder import decode_compact_v2
    from dota_json.parser_engine import write_json_file

    if not src_path.exists():
        print(f"Файл не найден: {src_path}", file=sys.stderr)
        return 1
    payload = _read_json_any_compression(src_path)
    decoded = decode_compact_v2(payload)
    stem = src_path.name
    for ext in (".json.gz", ".json.zst", ".json"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
            break
    target_dir = src_path.parent if out_dir == DEFAULT_DOWNLOADS_DIR else out_dir
    out_path, size_bytes = write_json_file(
        decoded,
        target_dir / f"{stem}_decoded.json",
        pretty=pretty,
        compress_format="none",
    )
    if not quiet:
        print(f"Декодированный JSON сохранён: {out_path} ({size_bytes / (1024 * 1024):.2f} МБ)")
    return 0


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    targets: list[str] = [str(t).strip() for t in (args.target or []) if str(t).strip()]

    if args.update_dict:
        from dota_json.dict_updater import update_dictionaries

        try:
            stats = update_dictionaries(log=None if args.quiet else print)
        except Exception as exc:
            print(f"\nОшибка обновления словаря: {exc}", file=sys.stderr)
            return 1
        if not args.quiet:
            print(
                f"Словари обновлены: chat_wheel={stats['chat_wheel_total']} "
                f"(+{stats['chat_wheel_added']} новых, ~{stats['chat_wheel_updated']} обновлено), "
                f"hero_lines={stats['hero_lines_total']} ({stats['hero_lines_delta']:+d}), "
                f"ability_ids={stats['ability_ids_total']} (+{stats['ability_ids_added']})"
            )
        if not targets and not args.decode:
            return 0

    if args.decode:
        try:
            return _run_decode_command(
                args.decode,
                args.out,
                pretty=bool(args.pretty),
                quiet=bool(args.quiet),
            )
        except Exception as exc:
            print(f"\nОшибка декодирования: {exc}", file=sys.stderr)
            return 1

    if args.gui or not targets:
        from dota_json.gui import launch_gui

        _detach_windows_console_for_gui()
        try:
            launch_gui(initial_input=targets[0] if targets else "")
        except Exception as exc:
            if os.name != "nt" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
                print(
                    "Графическая среда недоступна (нет DISPLAY/WAYLAND_DISPLAY). "
                    "Запустите парсер через CLI, например: dota-replay-json <MATCH_ID>",
                    file=sys.stderr,
                )
                return 1
            print(f"Не удалось запустить GUI: {exc}", file=sys.stderr)
            return 1
        return 0

    opts = _build_cli_export_options(args)
    total_targets = len(targets)

    for idx, target in enumerate(targets, start=1):
        prefix = f"[{idx}/{total_targets}] " if total_targets > 1 else ""
        if total_targets > 1 and not args.quiet:
            print(f"\n{prefix}Обработка: {target}", flush=True)

        last_stage = ""

        def _on_progress(stage: str, pct: float | None, msg: str) -> None:
            nonlocal last_stage
            if args.quiet:
                return
            if stage == "parse" and pct is not None:
                print(f"\r{prefix}{msg:<76}", end="", flush=True)
                last_stage = stage
            else:
                if last_stage == "parse":
                    print()
                print(f"{prefix}{msg}", flush=True)
                last_stage = stage

        try:
            summary = process_replay(
                target,
                output_dir=args.out,
                options=opts,
                delete_dem_after=args.delete_dem,
                overwrite=not args.no_overwrite,
                on_progress=_on_progress,
            )
        except Exception as exc:
            print(f"\n{prefix}Ошибка: {exc}", file=sys.stderr)
            return 1

        dur_m, dur_s = divmod(summary.duration_s, 60)
        winner = (
            "Radiant"
            if summary.radiant_win is True
            else "Dire"
            if summary.radiant_win is False
            else "Unknown"
        )
        if not args.quiet:
            print(
                f"\n{prefix}Матч {summary.match_id} | {summary.radiant_team} {summary.radiant_score}:"
                f"{summary.dire_score} {summary.dire_team} | Winner: {winner} | {dur_m}:{dur_s:02d}"
            )
        print(
            f"{prefix}Файл сохранён: {summary.output_path} "
            f"({summary.file_size_bytes / (1024 * 1024):.2f} МБ)"
        )
        if args.ai_prompt:
            print("\n--- Промпт для ИИ ---")
            print(
                build_ai_coaching_prompt(
                    summary,
                    is_compact_v2=bool(opts.ultra_compact_v2),
                )
            )
            print("---------------------")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
