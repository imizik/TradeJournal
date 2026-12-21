"""The expression recorder's scorecard: each alternative against the owner's contract, priced the same way.

Reads the recorder's own SQLite file (``app/engine/expression_recorder.py``); writes nothing. The scorecard itself is
``expression_recorder.scorecard``, which /proof also shows (GET /analytics/expressions). Personal: print it, do not
commit it.

Run from backend:
    python -m scripts.expression_scorecard [--db /path/to/expression_recorder.sqlite3]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from app.engine import expression_recorder as er


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", type=Path, default=None)
    args = parser.parse_args(argv)
    path = args.db or er.store_path()
    if not path.exists():
        raise SystemExit(f"no recorder file at {path}")
    print(json.dumps(er.scorecard(er.Store(path)), indent=2))


if __name__ == "__main__":
    sys.exit(main())
