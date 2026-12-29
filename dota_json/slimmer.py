"""Lossless and slim JSON optimizations inspired by slim_dota_json."""

from __future__ import annotations

from typing import Any

from dota_json.compact_v2 import apply_compact_v2
from dota_json.analytics import (
    resolve_ability_name_by_id,
    resolve_ability_ping_type,
    resolve_ping_source,
    resolve_ping_type,
)

_KEEP_OBJECTIVE_TOKENS = ("tower", "rax", "barracks", "fort", "roshan", "tormentor", "miniboss", "shrine", "banner", "courier", "ward", "observer", "sentry")

_NOISY_COMBAT_LOG_FIELDS = {
    "source",
    "timestamp_s",
    "will_reincarnate",
    "visible_radiant",
    "visible_dire",
    "attacker_is_hero_present",
    "target_is_hero_present",
    "attacker_is_illusion_present",
    "target_is_illusion_present",
    "neutral_camp_type",
    "neutral_camp_team",
    "gold_reason",
    "xp_reason",
}

_ECONOMY_ARRAY_KEYS = (
    "gold_t",
    "total_earned_gold_t",
    "net_worth_t",
    "lh_t",
    "dn_t",
    "xp_t",
    "total_earned_xp_t",
    "max_mana_t",
)

_NON_NW_ECONOMY_KEYS = (
    "gold_t",
    "total_earned_gold_t",
    "xp_t",
    "total_earned_xp_t",
    "lh_t",
    "dn_t",
)

_PLAYER_TECH_KEYS = (
    "steam_id",
    "account_id",
    "hero_id",
    "lane_pos",
    "gold_reasons",
    "xp_reasons",
    "ability_upgrades_arr",
    "purchase",
    "purchase_time",
    "first_purchase_time",
    "damage_by_type",
    "damage_taken_by_type",
)

_PLAYER_BREAKDOWN_KEYS = frozenset(
    {
        "damage_by_type",
        "damage_taken_by_type",
        "gold_reasons",
        "xp_reasons",
    }
)


def strip_dota_prefix(s: str) -> str:
    """Shorten standard Dota 2 NPC/item prefixes without losing identity."""
    if s.startswith("by:"):
        return "by:" + strip_dota_prefix(s[3:])
    if s.startswith("illusion_npc_dota_hero_"):
        return "illu_" + s[len("illusion_npc_dota_hero_") :]
    if s.startswith("npc_dota_hero_"):
        return s[len("npc_dota_hero_") :]
    if s.startswith("npc_dota_goodguys_"):
        return "rad_" + s[len("npc_dota_goodguys_") :]
    if s.startswith("npc_dota_badguys_"):
        return "dire_" + s[len("npc_dota_badguys_") :]
    if s.startswith("npc_dota_"):
        return s[len("npc_dota_") :]
    if s.startswith("item_"):
        return s[len("item_") :]
    return s


def is_important_unit(name: str) -> bool:
    """Return True for heroes, towers, barracks, Roshan, couriers, and wards."""
    low = (name or "").lower()
    return "hero_" in low or any(tok in low for tok in _KEEP_OBJECTIVE_TOKENS)


def sparse_series(arr: list[Any]) -> list[list[Any]]:
    """Encode a time series as ``[[index, value], ...]`` change points."""
    out: list[list[Any]] = []
    prev = object()
    for i, v in enumerate(arr):
        if v != prev:
            out.append([i, v])
            prev = v
    return out


def _pick_time(ev: dict[str, Any], *keys: str) -> Any:
    """Return the first present non-empty time value without dropping 0 / 0.0."""
    for k in keys:
        val = ev.get(k)
        if val is not None and val != "":
            return val
    return None


def _apply_prefix_strip_recursive(obj: Any) -> Any:
    if isinstance(obj, str):
        return strip_dota_prefix(obj)
    if isinstance(obj, list):
        return [_apply_prefix_strip_recursive(x) for x in obj]
    if isinstance(obj, dict):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            # Strip prefixes on unit/item map keys (e.g. damage, ability_uses, final_items),
            # normalize combat_log auto-attack "null" key, and preserve schema field names.
            if k == "null":
                ck = "auto_attack"
            elif isinstance(k, str) and (
                k.startswith(("npc_dota_", "illusion_npc_dota_"))
                or (k.startswith("item_") and k not in ("item_uses", "item_uses_display"))
            ):
                ck = strip_dota_prefix(k)
            else:
                ck = k
            out[ck] = _apply_prefix_strip_recursive(v)
        return out
    return obj


def _slim_fight_entry(
    f: dict[str, Any], id_to_hero: dict[int, str], opts: Any
) -> dict[str, Any]:
    """Slim a single fight dict consistently across ``fights`` and ``analysis.smoke``."""
    active_players = []
    for fp in f.get("players", []):
        if any(
            fp.get(k)
            for k in (
                "deaths",
                "buybacks",
                "damage_dealt",
                "damage_taken",
                "healing",
                "ability_uses",
                "item_uses",
            )
        ):
            if opts.compact_tuples:
                entry: dict[str, Any] = {"h": id_to_hero.get(fp.get("player_id"), fp.get("player_id"))}
                for fld, short in (
                    ("deaths", "d"),
                    ("buybacks", "bb"),
                    ("damage_dealt", "dmg"),
                    ("damage_taken", "tk"),
                    ("healing", "hl"),
                    ("gold_delta", "g"),
                    ("xp_delta", "xp"),
                ):
                    if fp.get(fld):
                        entry[short] = fp[fld]
                if fp.get("ability_uses"):
                    entry["ab"] = fp["ability_uses"]
                if fp.get("item_uses"):
                    entry["it"] = fp["item_uses"]
            else:
                entry = {"hero": id_to_hero.get(fp.get("player_id"), fp.get("player_id"))}
                for fld in ("deaths", "buybacks", "damage_dealt", "damage_taken", "healing", "gold_delta", "xp_delta"):
                    if fp.get(fld):
                        entry[fld] = fp[fld]
                if fp.get("ability_uses"):
                    entry["abilities"] = fp["ability_uses"]
                if fp.get("item_uses"):
                    entry["items"] = fp["item_uses"]
            active_players.append(entry)
    cx, cy = f.get("centroid_x"), f.get("centroid_y")
    pos = None
    if isinstance(cx, (int, float)) and isinstance(cy, (int, float)):
        pos = [round(cx / 128), round(cy / 128)] if opts.grid_coordinates else [round(cx, 1), round(cy, 1)]
    fight_obj: dict[str, Any] = {
        "t": [
            _pick_time(f, "start_time_str", "start_tick"),
            _pick_time(f, "end_time_str", "end_tick"),
        ],
        "deaths": f.get("deaths"),
        "score": f"{f.get('radiant_kills', 0)}-{f.get('dire_kills', 0)}",
        "winner": f.get("winner"),
    }
    if f.get("region"):
        fight_obj["region"] = f["region"]
    if pos is not None:
        fight_obj["pos"] = pos
    if f.get("kills"):
        fight_obj["kills"] = f["kills"]
    if f.get("buybacks"):
        fight_obj["buybacks"] = f["buybacks"]
    fight_obj["players"] = active_players
    return fight_obj


def _slim_combat_entry(entry: dict[str, Any], *, drop_log_type: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in entry.items():
        if k in _NOISY_COMBAT_LOG_FIELDS:
            continue
        if drop_log_type and k == "log_type":
            continue
        if v in (None, "", 0, 0.0, False) and k not in ("tick", "game_time_s", "value"):
            continue
        if k == "value" and v == 0:
            continue
        out[k] = v
    return out


def _group_map_lines_strokes(
    lines: list[dict[str, Any]],
    id_to_hero: dict[int, str],
    *,
    grid_coords: bool,
) -> list[dict[str, Any]]:
    strokes: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for ev in lines:
        ml = ev.get("mapline") or {}
        x = ml.get("x")
        y = ml.get("y")
        if x is None or y is None:
            continue
        pt = [round(x / 128), round(y / 128)] if grid_coords else [round(float(x), 1), round(float(y), 1)]
        pid = ev.get("player_id")
        if ml.get("initial") or cur is None or cur["_pid"] != pid:
            if cur is not None:
                cur.pop("_pid", None)
                strokes.append(cur)
            cur = {
                "_pid": pid,
                "player": id_to_hero.get(pid, pid) if isinstance(pid, int) else pid,
                "t": _pick_time(ev, "game_time_str", "game_time_s", "tick"),
                "points": [pt],
            }
        else:
            if cur["points"][-1] != pt:
                cur["points"].append(pt)
    if cur is not None:
        cur.pop("_pid", None)
        strokes.append(cur)
    return strokes


def apply_slim_optimizations(payload: dict[str, Any], opts: Any) -> dict[str, Any]:
    """Apply all user-selected slim/lossless optimizations to ``payload`` in place."""
    players = payload.get("players") or []
    game_start_tick = int(payload.get("game_start_tick") or 0)
    id_to_hero: dict[int, str] = {
        p["player_id"]: str(p.get("hero_name", ""))
        for p in players
        if isinstance(p, dict) and "player_id" in p
    }

    # Lift shared timeline_s only when all players share the same time grid
    ref_times = players[0].get("times") if players and isinstance(players[0], dict) else None
    all_aligned = (
        isinstance(ref_times, list)
        and all(isinstance(p, dict) and p.get("times") == ref_times for p in players)
    )
    if opts.dedup_shared_data and all_aligned:
        payload["timeline_s"] = [round((t - game_start_tick) / 30) for t in ref_times]

    for p in players:
        if not isinstance(p, dict):
            continue
        hero_name = str(p.get("hero_name", ""))

        if opts.drop_economy_arrays:
            for k in _ECONOMY_ARRAY_KEYS:
                p.pop(k, None)
        elif opts.keep_net_worth_only:
            for k in _NON_NW_ECONOMY_KEYS:
                p.pop(k, None)

        if opts.drop_player_tech_ids:
            keep_bd = getattr(opts, "include_player_breakdowns", False)
            for k in _PLAYER_TECH_KEYS:
                if keep_bd and k in _PLAYER_BREAKDOWN_KEYS:
                    continue
                p.pop(k, None)

        if opts.sparse_max_hp:
            if isinstance(p.get("max_hp_t"), list):
                p["max_hp_changes"] = sparse_series(p.pop("max_hp_t"))
            if isinstance(p.get("max_mana_t"), list):
                p["max_mana_changes"] = sparse_series([round(x) if isinstance(x, (int, float)) else x for x in p.pop("max_mana_t")])
            if isinstance(p.get("mana_t"), list):
                p["mana_t"] = [round(x) if isinstance(x, (int, float)) else x for x in p["mana_t"]]

        if opts.damage_important_only:
            for k in ("damage", "damage_taken", "killed"):
                if isinstance(p.get(k), dict):
                    p[k] = {u: val for u, val in p[k].items() if is_important_unit(u)}

        # kills_log filtering & slimming
        if isinstance(p.get("kills_log"), list):
            kl = p["kills_log"]
            if opts.kills_important_only:
                kl = [e for e in kl if e.get("target_is_hero") or is_important_unit(str(e.get("target_name", "")))]
            if opts.compact_tuples:
                rows = []
                for e in kl:
                    tgt = str(e.get("target_name", ""))
                    inf = str(e.get("inflictor_name", "")) if e.get("inflictor_name") else ""
                    atk = str(e.get("attacker_name", ""))
                    if inf and inf != "null":
                        how = inf
                    elif atk and atk != hero_name:
                        how = f"by:{atk}"
                    else:
                        how = "auto"
                    rows.append([_pick_time(e, "game_time_str", "game_time_s", "tick"), tgt, how])
                p["kills_log"] = rows
            elif opts.slim_event_logs:
                slim_rows = []
                for e in kl:
                    se = _slim_combat_entry(e)
                    if se.get("attacker_name") == se.get("damage_source_name"):
                        se.pop("damage_source_name", None)
                    if se.get("attacker_name") == hero_name:
                        se.pop("attacker_name", None)
                    slim_rows.append(se)
                p["kills_log"] = slim_rows

        # purchase_log filtering & slimming
        if isinstance(p.get("purchase_log"), list):
            plog = p["purchase_log"]
            if opts.skip_consumable_purchases:
                plog = [
                    e
                    for e in plog
                    if str(e.get("value_name") or "").removeprefix("item_")
                    not in ("ward_observer", "ward_sentry", "tpscroll")
                ]
            if opts.compact_tuples:
                p["purchase_log"] = [
                    [_pick_time(e, "game_time_str", "game_time_s", "tick"), e.get("value_name") or e.get("item_display")]
                    for e in plog
                ]
            elif opts.slim_event_logs:
                slim_p = []
                for e in plog:
                    se = _slim_combat_entry(e)
                    se.pop("target_name", None)
                    slim_p.append(se)
                p["purchase_log"] = slim_p

        if opts.slim_event_logs:
            for lk in ("runes_log", "buyback_log"):
                if isinstance(p.get(lk), list):
                    p[lk] = [_slim_combat_entry(e) for e in p[lk]]

        if (opts.slim_gold_ledger or opts.gold_ledger_final_only) and isinstance(p.get("gold_ledger"), dict):
            gl = p["gold_ledger"]
            final_gl = None
            if isinstance(gl.get("final"), dict):
                final_gl = {k: v for k, v in gl["final"].items() if v != 0 or k in ("tick", "game_time_s")}
            if opts.gold_ledger_final_only:
                if final_gl is not None:
                    final_gl.pop("tick", None)
                    final_gl.pop("game_time_s", None)
                    p["gold_ledger"] = final_gl
                else:
                    p.pop("gold_ledger", None)
            else:
                new_gl: dict[str, Any] = {}
                if final_gl is not None:
                    new_gl["final"] = final_gl
                if isinstance(gl.get("per_minute"), list):
                    new_gl["per_minute"] = [
                        {k: v for k, v in row.items() if v != 0 or k in ("tick", "game_time_s")}
                        for row in gl["per_minute"]
                    ]
                p["gold_ledger"] = new_gl

        # Position grid / delta encoding
        p_times = p.get("times")
        same_len_pos = isinstance(p_times, list) and isinstance(p.get("position_log"), list) and len(p_times) == len(p["position_log"])
        if isinstance(p.get("position_log"), list):
            raw_pos = p["position_log"]
            if opts.grid_coordinates:
                if same_len_pos:
                    pts = [[round(r[1] / 128), round(r[2] / 128)] for r in raw_pos if len(r) >= 3]
                else:
                    pts = [
                        [round((r[0] - game_start_tick) / 30), round(r[1] / 128), round(r[2] / 128)]
                        for r in raw_pos
                        if len(r) >= 3
                    ]
                if opts.delta_pos_grid and pts:
                    deltas = [pts[0]]
                    for prev_pt, cur_pt in zip(pts, pts[1:]):
                        if len(cur_pt) == 2:
                            deltas.append([cur_pt[0] - prev_pt[0], cur_pt[1] - prev_pt[1]])
                        else:
                            deltas.append([cur_pt[0] - prev_pt[0], cur_pt[1] - prev_pt[1], cur_pt[2] - prev_pt[2]])
                    pts = deltas
                p.pop("position_log", None)
                p["pos_grid"] = pts
            elif opts.delta_pos_grid and raw_pos:
                pts = [[r[0], round(r[1], 1), round(r[2], 1)] for r in raw_pos if len(r) >= 3]
                if pts:
                    deltas = [pts[0]]
                    for prev_pt, cur_pt in zip(pts, pts[1:]):
                        deltas.append([cur_pt[0] - prev_pt[0], round(cur_pt[1] - prev_pt[1], 1), round(cur_pt[2] - prev_pt[2], 1)])
                    p["position_log"] = deltas

        if opts.compact_tuples:
            if isinstance(p.get("ability_build"), list):
                p["ability_build"] = [
                    [_pick_time(e, "game_time_str", "game_time_s", "tick"), e.get("ability"), e.get("level")]
                    for e in p["ability_build"]
                ]
            if isinstance(p.get("buybacks"), list):
                p["buybacks"] = [[_pick_time(b, "game_time_str", "tick"), b.get("cost")] for b in p["buybacks"]]
            if isinstance(p.get("final_items"), dict):
                fi = p["final_items"]
                if any(str(k).isdigit() for k in fi.keys()):
                    main_items: list[Any] = []
                    backpack_items: list[Any] = []
                    neutral_item: Any = None
                    for k, val in fi.items():
                        if not val:
                            continue
                        ks = str(k)
                        if ks.isdigit():
                            slot_i = int(ks)
                            if 0 <= slot_i <= 5 or slot_i == 15:
                                main_items.append(val)
                            elif 6 <= slot_i <= 8:
                                backpack_items.append(val)
                            elif slot_i == 16:
                                neutral_item = val
                        else:
                            main_items.append(val)
                    p["final_items"] = main_items
                    if backpack_items:
                        p["backpack"] = backpack_items
                    if neutral_item:
                        p["neutral_item"] = neutral_item
                else:
                    p["final_items"] = [val for val in fi.values() if val]

        if opts.dedup_shared_data:
            if all_aligned:
                p.pop("times", None)
            elif isinstance(p.get("times"), list):
                p["times"] = [round((t - game_start_tick) / 30) for t in p["times"]]
            for dup_k in (
                "obs_log",
                "sen_log",
                "obs_left_log",
                "sen_left_log",
                "obs",
                "sen",
                "runes_log",
                "buyback_log",
                "ability_uses_display",
                "item_uses_display",
                "final_items_display",
                "hero_display",
                "lane_role_name",
                "observers_placed",
            ):
                p.pop(dup_k, None)
            if "adaptive_timeseries_stats" in payload:
                p.pop("adaptive_sampling", None)

    # Index raw fights BEFORE slimming so analysis.smoke.first_fight links by fight_index cleanly
    raw_fights = payload.get("fights") if isinstance(payload.get("fights"), list) else []
    fight_idx_by_ticks: dict[tuple[Any, Any], int] = {}
    fight_idx_by_deaths: dict[tuple[Any, Any], int] = {}
    for f_idx, f_obj in enumerate(raw_fights):
        if isinstance(f_obj, dict):
            st, et = f_obj.get("start_tick"), f_obj.get("end_tick")
            if st is not None and et is not None and (st, et) not in fight_idx_by_ticks:
                fight_idx_by_ticks[(st, et)] = f_idx
            fd, ld = f_obj.get("first_death_tick"), f_obj.get("last_death_tick")
            if fd is not None and ld is not None and (fd, ld) not in fight_idx_by_deaths:
                fight_idx_by_deaths[(fd, ld)] = f_idx

    # Fights optimization
    if opts.slim_fights and isinstance(payload.get("fights"), list):
        payload.pop("opendota_teamfights", None)
        payload["fights"] = [_slim_fight_entry(f, id_to_hero, opts) for f in payload["fights"]]
    elif opts.grid_coordinates and isinstance(payload.get("fights"), list):
        for f in payload["fights"]:
            if isinstance(f.get("centroid_x"), (int, float)):
                f["centroid_x"] = round(f["centroid_x"] / 128)
            if isinstance(f.get("centroid_y"), (int, float)):
                f["centroid_y"] = round(f["centroid_y"] / 128)

    # Analysis.smoke cleanup (replaces duplicated first_fight bodies with fight_index refs)
    if (
        opts.slim_fights
        or opts.slim_event_logs
        or opts.grid_coordinates
        or opts.compact_tuples
        or opts.dedup_shared_data
    ) and isinstance((payload.get("analysis") or {}).get("smoke"), list):
        slim_smokes = []
        for sm in payload["analysis"]["smoke"]:
            if not isinstance(sm, dict):
                slim_smokes.append(sm)
                continue
            sm_out = dict(sm)
            if opts.compact_tuples or opts.dedup_shared_data:
                if "activation_time_str" in sm_out:
                    sm_out["t"] = sm_out.pop("activation_time_str")
                    sm_out.pop("activation_tick", None)
                if sm_out.get("team") in (2, 3):
                    sm_out["team"] = "rad" if sm_out["team"] == 2 else "dire"
            if opts.grid_coordinates:
                ax, ay = sm_out.pop("activation_x", None), sm_out.pop("activation_y", None)
                if isinstance(ax, (int, float)) and isinstance(ay, (int, float)):
                    sm_out["activation_pos"] = [round(ax / 128), round(ay / 128)]
                cx, cy = sm_out.pop("member_centroid_x", None), sm_out.pop("member_centroid_y", None)
                if isinstance(cx, (int, float)) and isinstance(cy, (int, float)):
                    sm_out["centroid_pos"] = [round(cx / 128), round(cy / 128)]
            if isinstance(sm_out.get("members"), list):
                new_members = []
                for m in sm_out["members"]:
                    if not isinstance(m, dict):
                        new_members.append(m)
                        continue
                    mo = dict(m)
                    if opts.compact_tuples or opts.dedup_shared_data:
                        mo.pop("player_id", None)
                        mo.pop("nearest_enemy_player_id", None)
                        for tk_k, str_k, out_k in (
                            ("applied_tick", "applied_time_str", "applied_t"),
                            ("removed_tick", "removed_time_str", "removed_t"),
                            ("first_visible_tick", "first_visible_time_str", "first_visible_t"),
                        ):
                            if str_k in mo:
                                mo[out_k] = mo.pop(str_k)
                                mo.pop(tk_k, None)
                    if isinstance(mo.get("nearest_enemy_distance"), (int, float)):
                        mo["nearest_enemy_distance"] = round(mo["nearest_enemy_distance"])
                    if (opts.slim_event_logs or opts.slim_fights) and isinstance(mo.get("same_tick_actions"), list):
                        slim_actions = []
                        for act in mo["same_tick_actions"]:
                            if isinstance(act, dict):
                                sa = _slim_combat_entry(act, drop_log_type=False)
                                if sa.get("attacker_name") and sa.get("attacker_name") == sa.get("damage_source_name"):
                                    sa.pop("damage_source_name", None)
                                sa.pop("tick", None)
                                slim_actions.append(sa)
                        mo["same_tick_actions"] = slim_actions
                    new_members.append(mo)
                sm_out["members"] = new_members
            if isinstance(sm_out.get("first_fight"), dict):
                ff_raw = sm_out["first_fight"]
                matched_idx = fight_idx_by_ticks.get((ff_raw.get("start_tick"), ff_raw.get("end_tick")))
                if matched_idx is None:
                    matched_idx = fight_idx_by_deaths.get(
                        (ff_raw.get("first_death_tick"), ff_raw.get("last_death_tick"))
                    )
                if (opts.slim_fights or opts.dedup_shared_data) and matched_idx is not None:
                    ff_slim = _slim_fight_entry(ff_raw, id_to_hero, opts)
                    ref: dict[str, Any] = {"fight_index": matched_idx}
                    if ff_slim.get("t") is not None:
                        ref["t"] = ff_slim["t"]
                    elif ff_raw.get("start_time_str") is not None:
                        ref["t"] = [ff_raw.get("start_time_str"), ff_raw.get("end_time_str")]
                    for fk in ("score", "winner", "deaths"):
                        if ff_slim.get(fk) is not None:
                            ref[fk] = ff_slim[fk]
                    sm_out["first_fight"] = ref
                elif opts.slim_fights:
                    sm_out["first_fight"] = _slim_fight_entry(ff_raw, id_to_hero, opts)
                elif opts.grid_coordinates:
                    ff = dict(ff_raw)
                    if isinstance(ff.get("centroid_x"), (int, float)):
                        ff["centroid_x"] = round(ff["centroid_x"] / 128)
                    if isinstance(ff.get("centroid_y"), (int, float)):
                        ff["centroid_y"] = round(ff["centroid_y"] / 128)
                    sm_out["first_fight"] = ff
            slim_smokes.append(sm_out)
        payload["analysis"]["smoke"] = slim_smokes

    if opts.grid_coordinates and isinstance(payload.get("analysis"), dict):
        pg = payload["analysis"].get("pregame")
        if isinstance(pg, dict):
            for list_key in ("smokes", "wards", "timeline"):
                items = pg.get(list_key)
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, dict):
                            if isinstance(item.get("x"), (int, float)):
                                item["x"] = round(item["x"] / 128)
                            if isinstance(item.get("y"), (int, float)):
                                item["y"] = round(item["y"] / 128)

    # user_events optimization (handles dict layout properly!)
    if opts.compact_user_events and isinstance(payload.get("user_events"), dict):
        ue = payload["user_events"]
        if isinstance(ue.get("location_pings"), list):
            compact_pings = []
            for ev in ue["location_pings"]:
                lp = ev.get("location_ping") or {}
                px, py = lp.get("x"), lp.get("y")
                gx = round(px / 128) if (opts.grid_coordinates and isinstance(px, (int, float))) else px
                gy = round(py / 128) if (opts.grid_coordinates and isinstance(py, (int, float))) else py
                pid = ev.get("player_id")
                row: dict[str, Any] = {
                    "t": _pick_time(ev, "game_time_str", "game_time_s", "tick"),
                    "player": id_to_hero.get(pid, pid) if isinstance(pid, int) else pid,
                    "type": resolve_ping_type(lp.get("type")),
                    "x": gx,
                    "y": gy,
                }
                src = resolve_ping_source(lp.get("ping_source"))
                if src != "default":
                    row["source"] = src
                if lp.get("direct_ping"):
                    row["direct"] = True
                tgt = ev.get("target_name") or (
                    lp.get("target") if isinstance(lp.get("target"), int) and lp["target"] >= 0 else None
                )
                if tgt is not None:
                    row["target"] = tgt
                if ev.get("region"):
                    row["region"] = ev["region"]
                compact_pings.append(row)
            ue["location_pings"] = compact_pings
        if isinstance(ue.get("ability_pings"), list):
            compact_ab_pings = []
            for ev in ue["ability_pings"]:
                pid = ev.get("player_id")
                ab_id = ev.get("ability_id")
                ab_row: dict[str, Any] = {
                    "t": _pick_time(ev, "game_time_str", "game_time_s", "tick"),
                    "player": id_to_hero.get(pid, pid) if isinstance(pid, int) else pid,
                    "ability": ev.get("ability_name") or resolve_ability_name_by_id(ab_id) or ab_id,
                    "type": resolve_ability_ping_type(ev.get("type")),
                }
                if ev.get("cooldown_seconds"):
                    ab_row["cd"] = ev["cooldown_seconds"]
                if ev.get("mana_needed"):
                    ab_row["mana"] = ev["mana_needed"]
                if ev.get("ctrl_held"):
                    ab_row["ctrl"] = True
                compact_ab_pings.append(ab_row)
            ue["ability_pings"] = compact_ab_pings
        for alert_key in ("glyph_alerts", "radar_alerts"):
            if isinstance(ue.get(alert_key), list):
                ue[alert_key] = [
                    [
                        _pick_time(ev, "game_time_str", "game_time_s", "tick"),
                        id_to_hero.get(ev.get("player_id"), ev.get("player_id")),
                        "negative" if ev.get("negative") else "alert",
                    ]
                    for ev in ue[alert_key]
                ]
        if isinstance(ue.get("map_lines"), list):
            ue["map_lines"] = _group_map_lines_strokes(
                ue["map_lines"], id_to_hero, grid_coords=opts.grid_coordinates
            )
        if isinstance(ue.get("chat_wheel"), list):
            cw_rows = []
            for ev in ue["chat_wheel"]:
                row = [
                    _pick_time(ev, "game_time_str", "game_time_s", "tick"),
                    id_to_hero.get(ev.get("player_id"), ev.get("player_id")),
                    ev.get("chat_message_id"),
                ]
                if not cw_rows or cw_rows[-1] != row:
                    cw_rows.append(row)
            ue["chat_wheel"] = cw_rows

    # vision_modifiers & runes compaction
    if opts.compact_vision_and_runes:
        if isinstance(payload.get("vision_modifiers"), list):
            raw_vm = []
            for vm in payload["vision_modifiers"]:
                target = str(vm.get("target_name") or "")
                if "creep_" in target and "hero_" not in target:
                    continue
                t_start = _pick_time(vm, "game_time_str", "add_game_time_s", "tick")
                t_end = _pick_time(vm, "end_time_str", "remove_game_time_s", "end_tick")
                raw_vm.append([t_start, t_end, vm.get("modifier_name"), vm.get("caster_name"), target])
            complete_keys = {(r[0], r[2], r[3], r[4]) for r in raw_vm if r[1] is not None}
            seen_vm: set[tuple[Any, ...]] = set()
            dedup_vm = []
            for r in raw_vm:
                if r[1] is None and (r[0], r[2], r[3], r[4]) in complete_keys:
                    continue
                key = tuple(r)
                if key in seen_vm:
                    continue
                seen_vm.add(key)
                dedup_vm.append(r)
            payload["vision_modifiers"] = dedup_vm
        if isinstance(payload.get("runes"), list):
            payload["runes"] = [
                [
                    _pick_time(r, "spawn_time_str", "spawn_tick"),
                    _pick_time(r, "end_time_str", "end_tick"),
                    r.get("rune_name") or r.get("rune_type"),
                    id_to_hero.get(r.get("player_id"), r.get("player_id")),
                    r.get("outcome"),
                    round(r["x"] / 128) if opts.grid_coordinates and isinstance(r.get("x"), (int, float)) else round(r.get("x", 0), 1),
                    round(r["y"] / 128) if opts.grid_coordinates and isinstance(r.get("y"), (int, float)) else round(r.get("y", 0), 1),
                ]
                for r in payload["runes"]
            ]

    # Compact tabular tuples for root event lists
    if opts.compact_tuples:
        if isinstance(payload.get("wards"), list):
            compact_wards = []
            for w in payload["wards"]:
                row: list[Any] = [
                    _pick_time(w, "game_time_str", "tick"),
                    "rad" if w.get("team") == 2 else "dire",
                    "obs" if w.get("ward_type") == "observer" else "sen",
                    w.get("placer"),
                    round(w["x"] / 128) if opts.grid_coordinates and isinstance(w.get("x"), (int, float)) else round(w.get("x", 0), 1),
                    round(w["y"] / 128) if opts.grid_coordinates and isinstance(w.get("y"), (int, float)) else round(w.get("y", 0), 1),
                ]
                killer = w.get("killer")
                if killer:
                    row.append(killer)
                    kt = _pick_time(w, "killed_time_str", "killed_tick")
                    if kt is not None:
                        row.append(kt)
                compact_wards.append(row)
            payload["wards"] = compact_wards
        for bkey, name_field in (("towers", "tower_name"), ("barracks", "barracks_name")):
            if isinstance(payload.get(bkey), list):
                payload[bkey] = [
                    [_pick_time(x, "game_time_str", "tick"), x.get(name_field), x.get("killer_source") or x.get("killer")]
                    for x in payload[bkey]
                ]
        if isinstance(payload.get("courier_deaths"), list):
            compact_couriers = []
            for c in payload["courier_deaths"]:
                t_val = _pick_time(c, "game_time_str", "tick")
                killer_val = c.get("killer_source") or c.get("killer")
                team_val = c.get("team")
                if team_val in (2, 3):
                    compact_couriers.append([t_val, "rad" if team_val == 2 else "dire", killer_val])
                else:
                    compact_couriers.append([t_val, killer_val])
            payload["courier_deaths"] = compact_couriers
        if isinstance(payload.get("disconnects"), list):
            compact_dcs = []
            for dc in payload["disconnects"]:
                dc_row: dict[str, Any] = {
                    "h": dc.get("hero"),
                    "t": [
                        _pick_time(dc, "disconnect_time_str", "disconnect_tick"),
                        _pick_time(dc, "reconnect_time_str", "reconnect_tick"),
                    ],
                }
                if dc.get("duration_s") is not None:
                    dc_row["dur_s"] = dc["duration_s"]
                if dc.get("abandoned"):
                    dc_row["abandoned"] = True
                compact_dcs.append(dc_row)
            payload["disconnects"] = compact_dcs
        if isinstance(payload.get("neutral_item_finds"), list):
            compact_nifs = []
            for x in payload["neutral_item_finds"]:
                row_n: list[Any] = [
                    _pick_time(x, "game_time_str", "tick"),
                    id_to_hero.get(x.get("player_id"), x.get("player_id")),
                    x.get("item_key"),
                ]
                if x.get("enhancement_key"):
                    row_n.append(x["enhancement_key"])
                compact_nifs.append(row_n)
            payload["neutral_item_finds"] = compact_nifs
        if isinstance(payload.get("chat"), list):
            payload["chat"] = [
                [_pick_time(c, "game_time_str", "tick"), id_to_hero.get(c.get("player_slot"), c.get("player_slot")), c.get("text")]
                for c in payload["chat"]
            ]
        if isinstance(payload.get("smoke_events"), list):
            payload["smoke_events"] = [
                {
                    "t": _pick_time(s, "game_time_str", "tick"),
                    "by": s.get("activator"),
                    "team": "rad" if s.get("team") == 2 else "dire",
                    "heroes": s.get("smoked", []),
                    "region": s.get("activation_region"),
                }
                for s in payload["smoke_events"]
            ]

    if opts.dedup_shared_data:
        if isinstance(payload.get("objectives"), list):
            kept_obj = [
                o
                for o in payload["objectives"]
                if isinstance(o, dict)
                and o.get("type") not in ("building_kill", "CHAT_MESSAGE_COURIER_LOST", "CHAT_MESSAGE_FIRSTBLOOD")
            ]
            if kept_obj:
                payload["objectives"] = kept_obj
            else:
                payload.pop("objectives", None)
        else:
            payload.pop("objectives", None)
        for root_meta in (
            "schema_version",
            "gem_version",
            "app_version",
            "generated_at",
            "radiant_team_id",
            "dire_team_id",
        ):
            payload.pop(root_meta, None)
        if isinstance(payload.get("advanced_analytics"), dict):
            aa = payload["advanced_analytics"]
            aa.pop("building_timings", None)
            vs = aa.get("vision_summary")
            if isinstance(vs, dict):
                for vp in vs.get("players") or []:
                    if isinstance(vp, dict):
                        vp.pop("player_id", None)
                for vw in vs.get("observer_wards") or []:
                    if isinstance(vw, dict):
                        for dup_vk in ("player_id", "placed_time_s", "expired_time_s"):
                            vw.pop(dup_vk, None)
                        if not vw.get("killed_by"):
                            vw.pop("killed_by", None)
        if isinstance(payload.get("summary"), dict):
            if "first_blood" in payload["summary"]:
                payload.pop("first_blood", None)
            if isinstance(payload.get("advanced_analytics"), dict) and "key_item_timings" in payload["advanced_analytics"]:
                for sp in payload["summary"].get("players", []):
                    if isinstance(sp, dict):
                        sp.pop("key_item_timings", None)

    if opts.grid_coordinates and isinstance(payload.get("advanced_analytics"), dict):
        vs = payload["advanced_analytics"].get("vision_summary")
        if isinstance(vs, dict):
            for vw in vs.get("observer_wards") or []:
                if isinstance(vw, dict) and isinstance(vw.get("x"), (int, float)) and isinstance(vw.get("y"), (int, float)):
                    vw["pos"] = [round(vw.pop("x") / 128), round(vw.pop("y") / 128)]

    if opts.slim_event_logs and isinstance(payload.get("combat_log"), list):
        slim_cl = []
        for e in payload["combat_log"]:
            se = _slim_combat_entry(e, drop_log_type=False)
            if se.get("attacker_name") and se.get("attacker_name") == se.get("damage_source_name"):
                se.pop("damage_source_name", None)
            slim_cl.append(se)
        payload["combat_log"] = slim_cl

    if opts.strip_npc_prefixes:
        payload = _apply_prefix_strip_recursive(payload)

    if getattr(opts, "ultra_compact_v2", False):
        payload = apply_compact_v2(
            payload,
            grid_coords=bool(opts.grid_coordinates),
            delta_pos_grid=bool(opts.delta_pos_grid),
        )

    return payload
