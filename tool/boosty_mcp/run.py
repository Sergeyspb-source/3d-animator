"""Entry point that works with `python -I run.py ...` (isolated mode: no PYTHONPATH, no user site)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from boosty_mcp.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
