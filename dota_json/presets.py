"""Unified export presets shared across Desktop GUI, Mobile Kivy UI, and CLI."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from dota_json.parser_engine import ExportOptions

PRESET_LABELS: dict[str, str] = {
    "max": "Максимум (всё)",
    "minmax": "Min-Max (стандарт)",
    "min": "Минимум (~100–140 КБ)",
}

PRESET_DESCRIPTIONS: dict[str, str] = {
    "max": "Все данные без сжатия: полный combat_log, графики 1с, видимость, таймлайны боёв и вся конкретика.",
    "minmax": (
        "Базовый стандарт (~150–220 КБ): адаптивный шаг + Variant B lossless v2 (delta-ряды, "
        "таблицы, короткие ключи и таблица строк), ранги, тиры, фраги в драках и вся конкретика."
    ),
    "min": (
        "Сверхлёгкий режим (~100–140 КБ): summary, match_profile, бои с фрагами, ключевые события, "
        "лайнинг, тайминги предметов и ХП/мана без позиций, пингов и лишних таблиц."
    ),
}


def build_preset_options(preset_id: str = "minmax", **overrides: Any) -> ExportOptions:
    """Return a configured ``ExportOptions`` for ``max``, ``minmax`` (default), or ``min``."""
    key = preset_id.lower().strip()
    if key == "ultra":
        key = "min"

    if key == "max":
        opts = ExportOptions(
            optimize_size=False,
            adaptive_timeseries=False,
            adaptive_tight=False,
            sample_interval_s=1,
            include_position_log=True,
            drop_minute_arrays=False,
            minute_only_timeseries=False,
            strip_empty_fields=False,
            compress_format="none",
            pretty=False,
            include_combat_log=True,
            adaptive_combat_log=False,
            adaptive_user_events=False,
            include_analysis_pregame=True,
            include_analysis_smoke=True,
            include_analysis_roshan=True,
            include_analysis_farming=True,
            include_analysis_fight_pos=True,
            include_fight_timelines=True,
            include_neutral_creeps=True,
            include_hero_visibility=True,
            include_entity_visibility=True,
            include_chat=True,
            include_pings=True,
            include_map_lines=True,
            include_disconnects=True,
            include_draft=True,
            include_chat_wheel_dict=True,
            include_courier_snapshots=True,
            include_ability_snapshots=True,
            include_embedded_proto=True,
            include_opendota_api=True,
            include_summary=True,
            extract_ability_build=True,
            include_key_item_timings=True,
            include_tower_timings=True,
            include_laning_summary=True,
            include_vision_summary=True,
            include_uptime_stats=True,
            include_phase_breakdown=True,
            slim_event_logs=False,
            kills_important_only=False,
            skip_consumable_purchases=False,
            slim_gold_ledger=False,
            slim_fights=False,
            compact_user_events=False,
            compact_vision_and_runes=False,
            grid_coordinates=False,
            delta_pos_grid=False,
            strip_npc_prefixes=False,
            dedup_shared_data=False,
            sparse_max_hp=False,
            compact_tuples=False,
            drop_economy_arrays=False,
            keep_net_worth_only=False,
            gold_ledger_final_only=False,
            drop_player_tech_ids=False,
            damage_important_only=False,
            include_fight_kill_feed=True,
            include_minute_milestones=True,
            include_player_breakdowns=True,
            include_key_events=True,
            include_match_profile=True,
            fetch_ranks=True,
            ultra_compact_v2=False,
        )
    elif key == "min":
        opts = ExportOptions(
            optimize_size=True,
            adaptive_timeseries=True,
            adaptive_tight=True,
            sample_interval_s=5,
            include_position_log=False,
            drop_minute_arrays=True,
            minute_only_timeseries=False,
            strip_empty_fields=True,
            compress_format="none",
            pretty=False,
            include_combat_log=False,
            adaptive_combat_log=False,
            adaptive_user_events=False,
            include_analysis_pregame=False,
            include_analysis_smoke=False,
            include_analysis_roshan=False,
            include_analysis_farming=False,
            include_analysis_fight_pos=False,
            include_fight_timelines=False,
            include_neutral_creeps=False,
            include_hero_visibility=False,
            include_entity_visibility=False,
            include_chat=False,
            include_pings=False,
            include_map_lines=False,
            include_disconnects=True,
            include_draft=True,
            include_chat_wheel_dict=False,
            include_courier_snapshots=False,
            include_ability_snapshots=False,
            include_embedded_proto=False,
            include_opendota_api=False,
            include_summary=True,
            extract_ability_build=False,
            include_key_item_timings=True,
            include_tower_timings=True,
            include_laning_summary=True,
            include_vision_summary=False,
            include_uptime_stats=False,
            include_phase_breakdown=True,
            slim_event_logs=True,
            kills_important_only=True,
            skip_consumable_purchases=True,
            slim_gold_ledger=True,
            slim_fights=True,
            compact_user_events=True,
            compact_vision_and_runes=True,
            grid_coordinates=True,
            delta_pos_grid=False,
            strip_npc_prefixes=True,
            dedup_shared_data=True,
            sparse_max_hp=True,
            compact_tuples=True,
            drop_economy_arrays=True,
            keep_net_worth_only=False,
            gold_ledger_final_only=True,
            drop_player_tech_ids=True,
            damage_important_only=True,
            include_fight_kill_feed=True,
            include_minute_milestones=False,
            include_player_breakdowns=False,
            include_key_events=True,
            include_match_profile=True,
            fetch_ranks=True,
            ultra_compact_v2=True,
        )
    else:
        # "minmax" — new default standard
        opts = ExportOptions(
            optimize_size=True,
            adaptive_timeseries=True,
            adaptive_tight=True,
            sample_interval_s=1,
            include_position_log=True,
            drop_minute_arrays=True,
            minute_only_timeseries=False,
            strip_empty_fields=True,
            compress_format="none",
            pretty=False,
            include_combat_log=False,
            adaptive_combat_log=False,
            adaptive_user_events=True,
            include_analysis_pregame=True,
            include_analysis_smoke=True,
            include_analysis_roshan=True,
            include_analysis_farming=False,
            include_analysis_fight_pos=False,
            include_fight_timelines=False,
            include_neutral_creeps=False,
            include_hero_visibility=False,
            include_entity_visibility=False,
            include_chat=True,
            include_pings=True,
            include_map_lines=False,
            include_disconnects=True,
            include_draft=True,
            include_chat_wheel_dict=True,
            include_courier_snapshots=False,
            include_ability_snapshots=False,
            include_embedded_proto=False,
            include_opendota_api=False,
            include_summary=True,
            extract_ability_build=True,
            include_key_item_timings=True,
            include_tower_timings=True,
            include_laning_summary=True,
            include_vision_summary=True,
            include_uptime_stats=True,
            include_phase_breakdown=True,
            slim_event_logs=True,
            kills_important_only=True,
            skip_consumable_purchases=True,
            slim_gold_ledger=True,
            slim_fights=True,
            compact_user_events=True,
            compact_vision_and_runes=True,
            grid_coordinates=True,
            delta_pos_grid=True,
            strip_npc_prefixes=True,
            dedup_shared_data=True,
            sparse_max_hp=True,
            compact_tuples=True,
            drop_economy_arrays=False,
            keep_net_worth_only=True,
            gold_ledger_final_only=True,
            drop_player_tech_ids=True,
            damage_important_only=True,
            include_fight_kill_feed=True,
            include_minute_milestones=True,
            include_player_breakdowns=True,
            include_key_events=True,
            include_match_profile=True,
            fetch_ranks=True,
            ultra_compact_v2=True,
        )

    if overrides:
        opts = replace(opts, **overrides)
    return opts


def build_ai_coaching_prompt(
    summary: Any = None,
    *,
    hero_name: str | None = None,
    json_filename: str | None = None,
    is_compact_v2: bool = True,
) -> str:
    """Build a structured LLM coaching prompt referencing a real exported match JSON."""
    match_id = getattr(summary, "match_id", None) if summary is not None else None
    out_path = getattr(summary, "output_path", None) if summary is not None else None
    fname = json_filename or (out_path.name if out_path is not None else (f"{match_id}.json" if match_id else "<match_id>.json"))
    dur_s = int(getattr(summary, "duration_s", 0) or 0) if summary is not None else 0
    dur_str = f"{dur_s // 60}:{dur_s % 60:02d}" if dur_s > 0 else "—"

    hero_line = (
        f"Фокус разбора — мой герой: **{hero_name}** (найди его в `players` и сопоставь с остальными игроками)."
        if hero_name and hero_name != "Все игроки (общий разбор)"
        else "Разбери ключевых героев обеих команд, драфт, темп игры и главные причины победы/поражения."
    )

    v2_note = (
        "- Если в корне файла есть ключ `_v2`, это lossless-схема **Variant B (compact_v2)**: "
        "`_v2.s` — таблица частых строк (`$0`, `$1`, ...), `_v2.k` — карта коротких ключей, "
        "`_v2.h` — карта сокращений имён героев (`0..9`), `_v2.schemas` — легенда кортежей, "
        "`_v2.zd` — список bool/zero-полей, опущенных при нуле.\n"
        if is_compact_v2
        else ""
    )

    match_header = (
        f"Матч ID: `{match_id}` | Длительность: `{dur_str}` | Файл: `{fname}`\n"
        if match_id
        else f"Прикреплённый файл: `{fname}`\n"
    )

    return (
        f"Ты — профессиональный аналитик и тренер по Dota 2 (8000+ MMR). "
        f"Проанализируй прикреплённый JSON-файл реплея Dota 2 (`{fname}`).\n\n"
        f"{match_header}"
        f"{hero_line}\n\n"
        f"Подсказки по структуре JSON:\n"
        f"{v2_note}"
        f"- `summary`: итог матча, пики/драфт, `economy` (пики преимущества Radiant/Dire и крупнейший камбэк), "
        f"`lanes` (исход линий top/mid/bot), Рошаны/Терзатели/Аегисы.\n"
        f"- `players` и `advanced_analytics`: экономика (`gold_ledger`, `net_worth_t` / `nw_t`), раскачка (`ability_build`), "
        f"`key_item_timings`, `laning_summary`, `vision_summary`, `phase_breakdown`, `uptime_stats`.\n"
        f"- `analysis` / `fights` / `key_events`: таймлайны смоков, драк (с хронологией фрагов и байбеков) и ключевых объективов.\n\n"
        f"Что мне нужно от разбора:\n"
        f"1. **Общая картина и драфт**: у кого был сильнее драфт/лейнинг и где сломалась игра (конкретные минуты и переломы нетворса).\n"
        f"2. **Лейнинг (0–10 мин)**: крипы, денаи, ключевые ошибки на линии и ранние ротации.\n"
        f"3. **Предметы и билд**: оценка выбора артефактов, их таймингов и порядка прокачки скиллов/талантов.\n"
        f"4. **Драки, вижен и карта**: позиционка, участие в тимфайтах, эффективность вардов (обзоры/деварды), смоки, Рошан и Терзатель.\n"
        f"5. **Топ-3 конкретных точки роста** с точными таймкодами из файла.\n"
        f"Опирайся строго на числа и таймкоды из JSON; ничего не выдумывай."
    )
