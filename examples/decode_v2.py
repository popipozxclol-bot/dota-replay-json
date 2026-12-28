"""Standalone zero-dependency decoder for DotaReplayJSON ``compact_v2`` files."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def _undelta(arr: list[Any]) -> list[Any]:
    if not arr:
        return []
    out = [arr[0]]
    cur = arr[0]
    for d in arr[1:]:
        if isinstance(cur, (int, float)) and isinstance(d, (int, float)):
            cur = round(cur + d, 3) if isinstance(d, float) or isinstance(cur, float) else (cur + d)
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


def decode_compact_v2(payload: dict[str, Any]) -> dict[str, Any]:
    """Expand a ``compact_v2`` payload into readable keys, full strings, and non-delta arrays."""
    v2 = payload.get("_v2")
    if not isinstance(v2, dict) or v2.get("fmt") != "compact_v2":
        return payload

    str_table: list[str] = v2.get("s") or []
    key_map: dict[str, str] = v2.get("k") or {}
    deltas = set(v2.get("deltas") or [])
    flat_2d = set(v2.get("flat_2d") or [])
    sparse_2d = set(v2.get("sparse_2d") or [])

    decoded: dict[str, Any] = {}
    for rk, rv in payload.items():
        if rk == "_v2":
            continue
        decoded[key_map.get(rk, rk)] = _expand_strings_and_keys(rv, str_table, key_map)

    for p in decoded.get("players") or []:
        if not isinstance(p, dict):
            continue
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

    return decoded


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python examples/decode_v2.py <input_v2.json> [output_decoded.json]")
        raise SystemExit(1)
    in_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else in_path.with_stem(in_path.stem + "_decoded")
    raw = json.loads(in_path.read_text(encoding="utf-8"))
    expanded = decode_compact_v2(raw)
    out_path.write_text(json.dumps(expanded, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Decoded {in_path} -> {out_path} ({len(expanded.get('players', []))} players)")
