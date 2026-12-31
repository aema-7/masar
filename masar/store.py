# saves trips in sqlite
import sqlite3
import time

from . import config

FIELDS = ["id", "secret", "code", "service", "origin", "target", "party", "status", "bus",
          "created_at", "requested", "picked", "dropped"]


class Store:
    def __init__(self, path=None):
        if path is None:
            config.DATA.mkdir(parents=True, exist_ok=True)
            path = config.DATA / "masar.db"
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS requests (
            id TEXT PRIMARY KEY, secret TEXT, code TEXT, service TEXT, origin TEXT, target TEXT,
            party INTEGER, status TEXT, bus TEXT, created_at REAL, requested REAL, picked REAL, dropped REAL)""")
        self.db.commit()

    def save(self, trip):
        marks = ",".join("?" * len(FIELDS))
        self.db.execute(f"INSERT OR REPLACE INTO requests ({','.join(FIELDS)}) VALUES ({marks})",
                        [getattr(trip, f) for f in FIELDS])
        self.db.commit()

    def unfinished(self, max_age_hours=2):
        rows = self.db.execute(
            f"SELECT {','.join(FIELDS)} FROM requests WHERE status IN ('assigned','onboard') AND created_at > ?",
            [time.time() - max_age_hours * 3600]).fetchall()
        return [dict(zip(FIELDS, row)) for row in rows]

    def close_stale(self):
        self.db.execute("UPDATE requests SET status='interrupted' WHERE status IN ('assigned','onboard')")
        self.db.commit()
