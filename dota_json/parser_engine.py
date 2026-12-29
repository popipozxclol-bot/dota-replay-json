"""Full-fidelity Dota 2 Source 2 replay parser and configurable JSON builder."""

from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dota_json.mobile_compat import install_mobile_compat

install_mobile_compat()

import gem

try:
    import orjson
except ImportError:  # Android / pure-Python environments without Rust orjson
    orjson = None  # type: ignore[assignment]

try:
    import zstandard
except ImportError:  # Android / pure-Python environments without C zstandard
    zstandard = None  # type: ignore[assignment]
from google.protobuf.json_format import MessageToDict
from gem.combat.aggregator import _CombatAggregator
from gem.combat.log import CombatLogEntry
from gem.extractors.courier import CourierExtractor
from gem.extractors.draft import DraftExtractor
from gem.extractors.gold_ledger import BuybackSpendTracker
from gem.extractors.intervals import IntervalExtractor
from gem.extractors.neutral_camps import NeutralCampExtractor
from gem.extractors.objectives import ObjectivesExtractor
from gem.extractors.players import PlayerExtractor
from gem.extractors.runes import RuneExtractor
from gem.extractors.smoke_vision import SmokeExtractor, VisionModifierExtractor
from gem.extractors.visibility import VisibilityExtractor
from gem.extractors.wards import WardsExtractor
from gem.parser import ReplayParser, _parse_proto
from gem.proto.dota_usermessages_pb2 import (
    CDOTAUserMsg_AbilityPing,
    CDOTAUserMsg_ChatWheel,
    CDOTAUserMsg_GlyphAlert,
    CDOTAUserMsg_LocationPing,
    CDOTAUserMsg_MapLine,
    CDOTAUserMsg_RadarAlert,
    CDOTAUserMsg_TipAlert,
    CHAT_MESSAGE_DISCONNECT,
    CHAT_MESSAGE_DISCONNECT_WAIT_FOR_RECONNECT,
    CHAT_MESSAGE_HERO_BANNED,
    CHAT_MESSAGE_PLAYER_ABANDONED,
    CHAT_MESSAGE_PLAYER_ABANDONED_AFK,
    CHAT_MESSAGE_PLAYER_ABANDONED_DISCONNECTED_TOO_LONG,
    CHAT_MESSAGE_RECONNECT,
    DOTA_UM_AbilityPing,
    DOTA_UM_ChatWheel,
    DOTA_UM_GlyphAlert,
    DOTA_UM_LocationPing,
    DOTA_UM_MapLine,
    DOTA_UM_RadarAlert,
    DOTA_UM_TipAlert,
)
from gem.results.assembly import _ChatEventTime, build_parsed_match
from gem.results.models import ChatEntry, NeutralItemFoundEvent, ParsedMatch
from gem.results.serialization import SCHEMA_VERSION, to_dict

from dota_json import __version__ as APP_VERSION
from dota_json.adaptive import (
    apply_adaptive_combat_log,
    apply_adaptive_timeseries,
    apply_adaptive_user_events,
)
from dota_json.analytics import (
    LANE_NAMES,
    LANE_ROLE_NAMES,
    annotate_fights_kill_feed,
    build_chat_wheel_dict,
    build_disconnect_events,
    build_draft_summary,
    build_key_events,
    build_match_and_player_profiles,
    build_match_summary,
    build_pregame_summary,
    clean_team_name,
    compute_building_timings,
    compute_key_item_timings,
    compute_laning_summary,
    compute_phase_breakdown,
    compute_uptime_stats,
    compute_vision_summary,
    enrich_human_names_in_place,
    enrich_map_regions_in_place,
    enrich_time_strings_in_place,
    extract_ability_build,
    reattribute_fight_damage,
    recompute_stuns_dealt,
    resolve_ability_name_by_id,
    resolve_ability_ping_type,
    resolve_chat_wheel_phrase,
    resolve_first_blood,
    resolve_ping_source,
    resolve_ping_type,
    tick_to_game_seconds,
)
from dota_json.fetcher import (
    CancelCheck,
    CancelledError,
    ProgressCallback,
    fetch_opendota_player_ranks,
    steam64_to_account_id,
)
from dota_json.slimmer import apply_slim_optimizations

_EXTRA_USER_MESSAGE_PARSERS: dict[int, tuple[str, type[Any]]] = {
    DOTA_UM_LocationPing: ("location_pings", CDOTAUserMsg_LocationPing),
    DOTA_UM_MapLine: ("map_lines", CDOTAUserMsg_MapLine),
    DOTA_UM_AbilityPing: ("ability_pings", CDOTAUserMsg_AbilityPing),
    DOTA_UM_ChatWheel: ("chat_wheel", CDOTAUserMsg_ChatWheel),
    DOTA_UM_TipAlert: ("tips", CDOTAUserMsg_TipAlert),
    DOTA_UM_GlyphAlert: ("glyph_alerts", CDOTAUserMsg_GlyphAlert),
    DOTA_UM_RadarAlert: ("radar_alerts", CDOTAUserMsg_RadarAlert),
}

_SECOND_SERIES_KEYS = (
    "times",
    "gold_t",
    "total_earned_gold_t",
    "net_worth_t",
    "lh_t",
    "dn_t",
    "xp_t",
    "total_earned_xp_t",
    "hp_t",
    "max_hp_t",
    "mana_t",
    "max_mana_t",
    "position_log",
)

_MINUTE_SERIES_KEYS = (
    "times_min",
    "game_times_min",
    "gold_t_min",
    "total_earned_gold_t_min",
    "total_earned_xp_t_min",
    "net_worth_t_min",
    "lh_t_min",
    "dn_t_min",
    "xp_t_min",
    "total_hero_damage_t_min",
    "total_hero_healing_t_min",
    "total_deaths_t_min",
    "total_stuns_t_min",
)

_MILESTONE_MINUTE_KEYS = frozenset(
    {
        "lh_t_min",
        "dn_t_min",
        "xp_t_min",
        "total_hero_damage_t_min",
    }
)

_KEY_COMBAT_LOG_TYPES = frozenset(
    {
        "DEATH",
        "PURCHASE",
        "BUYBACK",
        "PICKUP_RUNE",
        "FIRST_BLOOD",
        "TEAM_BUILDING_KILL",
        "GAME_STATE",
        "KILLSTREAK",
        "MULTIKILL",
    }
)


@dataclass(slots=True)
class ExportOptions:
    """Controls compression, filtering, enrichment, and analytics layers."""

    # Section 1: Compression & time-series sampling
    optimize_size: bool = False
    adaptive_timeseries: bool = False
    adaptive_tight: bool = False
    sample_interval_s: int = 1  # 1, 5, 10, 30, 60
    include_position_log: bool = True
    drop_minute_arrays: bool = False
    minute_only_timeseries: bool = False
    strip_empty_fields: bool = False
    compress_format: str = "none"  # "none", "gzip", "zstd"
    pretty: bool = False

    # Section 2: Combat log & events filtering
    include_combat_log: bool = True
    adaptive_combat_log: bool = False
    adaptive_user_events: bool = False
    combat_log_key_only: bool = False
    combat_log_damage: bool = True
    combat_log_heal: bool = True
    combat_log_modifiers: bool = True
    combat_log_casts: bool = True
    combat_log_heroes_only: bool = False

    # Section 3: Granular replay sections
    include_analysis_pregame: bool = True
    include_analysis_smoke: bool = True
    include_analysis_roshan: bool = True
    include_analysis_farming: bool = True
    include_analysis_fight_pos: bool = True
    include_fight_timelines: bool = True
    include_neutral_creeps: bool = True
    include_hero_visibility: bool = True
    include_entity_visibility: bool = True
    include_chat: bool = True
    include_pings: bool = True
    include_map_lines: bool = True
    include_disconnects: bool = True
    include_draft: bool = True
    include_chat_wheel_dict: bool = True
    include_courier_snapshots: bool = True
    include_ability_snapshots: bool = True
    include_embedded_proto: bool = True
    include_opendota_api: bool = True

    # Section 4: Enrichments & readability
    add_time_strings: bool = True
    resolve_human_names: bool = True
    add_map_regions: bool = True
    include_summary: bool = True
    extract_ability_build: bool = True

    # Section 5: Advanced analytics
    include_key_item_timings: bool = True
    include_tower_timings: bool = True
    include_laning_summary: bool = True
    include_vision_summary: bool = True
    include_uptime_stats: bool = True
    include_phase_breakdown: bool = True

    # Section 6: Ultra-Slim / Lossless optimizations (slim_dota_json)
    slim_event_logs: bool = False
    kills_important_only: bool = False
    skip_consumable_purchases: bool = False
    slim_gold_ledger: bool = False
    slim_fights: bool = False
    compact_user_events: bool = False
    compact_vision_and_runes: bool = False
    grid_coordinates: bool = False
    delta_pos_grid: bool = False
    strip_npc_prefixes: bool = False
    dedup_shared_data: bool = False
    sparse_max_hp: bool = False
    compact_tuples: bool = False
    drop_economy_arrays: bool = False
    keep_net_worth_only: bool = False
    gold_ledger_final_only: bool = False
    drop_player_tech_ids: bool = False
    damage_important_only: bool = False
    include_fight_kill_feed: bool = False
    include_minute_milestones: bool = False
    include_player_breakdowns: bool = False
    include_key_events: bool = False
    include_match_profile: bool = True
    fetch_ranks: bool = True
    ultra_compact_v2: bool = False


@dataclass(slots=True)
class ExportSummary:
    """Summary returned after successfully writing the output file."""

    match_id: int
    output_path: Path
    file_size_bytes: int
    duration_s: int
    radiant_win: bool | None
    radiant_score: int
    dire_score: int
    radiant_team: str
    dire_team: str
    parse_seconds: float
    total_seconds: float
    combat_log_count: int
    fights_count: int
    players_summary: list[dict[str, Any]]


def peek_total_ticks(dem_path: Path) -> int | None:
    """Read the final DEM_FileInfo tick from the Source 2 .dem footer in <1 ms."""
    try:
        with dem_path.open("rb") as f:
            header = f.read(16)
            if len(header) < 16 or header[:8] != b"PBDEMS2\x00":
                return None
            off1 = struct.unpack("<i", header[8:12])[0]
            if off1 <= 16 or off1 >= dem_path.stat().st_size:
                return None
            f.seek(off1)

            def _read_varint() -> int:
                res = 0
                shift = 0
                while True:
                    b = f.read(1)
                    if not b:
                        raise EOFError
                    val = b[0]
                    res |= (val & 0x7F) << shift
                    if not (val & 0x80):
                        return res
                    shift += 7

            _cmd = _read_varint()
            tick = _read_varint()
            return tick if tick > 0 else None
    except Exception:
        return None


def _format_clock(seconds: int | None) -> str:
    if seconds is None:
        return "pregame"
    sign = "-" if seconds < 0 else ""
    s = abs(int(seconds))
    return f"{sign}{s // 60}:{s % 60:02d}"


class _DetailedReplayParser(ReplayParser):
    """ReplayParser extension capturing extra user messages alongside gem extractors."""

    def __init__(self, source: str | Path | bytes, *, collect_user_events: bool = True) -> None:
        super().__init__(source)
        self._collect_user_events = collect_user_events
        self.extra_user_events: dict[str, list[dict[str, Any]]] = {
            bucket: [] for bucket, _ in _EXTRA_USER_MESSAGE_PARSERS.values()
        }

    def _capture_extra_user_msg(self, msg_type: int, payload: bytes) -> None:
        if not self._collect_user_events:
            return
        spec = _EXTRA_USER_MESSAGE_PARSERS.get(msg_type)
        if spec is None:
            return
        bucket, proto_cls = spec
        msg = proto_cls()
        try:
            _parse_proto(msg, payload)
        except Exception:
            return
        record = MessageToDict(msg, preserving_proto_field_name=True)
        record["tick"] = self.tick
        if self.game_time_s is not None:
            record["game_time_s"] = self.game_time_s
        if msg_type == DOTA_UM_LocationPing:
            lp = record.get("location_ping")
            if isinstance(lp, dict):
                if isinstance(lp.get("x"), (int, float)):
                    lp["x"] = lp["x"] + 16384
                if isinstance(lp.get("y"), (int, float)):
                    lp["y"] = lp["y"] + 16384
            if self.entity_manager is not None:
                tgt_idx = record.get("location_ping", {}).get("target")
                if isinstance(tgt_idx, int) and tgt_idx >= 0:
                    ent = self.entity_manager.find(tgt_idx)
                    if ent is not None:
                        pid = ent.get_int32("m_iPlayerID")
                        if isinstance(pid, int) and 0 <= pid < 10:
                            record["target_pid"] = pid
                        cname = ent.get_class_name()
                        if cname:
                            record["target_class"] = cname
        elif msg_type == DOTA_UM_MapLine:
            ml = record.get("mapline")
            if isinstance(ml, dict):
                if isinstance(ml.get("x"), (int, float)):
                    ml["x"] = ml["x"] + 16384
                if isinstance(ml.get("y"), (int, float)):
                    ml["y"] = ml["y"] + 16384
        elif msg_type == DOTA_UM_AbilityPing:
            ab_id = record.get("ability_id")
            if isinstance(ab_id, int) and ab_id > 0:
                ab_name = resolve_ability_name_by_id(ab_id)
                if ab_name:
                    record["ability_name"] = ab_name
        self.extra_user_events[bucket].append(record)

    def _dispatch_inner(self, type_id: int, payload: bytes) -> None:
        super()._dispatch_inner(type_id, payload)
        self._capture_extra_user_msg(type_id, payload)

    def _on_user_message(self, msg: Any) -> None:
        super()._on_user_message(msg)
        self._capture_extra_user_msg(msg.msg_type, msg.msg_data)


def _subsample_list(items: list[Any], step: int) -> list[Any]:
    if step <= 1 or len(items) <= 2:
        return items
    sampled = items[::step]
    if sampled[-1] != items[-1]:
        sampled.append(items[-1])
    return sampled


def _filter_combat_log(entries: list[dict[str, Any]], opts: ExportOptions) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    for entry in entries:
        ltype = entry.get("log_type", "")

        if opts.combat_log_key_only and ltype not in _KEY_COMBAT_LOG_TYPES:
            continue

        if not opts.combat_log_damage and ltype == "DAMAGE":
            continue
        if not opts.combat_log_heal and ltype == "HEAL":
            continue
        if not opts.combat_log_modifiers and ltype in ("MODIFIER_ADD", "MODIFIER_REMOVE"):
            continue
        if not opts.combat_log_casts and ltype in ("ABILITY", "ITEM"):
            continue

        if opts.combat_log_heroes_only:
            is_hero_ev = (
                bool(entry.get("attacker_is_hero"))
                or bool(entry.get("target_is_hero"))
                or ltype in ("PURCHASE", "BUYBACK", "PICKUP_RUNE", "GAME_STATE", "KILLSTREAK", "MULTIKILL")
            )
            if not is_hero_ev:
                continue

        filtered.append(entry)
    return filtered


def _round_floats_recursive(obj: Any, ndigits: int = 3) -> Any:
    if isinstance(obj, float):
        rounded = round(obj, ndigits)
        return int(rounded) if rounded.is_integer() else rounded
    if isinstance(obj, list):
        return [_round_floats_recursive(x, ndigits) for x in obj]
    if isinstance(obj, dict):
        return {k: _round_floats_recursive(v, ndigits) for k, v in obj.items()}
    return obj


def _strip_empty_recursive(obj: Any) -> Any:
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            v_clean = _strip_empty_recursive(v)
            if v_clean is None or v_clean == "" or v_clean == [] or v_clean == {}:
                continue
            cleaned[k] = v_clean
        return cleaned
    if isinstance(obj, list):
        cleaned_list = []
        for item in obj:
            item_clean = _strip_empty_recursive(item)
            if item_clean is None or item_clean == "" or item_clean == [] or item_clean == {}:
                continue
            cleaned_list.append(item_clean)
        return cleaned_list
    return obj


def parse_detailed(
    dem_path: Path,
    *,
    options: ExportOptions | None = None,
    opendota_match: dict[str, Any] | None = None,
    replay_url: str | None = None,
    rank_cache_dir: Path | None = None,
    on_progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> tuple[ParsedMatch, dict[str, Any]]:
    """Parse a ``.dem`` file and assemble a configurable detailed JSON payload."""
    opts = options or ExportOptions()
    t_start = time.perf_counter()
    total_ticks = peek_total_ticks(dem_path)

    if on_progress:
        on_progress("parse", 0.0, f"Инициализация парсера ({dem_path.name})...")

    collect_user_events = opts.include_chat or opts.include_pings
    p = _DetailedReplayParser(dem_path, collect_user_events=collect_user_events)
    player_ext = PlayerExtractor()
    obj_ext = ObjectivesExtractor()
    ward_ext = WardsExtractor()
    courier_ext = CourierExtractor()
    draft_ext = DraftExtractor()
    interval_ext = IntervalExtractor()
    visibility_ext = VisibilityExtractor(player_ext)
    buyback_tracker = BuybackSpendTracker()
    rune_ext = RuneExtractor()
    neutral_camp_ext = NeutralCampExtractor()

    player_ext.attach(p)
    visibility_ext.attach(p)
    interval_ext.attach(p)
    obj_ext.attach(p)
    ward_ext.attach(p)
    courier_ext.attach(p)
    draft_ext.attach(p)
    buyback_tracker.attach(p)
    rune_ext.attach(p)
    neutral_camp_ext.attach(p)

    combat_agg = _CombatAggregator(player_ext)
    p.on_combat_log_entry(combat_agg.on_entry)

    all_entries: list[CombatLogEntry] = []
    p.on_combat_log_entry(all_entries.append)

    chat_entries: list[ChatEntry] = []
    p.on_chat_message(chat_entries.append)

    neutral_item_finds: list[NeutralItemFoundEvent] = []
    p.on_neutral_item_found(neutral_item_finds.append)

    chat_event_times: list[_ChatEventTime] = []
    p.on_chat_event(
        lambda event, tick: chat_event_times.append(
            _ChatEventTime(
                event.type,
                event.playerid_1,
                event.value,
                tick,
                p.opendota_tick_start_raw_s,
                player_id_2=event.playerid_2,
            )
        )
    )

    smoke_ext = SmokeExtractor(player_ext)
    vision_mod_ext = VisionModifierExtractor(player_ext)
    smoke_ext.attach(p)
    vision_mod_ext.attach(p)

    conn_transitions: list[tuple[int, int, int | None, int]] = []
    latest_pr_entity: Any = None
    if opts.include_disconnects or opts.include_match_profile:
        prev_conn: dict[int, int] = {}

        def _on_pr_entity(ent: Any, _op: Any) -> None:
            nonlocal latest_pr_entity
            latest_pr_entity = ent
            if opts.include_disconnects:
                for slot in range(10):
                    val = ent.get_int32(f"m_vecPlayerData.{slot:04d}.m_iConnectionState")
                    if val is not None and prev_conn.get(slot) != val:
                        conn_transitions.append((p.tick, slot, prev_conn.get(slot), val))
                        prev_conn[slot] = val

        p._on_entity_filtered(_on_pr_entity, class_names=("CDOTA_PlayerResource",))

    last_report_t = 0.0

    def _on_tick(_net_tick: int) -> None:
        nonlocal last_report_t
        if is_cancelled is not None and is_cancelled():
            raise CancelledError("Парсинг отменён пользователем.")
        now = time.monotonic()
        if on_progress and (now - last_report_t >= 0.25):
            last_report_t = now
            clock_str = _format_clock(p.game_time_s)
            if total_ticks:
                pct = min(0.99, max(0.0, p.tick / total_ticks))
                on_progress(
                    "parse",
                    pct,
                    f"Парсинг тиков: {pct * 100:.1f}% ({p.tick:,} / {total_ticks:,} • игра {clock_str})",
                )
            else:
                on_progress("parse", None, f"Парсинг тика {p.tick:,} (игра {clock_str})...")

    p.on_tick_start(_on_tick)

    p.parse()
    draft_ext.finalize()
    ward_ext.finalize()
    smoke_events = smoke_ext.finalize()
    vision_modifier_events = vision_mod_ext.finalize()

    match = build_parsed_match(
        parser=p,
        player_ext=player_ext,
        obj_ext=obj_ext,
        ward_ext=ward_ext,
        courier_ext=courier_ext,
        draft_ext=draft_ext,
        combat_agg=combat_agg,
        all_entries=all_entries,
        chat_entries=chat_entries,
        smoke_events=smoke_events,
        vision_modifier_events=vision_modifier_events,
        vision_modifier_pairing_issues=vision_mod_ext.pairing_issues,
        neutral_item_finds=neutral_item_finds,
        interval_ext=interval_ext,
        hero_visibility_events=visibility_ext.events,
        entity_visibility_events=visibility_ext.entity_events,
        buyback_spends=buyback_tracker.spends,
        chat_event_times=chat_event_times,
        runes=rune_ext.finalize(),
        neutral_camp_ext=neutral_camp_ext,
    )

    if p.parse_error is not None and (not match.combat_log or not match.players or p.tick < 500):
        raise RuntimeError(
            f"Файл реплея {dem_path.name} ({dem_path.stat().st_size} Б) повреждён или обрезан "
            f"на тике {p.truncated_at_tick}: {p.parse_error}"
        )
    if p.parse_error is not None and on_progress:
        on_progress(
            "parse",
            None,
            f"Предупреждение: реплей оборвался на тике {p.truncated_at_tick} ({p.parse_error})",
        )

    t_parse = time.perf_counter()
    if is_cancelled is not None and is_cancelled():
        raise CancelledError("Операция отменена пользователем.")

    if on_progress:
        on_progress("analyze", None, "Запуск аналитики и сборки JSON...")

    # Fix controlled-group/summon/clone damage in fights and 2x ADD+REMOVE stuns before downstream summaries
    reattribute_fight_damage(match)
    fixed_stuns = recompute_stuns_dealt(match)
    for mp in match.players:
        if mp.player_id in fixed_stuns:
            mp.stuns_dealt = fixed_stuns[mp.player_id]

    # Resolve target_pid / target_class captured on LocationPing events to actual hero/entity names
    hero_by_pid = {mp.player_id: mp.hero_name for mp in match.players if mp.hero_name}
    for lp_ev in p.extra_user_events.get("location_pings") or []:
        t_pid = lp_ev.pop("target_pid", None)
        t_cls = lp_ev.pop("target_class", None)
        if isinstance(t_pid, int) and t_pid in hero_by_pid:
            lp_ev["target_name"] = hero_by_pid[t_pid]
        elif isinstance(t_cls, str) and t_cls:
            cleaned = (
                t_cls.removeprefix("CDOTA_Unit_Hero_")
                .removeprefix("CDOTA_Unit_")
                .removeprefix("CDOTA_BaseNPC_")
                .removeprefix("CDOTA_")
                .lower()
            )
            if cleaned:
                lp_ev["target_name"] = cleaned

    analysis_dict: dict[str, Any] = {}
    if opts.include_analysis_pregame:
        pregame_summary = build_pregame_summary(match, p.extra_user_events if collect_user_events else None)
        if pregame_summary is not None:
            analysis_dict["pregame"] = pregame_summary
    if opts.include_analysis_smoke:
        analysis_dict["smoke"] = to_dict(gem.build_smoke_analysis(match))
    if opts.include_analysis_roshan:
        analysis_dict["roshan_conversions"] = to_dict(gem.build_rosh_conversions(match))
    if opts.include_analysis_farming:
        analysis_dict["farming_routes"] = to_dict(gem.build_farming_routes(match))
    if opts.include_analysis_fight_pos:
        analysis_dict["fight_positioning"] = to_dict(gem.build_fight_positioning(match))

    fight_timelines: list[dict[str, Any]] | None = None
    if opts.include_fight_timelines:
        fight_timelines = []
        for idx, fight in enumerate(match.fights):
            if is_cancelled is not None and is_cancelled():
                raise CancelledError("Операция отменена пользователем.")
            tl = gem.build_fight_timeline(match, fight.start_tick, fight.end_tick)
            tl_dict = to_dict(tl)
            tl_dict["fight_index"] = idx
            fight_timelines.append(tl_dict)

    if on_progress:
        on_progress("serialize", None, "Сборка и сериализация JSON...")

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "gem_version": gem.__version__,
        "app_version": APP_VERSION,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }

    if opts.include_summary:
        payload["summary"] = build_match_summary(match)

    match_dict = to_dict(match)

    ranks_status: str | None = None
    if opts.include_match_profile:
        pr_player_info: dict[int, dict[str, Any]] = {}
        account_id_by_pid: dict[int, int] = {}

        if getattr(p, "match_details", None) is not None:
            for m_pl in getattr(p.match_details, "players", ()) or ():
                slot = getattr(m_pl, "player_slot", None)
                if isinstance(slot, int):
                    pid = slot if 0 <= slot < 5 else (5 + (slot - 128) if 128 <= slot <= 132 else None)
                    aid = steam64_to_account_id(getattr(m_pl, "account_id", None))
                    if pid is not None and aid is not None:
                        account_id_by_pid[pid] = aid

        for mp in match.players:
            if mp.player_id not in account_id_by_pid:
                aid = steam64_to_account_id(getattr(mp, "steam_id", None))
                if aid is not None:
                    account_id_by_pid[mp.player_id] = aid

        if latest_pr_entity is not None:
            for slot in range(10):
                rt = latest_pr_entity.get_int32(f"m_vecPlayerData.{slot:04d}.m_iRankTier")
                lb = latest_pr_entity.get_int32(f"m_vecPlayerData.{slot:04d}.m_iLeaderboardRank")
                plus = latest_pr_entity.get_bool(f"m_vecPlayerData.{slot:04d}.m_bIsPlusSubscriber")
                xp = latest_pr_entity.get_uint32(
                    f"m_vecPlayerTeamData.{slot:04d}.m_unSelectedHeroBadgeXP"
                )
                if slot not in account_id_by_pid:
                    aid = steam64_to_account_id(
                        latest_pr_entity.get_uint64(f"m_vecPlayerData.{slot:04d}.m_iPlayerSteamID")
                    )
                    if aid is not None:
                        account_id_by_pid[slot] = aid
                row: dict[str, Any] = {}
                if isinstance(rt, int) and rt > 0:
                    row["rank_tier"] = rt
                if isinstance(lb, int) and lb > 0:
                    row["leaderboard_rank"] = lb
                if isinstance(plus, bool):
                    row["is_plus"] = plus
                if isinstance(xp, int) and xp > 0:
                    row["hero_xp"] = xp
                if row:
                    pr_player_info[slot] = row

        # Collect existing ranks from OpenDota match payload if already fetched
        od_match_has_rank: set[int] = set()
        if isinstance(opendota_match, dict):
            for od_row in opendota_match.get("players") or []:
                if not isinstance(od_row, dict):
                    continue
                slot = od_row.get("player_slot")
                if isinstance(slot, int):
                    pid = slot if 0 <= slot < 5 else (5 + (slot - 128) if 128 <= slot <= 132 else None)
                    rt_val = od_row.get("rank_tier")
                    if pid is not None and isinstance(rt_val, (int, float)) and rt_val > 0:
                        od_match_has_rank.add(pid)

        od_player_ranks: dict[int, dict[str, Any]] = {}
        missing_aids = {
            pid: aid
            for pid, aid in account_id_by_pid.items()
            if pr_player_info.get(pid, {}).get("rank_tier", 0) <= 0 and pid not in od_match_has_rank
        }
        if opts.fetch_ranks and missing_aids:
            od_player_ranks, ranks_status = fetch_opendota_player_ranks(
                missing_aids,
                cache_dir=rank_cache_dir or dem_path.parent,
                on_progress=on_progress,
                is_cancelled=is_cancelled,
            )
        elif missing_aids:
            ranks_status = "disabled"
        else:
            ranks_status = "from_dem_or_match"

        match_profile, player_profiles = build_match_and_player_profiles(
            match,
            match_details=p.match_details,
            match_metadata=p.match_metadata,
            opendota_match=opendota_match,
            player_resource_info=pr_player_info,
            opendota_player_ranks=od_player_ranks,
        )
        if match_profile:
            payload["match_profile"] = match_profile
        if player_profiles:
            for p_dict in match_dict.get("players", []):
                pid = p_dict.get("player_id")
                if isinstance(pid, int) and pid in player_profiles:
                    p_dict.update(player_profiles[pid])
            if isinstance(payload.get("summary"), dict):
                for sp in payload["summary"].get("players", []):
                    pid = sp.get("player_id") if isinstance(sp, dict) else None
                    if isinstance(pid, int) and pid in player_profiles:
                        prof = player_profiles[pid]
                        for sk in ("rank", "hero_tier", "party", "pick_order", "queued_role", "facet"):
                            if sk in prof:
                                sp[sk] = prof[sk]

    # Section 2: combat_log handling
    adaptive_log_stats: dict[str, Any] | None = None
    if not opts.include_combat_log:
        match_dict.pop("combat_log", None)
    else:
        if (
            opts.combat_log_key_only
            or not opts.combat_log_damage
            or not opts.combat_log_heal
            or not opts.combat_log_modifiers
            or not opts.combat_log_casts
            or opts.combat_log_heroes_only
        ):
            match_dict["combat_log"] = _filter_combat_log(match_dict.get("combat_log", []), opts)
        if opts.adaptive_combat_log:
            kept_cl, adaptive_log_stats = apply_adaptive_combat_log(
                match, match_dict.get("combat_log", [])
            )
            match_dict["combat_log"] = kept_cl

    # Section 3: granular replay sections
    if not opts.include_hero_visibility:
        match_dict.pop("hero_visibility_events", None)
    if not opts.include_entity_visibility:
        match_dict.pop("entity_visibility_events", None)
    if not opts.include_hero_visibility and not opts.include_entity_visibility:
        match_dict.pop("vision_modifier_pairing_issues", None)
    if not opts.include_neutral_creeps:
        match_dict.pop("neutral_creeps", None)
        match_dict.pop("camp_stacks", None)
    if not opts.include_chat:
        match_dict.pop("chat", None)
    if not opts.include_courier_snapshots:
        match_dict.pop("courier_snapshots", None)
    if opts.optimize_size:
        match_dict.pop("vision_modifier_pairing_issues", None)

    if match.leagueid:
        match_dict["league_name"] = gem.catalog.league_name(match.leagueid)

    match_dict["radiant_team_name"] = clean_team_name(match_dict.get("radiant_team_name"), "Radiant")
    match_dict["dire_team_name"] = clean_team_name(match_dict.get("dire_team_name"), "Dire")

    # Picks & bans (Captains Mode via DraftExtractor or All Draft via match_details + chat bans)
    if opts.include_draft:
        banned_ids = [
            int(ev.value)
            for ev in chat_event_times
            if ev.type == CHAT_MESSAGE_HERO_BANNED and isinstance(ev.value, int) and ev.value > 0
        ]
        draft_summary = build_draft_summary(match, p.match_details, banned_ids)
        if draft_summary is not None:
            match_dict["draft"] = draft_summary
        else:
            match_dict.pop("draft", None)
    else:
        match_dict.pop("draft", None)

    # Disconnects & reconnects
    if opts.include_disconnects:
        dc_chat_events: list[tuple[int, str, int]] = []
        for ev in chat_event_times:
            if ev.type in (CHAT_MESSAGE_DISCONNECT, CHAT_MESSAGE_DISCONNECT_WAIT_FOR_RECONNECT):
                dc_chat_events.append((ev.tick, "disconnect", int(ev.player_id)))
            elif ev.type == CHAT_MESSAGE_RECONNECT:
                dc_chat_events.append((ev.tick, "reconnect", int(ev.player_id)))
            elif ev.type in (
                CHAT_MESSAGE_PLAYER_ABANDONED,
                CHAT_MESSAGE_PLAYER_ABANDONED_AFK,
                CHAT_MESSAGE_PLAYER_ABANDONED_DISCONNECTED_TOO_LONG,
            ):
                dc_chat_events.append((ev.tick, "abandon", int(ev.player_id)))
        dc_events = build_disconnect_events(match, dc_chat_events, conn_transitions)
        if dc_events:
            match_dict["disconnects"] = dc_events

    fb_time, fb_info = resolve_first_blood(match)
    if fb_time is not None:
        match_dict["first_blood_time"] = fb_time
    if fb_info is not None:
        match_dict["first_blood"] = fb_info

    # Cross-reference courier deaths with objectives to preserve which team lost the courier
    def _of(obj: Any, key: str) -> Any:
        return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)

    courier_objs = [
        o
        for o in (getattr(match, "objectives", None) or [])
        if _of(o, "type") == "CHAT_MESSAGE_COURIER_LOST" and _of(o, "team") in (2, 3)
    ]
    for cd in match_dict.get("courier_deaths") or []:
        if not isinstance(cd, dict) or cd.get("team") in (2, 3):
            continue
        cd_gs = tick_to_game_seconds(match, cd.get("tick"))
        if cd_gs is not None:
            for co in courier_objs:
                co_t = _of(co, "time")
                if isinstance(co_t, (int, float)) and abs(cd_gs - co_t) <= 3:
                    cd["team"] = _of(co, "team")
                    break

    if opts.include_fight_kill_feed and isinstance(match_dict.get("fights"), list):
        annotate_fights_kill_feed(match, match_dict["fights"])
    if opts.include_key_events:
        key_evs = build_key_events(match)
        if key_evs:
            match_dict["key_events"] = key_evs

    # Per-player enrichments, adaptive or fixed subsampling, and trimming
    adaptive_ts_stats: dict[str, Any] | None = None
    if opts.adaptive_timeseries and not opts.minute_only_timeseries:
        adaptive_ts_stats = apply_adaptive_timeseries(
            match,
            match_dict,
            second_series_keys=_SECOND_SERIES_KEYS,
            tight=opts.adaptive_tight,
        )

    step = max(1, int(opts.sample_interval_s))
    for idx, p_dict in enumerate(match_dict.get("players", [])):
        hero_npc = p_dict.get("hero_name") or ""
        p_dict["hero_display"] = gem.catalog.hero_display(hero_npc) if hero_npc else ""
        p_dict["lane_name"] = LANE_NAMES.get(p_dict.get("lane", 0), "unknown")
        p_dict["lane_role_name"] = LANE_ROLE_NAMES.get(p_dict.get("lane_role", 0), "unknown")
        final_items = p_dict.get("final_items") or {}
        p_dict["final_items_display"] = {
            str(slot): gem.catalog.item_display(item_name)
            for slot, item_name in final_items.items()
        }

        if opts.extract_ability_build and idx < len(match.players):
            p_dict["ability_build"] = extract_ability_build(match, idx)

        if not opts.include_ability_snapshots or opts.optimize_size:
            p_dict.pop("_ability_snapshots", None)

        if not opts.include_position_log:
            p_dict.pop("position_log", None)

        if opts.minute_only_timeseries:
            for k in _SECOND_SERIES_KEYS:
                p_dict.pop(k, None)
        elif not opts.adaptive_timeseries and step > 1:
            for k in _SECOND_SERIES_KEYS:
                if isinstance(p_dict.get(k), list):
                    p_dict[k] = _subsample_list(p_dict[k], step)

        if opts.drop_minute_arrays and not opts.minute_only_timeseries:
            for k in _MINUTE_SERIES_KEYS:
                if opts.include_minute_milestones and k in _MILESTONE_MINUTE_KEYS:
                    continue
                p_dict.pop(k, None)

        if opts.optimize_size:
            for key in ("mana_t", "max_mana_t", "total_stuns_t_min"):
                if isinstance(p_dict.get(key), list):
                    p_dict[key] = [round(v, 1) for v in p_dict[key]]
            if isinstance(p_dict.get("position_log"), list):
                p_dict["position_log"] = [
                    [pt[0], round(pt[1], 1), round(pt[2], 1)]
                    for pt in p_dict["position_log"]
                    if len(pt) >= 3
                ]

    payload.update(match_dict)

    if adaptive_ts_stats is not None:
        payload["adaptive_timeseries_stats"] = adaptive_ts_stats
    if adaptive_log_stats is not None:
        payload["adaptive_log_stats"] = adaptive_log_stats

    if analysis_dict:
        payload["analysis"] = analysis_dict

    if fight_timelines is not None:
        payload["fight_timelines"] = fight_timelines

    if collect_user_events:
        user_events: dict[str, Any] = {}
        if opts.include_pings:
            for k in ("location_pings", "ability_pings", "glyph_alerts", "radar_alerts"):
                user_events[k] = p.extra_user_events.get(k, [])
            raw_ml = p.extra_user_events.get("map_lines", [])
            if opts.include_map_lines:
                user_events["map_lines"] = raw_ml
            elif match.game_start_tick is not None:
                user_events["map_lines"] = [
                    ev for ev in raw_ml
                    if isinstance(ev.get("tick"), int) and ev["tick"] <= match.game_start_tick
                ]
        if opts.include_chat:
            for k in ("chat_wheel", "tips"):
                user_events[k] = p.extra_user_events.get(k, [])
        if opts.adaptive_user_events and user_events:
            user_events, adaptive_ue_stats = apply_adaptive_user_events(match, user_events)
            payload["adaptive_user_events_stats"] = adaptive_ue_stats
        if opts.include_pings and not opts.compact_user_events:
            for lp_ev in user_events.get("location_pings") or []:
                lp = lp_ev.get("location_ping")
                if isinstance(lp, dict):
                    lp["type_name"] = resolve_ping_type(lp.get("type"))
                    lp["source_name"] = resolve_ping_source(lp.get("ping_source"))
            for ap_ev in user_events.get("ability_pings") or []:
                if isinstance(ap_ev, dict):
                    ap_ev["ping_type"] = resolve_ability_ping_type(ap_ev.get("type"))
        if opts.include_chat and user_events.get("chat_wheel"):
            if opts.include_chat_wheel_dict:
                cw_dict = build_chat_wheel_dict(user_events["chat_wheel"])
                if cw_dict:
                    user_events["chat_wheel_dict"] = cw_dict
            if not opts.compact_user_events:
                for ev in user_events["chat_wheel"]:
                    if isinstance(ev, dict) and isinstance(ev.get("chat_message_id"), int):
                        ev["phrase"] = resolve_chat_wheel_phrase(ev["chat_message_id"])
        if user_events:
            payload["user_events"] = user_events

    if opts.include_embedded_proto:
        if p.match_details is not None:
            payload["embedded_match_details"] = MessageToDict(
                p.match_details, preserving_proto_field_name=True
            )
        if not opts.optimize_size and p.match_metadata is not None:
            payload["embedded_match_metadata"] = MessageToDict(
                p.match_metadata, preserving_proto_field_name=True
            )

    if opts.include_opendota_api and opendota_match is not None:
        payload["opendota_api"] = opendota_match

    # Section 4: Human-readable enrichments
    if opts.resolve_human_names:
        enrich_human_names_in_place(match, payload)
    if opts.add_map_regions:
        enrich_map_regions_in_place(payload, payload)
    if opts.add_time_strings:
        enrich_time_strings_in_place(match, payload, payload)

    # Section 5: Advanced analytics
    advanced: dict[str, Any] = {}
    if opts.include_key_item_timings:
        advanced["key_item_timings"] = compute_key_item_timings(match)
    if opts.include_tower_timings:
        advanced["building_timings"] = compute_building_timings(match)
    if opts.include_laning_summary:
        advanced["laning_summary"] = compute_laning_summary(match)
    if opts.include_vision_summary:
        advanced["vision_summary"] = compute_vision_summary(match)
    if opts.include_uptime_stats:
        advanced["uptime_stats"] = compute_uptime_stats(match)
    if opts.include_phase_breakdown:
        advanced["phase_breakdown"] = compute_phase_breakdown(match)
    if advanced:
        payload["advanced_analytics"] = advanced

    payload["export_meta"] = {
        "source_file": dem_path.name if (opts.optimize_size or opts.dedup_shared_data) else str(dem_path),
        "replay_url": replay_url,
        "game_build": p.game_build,
        "total_ticks": total_ticks or match.game_end_tick,
        "parse_seconds": round(t_parse - t_start, 3),
        "combat_log_entries_raw": len(match.combat_log),
        "combat_log_entries_exported": len(payload.get("combat_log", [])),
        "fights_count": len(match.fights),
        "sample_interval_s": step,
        "compress_format": opts.compress_format,
        **(
            {"parse_warning": f"Truncated at tick {p.truncated_at_tick}: {p.parse_error}"}
            if p.parse_error is not None
            else {}
        ),
        **({"opendota_ranks_status": ranks_status} if ranks_status is not None else {}),
    }

    if opts.strip_empty_fields:
        payload = _strip_empty_recursive(payload)

    payload = apply_slim_optimizations(payload, opts)

    if opts.optimize_size:
        payload = _round_floats_recursive(payload, 3)

    return match, payload


def write_json_file(
    payload: dict[str, Any],
    output_path: Path,
    *,
    pretty: bool = False,
    compress_format: str = "none",
    on_progress: ProgressCallback | None = None,
) -> tuple[Path, int]:
    """Serialize ``payload`` via ``orjson`` and write atomically (optionally compressed)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if compress_format == "gzip":
        final_path = output_path.with_name(output_path.name + ".gz")
    elif compress_format == "zstd":
        final_path = output_path.with_name(output_path.name + ".zst")
    else:
        final_path = output_path

    if on_progress:
        on_progress("write", None, f"Запись файла в {final_path}...")

    tmp_path = final_path.with_name(f".{final_path.name}.{os.getpid()}.tmp")

    try:
        if orjson is not None:
            option = orjson.OPT_NON_STR_KEYS
            if pretty:
                option |= orjson.OPT_INDENT_2
            raw_bytes = orjson.dumps(payload, option=option)
            if compress_format == "gzip":
                out_bytes = gzip.compress(raw_bytes, compresslevel=6)
            elif compress_format == "zstd":
                if zstandard is None:
                    raise RuntimeError(
                        "Сжатие Zstandard (.json.zst) недоступно в этой сборке (нет пакета zstandard). Выберите .json или .json.gz."
                    )
                out_bytes = zstandard.ZstdCompressor(level=6).compress(raw_bytes)
            else:
                out_bytes = raw_bytes
            tmp_path.write_bytes(out_bytes)
        else:
            if compress_format == "zstd":
                if zstandard is None:
                    raise RuntimeError(
                        "Сжатие Zstandard (.json.zst) недоступно в этой сборке (нет пакета zstandard). Выберите .json или .json.gz."
                    )
                raw_bytes = json.dumps(
                    payload,
                    ensure_ascii=False,
                    indent=2 if pretty else None,
                    separators=(", ", ": ") if pretty else (",", ":"),
                    default=lambda o: o.item() if hasattr(o, "item") else str(o),
                ).encode("utf-8")
                tmp_path.write_bytes(zstandard.ZstdCompressor(level=6).compress(raw_bytes))
            elif compress_format == "gzip":
                with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=6) as fh:
                    json.dump(
                        payload,
                        fh,
                        ensure_ascii=False,
                        indent=2 if pretty else None,
                        separators=(", ", ": ") if pretty else (",", ":"),
                        default=lambda o: o.item() if hasattr(o, "item") else str(o),
                    )
            else:
                with tmp_path.open("w", encoding="utf-8") as fh:
                    json.dump(
                        payload,
                        fh,
                        ensure_ascii=False,
                        indent=2 if pretty else None,
                        separators=(", ", ": ") if pretty else (",", ":"),
                        default=lambda o: o.item() if hasattr(o, "item") else str(o),
                    )

        file_size = tmp_path.stat().st_size
        tmp_path.replace(final_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return final_path, file_size
