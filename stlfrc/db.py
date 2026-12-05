"""SQLite storage shared by the listener (writes) and the web app (reads)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY,
    system TEXT NOT NULL,
    area TEXT NOT NULL,
    address TEXT,
    municipality TEXT,
    lat REAL,
    lon REAL,
    type TEXT NOT NULL DEFAULT 'Fire dispatch',
    level INTEGER NOT NULL DEFAULT 1,
    flags TEXT NOT NULL DEFAULT '[]',
    units TEXT NOT NULL DEFAULT '[]',
    first_time REAL NOT NULL,
    last_time REAL NOT NULL,
    alerted_level INTEGER NOT NULL DEFAULT 0,
    alerted_flags TEXT NOT NULL DEFAULT '[]',
    responses TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS incidents_last ON incidents(last_time);

CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY,
    system TEXT NOT NULL,
    area TEXT NOT NULL,
    talkgroup INTEGER NOT NULL,
    tg_name TEXT NOT NULL,
    start_time REAL NOT NULL,
    length REAL NOT NULL DEFAULT 0,
    audio TEXT,
    transcript TEXT NOT NULL DEFAULT '',
    address TEXT,
    rules TEXT NOT NULL DEFAULT '[]',
    incident_id INTEGER REFERENCES incidents(id)
);
CREATE INDEX IF NOT EXISTS calls_incident ON calls(incident_id);
CREATE INDEX IF NOT EXISTS calls_time ON calls(start_time);

CREATE TABLE IF NOT EXISTS geocache (
    query TEXT PRIMARY KEY,
    lat REAL,
    lon REAL,
    matched TEXT,
    ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

JSON_FIELDS = ("flags", "units", "alerted_flags", "responses", "rules")


def _encode(fields: dict) -> dict:
    """JSON-encode list/set values (sets are sorted so output is stable)."""
    out = {}
    for k, v in fields.items():
        if isinstance(v, set):
            v = json.dumps(sorted(v))
        elif isinstance(v, (list, dict)):
            v = json.dumps(v)
        out[k] = v
    return out


def _row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for f in JSON_FIELDS:
        if f in d and isinstance(d[f], str):
            d[f] = json.loads(d[f])
    return d


class DB:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    # -- generic helpers ---------------------------------------------------
    def _exec(self, sql: str, args=()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def _all(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [_row(r) for r in self.conn.execute(sql, args).fetchall()]

    def _one(self, sql: str, args=()) -> dict | None:
        with self.lock:
            return _row(self.conn.execute(sql, args).fetchone())

    # -- incidents ---------------------------------------------------------
    def create_incident(self, **f) -> int:
        f = _encode(f)
        cols = ", ".join(f)
        qs = ", ".join("?" for _ in f)
        return self._exec(f"INSERT INTO incidents ({cols}) VALUES ({qs})", tuple(f.values())).lastrowid

    def update_incident(self, incident_id: int, **f) -> None:
        if not f:
            return
        f = _encode(f)
        sets = ", ".join(f"{k} = ?" for k in f)
        self._exec(f"UPDATE incidents SET {sets} WHERE id = ?", (*f.values(), incident_id))

    def get_incident(self, incident_id: int) -> dict | None:
        return self._one("SELECT * FROM incidents WHERE id = ?", (incident_id,))

    def incidents_since(self, since: float) -> list[dict]:
        return self._all("SELECT * FROM incidents WHERE last_time >= ? ORDER BY last_time DESC", (since,))

    def last_change(self) -> float:
        r = self._one("SELECT MAX(last_time) AS t FROM incidents")
        return (r or {}).get("t") or 0.0

    # -- calls -------------------------------------------------------------
    def add_call(self, **f) -> int:
        f = _encode(f)
        cols = ", ".join(f)
        qs = ", ".join("?" for _ in f)
        return self._exec(f"INSERT INTO calls ({cols}) VALUES ({qs})", tuple(f.values())).lastrowid

    def set_call_incident(self, call_id: int, incident_id: int) -> None:
        self._exec("UPDATE calls SET incident_id = ? WHERE id = ?", (incident_id, call_id))

    def calls_for(self, incident_id: int) -> list[dict]:
        return self._all("SELECT * FROM calls WHERE incident_id = ? ORDER BY start_time", (incident_id,))

    def recent_calls(self, limit: int = 50) -> list[dict]:
        return self._all("SELECT * FROM calls ORDER BY start_time DESC LIMIT ?", (limit,))

    def count_calls_since(self, since: float) -> int:
        r = self._one("SELECT COUNT(*) AS n FROM calls WHERE start_time >= ?", (since,))
        return r["n"] if r else 0

    # -- geocode cache -----------------------------------------------------
    def geocache_get(self, query: str, max_age: float = 90 * 86400) -> dict | None:
        r = self._one("SELECT * FROM geocache WHERE query = ?", (query,))
        if r and time.time() - r["ts"] < max_age:
            return r
        return None

    def geocache_put(self, query: str, lat, lon, matched) -> None:
        self._exec(
            "INSERT OR REPLACE INTO geocache (query, lat, lon, matched, ts) VALUES (?, ?, ?, ?, ?)",
            (query, lat, lon, matched, time.time()),
        )

    # -- meta (health info shared with the web app) -------------------------
    def set_meta(self, key: str, value) -> None:
        self._exec("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, json.dumps(value)))

    def get_meta(self, key: str, default=None):
        r = self._one("SELECT value FROM meta WHERE key = ?", (key,))
        return json.loads(r["value"]) if r else default

    # -- demo data -----------------------------------------------------------
    def delete_system_prefix(self, prefix: str) -> None:
        with self.lock:
            ids = [r[0] for r in self.conn.execute("SELECT id FROM incidents WHERE system LIKE ?", (prefix + "%",))]
            self.conn.executemany("DELETE FROM calls WHERE incident_id = ?", [(i,) for i in ids])
            self.conn.execute("DELETE FROM incidents WHERE system LIKE ?", (prefix + "%",))
            self.conn.commit()
