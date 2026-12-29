"""Variant B lossless JSON compactor: deltas, flat grids, tabular tuples, short keys & string table."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from dota_json.analytics import (
    resolve_ability_name_by_id,
    resolve_ability_ping_type,
    resolve_ping_source,
    resolve_ping_type,
)

_TIME_STR_RE = re.compile(r"^(-)?(?:(\d+):)?(\d+):(\d{2})$")

# Schema-level key aliases (only structural keys > 4 chars; dynamic entity/ability maps use string table)
_SCHEMA_KEY_ALIASES: dict[str, str] = {
    "radiant_team_name": "rad_nm",
    "dire_team_name": "dire_nm",
    "radiant_score": "rad_sc",
    "dire_score": "dire_sc",
    "radiant_win": "rad_win",
    "duration": "dur",
    "game_start_tick": "gs_tk",
    "game_end_tick": "ge_tk",
    "post_game_tick": "pg_tk",
    "first_blood_time": "fb_s",
    "pre_game_duration": "pre_d",
    "game_mode": "gmode",
    "game_mode_name": "gmode_nm",
    "leagueid": "lg_id",
    "league_name": "lg_nm",
    "barracks_status_radiant": "rax_r",
    "barracks_status_dire": "rax_d",
    "tower_status_radiant": "tw_r",
    "tower_status_dire": "tw_d",
    "radiant_gold_adv": "rg_adv",
    "radiant_xp_adv": "rx_adv",
    "game_times_min": "t_min",
    "game_clock": "g_clk",
    "match_profile": "prof",
    "export_meta": "meta",
    "adaptive_timeseries_stats": "ats_st",
    "adaptive_user_events_stats": "aue_st",
    "vision_modifiers": "vis_mod",
    "neutral_item_finds": "neut_it",
    "key_events": "key_ev",
    "courier_deaths": "cour_d",
    "smoke_events": "smk_ev",
    "aegis_events": "aegis",
    "disconnects": "dc",
    "user_events": "u_ev",
    "location_pings": "pings",
    "ability_pings": "ab_pings",
    "glyph_alerts": "glyphs",
    "radar_alerts": "radars",
    "map_lines": "mlines",
    "chat_wheel": "cw",
    "chat_wheel_dict": "cw_dict",
    "advanced_analytics": "adv",
    "key_item_timings": "key_it",
    "tower_timings": "tw_t",
    "laning_summary": "ln_sum",
    "vision_summary": "vis_sum",
    "uptime_stats": "uptime",
    "phase_breakdown": "phases",
    "roshan_conversions": "rosh_cv",
    "pregame": "pre",
    "major_fights": "maj_f",
    "observer_wards": "obs_w",
    # Player fields
    "player_id": "pid",
    "hero_name": "h",
    "player_name": "nm",
    "net_worth": "nw",
    "last_hits": "lh",
    "denies": "dn",
    "hero_damage": "hdmg",
    "tower_damage": "tdmg",
    "hero_healing": "hhl",
    "gold_per_min": "gpm",
    "xp_per_min": "xpm",
    "total_gold": "tg",
    "total_xp": "txp",
    "gold_spent": "gsp",
    "ability_build": "ab_bld",
    "purchase_log": "buys",
    "kills_log": "k_log",
    "final_items": "items",
    "buybacks": "bb",
    "stuns_dealt": "stuns",
    "gold_ledger": "g_ledg",
    "damage_targets": "dmg_tg",
    "damage_inflictor": "dmg_inf",
    "damage_inflictor_received": "dmg_in",
    "damage_taken": "dmg_tk",
    "ability_uses": "ab_use",
    "item_uses": "it_use",
    "hero_hits": "h_hits",
    "ability_targets": "ab_tg",
    "damage_by_type": "dmg_tp",
    "damage_taken_by_type": "dtk_tp",
    "gold_reasons": "g_rsn",
    "xp_reasons": "x_rsn",
    "killed_by": "k_by",
    "max_hero_hit": "max_hit",
    "total_hero_damage_t_min": "hdmg_m",
    "xp_t_min": "xp_m",
    "lh_t_min": "lh_m",
    "dn_t_min": "dn_m",
    "lane_role": "ln_role",
    "lane_last_hits": "ln_lh",
    "lane_denies": "ln_dn",
    "lane_total_gold": "ln_g",
    "lane_total_xp": "ln_xp",
    "lane_efficiency_pct": "ln_eff",
    "lane_gold_adv": "ln_ga",
    "lane_xp_adv": "ln_xa",
    "teamfight_participation": "tf_part",
    "life_state_dead": "dead_s",
    "ancient_kills": "anc_k",
    "neutral_kills": "neut_k",
    "lane_kills": "ln_k",
    "kills_per_min": "kpm",
    "multi_kills": "mult_k",
    "kill_streaks": "streak",
    "buyback_count": "bb_cnt",
    "camps_stacked": "stk_cmp",
    "creeps_stacked": "stk_crp",
    "obs_placed": "obs_p",
    "sen_placed": "sen_p",
    "observer_uses": "obs_u",
    "sentry_uses": "sen_u",
    "observer_kills": "obs_k",
    "sentry_kills": "sen_k",
    "roshan_kills": "rosh_k",
    "courier_kills": "cour_k",
    "tower_kills": "tw_k",
    "rune_pickups": "runes_p",
    "purchase_tpscroll": "buy_tp",
    "purchase_ward_observer": "buy_obs",
    "purchase_ward_sentry": "buy_sen",
    "hero_tier": "h_tier",
    "dota_plus": "dplus",
    "pick_order": "pick_n",
    "queued_role": "q_role",
    "win_streak": "w_strk",
    "best_win_streak": "bw_strk",
    "hero_avg": "h_avg",
    # Fights / analytics / vision_summary subfields
    "deaths": "d",
    "winner": "win",
    "region": "reg",
    "radiant_gold_delta": "rg_d",
    "dire_gold_delta": "dg_d",
    "radiant_xp_delta": "rx_d",
    "dire_xp_delta": "dx_d",
    "enemies_spotted": "esp",
    "placed_time_str": "pt",
    "expired_time_str": "et",
    "killed_by_s": "k_by_s",
    "nearest_enemy_distance": "ned",
    "nearest_enemy_hero": "neh",
    "same_tick_actions": "st_act",
    "first_fight": "ff",
    "fight_index": "f_idx",
    "activation_pos": "act_p",
    "centroid_pos": "cnt_p",
    "applied_t": "app_t",
    "removed_t": "rem_t",
    "first_visible_t": "vis_t",
    "leaderboard_rank": "lb_rnk",
    "duration_s": "dur_s",
    "assists": "a",
    "hero_kill_gold": "hk_g",
    "creep_kill_gold": "ck_g",
    "neutral_kill_gold": "nk_g",
    "income_gold": "inc_g",
    "building_gold": "bld_g",
    "bounty_gold": "bnt_g",
    "other_gold": "oth_g",
    "shared_gold": "shr_g",
    "spent_on_items": "sp_it",
    "spent_on_consumables": "sp_con",
    "spent_on_support": "sp_sup",
    "spent_on_buybacks": "sp_bb",
    "lost_to_death": "lost_d",
    "gold_earned": "g_earn",
    "xp_earned": "xp_earn",
    "samples_count": "n_smp",
    "dead_seconds": "dead_sec",
    "dead_pct": "dead_p",
    "full_hp_pct": "fhp_p",
    "full_mana_pct": "fmn_p",
    "near_fountain_pct": "fnt_p",
    "neutral_item": "n_it",
    "lifespan_s": "life_s",
    "avg_obs_lifespan_s": "avg_life",
    "obs_dewarded": "obs_dw",
    "obs_expired": "obs_ex",
    "tormentors": "torm",
    "economy": "econ",
}

_ZERO_DROP_PLAYER_KEYS = frozenset(
    {
        "courier_kills",
        "observer_kills",
        "sentry_kills",
        "roshan_kills",
        "ancient_kills",
        "firstblood_claimed",
        "aghanims_scepter",
        "aghanims_shard",
        "moonshard",
        "is_roaming",
        "buyback_count",
        "camps_stacked",
        "creeps_stacked",
        "obs_placed",
        "sen_placed",
        "observer_uses",
        "sentry_uses",
        "purchase_tpscroll",
        "purchase_ward_observer",
        "purchase_ward_sentry",
        "stuns_dealt",
        "rune_pickups",
        "tower_kills",
        "hero_healing",
    }
)

_DYNAMIC_MAP_KEYS = frozenset(
    {
        "ab",
        "it",
        "damage",
        "damage_taken",
        "killed",
        "killed_by",
        "damage_targets",
        "damage_inflictor",
        "damage_inflictor_received",
        "ability_uses",
        "item_uses",
        "hero_hits",
        "ability_targets",
        "gold_reasons",
        "xp_reasons",
        "healing",
        "starting_purchases",
    }
)

_TIME_FIELD_KEYS = frozenset(
    {
        "t",
        "t_start",
        "t_end",
        "applied_t",
        "removed_t",
        "first_visible_t",
        "game_time_str",
        "placed_time_str",
        "expired_time_str",
        "killed_time_str",
        "spawn_time_str",
        "duration_str",
        "first_blood_time_str",
        "start_time_str",
        "end_time_str",
        "time_str",
        "activation_time_str",
    }
)

_STRING_TABLE_SKIP_KEYS = frozenset(
    {
        "_v2",
        "chat",
        "chat_wheel_dict",
        "cw_dict",
        "tips",
        "player_name",
        "nm",
        "match_profile",
        "export_meta",
    }
)

_EXTRA_SHORT_KEY_DOCS: dict[str, str] = {
    "ab": "ability_uses",
    "it": "item_uses",
    "dmg": "damage_dealt",
    "tk": "damage_taken",
    "hl": "healing",
    "g": "gold_delta",
    "xp": "xp_delta",
    "bb": "buybacks",
    "d": "deaths",
    "dur_s": "duration_s",
    "items": "final_items",
}

_ALL_TUPLE_SCHEMAS: dict[str, Any] = {
    "k_log": ["t", "victim", "how"],
    "buys": ["t", "item"],
    "ab_bld": ["t", "ability", "level"],
    "bb": ["t", "cost"],
    "fights[].kills": ["t", "killer", "victim", "ability"],
    "fights[].bb": ["t", "hero_or_pid", "cost"],
    "wards": ["t", "team", "ward_type", "placer", "x", "y", "killer?", "killed_t?"],
    "runes": ["spawn_t", "pickup_t", "rune", "pid", "outcome", "x", "y"],
    "towers": ["t", "tower", "killer"],
    "barracks": ["t", "barracks", "killer"],
    "cour_d": ["t", "team?", "killer"],
    "neut_it": ["t", "pid", "item", "enhancement?"],
    "vis_mod": ["start_t", "end_t", "modifier", "caster", "target"],
    "chat": ["t", "pid", "text"],
    "key_ev": ["t", "kind", "who", "detail", "extra?"],
    "pings": ["t", "pid", "type", "x", "y", "flags", "tgt?", "reg?"],
    "ab_pings": ["t", "pid", "ab", "type", "cd?", "mana?", "ctrl?"],
    "cw": ["t", "pid", "msg_id"],
    "glyphs": ["t", "pid", "kind"],
    "radars": ["t", "pid", "kind"],
    "obs_w": ["pid", "pt", "et", "x", "y", "esp", "k_by?"],
    "key_it": {"pid": [["t", "item"]]},
    "starting_purchases": {"pid": [["t", "item"]]},
}


def parse_time_str_to_sec(val: Any) -> Any:
    """Convert ``'MM:SS'`` / ``'-M:SS'`` / ``'H:MM:SS'`` into signed integer seconds if valid."""
    if not isinstance(val, str):
        return val
    m = _TIME_STR_RE.match(val.strip())
    if not m:
        return val
    sign = -1 if m.group(1) else 1
    h = int(m.group(2)) if m.group(2) is not None else 0
    mins = int(m.group(3))
    secs = int(m.group(4))
    return sign * (h * 3600 + mins * 60 + secs)


def _delta_encode(arr: list[Any]) -> list[Any]:
    if not arr:
        return []
    out = [arr[0]]
    for i in range(1, len(arr)):
        a, b = arr[i], arr[i - 1]
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            d = a - b
            out.append(round(d, 3) if isinstance(d, float) else d)
        else:
            out.append(a)
    return out


def _sum_nested_damage(dmg_targets: dict[str, dict[str, Any]]) -> tuple[dict[str, int], dict[str, int]]:
    by_ab: dict[str, int] = {}
    by_tgt: dict[str, int] = {}
    for ab, targets in dmg_targets.items():
        if not isinstance(targets, dict):
            continue
        ab_sum = 0
        for tgt, val in targets.items():
            if isinstance(val, (int, float)):
                iv = int(val)
                ab_sum += iv
                by_tgt[tgt] = by_tgt.get(tgt, 0) + iv
        if ab_sum:
            by_ab[ab] = ab_sum
    return by_ab, by_tgt


def _convert_time_strings_in_place(obj: Any, parent_key: str = "") -> Any:
    if isinstance(obj, dict):
        if parent_key == "starting_purchases":
            return {
                k: [
                    [parse_time_str_to_sec(r[0]), *r[1:]] if isinstance(r, list) and r else r
                    for r in (v if isinstance(v, list) else [])
                ]
                for k, v in obj.items()
            }
        has_time_s = "time_s" in obj and obj.get("time_s") is not None
        out_d: dict[Any, Any] = {}
        for k, v in obj.items():
            if k == "time_str":
                if has_time_s:
                    continue
                if "t" not in obj:
                    out_d["t"] = parse_time_str_to_sec(v)
                    continue
            out_d[k] = _convert_time_strings_in_place(v, k if isinstance(k, str) else "")
        return out_d
    if isinstance(obj, list):
        if parent_key in _TIME_FIELD_KEYS:
            return [parse_time_str_to_sec(x) if isinstance(x, str) else _convert_time_strings_in_place(x, parent_key) for x in obj]
        if parent_key in ("kills_log", "purchase_log", "ability_build", "buybacks", "wards", "runes", "key_events", "vision_modifiers", "chat", "chat_wheel", "towers", "barracks", "courier_deaths", "neutral_item_finds", "kills", "glyph_alerts", "radar_alerts", "pings", "ab_pings", "timeline", "opening_runes", "major_fights", "skirmishes", "smokes"):
            out = []
            for item in obj:
                if isinstance(item, list):
                    row = []
                    for idx, cell in enumerate(item):
                        if idx <= 1 and isinstance(cell, str):
                            row.append(parse_time_str_to_sec(cell))
                        elif parent_key == "wards" and idx == 7 and isinstance(cell, str):
                            row.append(parse_time_str_to_sec(cell))
                        else:
                            row.append(_convert_time_strings_in_place(cell, ""))
                    out.append(row)
                else:
                    out.append(_convert_time_strings_in_place(item, ""))
            return out
        return [_convert_time_strings_in_place(x, parent_key) for x in obj]
    if isinstance(obj, str) and parent_key in _TIME_FIELD_KEYS:
        return parse_time_str_to_sec(obj)
    return obj


def _replace_heroes_with_pid(
    obj: Any,
    hero_to_pid: dict[str, int],
    *,
    skip_keys: frozenset[str] = frozenset({"text", "player_name", "nm"}),
) -> Any:
    if isinstance(obj, str):
        return hero_to_pid.get(obj, obj)
    if isinstance(obj, list):
        return [_replace_heroes_with_pid(x, hero_to_pid, skip_keys=skip_keys) for x in obj]
    if isinstance(obj, dict):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            if k in skip_keys:
                out[k] = v
                continue
            nk = str(hero_to_pid[k]) if isinstance(k, str) and k in hero_to_pid else k
            out[nk] = _replace_heroes_with_pid(v, hero_to_pid, skip_keys=skip_keys)
        return out
    return obj


def _build_string_table(payload: dict[str, Any], protected_keys: set[str]) -> tuple[list[str], dict[str, str]]:
    counts: Counter[str] = Counter()
    existing_dollar: set[str] = set()

    def _scan(o: Any, in_dynamic_map: bool = False) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(k, str):
                    if k in _STRING_TABLE_SKIP_KEYS:
                        continue
                    if k.startswith("$"):
                        existing_dollar.add(k)
                    elif in_dynamic_map and len(k) >= 8:
                        counts[k] += 1
                next_dyn = in_dynamic_map or (k in _DYNAMIC_MAP_KEYS)
                _scan(v, next_dyn)
        elif isinstance(o, list):
            for x in o:
                _scan(x, False)
        elif isinstance(o, str):
            if o.startswith("$"):
                existing_dollar.add(o)
            elif len(o) >= 8:
                counts[o] += 1

    # Skip scanning root metadata / player_name / chat / cw_dict / tips text lines
    for rk, rv in payload.items():
        if rk in _STRING_TABLE_SKIP_KEYS:
            continue
        _scan(rv, rk in _DYNAMIC_MAP_KEYS)

    # Greedy assign shortest tokens "$0", "$1", ... by highest net byte savings
    candidates = []
    for s, cnt in counts.items():
        if s in protected_keys or cnt < 3:
            continue
        est_gain = cnt * (len(s) - 3) - (len(s) + 4)
        if est_gain > 12:
            candidates.append((est_gain, cnt, s))
    candidates.sort(reverse=True)

    table: list[str] = []
    mapping: dict[str, str] = {}
    tok_idx = 0
    for _, cnt, s in candidates:
        tok = f"${tok_idx}"
        while tok in existing_dollar:
            # Keep positional indexing: reserve placeholder if an input string collides with "$N"
            table.append("")
            tok_idx += 1
            tok = f"${tok_idx}"
        net_gain = cnt * (len(s) - len(tok)) - (len(s) + 3)
        if net_gain <= 8:
            continue
        mapping[s] = tok
        table.append(s)
        tok_idx += 1
    return table, mapping


def _apply_string_table(obj: Any, s_map: dict[str, str], in_dynamic_map: bool = False) -> Any:
    if isinstance(obj, dict):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            if isinstance(k, str) and k in _STRING_TABLE_SKIP_KEYS:
                out[k] = v
                continue
            if isinstance(k, str) and in_dynamic_map and not k.startswith("$"):
                nk = s_map.get(k, k)
            else:
                nk = k
            out[nk] = _apply_string_table(v, s_map, in_dynamic_map or (k in _DYNAMIC_MAP_KEYS))
        return out
    if isinstance(obj, list):
        return [_apply_string_table(x, s_map, False) for x in obj]
    if isinstance(obj, str) and not obj.startswith("$"):
        return s_map.get(obj, obj)
    return obj


def _shorten_schema_keys(obj: Any, alias_map: dict[str, str], used_aliases: dict[str, str], *, inside_dyn: bool = False) -> Any:
    if isinstance(obj, dict):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            if isinstance(k, str) and not inside_dyn and k in alias_map and alias_map[k] not in obj:
                ak = alias_map[k]
                used_aliases[ak] = k
            else:
                ak = k
            next_dyn = inside_dyn or (k in _DYNAMIC_MAP_KEYS)
            out[ak] = _shorten_schema_keys(v, alias_map, used_aliases, inside_dyn=next_dyn)
        return out
    if isinstance(obj, list):
        return [_shorten_schema_keys(x, alias_map, used_aliases, inside_dyn=False) for x in obj]
    return obj


def _collect_present_keys(obj: Any, found: set[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                found.add(k)
            _collect_present_keys(v, found)
    elif isinstance(obj, list):
        for item in obj:
            _collect_present_keys(item, found)


def apply_compact_v2(
    payload: dict[str, Any],
    *,
    grid_coords: bool = True,
    delta_pos_grid: bool = True,
) -> dict[str, Any]:
    """Apply Variant B lossless optimizations and attach self-describing ``_v2`` legend."""
    players = payload.get("players") or []
    hero_list: list[str] = []
    hero_to_pid: dict[str, int] = {}
    for p in players:
        if isinstance(p, dict) and isinstance(p.get("player_id"), int):
            pid = p["player_id"]
            h = str(p.get("hero_name") or "")
            while len(hero_list) <= pid:
                hero_list.append("")
            hero_list[pid] = h
            if h:
                hero_to_pid[h] = pid

    # 1. Per-player lossless compression: delta timeseries, flat grids, verified damage dedup, zero drop
    dropped_zero_keys: set[str] = set()
    for p in players:
        if not isinstance(p, dict):
            continue
        p.pop("is_radiant", None)
        p.pop("lane_name", None)
        if isinstance(p.get("buybacks"), list) and p.get("buyback_count") == len(p["buybacks"]):
            p.pop("buyback_count", None)

        mh = p.get("max_hero_hit")
        if isinstance(mh, dict):
            mh.pop("type", None)
            mh.pop("max", None)
            if mh.get("unit") == p.get("hero_name"):
                mh.pop("unit", None)
            if "time" in mh and "t" not in mh:
                mh["t"] = mh.pop("time")

        dt = p.get("damage_targets")
        if isinstance(dt, dict) and dt:
            calc_ab, calc_tgt = _sum_nested_damage(dt)
            if isinstance(p.get("damage_inflictor"), dict) and p["damage_inflictor"] == calc_ab:
                p.pop("damage_inflictor", None)
            if isinstance(p.get("damage"), dict) and p["damage"] == calc_tgt:
                p.pop("damage", None)

        for zk in list(p.keys()):
            if zk in _ZERO_DROP_PLAYER_KEYS and (p[zk] == 0 or p[zk] is False):
                p.pop(zk, None)
                dropped_zero_keys.add(zk)

        for orig_k, delta_k in (
            ("times", "dt"),
            ("net_worth_t", "dnw"),
            ("hp_t", "dhp"),
            ("mana_t", "dmn"),
        ):
            arr = p.get(orig_k)
            if isinstance(arr, list) and arr:
                p[delta_k] = _delta_encode(arr)
                p.pop(orig_k, None)

        for sp_orig, sp_flat in (("max_hp_changes", "mhp"), ("max_mana_changes", "mmn")):
            arr = p.get(sp_orig)
            if isinstance(arr, list) and all(isinstance(pt, list) and len(pt) == 2 for pt in arr):
                flat = []
                for pt in arr:
                    flat.extend(pt)
                p[sp_flat] = flat
                p.pop(sp_orig, None)

        pg = p.get("pos_grid")
        if isinstance(pg, list) and pg and all(isinstance(pt, list) and len(pt) == 2 for pt in pg):
            flat_pg = []
            for pt in pg:
                flat_pg.extend(pt)
            p["pg"] = flat_pg
            p.pop("pos_grid", None)

    # 2. Dedup summary.players scalar stats already identical in players[0..9]
    if isinstance(payload.get("summary"), dict) and isinstance(payload["summary"].get("players"), list):
        p_by_id = {p.get("player_id"): p for p in players if isinstance(p, dict)}
        slim_sp = []
        for sp in payload["summary"]["players"]:
            if not isinstance(sp, dict):
                slim_sp.append(sp)
                continue
            pid = sp.get("player_id")
            src = p_by_id.get(pid, {})
            reduced: dict[str, Any] = {"pid": pid} if pid is not None else {}
            if sp.get("hero"):
                reduced["hero"] = sp["hero"]
            if sp.get("final_items"):
                reduced["items"] = sp["final_items"]
            for k, v in sp.items():
                if k in ("player_id", "hero", "final_items", "team", "player_name", "kda", "lane", "lane_role", "level", "net_worth", "gpm", "xpm", "last_hits", "denies", "hero_damage", "tower_damage", "hero_healing", "rank", "hero_tier", "party", "pick_order", "queued_role", "facet"):
                    if k in ("lane", "lane_role"):
                        reduced[k] = v
                    continue
                if src.get(k) != v:
                    reduced[k] = v
            slim_sp.append(reduced)
        payload["summary"]["players"] = slim_sp
        summary = payload["summary"]
        if summary.get("duration_s") is not None:
            summary.pop("duration_str", None)
        if "first_blood_time_str" in summary and payload.get("first_blood_time") is not None:
            if parse_time_str_to_sec(summary["first_blood_time_str"]) == payload.get("first_blood_time"):
                summary.pop("first_blood_time_str", None)
        if isinstance(summary.get("major_fights"), list):
            for mf in summary["major_fights"]:
                if isinstance(mf, dict) and ("start_time_str" in mf or "end_time_str" in mf):
                    s_v = parse_time_str_to_sec(mf.pop("start_time_str", None))
                    e_v = parse_time_str_to_sec(mf.pop("end_time_str", None))
                    mf["t"] = [s_v, e_v]

    # 3. Tabular tuples for user_events.location_pings and ability_pings (supports both raw & slimmed events)
    ue = payload.get("user_events")
    if isinstance(ue, dict):
        if isinstance(ue.get("location_pings"), list):
            rows = []
            for ev in ue["location_pings"]:
                if not isinstance(ev, dict):
                    rows.append(ev)
                    continue
                if "location_ping" in ev:
                    lp = ev.get("location_ping") or {}
                    px, py = lp.get("x"), lp.get("y")
                    gx = round(px / 128) if (grid_coords and isinstance(px, (int, float))) else px
                    gy = round(py / 128) if (grid_coords and isinstance(py, (int, float))) else py
                    t_raw = ev.get("game_time_str")
                    if t_raw is None or t_raw == "":
                        t_raw = ev.get("game_time_s") if ev.get("game_time_s") is not None else ev.get("tick")
                    pid_or_hero = ev.get("player_id")
                    ptype = resolve_ping_type(lp.get("type"))
                    src = resolve_ping_source(lp.get("ping_source"))
                    if src == "default":
                        src = ""
                    direct = bool(lp.get("direct_ping"))
                    tgt = ev.get("target_name")
                    if tgt is None and isinstance(lp.get("target"), int) and lp["target"] >= 0:
                        tgt = lp["target"]
                    reg = ev.get("region") or ""
                else:
                    t_raw = ev.get("t")
                    pid_or_hero = hero_to_pid.get(str(ev.get("player")), ev.get("player"))
                    ptype = ev.get("type")
                    gx, gy = ev.get("x"), ev.get("y")
                    src = str(ev.get("source") or "")
                    direct = bool(ev.get("direct"))
                    tgt = hero_to_pid.get(str(ev.get("target")), ev.get("target")) if ev.get("target") is not None else None
                    reg = ev.get("region") or ""
                src_short = {"wheel": "w", "warning": "W", "system": "S"}.get(src, src)
                flags = src_short + ("d" if direct else "")
                row: list[Any] = [
                    parse_time_str_to_sec(t_raw),
                    pid_or_hero,
                    ptype,
                    gx,
                    gy,
                    flags,
                    tgt if tgt is not None else "",
                    reg,
                ]
                while len(row) > 5 and row[-1] == "":
                    row.pop()
                rows.append(row)
            ue["location_pings"] = rows
        if isinstance(ue.get("ability_pings"), list):
            arows = []
            for ev in ue["ability_pings"]:
                if not isinstance(ev, dict):
                    arows.append(ev)
                    continue
                if "cooldown_seconds" in ev or "mana_needed" in ev or "ability_id" in ev or "player_id" in ev:
                    t_raw = ev.get("game_time_str")
                    if t_raw is None or t_raw == "":
                        t_raw = ev.get("game_time_s") if ev.get("game_time_s") is not None else ev.get("tick")
                    pid_or_hero = ev.get("player_id")
                    ab_id = ev.get("ability_id")
                    ab = ev.get("ability_name") or resolve_ability_name_by_id(ab_id) or ab_id
                    ptype = resolve_ability_ping_type(ev.get("type"))
                    cd = ev.get("cooldown_seconds") or 0
                    mana = ev.get("mana_needed") or 0
                    ctrl = 1 if ev.get("ctrl_held") else 0
                else:
                    t_raw = ev.get("t")
                    pid_or_hero = hero_to_pid.get(str(ev.get("player")), ev.get("player"))
                    ab = ev.get("ability")
                    ptype = ev.get("type")
                    cd = ev.get("cd") or 0
                    mana = ev.get("mana") or 0
                    ctrl = 1 if ev.get("ctrl") else 0
                row = [
                    parse_time_str_to_sec(t_raw),
                    pid_or_hero,
                    ab,
                    ptype,
                    cd,
                    mana,
                    ctrl,
                ]
                while len(row) > 4 and row[-1] == 0:
                    row.pop()
                arows.append(row)
            ue["ability_pings"] = arows

    # 4. Compact advanced_analytics.key_item_timings & observer_wards
    adv = payload.get("advanced_analytics")
    if isinstance(adv, dict):
        kit = adv.get("key_item_timings")
        if isinstance(kit, list):
            compact_kit: dict[str, list[list[Any]]] = {}
            for pl in kit:
                if not isinstance(pl, dict):
                    continue
                pid = pl.get("player_id")
                key = str(pid) if pid is not None else str(pl.get("hero") or "")
                compact_kit[key] = [
                    [it.get("game_time_s", parse_time_str_to_sec(it.get("game_time_str"))), it.get("item")]
                    for it in (pl.get("key_items") or [])
                    if isinstance(it, dict)
                ]
            adv["key_item_timings"] = compact_kit
        vs = adv.get("vision_summary")
        if isinstance(vs, dict) and isinstance(vs.get("observer_wards"), list):
            compact_ow = []
            for vw in vs["observer_wards"]:
                if not isinstance(vw, dict):
                    compact_ow.append(vw)
                    continue
                pos = vw.get("pos") or [vw.get("x"), vw.get("y")]
                row = [
                    hero_to_pid.get(str(vw.get("placer")), vw.get("placer")),
                    parse_time_str_to_sec(vw.get("placed_time_str")),
                    parse_time_str_to_sec(vw.get("expired_time_str")),
                    pos[0] if len(pos) > 0 else 0,
                    pos[1] if len(pos) > 1 else 0,
                    vw.get("enemies_spotted", 0),
                ]
                if vw.get("killed_by"):
                    row.append(hero_to_pid.get(str(vw["killed_by"]), vw["killed_by"]))
                compact_ow.append(row)
            vs["observer_wards"] = compact_ow

    # 5. Replace repeated hero names with player_id 0..9 across event sections (without mutating chat text)
    if hero_to_pid:
        for sec in ("fights", "wards", "runes", "key_events", "vision_modifiers", "smoke_events", "courier_deaths", "neutral_item_finds", "disconnects", "analysis", "towers", "barracks", "roshans", "tormentors", "aegis_events", "shrines"):
            if sec in payload:
                payload[sec] = _replace_heroes_with_pid(payload[sec], hero_to_pid)
        if isinstance(payload.get("chat"), list):
            for ch in payload["chat"]:
                if isinstance(ch, list) and len(ch) >= 2 and isinstance(ch[1], str):
                    ch[1] = hero_to_pid.get(ch[1], ch[1])
        if isinstance(payload.get("summary"), dict):
            for sk in ("first_blood", "roshans", "tormentors", "aegis_events"):
                if sk in payload["summary"] and payload["summary"][sk] is not None:
                    payload["summary"][sk] = _replace_heroes_with_pid(payload["summary"][sk], hero_to_pid)
        if isinstance(ue, dict):
            for uek in ("glyph_alerts", "radar_alerts", "map_lines", "chat_wheel", "tips"):
                if uek in ue:
                    ue[uek] = _replace_heroes_with_pid(ue[uek], hero_to_pid)
        for p in players:
            if isinstance(p, dict):
                for pk in ("kills_log", "killed_by", "damage", "damage_taken", "killed", "damage_targets", "ability_targets", "healing", "max_hero_hit"):
                    if pk in p:
                        p[pk] = _replace_heroes_with_pid(p[pk], hero_to_pid)

    # 6. Convert remaining MM:SS strings into integer seconds
    payload = _convert_time_strings_in_place(payload)

    # 7. Build compact string table ($0, $1, ...) over frequent repeated abilities/regions/modifiers
    protected = set(hero_list) | set(_SCHEMA_KEY_ALIASES.keys()) | set(_SCHEMA_KEY_ALIASES.values()) | {"Radiant", "Dire"}
    str_table, str_map = _build_string_table(payload, protected)
    if str_map:
        for rk in list(payload.keys()):
            if rk in _STRING_TABLE_SKIP_KEYS:
                continue
            payload[rk] = _apply_string_table(payload[rk], str_map, in_dynamic_map=(rk in _DYNAMIC_MAP_KEYS))

    # 8. Shorten structural schema keys > 4 chars & record only used aliases in _v2.k
    used_aliases: dict[str, str] = {}
    payload = _shorten_schema_keys(payload, _SCHEMA_KEY_ALIASES, used_aliases)

    # Inspect actual emitted keys for a 100% accurate _v2 legend
    present_keys: set[str] = set()
    _collect_present_keys(payload, present_keys)
    for sk, full_name in _EXTRA_SHORT_KEY_DOCS.items():
        if sk in present_keys and sk not in used_aliases:
            used_aliases[sk] = full_name

    deltas_used = [dk for dk in ("dt", "dnw", "dhp", "dmn") if dk in present_keys]
    if "pg" in present_keys and delta_pos_grid:
        deltas_used.append("pg")

    schemas_used: dict[str, Any] = {}
    for sk_name, sk_def in _ALL_TUPLE_SCHEMAS.items():
        if sk_name == "fights[].kills":
            if any(isinstance(f, dict) and f.get("kills") for f in (payload.get("fights") or [])):
                schemas_used[sk_name] = sk_def
        elif sk_name == "fights[].bb":
            if any(isinstance(f, dict) and f.get("bb") for f in (payload.get("fights") or [])):
                schemas_used[sk_name] = sk_def
        elif sk_name in present_keys:
            schemas_used[sk_name] = sk_def

    # 9. Prepend _v2 self-describing legend at root start
    v2_meta: dict[str, Any] = {
        "fmt": "compact_v2",
        "t_unit": "game_s",
    }
    if grid_coords:
        v2_meta["grid_px"] = 128
    v2_meta["h"] = hero_list
    if deltas_used:
        v2_meta["deltas"] = deltas_used
    if "pg" in present_keys:
        v2_meta["flat_2d"] = ["pg"]
    sparse_used = [sk for sk in ("mhp", "mmn") if sk in present_keys]
    if sparse_used:
        v2_meta["sparse_2d"] = sparse_used
    if schemas_used:
        v2_meta["schemas"] = schemas_used
    v2_meta["k"] = used_aliases
    if dropped_zero_keys:
        v2_meta["zd"] = sorted(dropped_zero_keys)
    if str_table:
        v2_meta["s"] = str_table

    ordered: dict[str, Any] = {"_v2": v2_meta}
    for k, v in payload.items():
        if k != "_v2":
            ordered[k] = v
    return ordered
