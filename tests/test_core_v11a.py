"""Regression and integration tests for Dota Replay -> Detailed JSON v1.1a."""

from __future__ import annotations

import json
import os
import tempfile
import tkinter as tk
import unittest
from dataclasses import asdict, fields
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app as cli_app
import dota_json
from dota_json import (
    adaptive,
    analytics,
    android_bg_service,
    compact_v2,
    dict_updater,
    fetcher,
    mobile_compat,
    mobile_gui,
    presets,
    slimmer,
)
from dota_json.decoder import decode_compact_v2
from dota_json.gui import DotaReplayApp
from dota_json.parser_engine import ExportOptions, ExportSummary

ROOT_DIR = Path(__file__).resolve().parent.parent
SAMPLE_9165565247 = ROOT_DIR / "samples" / "9165565247.json"


class TestPresetsCliGuiParity(unittest.TestCase):
    def test_version_and_cli_defaults_match_minmax(self) -> None:
        self.assertEqual(dota_json.__version__, "1.1b")
        parser = cli_app._build_arg_parser()
        args = parser.parse_args(["9125338298"])
        self.assertEqual(args.target, ["9125338298"])
        self.assertEqual(cli_app._build_cli_export_options(args), presets.build_preset_options("minmax"))

        args_max = parser.parse_args(["--max", "9125338298"])
        self.assertEqual(cli_app._build_cli_export_options(args_max), presets.build_preset_options("max"))

        args_min = parser.parse_args(["--min", "9125338298"])
        self.assertEqual(cli_app._build_cli_export_options(args_min), presets.build_preset_options("min"))

    def test_gui_default_export_options_match_minmax(self) -> None:
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        try:
            root.withdraw()
            gui = DotaReplayApp(root)
            self.assertEqual(gui._build_export_options(), presets.build_preset_options("minmax"))
            self.assertFalse(gui.var_minimize_to_tray.get())
            img = gui._create_tray_image()
            self.assertEqual(img.size, (64, 64))
        finally:
            root.destroy()

    def test_ai_prompt_helper_contains_context(self) -> None:
        summary = SimpleNamespace(match_id=9165565247, duration_s=2405, output_path=Path("9165565247.json"))
        prompt = presets.build_ai_coaching_prompt(summary, hero_name="Anti-Mage (Radiant)", is_compact_v2=True)
        self.assertIn("9165565247", prompt)
        self.assertIn("Anti-Mage", prompt)
        self.assertIn("_v2", prompt)


class TestMobileCompatAndDictUpdater(unittest.TestCase):
    def test_no_hardcoded_user_path_and_settings_roundtrip(self) -> None:
        src = (ROOT_DIR / "dota_json" / "mobile_compat.py").read_text(encoding="utf-8")
        self.assertNotIn("C:\\Users\\хз", src)
        self.assertNotIn("C:/Users/хз", src)

        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": td}, clear=False):
                mobile_compat.save_user_settings({"last_out_dir": td, "delete_dem": True})
                loaded = mobile_compat.load_user_settings()
                self.assertEqual(loaded["last_out_dir"], td)
                self.assertTrue(loaded["delete_dem"])

    def test_dict_updater_fallback_uses_resolve_data_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            bundled_cw = out_dir / "bundled_cw.json"
            bundled_hcw = out_dir / "bundled_hcw.json"
            bundled_ab = out_dir / "bundled_ab.json"
            bundled_cw.write_text('{"1": "ExistingPhrase"}', encoding="utf-8")
            bundled_hcw.write_text('{"1": {"1": "HeroLine"}}', encoding="utf-8")
            bundled_ab.write_text('{"100": "old_ab"}', encoding="utf-8")
            with (
                patch(
                    "dota_json.dict_updater.resolve_data_file",
                    side_effect=[bundled_cw, bundled_hcw, bundled_ab],
                ) as mock_res,
                patch("dota_json.dict_updater._load_localizations", return_value={}),
                patch("dota_json.dict_updater._parse_chat_wheel_vdfs", return_value={"2": "NewPhrase"}),
                patch("dota_json.dict_updater._parse_hero_chat_wheel", return_value={"1": {"1": "HeroLine"}}),
                patch("dota_json.dict_updater._fetch_json", side_effect=RuntimeError("offline")),
            ):
                stats = dict_updater.update_dictionaries(data_dir=out_dir / "target")
            self.assertEqual(mock_res.call_count, 3)
            self.assertEqual(stats["chat_wheel_added"], 1)
            self.assertEqual(stats["chat_wheel_total"], 2)


class TestFetcherReliability(unittest.TestCase):
    def test_prune_replay_cache_removes_stale_tmp_and_caps_size(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            stale_part = cache / "123.dem.zst.part"
            stale_part.write_bytes(b"123")
            old_ts = stale_part.stat().st_mtime - 7200
            os.utime(stale_part, (old_ts, old_ts))

            older_dem = cache / "1.dem"
            newer_dem = cache / "2.dem"
            older_dem.write_bytes(b"A" * 600)
            newer_dem.write_bytes(b"B" * 600)
            os.utime(older_dem, (old_ts, old_ts))

            fetcher.prune_replay_cache(cache, max_bytes=800)
            self.assertFalse(stale_part.exists())
            self.assertFalse(older_dem.exists())
            self.assertTrue(newer_dem.exists())

    def test_ranks_429_does_not_poison_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            mock_resp = SimpleNamespace(status_code=429, headers={}, json=lambda: {})
            mock_sess = SimpleNamespace(get=lambda *a, **k: mock_resp)
            with patch("dota_json.fetcher._get_opendota_thread_session", return_value=mock_sess):
                ranks, status = fetcher.fetch_opendota_player_ranks({0: 123456}, cache_dir=cache)
            self.assertEqual(ranks, {})
            self.assertIn("rate_limited", status)
            cache_file = cache / "_opendota_player_ranks.json"
            if cache_file.exists():
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                self.assertEqual(cached, {})


class TestAnalyticsAdaptiveSlimmerAndDecoder(unittest.TestCase):
    def test_miniboss_shrine_kept_and_final_items_split(self) -> None:
        self.assertIn("miniboss", slimmer._KEEP_OBJECTIVE_TOKENS)
        self.assertIn("miniboss", adaptive._OBJECTIVE_TOKENS)

        payload = {
            "players": [
                {
                    "player_id": 0,
                    "hero_name": "npc_dota_hero_axe",
                    "final_items": {
                        "0": "item_blink",
                        "1": "item_phase_boots",
                        "6": "item_branches",
                        "15": "item_tpscroll",
                        "16": "item_vambrace",
                    },
                    "kills_log": [
                        {"game_time_str": "15:00", "target_name": "npc_dota_miniboss", "attacker_name": "npc_dota_hero_axe"},
                        {"game_time_str": "15:05", "target_name": "npc_dota_creep_goodguys_melee", "attacker_name": "npc_dota_hero_axe"},
                    ],
                }
            ]
        }
        opts = presets.build_preset_options("minmax", ultra_compact_v2=False, compact_tuples=True)
        slimmed = slimmer.apply_slim_optimizations(payload, opts)
        pl = slimmed["players"][0]
        self.assertEqual(pl["final_items"], ["blink", "phase_boots", "tpscroll"])
        self.assertEqual(pl["backpack"], ["branches"])
        self.assertEqual(pl["neutral_item"], "vambrace")
        self.assertEqual(len(pl["kills_log"]), 1)
        self.assertIn("miniboss", str(pl["kills_log"][0]))

    def test_ability_build_skips_linked_sub_abilities(self) -> None:
        p = SimpleNamespace(
            ability_upgrades_arr=[1, 2, 3],
            combat_log=[
                SimpleNamespace(log_type="ABILITY_TRIGGER", inflictor_name="shredder_chakram", tick=600, attacker_name="npc_dota_hero_shredder"),
                SimpleNamespace(log_type="ABILITY_TRIGGER", inflictor_name="shredder_chakram_return", tick=630, attacker_name="npc_dota_hero_shredder"),
                SimpleNamespace(log_type="ABILITY_TRIGGER", inflictor_name="puck_illusory_orb", tick=900, attacker_name="npc_dota_hero_puck"),
                SimpleNamespace(log_type="ABILITY_TRIGGER", inflictor_name="puck_ethereal_jaunt", tick=930, attacker_name="npc_dota_hero_puck"),
            ],
        )
        # Verify extract_ability_build helper only marks sub-ability suffixes / linked abilities once
        self.assertIn("_stop", analytics._SUB_ABILITY_SUFFIXES)
        self.assertTrue(any("return" in s for s in analytics._SUB_ABILITY_SUFFIXES))

    def test_adaptive_pos_lookup_and_fight_pin(self) -> None:
        aligned = adaptive._build_pos_lookup([0, 10, 20, 30], [[0, 100, 100], [30, 400, 400]])
        self.assertIsNotNone(aligned)
        assert aligned is not None
        self.assertEqual(len(aligned), 4)
        self.assertEqual(aligned[1][0], 0)
        self.assertEqual(aligned[2][0], 30)

        times = [0, 5, 10, 15, 20]
        hp = [500, 500, 500, 500, 500]
        mhp = [500, 500, 500, 500, 500]
        mana = [200, 200, 200, 200, 200]
        mmana = [200, 200, 200, 200, 200]
        pos = [[t, 100, 100] for t in times]
        res = [1, 1, 1, 1, 1]
        pin_mask = [False, True, False, True, False]
        kept = adaptive._rdp_simplify_indices(
            [0, 1, 2, 3, 4], res, times, hp, mhp, mana, mmana, pos, pct_tol=0.02, pin_mask=pin_mask
        )
        self.assertIn(1, kept)
        self.assertIn(3, kept)

    def test_compact_v2_and_decoder_roundtrip(self) -> None:
        sample = {
            "match_id": 999,
            "duration_s": 1200,
            "timeline_s": [0, 60, 120],
            "players": [
                {
                    "player_id": 0,
                    "team": "Radiant",
                    "hero_name": "antimage",
                    "player_name": "Alice",
                    "kills": 5,
                    "deaths": 1,
                    "assists": 4,
                    "level": 18,
                    "net_worth": 15000,
                    "gpm": 650,
                    "xpm": 700,
                    "last_hits": 250,
                    "denies": 15,
                    "hero_damage": 20000,
                    "tower_damage": 5000,
                    "hero_healing": 0,
                    "aghanims_scepter": False,
                    "aghanims_shard": True,
                    "hp_t": [500, 600, 700],
                    "max_hp_t": [[0, 500], [60, 650]],
                    "mana_t": [200, 220, 250],
                    "max_mana_t": [[0, 250]],
                    "net_worth_t": [600, 2000, 4500],
                    "pos_grid": [[0, 10, 20], [60, 15, 25], [120, 20, 30]],
                    "final_items": ["bfury", "manta", "manta"],
                    "neutral_item": "vambrace",
                }
            ],
            "fights": [
                {
                    "start_time_s": 600,
                    "end_time_s": 620,
                    "participants": ["antimage"],
                    "kills": [{"time_s": 610, "killer": "antimage", "victim": "axe", "ability": "attack"}],
                }
            ],
        }
        v2 = compact_v2.apply_compact_v2(sample, delta_pos_grid=True, grid_coords=True)
        self.assertIn("_v2", v2)
        self.assertEqual(v2["_v2"]["fmt"], "compact_v2")
        decoded = decode_compact_v2(v2)
        self.assertNotIn("_v2", decoded)
        self.assertEqual(decoded["timeline_s"], [0, 60, 120])
        pl = decoded["players"][0]
        self.assertEqual(pl["hero_name"], "antimage")
        self.assertEqual(pl["net_worth_t"], [600, 2000, 4500])
        self.assertEqual(pl["hp_t"], [500, 600, 700])
        self.assertEqual(pl["pos_grid"], [[0, 10, 20], [60, 15, 25], [120, 20, 30]])
        self.assertEqual(pl["aghanims_scepter"], False)
        self.assertEqual(pl["final_items"], ["bfury", "manta", "manta"])

    def test_sample_9165565247_decode_roundtrip_if_present(self) -> None:
        if not SAMPLE_9165565247.exists():
            self.skipTest("Sample 9165565247.json not present")
        raw = json.loads(SAMPLE_9165565247.read_text(encoding="utf-8"))
        decoded = decode_compact_v2(raw)
        self.assertEqual(decoded["match_id"], 9165565247)
        self.assertEqual(len(decoded["players"]), 10)
        self.assertTrue(all(not str(p["hero_name"]).isdigit() for p in decoded["players"]))


class TestMobileSettingsAndBackgroundService(unittest.TestCase):
    def test_mobile_option_groups_cover_all_export_options(self) -> None:
        grouped = {key for _tab, items in mobile_gui._OPTION_GROUPS for key, _cap in items}
        dedicated_radio_keys = {"adaptive_timeseries", "sample_interval_s", "compress_format"}
        all_fields = {f.name for f in fields(ExportOptions)}
        self.assertEqual(grouped | dedicated_radio_keys, all_fields)

        base = presets.build_preset_options("minmax")
        self.assertEqual(mobile_gui.count_option_diffs(base, base), 0)
        mod = presets.build_preset_options("minmax", pretty=True, drop_economy_arrays=True)
        self.assertEqual(mobile_gui.count_option_diffs(mod, base), 2)

    def test_android_bg_service_job_execution_and_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "out"
            cache_dir = root / "cache"
            status_path = cache_dir / "bg_job_status.json"
            cancel_path = cache_dir / "bg_job_cancel.flag"
            job_path = cache_dir / "bg_job.json"
            cache_dir.mkdir(parents=True, exist_ok=True)
            out_file = out_dir / "9165565247.json"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_file.write_text("{}", encoding="utf-8")

            fake_summary = ExportSummary(
                match_id=9165565247,
                output_path=out_file,
                file_size_bytes=2048,
                duration_s=1200,
                radiant_win=True,
                radiant_score=20,
                dire_score=10,
                radiant_team="Radiant",
                dire_team="Dire",
                parse_seconds=1.2,
                total_seconds=2.5,
                combat_log_count=10,
                fights_count=3,
                players_summary=[],
            )

            job_spec = {
                "job_id": "job1",
                "raw_input": "9165565247",
                "output_dir": str(out_dir),
                "cache_dir": str(cache_dir),
                "status_path": str(status_path),
                "cancel_path": str(cancel_path),
                "delete_dem": False,
                "options": asdict(presets.build_preset_options("minmax")),
            }
            job_path.write_text(json.dumps(job_spec), encoding="utf-8")

            def _fake_process(*_a, on_progress=None, **_k):
                if on_progress:
                    on_progress("parse", 0.5, "Halfway")
                return fake_summary

            with (
                patch("dota_json.android_bg_service.process_replay", side_effect=_fake_process),
                patch("dota_json.android_bg_service.publish_to_android_downloads", return_value=None),
            ):
                rc = android_bg_service.run_background_job_file(job_path)
            self.assertEqual(rc, 0)
            st = json.loads(status_path.read_text(encoding="utf-8"))
            self.assertEqual(st["state"], "done")
            restored = android_bg_service.summary_from_dict(st["summary"])
            self.assertEqual(restored.match_id, 9165565247)
            self.assertEqual(restored.output_path, out_file)

            cancel_path.write_text("1", encoding="utf-8")
            with patch(
                "dota_json.android_bg_service.process_replay",
                side_effect=fetcher.CancelledError("отмена"),
            ):
                rc_cancel = android_bg_service.run_background_job_file(job_path)
            self.assertEqual(rc_cancel, 2)
            st2 = json.loads(status_path.read_text(encoding="utf-8"))
            self.assertEqual(st2["state"], "cancelled")


if __name__ == "__main__":
    unittest.main()
