"""Adaptive per-hero time-series sampling, RDP curve simplification, and contextual log pruning."""

from __future__ import annotations

import bisect
import math
from collections import Counter, defaultdict, deque
from typing import Any

import gem
from gem.results.models import ParsedMatch

_TICKS_PER_SEC = 30
_WINDOW_3S_TICKS = 3 * _TICKS_PER_SEC
_WINDOW_5S_TICKS = 5 * _TICKS_PER_SEC
_WINDOW_10S_TICKS = 10 * _TICKS_PER_SEC
_BURST_GAP_TICKS = 45  # 1.5 seconds

_ALWAYS_KEEP_LOG_TYPES = frozenset(
    {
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

_OBJECTIVE_TOKENS = ("tower", "rax", "fort", "roshan", "tormentor", "miniboss", "shrine", "banner", "courier", "ward", "observer", "sentry")
_CREEP_TOKENS = ("creep_", "neutral_", "dota_creep_", "badguys_", "goodguys_")
_ROUTINE_MODIFIER_PREFIXES = (
    "modifier_fountain_",
    "modifier_tower_aura",
    "modifier_creep_",
    "modifier_bottle_regeneration",
    "modifier_clarity_potion",
    "modifier_flask_healing",
    "modifier_tango_heal",
    "modifier_item_tranquil_boots",
)


class _PlayerPositionIndex:
    """Fast O(log N) world position lookup for all 10 heroes at any replay tick."""

    def __init__(self, match: ParsedMatch) -> None:
        self._ticks_by_pid: dict[int, list[int]] = {}
        self._coords_by_pid: dict[int, list[tuple[float, float]]] = {}
        self._team_by_pid: dict[int, int] = {}
        self._pid_by_hero: dict[str, int] = {}

        for p in match.players:
            if not p.hero_name:
                continue
            self._team_by_pid[p.player_id] = p.team
            self._pid_by_hero[p.hero_name] = p.player_id
            if p.position_log:
                self._ticks_by_pid[p.player_id] = [pt[0] for pt in p.position_log]
                self._coords_by_pid[p.player_id] = [(float(pt[1]), float(pt[2])) for pt in p.position_log]

    def pid_of_hero(self, hero_name: str | None) -> int | None:
        if not hero_name:
            return None
        return self._pid_by_hero.get(hero_name)

    def team_of_pid(self, pid: int) -> int:
        return self._team_by_pid.get(pid, 0)

    def pos_at(self, pid: int, tick: int) -> tuple[float, float] | None:
        ticks = self._ticks_by_pid.get(pid)
        if not ticks:
            return None
        idx = bisect.bisect_left(ticks, tick)
        if idx == 0:
            return self._coords_by_pid[pid][0]
        if idx >= len(ticks):
            return self._coords_by_pid[pid][-1]
        if abs(ticks[idx] - tick) <= abs(tick - ticks[idx - 1]):
            return self._coords_by_pid[pid][idx]
        return self._coords_by_pid[pid][idx - 1]

    def min_enemy_distance(self, pid: int, tick: int) -> float | None:
        my_team = self._team_by_pid.get(pid, 0)
        if my_team not in (2, 3):
            return None
        my_pos = self.pos_at(pid, tick)
        if my_pos is None:
            return None
        best: float | None = None
        for other_pid, other_team in self._team_by_pid.items():
            if other_team not in (2, 3) or other_team == my_team:
                continue
            other_pos = self.pos_at(other_pid, tick)
            if other_pos is None:
                continue
            dist = math.hypot(other_pos[0] - my_pos[0], other_pos[1] - my_pos[1])
            if best is None or dist < best:
                best = dist
        return best


def _merge_windows(raw: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not raw:
        return []
    raw.sort()
    merged: list[tuple[int, int]] = [raw[0]]
    for lo, hi in raw[1:]:
        prev_lo, prev_hi = merged[-1]
        if lo <= prev_hi:
            merged[-1] = (prev_lo, max(prev_hi, hi))
        else:
            merged.append((lo, hi))
    return merged


def _in_sorted_windows(tick: int, windows: list[tuple[int, int]]) -> bool:
    if not windows:
        return False
    idx = bisect.bisect_right(windows, (tick, 10**12)) - 1
    if idx < 0:
        return False
    return windows[idx][0] <= tick <= windows[idx][1]


def _build_per_player_context_windows(
    match: ParsedMatch, pos_idx: _PlayerPositionIndex
) -> tuple[dict[int, list[tuple[int, int]]], dict[int, list[tuple[int, int]]]]:
    """Build per-player fight windows and smoke/objective windows (never global!)."""
    fight_raw: dict[int, list[tuple[int, int]]] = defaultdict(list)
    smoke_raw: dict[int, list[tuple[int, int]]] = defaultdict(list)

    for f in match.fights:
        lo, hi = f.start_tick, f.end_tick
        for fp in f.players:
            participated = (
                fp.deaths > 0
                or fp.buybacks > 0
                or fp.damage_dealt > 0
                or fp.damage_taken > 0
                or fp.healing > 0
                or gem.is_active_fight_participant(fp)
            )
            if not participated and f.centroid_x is not None and f.centroid_y is not None:
                ppos = pos_idx.pos_at(fp.player_id, f.first_death_tick)
                if ppos is not None and math.hypot(ppos[0] - f.centroid_x, ppos[1] - f.centroid_y) <= 2800.0:
                    participated = True
            if participated:
                fight_raw[fp.player_id].append((lo, hi))

    for s in match.smoke_events:
        pid_act = pos_idx.pid_of_hero(s.activator)
        if pid_act is not None:
            smoke_raw[pid_act].append((s.tick - _WINDOW_5S_TICKS, s.tick + _WINDOW_5S_TICKS))
        for part in s.participants:
            pid = part.player_id if part.player_id is not None else pos_idx.pid_of_hero(part.hero_name)
            if pid is not None:
                end_t = part.removed_tick if part.removed_tick is not None else (part.applied_tick + 30 * 30)
                smoke_raw[pid].append((part.applied_tick - 60, end_t + 60))

    for ev in (*match.roshans, *match.tormentors):
        pid_k = pos_idx.pid_of_hero(ev.killer)
        if pid_k is not None:
            smoke_raw[pid_k].append((ev.tick - _WINDOW_5S_TICKS, ev.tick + _WINDOW_5S_TICKS))

    fight_windows = {pid: _merge_windows(ws) for pid, ws in fight_raw.items()}
    smoke_windows = {pid: _merge_windows(ws) for pid, ws in smoke_raw.items()}
    return fight_windows, smoke_windows


def _extract_pvp_ticks_by_pid(
    match: ParsedMatch, pos_idx: _PlayerPositionIndex
) -> dict[int, list[int]]:
    """Extract sorted PvP hero-vs-hero ticks per player from ``match.combat_log``."""
    pvp: dict[int, list[int]] = defaultdict(list)
    for e in match.combat_log:
        if e.log_type not in ("DAMAGE", "MODIFIER_ADD", "DEATH"):
            continue
        if not (e.attacker_is_hero and e.target_is_hero):
            continue
        if e.attacker_is_illusion or e.target_is_illusion:
            continue
        atk_hero = e.damage_source_name or e.attacker_name or ""
        tgt_hero = e.target_name or ""
        if atk_hero == tgt_hero:
            continue
        pid_a = pos_idx.pid_of_hero(atk_hero)
        pid_t = pos_idx.pid_of_hero(tgt_hero)
        if pid_a is not None and pid_t is not None and pos_idx.team_of_pid(pid_a) != pos_idx.team_of_pid(pid_t):
            pvp[pid_a].append(e.tick)
            pvp[pid_t].append(e.tick)
    for pid in pvp:
        pvp[pid].sort()
    return pvp


def _near_tick(ticks: list[int] | None, tick: int, half_window: int) -> bool:
    if not ticks:
        return False
    i = bisect.bisect_left(ticks, tick)
    if i < len(ticks) and abs(ticks[i] - tick) <= half_window:
        return True
    if i > 0 and abs(tick - ticks[i - 1]) <= half_window:
        return True
    return False


def _is_creep_target(name: str) -> bool:
    if not name or name.startswith("npc_dota_hero_"):
        return False
    low = name.lower()
    if any(tok in low for tok in _OBJECTIVE_TOKENS):
        return False
    return any(tok in low for tok in _CREEP_TOKENS)


def _build_pos_lookup(times: list[int], pos_arr: list[Any]) -> list[Any] | None:
    """Align ``pos_arr`` 1:1 with ``times`` by tick when lengths differ (``snap.x is None`` gaps)."""
    if len(pos_arr) == len(times) or not pos_arr:
        return None
    pos_ticks: list[int] = []
    pos_rows: list[Any] = []
    for pt in pos_arr:
        if isinstance(pt, list) and len(pt) >= 3:
            pos_ticks.append(int(pt[0]))
            pos_rows.append(pt)
    if not pos_ticks:
        return None
    aligned: list[Any] = []
    for t in times:
        pos = bisect.bisect_left(pos_ticks, int(t))
        if pos == 0:
            aligned.append(pos_rows[0])
        elif pos >= len(pos_ticks):
            aligned.append(pos_rows[-1])
        else:
            pick = pos - 1 if (int(t) - pos_ticks[pos - 1]) <= (pos_ticks[pos] - int(t)) else pos
            aligned.append(pos_rows[pick])
    return aligned


def _rdp_simplify_indices(
    indices: list[int],
    resolutions: list[int],
    times: list[int],
    hp_arr: list[Any],
    max_hp_arr: list[Any],
    mana_arr: list[Any],
    max_mana_arr: list[Any],
    pos_arr: list[Any],
    *,
    pct_tol: float = 0.02,
    pos_tol: float = 220.0,
    pin_mask: list[bool] | None = None,
) -> list[int]:
    """Simplify smooth linear non-1s segments via Ramer-Douglas-Peucker."""
    if len(indices) <= 3:
        return indices

    def _point_vec(idx: int) -> tuple[float, float, float, float, float]:
        t = float(times[idx])
        hp = float(hp_arr[idx]) if idx < len(hp_arr) else 0.0
        mhp = max(float(max_hp_arr[idx]) if idx < len(max_hp_arr) else 1.0, 1.0)
        mana = float(mana_arr[idx]) if idx < len(mana_arr) else 0.0
        mmana = max(float(max_mana_arr[idx]) if idx < len(max_mana_arr) else 1.0, 1.0)
        px, py = 0.0, 0.0
        if idx < len(pos_arr) and len(pos_arr[idx]) >= 3:
            px, py = float(pos_arr[idx][1]), float(pos_arr[idx][2])
        return (t, (hp / mhp) / pct_tol, (mana / mmana) / pct_tol, px / pos_tol, py / pos_tol)

    vecs = {idx: _point_vec(idx) for idx in indices}

    def _max_dev(segment: list[int]) -> tuple[float, int]:
        if len(segment) <= 2:
            return 0.0, -1
        a = vecs[segment[0]]
        b = vecs[segment[-1]]
        dt = max(b[0] - a[0], 1.0)
        best_err = 0.0
        best_pos = -1
        for pos_i in range(1, len(segment) - 1):
            p = vecs[segment[pos_i]]
            alpha = (p[0] - a[0]) / dt
            err = max(
                abs(p[1] - (a[1] + alpha * (b[1] - a[1]))),
                abs(p[2] - (a[2] + alpha * (b[2] - a[2]))),
                math.hypot(p[3] - (a[3] + alpha * (b[3] - a[3])), p[4] - (a[4] + alpha * (b[4] - a[4]))),
            )
            if err > best_err:
                best_err = err
                best_pos = pos_i
        return best_err, best_pos

    def _rdp(segment: list[int]) -> list[int]:
        if len(segment) <= 2:
            return segment
        err, split_pos = _max_dev(segment)
        if err > 1.0 and split_pos > 0:
            left = _rdp(segment[: split_pos + 1])
            right = _rdp(segment[split_pos:])
            return left[:-1] + right
        return [segment[0], segment[-1]]

    # Partition by pinned indices (all res==1 in normal mode; fight/death transitions in tight mode)
    out: list[int] = []
    run: list[int] = []
    for pos_in_list, idx in enumerate(indices):
        run.append(idx)
        is_hard_pin = (
            (pin_mask[idx] if pin_mask is not None else False)
            or (resolutions[idx] == 1 if pct_tol <= 0.025 else False)
            or pos_in_list == 0
            or pos_in_list == len(indices) - 1
            or (idx > 0 and idx < len(hp_arr) and ((hp_arr[idx] <= 0 < hp_arr[idx - 1]) or (hp_arr[idx - 1] <= 0 < hp_arr[idx])))
        )
        if is_hard_pin and len(run) >= 2:
            simplified = _rdp(run)
            if out and simplified[0] == out[-1]:
                out.extend(simplified[1:])
            else:
                out.extend(simplified)
            run = [idx]
    if run:
        simplified = _rdp(run)
        if out and simplified[0] == out[-1]:
            out.extend(simplified[1:])
        else:
            out.extend(simplified)
    return out


def apply_adaptive_timeseries(
    match: ParsedMatch,
    payload: dict[str, Any],
    *,
    second_series_keys: tuple[str, ...],
    enemy_radius: float = 2200.0,
    tight: bool = False,
) -> dict[str, Any]:
    """Adaptively resample per-player time-series between 1s, 4s/5s, 10s/15s, and 60s + RDP."""
    pos_idx = _PlayerPositionIndex(match)
    fight_windows, smoke_windows = _build_per_player_context_windows(match, pos_idx)
    pvp_ticks_by_pid = _extract_pvp_ticks_by_pid(match, pos_idx)

    horn_tick = match.game_start_tick
    post_game_tick = match.post_game_tick

    close_radius = 900.0 if tight else 1300.0
    lane_res = 6 if tight else 4
    farm_res = 15 if tight else 10
    burst_hp = 0.15 if tight else 0.12
    burst_mana = 0.20 if tight else 0.15
    low_hp_thresh = 0.25 if tight else 0.35

    players_payload = payload.get("players") or []
    summary_rows: list[dict[str, Any]] = []

    for p_model, p_dict in zip(match.players, players_payload):
        times = p_dict.get("times")
        if not isinstance(times, list) or len(times) <= 2:
            continue

        pid = p_model.player_id
        p_fights = fight_windows.get(pid, [])
        p_smokes = smoke_windows.get(pid, [])
        p_pvp = pvp_ticks_by_pid.get(pid, [])

        n = len(times)
        hp_arr = p_dict.get("hp_t") or []
        max_hp_arr = p_dict.get("max_hp_t") or []
        mana_arr = p_dict.get("mana_t") or []
        max_mana_arr = p_dict.get("max_mana_t") or []
        pos_arr = p_dict.get("position_log") or []
        aligned_pos = _build_pos_lookup(times, pos_arr)
        pos_lookup = aligned_pos if aligned_pos is not None else pos_arr

        resolutions: list[int] = [farm_res] * n
        death_transitions: list[bool] = [False] * n
        pin_mask: list[bool] = [False] * n
        for k in range(n):
            tick = int(times[k])
            if k == 0 or k == n - 1:
                resolutions[k] = 1
                pin_mask[k] = True
                continue

            in_my_fight = _in_sorted_windows(tick, p_fights)
            in_my_smoke = _in_sorted_windows(tick, p_smokes)
            in_pregame = horn_tick is not None and tick <= horn_tick

            if post_game_tick is not None and tick > post_game_tick:
                resolutions[k] = 30
                continue

            hp = float(hp_arr[k]) if k < len(hp_arr) else 0.0
            mhp = float(max_hp_arr[k]) if k < len(max_hp_arr) else 1.0
            mana = float(mana_arr[k]) if k < len(mana_arr) else 0.0
            mmana = float(max_mana_arr[k]) if k < len(max_mana_arr) else 1.0

            prev_hp = float(hp_arr[k - 1]) if k - 1 < len(hp_arr) else hp
            prev_mana = float(mana_arr[k - 1]) if k - 1 < len(mana_arr) else mana

            hp_delta = abs(hp - prev_hp)
            mana_delta = abs(mana - prev_mana)
            hp_pct_delta = hp_delta / max(mhp, 1.0)
            mana_pct_delta = mana_delta / max(mmana, 1.0)
            hp_ratio = hp / max(mhp, 1.0)
            mana_ratio = mana / max(mmana, 1.0)

            enemy_dist = pos_idx.min_enemy_distance(pid, tick)
            close_threat = enemy_dist is not None and enemy_dist <= close_radius
            lane_presence = enemy_dist is not None and enemy_dist <= enemy_radius
            recent_pvp = _near_tick(p_pvp, tick, _WINDOW_3S_TICKS)

            respawn_or_death = (hp <= 0 < prev_hp) or (prev_hp <= 0 < hp)
            death_transitions[k] = respawn_or_death
            if in_my_fight or respawn_or_death:
                pin_mask[k] = True
            sharp_burst = (hp_pct_delta >= burst_hp) or (mana_pct_delta >= burst_mana)
            lane_combat_exchange = lane_presence and (
                recent_pvp or hp_pct_delta >= 0.06 or (not tight and mana_pct_delta >= 0.06)
            )

            if (
                respawn_or_death
                or close_threat
                or lane_combat_exchange
                or in_my_fight
                or ((not tight or in_pregame) and in_my_smoke)
                or (0 < hp_ratio < low_hp_thresh)
                or sharp_burst
            ):
                resolutions[k] = 1
            elif in_pregame:
                resolutions[k] = 5
            elif lane_presence or (tight and in_my_smoke):
                resolutions[k] = lane_res
            elif hp <= 0:
                resolutions[k] = 60
            else:
                far_from_enemies = enemy_dist is None or enemy_dist > 3600.0
                calm_resources = (
                    hp_ratio >= 0.94
                    and mana_ratio >= 0.93
                    and hp_pct_delta < 0.015
                    and mana_pct_delta < 0.025
                )
                moved_dist = 0.0
                if k < len(pos_lookup) and k - 1 < len(pos_lookup) and len(pos_lookup[k]) >= 3 and len(pos_lookup[k - 1]) >= 3:
                    moved_dist = math.hypot(pos_lookup[k][1] - pos_lookup[k - 1][1], pos_lookup[k][2] - pos_lookup[k - 1][2])
                if far_from_enemies and (calm_resources or moved_dist < 50.0) and hp_pct_delta < 0.02 and mana_pct_delta < 0.03:
                    resolutions[k] = 60
                else:
                    resolutions[k] = farm_res

        kept_indices: list[int] = [0]
        last_kept_tick = int(times[0])
        for k in range(1, n - 1):
            tick = int(times[k])
            req_step_ticks = resolutions[k] * _TICKS_PER_SEC
            if resolutions[k] == 1:
                # In tight mode keep 1s inside fights/deaths/low HP, or thin dense 1s runs by 2s
                if not tight or death_transitions[k] or (tick - last_kept_tick) >= 60 or _in_sorted_windows(tick, p_fights):
                    if not tight and kept_indices[-1] != k - 1:
                        kept_indices.append(k - 1)
                    kept_indices.append(k)
                    last_kept_tick = tick
            elif (tick - last_kept_tick) >= req_step_ticks:
                kept_indices.append(k)
                last_kept_tick = tick
        if kept_indices[-1] != n - 1:
            kept_indices.append(n - 1)

        before_rdp = len(kept_indices)
        kept_indices = _rdp_simplify_indices(
            kept_indices,
            resolutions,
            times,
            hp_arr,
            max_hp_arr,
            mana_arr,
            max_mana_arr,
            pos_lookup,
            pct_tol=(0.04 if tight else 0.02),
            pos_tol=(450.0 if tight else 220.0),
            pin_mask=pin_mask,
        )

        for key in second_series_keys:
            arr = p_dict.get(key)
            if key == "position_log" and aligned_pos is not None:
                p_dict[key] = [aligned_pos[idx] for idx in kept_indices]
            elif isinstance(arr, list) and len(arr) > 2:
                max_i = len(arr) - 1
                p_dict[key] = [arr[min(idx, max_i)] for idx in kept_indices]

        res_counts = Counter(resolutions[i] for i in kept_indices)
        res_buckets = sorted({1, lane_res, farm_res, 30, 60} | ({5} if 5 in res_counts else set()))
        stats = {
            "original_samples": n,
            "before_rdp_samples": before_rdp,
            "kept_samples": len(kept_indices),
            "reduction_pct": round((1.0 - len(kept_indices) / n) * 100.0, 1),
            "kept_by_resolution_s": {str(r): res_counts.get(r, 0) for r in res_buckets},
        }
        p_dict["adaptive_sampling"] = stats
        if p_model.hero_name:
            summary_rows.append({"player_id": pid, "hero": p_model.hero_name, **stats})

    return {"enemy_radius": enemy_radius, "tight": tight, "rdp_simplified": True, "players": summary_rows}


def _merge_dot_bursts(entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Merge consecutive DoT / heal ticks with identical source/target/inflictor <= 1.5s apart."""
    out: list[dict[str, Any]] = []
    # key -> index in `out`
    active_bursts: dict[tuple[str, str, str, str, str, str, bool, bool], int] = {}
    merged_count = 0

    for e in entries:
        ltype = e.get("log_type", "")
        if ltype not in ("DAMAGE", "HEAL"):
            out.append(e)
            continue

        key = (
            str(ltype),
            str(e.get("attacker_name") or ""),
            str(e.get("damage_source_name") or ""),
            str(e.get("target_name") or ""),
            str(e.get("inflictor_name") or ""),
            str(e.get("damage_type") or ""),
            bool(e.get("attacker_is_illusion")),
            bool(e.get("target_is_illusion")),
        )
        tick = int(e.get("tick") or 0)
        prev_idx = active_bursts.get(key)
        if prev_idx is not None:
            prev = out[prev_idx]
            prev_end = int(prev.get("end_tick") or prev.get("tick") or 0)
            if 0 <= (tick - prev_end) <= _BURST_GAP_TICKS:
                prev["value"] = int(prev.get("value") or 0) + int(e.get("value") or 0)
                prev["hits"] = int(prev.get("hits") or 1) + 1
                prev["end_tick"] = tick
                if e.get("game_time_s") is not None:
                    prev["end_game_time_s"] = e.get("game_time_s")
                merged_count += 1
                continue

        copy_e = dict(e)
        active_bursts[key] = len(out)
        out.append(copy_e)

    return out, merged_count


def _pair_modifiers(entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Pair ``MODIFIER_ADD`` + ``MODIFIER_REMOVE`` into single lifecycle entries."""
    out: list[dict[str, Any]] = []
    open_adds: dict[tuple[str, str], deque[int]] = defaultdict(deque)
    paired_count = 0

    for e in entries:
        ltype = e.get("log_type", "")
        key = (str(e.get("target_name") or ""), str(e.get("inflictor_name") or ""))
        if ltype == "MODIFIER_ADD":
            copy_e = dict(e)
            open_adds[key].append(len(out))
            out.append(copy_e)
        elif ltype == "MODIFIER_REMOVE":
            q = open_adds.get(key)
            if q:
                idx = q.popleft()
                add_entry = out[idx]
                add_entry["log_type"] = "MODIFIER"
                add_entry["end_tick"] = e.get("tick")
                if e.get("modifier_elapsed_duration_s") is not None:
                    add_entry["duration_actual_s"] = round(float(e["modifier_elapsed_duration_s"]), 2)
                elif add_entry.get("tick") is not None and e.get("tick") is not None:
                    add_entry["duration_actual_s"] = round((int(e["tick"]) - int(add_entry["tick"])) / 30.0, 2)
                if e.get("modifier_purged"):
                    add_entry["purged"] = True
                paired_count += 1
            else:
                out.append(e)
        else:
            out.append(e)

    return out, paired_count


def apply_adaptive_combat_log(
    match: ParsedMatch,
    entries: list[dict[str, Any]],
    *,
    enemy_radius: float = 2200.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Prune contextually non-essential combat-log entries, merge DoT bursts, and pair modifiers."""
    pos_idx = _PlayerPositionIndex(match)
    fight_windows, smoke_windows = _build_per_player_context_windows(match, pos_idx)
    pvp_ticks_by_pid = _extract_pvp_ticks_by_pid(match, pos_idx)

    horn_tick = match.game_start_tick
    post_game_tick = match.post_game_tick

    kept: list[dict[str, Any]] = []
    pruned_by_type: Counter[str] = Counter()
    pruned_casts: dict[str, Counter[str]] = defaultdict(Counter)

    for e in entries:
        ltype = str(e.get("log_type", ""))
        tgt = str(e.get("target_name") or "")
        atk = str(e.get("damage_source_name") or e.get("attacker_name") or "")
        inf = str(e.get("inflictor_name") or "")
        tick = int(e.get("tick") or 0)

        if ltype in _ALWAYS_KEEP_LOG_TYPES:
            kept.append(e)
            continue

        if ltype == "DEATH":
            if (e.get("target_is_hero") and not e.get("target_is_illusion")) or any(
                tok in tgt.lower() for tok in _OBJECTIVE_TOKENS
            ):
                kept.append(e)
                continue
            pruned_by_type[ltype] += 1
            continue

        if ltype == "UNKNOWN" and not atk and not tgt:
            pruned_by_type[ltype] += 1
            continue

        if post_game_tick is not None and tick > post_game_tick:
            pruned_by_type[ltype] += 1
            continue

        pid_a = pos_idx.pid_of_hero(atk)
        pid_t = pos_idx.pid_of_hero(tgt)

        # Direct PvP between opposing heroes -> always keep
        if (
            pid_a is not None
            and pid_t is not None
            and pid_a != pid_t
            and pos_idx.team_of_pid(pid_a) != pos_idx.team_of_pid(pid_t)
        ):
            kept.append(e)
            continue

        actor_pid = pid_a if pid_a is not None else pid_t
        in_actor_fight = actor_pid is not None and _in_sorted_windows(tick, fight_windows.get(actor_pid, []))
        in_actor_smoke = actor_pid is not None and _in_sorted_windows(tick, smoke_windows.get(actor_pid, []))

        # Prune fountain/routine regen & aura modifiers outside active fight
        if ltype in ("MODIFIER_ADD", "MODIFIER_REMOVE") and not in_actor_fight:
            if atk == "dota_fountain" or inf.startswith(_ROUTINE_MODIFIER_PREFIXES):
                pruned_by_type[ltype] += 1
                continue

        # Prune fountain / passive regen HEAL ticks when not in fight or active PvP
        if ltype == "HEAL" and not in_actor_fight:
            if atk == "dota_fountain" or (actor_pid is not None and not _near_tick(pvp_ticks_by_pid.get(actor_pid), tick, _WINDOW_3S_TICKS)):
                dist_h = pos_idx.min_enemy_distance(actor_pid, tick) if actor_pid is not None else None
                if dist_h is None or dist_h > 1300.0:
                    pruned_by_type[ltype] += 1
                    continue

        # Routine creep PvE damage / modifiers / gold / xp outside active fight
        if ltype in ("DAMAGE", "MODIFIER_ADD", "MODIFIER_REMOVE") and _is_creep_target(tgt) and not in_actor_fight:
            pruned_by_type[ltype] += 1
            continue
        if ltype in ("GOLD", "XP") and not in_actor_fight and (
            actor_pid is None or not _near_tick(pvp_ticks_by_pid.get(actor_pid), tick, _WINDOW_3S_TICKS)
        ):
            pruned_by_type[ltype] += 1
            continue

        # Pre-horn hero actions (smokes, skirmishes, wards, casts before 0:00) -> keep unless routine
        in_pregame = horn_tick is not None and tick <= horn_tick

        # Actor-scoped threat/fight/smoke/proximity context
        if actor_pid is not None:
            if (
                in_actor_fight
                or in_actor_smoke
                or in_pregame
                or _near_tick(pvp_ticks_by_pid.get(actor_pid), tick, _WINDOW_5S_TICKS)
            ):
                kept.append(e)
                continue
            dist = pos_idx.min_enemy_distance(actor_pid, tick)
            if dist is not None and dist <= enemy_radius:
                kept.append(e)
                continue

        pruned_by_type[ltype] += 1
        if ltype in ("ABILITY", "ITEM"):
            hero_key = atk or tgt or "unknown"
            ability_key = str(inf or e.get("value_name") or "unknown")
            pruned_casts[hero_key][ability_key] += 1

    # Stage 2: merge consecutive DoT / heal bursts (<= 1.5s) and pair modifiers
    merged_kept, bursts_merged = _merge_dot_bursts(kept)
    final_kept, modifiers_paired = _pair_modifiers(merged_kept)

    total_before = len(entries)
    total_kept = len(final_kept)
    stats = {
        "enemy_radius": enemy_radius,
        "total_before": total_before,
        "total_kept": total_kept,
        "total_pruned": total_before - total_kept,
        "bursts_merged": bursts_merged,
        "modifiers_paired": modifiers_paired,
        "kept_pct": round((total_kept * 100.0 / total_before), 1) if total_before else 100.0,
        "pruned_by_log_type": dict(pruned_by_type.most_common()),
        "pruned_routine_casts_by_hero": {
            hero: dict(cnt.most_common()) for hero, cnt in sorted(pruned_casts.items())
        },
    }
    return final_kept, stats


def apply_adaptive_user_events(
    match: ParsedMatch,
    user_events: dict[str, list[dict[str, Any]]],
    *,
    window_s: int = 10,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Keep pre-horn events, callout pings/alerts, and near-event user messages (±window_s)."""
    half_win = window_s * _TICKS_PER_SEC
    horn_tick = match.game_start_tick
    raw_windows: list[tuple[int, int]] = []

    for f in match.fights:
        raw_windows.append((f.start_tick - half_win, f.end_tick + half_win))
    for s in match.smoke_events:
        raw_windows.append((s.tick - half_win, s.tick + half_win))
    for ev in (*match.roshans, *match.tormentors, *match.towers, *match.barracks):
        raw_windows.append((ev.tick - half_win, ev.tick + half_win))
    for r in match.runes:
        if r.end_tick is not None and getattr(r, "rune_type", None) not in (5, 7):
            raw_windows.append((r.end_tick - half_win, r.end_tick + half_win))

    merged_windows = _merge_windows(raw_windows)
    filtered: dict[str, list[dict[str, Any]]] = {}
    stats: dict[str, Any] = {"window_s": window_s, "by_type": {}}
    burst_window_ticks = 120  # collapse rapid repeated pings (<= 4s) on same target/area
    burst_radius = 900.0

    for bucket, items in user_events.items():
        if not isinstance(items, list):
            continue
        kept_items: list[dict[str, Any]] = []
        last_ping_by_key: dict[tuple[Any, Any], tuple[int, Any, float | None, float | None]] = {}
        burst_deduped = 0
        for item in items:
            tick = item.get("tick")
            if not isinstance(tick, int):
                continue
            is_pregame = horn_tick is not None and tick <= horn_tick
            if bucket == "location_pings":
                lp = item.get("location_ping") or {}
                ping_type = lp.get("type", 0)
                if not (
                    is_pregame
                    or ping_type not in (0, None)
                    or lp.get("direct_ping")
                    or _in_sorted_windows(tick, merged_windows)
                ):
                    continue
                b_key = (item.get("player_id"), ping_type)
                px = lp.get("x")
                py = lp.get("y")
                tgt = lp.get("target")
                prev = last_ping_by_key.get(b_key)
                is_burst = False
                if prev is not None and abs(tick - prev[0]) <= burst_window_ticks:
                    if isinstance(tgt, int) and tgt >= 0 and tgt == prev[1]:
                        is_burst = True
                    elif (
                        isinstance(px, (int, float))
                        and isinstance(py, (int, float))
                        and isinstance(prev[2], (int, float))
                        and isinstance(prev[3], (int, float))
                        and abs(float(px) - prev[2]) <= burst_radius
                        and abs(float(py) - prev[3]) <= burst_radius
                    ):
                        is_burst = True
                if is_burst:
                    burst_deduped += 1
                    continue
                last_ping_by_key[b_key] = (
                    tick,
                    tgt,
                    float(px) if isinstance(px, (int, float)) else None,
                    float(py) if isinstance(py, (int, float)) else None,
                )
                kept_items.append(item)
                continue
            if is_pregame or bucket in ("ability_pings", "glyph_alerts", "radar_alerts", "tips"):
                kept_items.append(item)
                continue
            if _in_sorted_windows(tick, merged_windows):
                kept_items.append(item)
        filtered[bucket] = kept_items
        bucket_stat: dict[str, Any] = {
            "before": len(items),
            "kept": len(kept_items),
            "pruned": len(items) - len(kept_items),
        }
        if burst_deduped:
            bucket_stat["burst_deduped"] = burst_deduped
        stats["by_type"][bucket] = bucket_stat

    return filtered, stats
