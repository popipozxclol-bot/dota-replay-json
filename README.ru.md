# Dota 2 Replay → Detailed JSON

[🇺🇸 English version (README.md)](README.md)

[![Build Android APK](https://github.com/popipozxclol-bot/dota-replay-json/actions/workflows/build-android-apk.yml/badge.svg)](https://github.com/popipozxclol-bot/dota-replay-json/actions/workflows/build-android-apk.yml)
[![CI Tests](https://github.com/popipozxclol-bot/dota-replay-json/actions/workflows/ci.yml/badge.svg)](https://github.com/popipozxclol-bot/dota-replay-json/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/popipozxclol-bot/dota-replay-json?include_prereleases&label=Release)](https://github.com/popipozxclol-bot/dota-replay-json/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Инструмент для **Windows (`.exe` / Desktop GUI / CLI)** и **Android (`.apk`, Kivy / Buildozer)**: по **ID матча Dota 2**, ссылке OpenDota / Dotabuff / Stratz или локальному файлу `.dem` / `.dem.bz2` / `.dem.zst` скачивает реплей, разбирает Source 2 пакеты через `gem-dota`, рассчитывает боевую и экономическую аналитику и сохраняет компактный self-describing JSON (**~150–220 КБ**, lossless `compact_v2`) для разбора нейросетью (ChatGPT / Claude / Gemini) или скриптами.

## Сравнение размеров (реальный матч `9165565247`, 20:02)

| Формат | Размер |
|---|---|
| Сырой `.dem` реплей | `45 467 117` байт (`43.4 МБ`) |
| **Пресет `Min-Max` (`compact_v2`, по умолчанию)** | **`222 962` байта (`217.7 КБ`)** |
| **Пресет `Минимум` (`--min`)** | **`104 044` байт (`101.6 КБ`)** |

👉 Посмотреть готовый файл прямо в репозитории: [`samples/9165565247.json`](samples/9165565247.json)

## Скриншот приложения (Windows Desktop GUI)

![Dota 2 Replay to Detailed JSON Desktop GUI](docs/screenshots/desktop_gui.png)

## Готовые сборки (v1.0)

Скачать готовые файлы можно на странице [Releases](https://github.com/popipozxclol-bot/dota-replay-json/releases/tag/v1.0):
- **`DotaReplayJSON-v1.0-win64.exe`** — автономный бинарник для Windows (GUI + CLI, Python не требуется)
- **`DotaReplayJSON-v1.0-android-arm64.apk`** — мобильное приложение под Android (`arm64-v8a`)
- **`DotaReplayJSON-v1.0-source.zip`** — архив исходного кода

## Идея для быстрого ИИ-разбора матча

1. Введите **ID матча** (или выберите `.dem`) и сохраните JSON в пресете `Min-Max` (`~150–220 КБ`).
2. Прикрепите полученный файл к **ChatGPT / Claude / Gemini** с промптом:
   > *«Ты — тренер Dota 2 высокого ранга. Прочитай секцию `_v2`, чтобы расшифровать все ключи и кортежи этого JSON-реплея. Разбери мой лайнинг (0–10 мин), тайминги предметов, эффективность обсерверов (`vis_sum`), позиционку и смерти в драках (`fights`) и главные ошибки по темпу.»*

## Ключевые возможности

- **Lossless v2 сжатие (Variant B, включено по умолчанию в `Min-Max`):** дельта-кодирование рядов (`dt`, `dnw`, `dhp`, `dmn`, `pg`), плоские 2D-координаты (`pg`, `mhp`, `mmn`), табличные кортежи событий, таблица частых строк (`$0`, `$1`, ...) и самоописывающая легенда `_v2` в начале JSON.
- **Строгий адаптивный шаг графиков (`1с` в драках и при угрозе ↔ `5с`/`6с`/`15с`/`60с` + RDP):** сохраняет 1-секундную точность в ключевых эпизодах и убирает лишние точки на спокойном фарме.
- **Полная аналитика матча:**
  - **Профиль и ранги:** `CDOTA_PlayerResource` из `.dem` + попрофильный фоллбэк OpenDota `players/{account_id}`, тиры Dota+, пати, роли, пик-ордер и MVP.
  - **Драки (`fights`):** хронология убийств и байбеков внутри каждой драки (`kills`, `buybacks` без ложных срабатываний от Aegis/Reincarnation), урон, хил, золотой и XP-свинг.
  - **Прегейм и обжективы:** `analysis.pregame` (стартовые закупки, смоки, варды, руны, стычки до горна), конверсия Рошанов, `analysis.smoke` со ссылками на `fight_index`.
  - **Вижн, вехи и события:** `vision_summary` (с точным временем деварда `killed_tick`), `key_item_timings`, поминутные вехи (`lh_t_min`, `dn_t_min`, `xp_t_min`, `total_hero_damage_t_min`), типы урона и источники золота/XP, `key_events`, обновление словарей из базы Valve (`--update-dict`).

## Декодирование `compact_v2` на Python

Если для своих скриптов или ботов нужны обычные длинные ключи и развёрнутые массивы — в репозитории лежит полный round-trip декодер [`dota_json/decoder.py`](dota_json/decoder.py) / [`examples/decode_v2.py`](examples/decode_v2.py) (и встроенная кнопка **«Декодировать v2...»** в GUI / флаг `--decode`):

```powershell
.\.venv\Scripts\python.exe app.py --decode samples/9165565247.json
# или автономно без установки пакета:
python examples/decode_v2.py samples/9165565247.json
```

## 3 единых пресета (Desktop GUI, Mobile и CLI)

1. **`Min-Max (стандарт)`** (`--minmax`, по умолчанию, ~150–220 КБ): адаптивные ряды + все аналитические блоки + Variant B lossless `compact_v2`.
2. **`Максимум (всё)`** (`--max`): полные посекундные ряды `1с`, сырой `combat_log`, события видимости, таймлайны боёв и без сжатия ключей.
3. **`Минимум (~100–140 КБ)`** (`--min` / `--ultra`): сверхлёгкий отчёт — `summary`, `match_profile`, компактные `fights`, `key_events`, `draft`, `disconnects`, ключевые тайминги, лайнинг, стадии и адаптивные ХП/мана без позиций, пингов и чата.

## Запуск из исходников и сборка (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Открыть графический интерфейс (Tkinter)
.\.venv\Scripts\python.exe app.py

# Разобрать матч через CLI (пресет Min-Max)
.\.venv\Scripts\python.exe app.py 9165565247

# Собрать автономный .exe
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

## Android-версия (Kivy / Buildozer APK)

Мобильный клиент ([`dota_json/mobile_gui.py`](dota_json/mobile_gui.py), точка входа [`main.py`](main.py)) использует pure-Python совместимый слой ([`dota_json/mobile_compat.py`](dota_json/mobile_compat.py)): встроенный Snappy-декомпрессор, фоллбэк `orjson → json`, рецепт Zstandard, SAF Document Picker и экспорт в `Download/DotaReplayJSON` через MediaStore.

- **GitHub Actions:** [`.github/workflows/build-android-apk.yml`](.github/workflows/build-android-apk.yml)
- **Локально на Windows через WSL2:** [`android/BuildAPK_WSL.bat`](android/BuildAPK_WSL.bat)
- **Под Linux / WSL:** `./android/build_apk.sh`

## Лицензия

[MIT](LICENSE)
