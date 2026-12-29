"""Enrichments, human-readable translations, summary, and advanced match analytics."""

from __future__ import annotations

import bisect
import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

import gem
from gem.analysis._shared import _DIRE_FOUNTAIN, _RADIANT_FOUNTAIN
from gem.results.models import ParsedMatch

from dota_json.mobile_compat import resolve_data_file

GAME_MODES: dict[int, str] = {
    0: "Unknown",
    1: "All Pick",
    2: "Captains Mode",
    3: "Random Draft",
    4: "Single Draft",
    5: "All Random",
    6: "Intro",
    7: "Diretide",
    8: "Reverse Captains Mode",
    9: "Greeviling",
    10: "Tutorial",
    11: "Mid Only",
    12: "Least Played",
    13: "Limited Heroes",
    14: "Compendium Matchmaking",
    15: "Custom",
    16: "Captains Draft",
    17: "Balanced Draft",
    18: "Ability Draft",
    19: "Event",
    20: "All Random Deathmatch",
    21: "1v1 Mid",
    22: "All Draft (Ranked/Unranked)",
    23: "Turbo",
    24: "Mutation",
}

LANE_NAMES: dict[int, str] = {
    0: "unknown",
    1: "bot",
    2: "mid",
    3: "top",
    4: "radiant_jungle",
    5: "dire_jungle",
}

LANE_ROLE_NAMES: dict[int, str] = {
    0: "unknown",
    1: "safe",
    2: "mid",
    3: "off",
    4: "jungle",
}

RUNE_NAMES: dict[int, str] = {
    0: "double_damage",
    1: "haste",
    2: "illusion",
    3: "invisibility",
    4: "regeneration",
    5: "bounty",
    6: "arcane",
    7: "water",
    8: "wisdom",
    9: "shield",
}

PING_TYPE_NAMES: dict[int, str] = {
    0: "ping",
    1: "warning",
    2: "on_my_way",
    3: "caution",
    4: "attack",
    5: "enemy_ward",
    6: "friendly_ward",
    7: "assist",
    8: "defend",
    9: "heart",
    10: "dota_plus_badge",
}

PING_SOURCE_NAMES: dict[str, str] = {
    "k_ePingSource_Default": "default",
    "k_ePingSource_Wheel": "wheel",
    "k_ePingSource_Warning": "warning",
    "k_ePingSource_System": "system",
}

ABILITY_PING_TYPE_NAMES: dict[int, str] = {
    1: "ready",
    2: "mana",
    3: "cooldown",
    4: "enemy",
    5: "unlearned",
    6: "in_backpack",
    7: "in_stash",
    8: "on_courier",
    9: "ally",
    10: "learn_ready",
    11: "will_learn",
    12: "future_learn",
    13: "neutral_offer",
    14: "neutral_request",
    15: "neutral_equip",
    16: "in_courier_backpack",
}

# Major completed items / boots / key upgrades for item timing summaries (incl. 7.36-7.42)
KEY_ITEMS: set[str] = {
    "magic_wand",
    "bracer",
    "wraith_band",
    "null_talisman",
    "soul_ring",
    "falcon_blade",
    "orb_of_corrosion",
    "bloodslinger",
    "phase_boots",
    "power_treads",
    "arcane_boots",
    "tranquil_boots",
    "travel_boots",
    "travel_boots_2",
    "boots_of_bearing",
    "guardian_greaves",
    "hand_of_midas",
    "urn_of_shadows",
    "spirit_vessel",
    "essence_distiller",
    "pavise",
    "solar_crest",
    "mekansm",
    "holy_locket",
    "drum_of_endurance",
    "ancient_janggo",
    "vladmir",
    "wraith_pact",
    "ristuls_devotion",
    "veil_of_discord",
    "pipe",
    "crimson_guard",
    "vanguard",
    "blade_mail",
    "eternal_shroud",
    "consecrated_wraps",
    "crellas_crozier",
    "blink",
    "overwhelming_blink",
    "swift_blink",
    "arcane_blink",
    "force_staff",
    "hurricane_pike",
    "glimmer_cape",
    "ghost",
    "aether_lens",
    "ethereal_blade",
    "dagon",
    "dagon_2",
    "dagon_3",
    "dagon_4",
    "dagon_5",
    "cyclone",
    "wind_waker",
    "rod_of_atos",
    "gungir",
    "gleipnir",
    "orchid",
    "bloodthorn",
    "witch_blade",
    "devastator",
    "parasma",
    "phylactery",
    "angels_demise",
    "khanda",
    "mage_slayer",
    "echo_sabre",
    "harpoon",
    "armlet",
    "berserkers_sabatons",
    "mask_of_madness",
    "dragon_lance",
    "specialists_array",
    "hydras_breath",
    "invis_sword",
    "silver_edge",
    "desolator",
    "desolator_2",
    "maelstrom",
    "mjollnir",
    "diffusal_blade",
    "diffusal_blade_2",
    "disperser",
    "manta",
    "sange_and_yasha",
    "kaya_and_sange",
    "yasha_and_kaya",
    "heavens_halberd",
    "meteor_hammer",
    "helm_of_the_dominator",
    "helm_of_the_overlord",
    "lotus_orb",
    "black_king_bar",
    "sphere",
    "aeon_disk",
    "ultimate_scepter",
    "ultimate_scepter_2",
    "ultimate_scepter_roshan",
    "aghanims_shard",
    "aghanims_shard_roshan",
    "eldwurms_edda",
    "refresher",
    "octarine_core",
    "sheepstick",
    "shivas_guard",
    "assault",
    "heart",
    "skadi",
    "satanic",
    "butterfly",
    "monkey_king_bar",
    "lesser_crit",
    "greater_crit",
    "bloodstone",
    "radiance",
    "bfury",
    "basher",
    "abyssal_blade",
    "nullifier",
    "revenants_brooch",
    "caduceus",
    "starforge",
    "skypiercer",
    "moon_shard",
    "rapier",
}


def format_seconds(seconds: int | float | None) -> str:
    """Format seconds as ``MM:SS`` (or ``-MM:SS`` pre-horn)."""
    if seconds is None:
        return ""
    s = int(round(seconds))
    sign = "-" if s < 0 else ""
    s = abs(s)
    return f"{sign}{s // 60}:{s % 60:02d}"


def tick_to_game_seconds(match: ParsedMatch, tick: int | None) -> int | None:
    """Convert replay tick to pause-aware game seconds when available."""
    if tick is None:
        return None
    if match.game_clock is not None:
        try:
            return int(round(match.game_clock.game_seconds_at(tick)))
        except Exception:
            pass
    if match.game_start_tick is not None:
        return int(round((tick - match.game_start_tick) / 30.0))
    return int(round(tick / 30.0))


_NON_BUILD_ABILITIES = frozenset(
    {
        "ability_lamp_use",
        "ability_capture",
        "ability_pluck_famango",
        "twin_gate_portal_warp",
        "abyssal_underlord_portal_warp",
        "plus_high_five",
    }
)
_SUB_ABILITY_SUFFIXES: tuple[str, ...] = (
    "_stop",
    "_cancel",
    "_return",
    "_deactivate",
    "_release",
    "_ally",
)


def clean_team_name(name: str | None, fallback: str) -> str:
    """Replace raw Valve team localization placeholders with clean team names."""
    if not name:
        return fallback
    if name == "#DOTA_GoodGuys":
        return "Radiant"
    if name == "#DOTA_BadGuys":
        return "Dire"
    return name


def _player_index_from_slot(slot: Any) -> int | None:
    if not isinstance(slot, int):
        return None
    if 0 <= slot < 10:
        return slot
    if 128 <= slot < 138:
        return (slot - 128) + 5
    return None


def _obj_field(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def resolve_first_blood(match: ParsedMatch) -> tuple[int | None, dict[str, Any] | None]:
    """Extract true First Blood time (including pregame < 0) and actors from objectives."""
    fb_time = getattr(match, "first_blood_time", None)
    fb_info: dict[str, Any] | None = None
    id_to_hero = {p.player_id: p.hero_name for p in match.players if p.hero_name}
    for obj in getattr(match, "objectives", None) or []:
        if _obj_field(obj, "type") == "CHAT_MESSAGE_FIRSTBLOOD":
            t = _obj_field(obj, "time")
            if isinstance(t, (int, float)):
                fb_time = int(round(t))
            killer_idx = _player_index_from_slot(_obj_field(obj, "slot"))
            if killer_idx is None:
                killer_idx = _player_index_from_slot(_obj_field(obj, "player_slot"))
            victim_idx = _player_index_from_slot(_obj_field(obj, "victim_player_slot"))
            fb_info = {
                "time_s": fb_time,
                "time_str": format_seconds(fb_time),
                "killer": id_to_hero.get(killer_idx, killer_idx),
                "victim": id_to_hero.get(victim_idx, victim_idx),
            }
            break
    return fb_time, fb_info


def _is_linked_sub_ability(ability_name: str, snap: dict[str, int], prev_levels: dict[str, int]) -> bool:
    for sfx in _SUB_ABILITY_SUFFIXES:
        if ability_name.endswith(sfx):
            base = ability_name[: -len(sfx)]
            if base in snap or base in prev_levels:
                return True
    return False


def extract_ability_build(match: ParsedMatch, player_idx: int) -> list[dict[str, Any]]:
    """Extract chronological ability & talent upgrades from ``_ability_snapshots``."""
    player = match.players[player_idx]
    prev_levels: dict[str, int] = {}
    upgrades: list[dict[str, Any]] = []
    seen_upgrades: set[tuple[int, str, int]] = set()
    for tick, snap in getattr(player, "_ability_snapshots", []) or []:
        for ability_name, lvl in snap.items():
            if ability_name in _NON_BUILD_ABILITIES or _is_linked_sub_ability(ability_name, snap, prev_levels):
                continue
            old_lvl = prev_levels.get(ability_name, 0)
            if lvl > old_lvl:
                for step_lvl in range(old_lvl + 1, lvl + 1):
                    sig = (int(tick), ability_name, step_lvl)
                    if sig in seen_upgrades:
                        continue
                    seen_upgrades.add(sig)
                    gs = tick_to_game_seconds(match, tick)
                    upgrades.append(
                        {
                            "tick": tick,
                            "game_time_s": gs,
                            "game_time_str": format_seconds(gs),
                            "ability": ability_name,
                            "ability_display": gem.catalog.ability_display(ability_name),
                            "level": step_lvl,
                        }
                    )
                prev_levels[ability_name] = lvl
    return upgrades


def enrich_time_strings_in_place(match: ParsedMatch, match_dict: dict[str, Any], payload: dict[str, Any]) -> None:
    """Attach ``game_time_str`` to events carrying ``tick`` or ``game_time_s``."""

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            if "game_time_s" in obj and obj["game_time_s"] is not None and "game_time_str" not in obj:
                obj["game_time_str"] = format_seconds(obj["game_time_s"])
            elif "tick" in obj and isinstance(obj["tick"], int) and "game_time_str" not in obj:
                gs = tick_to_game_seconds(match, obj["tick"])
                if gs is not None:
                    obj["game_time_str"] = format_seconds(gs)
            if "start_tick" in obj and isinstance(obj["start_tick"], int) and "start_time_str" not in obj:
                gs = tick_to_game_seconds(match, obj["start_tick"])
                if gs is not None:
                    obj["start_time_str"] = format_seconds(gs)
            if "spawn_tick" in obj and isinstance(obj["spawn_tick"], int) and "spawn_time_str" not in obj:
                gs = tick_to_game_seconds(match, obj["spawn_tick"])
                if gs is not None:
                    obj["spawn_time_str"] = format_seconds(gs)
            if "end_tick" in obj and isinstance(obj["end_tick"], int) and "end_time_str" not in obj:
                gs = tick_to_game_seconds(match, obj["end_tick"])
                if gs is not None:
                    obj["end_time_str"] = format_seconds(gs)
            if "killed_tick" in obj and isinstance(obj["killed_tick"], int) and "killed_time_str" not in obj:
                gs = tick_to_game_seconds(match, obj["killed_tick"])
                if gs is not None:
                    obj["killed_time_str"] = format_seconds(gs)
            for src_k, dst_k in (
                ("activation_tick", "activation_time_str"),
                ("applied_tick", "applied_time_str"),
                ("removed_tick", "removed_time_str"),
                ("first_visible_tick", "first_visible_time_str"),
            ):
                if src_k in obj and isinstance(obj[src_k], int) and dst_k not in obj:
                    gs = tick_to_game_seconds(match, obj[src_k])
                    if gs is not None:
                        obj[dst_k] = format_seconds(gs)
            if "time" in obj and isinstance(obj["time"], (int, float)) and "time_str" not in obj:
                obj["time_str"] = format_seconds(obj["time"])
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    _walk(v)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, (dict, list)):
                    _walk(item)

    for section in (
        "towers",
        "barracks",
        "roshans",
        "aegis_events",
        "tormentors",
        "shrines",
        "courier_deaths",
        "banner_plants",
        "objectives",
        "wards",
        "chat",
        "neutral_item_finds",
        "smoke_events",
        "draft",
        "fights",
        "opendota_teamfights",
        "vision_modifiers",
        "runes",
        "camp_stacks",
    ):
        if section in match_dict:
            _walk(match_dict[section])

    for p_dict in match_dict.get("players", []):
        for key in ("obs_log", "sen_log", "obs_left_log", "sen_left_log", "kills_log", "purchase_log", "runes_log", "buyback_log", "buybacks"):
            if key in p_dict:
                _walk(p_dict[key])

    for extra_key in ("user_events", "fight_timelines", "analysis"):
        if extra_key in payload:
            _walk(payload[extra_key])


def enrich_human_names_in_place(match: ParsedMatch, match_dict: dict[str, Any]) -> None:
    """Translate internal IDs, item keys, heroes, game mode, and rune types into readable labels."""
    gm = match_dict.get("game_mode")
    if isinstance(gm, int):
        match_dict["game_mode_name"] = GAME_MODES.get(gm, f"Mode {gm}")

    raw_draft = match_dict.get("draft")
    if isinstance(raw_draft, list):
        for ev in raw_draft:
            if not isinstance(ev, dict):
                continue
            hero_name = ev.get("hero_name") or ""
            if hero_name:
                ev["hero_display"] = gem.catalog.hero_display(hero_name)
            elif ev.get("hero_id"):
                for npc, meta in gem.catalog.HEROES.items():
                    if meta.get("id") == ev["hero_id"]:
                        ev["hero_display"] = meta.get("localized_name", npc)
                        break

    for r in match_dict.get("runes", []):
        rt = r.get("rune_type")
        if isinstance(rt, int):
            r["rune_name"] = RUNE_NAMES.get(rt, str(rt))

    for p_dict in match_dict.get("players", []):
        for item_ev in p_dict.get("purchase_log", []):
            k = item_ev.get("value_name") or item_ev.get("key") or ""
            if k:
                item_ev["item_display"] = gem.catalog.item_display(k)
        for rune_ev in p_dict.get("runes_log", []):
            rt = rune_ev.get("rune_type")
            if isinstance(rt, int):
                rune_ev["rune_name"] = RUNE_NAMES.get(rt, str(rt))
        if isinstance(p_dict.get("ability_uses"), dict):
            p_dict["ability_uses_display"] = {
                gem.catalog.ability_display(k): v for k, v in p_dict["ability_uses"].items()
            }
        if isinstance(p_dict.get("item_uses"), dict):
            p_dict["item_uses_display"] = {
                gem.catalog.item_display(k): v for k, v in p_dict["item_uses"].items()
            }
        if isinstance(p_dict.get("gold_reasons"), dict):
            p_dict["gold_reasons"] = {
                GOLD_REASON_NAMES.get(str(k), str(k)): v for k, v in p_dict["gold_reasons"].items()
            }
        if isinstance(p_dict.get("xp_reasons"), dict):
            p_dict["xp_reasons"] = {
                XP_REASON_NAMES.get(str(k), str(k)): v for k, v in p_dict["xp_reasons"].items()
            }


def enrich_map_regions_in_place(match_dict: dict[str, Any], payload: dict[str, Any]) -> None:
    """Annotate coordinate-bearing events with ``region`` via ``gem.region_of(x, y)``."""

    def _tag_coords(items: list[dict[str, Any]], x_key: str = "x", y_key: str = "y") -> None:
        for item in items:
            x = item.get(x_key)
            y = item.get(y_key)
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                item["region"] = gem.region_of(float(x), float(y))

    for key in ("wards", "banner_plants", "runes"):
        if isinstance(match_dict.get(key), list):
            _tag_coords(match_dict[key])

    if isinstance(match_dict.get("smoke_events"), list):
        for s in match_dict["smoke_events"]:
            ax, ay = s.get("activation_x"), s.get("activation_y")
            if isinstance(ax, (int, float)) and isinstance(ay, (int, float)):
                s["activation_region"] = gem.region_of(float(ax), float(ay))

    if isinstance(match_dict.get("fights"), list):
        _tag_coords(match_dict["fights"], "centroid_x", "centroid_y")

    user_events = payload.get("user_events") or {}
    if isinstance(user_events.get("location_pings"), list):
        for ping in user_events["location_pings"]:
            lp = ping.get("location_ping") or {}
            px, py = lp.get("x"), lp.get("y")
            if isinstance(px, (int, float)) and isinstance(py, (int, float)):
                ping["region"] = gem.region_of(float(px), float(py))


def compute_key_item_timings(match: ParsedMatch) -> list[dict[str, Any]]:
    """Return chronological key-item purchase timings per player."""
    out: list[dict[str, Any]] = []
    for p in match.players:
        if not p.hero_name:
            continue
        seen_first: set[str] = set()
        items: list[dict[str, Any]] = []
        for entry in p.purchase_log:
            raw_key = (entry.value_name or "").removeprefix("item_")
            if raw_key in KEY_ITEMS and raw_key not in seen_first:
                seen_first.add(raw_key)
                gs = entry.game_time_s if entry.game_time_s is not None else tick_to_game_seconds(match, entry.tick)
                items.append(
                    {
                        "item": raw_key,
                        "item_display": gem.catalog.item_display(raw_key),
                        "game_time_s": gs,
                        "game_time_str": format_seconds(gs),
                    }
                )
        out.append(
            {
                "player_id": p.player_id,
                "player_name": p.player_name,
                "hero": gem.catalog.hero_display(p.hero_name),
                "team": "Radiant" if p.team == 2 else "Dire",
                "key_items": items,
            }
        )
    return out


def compute_building_timings(match: ParsedMatch) -> dict[str, Any]:
    """Summarize all tower and barracks destruction timings in ``MM:SS``."""
    towers = []
    for t in match.towers:
        gs = tick_to_game_seconds(match, t.tick)
        towers.append(
            {
                "tick": t.tick,
                "game_time_s": gs,
                "game_time_str": format_seconds(gs),
                "tower_name": t.tower_name,
                "team_lost": "Radiant" if t.team == 2 else "Dire" if t.team == 3 else str(t.team),
                "killer": t.killer,
            }
        )
    barracks = []
    for b in match.barracks:
        gs = tick_to_game_seconds(match, b.tick)
        barracks.append(
            {
                "tick": b.tick,
                "game_time_s": gs,
                "game_time_str": format_seconds(gs),
                "barracks_name": b.barracks_name,
                "team_lost": "Radiant" if b.team == 2 else "Dire" if b.team == 3 else str(b.team),
                "killer": b.killer,
            }
        )
    return {"towers": towers, "barracks": barracks}


def compute_laning_summary(match: ParsedMatch) -> list[dict[str, Any]]:
    """Summarize 0–10 minute laning metrics for each player."""
    rows = []
    for p in match.players:
        if not p.hero_name:
            continue
        rows.append(
            {
                "player_id": p.player_id,
                "player_name": p.player_name,
                "hero": gem.catalog.hero_display(p.hero_name),
                "team": "Radiant" if p.team == 2 else "Dire",
                "lane": LANE_NAMES.get(p.lane, "unknown"),
                "lane_role": LANE_ROLE_NAMES.get(p.lane_role, "unknown"),
                "is_roaming": p.is_roaming,
                "cs_10": p.lane_last_hits,
                "denies_10": p.lane_denies,
                "gold_10": p.lane_total_gold,
                "xp_10": p.lane_total_xp,
                "lane_efficiency_pct": p.lane_efficiency_pct,
                "lane_gold_adv_10": p.lane_gold_adv,
                "lane_xp_adv_10": p.lane_xp_adv,
            }
        )
    return rows


def compute_vision_summary(match: ParsedMatch) -> dict[str, Any]:
    """Summarize observer ward vision impact and dewards."""
    obs_details = []
    by_player: dict[int, dict[str, Any]] = {}
    for p in match.players:
        if not p.hero_name:
            continue
        by_player[p.player_id] = {
            "player_id": p.player_id,
            "hero": gem.catalog.hero_display(p.hero_name),
            "team": "Radiant" if p.team == 2 else "Dire",
            "obs_placed": p.obs_placed,
            "sen_placed": p.sen_placed,
            "observer_kills": p.observer_kills,
            "sentry_kills": p.sentry_kills,
            "obs_dewarded": 0,
            "obs_expired": 0,
            "total_enemies_spotted": 0,
        }
    lifespans_by_pid: dict[int, list[int]] = {pid: [] for pid in by_player}

    for w in match.wards:
        if getattr(w, "ward_type", "") != "observer":
            continue
        impact = gem.ward_vision_impact(w, match)
        placed_gs = tick_to_game_seconds(match, w.tick)
        end_tick = getattr(w, "killed_tick", None)
        if end_tick is None:
            end_tick = w.expires_tick
        expired_gs = tick_to_game_seconds(match, end_tick) if end_tick is not None else None
        lifespan_s = max(0, int(expired_gs - placed_gs)) if (placed_gs is not None and expired_gs is not None) else None
        w_row: dict[str, Any] = {
            "player_id": w.player_id,
            "placer": w.placer,
            "team": "Radiant" if w.team == 2 else "Dire" if w.team == 3 else str(w.team),
            "placed_time_s": placed_gs,
            "placed_time_str": format_seconds(placed_gs),
            "expired_time_s": expired_gs,
            "expired_time_str": format_seconds(expired_gs),
            "x": round(w.x, 1),
            "y": round(w.y, 1),
            "region": gem.region_of(w.x, w.y),
            "killed_by": w.killer or None,
            "enemies_spotted": impact,
        }
        if lifespan_s is not None:
            w_row["lifespan_s"] = lifespan_s
        obs_details.append(w_row)
        if w.player_id in by_player:
            by_player[w.player_id]["total_enemies_spotted"] += impact
            if w.killer:
                by_player[w.player_id]["obs_dewarded"] += 1
            elif expired_gs is not None:
                by_player[w.player_id]["obs_expired"] += 1
            if lifespan_s is not None:
                lifespans_by_pid[w.player_id].append(lifespan_s)

    for pid, row in by_player.items():
        ls_list = lifespans_by_pid.get(pid) or []
        if ls_list:
            row["avg_obs_lifespan_s"] = round(sum(ls_list) / len(ls_list), 1)

    return {
        "players": list(by_player.values()),
        "observer_wards": obs_details,
    }


def compute_uptime_stats(match: ParsedMatch) -> list[dict[str, Any]]:
    """Compute per-player time spent dead, full HP/mana, and near fountain."""
    out = []
    for p in match.players:
        if not p.hero_name:
            continue
        n = len(p.times)
        if n == 0:
            continue
        fountain = _RADIANT_FOUNTAIN if p.team == 2 else _DIRE_FOUNTAIN
        dead_samples = 0
        full_hp_samples = 0
        full_mana_samples = 0
        fountain_samples = 0

        for i in range(n):
            hp = p.hp_t[i] if i < len(p.hp_t) else 0
            mhp = p.max_hp_t[i] if i < len(p.max_hp_t) else 0
            mana = p.mana_t[i] if i < len(p.mana_t) else 0.0
            mmana = p.max_mana_t[i] if i < len(p.max_mana_t) else 0.0
            if hp <= 0:
                dead_samples += 1
            else:
                if mhp > 0 and hp / mhp >= 0.95:
                    full_hp_samples += 1
                if mmana > 0 and mana / mmana >= 0.95:
                    full_mana_samples += 1
        pos_log = p.position_log or []
        for _, px, py in pos_log:
            if math.hypot(px - fountain[0], py - fountain[1]) <= 1200.0:
                fountain_samples += 1
        pos_denom = len(pos_log) if pos_log else n

        out.append(
            {
                "player_id": p.player_id,
                "hero": gem.catalog.hero_display(p.hero_name),
                "team": "Radiant" if p.team == 2 else "Dire",
                "samples_count": n,
                "dead_seconds": p.life_state_dead,
                "dead_pct": round(dead_samples * 100.0 / n, 1),
                "full_hp_pct": round(full_hp_samples * 100.0 / n, 1),
                "full_mana_pct": round(full_mana_samples * 100.0 / n, 1),
                "near_fountain_pct": round(fountain_samples * 100.0 / pos_denom, 1),
            }
        )
    return out


def _phase_index_for_seconds(gs: float) -> int:
    if gs < 600:
        return 0
    if gs < 1200:
        return 1
    if gs < 1800:
        return 2
    return 3


def compute_phase_breakdown(match: ParsedMatch) -> list[dict[str, Any]]:
    """Break down player gold, XP, CS, hero damage, healing, and deaths by game stage."""
    phases = [
        ("0-10m", 0, 10),
        ("10-20m", 10, 20),
        ("20-30m", 20, 30),
        ("30m+", 30, None),
    ]
    dur_s = float(match.duration or match.duration_seconds or 0)
    hero_to_pid = {p.hero_name: p.player_id for p in match.players if p.hero_name}
    pid_to_team = {p.player_id: p.team for p in match.players if p.hero_name}
    num_phases = len(phases)
    phase_dmg: dict[int, list[int]] = {pid: [0] * num_phases for pid in hero_to_pid.values()}
    phase_heal: dict[int, list[int]] = {pid: [0] * num_phases for pid in hero_to_pid.values()}

    # Compute hero_damage and hero_healing directly from combat_log (including player-owned summons/wards),
    # then reconcile final phase residual against GC hero_damage/hero_healing totals.
    for entry in getattr(match, "combat_log", None) or []:
        if not getattr(entry, "target_is_hero", False) or getattr(entry, "target_is_illusion", False):
            continue
        ltype = str(getattr(entry, "log_type", ""))
        if ltype not in ("DAMAGE", "HEAL"):
            continue
        src_pid = _resolve_combat_source_slot(
            getattr(entry, "damage_source_name", "") or "",
            getattr(entry, "attacker_name", "") or "",
            hero_to_pid,
        )
        tgt_name = getattr(entry, "target_name", "") or ""
        tgt_pid = hero_to_pid.get(tgt_name)
        if src_pid is None or tgt_pid is None:
            continue
        gs = getattr(entry, "game_time_s", None)
        if gs is None:
            gs = tick_to_game_seconds(match, getattr(entry, "tick", None))
        if gs is None:
            continue
        pidx = _phase_index_for_seconds(float(gs))
        val = int(getattr(entry, "value", 0) or 0)
        if ltype == "DAMAGE":
            if pid_to_team.get(src_pid) != pid_to_team.get(tgt_pid):
                phase_dmg[src_pid][pidx] += val
        elif ltype == "HEAL":
            if tgt_pid != src_pid and pid_to_team.get(src_pid) == pid_to_team.get(tgt_pid):
                phase_heal[src_pid][pidx] += val

    out = []
    for p in match.players:
        if not p.hero_name or not p.game_times_min:
            continue
        max_min_idx = len(p.game_times_min) - 1
        player_phases: dict[str, Any] = {}

        def _at(arr: list[int] | list[float], m_idx: int) -> float:
            if not arr:
                return 0.0
            return float(arr[min(m_idx, len(arr) - 1)])

        active_phases = [
            (idx, label, start_m, end_m)
            for idx, (label, start_m, end_m) in enumerate(phases)
            if start_m <= max_min_idx and (max_min_idx if end_m is None else min(end_m, max_min_idx)) > start_m
        ]

        for pos_i, (pidx, label, start_m, end_m) in enumerate(active_phases):
            is_first = start_m == 0
            is_last = pos_i == len(active_phases) - 1
            actual_end = max_min_idx if end_m is None else min(end_m, max_min_idx)

            # Use 0 as start baseline for 0-10m so pre-horn First Blood is included (matching laning_summary).
            g0 = 0 if is_first else int(_at(p.total_earned_gold_t_min, start_m))
            x0 = 0 if is_first else int(_at(p.total_earned_xp_t_min, start_m))
            lh0 = 0 if is_first else int(_at(p.lh_t_min, start_m))
            dn0 = 0 if is_first else int(_at(p.dn_t_min, start_m))
            d0 = 0 if is_first else int(_at(p.total_deaths_t_min, start_m))

            # Use final match totals at the end of the final stage so trailing seconds after last minute are included.
            g1 = int(p.total_gold) if (is_last and p.total_gold) else int(_at(p.total_earned_gold_t_min, actual_end))
            x1 = int(p.total_xp) if (is_last and p.total_xp) else int(_at(p.total_earned_xp_t_min, actual_end))
            lh1 = int(p.last_hits) if is_last else int(_at(p.lh_t_min, actual_end))
            dn1 = int(p.denies) if is_last else int(_at(p.dn_t_min, actual_end))
            d1 = int(p.deaths) if is_last else int(_at(p.total_deaths_t_min, actual_end))

            gold_d = g1 - g0
            xp_d = x1 - x0
            lh_d = lh1 - lh0
            dn_d = dn1 - dn0
            deaths_d = d1 - d0

            mins = round(max(1.0, (dur_s - start_m * 60.0) / 60.0), 2) if (is_last and dur_s > start_m * 60) else float(actual_end - start_m)

            if is_first:
                # 0-10m includes pregame (< 0:00) First Blood kills; if match ended <=10m, capture all kills
                start_s = -10**9
                end_s = (end_m * 60) if (end_m is not None and not is_last) else 10**9
            else:
                start_s = start_m * 60
                end_s = (end_m * 60) if (end_m is not None and not is_last) else 10**9

            kills_in_phase = sum(
                1
                for k in p.kills_log
                if k.target_is_hero
                and not k.target_is_illusion
                and start_s <= (k.game_time_s if k.game_time_s is not None else 0) < end_s
            )

            has_cl = bool(getattr(match, "combat_log", None))
            if has_cl:
                dmg_val = phase_dmg[p.player_id][pidx]
                heal_val = phase_heal[p.player_id][pidx]
                if is_last:
                    gc_dmg = int(getattr(p, "hero_damage", 0) or 0)
                    cl_dmg_sum = sum(phase_dmg[p.player_id])
                    if gc_dmg > cl_dmg_sum:
                        dmg_val += gc_dmg - cl_dmg_sum
                    gc_heal = int(getattr(p, "hero_healing", 0) or 0)
                    cl_heal_sum = sum(phase_heal[p.player_id])
                    if gc_heal > cl_heal_sum:
                        heal_val += gc_heal - cl_heal_sum
            else:
                dmg_val = int(_at(p.total_hero_damage_t_min, actual_end) - (0 if is_first else _at(p.total_hero_damage_t_min, start_m)))
                heal_val = int(_at(p.total_hero_healing_t_min, actual_end) - (0 if is_first else _at(p.total_hero_healing_t_min, start_m)))

            player_phases[label] = {
                "minutes": int(mins) if float(mins).is_integer() else mins,
                "gold_earned": gold_d,
                "gpm": round(gold_d / mins, 1),
                "xp_earned": xp_d,
                "xpm": round(xp_d / mins, 1),
                "last_hits": lh_d,
                "denies": dn_d,
                "hero_damage": dmg_val,
                "hero_healing": heal_val,
                "kills": kills_in_phase,
                "deaths": deaths_d,
            }

        out.append(
            {
                "player_id": p.player_id,
                "hero": gem.catalog.hero_display(p.hero_name),
                "team": "Radiant" if p.team == 2 else "Dire",
                "phases": player_phases,
            }
        )
    return out


def build_match_summary(match: ParsedMatch) -> dict[str, Any]:
    """Build a compact human- and AI-friendly match summary placed near the top of the JSON."""
    dur = match.duration or int(match.duration_seconds)
    players = []
    key_timings_by_id = {
        row["player_id"]: row["key_items"] for row in compute_key_item_timings(match)
    }
    for p in match.players:
        if not p.hero_name:
            continue
        players.append(
            {
                "player_id": p.player_id,
                "team": "Radiant" if p.team == 2 else "Dire",
                "player_name": p.player_name,
                "hero": gem.catalog.hero_display(p.hero_name),
                "lane": LANE_NAMES.get(p.lane, "unknown"),
                "lane_role": LANE_ROLE_NAMES.get(p.lane_role, "unknown"),
                "kda": f"{p.kills}/{p.deaths}/{p.assists}",
                "level": p.level,
                "net_worth": p.net_worth,
                "gpm": p.gold_per_min,
                "xpm": p.xp_per_min,
                "last_hits": p.last_hits,
                "denies": p.denies,
                "hero_damage": p.hero_damage,
                "tower_damage": p.tower_damage,
                "hero_healing": p.hero_healing,
                "final_items": [gem.catalog.item_display(v) for _, v in sorted(p.final_items.items())],
                "key_item_timings": key_timings_by_id.get(p.player_id, []),
            }
        )

    major_fights = []
    for f in match.fights:
        if f.deaths >= 2:
            gs_start = tick_to_game_seconds(match, f.start_tick)
            gs_end = tick_to_game_seconds(match, f.end_tick)
            rad_gold = sum(fp.gold_delta for fp in f.players[:5])
            dire_gold = sum(fp.gold_delta for fp in f.players[5:10])
            region = (
                gem.region_of(f.centroid_x, f.centroid_y)
                if f.centroid_x is not None and f.centroid_y is not None
                else None
            )
            major_fights.append(
                {
                    "start_time_str": format_seconds(gs_start),
                    "end_time_str": format_seconds(gs_end),
                    "deaths": f.deaths,
                    "radiant_kills": f.radiant_kills,
                    "dire_kills": f.dire_kills,
                    "winner": f.winner,
                    "region": region,
                    "radiant_gold_delta": rad_gold,
                    "dire_gold_delta": dire_gold,
                }
            )

    roshans = []
    for r in match.roshans:
        gs = tick_to_game_seconds(match, r.tick)
        roshans.append(
            {
                "time_str": format_seconds(gs),
                "team": "Radiant" if r.killer_team == 2 else "Dire" if r.killer_team == 3 else str(r.killer_team),
                "killer": r.killer,
            }
        )

    tormentors = []
    for t_ev in getattr(match, "tormentors", None) or []:
        t_tk = _obj_field(t_ev, "tick")
        if isinstance(t_tk, int):
            t_gs = tick_to_game_seconds(match, t_tk)
            tormentors.append(
                {
                    "time_str": format_seconds(t_gs),
                    "killer": _obj_field(t_ev, "killer") or "unknown",
                    "killer_team": "Radiant" if _obj_field(t_ev, "killer_player_id") in (0, 1, 2, 3, 4) else (
                        "Dire" if _obj_field(t_ev, "killer_player_id") in (5, 6, 7, 8, 9) else None
                    ),
                }
            )

    aegis_events = []
    for a_ev in getattr(match, "aegis_events", None) or []:
        a_tk = _obj_field(a_ev, "tick")
        if isinstance(a_tk, int):
            a_gs = tick_to_game_seconds(match, a_tk)
            a_pid = _obj_field(a_ev, "player_id")
            a_hero = id_to_hero.get(a_pid) if isinstance(a_pid, int) else None
            aegis_events.append(
                {
                    "time_str": format_seconds(a_gs),
                    "action": _obj_field(a_ev, "event_type") or "pickup",
                    "hero": a_hero or (f"player_{a_pid}" if a_pid is not None else None),
                }
            )

    # Team net worth advantage digest from per-minute net_worth_t_min
    economy_summary: dict[str, Any] = {}
    nw_len = max((len(getattr(p, "net_worth_t_min", None) or []) for p in match.players if p.hero_name), default=0)
    if nw_len > 1:
        nw_adv_arr: list[int] = []
        for m_idx in range(nw_len):
            rad_nw = sum(
                int(p.net_worth_t_min[m_idx])
                for p in match.players
                if p.hero_name and p.team == 2 and m_idx < len(getattr(p, "net_worth_t_min", None) or [])
            )
            dire_nw = sum(
                int(p.net_worth_t_min[m_idx])
                for p in match.players
                if p.hero_name and p.team == 3 and m_idx < len(getattr(p, "net_worth_t_min", None) or [])
            )
            nw_adv_arr.append(rad_nw - dire_nw)
        for m_mark in (10, 20, 30, 40):
            if m_mark < len(nw_adv_arr):
                economy_summary[f"nw_adv_{m_mark}"] = nw_adv_arr[m_mark]
        max_r_m = max(range(len(nw_adv_arr)), key=lambda i: nw_adv_arr[i])
        max_d_m = min(range(len(nw_adv_arr)), key=lambda i: nw_adv_arr[i])
        if nw_adv_arr[max_r_m] > 0:
            economy_summary["max_rad_lead"] = [max_r_m, nw_adv_arr[max_r_m]]
        if nw_adv_arr[max_d_m] < 0:
            economy_summary["max_dire_lead"] = [max_d_m, nw_adv_arr[max_d_m]]
        # Biggest 5-minute swing (net worth shift)
        if len(nw_adv_arr) >= 6:
            best_swing = (0, 0, 0)
            for i in range(len(nw_adv_arr)):
                j_lim = min(len(nw_adv_arr), i + 6)
                for j in range(i + 1, j_lim):
                    d = nw_adv_arr[j] - nw_adv_arr[i]
                    if abs(d) > abs(best_swing[2]):
                        best_swing = (i, j, d)
            if abs(best_swing[2]) >= 2000:
                economy_summary["biggest_swing"] = [best_swing[0], best_swing[1], best_swing[2]]

    # Physical lane matchup totals (top/mid/bot Radiant vs Dire at 10m)
    lanes_summary: dict[str, Any] = {}
    for ln_id, ln_name in ((3, "top"), (2, "mid"), (1, "bot")):
        rad_lp = [p for p in match.players if p.hero_name and p.team == 2 and p.lane == ln_id]
        dire_lp = [p for p in match.players if p.hero_name and p.team == 3 and p.lane == ln_id]
        if rad_lp or dire_lp:
            rg = sum(int(getattr(p, "lane_total_gold", 0) or 0) for p in rad_lp)
            dg = sum(int(getattr(p, "lane_total_gold", 0) or 0) for p in dire_lp)
            rx = sum(int(getattr(p, "lane_total_xp", 0) or 0) for p in rad_lp)
            dx = sum(int(getattr(p, "lane_total_xp", 0) or 0) for p in dire_lp)
            rcs = sum(int(getattr(p, "lane_last_hits", 0) or 0) for p in rad_lp)
            dcs = sum(int(getattr(p, "lane_last_hits", 0) or 0) for p in dire_lp)
            gd = rg - dg
            lanes_summary[ln_name] = {
                "rad_g": rg,
                "dire_g": dg,
                "g_diff": gd,
                "xp_diff": rx - dx,
                "cs_diff": rcs - dcs,
                "winner": "Radiant" if gd >= 300 else ("Dire" if gd <= -300 else "Even"),
            }

    fb_time, fb_info = resolve_first_blood(match)
    out_summary: dict[str, Any] = {
        "match_id": match.match_id,
        "winner": "Radiant" if match.radiant_win is True else "Dire" if match.radiant_win is False else "Unknown",
        "duration_s": dur,
        "duration_str": format_seconds(dur),
        "score": {"radiant": match.radiant_score, "dire": match.dire_score},
        "radiant_team": clean_team_name(match.radiant_team_name, "Radiant"),
        "dire_team": clean_team_name(match.dire_team_name, "Dire"),
        "game_mode": GAME_MODES.get(match.game_mode, str(match.game_mode)),
        "league": gem.catalog.league_name(match.leagueid) if match.leagueid else None,
        "first_blood_time_str": format_seconds(fb_time),
        "first_blood": fb_info,
        "players": players,
        "roshans": roshans,
        "major_fights": major_fights,
    }
    if economy_summary:
        out_summary["economy"] = economy_summary
    if lanes_summary:
        out_summary["lanes"] = lanes_summary
    if tormentors:
        out_summary["tormentors"] = tormentors
    if aegis_events:
        out_summary["aegis_events"] = aegis_events
    return out_summary


@lru_cache(maxsize=1)
def _load_chat_wheel_map() -> dict[str, str]:
    data_path = resolve_data_file("chat_wheel.json")
    if data_path.exists():
        try:
            return json.loads(data_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


@lru_cache(maxsize=1)
def _load_hero_chat_wheel_map() -> dict[str, dict[str, str]]:
    data_path = resolve_data_file("hero_chat_wheel.json")
    if data_path.exists():
        try:
            return json.loads(data_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


@lru_cache(maxsize=1)
def _hero_id_to_npc_map() -> dict[int, str]:
    return {
        int(v["id"]): k
        for k, v in (gem.catalog.HEROES or {}).items()
        if isinstance(v, dict) and "id" in v
    }


def clear_dict_caches() -> None:
    """Reset cached chat wheel, hero voice, ability, and match constants dictionaries."""
    _load_chat_wheel_map.cache_clear()
    _load_hero_chat_wheel_map.cache_clear()
    _load_ability_id_map.cache_clear()
    _load_match_constants.cache_clear()


def resolve_chat_wheel_phrase(msg_id: int) -> str:
    """Resolve a numeric Dota 2 chat wheel, hero voice, or compendium phrase ID to readable text."""
    cw_map = _load_chat_wheel_map()
    direct = cw_map.get(str(msg_id))
    if direct:
        return direct
    hid, slot = divmod(msg_id, 1000)
    npc = _hero_id_to_npc_map().get(hid)
    if npc:
        hero_slots = _load_hero_chat_wheel_map().get(str(hid)) or {}
        phrase = hero_slots.get(str(slot))
        hero_name = gem.catalog.hero_display(npc)
        if phrase:
            return f"{phrase} [{hero_name}]"
        if 1 <= slot <= 29:
            return f"{hero_name} (voice #{slot})"
    if 100_000 <= msg_id < 200_000:
        return f"Compendium Team/Fandom #{msg_id}"
    if 400_000 <= msg_id < 500_000:
        return f"Compendium Talent/Sticker #{msg_id}"
    if msg_id >= 10_000:
        return f"Compendium/Event #{msg_id}"
    return f"ChatWheel #{msg_id}"


def build_chat_wheel_dict(chat_wheel_events: list[Any]) -> dict[str, str]:
    """Build a minimal ``{id: phrase}`` dictionary for all IDs used in the replay."""
    out: dict[str, str] = {}
    for ev in chat_wheel_events:
        cid = ev[2] if isinstance(ev, (list, tuple)) and len(ev) >= 3 else (ev.get("chat_message_id") if isinstance(ev, dict) else None)
        if isinstance(cid, int) and str(cid) not in out:
            out[str(cid)] = resolve_chat_wheel_phrase(cid)
    return dict(sorted(out.items(), key=lambda kv: int(kv[0])))


def recompute_stuns_dealt(match: ParsedMatch) -> dict[int, float]:
    """Recompute per-player stun seconds from ``MODIFIER_REMOVE`` only (fixes 2x ADD+REMOVE bug)."""
    hero_to_pid = {p.hero_name: p.player_id for p in match.players if p.hero_name}
    pid_to_team = {p.player_id: p.team for p in match.players if p.hero_name}
    totals: dict[int, float] = {pid: 0.0 for pid in hero_to_pid.values()}

    has_remove_stuns = False
    for entry in getattr(match, "combat_log", None) or []:
        if (
            getattr(entry, "stun_duration", 0) > 0
            and str(getattr(entry, "log_type", "")) == "MODIFIER_REMOVE"
            and getattr(entry, "target_is_hero", False)
            and not getattr(entry, "target_is_illusion", False)
        ):
            atk_pid = _resolve_combat_source_slot(
                getattr(entry, "damage_source_name", "") or "",
                getattr(entry, "attacker_name", "") or "",
                hero_to_pid,
            )
            tgt_pid = hero_to_pid.get(getattr(entry, "target_name", ""))
            if atk_pid is not None and tgt_pid is not None and pid_to_team.get(atk_pid) != pid_to_team.get(tgt_pid):
                totals[atk_pid] += float(entry.stun_duration)
                has_remove_stuns = True

    if not has_remove_stuns:
        # Fallback if replay has no MODIFIER_REMOVE stun entries
        return {p.player_id: round(float(getattr(p, "stuns_dealt", 0.0) or 0.0), 2) for p in match.players if p.hero_name}
    return {pid: round(val, 2) for pid, val in totals.items()}


_SUMMON_TOKEN_TO_HERO_SUFFIX: tuple[tuple[str, str], ...] = (
    ("witch_doctor_death_ward", "witch_doctor"),
    ("eidolon", "enigma"),
    ("lone_druid_bear", "lone_druid"),
    ("warlock_golem", "warlock"),
    ("visage_familiar", "visage"),
    ("lycan_wolf", "lycan"),
    ("beastmaster_boar", "beastmaster"),
    ("beastmaster_greater_boar", "beastmaster"),
    ("beastmaster_hawk", "beastmaster"),
    ("furion_treant", "furion"),
    ("invoker_forged_spirit", "invoker"),
    ("broodmother_spider", "broodmother"),
    ("shadow_shaman_ward", "shadow_shaman"),
    ("venomancer_plague_ward", "venomancer"),
    ("pugna_nether_ward", "pugna"),
    ("clinkz_skeleton", "clinkz"),
    ("undying_zombie", "undying"),
    ("weaver_swarm", "weaver"),
    ("grimstroke_ink_creature", "grimstroke"),
    ("earth_panda", "brewmaster"),
    ("storm_panda", "brewmaster"),
    ("fire_panda", "brewmaster"),
    ("void_panda", "brewmaster"),
    ("dark_troll_warlord_skeleton", "enigma"),
)


def _resolve_combat_source_slot(
    damage_source_name: str,
    attacker_name: str,
    hero_to_slot: dict[str, int],
) -> int | None:
    if damage_source_name and damage_source_name in hero_to_slot:
        return hero_to_slot[damage_source_name]
    if attacker_name and attacker_name in hero_to_slot:
        return hero_to_slot[attacker_name]
    for raw in (attacker_name, damage_source_name):
        if not raw:
            continue
        low = raw.lower()
        for tok, hero_suffix in _SUMMON_TOKEN_TO_HERO_SUFFIX:
            if tok in low:
                cand = f"npc_dota_hero_{hero_suffix}"
                if cand in hero_to_slot:
                    return hero_to_slot[cand]
    return None


def reattribute_fight_damage(
    match: ParsedMatch,
    *,
    radius: float = 3000.0,
) -> None:
    """Recompute fight ``damage_dealt``/``damage_taken`` on ``match.fights`` including controlled units & clones."""
    fights_list = getattr(match, "fights", None) or []
    if not fights_list or not getattr(match, "combat_log", None):
        return

    hero_to_slot = {p.hero_name: p.player_id for p in match.players if p.hero_name}
    slot_to_team = {p.player_id: p.team for p in match.players if p.hero_name}
    pos_index: dict[int, tuple[list[int], list[tuple[float, float]]]] = {}
    for p in match.players:
        if p.hero_name and p.position_log:
            ticks = [pt[0] for pt in p.position_log]
            coords = [(float(pt[1]), float(pt[2])) for pt in p.position_log]
            pos_index[p.player_id] = (ticks, coords)

    def _pos_at(slot: int, tick: int) -> tuple[float, float] | None:
        item = pos_index.get(slot)
        if not item:
            return None
        ticks, coords = item
        i = bisect.bisect_left(ticks, tick)
        if i == 0:
            return coords[0]
        if i >= len(ticks):
            return coords[-1]
        if (tick - ticks[i - 1]) <= (ticks[i] - tick):
            return coords[i - 1]
        return coords[i]

    for f in fights_list:
        for fp in f.players:
            fp.damage_dealt = 0
            fp.damage_taken = 0

    for entry in match.combat_log:
        if (
            str(getattr(entry, "log_type", "")) != "DAMAGE"
            or not getattr(entry, "target_is_hero", False)
            or getattr(entry, "target_is_illusion", False)
        ):
            continue
        tgt_slot = hero_to_slot.get(getattr(entry, "target_name", "") or "")
        if tgt_slot is None:
            continue
        src_slot = _resolve_combat_source_slot(
            getattr(entry, "damage_source_name", "") or "",
            getattr(entry, "attacker_name", "") or "",
            hero_to_slot,
        )
        if src_slot is None or src_slot == tgt_slot:
            continue
        if slot_to_team.get(src_slot) == slot_to_team.get(tgt_slot):
            continue

        tick = int(getattr(entry, "tick", 0) or 0)
        val = int(getattr(entry, "value", 0) or 0)
        if val <= 0:
            continue

        tgt_pos = _pos_at(tgt_slot, tick)
        src_pos = _pos_at(src_slot, tick)
        best_fight = None
        best_dist = math.inf

        for f in fights_list:
            if tick < int(f.start_tick) or tick > int(f.end_tick):
                continue
            cx, cy = f.centroid_x, f.centroid_y
            if isinstance(cx, (int, float)) and isinstance(cy, (int, float)):
                d_tgt = math.dist(tgt_pos, (cx, cy)) if tgt_pos is not None else math.inf
                d_src = math.dist(src_pos, (cx, cy)) if src_pos is not None else math.inf
                # Match if victim OR attacker is in fight radius (captures Death Ward / Tempest Double / Haunt)
                if d_tgt <= radius or d_src <= radius:
                    d_rank = min(d_tgt, d_src)
                    if d_rank < best_dist:
                        best_dist = d_rank
                        best_fight = f
            elif best_fight is None:
                best_fight = f

        if best_fight is not None:
            for fp in best_fight.players:
                if fp.player_id == src_slot:
                    fp.damage_dealt += val
                elif fp.player_id == tgt_slot:
                    fp.damage_taken += val


def build_draft_summary(
    match: ParsedMatch,
    match_details: Any = None,
    chat_banned_hero_ids: list[int] | None = None,
) -> dict[str, Any] | None:
    """Build picks & bans summary from DraftExtractor or match_details + chat ban events."""
    id_to_npc = dict(_hero_id_to_npc_map())
    for p in match.players:
        if getattr(p, "hero_id", 0) and p.hero_name:
            id_to_npc[int(p.hero_id)] = p.hero_name
    if match_details is not None:
        # Also resolve from player roster slot -> hero_name in ParsedMatch
        slot_to_npc = {p.player_id: p.hero_name for p in match.players if p.hero_name}
        for mp in getattr(match_details, "players", ()) or ():
            ps = int(getattr(mp, "player_slot", -1))
            pid = ps if 0 <= ps < 10 else ((ps - 128) + 5 if 128 <= ps < 138 else None)
            hid = int(getattr(mp, "hero_id", 0) or 0)
            if pid is not None and hid > 0 and pid in slot_to_npc:
                id_to_npc[hid] = slot_to_npc[pid]

    raw_draft = getattr(match, "draft", None) or []
    if raw_draft:
        picks = []
        bans = []
        for idx, ev in enumerate(raw_draft, start=1):
            hero = getattr(ev, "hero_name", "") or id_to_npc.get(int(getattr(ev, "hero_id", 0) or 0), "")
            team = "rad" if getattr(ev, "team", 0) == 2 else "dire" if getattr(ev, "team", 0) == 3 else None
            gs = tick_to_game_seconds(match, getattr(ev, "tick", None))
            entry = {"order": idx, "team": team, "hero": hero}
            if gs is not None:
                entry["time_str"] = format_seconds(gs)
            if getattr(ev, "is_pick", False):
                picks.append(entry)
            else:
                bans.append(entry)
        return {
            "game_mode": GAME_MODES.get(match.game_mode, str(match.game_mode)),
            "picks": picks,
            "bans": bans,
        }

    picks_list: list[dict[str, Any]] = []
    bans_list: list[str] = []
    seen_bans: set[str] = set()

    if match_details is not None:
        pick_meta: dict[int, tuple[int, bool]] = {}
        for mp in getattr(match_details, "players", ()) or ():
            hid = int(getattr(mp, "hero_id", 0) or 0)
            if hid > 0:
                pick_meta[hid] = (
                    int(getattr(mp, "hero_pick_order", 0) or 0),
                    bool(getattr(mp, "hero_was_randomed", False)),
                )
        for pb in getattr(match_details, "picks_bans", ()) or ():
            hid = int(getattr(pb, "hero_id", 0) or 0)
            if hid <= 0:
                continue
            hero = id_to_npc.get(hid) or f"hero_{hid}"
            if getattr(pb, "is_pick", False):
                team_val = getattr(pb, "team", None)
                team_str = "rad" if team_val == 0 else "dire" if team_val == 1 else None
                order, is_rand = pick_meta.get(hid, (len(picks_list) + 1, False))
                row: dict[str, Any] = {"order": order, "team": team_str, "hero": hero}
                if is_rand:
                    row["random"] = True
                picks_list.append(row)
            else:
                if hero not in seen_bans:
                    seen_bans.add(hero)
                    bans_list.append(hero)

    for hid in chat_banned_hero_ids or []:
        if hid > 0:
            hero = id_to_npc.get(hid) or f"hero_{hid}"
            if hero not in seen_bans:
                seen_bans.add(hero)
                bans_list.append(hero)

    if picks_list:
        picks_list.sort(key=lambda r: (r.get("order") or 999))
    if not picks_list and not bans_list:
        return None
    return {
        "game_mode": GAME_MODES.get(match.game_mode, str(match.game_mode)),
        "picks": picks_list,
        "bans": bans_list,
    }


def build_disconnect_events(
    match: ParsedMatch,
    chat_dc_events: list[tuple[int, str, int]],
    conn_transitions: list[tuple[int, int, int | None, int]] | None = None,
) -> list[dict[str, Any]]:
    """Pair per-player disconnect and reconnect/abandon events inside the active match."""
    id_to_hero = {p.player_id: p.hero_name for p in match.players if p.hero_name}
    cutoff_tick = match.post_game_tick or match.game_end_tick

    events_by_pid: dict[int, list[tuple[int, str]]] = {}
    for tick, kind, pid in chat_dc_events:
        if cutoff_tick is not None and tick > cutoff_tick:
            continue
        if pid < 0 or pid >= 10:
            continue
        events_by_pid.setdefault(pid, []).append((tick, kind))

    # Merge entity m_iConnectionState transitions when chat events missed one
    # Connection state: 2=connected, 3=disconnected, 5=loading/reconnecting
    if conn_transitions:
        for tick, pid, prev_s, new_s in conn_transitions:
            if cutoff_tick is not None and tick > cutoff_tick:
                continue
            if prev_s is None:
                continue
            plist = events_by_pid.setdefault(pid, [])
            if prev_s == 2 and new_s == 3:
                if not any(abs(t - tick) <= 60 and k == "disconnect" for t, k in plist):
                    plist.append((tick, "disconnect"))
            elif prev_s in (3, 5) and new_s == 2:
                if not any(abs(t - tick) <= 60 and k == "reconnect" for t, k in plist):
                    plist.append((tick, "reconnect"))

    out: list[dict[str, Any]] = []
    for pid, evs in sorted(events_by_pid.items()):
        evs.sort(key=lambda x: x[0])
        open_dc: dict[str, Any] | None = None
        for tick, kind in evs:
            gs = tick_to_game_seconds(match, tick)
            t_str = format_seconds(gs)
            if kind == "disconnect":
                if open_dc is None:
                    open_dc = {
                        "player_id": pid,
                        "hero": id_to_hero.get(pid, f"player_{pid}"),
                        "disconnect_tick": tick,
                        "disconnect_s": gs,
                        "disconnect_time_str": t_str,
                        "reconnect_tick": None,
                        "reconnect_time_str": None,
                        "duration_s": None,
                        "abandoned": False,
                    }
            elif kind == "abandon":
                if open_dc is not None:
                    open_dc["abandoned"] = True
                else:
                    out.append(
                        {
                            "player_id": pid,
                            "hero": id_to_hero.get(pid, f"player_{pid}"),
                            "disconnect_tick": tick,
                            "disconnect_time_str": t_str,
                            "reconnect_tick": None,
                            "reconnect_time_str": None,
                            "duration_s": None,
                            "abandoned": True,
                        }
                    )
            elif kind == "reconnect" and open_dc is not None:
                open_dc["reconnect_tick"] = tick
                open_dc["reconnect_time_str"] = t_str
                if open_dc.get("disconnect_tick") is not None:
                    open_dc["duration_s"] = max(0, int(round((tick - int(open_dc["disconnect_tick"])) / 30.0)))
                elif gs is not None and open_dc.get("disconnect_s") is not None:
                    open_dc["duration_s"] = max(0, int(gs - open_dc["disconnect_s"]))
                open_dc.pop("disconnect_s", None)
                out.append(open_dc)
                open_dc = None

        if open_dc is not None:
            open_dc.pop("disconnect_s", None)
            out.append(open_dc)

    out.sort(key=lambda r: r.get("disconnect_tick", 0))
    return out


@lru_cache(maxsize=1)
def _load_ability_id_map() -> dict[str, str]:
    data_path = resolve_data_file("ability_ids.json")
    if data_path.exists():
        try:
            return json.loads(data_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def resolve_ping_type(ping_type: Any) -> str:
    """Resolve Valve ping_wheel nID integer to canonical ping callout name."""
    if isinstance(ping_type, int):
        return PING_TYPE_NAMES.get(ping_type, f"ping_{ping_type}")
    return str(ping_type or "ping")


def resolve_ping_source(source: Any) -> str:
    """Normalize protobuf ping_source enum string to concise label."""
    s = str(source or "default")
    return PING_SOURCE_NAMES.get(s, s.removeprefix("k_ePingSource_").lower() or "default")


def resolve_ability_ping_type(ping_type: Any) -> str:
    """Resolve DOTA_ABILITY_PING_TYPE enum/int to concise status label."""
    if isinstance(ping_type, int):
        return ABILITY_PING_TYPE_NAMES.get(ping_type, f"type_{ping_type}")
    s = str(ping_type or "")
    return s.removeprefix("ABILITY_PING_").lower() if s else "ready"


def resolve_ability_name_by_id(ability_id: int | None) -> str | None:
    """Resolve numeric ability/item ID to canonical key via bundled ability_ids.json."""
    if not isinstance(ability_id, int) or ability_id <= 0:
        return None
    return _load_ability_id_map().get(str(ability_id))


def build_pregame_summary(
    match: ParsedMatch,
    user_events: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Build a detailed chronological pre-horn (``tick <= game_start_tick``) summary."""
    horn_tick = match.game_start_tick
    if horn_tick is None or horn_tick <= 0:
        return None

    id_to_hero = {p.player_id: p.hero_name for p in match.players if p.hero_name}
    ue = user_events or {}

    starting_purchases: dict[str, list[list[str]]] = {}
    for p in match.players:
        hero = p.hero_name or f"player_{p.player_id}"
        items: list[list[str]] = []
        for entry in p.purchase_log:
            if entry.tick <= horn_tick:
                gs = entry.game_time_s if entry.game_time_s is not None else tick_to_game_seconds(match, entry.tick)
                key = entry.value_name or ""
                if key:
                    items.append([format_seconds(gs), key])
        if items:
            starting_purchases[hero] = items

    timeline_rows: list[tuple[int, int, dict[str, Any]]] = []
    seq = 0

    def _push(tick: int, item: dict[str, Any]) -> None:
        nonlocal seq
        seq += 1
        timeline_rows.append((tick, seq, item))

    for lp_ev in ue.get("location_pings") or []:
        tick = lp_ev.get("tick")
        if not isinstance(tick, int) or tick > horn_tick:
            continue
        lp = lp_ev.get("location_ping") or {}
        pid = lp_ev.get("player_id")
        gs = lp_ev.get("game_time_s") if isinstance(lp_ev.get("game_time_s"), (int, float)) else tick_to_game_seconds(match, tick)
        px, py = lp.get("x"), lp.get("y")
        row: dict[str, Any] = {
            "kind": "ping",
            "t": format_seconds(gs),
            "player": id_to_hero.get(pid, pid) if isinstance(pid, int) else pid,
            "ping_type": resolve_ping_type(lp.get("type")),
        }
        src = resolve_ping_source(lp.get("ping_source"))
        if src != "default":
            row["source"] = src
        if lp.get("direct_ping"):
            row["direct"] = True
        tgt = lp_ev.get("target_name") or (lp.get("target") if isinstance(lp.get("target"), int) and lp["target"] >= 0 else None)
        if tgt is not None:
            row["target"] = tgt
        if isinstance(px, (int, float)) and isinstance(py, (int, float)):
            row["x"] = round(float(px))
            row["y"] = round(float(py))
            row["region"] = gem.region_of(float(px), float(py))
        _push(tick, row)

    for ap_ev in ue.get("ability_pings") or []:
        tick = ap_ev.get("tick")
        if not isinstance(tick, int) or tick > horn_tick:
            continue
        pid = ap_ev.get("player_id")
        gs = ap_ev.get("game_time_s") if isinstance(ap_ev.get("game_time_s"), (int, float)) else tick_to_game_seconds(match, tick)
        ab_id = ap_ev.get("ability_id")
        ab_name = ap_ev.get("ability_name") or resolve_ability_name_by_id(ab_id) or (f"ability_{ab_id}" if ab_id is not None else "unknown")
        row = {
            "kind": "ability_ping",
            "t": format_seconds(gs),
            "player": id_to_hero.get(pid, pid) if isinstance(pid, int) else pid,
            "ability": ab_name,
            "ping_type": resolve_ability_ping_type(ap_ev.get("type")),
        }
        if ap_ev.get("cooldown_seconds"):
            row["cooldown_s"] = ap_ev["cooldown_seconds"]
        _push(tick, row)

    for cw_ev in ue.get("chat_wheel") or []:
        tick = cw_ev.get("tick")
        if not isinstance(tick, int) or tick > horn_tick:
            continue
        pid = cw_ev.get("player_id")
        gs = cw_ev.get("game_time_s") if isinstance(cw_ev.get("game_time_s"), (int, float)) else tick_to_game_seconds(match, tick)
        cid = cw_ev.get("chat_message_id")
        row = {
            "kind": "chat_wheel",
            "t": format_seconds(gs),
            "player": id_to_hero.get(pid, pid) if isinstance(pid, int) else pid,
            "id": cid,
            "phrase": resolve_chat_wheel_phrase(cid) if isinstance(cid, int) else str(cid),
        }
        _push(tick, row)

    for ch in getattr(match, "chat", None) or []:
        if ch.tick <= horn_tick:
            gs = tick_to_game_seconds(match, ch.tick)
            pid = _player_index_from_slot(getattr(ch, "player_slot", None))
            _push(
                ch.tick,
                {
                    "kind": "chat",
                    "t": format_seconds(gs),
                    "player": id_to_hero.get(pid, getattr(ch, "player_slot", None)) if pid is not None else getattr(ch, "player_slot", None),
                    "text": ch.text,
                },
            )

    smokes_out: list[dict[str, Any]] = []
    for s in match.smoke_events:
        if s.tick <= horn_tick:
            gs = tick_to_game_seconds(match, s.tick)
            parts = [part.hero_name for part in s.participants if part.hero_name]
            sm_row: dict[str, Any] = {
                "t": format_seconds(gs),
                "activator": s.activator,
                "participants": parts,
            }
            if s.activation_x is not None and s.activation_y is not None:
                sm_row["x"] = round(float(s.activation_x))
                sm_row["y"] = round(float(s.activation_y))
                sm_row["region"] = gem.region_of(float(s.activation_x), float(s.activation_y))
            smokes_out.append(sm_row)
            _push(s.tick, {"kind": "smoke", **sm_row})

    wards_out: list[dict[str, Any]] = []
    for w in match.wards:
        if w.tick <= horn_tick:
            gs = tick_to_game_seconds(match, w.tick)
            w_row: dict[str, Any] = {
                "t": format_seconds(gs),
                "ward_type": w.ward_type,
                "placer": w.placer,
            }
            if w.x is not None and w.y is not None:
                w_row["x"] = round(float(w.x))
                w_row["y"] = round(float(w.y))
                w_row["region"] = gem.region_of(float(w.x), float(w.y))
            if w.killer:
                w_row["killer"] = w.killer
            wards_out.append(w_row)
            _push(w.tick, {"kind": "ward", **w_row})

    # Pre-horn casts, PvP hits, and kills from combat_log
    for e in getattr(match, "combat_log", None) or []:
        if e.tick > horn_tick:
            continue
        gs = tick_to_game_seconds(match, e.tick)
        t_str = format_seconds(gs)
        atk = e.damage_source_name or e.attacker_name or ""
        tgt = e.target_name or ""
        if e.log_type == "DEATH" and e.target_is_hero and not e.target_is_illusion:
            _push(
                e.tick,
                {
                    "kind": "kill",
                    "t": t_str,
                    "killer": atk,
                    "victim": tgt,
                    "ability": e.inflictor_name or "attack",
                },
            )
        elif e.log_type in ("ABILITY", "ITEM") and e.attacker_is_hero and not e.attacker_is_illusion:
            ab = e.inflictor_name or ""
            if ab and not ab.startswith("modifier_"):
                ev_row: dict[str, Any] = {"kind": e.log_type.lower(), "t": t_str, "player": atk, "ability": ab}
                if tgt and tgt != atk:
                    ev_row["target"] = tgt
                _push(e.tick, ev_row)
        elif (
            e.log_type == "DAMAGE"
            and e.attacker_is_hero
            and e.target_is_hero
            and not e.attacker_is_illusion
            and not e.target_is_illusion
            and atk != tgt
            and (e.value or 0) >= 25
        ):
            _push(
                e.tick,
                {
                    "kind": "hero_damage",
                    "t": t_str,
                    "attacker": atk,
                    "target": tgt,
                    "damage": int(e.value),
                    "ability": e.inflictor_name or "attack",
                },
            )

    skirmishes: list[dict[str, Any]] = []
    for idx, f in enumerate(match.fights):
        if f.start_tick <= horn_tick:
            s_gs = tick_to_game_seconds(match, f.start_tick)
            e_gs = tick_to_game_seconds(match, f.end_tick)
            skirmishes.append(
                {
                    "fight_index": idx,
                    "t_start": format_seconds(s_gs),
                    "t_end": format_seconds(e_gs),
                    "deaths": f.deaths,
                    "radiant_kills": f.radiant_kills,
                    "dire_kills": f.dire_kills,
                    "heroes": [
                        id_to_hero[fp.player_id]
                        for fp in f.players
                        if gem.is_active_fight_participant(fp) and fp.player_id in id_to_hero
                    ],
                }
            )

    opening_runes: list[dict[str, Any]] = []
    for r in match.runes:
        if r.end_tick is not None and horn_tick <= r.end_tick <= horn_tick + 15 * 30:
            gs = tick_to_game_seconds(match, r.end_tick)
            r_pid = getattr(r, "player_id", None)
            orow: dict[str, Any] = {
                "t": format_seconds(gs),
                "rune": RUNE_NAMES.get(r.rune_type, str(r.rune_type)),
                "hero": id_to_hero.get(r_pid, r_pid) if isinstance(r_pid, int) else getattr(r, "hero", None),
            }
            if r.x is not None and r.y is not None:
                orow["region"] = gem.region_of(float(r.x), float(r.y))
            opening_runes.append(orow)

    timeline_rows.sort(key=lambda row: (row[0], row[1]))
    timeline = [row[2] for row in timeline_rows]

    if not any((starting_purchases, smokes_out, wards_out, skirmishes, timeline, opening_runes)):
        return None

    pregame_dur = getattr(match, "pre_game_duration", None)
    pregame_dur_s = (
        int(pregame_dur)
        if isinstance(pregame_dur, (int, float)) and pregame_dur > 0
        else int(round(horn_tick / 30.0))
    )
    return {
        "horn_tick": horn_tick,
        "pregame_duration_s": pregame_dur_s,
        "starting_purchases": starting_purchases,
        "smokes": smokes_out,
        "wards": wards_out,
        "skirmishes": skirmishes,
        "opening_runes": opening_runes,
        "timeline": timeline,
    }


_KEY_EVENT_ALWAYS_ITEMS = frozenset(
    {
        "refresher",
        "refresher_shard",
        "cheese",
        "aegis",
        "aeon_disk",
        "gem",
        "rapier",
    }
)
_KEY_EVENT_FIGHT_ITEMS = frozenset(
    {
        "black_king_bar",
        "satanic",
        "sheepstick",
        "guardian_greaves",
        "pipe",
        "crimson_guard",
    }
)
_KEY_TACTICAL_ITEMS = _KEY_EVENT_ALWAYS_ITEMS | _KEY_EVENT_FIGHT_ITEMS
_KEY_EVENT_OBJ_TOKENS = ("tower", "rax", "barracks", "fort", "roshan", "tormentor", "miniboss")
_KEY_RUNE_TYPES = frozenset({0, 1, 2, 3, 4, 6, 8, 9})  # exclude routine bounty (5) and water (7)


GOLD_REASON_NAMES: dict[str, str] = {
    "0": "starting_or_other",
    "1": "death",
    "2": "buyback",
    "6": "ability",
    "11": "buildings",
    "12": "hero_kills",
    "13": "creeps",
    "14": "neutrals",
    "16": "courier",
    "17": "bounty_runes",
    "19": "shared",
    "20": "ward_kills",
    "21": "assist_bonus",
    "22": "summons",
}

XP_REASON_NAMES: dict[str, str] = {
    "0": "other",
    "1": "heroes",
    "2": "creeps",
    "3": "roshan",
    "4": "wisdom_shrine",
}


def annotate_fights_kill_feed(match: ParsedMatch, fights_list: list[dict[str, Any]]) -> None:
    """Attach chronological ``kills`` and ``buybacks`` to each fight without overlapping duplicates."""
    hero_kills: list[tuple[int, str, str, str, str]] = []
    seen_kill_sigs: set[tuple[int, str]] = set()
    buybacks_all: list[tuple[int, str, str, int]] = []

    for mp in match.players:
        hero = mp.hero_name or f"player_{mp.player_id}"
        for kl in getattr(mp, "kills_log", None) or []:
            if (
                not getattr(kl, "target_is_hero", False)
                or getattr(kl, "target_is_illusion", False)
                or getattr(kl, "will_reincarnate", False)
            ):
                continue
            gs = getattr(kl, "game_time_s", None)
            if gs is None:
                gs = tick_to_game_seconds(match, kl.tick)
            ab = getattr(kl, "inflictor_name", None) or "attack"
            victim = str(kl.target_name or "")
            seen_kill_sigs.add((int(kl.tick), victim))
            hero_kills.append((int(kl.tick), format_seconds(gs), hero, victim, str(ab)))
        for bb in getattr(mp, "buybacks", None) or []:
            bb_tick = _obj_field(bb, "tick")
            if not isinstance(bb_tick, int):
                continue
            gs = tick_to_game_seconds(match, bb_tick)
            cost = int(_obj_field(bb, "cost") or 0)
            buybacks_all.append((bb_tick, format_seconds(gs), hero, cost))

    # Also capture non-player hero deaths (e.g. tower/roshan/creep kills) so fight deaths add up
    for e in getattr(match, "combat_log", None) or []:
        if (
            e.log_type == "DEATH"
            and e.target_is_hero
            and not e.target_is_illusion
            and not getattr(e, "will_reincarnate", False)
        ):
            victim = str(e.target_name or "")
            if (int(e.tick), victim) not in seen_kill_sigs:
                seen_kill_sigs.add((int(e.tick), victim))
                gs = e.game_time_s if e.game_time_s is not None else tick_to_game_seconds(match, e.tick)
                atk = e.damage_source_name or e.attacker_name or "unknown"
                ab = e.inflictor_name or "attack"
                hero_kills.append((int(e.tick), format_seconds(gs), str(atk), victim, str(ab)))

    hero_kills.sort(key=lambda r: r[0])
    buybacks_all.sort(key=lambda r: r[0])

    # Precompute expected per-victim death counts in each fight so Aegis pops & overlapping skirmishes never steal/inflate kills
    id_to_hero = {p.player_id: p.hero_name for p in match.players if p.hero_name}
    expected_deaths_by_fight: list[dict[str, int]] = []
    for f_dict in fights_list:
        exp_map: dict[str, int] = {}
        if isinstance(f_dict, dict):
            for fp in f_dict.get("players") or []:
                if not isinstance(fp, dict):
                    continue
                d_cnt = int(fp.get("deaths") if fp.get("deaths") is not None else (fp.get("d") or 0))
                if d_cnt <= 0:
                    continue
                h_name = fp.get("h") or fp.get("hero")
                if not h_name and isinstance(fp.get("player_id"), int):
                    h_name = id_to_hero.get(fp["player_id"])
                if h_name:
                    exp_map[str(h_name)] = exp_map.get(str(h_name), 0) + d_cnt
        expected_deaths_by_fight.append(exp_map)

    # Assign each kill and buyback to at most ONE best-matching fight
    kills_per_fight: list[list[list[Any]]] = [[] for _ in fights_list]
    assigned_victim_cnt: list[dict[str, int]] = [{} for _ in fights_list]
    for tk, t_str, killer, victim, ab in hero_kills:
        best_idx: int | None = None
        best_score: tuple[int, float] | None = None
        for idx, f_dict in enumerate(fights_list):
            if not isinstance(f_dict, dict):
                continue
            lo = int(f_dict.get("start_tick") or 0)
            hi = int(f_dict.get("end_tick") or 0)
            if not (lo <= tk <= hi):
                continue
            f_deaths = int(f_dict.get("deaths") or 0)
            if f_deaths > 0 and len(kills_per_fight[idx]) >= f_deaths:
                continue
            exp_map = expected_deaths_by_fight[idx]
            if exp_map:
                if assigned_victim_cnt[idx].get(victim, 0) >= exp_map.get(victim, 0):
                    continue
            d_lo = f_dict.get("first_death_tick")
            d_hi = f_dict.get("last_death_tick")
            in_death_span = isinstance(d_lo, int) and isinstance(d_hi, int) and (d_lo - 2 <= tk <= d_hi + 2)
            center = ((d_lo + d_hi) / 2.0) if (isinstance(d_lo, int) and isinstance(d_hi, int)) else ((lo + hi) / 2.0)
            score = (0 if in_death_span else 1, abs(tk - center))
            if best_score is None or score < best_score:
                best_score = score
                best_idx = idx
        if best_idx is not None:
            kills_per_fight[best_idx].append([t_str, killer, victim, ab])
            assigned_victim_cnt[best_idx][victim] = assigned_victim_cnt[best_idx].get(victim, 0) + 1

    bbs_per_fight: list[list[list[Any]]] = [[] for _ in fights_list]
    for tk, t_str, h, cost in buybacks_all:
        best_idx = None
        best_dist: float | None = None
        for idx, f_dict in enumerate(fights_list):
            if not isinstance(f_dict, dict):
                continue
            lo = int(f_dict.get("start_tick") or 0)
            hi = int(f_dict.get("end_tick") or 0)
            if lo <= tk <= hi:
                dist = abs(tk - ((lo + hi) / 2.0))
                if best_dist is None or dist < best_dist:
                    best_dist = dist
                    best_idx = idx
        if best_idx is not None:
            bbs_per_fight[best_idx].append([t_str, h, cost])

    for idx, f_dict in enumerate(fights_list):
        if not isinstance(f_dict, dict):
            continue
        if kills_per_fight[idx]:
            f_dict["kills"] = kills_per_fight[idx]
        if bbs_per_fight[idx]:
            f_dict["buybacks"] = bbs_per_fight[idx]


def build_key_events(match: ParsedMatch) -> list[list[Any]]:
    """Build compact, spam-free list of pivotal match milestones without raw combat_log."""
    id_to_hero = {p.player_id: p.hero_name for p in match.players if p.hero_name}
    rows_with_tick: list[tuple[int, int, list[Any]]] = []
    seen: set[tuple[Any, ...]] = set()
    cutoff = match.post_game_tick
    seq = 0

    def _add(tick: int, row: list[Any]) -> None:
        nonlocal seq
        sig = (tick, *row)
        if sig in seen:
            return
        seen.add(sig)
        seq += 1
        rows_with_tick.append((tick, seq, row))

    for mp in match.players:
        hero = mp.hero_name or f"player_{mp.player_id}"
        for bb in getattr(mp, "buybacks", None) or []:
            bb_tick = _obj_field(bb, "tick")
            if not isinstance(bb_tick, int) or (cutoff is not None and bb_tick > cutoff):
                continue
            gs = tick_to_game_seconds(match, bb_tick)
            cost = int(_obj_field(bb, "cost") or 0)
            _add(bb_tick, [format_seconds(gs), "buyback", hero, cost])

    last_rune_tick: dict[tuple[str, str], int] = {}
    for r in getattr(match, "runes", None) or []:
        r_tick = getattr(r, "end_tick", None)
        r_type = getattr(r, "rune_type", None)
        outcome = str(getattr(r, "outcome", "") or "").lower()
        if outcome == "denied":
            continue
        if not isinstance(r_tick, int) or r_type not in _KEY_RUNE_TYPES:
            continue
        if cutoff is not None and r_tick > cutoff:
            continue
        r_pid = getattr(r, "player_id", None)
        r_hero = (
            id_to_hero.get(r_pid, getattr(r, "hero", None) or f"player_{r_pid}")
            if isinstance(r_pid, int)
            else getattr(r, "hero", None)
        )
        if not r_hero:
            continue
        gs = tick_to_game_seconds(match, r_tick)
        rune_lbl = RUNE_NAMES.get(r_type, str(r_type or ""))
        r_key = (r_hero, rune_lbl)
        if r_key in last_rune_tick and abs(r_tick - last_rune_tick[r_key]) <= 60:
            continue
        last_rune_tick[r_key] = r_tick
        _add(r_tick, [format_seconds(gs), "rune", r_hero, rune_lbl])

    fight_windows = [
        (int(f.start_tick) - 90, int(f.end_tick) + 90)
        for f in (getattr(match, "fights", None) or [])
    ]

    def _in_any_fight(tk: int) -> bool:
        if not fight_windows:
            return True
        return any(lo <= tk <= hi for lo, hi in fight_windows)

    fb_time_resolved, fb_info = resolve_first_blood(match)
    fb_victim = (fb_info or {}).get("victim") if fb_info else None
    first_blood_added = False
    last_item_tick: dict[tuple[str, str], int] = {}
    last_wisdom_tick: dict[str, int] = {}
    for e in getattr(match, "combat_log", None) or []:
        if cutoff is not None and e.tick > cutoff:
            continue
        lt = str(e.log_type or "")
        gs = e.game_time_s if e.game_time_s is not None else tick_to_game_seconds(match, e.tick)
        t_str = format_seconds(gs)
        atk = e.damage_source_name or e.attacker_name or ""
        tgt = e.target_name or ""
        inf = e.inflictor_name or ""

        if lt == "DEATH":
            is_hero = bool(e.target_is_hero and not e.target_is_illusion and not getattr(e, "will_reincarnate", False))
            tgt_low = tgt.lower()
            is_obj = "courier" not in tgt_low and any(tok in tgt_low for tok in _KEY_EVENT_OBJ_TOKENS)
            if is_obj:
                _add(e.tick, [t_str, "kill", atk or "unknown", tgt, inf or "attack"])
            elif is_hero and not first_blood_added:
                atk_low = atk.lower()
                valid_fb = (
                    (fb_victim is not None and tgt == fb_victim)
                    or (
                        fb_victim is None
                        and bool(atk)
                        and atk != tgt
                        and "creep" not in atk_low
                        and "neutral" not in atk_low
                    )
                )
                if valid_fb:
                    first_blood_added = True
                    fb_killer = (fb_info or {}).get("killer") or atk or "unknown"
                    _add(e.tick, [t_str, "first_blood", fb_killer, tgt, inf or "attack"])
        elif lt == "MULTIKILL":
            actor = atk or tgt
            val = int(e.value or 0)
            if actor and val >= 3:
                _add(e.tick, [t_str, "multikill", actor, val])
        elif lt == "KILLSTREAK":
            actor = atk or tgt
            val = int(e.value or 0)
            if actor and (val in (5, 7, 9, 10) or (val >= 15 and val % 5 == 0)):
                _add(e.tick, [t_str, "killstreak", actor, val])
        elif lt == "XP" and e.target_is_hero and not e.target_is_illusion and int(getattr(e, "xp_reason", 0) or 0) == 4:
            if tgt and (tgt not in last_wisdom_tick or abs(e.tick - last_wisdom_tick[tgt]) > 150):
                last_wisdom_tick[tgt] = e.tick
                _add(e.tick, [t_str, "wisdom_shrine", tgt])
        elif lt == "ITEM" and e.attacker_is_hero and not e.attacker_is_illusion:
            short_item = inf.removeprefix("item_")
            if atk and short_item in _KEY_TACTICAL_ITEMS:
                if short_item in _KEY_EVENT_FIGHT_ITEMS and not _in_any_fight(e.tick):
                    continue
                i_key = (atk, inf)
                if i_key in last_item_tick and abs(e.tick - last_item_tick[i_key]) <= 150:
                    continue
                last_item_tick[i_key] = e.tick
                _add(e.tick, [t_str, "item", atk, inf])

    rows_with_tick.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in rows_with_tick]


@lru_cache(maxsize=1)
def _load_match_constants() -> dict[str, Any]:
    data_path = resolve_data_file("match_constants.json")
    if data_path.exists():
        try:
            return json.loads(data_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


_DOTA_PLUS_XP_LEVELS: tuple[tuple[int, int, str], ...] = (
    (30, 72050, "Grandmaster"),
    (29, 64050, "Master"),
    (28, 59450, "Master"),
    (27, 55050, "Master"),
    (26, 50850, "Master"),
    (25, 46850, "Master"),
    (24, 40050, "Platinum"),
    (23, 36950, "Platinum"),
    (22, 33950, "Platinum"),
    (21, 31050, "Platinum"),
    (20, 28250, "Platinum"),
    (19, 25550, "Platinum"),
    (18, 22950, "Platinum"),
    (17, 20450, "Gold"),
    (16, 18250, "Gold"),
    (15, 16150, "Gold"),
    (14, 14150, "Gold"),
    (13, 12250, "Gold"),
    (12, 10450, "Gold"),
    (11, 8750, "Silver"),
    (10, 7350, "Silver"),
    (9, 6050, "Silver"),
    (8, 4850, "Silver"),
    (7, 3750, "Silver"),
    (6, 2750, "Silver"),
    (5, 1850, "Bronze"),
    (4, 1250, "Bronze"),
    (3, 750, "Bronze"),
    (2, 350, "Bronze"),
    (1, 50, "Bronze"),
)

_RANK_MEDAL_NAMES: dict[int, str] = {
    1: "Herald",
    2: "Guardian",
    3: "Crusader",
    4: "Archon",
    5: "Legend",
    6: "Ancient",
    7: "Divine",
    8: "Immortal",
}

_LANE_FLAG_BITS: tuple[tuple[int, str], ...] = (
    (1, "safe"),
    (2, "mid"),
    (4, "off"),
    (8, "soft_supp"),
    (16, "hard_supp"),
)

_MMR_TYPE_NAMES: dict[int, str] = {
    0: "normal",
    1: "standard",
    2: "party",
    3: "role_queue",
}


def resolve_dota_plus_hero_tier(hero_xp: int | None) -> tuple[str, int, str]:
    """Convert cumulative ``hero_xp`` into ``(tier_name, level, formatted_label)``."""
    xp = int(hero_xp or 0)
    if xp <= 0:
        return ("None", 0, "Lv0")
    for lvl, req_xp, tier in _DOTA_PLUS_XP_LEVELS:
        if xp >= req_xp:
            return (tier, lvl, f"{tier} Lv{lvl}")
    return ("Bronze", 1, "Bronze Lv1")


def _rank_tier_to_step(rank_tier: int | float) -> int | None:
    """Convert ``rank_tier`` (e.g. ``31``) to linear medal step ``0..35``."""
    rt = int(round(rank_tier))
    if rt <= 0:
        return None
    tier = rt // 10
    if tier >= 8:
        return 35
    if tier not in _RANK_MEDAL_NAMES:
        return None
    stars = max(1, min(5, rt % 10 or 1))
    return (tier - 1) * 5 + (stars - 1)


def _step_to_rank_tier(step: float) -> int:
    s = max(0, min(35, int(round(step))))
    if s >= 35:
        return 80
    return ((s // 5) + 1) * 10 + ((s % 5) + 1)


def format_rank_tier(
    rank_tier: int | float | None, leaderboard_rank: int | None = None
) -> str | None:
    """Decode Valve/OpenDota ``rank_tier`` (e.g. ``42``) into rank medal string."""
    if not isinstance(rank_tier, (int, float)) or rank_tier <= 0:
        return None
    rt = int(round(rank_tier))
    tier = rt // 10
    if tier == 8:
        if isinstance(leaderboard_rank, int) and leaderboard_rank > 0:
            return f"Immortal #{leaderboard_rank}"
        return "Immortal"
    medal = _RANK_MEDAL_NAMES.get(tier)
    if not medal:
        return None
    stars = max(1, min(5, rt % 10 or 1))
    return f"{medal} {stars}"


def decode_lane_selection_flags(flags: int | None) -> str | None:
    """Decode ``ELaneSelectionFlags`` bitmask into role names."""
    if not isinstance(flags, int) or flags <= 0:
        return None
    roles = [name for bit, name in _LANE_FLAG_BITS if flags & bit]
    return "+".join(roles) if roles else None


def _proto_to_dict(obj: Any) -> dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    try:
        from google.protobuf.json_format import MessageToDict

        return MessageToDict(obj, preserving_proto_field_name=True)
    except Exception:
        return {}


def build_match_and_player_profiles(
    match: ParsedMatch,
    match_details: Any = None,
    match_metadata: Any = None,
    opendota_match: dict[str, Any] | None = None,
    player_resource_info: dict[int, dict[str, Any]] | None = None,
    opendota_player_ranks: dict[int, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """Build compact match context (lobby, region, avg rank, MVP) and per-player profiles."""
    consts = _load_match_constants()
    lobby_map = consts.get("lobby_names") or {}
    cluster_map = consts.get("cluster_region") or {}
    facets_map = consts.get("hero_facets") or {}

    md = _proto_to_dict(match_details)
    mm_wrap = _proto_to_dict(match_metadata)
    mm = mm_wrap.get("metadata") if isinstance(mm_wrap.get("metadata"), dict) else mm_wrap
    od = opendota_match if isinstance(opendota_match, dict) else {}
    pr_by_pid = player_resource_info if isinstance(player_resource_info, dict) else {}
    od_prof_by_pid = opendota_player_ranks if isinstance(opendota_player_ranks, dict) else {}

    md_by_pid: dict[int, dict[str, Any]] = {}
    for row in md.get("players") or []:
        if isinstance(row, dict):
            pid = _player_index_from_slot(row.get("player_slot"))
            if pid is not None:
                md_by_pid[pid] = row

    mm_by_pid: dict[int, dict[str, Any]] = {}
    for team in mm.get("teams") or []:
        if not isinstance(team, dict):
            continue
        for row in team.get("players") or []:
            if isinstance(row, dict):
                pid = _player_index_from_slot(row.get("player_slot"))
                if pid is not None:
                    mm_by_pid[pid] = row

    od_by_pid: dict[int, dict[str, Any]] = {}
    for row in od.get("players") or []:
        if isinstance(row, dict):
            pid = _player_index_from_slot(row.get("player_slot"))
            if pid is not None:
                od_by_pid[pid] = row

    # Group party IDs per team (note: party_id "0" IS a valid first matchmaking party!)
    lobby_raw = md.get("lobby_type") if md.get("lobby_type") is not None else od.get("lobby_type")
    team_by_pid = {p.player_id: p.team for p in match.players}
    raw_party_keys: dict[int, tuple[int, str]] = {}
    team_party_counts: dict[tuple[int, str], int] = {}
    global_party_counts: dict[str, int] = {}

    for pid in range(10):
        party_val = md_by_pid.get(pid, {}).get("party_id")
        if party_val is None:
            party_val = od_by_pid.get(pid, {}).get("party_id")
        if party_val is not None and str(party_val) not in ("", "None"):
            s_party = str(party_val)
            tm = team_by_pid.get(pid, 2 if pid < 5 else 3)
            key = (tm, s_party)
            raw_party_keys[pid] = key
            team_party_counts[key] = team_party_counts.get(key, 0) + 1
            global_party_counts[s_party] = global_party_counts.get(s_party, 0) + 1

    # Guard against practice/custom lobbies where everyone has unassigned party_id="0"
    is_practice_all_zero = lobby_raw == 1 and len(global_party_counts) == 1 and next(iter(global_party_counts.values()), 0) > 5
    multi_party_labels: dict[tuple[int, str], str] = {}
    next_party_idx = 1
    if not is_practice_all_zero:
        for pid in range(10):
            key = raw_party_keys.get(pid)
            if (
                key
                and 2 <= team_party_counts.get(key, 0) <= 5
                and global_party_counts.get(key[1], 0) <= 5
                and key not in multi_party_labels
            ):
                size = team_party_counts[key]
                multi_party_labels[key] = f"party_{next_party_idx} ({size})"
                next_party_idx += 1

    id_to_hero = {p.player_id: p.hero_name for p in match.players if p.hero_name}
    per_player: dict[int, dict[str, Any]] = {}
    rad_levels: list[int] = []
    dire_levels: list[int] = []
    known_rank_tiers: list[int] = []

    for mp in match.players:
        pid = mp.player_id
        md_p = md_by_pid.get(pid, {})
        mm_p = mm_by_pid.get(pid, {})
        od_p = od_by_pid.get(pid, {})
        pr_p = pr_by_pid.get(pid, {})
        prof: dict[str, Any] = {}

        # Rank medal: .dem CDOTA_PlayerResource -> OpenDota match -> OpenDota player profile
        od_prof_p = od_prof_by_pid.get(pid, {})
        rt = pr_p.get("rank_tier")
        lb = pr_p.get("leaderboard_rank")
        if not isinstance(rt, (int, float)) or rt <= 0:
            rt = od_p.get("rank_tier")
            lb = od_p.get("leaderboard_rank")
        if not isinstance(rt, (int, float)) or rt <= 0:
            rt = od_prof_p.get("rank_tier")
            lb = od_prof_p.get("leaderboard_rank")
        if isinstance(rt, (int, float)) and rt > 0:
            known_rank_tiers.append(int(rt))
            rank_str = format_rank_tier(rt, lb if isinstance(lb, int) else None)
            if rank_str:
                prof["rank"] = rank_str

        # Dota Plus hero tier & XP (offline from .dem metadata / PlayerResource)
        hero_xp = mm_p.get("hero_xp")
        if not isinstance(hero_xp, int):
            hero_xp = pr_p.get("hero_xp")
        if isinstance(hero_xp, int):
            _tier, lvl, tier_label = resolve_dota_plus_hero_tier(hero_xp)
            prof["hero_tier"] = tier_label
            prof["hero_xp"] = hero_xp
            if mp.team == 2:
                rad_levels.append(lvl)
            elif mp.team == 3:
                dire_levels.append(lvl)
        if md_p.get("active_plus_subscription") is True or pr_p.get("is_plus") is True:
            prof["dota_plus"] = True

        # Party & pick order & queued role
        pkey = raw_party_keys.get(pid)
        if pkey and pkey in multi_party_labels:
            prof["party"] = multi_party_labels[pkey]
        elif raw_party_keys or md_by_pid or od_by_pid:
            prof["party"] = "solo"

        pick_order = md_p.get("hero_pick_order")
        if isinstance(pick_order, int) and pick_order > 0:
            prof["pick_order"] = pick_order
        if md_p.get("hero_was_randomed"):
            prof["randomed"] = True

        queued_role = decode_lane_selection_flags(mm_p.get("lane_selection_flags"))
        if queued_role:
            prof["queued_role"] = queued_role

        facet_idx = md_p.get("selected_facet")
        if not isinstance(facet_idx, int) or facet_idx <= 0:
            facet_idx = od_p.get("hero_variant")
        if isinstance(facet_idx, int) and facet_idx > 0:
            hero_id = md_p.get("hero_id") or getattr(mp, "hero_id", None)
            f_list = facets_map.get(str(hero_id)) if hero_id else None
            if isinstance(f_list, list) and 1 <= facet_idx <= len(f_list):
                prof["facet"] = f_list[facet_idx - 1]
            else:
                prof["facet"] = f"facet_{facet_idx}"

        if isinstance(mm_p.get("win_streak"), int) and mm_p["win_streak"] > 0:
            prof["win_streak"] = mm_p["win_streak"]
        if isinstance(mm_p.get("best_win_streak"), int) and mm_p["best_win_streak"] > 0:
            prof["best_win_streak"] = mm_p["best_win_streak"]

        if mm_p.get("avg_stats_calibrated"):
            prof["hero_avg"] = {
                "k": mm_p.get("avg_kills_x16", 0),
                "d": mm_p.get("avg_deaths_x16", 0),
                "a": mm_p.get("avg_assists_x16", 0),
                "gpm": mm_p.get("avg_gpm_x16", 0),
                "xpm": mm_p.get("avg_xpm_x16", 0),
            }

        scores = {}
        for sk_src, sk_dst in (
            ("fight_score", "fight"),
            ("farm_score", "farm"),
            ("support_score", "support"),
            ("push_score", "push"),
        ):
            sv = mm_p.get(sk_src)
            if isinstance(sv, (int, float)) and sv > 0:
                scores[sk_dst] = round(sv, 2) if sk_dst == "fight" else int(round(sv))
        if scores:
            prof["scores"] = scores

        ws = mm_p.get("wisdom_shrines_taken")
        if isinstance(ws, int) and ws > 0:
            prof["wisdom_shrines"] = ws

        if prof:
            per_player[pid] = prof

    # Match-level context
    match_profile: dict[str, Any] = {}
    lobby_id = md.get("lobby_type") if md.get("lobby_type") is not None else od.get("lobby_type")
    if isinstance(lobby_id, int):
        match_profile["lobby"] = lobby_map.get(str(lobby_id), str(lobby_id))

    cluster_id = md.get("cluster") if md.get("cluster") is not None else od.get("cluster")
    if isinstance(cluster_id, int):
        reg = cluster_map.get(str(cluster_id))
        match_profile["region"] = reg if reg else f"cluster_{cluster_id}"

    mmr_types = {p.get("mmr_type") for p in md_by_pid.values() if isinstance(p.get("mmr_type"), int)}
    if mmr_types:
        mt = next(iter(mmr_types))
        match_profile["mmr_type"] = _MMR_TYPE_NAMES.get(mt, str(mt))

    avg_rt = od.get("average_rank")
    if (not isinstance(avg_rt, (int, float)) or avg_rt <= 0) and known_rank_tiers:
        steps = [s for s in (_rank_tier_to_step(rt) for rt in known_rank_tiers) if s is not None]
        if steps:
            avg_rt = _step_to_rank_tier(sum(steps) / len(steps))
    if isinstance(avg_rt, (int, float)) and avg_rt > 0:
        avg_str = format_rank_tier(avg_rt)
        if avg_str:
            match_profile["avg_rank"] = avg_str

    if rad_levels or dire_levels:
        match_profile["hero_tiers_avg_lvl"] = {
            "radiant": round(sum(rad_levels) / len(rad_levels), 1) if rad_levels else 0.0,
            "dire": round(sum(dire_levels) / len(dire_levels), 1) if dire_levels else 0.0,
        }

    # Summarize team party composition (e.g. "4 + 1 solo" vs "5")
    if multi_party_labels or md_by_pid or od_by_pid:
        def _team_stack_desc(team_id: int) -> str:
            t_pids = [mp.player_id for mp in match.players if mp.team == team_id]
            seen_groups: dict[tuple[int, str], int] = {}
            solos = 0
            for tpid in t_pids:
                k = raw_party_keys.get(tpid)
                if k and k in multi_party_labels:
                    seen_groups[k] = team_party_counts.get(k, 0)
                else:
                    solos += 1
            parts = [str(sz) for sz in sorted(seen_groups.values(), reverse=True)]
            if solos:
                parts.append(f"{solos} solo")
            return " + ".join(parts) if parts else "solo"

        match_profile["parties"] = {
            "radiant": _team_stack_desc(2),
            "dire": _team_stack_desc(3),
        }

    mm_stats = mm.get("matchmaking_stats") or {}
    if isinstance(mm_stats, dict) and mm_stats:
        bv = str(mm_stats.get("behavior_score_variance") or "")
        if bv:
            match_profile["behavior_variance"] = bv.removeprefix("k_EMatchBehaviorScoreVariance_").lower()
        avg_q = mm_stats.get("average_queue_time")
        max_q = mm_stats.get("maximum_queue_time")
        if avg_q or max_q:
            match_profile["queue_time_s"] = {"avg": avg_q, "max": max_q}

    mvps = (mm.get("mvp_data") or {}).get("mvps") or []
    if isinstance(mvps, list) and mvps and isinstance(mvps[0], dict):
        top_mvp = mvps[0]
        m_pid = _player_index_from_slot(top_mvp.get("player_slot"))
        if m_pid is not None:
            accs = []
            for ac in (top_mvp.get("accolades") or [])[:3]:
                if isinstance(ac, dict):
                    at = str(ac.get("type") or "").removeprefix("kKillEaterEventType_").removeprefix("Custom_")
                    if at:
                        accs.append({"type": at, "val": ac.get("detail_value")})
            match_profile["mvp"] = {
                "hero": id_to_hero.get(m_pid, f"player_{m_pid}"),
                **({"accolades": accs} if accs else {}),
            }

    return match_profile, per_player
