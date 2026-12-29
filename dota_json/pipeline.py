"""End-to-end pipeline: Match ID / file -> detailed JSON in Downloads."""

from __future__ import annotations

import time
from pathlib import Path

import gem

from dota_json.analytics import clean_team_name
from dota_json.fetcher import (
    DEFAULT_DOWNLOADS_DIR,
    CancelCheck,
    ProgressCallback,
    resolve_replay_source,
)
from dota_json.mobile_compat import get_default_cache_dir
from dota_json.parser_engine import (
    ExportOptions,
    ExportSummary,
    parse_detailed,
    write_json_file,
)


def _pick_unique_output_path(output_dir: Path, base_stem: str, compress_format: str) -> Path:
    """Return a non-colliding JSON base path in ``output_dir`` accounting for .gz/.zst extension."""
    ext = ".json.gz" if compress_format == "gzip" else ".json.zst" if compress_format == "zstd" else ".json"
    candidate_stem = base_stem
    suffix_idx = 1
    while (output_dir / f"{candidate_stem}{ext}").exists():
        candidate_stem = f"{base_stem}_{suffix_idx}"
        suffix_idx += 1
    return output_dir / f"{candidate_stem}.json"


def process_replay(
    raw_input: str,
    *,
    output_dir: Path = DEFAULT_DOWNLOADS_DIR,
    cache_dir: Path | None = None,
    options: ExportOptions | None = None,
    delete_dem_after: bool = False,
    overwrite: bool = True,
    on_progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> ExportSummary:
    """Resolve, download (if needed), parse, analyze, and export a Dota 2 replay to JSON."""
    t_total0 = time.perf_counter()
    opts = options or ExportOptions()
    resolved_cache = cache_dir or get_default_cache_dir()

    want_meta = opts.include_opendota_api
    source = resolve_replay_source(
        raw_input,
        resolved_cache,
        fetch_opendota_meta=want_meta,
        fast_meta_only=False,
        on_progress=on_progress,
        is_cancelled=is_cancelled,
    )

    t_parse0 = time.perf_counter()
    match, payload = parse_detailed(
        source.dem_path,
        options=opts,
        opendota_match=source.opendota_match,
        replay_url=source.replay_url,
        rank_cache_dir=resolved_cache,
        on_progress=on_progress,
        is_cancelled=is_cancelled,
    )
    parse_seconds = time.perf_counter() - t_parse0

    match_id = match.match_id or source.match_id or 0
    base_stem = f"{match_id}" if match_id else source.dem_path.stem
    out_dir = Path(output_dir)
    if overwrite:
        output_path = out_dir / f"{base_stem}.json"
    else:
        output_path = _pick_unique_output_path(out_dir, base_stem, opts.compress_format)

    final_path, file_size = write_json_file(
        payload,
        output_path,
        pretty=opts.pretty,
        compress_format=opts.compress_format,
        on_progress=on_progress,
    )

    if delete_dem_after and source.dem_path.exists():
        # Only delete cached/decompressed .dem files inside our cache_dir
        try:
            if resolved_cache.resolve() in source.dem_path.resolve().parents:
                source.dem_path.unlink(missing_ok=True)
        except Exception:
            pass

    players_summary = []
    for p in match.players:
        if not p.hero_name:
            continue
        players_summary.append(
            {
                "slot": p.player_id,
                "team": "Radiant" if p.team == 2 else "Dire",
                "player_name": p.player_name or f"Player {p.player_id}",
                "hero": gem.catalog.hero_display(p.hero_name),
                "kills": p.kills,
                "deaths": p.deaths,
                "assists": p.assists,
                "net_worth": p.net_worth,
                "gpm": p.gold_per_min,
                "xpm": p.xp_per_min,
            }
        )

    total_seconds = time.perf_counter() - t_total0
    if on_progress:
        on_progress(
            "done",
            1.0,
            f"Готово! Файл сохранён: {final_path} ({file_size / (1024 * 1024):.2f} МБ за {total_seconds:.1f}с)",
        )

    return ExportSummary(
        match_id=match_id,
        output_path=final_path,
        file_size_bytes=file_size,
        duration_s=match.duration or int(match.duration_seconds),
        radiant_win=match.radiant_win,
        radiant_score=match.radiant_score,
        dire_score=match.dire_score,
        radiant_team=clean_team_name(match.radiant_team_name, "Radiant"),
        dire_team=clean_team_name(match.dire_team_name, "Dire"),
        parse_seconds=parse_seconds,
        total_seconds=total_seconds,
        combat_log_count=len(match.combat_log),
        fights_count=len(match.fights),
        players_summary=players_summary,
    )
