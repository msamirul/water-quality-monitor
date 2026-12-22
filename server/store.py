"""SQLite storage: readings, alerts and settings. One shared connection + lock."""
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,          -- UTC ISO-8601
    temperature REAL,
    ph          REAL,
    tds         REAL,
    turbidity   REAL,
    level_ok    INTEGER,
    status      TEXT NOT NULL           -- ok | fault | alarm
);
CREATE INDEX IF NOT EXISTS idx_readings_ts ON readings(ts);

CREATE TABLE IF NOT EXISTS alerts (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT NOT NULL,
    parameter TEXT NOT NULL,
    level     TEXT NOT NULL,            -- alarm | fault | info
    value     REAL,
    message   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts(ts);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL                 -- JSON
);
"""


def cutoff_iso(minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime(TS_FORMAT)


class Store:
    def __init__(self, path):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self):
        with self._lock:
            self._conn.close()

    # ---- readings ----
    def add_reading(self, ts, values, status):
        with self._lock:
            self._conn.execute(
                "INSERT INTO readings (ts, temperature, ph, tds, turbidity, level_ok, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (ts, values.get("temperature"), values.get("ph"), values.get("tds"),
                 values.get("turbidity"), int(bool(values.get("level_ok"))), status))
            self._conn.commit()

    def history(self, minutes):
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, temperature, ph, tds, turbidity, level_ok, status "
                "FROM readings WHERE ts >= ? ORDER BY ts ASC", (cutoff_iso(minutes),)).fetchall()
        return [dict(r) for r in rows]

    def prune(self, days):
        cutoff = cutoff_iso(days * 24 * 60)
        with self._lock:
            self._conn.execute("DELETE FROM readings WHERE ts < ?", (cutoff,))
            self._conn.execute("DELETE FROM alerts WHERE ts < ?", (cutoff,))
            self._conn.commit()

    # ---- alerts ----
    def add_alert(self, ts, parameter, level, value, message):
        with self._lock:
            self._conn.execute(
                "INSERT INTO alerts (ts, parameter, level, value, message) VALUES (?, ?, ?, ?, ?)",
                (ts, parameter, level, value, message))
            self._conn.commit()

    def alerts(self, limit=50):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, parameter, level, value, message FROM alerts "
                "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ---- settings ----
    def get_setting(self, key, default=None):
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return default

    def set_setting(self, key, value):
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)))
            self._conn.commit()
