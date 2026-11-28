"""Read-only tool used to prove that an in-flight calendar call can be killed."""

import json
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from .store import Store


if __name__ == "__main__":
    uri = Path(sys.argv[1]).resolve().as_uri() + "?mode=ro"
    time.sleep(6)  # Deliberate operator-drill latency, before opening the read-only tool connection.
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        print(json.dumps(Store.board(db, sys.argv[2])))
