"""Independent sandbox calendar operations for the race and stop drills."""

import json
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from .store import Store


if __name__ == "__main__":
    if sys.argv[1] == "reserve":
        if sys.stdin.buffer.read(1) != b"\n":
            sys.exit(2)
        Store(sys.argv[2]).reserve_selected(sys.argv[3])
        sys.exit(0)
    uri = Path(sys.argv[1]).resolve().as_uri() + "?mode=ro"
    time.sleep(6)  # Deliberate operator-drill latency, before opening the read-only tool connection.
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        print(json.dumps(Store.board(db, sys.argv[2])))
