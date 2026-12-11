"""SQLite storage. Dates and times are stored as facility-local strings."""

import json
import sqlite3
import threading
from pathlib import Path

from booking.validation import DEFAULT_SETTINGS

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS resources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS holidays (
    date TEXT PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS closures (
    id INTEGER PRIMARY KEY,
    resource_id TEXT NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    resource_id TEXT NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    status TEXT NOT NULL,
    cancel_reason TEXT
);
"""

BOOKING_COLUMNS = (
    "b.id, b.resource_id, r.name AS resource_name, b.user_id, b.start, b.end, b.status, b.cancel_reason"
)


class Store:
    def __init__(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        # Serialises check-then-write sequences that must be atomic, such as creating a booking.
        self.lock = threading.Lock()
        with self.conn:
            self.conn.executescript(SCHEMA)
            self.conn.execute(
                "INSERT OR IGNORE INTO settings (id, data) VALUES (1, ?)",
                (json.dumps(DEFAULT_SETTINGS),),
            )

    def reset(self) -> None:
        with self.conn:
            for table in ("bookings", "closures", "holidays", "resources"):
                self.conn.execute(f"DELETE FROM {table}")
            self.conn.execute("UPDATE settings SET data = ? WHERE id = 1", (json.dumps(DEFAULT_SETTINGS),))

    # settings
    def get_settings(self) -> dict:
        row = self.conn.execute("SELECT data FROM settings WHERE id = 1").fetchone()
        return json.loads(row["data"])

    def put_settings(self, settings: dict) -> None:
        with self.conn:
            self.conn.execute("UPDATE settings SET data = ? WHERE id = 1", (json.dumps(settings),))

    # resources
    def list_resources(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT id, name FROM resources ORDER BY id")]

    def get_resource(self, resource_id: str) -> dict | None:
        row = self.conn.execute("SELECT id, name FROM resources WHERE id = ?", (resource_id,)).fetchone()
        return dict(row) if row else None

    def create_resource(self, resource_id: str, name: str) -> bool:
        try:
            with self.conn:
                self.conn.execute("INSERT INTO resources (id, name) VALUES (?, ?)", (resource_id, name))
        except sqlite3.IntegrityError:
            return False
        return True

    def rename_resource(self, resource_id: str, name: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE resources SET name = ? WHERE id = ?", (name, resource_id))

    def delete_resource(self, resource_id: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM resources WHERE id = ?", (resource_id,))

    # holidays
    def list_holidays(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT date, name FROM holidays ORDER BY date")]

    def create_holiday(self, day: str, name: str) -> bool:
        try:
            with self.conn:
                self.conn.execute("INSERT INTO holidays (date, name) VALUES (?, ?)", (day, name))
        except sqlite3.IntegrityError:
            return False
        return True

    def is_holiday(self, day: str) -> bool:
        return self.conn.execute("SELECT 1 FROM holidays WHERE date = ?", (day,)).fetchone() is not None

    def delete_holiday(self, day: str) -> bool:
        with self.conn:
            return self.conn.execute("DELETE FROM holidays WHERE date = ?", (day,)).rowcount > 0

    # closures
    def list_closures(self, resource_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, resource_id, start, end, reason FROM closures"
            " WHERE resource_id = ? ORDER BY start, id",
            (resource_id,),
        )
        return [dict(r) for r in rows]

    def busy_between(self, resource_id: str, start: str, end: str) -> list[dict]:
        """Closures and active bookings of the resource that overlap [start, end)."""
        rows = self.conn.execute(
            "SELECT start, end FROM closures WHERE resource_id = ? AND start < ? AND end > ?"
            " UNION ALL SELECT start, end FROM bookings"
            " WHERE resource_id = ? AND status = 'active' AND start < ? AND end > ?",
            (resource_id, end, start) * 2,
        )
        return [dict(r) for r in rows]

    def create_closure(self, resource_id: str, start: str, end: str, reason: str) -> dict:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO closures (resource_id, start, end, reason) VALUES (?, ?, ?, ?)",
                (resource_id, start, end, reason),
            )
        return {"id": cur.lastrowid, "resource_id": resource_id, "start": start, "end": end, "reason": reason}

    def delete_closure(self, resource_id: str, closure_id: int) -> bool:
        with self.conn:
            cur = self.conn.execute(
                "DELETE FROM closures WHERE id = ? AND resource_id = ?", (closure_id, resource_id)
            )
        return cur.rowcount > 0

    # bookings
    def create_booking(self, resource_id: str, user_id: str, start: str, end: str) -> dict | None:
        """Inserts an active booking, or returns None if the time is not free."""
        with self.lock, self.conn:
            if self.busy_between(resource_id, start, end):
                return None
            cur = self.conn.execute(
                "INSERT INTO bookings (resource_id, user_id, start, end, status) VALUES (?, ?, ?, ?, 'active')",
                (resource_id, user_id, start, end),
            )
            row = self.conn.execute(
                f"SELECT {BOOKING_COLUMNS} FROM bookings b JOIN resources r ON r.id = b.resource_id WHERE b.id = ?",
                (cur.lastrowid,),
            ).fetchone()
        return dict(row)
