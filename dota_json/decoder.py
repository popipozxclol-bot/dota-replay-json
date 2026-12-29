"""Full lossless round-trip decoder for DotaReplayJSON ``compact_v2`` files."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_BOOL_ZERO_KEYS = frozenset(
    {"firstblood_claimed", "aghanims_scepter", "aghanims_shard", "moonshard", "is_roaming"}
)

_SUMMARY_DEDUP_FIELDS = (
    "team",
    "player_name",
    "kda",
    "level",
    "net_worth",
    "gpm",
    "xpm",
    "last_hits",
    "denies",
    "hero_damage",
    "tower_damage",
    "hero_healing",
    "rank",
    "hero_tier",
    "party",
    "pick_order",
    "queued_role",
    "facet",
)


def _undelta(arr: list[Any]) -> list[Any]:
    if not arr:
        return []
    out = [arr[0]]
    cur = arr[0]
    for d in arr[1:]:
        if isinstance(cur, (int, float)) and isinstance(d, (int, float)):
            cur = round(cur + d, 3) if (isinstance(d, float) or isinstance(cur, float)) else (cur + d)
            out.append(cur)
        else:
            cur = d
            out.append(cur)
    return out


def _unflatten_pairs(arr: list[Any]) -> list[list[Any]]:
    return [[arr[i], arr[i + 1]] for i in range(0, len(arr) - 1, 2)]


def _expand_strings_and_keys(
    obj: Any,
    str_table: list[str],
    key_map: dict[str, str],
) -> Any:
    if isinstance(obj, str) and obj.startswith("$") and obj[1:].isdigit():
        idx = int(obj[1:])
        return str_table[idx] if 0 <= idx < len(str_table) else obj
    if isinstance(obj, list):
        return [_expand_strings_and_keys(x, str_table, key_map) for x in obj]
    if isinstance(obj, dict):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            dk = k
            if isinstance(dk, str):
                if dk.startswith("$") and dk[1:].isdigit():
                    idx = int(dk[1:])
                    if 0 <= idx < len(str_table):
                        dk = str_table[idx]
                dk = key_map.get(dk, dk)
            out[dk] = _expand_strings_and_keys(v, str_table, key_map)
        return out
    return obj


def _pid_to_hero(val: Any, heroes: list[str]) -> Any:
    if isinstance(val, int) and not isinstance(val, bool) and 0 <= val < len(heroes) and heroes[val]:
        return heroes[val]
    return val


def _restore_hero_ids_recursive(
    obj: Any,
    heroes: list[str],
    *,
    skip_keys: frozenset[str] = frozenset({"player_id", "slot", "level", "deaths", "cost", "value", "kills", "assists"}),
) -> Any:
    if isinstance(obj, int) and not isinstance(obj, bool):
        return _pid_to_hero(obj, heroes)
    if isinstance(obj, list):
        return [_restore_hero_ids_recursive(x, heroes, skip_keys=skip_keys) for x in obj]
    if isinstance(obj, dict):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            nk = k
            if isinstance(k, str) and k.isdigit():
                idx = int(k)
                if 0 <= idx < len(heroes) and heroes[idx]:
                    nk = heroes[idx]
            if k in skip_keys or k in ("text", "player_name"):
                out[nk] = v
            else:
                out[nk] = _restore_hero_ids_recursive(v, heroes, skip_keys=skip_keys)
        return out
    return obj


def _restore_tuple_heroes(rows: list[Any], col_indices: tuple[int, ...], heroes: list[str]) -> None:
    for row in rows:
        if isinstance(row, list):
            for idx in col_indices:
                if idx < len(row):
                    row[idx] = _pid_to_hero(row[idx], heroes)


def decode_compact_v2(
    payload: dict[str, Any],
    *,
    expand_tuples: bool = False,
) -> dict[str, Any]:
    """Expand a ``compact_v2`` payload back into full keys, strings, hero names, and series."""
    v2 = payload.get("_v2")
    if not isinstance(v2, dict) or v2.get("fmt") != "compact_v2":
        return payload

    str_table: list[str] = v2.get("s") or []
    key_map: dict[str, str] = v2.get("k") or {}
    heroes: list[str] = v2.get("h") or []
    zero_dropped: list[str] = v2.get("zd") or []
    deltas = set(v2.get("deltas") or [])
    flat_2d = set(v2.get("flat_2d") or [])
    sparse_2d = set(v2.get("sparse_2d") or [])

    decoded: dict[str, Any] = {}
    for rk, rv in payload.items():
        if rk == "_v2":
            continue
        decoded[key_map.get(rk, rk)] = _expand_strings_and_keys(rv, str_table, key_map)

    # Restore players arrays, zero-dropped defaults, and hero maps
    players_by_id: dict[int, dict[str, Any]] = {}
    for p in decoded.get("players") or []:
        if not isinstance(p, dict):
            continue
        pid = p.get("player_id")
        if isinstance(pid, int):
            players_by_id[pid] = p

        for dk, orig in (("dt", "times"), ("dnw", "net_worth_t"), ("dhp", "hp_t"), ("dmn", "mana_t")):
            if dk in deltas and dk in p and isinstance(p[dk], list):
                p[orig] = _undelta(p.pop(dk))

        if "pg" in p and isinstance(p["pg"], list):
            pairs = _unflatten_pairs(p.pop("pg")) if "pg" in flat_2d else p.pop("pg")
            if "pg" in deltas and pairs:
                abs_pairs = [pairs[0]]
                cx, cy = pairs[0]
                for dx, dy in pairs[1:]:
                    cx += dx
                    cy += dy
                    abs_pairs.append([cx, cy])
                pairs = abs_pairs
            p["pos_grid"] = pairs

        for sk, orig in (("mhp", "max_hp_changes"), ("mmn", "max_mana_changes")):
            if sk in sparse_2d and sk in p and isinstance(p[sk], list):
                p[orig] = _unflatten_pairs(p.pop(sk))

        for zk in zero_dropped:
            if zk not in p:
                p[zk] = False if zk in _BOOL_ZERO_KEYS else 0

        if isinstance(p.get("max_hero_hit"), dict):
            mh = p["max_hero_hit"]
            if "t" in mh and "time" not in mh:
                mh["time"] = mh.pop("t")
            p["max_hero_hit"] = _restore_hero_ids_recursive(mh, heroes, skip_keys=frozenset({"time", "value"}))

        for pk in ("damage", "damage_taken", "killed", "killed_by", "damage_targets", "ability_targets", "healing"):
            if pk in p:
                p[pk] = _restore_hero_ids_recursive(p[pk], heroes)

    if heroes:
        for f in decoded.get("fights") or []:
            if not isinstance(f, dict):
                continue
            for fp in f.get("players") or []:
                if isinstance(fp, dict) and "hero_name" in fp:
                    fp["hero_name"] = _pid_to_hero(fp["hero_name"], heroes)
            if isinstance(f.get("kills"), list):
                _restore_tuple_heroes(f["kills"], (1, 2), heroes)
            if isinstance(f.get("buybacks"), list):
                _restore_tuple_heroes(f["buybacks"], (1,), heroes)

        for dc in decoded.get("disconnects") or []:
            if isinstance(dc, dict) and "hero_name" in dc:
                dc["hero_name"] = _pid_to_hero(dc["hero_name"], heroes)

        if isinstance(decoded.get("chat"), list):
            _restore_tuple_heroes(decoded["chat"], (1,), heroes)
        if isinstance(decoded.get("wards"), list):
            _restore_tuple_heroes(decoded["wards"], (3, 6), heroes)
        if isinstance(decoded.get("runes"), list):
            _restore_tuple_heroes(decoded["runes"], (3,), heroes)
        if isinstance(decoded.get("neutral_item_finds"), list):
            _restore_tuple_heroes(decoded["neutral_item_finds"], (1,), heroes)
        if isinstance(decoded.get("towers"), list):
            _restore_tuple_heroes(decoded["towers"], (2,), heroes)
        if isinstance(decoded.get("barracks"), list):
            _restore_tuple_heroes(decoded["barracks"], (2,), heroes)
        if isinstance(decoded.get("courier_deaths"), list):
            for row in decoded["courier_deaths"]:
                if isinstance(row, list) and row:
                    row[-1] = _pid_to_hero(row[-1], heroes)
        if isinstance(decoded.get("vision_modifiers"), list):
            _restore_tuple_heroes(decoded["vision_modifiers"], (3, 4), heroes)
        if isinstance(decoded.get("key_events"), list):
            for row in decoded["key_events"]:
                if isinstance(row, list) and len(row) >= 3:
                    row[2] = _pid_to_hero(row[2], heroes)
                    if row[1] == "first_blood" and len(row) >= 4:
                        row[3] = _pid_to_hero(row[3], heroes)
        if isinstance(decoded.get("smoke_events"), list):
            for sm in decoded["smoke_events"]:
                if isinstance(sm, dict):
                    if "by" in sm:
                        sm["by"] = _pid_to_hero(sm["by"], heroes)
                    if isinstance(sm.get("heroes"), list):
                        sm["heroes"] = [_pid_to_hero(h, heroes) for h in sm["heroes"]]

        ue = decoded.get("user_events")
        if isinstance(ue, dict):
            for k in ("location_pings",):
                if isinstance(ue.get(k), list):
                    _restore_tuple_heroes(ue[k], (1, 6), heroes)
            for k in ("ability_pings", "chat_wheel", "glyph_alerts", "radar_alerts", "tips"):
                if isinstance(ue.get(k), list):
                    _restore_tuple_heroes(ue[k], (1,), heroes)
            if isinstance(ue.get("map_lines"), list):
                for ml in ue["map_lines"]:
                    if isinstance(ml, dict) and "player" in ml:
                        ml["player"] = _pid_to_hero(ml["player"], heroes)

        if isinstance(decoded.get("summary"), dict):
            for sk in ("first_blood", "roshans", "tormentors", "aegis_events"):
                if sk in decoded["summary"] and decoded["summary"][sk] is not None:
                    decoded["summary"][sk] = _restore_hero_ids_recursive(
                        decoded["summary"][sk], heroes, skip_keys=frozenset({"time_s", "t"})
                    )

        adv = decoded.get("advanced_analytics")
        if isinstance(adv, dict):
            vs = adv.get("vision_summary")
            if isinstance(vs, dict) and isinstance(vs.get("observer_wards"), list):
                _restore_tuple_heroes(vs["observer_wards"], (0, 6), heroes)
            if isinstance(adv.get("key_item_timings"), dict):
                adv["key_item_timings"] = _restore_hero_ids_recursive(adv["key_item_timings"], heroes, skip_keys=frozenset())

        if isinstance(decoded.get("analysis"), dict):
            pre = decoded["analysis"].get("pregame")
            if isinstance(pre, dict) and isinstance(pre.get("starting_purchases"), dict):
                pre["starting_purchases"] = {
                    (heroes[int(k)] if str(k).isdigit() and 0 <= int(k) < len(heroes) and heroes[int(k)] else k): v
                    for k, v in pre["starting_purchases"].items()
                }
            smokes = decoded["analysis"].get("smoke")
            if isinstance(smokes, list):
                for sm in smokes:
                    if isinstance(sm, dict):
                        if "activator" in sm:
                            sm["activator"] = _pid_to_hero(sm["activator"], heroes)
                        for m in sm.get("members") or []:
                            if isinstance(m, dict):
                                if "hero" in m:
                                    m["hero"] = _pid_to_hero(m["hero"], heroes)
                                if "nearest_enemy_hero" in m:
                                    m["nearest_enemy_hero"] = _pid_to_hero(m["nearest_enemy_hero"], heroes)

    # Backfill summary.players scalars stripped during compact_v2 deduplication
    if isinstance(decoded.get("summary"), dict) and isinstance(decoded["summary"].get("players"), list):
        for sp in decoded["summary"]["players"]:
            if not isinstance(sp, dict):
                continue
            pid = sp.get("player_id")
            src = players_by_id.get(pid) if isinstance(pid, int) else None
            if not isinstance(src, dict):
                continue
            if "kda" not in sp and all(k in src for k in ("kills", "deaths", "assists")):
                sp["kda"] = f"{src['kills']}/{src['deaths']}/{src['assists']}"
            if "team" not in sp and isinstance(pid, int):
                sp["team"] = "Radiant" if pid < 5 else "Dire"
            for fld in _SUMMARY_DEDUP_FIELDS:
                if fld not in sp and fld in src:
                    sp[fld] = src[fld]

    if expand_tuples:
        for sec, cols in (
            ("wards", ("t", "team", "ward_type", "placer", "x", "y", "killer", "killed_t")),
            ("runes", ("spawn_t", "pickup_t", "rune", "hero", "outcome", "x", "y")),
            ("towers", ("t", "tower", "killer")),
            ("barracks", ("t", "barracks", "killer")),
            ("neutral_item_finds", ("t", "hero", "item", "enhancement")),
            ("vision_modifiers", ("start_t", "end_t", "modifier", "caster", "target")),
            ("chat", ("t", "hero", "text")),
        ):
            if isinstance(decoded.get(sec), list):
                decoded[sec] = [
                    {cols[i]: row[i] for i in range(min(len(cols), len(row)))} if isinstance(row, list) else row
                    for row in decoded[sec]
                ]

    return decoded


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("Usage: python -m dota_json.decoder <input_v2.json> [output_decoded.json]")
        return 1
    in_path = Path(args[0])
    out_path = Path(args[1]) if len(args) > 1 else in_path.with_stem(in_path.stem + "_decoded")
    raw = json.loads(in_path.read_text(encoding="utf-8"))
    expanded = decode_compact_v2(raw)
    out_path.write_text(json.dumps(expanded, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Decoded {in_path} -> {out_path} ({len(expanded.get('players', []))} players)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
