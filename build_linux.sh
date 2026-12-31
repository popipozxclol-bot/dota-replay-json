#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

VER="${1:-$(python3 -c 'import dota_json; print(dota_json.__version__)')}"
OUT_DIR="$ROOT_DIR/dist"
ARCHIVE_NAME="DotaReplayJSON-v${VER}-linux-x86_64.tar.gz"

python3 -m PyInstaller \
  --noconfirm \
  --clean \
  --onefile \
  --name "DotaReplayJSON" \
  --add-data "dota_json/data:dota_json/data" \
  --collect-all gem \
  --collect-all zstandard \
  --collect-all orjson \
  --collect-all certifi \
  --hidden-import tkinter \
  --hidden-import tkinter.ttk \
  --hidden-import tkinter.filedialog \
  --hidden-import tkinter.messagebox \
  --hidden-import PIL.Image \
  --hidden-import PIL.ImageDraw \
  --hidden-import PIL.ImageTk \
  --hidden-import pystray \
  --exclude-module kivy \
  app.py

chmod +x "$OUT_DIR/DotaReplayJSON"
"$OUT_DIR/DotaReplayJSON" --version
"$OUT_DIR/DotaReplayJSON" --help >/dev/null

if [ -f "$ROOT_DIR/samples/9165565247.json" ]; then
  TMP_DEC="$(mktemp -d)"
  "$OUT_DIR/DotaReplayJSON" --decode "$ROOT_DIR/samples/9165565247.json" --out "$TMP_DEC"
  test -f "$TMP_DEC/9165565247_decoded.json"
  rm -rf "$TMP_DEC"
fi

if command -v xvfb-run >/dev/null 2>&1; then
  timeout 6 xvfb-run -a "$OUT_DIR/DotaReplayJSON" --gui || [ $? -eq 124 ]
fi

PKG_DIR="$(mktemp -d)"
cp "$OUT_DIR/DotaReplayJSON" "$PKG_DIR/DotaReplayJSON"
chmod 755 "$PKG_DIR/DotaReplayJSON"
tar -C "$PKG_DIR" -czf "$OUT_DIR/$ARCHIVE_NAME" DotaReplayJSON
rm -rf "$PKG_DIR"

echo "Built & smoke-checked: $OUT_DIR/$ARCHIVE_NAME"
ls -lh "$OUT_DIR/$ARCHIVE_NAME"
