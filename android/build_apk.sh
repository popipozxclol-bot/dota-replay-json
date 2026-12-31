#!/usr/bin/env bash
set -euo pipefail

# Build Android APK inside Linux / WSL2 / GitHub Actions.
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${ANDROID_BUILD_DIR:-$HOME/.cache/dotareplay_android_build}"
SDK_DIR="$HOME/.buildozer/android/platform/android-sdk"

echo "[1/5] Preparing clean Android build directory at $BUILD_DIR..."
rm -rf "$BUILD_DIR/dota_json" "$BUILD_DIR/gem" "$BUILD_DIR/_vendor" "$BUILD_DIR/bin" "$BUILD_DIR/recipes"
mkdir -p "$BUILD_DIR"
cp "$ROOT_DIR/main.py" "$ROOT_DIR/buildozer.spec" "$BUILD_DIR/"
cp -r "$ROOT_DIR/dota_json" "$BUILD_DIR/"
if [ -d "$ROOT_DIR/android/recipes" ]; then
  cp -r "$ROOT_DIR/android/recipes" "$BUILD_DIR/recipes"
fi

echo "[2/5] Vendoring pure-Python gem-dota (without pandas/python-snappy/protoc-wheel-0)..."
(python3 -m pip install --no-deps --upgrade --break-system-packages --target "$BUILD_DIR/_vendor" "gem-dota>=0.15.0" 2>/dev/null \
  || python3 -m pip install --no-deps --upgrade --target "$BUILD_DIR/_vendor" "gem-dota>=0.15.0")
cp -r "$BUILD_DIR/_vendor/gem" "$BUILD_DIR/"
rm -rf "$BUILD_DIR/_vendor"
find "$BUILD_DIR" -type d -name "__pycache__" -exec rm -rf {} +

echo "[3/5] Pre-installing stable Android SDK (platforms;android-34 + build-tools;34.0.0)..."
# Avoid Buildozer 1.6.0 bugs:
#  1) sdkmanager path hardcoded to $SDK_DIR/tools/bin/sdkmanager
#  2) trying to fetch build-tools;38.0.0rc1 and failing
mkdir -p "$SDK_DIR"
SDKMGR=""
for cand in \
  "${ANDROID_HOME:-}/cmdline-tools/latest/bin/sdkmanager" \
  "/usr/local/lib/android/sdk/cmdline-tools/latest/bin/sdkmanager" \
  "$SDK_DIR/cmdline-tools/latest/bin/sdkmanager"; do
  if [ -n "$cand" ] && [ -x "$cand" ]; then
    SDKMGR="$cand"
    break
  fi
done

if [ -z "$SDKMGR" ]; then
  echo "Downloading Android commandlinetools..."
  TMP_CMD="$(mktemp -d)"
  curl -fsSL "https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip" -o "$TMP_CMD/cmdtools.zip"
  unzip -q "$TMP_CMD/cmdtools.zip" -d "$TMP_CMD"
  mkdir -p "$SDK_DIR/cmdline-tools"
  rm -rf "$SDK_DIR/cmdline-tools/latest"
  mv "$TMP_CMD/cmdline-tools" "$SDK_DIR/cmdline-tools/latest"
  rm -rf "$TMP_CMD"
  SDKMGR="$SDK_DIR/cmdline-tools/latest/bin/sdkmanager"
fi

if [ ! -d "$SDK_DIR/build-tools/34.0.0" ] || [ ! -d "$SDK_DIR/platforms/android-34" ] || [ ! -d "$SDK_DIR/platform-tools" ]; then
  yes | "$SDKMGR" --sdk_root="$SDK_DIR" --licenses >/dev/null || true
  "$SDKMGR" --sdk_root="$SDK_DIR" "platform-tools" "platforms;android-34" "build-tools;34.0.0"
fi

CMD_BIN="$(dirname "$SDKMGR")"
mkdir -p "$SDK_DIR/tools/bin"
cat > "$SDK_DIR/tools/bin/sdkmanager" <<EOF
#!/usr/bin/env bash
export ANDROID_HOME="$SDK_DIR"
export ANDROID_SDK_ROOT="$SDK_DIR"
exec "$SDKMGR" "\$@"
EOF
chmod +x "$SDK_DIR/tools/bin/sdkmanager"

if [ -x "$CMD_BIN/avdmanager" ]; then
  cat > "$SDK_DIR/tools/bin/avdmanager" <<EOF
#!/usr/bin/env bash
export ANDROID_HOME="$SDK_DIR"
export ANDROID_SDK_ROOT="$SDK_DIR"
exec "$CMD_BIN/avdmanager" "\$@"
EOF
  chmod +x "$SDK_DIR/tools/bin/avdmanager"
fi

echo "[4/5] Preparing python-for-android (_bz2 fix) and running Buildozer..."
P4A_DIR="$BUILD_DIR/.buildozer/android/platform/python-for-android"
if [ ! -d "$P4A_DIR/.git" ]; then
  mkdir -p "$(dirname "$P4A_DIR")"
  git clone -b master --single-branch https://github.com/kivy/python-for-android.git "$P4A_DIR"
fi
PY3_RECIPE="$P4A_DIR/pythonforandroid/recipes/python3/__init__.py"
if [ -f "$PY3_RECIPE" ] && grep -q "ac_cv_header_bzlib_h=no" "$PY3_RECIPE"; then
  python3 - "$PY3_RECIPE" <<'PY'
import sys
p = sys.argv[1]
txt = open(p, encoding="utf-8").read()
txt = txt.replace("'ac_cv_header_bzlib_h=no',", "# 'ac_cv_header_bzlib_h=no' disabled for libbz2")
open(p, "w", encoding="utf-8").write(txt)
PY
fi

# Ensure Android 14+ (targetSdkVersion 34) <service> declares foregroundServiceType="dataSync"
rm -rf "$BUILD_DIR"/.buildozer/android/platform/build-*/dists "$BUILD_DIR"/.buildozer/android/platform/build-*/build/venv
python3 - "$P4A_DIR" <<'PY'
from pathlib import Path
import re, sys

p4a_dir = Path(sys.argv[1])
templates = sorted(p4a_dir.rglob("AndroidManifest.tmpl.xml"))
total_patched = 0
for tmpl in templates:
    txt = tmpl.read_text(encoding="utf-8")
    if "<service" not in txt:
        continue
    new_txt, count = re.subn(
        r"<service\b(?![^>]*foregroundServiceType)([^>]*?)(/?)>",
        r'<service\1 android:foregroundServiceType="dataSync"\2>',
        txt,
        flags=re.DOTALL,
    )
    if count:
        tmpl.write_text(new_txt, encoding="utf-8")
        total_patched += count
        print(f"Patched {count} <service> tag(s) in {tmpl} with foregroundServiceType=dataSync")
    elif "foregroundServiceType" in txt:
        total_patched += 1
        print(f"Verified foregroundServiceType already present in {tmpl}")

if total_patched == 0:
    print(f"ERROR: No <service> tag found in any AndroidManifest.tmpl.xml under {p4a_dir}", file=sys.stderr)
    sys.exit(1)
PY

# Pin pure-Python-only versions for pip deps that recently added Android/manylinux wheels
cat > "$BUILD_DIR/p4a-constraints.txt" <<'EOF'
charset-normalizer==3.4.4
chardet==5.2.0
EOF
export PIP_CONSTRAINT="$BUILD_DIR/p4a-constraints.txt"
export ANDROID_HOME="$SDK_DIR"
export ANDROID_SDK_ROOT="$SDK_DIR"
cd "$BUILD_DIR"
buildozer -v android debug

echo "[5/5] Copying APK to $ROOT_DIR/bin/..."
mkdir -p "$ROOT_DIR/bin"
cp "$BUILD_DIR"/bin/*.apk "$ROOT_DIR/bin/"
ls -lh "$ROOT_DIR"/bin/*.apk
