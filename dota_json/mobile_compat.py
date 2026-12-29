"""Android & pure-Python compatibility helpers (Snappy fallback, paths, runtime detection)."""

from __future__ import annotations

import ctypes
import json
import os
import sys
import types
from pathlib import Path
from typing import Any


def is_android() -> bool:
    """Return True when running inside a Python-for-Android / Kivy Android environment."""
    return "ANDROID_ARGUMENT" in os.environ or "ANDROID_PRIVATE" in os.environ or hasattr(
        sys, "getandroidapilevel"
    )


def _windows_known_downloads_dir() -> Path | None:
    """Resolve Windows Known Folder Downloads path (handles OneDrive/custom redirection)."""
    if os.name != "nt":
        return None
    try:
        import uuid

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_uint32),
                ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        fid = _GUID.from_buffer_copy(uuid.UUID("{374DE290-123F-4565-9164-39C4925E467B}").bytes_le)
        p_path = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(p_path))
        try:
            if hr == 0 and p_path.value:
                return Path(p_path.value)
        finally:
            if p_path.value:
                ctypes.windll.ole32.CoTaskMemFree(p_path)
    except Exception:
        pass
    return None


def get_default_downloads_dir() -> Path:
    """Return a writable exports/Downloads directory on desktop or Android."""
    if is_android():
        # Android <= 9 (or devices with legacy write access) can write directly to Download/DotaReplayJSON
        android_dl = Path("/storage/emulated/0/Download/DotaReplayJSON")
        if _is_dir_writable(android_dl):
            return android_dl
        # Scoped-storage fallback (Android 10+): app-specific external files dir, always writable
        ext_dir = _get_android_external_exports_dir()
        if ext_dir is not None and _is_dir_writable(ext_dir):
            return ext_dir
        priv_dir = Path(os.environ.get("ANDROID_PRIVATE") or Path.home()) / "exports"
        priv_dir.mkdir(parents=True, exist_ok=True)
        return priv_dir
    win_dl = _windows_known_downloads_dir()
    if win_dl is not None and win_dl.exists():
        return win_dl
    return Path.home() / "Downloads"


def _is_dir_writable(path: Path) -> bool:
    """Verify directory creation and actual write access (Android 11+ scoped storage guard)."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_probe.tmp"
        probe.write_bytes(b"")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _get_android_external_exports_dir() -> Path | None:
    """Return Android Context.getExternalFilesDir('exports') when pyjnius is available."""
    if not is_android():
        return None
    try:
        from jnius import autoclass  # type: ignore[import-not-found]

        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        act = PythonActivity.mActivity
        if act is None:
            return None
        ext = act.getExternalFilesDir("exports")
        if ext is not None:
            return Path(str(ext.getAbsolutePath()))
    except Exception:
        pass
    return None


def _get_frozen_app_dir() -> Path:
    """Return persistent writable user data dir for PyInstaller frozen desktop builds."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "DotaReplayJSON"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_writable_data_dir() -> Path:
    """Return directory for updated dictionary JSON files (Android- & PyInstaller-safe)."""
    bundled = Path(__file__).resolve().parent / "data"
    if is_android():
        priv = Path(os.environ.get("ANDROID_PRIVATE") or Path.home()) / "user_dicts"
        try:
            priv.mkdir(parents=True, exist_ok=True)
            return priv
        except OSError:
            pass
    if getattr(sys, "frozen", False):
        target = _get_frozen_app_dir() / "user_dicts"
        try:
            target.mkdir(parents=True, exist_ok=True)
            return target
        except OSError:
            pass
    return bundled


def resolve_data_file(filename: str) -> Path:
    """Resolve dictionary JSON file, preferring user-updated override over bundled copy."""
    if is_android() or getattr(sys, "frozen", False):
        override = get_writable_data_dir() / filename
        if override.exists():
            return override
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass_file = Path(getattr(sys, "_MEIPASS")) / "dota_json" / "data" / filename
        if meipass_file.exists():
            return meipass_file
    return Path(__file__).resolve().parent / "data" / filename


def get_settings_path() -> Path:
    """Return portable persistent ``settings.json`` path across Android, PyInstaller EXE, and desktop."""
    if is_android():
        base = Path(os.environ.get("ANDROID_PRIVATE") or Path.home())
    elif getattr(sys, "frozen", False):
        base = _get_frozen_app_dir()
    else:
        base = Path.home() / ".config" / "dota_replay_json"
    base.mkdir(parents=True, exist_ok=True)
    return base / "settings.json"


def load_user_settings() -> dict[str, Any]:
    """Load persisted UI settings and recent match history cleanly."""
    path = get_settings_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_user_settings(settings: dict[str, Any]) -> None:
    """Persist UI settings atomically without crashing on read-only paths."""
    path = get_settings_path()
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)


def publish_to_android_downloads(local_path: Path) -> str | None:
    """Copy exported file into public Android Downloads via MediaStore (API 29+) and return content:// URI."""
    if not is_android() or not local_path.exists():
        return None
    try:
        if local_path.resolve().parent == Path("/storage/emulated/0/Download/DotaReplayJSON"):
            return None
    except OSError:
        pass
    try:
        from jnius import autoclass  # type: ignore[import-not-found]

        BuildVersion = autoclass("android.os.Build$VERSION")
        if int(BuildVersion.SDK_INT) < 29:
            return None

        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        MediaStoreDownloads = autoclass("android.provider.MediaStore$Downloads")
        MediaColumns = autoclass("android.provider.MediaStore$MediaColumns")
        ContentValues = autoclass("android.content.ContentValues")
        Environment = autoclass("android.os.Environment")

        act = PythonActivity.mActivity
        if act is None:
            return None
        resolver = act.getContentResolver()

        if local_path.name.endswith(".gz"):
            mime = "application/gzip"
        elif local_path.name.endswith(".zst"):
            mime = "application/zstd"
        else:
            mime = "application/json"
        values = ContentValues()
        values.put(MediaColumns.DISPLAY_NAME, local_path.name)
        values.put(MediaColumns.MIME_TYPE, mime)
        values.put(MediaColumns.RELATIVE_PATH, f"{Environment.DIRECTORY_DOWNLOADS}/DotaReplayJSON")
        values.put(MediaColumns.IS_PENDING, 1)

        collection = MediaStoreDownloads.EXTERNAL_CONTENT_URI
        uri = resolver.insert(collection, values)
        if uri is None:
            return None

        try:
            Files = autoclass("java.nio.file.Files")
            Paths = autoclass("java.nio.file.Paths")
            out_stream = resolver.openOutputStream(uri)
            if out_stream is None:
                resolver.delete(uri, None, None)
                return None
            try:
                Files.copy(Paths.get(str(local_path)), out_stream)
                out_stream.flush()
            finally:
                out_stream.close()

            done_values = ContentValues()
            done_values.put(MediaColumns.IS_PENDING, 0)
            resolver.update(uri, done_values, None, None)
            return str(uri.toString())
        except Exception:
            try:
                resolver.delete(uri, None, None)
            except Exception:
                pass
            return None
    except Exception:
        return None


def open_android_document_picker(
    cache_dir: Path,
    on_picked: object,
    on_error: object,
) -> bool:
    """Launch Android SAF system file picker (ACTION_OPEN_DOCUMENT) and copy chosen file into cache_dir."""
    if not is_android():
        return False
    try:
        import threading
        from android import activity  # type: ignore[import-not-found]
        from jnius import autoclass  # type: ignore[import-not-found]

        Intent = autoclass("android.content.Intent")
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        OpenableColumns = autoclass("android.provider.OpenableColumns")

        REQUEST_CODE = 42091

        def _query_display_name(resolver: object, uri: object) -> str:
            cursor = None
            try:
                cursor = resolver.query(uri, None, None, None, None)
                if cursor is not None and cursor.moveToFirst():
                    idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if idx >= 0:
                        name = cursor.getString(idx)
                        if name:
                            return Path(str(name)).name
            except Exception:
                pass
            finally:
                if cursor is not None:
                    try:
                        cursor.close()
                    except Exception:
                        pass
            return f"picked_{int(os.getpid())}.dem"

        def _on_result(request_code: int, result_code: int, intent: object) -> None:
            if request_code != REQUEST_CODE:
                return
            try:
                activity.unbind(on_activity_result=_on_result)
            except Exception:
                pass
            if result_code != -1 or intent is None:
                return
            uri = intent.getData()
            if uri is None:
                return

            def _copy_worker() -> None:
                tmp: Path | None = None
                try:
                    act = PythonActivity.mActivity
                    resolver = act.getContentResolver()
                    raw_name = _query_display_name(resolver, uri).replace("\\", "/").split("/")[-1].strip()
                    name = raw_name.lstrip(".") or f"picked_{int(os.getpid())}"
                    if not name.lower().endswith((".dem", ".bz2", ".zst")):
                        name = f"{name}.dem"
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    dest = cache_dir / name
                    if dest.exists():
                        stem = dest.stem
                        sfx = dest.suffix
                        idx = 1
                        while (cache_dir / f"{stem}_{idx}{sfx}").exists():
                            idx += 1
                        dest = cache_dir / f"{stem}_{idx}{sfx}"
                    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
                    in_stream = resolver.openInputStream(uri)
                    if in_stream is None:
                        raise OSError("Не удалось открыть выбранный файл через Android ContentResolver.")
                    BuildVersion = autoclass("android.os.Build$VERSION")
                    if int(BuildVersion.SDK_INT) >= 26:
                        Files = autoclass("java.nio.file.Files")
                        Paths = autoclass("java.nio.file.Paths")
                        StandardCopyOption = autoclass("java.nio.file.StandardCopyOption")
                        try:
                            Files.copy(in_stream, Paths.get(str(tmp)), StandardCopyOption.REPLACE_EXISTING)
                        finally:
                            in_stream.close()
                    else:
                        Channels = autoclass("java.nio.channels.Channels")
                        FileOutputStream = autoclass("java.io.FileOutputStream")
                        src_ch = Channels.newChannel(in_stream)
                        fos = FileOutputStream(str(tmp))
                        dst_ch = fos.getChannel()
                        try:
                            pos = 0
                            while True:
                                copied = dst_ch.transferFrom(src_ch, pos, 8 * 1024 * 1024)
                                if copied <= 0:
                                    break
                                pos += copied
                        finally:
                            try:
                                dst_ch.close()
                            except Exception:
                                pass
                            try:
                                fos.close()
                            except Exception:
                                pass
                            try:
                                src_ch.close()
                            except Exception:
                                pass
                            try:
                                in_stream.close()
                            except Exception:
                                pass
                    if not tmp.exists() or tmp.stat().st_size == 0:
                        tmp.unlink(missing_ok=True)
                        raise OSError("Выбранный файл оказался пустым (0 байт).")
                    tmp.replace(dest)
                    on_picked(str(dest))  # type: ignore[operator]
                except Exception as exc:
                    if tmp is not None:
                        tmp.unlink(missing_ok=True)
                    on_error(str(exc))  # type: ignore[operator]

            threading.Thread(target=_copy_worker, daemon=True).start()

        activity.bind(on_activity_result=_on_result)
        intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
        intent.addCategory(Intent.CATEGORY_OPENABLE)
        intent.setType("*/*")
        try:
            PythonActivity.mActivity.startActivityForResult(intent, REQUEST_CODE)
        except Exception:
            try:
                activity.unbind(on_activity_result=_on_result)
            except Exception:
                pass
            raise
        return True
    except Exception:
        return False


def get_default_cache_dir() -> Path:
    """Return writable replay cache directory on desktop, frozen EXE, or Android."""
    if is_android():
        base = Path(os.environ.get("ANDROID_PRIVATE") or Path.home()) / "replays_cache"
        base.mkdir(parents=True, exist_ok=True)
        return base
    if getattr(sys, "frozen", False):
        base = _get_frozen_app_dir() / "replays_cache"
        base.mkdir(parents=True, exist_ok=True)
        return base
    return Path(__file__).resolve().parent.parent / "replays_cache"


class PureSnappyUncompressError(Exception):
    """Fallback exception matching ``snappy.UncompressError``."""


def snappy_decompress_pure(data: bytes | bytearray | memoryview) -> bytes:
    """Pure-Python Snappy block decompressor compatible with ``gem`` Source 2 frames."""
    buf = memoryview(data)
    n = len(buf)
    if n == 0:
        raise PureSnappyUncompressError("empty Snappy input")

    pos = 0
    uncompressed_len = 0
    shift = 0
    while True:
        if pos >= n:
            raise PureSnappyUncompressError("truncated Snappy length varint")
        b = buf[pos]
        pos += 1
        uncompressed_len |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
        if shift >= 35:
            raise PureSnappyUncompressError("overflow in Snappy length varint")

    out = bytearray()
    while pos < n:
        tag = buf[pos]
        pos += 1
        kind = tag & 0x03
        if kind == 0:
            lit_m1 = tag >> 2
            if lit_m1 < 60:
                lit_len = lit_m1 + 1
            else:
                extra = lit_m1 - 59
                if pos + extra > n:
                    raise PureSnappyUncompressError("truncated Snappy literal length")
                lit_len = int.from_bytes(buf[pos : pos + extra], "little") + 1
                pos += extra
            if pos + lit_len > n:
                raise PureSnappyUncompressError("truncated Snappy literal payload")
            out.extend(buf[pos : pos + lit_len])
            pos += lit_len
            continue

        if kind == 1:
            if pos >= n:
                raise PureSnappyUncompressError("truncated Snappy 1-byte copy offset")
            copy_len = ((tag >> 2) & 0x07) + 4
            offset = ((tag & 0xE0) << 3) | buf[pos]
            pos += 1
        elif kind == 2:
            if pos + 2 > n:
                raise PureSnappyUncompressError("truncated Snappy 2-byte copy offset")
            copy_len = (tag >> 2) + 1
            offset = buf[pos] | (buf[pos + 1] << 8)
            pos += 2
        else:
            if pos + 4 > n:
                raise PureSnappyUncompressError("truncated Snappy 4-byte copy offset")
            copy_len = (tag >> 2) + 1
            offset = int.from_bytes(buf[pos : pos + 4], "little")
            pos += 4

        cur_len = len(out)
        if offset <= 0 or offset > cur_len:
            raise PureSnappyUncompressError(f"invalid Snappy copy offset={offset} at out_len={cur_len}")
        if copy_len <= offset:
            start = cur_len - offset
            out.extend(out[start : start + copy_len])
        else:
            start = cur_len - offset
            remaining = copy_len
            while remaining > 0:
                avail = len(out) - start
                take = remaining if remaining < avail else avail
                out.extend(out[start : start + take])
                remaining -= take

    if len(out) != uncompressed_len:
        raise PureSnappyUncompressError(
            f"Snappy length mismatch: expected {uncompressed_len}, got {len(out)}"
        )
    return bytes(out)


def _install_bz2_shim_if_needed() -> None:
    """Install ctypes-backed ``bz2`` shim using ``libbz2.so`` if CPython ``_bz2`` wasn't built."""
    if "bz2" in sys.modules:
        return
    try:
        import bz2  # noqa: F401
        return
    except ImportError:
        pass

    import ctypes

    lib = None
    cands: list[str] = ["libbz2.so", "libbz2.so.1.0", "libbz2.so.1"]
    if is_android():
        try:
            from jnius import autoclass  # type: ignore[import-not-found]

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            act = PythonActivity.mActivity
            if act is not None:
                nlib = str(act.getApplicationInfo().nativeLibraryDir)
                cands = [f"{nlib}/libbz2.so", *cands]
        except Exception:
            pass
    for cand in cands:
        try:
            lib = ctypes.CDLL(cand)
            break
        except OSError:
            continue
    if lib is None:
        shim = types.ModuleType("bz2")

        class _UnavailableBZ2Decompressor:
            def __init__(self, *args: object, **kwargs: object) -> None:
                raise RuntimeError("Декомпрессия bzip2 недоступна в этой сборке.")

            def decompress(self, data: bytes) -> bytes:
                raise RuntimeError("Декомпрессия bzip2 недоступна в этой сборке.")

        def _unavailable_decompress(data: bytes) -> bytes:
            raise RuntimeError("Декомпрессия bzip2 недоступна в этой сборке.")

        shim.BZ2Decompressor = _UnavailableBZ2Decompressor  # type: ignore[attr-defined]
        shim.decompress = _unavailable_decompress  # type: ignore[attr-defined]
        sys.modules["bz2"] = shim
        return

    class _BZStream(ctypes.Structure):
        _fields_ = [
            ("next_in", ctypes.c_void_p),
            ("avail_in", ctypes.c_uint),
            ("total_in_lo32", ctypes.c_uint),
            ("total_in_hi32", ctypes.c_uint),
            ("next_out", ctypes.c_void_p),
            ("avail_out", ctypes.c_uint),
            ("total_out_lo32", ctypes.c_uint),
            ("total_out_hi32", ctypes.c_uint),
            ("state", ctypes.c_void_p),
            ("bzalloc", ctypes.c_void_p),
            ("bzfree", ctypes.c_void_p),
            ("opaque", ctypes.c_void_p),
        ]

    lib.BZ2_bzDecompressInit.argtypes = [ctypes.POINTER(_BZStream), ctypes.c_int, ctypes.c_int]
    lib.BZ2_bzDecompressInit.restype = ctypes.c_int
    lib.BZ2_bzDecompress.argtypes = [ctypes.POINTER(_BZStream)]
    lib.BZ2_bzDecompress.restype = ctypes.c_int
    lib.BZ2_bzDecompressEnd.argtypes = [ctypes.POINTER(_BZStream)]
    lib.BZ2_bzDecompressEnd.restype = ctypes.c_int

    _BZ_OK = 0
    _BZ_STREAM_END = 4

    class _BZ2Decompressor:
        def __init__(self) -> None:
            self._strm = _BZStream()
            rc = lib.BZ2_bzDecompressInit(ctypes.byref(self._strm), 0, 0)
            if rc != _BZ_OK:
                raise OSError(f"BZ2_bzDecompressInit failed: {rc}")
            self.eof = False
            self._ended = False
            self.unused_data = b""

        def decompress(self, data: bytes | bytearray | memoryview, max_length: int = -1) -> bytes:
            if self.eof:
                raise EOFError("End of stream already reached")
            raw = bytes(data)
            if not raw:
                return b""
            in_buf = ctypes.create_string_buffer(raw, len(raw))
            self._strm.next_in = ctypes.cast(in_buf, ctypes.c_void_p).value
            self._strm.avail_in = len(raw)

            out_chunks: list[bytes] = []
            chunk_size = 262144
            out_buf = ctypes.create_string_buffer(chunk_size)
            out_addr = ctypes.cast(out_buf, ctypes.c_void_p).value

            while self._strm.avail_in > 0 and not self.eof:
                self._strm.next_out = out_addr
                self._strm.avail_out = chunk_size
                rc = lib.BZ2_bzDecompress(ctypes.byref(self._strm))
                produced = chunk_size - self._strm.avail_out
                if produced > 0:
                    out_chunks.append(out_buf.raw[:produced])
                if rc == _BZ_STREAM_END:
                    self.eof = True
                    left = self._strm.avail_in
                    if left > 0:
                        self.unused_data = raw[len(raw) - left :]
                    self._finish()
                    break
                if rc != _BZ_OK:
                    self._finish()
                    raise OSError(f"Invalid bzip2 stream (code {rc})")
                if produced == 0 and self._strm.avail_in > 0:
                    break
            return b"".join(out_chunks)

        def _finish(self) -> None:
            if not self._ended:
                self._ended = True
                lib.BZ2_bzDecompressEnd(ctypes.byref(self._strm))

        def __del__(self) -> None:
            try:
                self._finish()
            except Exception:
                pass

    def _decompress_bytes(data: bytes | bytearray | memoryview) -> bytes:
        dec = _BZ2Decompressor()
        try:
            out = dec.decompress(data)
            if not dec.eof:
                raise EOFError("Compressed bzip2 stream ended before EOF")
            return out
        finally:
            dec._finish()

    shim = types.ModuleType("bz2")
    shim.BZ2Decompressor = _BZ2Decompressor  # type: ignore[attr-defined]
    shim.decompress = _decompress_bytes  # type: ignore[attr-defined]
    sys.modules["bz2"] = shim


def install_mobile_compat() -> None:
    """Install Android SSL cert paths, ``bz2`` fallback, and pure-Python ``snappy`` shim."""
    try:
        import certifi

        ca_bundle = certifi.where()
        if ca_bundle:
            os.environ.setdefault("SSL_CERT_FILE", ca_bundle)
            os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_bundle)
    except Exception:
        pass

    _install_bz2_shim_if_needed()

    if "snappy" in sys.modules:
        return
    try:
        import snappy  # noqa: F401
    except ImportError:
        shim = types.ModuleType("snappy")
        shim.UncompressError = PureSnappyUncompressError  # type: ignore[attr-defined]
        shim.decompress = snappy_decompress_pure  # type: ignore[attr-defined]
        shim.uncompress = snappy_decompress_pure  # type: ignore[attr-defined]
        sys.modules["snappy"] = shim
