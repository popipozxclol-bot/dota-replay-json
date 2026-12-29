# Dota 2 Replay → Detailed JSON

[🇷🇺 Русская версия (README.ru.md)](README.ru.md)

[![Build Android APK](https://github.com/popipozxclol-bot/dota-replay-json/actions/workflows/build-android-apk.yml/badge.svg)](https://github.com/popipozxclol-bot/dota-replay-json/actions/workflows/build-android-apk.yml)
[![CI Tests](https://github.com/popipozxclol-bot/dota-replay-json/actions/workflows/ci.yml/badge.svg)](https://github.com/popipozxclol-bot/dota-replay-json/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/popipozxclol-bot/dota-replay-json?include_prereleases&label=Release)](https://github.com/popipozxclol-bot/dota-replay-json/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Turn any **Dota 2 Match ID**, OpenDota / Dotabuff / Stratz URL, or local `.dem` / `.dem.bz2` / `.dem.zst` replay into a **compact, lossless, self-describing JSON (~150–220 KB)** built for **AI coaching (ChatGPT / Claude / Gemini)** and analytics scripts.

Available for **Windows (`.exe`, Desktop Tkinter GUI & CLI)** and **Android (`.apk`, Kivy)**.

---

## Why DotaReplayJSON?

Raw Source 2 replays are ~40–100 MB, and standard JSON exports or OpenDota dumps often bloat to 1.5–4 MB — overflowing context windows or burning tokens on repeated keys, coordinates, and idle seconds.

Using adaptive sampling + lossless **`compact_v2`** encoding, DotaReplayJSON shrinks real matches while preserving fights, items, vision, ranks, deaths, economy, and player trajectories:

| Benchmark (`9165565247`, 20:02 match) | Size |
|---|---|
| Raw `.dem` replay | `45,467,117 B` (`43.4 MB`) |
| **`Min-Max` preset (`compact_v2`, default)** | **`222,962 B` (`217.7 KB`)** |
| **`Min` preset (`--min`, ultra-light)** | **`104,044 B` (`101.6 KB`)** |

👉 Inspect a real exported file directly in this repo: [`samples/9165565247.json`](samples/9165565247.json)

---

## Desktop GUI Preview

![Dota 2 Replay to Detailed JSON Desktop GUI](docs/screenshots/desktop_gui.png)

---

## Download Ready-to-Run Builds (v1.0)

Grab pre-built binaries on the [v1.0 Releases page](https://github.com/popipozxclol-bot/dota-replay-json/releases/tag/v1.0):
- **`DotaReplayJSON-v1.0-win64.exe`** — Standalone Windows x64 executable (GUI + CLI, no Python required)
- **`DotaReplayJSON-v1.0-android-arm64.apk`** — Android APK (`arm64-v8a`, Kivy UI + SAF picker + `Download/DotaReplayJSON`)
- **`DotaReplayJSON-v1.0-source.zip`** — Clean v1.0 source code archive

---

## Use It for AI Match Coaching in 10 Seconds

1. Enter any recent **Match ID** (or select a `.dem` file) and click **Download & Export JSON** (`Min-Max` default).
2. Drop the generated `~150 KB` `.json` file into **ChatGPT / Claude / Gemini**.
3. Paste a prompt like:
   > *"You are a high-MMR Dota 2 coach. Read `_v2` to understand all keys/tuples in this replay JSON. Analyze my hero's laning phase (0–10 min), item timings vs enemy cores, observer ward impact/dewards (`vis_sum`), fight positioning & deaths (`fights`), and key mistakes that cost tempo."*

---

## Key Features

- **Self-describing `compact_v2` (Variant B lossless compression):**
  - Delta-encoded time series (`dt`, `dnw`, `dhp`, `dmn`, `pg`), flat 2D grids (`pg`, `mhp`, `mmn`), tabular event tuples, frequent-string table (`$0`, `$1`, ...), shortened schema aliases, and an embedded `_v2` legend documenting every tuple format at the top of the file.
- **Context-aware Adaptive Sampling:**
  - `1s` resolution during fights, low HP, or enemy threats ↔ `5s`/`6s`/`15s`/`60s` + Ramer–Douglas–Peucker (RDP) curve simplification during calm farming.
- **Rich Match Analytics:**
  - **Ranks & Profile (`prof`):** Parses `CDOTA_PlayerResource` directly from `.dem`, with per-profile OpenDota fallback (`players/{account_id}`), Dota+ hero tiers, parties, role queues, pick order, and MVP accolades.
  - **Fights (`fights`):** Per-fight chronological `kills` & `buybacks` (filtering Aegis/Reincarnation false deaths), damage/heal dealt & taken, ability/item uses, and gold/XP swings.
  - **Pregame & Objectives:** `analysis.pregame` (starting items, smokes, wards, opening runes), Roshan conversions, `analysis.smoke` linked by `fight_index` without duplicating fight payloads.
  - **Vision, Milestones & Key Events:** `vision_summary` (`ward_vision_impact` with exact deward times), `key_item_timings`, minute farm/damage milestones (`lh_t_min`, `dn_t_min`, `xp_t_min`, `total_hero_damage_t_min`), damage types / gold & XP reasons, curated `key_events`, and live Valve dictionary updates (`--update-dict`).

---

## 3 Unified Presets (Desktop GUI, Mobile & CLI)

1. **`Min-Max` (`--minmax`, default):** Adaptive series + all analytical sections + `compact_v2` lossless compression (~150–220 KB).
2. **`Max` (`--max`):** Full `1s` arrays, raw `combat_log`, visibility logs, fight timelines, embedded protobuf & OpenDota data, no key compression.
3. **`Min` (`--min` / `--ultra`):** Ultra-compact summary report (~100–150 KB) keeping `summary`, `match_profile`, compact `fights`, `key_events`, `draft`, `disconnects`, item timings, laning, phases, and adaptive HP/mana without coordinates, pings, or chat.

---

## Decode `compact_v2` in Python

Need regular readable keys and expanded arrays for custom scripts? Use the standalone zero-dependency decoder in [`examples/decode_v2.py`](examples/decode_v2.py):

```powershell
python examples/decode_v2.py samples/9165565247.json
```

```python
import json
from pathlib import Path
from examples.decode_v2 import decode_compact_v2

data = decode_compact_v2(json.loads(Path("samples/9165565247.json").read_text(encoding="utf-8")))
print(data["players"][0]["times"][:5], data["players"][0]["net_worth_t"][:5])
```

---

## Run from Source (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Launch Desktop GUI (Tkinter)
.\.venv\Scripts\python.exe app.py

# Run CLI export (default Min-Max preset)
.\.venv\Scripts\python.exe app.py 9165565247
```

Or double-click [`DotaReplayJSON.bat`](DotaReplayJSON.bat).

### Main CLI Flags

- `--minmax` (default), `--max`, `--min` (`--ultra`) — choose export preset
- `--interval {1,5,10,30,60}` — fixed sampling interval (disables adaptive sampling)
- `--no-compact-v2`, `--no-adaptive-series`, `--no-grid`, `--no-delta-pos`, `--no-slim-fights`, `--no-compact-tuples`, `--no-dedup` — disable individual optimization stages
- `--no-fight-kills`, `--no-minute-milestones`, `--no-player-breakdowns`, `--no-key-events`, `--no-match-profile`, `--no-ranks`, `--no-vision-summary` — toggle specific analytical blocks (paired positive flags work on `--min`)
- `--compress {none,gzip,zstd}`, `--out <dir>`, `--pretty`, `--no-overwrite`, `--delete-dem`, `--ai-prompt`, `--decode <json>`, `--update-dict`, `--version`, `--gui`

### Build Windows `.exe`

```powershell
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

Outputs `dist\DotaReplayJSON.exe`. Frozen builds persist replay cache and dictionary updates under `%LOCALAPPDATA%\DotaReplayJSON`.

---

## Android Build (Kivy / Buildozer)

The mobile UI ([`dota_json/mobile_gui.py`](dota_json/mobile_gui.py), entry point [`main.py`](main.py)) uses [`dota_json/mobile_compat.py`](dota_json/mobile_compat.py) with a pure-Python Snappy block decompressor, `orjson → json` fallback, optional Zstandard recipe, SAF document picker, and MediaStore `Download/DotaReplayJSON` export.

- **GitHub Actions:** [`.github/workflows/build-android-apk.yml`](.github/workflows/build-android-apk.yml) builds `arm64-v8a` debug APKs cleanly.
- **Windows via WSL2 + Ubuntu:** run [`android/BuildAPK_WSL.bat`](android/BuildAPK_WSL.bat).
- **Linux / WSL:** `./android/build_apk.sh`

---

## Project Layout

- [`app.py`](app.py) — Unified CLI / Desktop GUI entry point
- [`main.py`](main.py) — Android Kivy entry point
- [`dota_json/parser_engine.py`](dota_json/parser_engine.py) — Source 2 demo parsing (`gem-dota`) & JSON builder
- [`dota_json/analytics.py`](dota_json/analytics.py) — Fights, vision, pregame, player profiles & key events analytics
- [`dota_json/adaptive.py`](dota_json/adaptive.py) — Adaptive time-series sampling, RDP & combat-log filtering
- [`dota_json/slimmer.py`](dota_json/slimmer.py) & [`dota_json/compact_v2.py`](dota_json/compact_v2.py) — Tuple & Variant B `compact_v2` lossless compression
- [`dota_json/decoder.py`](dota_json/decoder.py) & [`examples/decode_v2.py`](examples/decode_v2.py) — Lossless round-trip `compact_v2` decoder (`--decode` / GUI button)
- [`dota_json/fetcher.py`](dota_json/fetcher.py) — Valve CDN replay downloader & OpenDota profile rank fetcher
- [`dota_json/dict_updater.py`](dota_json/dict_updater.py) — Valve / OpenDota chat-wheel & ability dictionary updater
- [`dota_json/presets.py`](dota_json/presets.py) — Unified `Min-Max`, `Max`, `Min` presets & AI prompt generator
- [`samples/9165565247.json`](samples/9165565247.json) — Real match sample exported with `Min-Max` (`217.7 KB`)

## License

[MIT](LICENSE)
