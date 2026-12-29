"""Standalone CLI wrapper for ``dota_json.decoder.decode_compact_v2``."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dota_json.decoder import decode_compact_v2, main  # noqa: E402, F401

if __name__ == "__main__":
    raise SystemExit(main())
