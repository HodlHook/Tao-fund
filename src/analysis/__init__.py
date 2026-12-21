"""Load project .env into os.environ (no extra dependency)."""
import os as _os
from pathlib import Path as _Path

_env = _Path(__file__).resolve().parents[2] / ".env"
if _env.exists():
    for _line in _env.read_text().splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            _os.environ.setdefault(_k.strip(), _v.strip().strip("\"'"))
