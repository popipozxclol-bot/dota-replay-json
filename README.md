# Dota 2 Replay → Detailed JSON

[![Build Android APK](https://github.com/popipozxclol-bot/dota-replay-json/actions/workflows/build-android-apk.yml/badge.svg)](https://github.com/popipozxclol-bot/dota-replay-json/actions/workflows/build-android-apk.yml)
[![Release v1.0](https://img.shields.io/github/v/release/popipozxclol-bot/dota-replay-json?label=Release)](https://github.com/popipozxclol-bot/dota-replay-json/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Инструмент для **Windows (`.exe` / Desktop GUI / CLI)** и **Android (`.apk`, Kivy / Buildozer)**: по **ID матча Dota 2**, ссылке OpenDota / Dotabuff / Stratz или локальному файлу `.dem` / `.dem.bz2` / `.dem.zst` скачивает реплей, разбирает Source 2 пакеты через `gem-dota`, рассчитывает боевую и экономическую аналитику и сохраняет компактный self-describing JSON (lossless `compact_v2`) для разбора ИИ или скриптами.

## Готовые сборки (v1.0)

Скачать готовые файлы можно на странице [Releases](https://github.com/popipozxclol-bot/dota-replay-json/releases/tag/v1.0):
- **`DotaReplayJSON-v1.0-win64.exe`** — автономный бинарник для Windows (GUI + CLI, Python не требуется)
- **`DotaReplayJSON-v1.0-android-arm64.apk`** — мобильное приложение под Android (`arm64-v8a`)
- **`DotaReplayJSON-v1.0-source.zip`** — архив исходного кода

## Ключевые возможности

- **Lossless v2 сжатие (Variant B, включено по умолчанию в `Min-Max`)**:
  - Обычный матч ужимается до **~150–220 КБ** без потери фактов (против ~2–4 МБ без оптимизации и ~1–2 МБ в сыром OpenDota API).
  - Дельта-кодирование рядов (`dt`, `dnw`, `dhp`, `dmn`, `pg`), плоские 2D-координаты (`pg`, `mhp`, `mmn`), табличные кортежи событий (`pings`, `ab_pings`, `wards`, `runes`, `chat`, `cw`, `key_ev`, `k_log`, `buys`, `ab_bld`, `obs_w`, `key_it` и др.), таблица частых строк (`$0`, `$1`, ...) и самоописывающая легенда `_v2` в начале JSON.
- **Строгий адаптивный шаг графиков (`1с` в драках и при угрозе ↔ `5с`/`6с`/`15с`/`60с` + RDP)**: сохраняет 1-секундную точность в ключевых эпизодах и убирает избыточные точки на спокойном фарме.
- **Полная аналитика матча**:
  - **Профиль и ранги**: чтение `CDOTA_PlayerResource` из `.dem` + попрофильный фоллбэк OpenDota `players/{account_id}`, тиры Dota+, пати, роли, пик-ордер, очереди и MVP/accolades.
  - **Драки (`fights`)**: хронология убийств и байбеков внутри каждой драки (`kills`, `buybacks` с фильтрацией Aegis / Reincarnation), участие, урон, хил, золотой и XP-свинг.
  - **Прегейм и обжективы**: `analysis.pregame` (стартовые закупки, смоки, варды, руны, стычки до горна), конверсия Рошанов, `analysis.smoke` со ссылками на `fight_index` без дублирования.
  - **Вижн, вехи и события**: `vision_summary` (`ward_vision_impact` с точным временем деварда), `key_item_timings`, поминутные вехи (`lh_t_min`, `dn_t_min`, `xp_t_min`, `total_hero_damage_t_min`), типы урона и источники золота/XP, `key_events`, словарь фраз колеса чата `chat_wheel_dict` и обновление словарей из базы Valve (`--update-dict`).

## 3 единых пресета (Desktop GUI, Mobile и CLI)

1. **`Min-Max (стандарт)`** (`--minmax`, по умолчанию, ~150–220 КБ): адаптивные ряды + все аналитические блоки + Variant B lossless `compact_v2`.
2. **`Максимум (всё)`** (`--max`): полные посекундные ряды `1с`, сырой `combat_log`, события видимости, таймлайны боёв и без сжатия ключей.
3. **`Минимум (~140 КБ)`** (`--min` / `--ultra`): сверхлёгкий отчёт — `summary`, `match_profile`, компактные `fights`, `key_events`, `draft`, `disconnects`, ключевые тайминги, лайнинг, стадии и адаптивные ХП/мана без позиций, пингов и чата.

## Запуск из исходников (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Открыть графический интерфейс (Tkinter)
.\.venv\Scripts\python.exe app.py

# Разобрать матч через CLI (пресет Min-Max)
.\.venv\Scripts\python.exe app.py 9165565247
```

Или двойным кликом по [DotaReplayJSON.bat](DotaReplayJSON.bat).

### Основные флаги CLI

- `--minmax` (по умолчанию), `--max`, `--min` (`--ultra`) — пресет экспорта
- `--interval {1,5,10,30,60}` — фиксированный шаг графиков (отключает адаптивный шаг)
- `--no-compact-v2`, `--no-adaptive-series`, `--no-grid`, `--no-delta-pos`, `--no-slim-fights`, `--no-compact-tuples`, `--no-dedup` — отключение отдельных этапов оптимизации
- `--no-fight-kills`, `--no-minute-milestones`, `--no-player-breakdowns`, `--no-key-events`, `--no-match-profile`, `--no-ranks`, `--no-vision-summary` — отключение конкретных блоков (и парные флаги без `--no-` поверх `--min`)
- `--compress {none,gzip,zstd}`, `--out <папка>`, `--pretty`, `--delete-dem`, `--update-dict`, `--gui`

### Сборка `.exe` (Windows)

```powershell
.\build_exe.ps1
```

Готовый бинарник появится в `dist\DotaReplayJSON.exe`. Кэш реплеев и обновляемые словари для автономного `.exe` хранятся в `%LOCALAPPDATA%\DotaReplayJSON`.

## Android-версия (Kivy / Buildozer APK)

Мобильный клиент ([dota_json/mobile_gui.py](dota_json/mobile_gui.py), точка входа [main.py](main.py)) использует pure-Python совместимый слой ([dota_json/mobile_compat.py](dota_json/mobile_compat.py)): встроенный Snappy-декомпрессор, фоллбэк `orjson → json`, опциональный рецепт Zstandard, SAF Document Picker и публикацию JSON в `Download/DotaReplayJSON` через MediaStore.

### Сборка APK
- **GitHub Actions:** workflow [build-android-apk.yml](.github/workflows/build-android-apk.yml) автоматически собирает debug APK под `arm64-v8a` и сохраняет его в Artifacts.
- **Локально на Windows через WSL2 + Ubuntu:** запустите [android/BuildAPK_WSL.bat](android/BuildAPK_WSL.bat).
- **Под Linux / WSL:**
  ```bash
  chmod +x android/build_apk.sh
  ./android/build_apk.sh
  ```

## Структура проекта

- [app.py](app.py) — единая точка входа CLI / Desktop GUI
- [main.py](main.py) — точка входа Android Kivy-приложения
- [dota_json/parser_engine.py](dota_json/parser_engine.py) — Source 2 парсинг (`gem-dota`) и сборка JSON
- [dota_json/analytics.py](dota_json/analytics.py) — аналитика боёв, вижна, прегейма, профилей и событий
- [dota_json/adaptive.py](dota_json/adaptive.py) — адаптивное сэмплирование и RDP/контекстная фильтрация
- [dota_json/slimmer.py](dota_json/slimmer.py) & [dota_json/compact_v2.py](dota_json/compact_v2.py) — табличное и Variant B lossless сжатие
- [dota_json/fetcher.py](dota_json/fetcher.py) — скачивание реплеев Valve CDN и запрос рангов OpenDota
- [dota_json/dict_updater.py](dota_json/dict_updater.py) — обновление словарей фраз и способностей из Valve/OpenDota
- [dota_json/presets.py](dota_json/presets.py) — единые пресеты `Min-Max`, `Максимум`, `Минимум`
- [dota_json/gui.py](dota_json/gui.py) & [dota_json/mobile_gui.py](dota_json/mobile_gui.py) — десктопный и мобильный интерфейсы

## Лицензия

[MIT](LICENSE)
