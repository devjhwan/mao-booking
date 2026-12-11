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
"""

BOOKINGS_TABLE = """
-- Bookings outlive their resource and keep its last name; AUTOINCREMENT never reuses an id.
-- resource_deleted marks bookings of a deleted resource, so a new resource with its id starts empty.
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    resource_id TEXT NOT NULL,
    resource_name TEXT NOT NULL,
    user_id TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    status TEXT NOT NULL,
    cancel_reason TEXT,
    resource_deleted INTEGER NOT NULL DEFAULT 0
)
"""

SCHEMA += BOOKINGS_TABLE

BOOKING_COLUMNS = "id, resource_id, resource_name, user_id, start, end, status, cancel_reason"

# Databases created before bookings got their own resource_name: rebuilt without the cascade.
MIGRATE_BOOKINGS = f"""
BEGIN;
ALTER TABLE bookings RENAME TO bookings_old;
{BOOKINGS_TABLE};
INSERT INTO bookings (id, resource_id, resource_name, user_id, start, end, status, cancel_reason)
    SELECT b.id, b.resource_id, r.name, b.user_id, b.start, b.end, b.status, b.cancel_reason
    FROM bookings_old b JOIN resources r ON r.id = b.resource_id;
DROP TABLE bookings_old;
COMMIT;
"""


class Store:
    def __init__(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        # Serialises check-then-write sequences that must be atomic, such as creating a booking.
        self.lock = threading.Lock()
        with self.conn:
            columns = [r["name"] for r in self.conn.execute("PRAGMA table_info(bookings)")]
            if columns and "resource_name" not in columns:
                self.conn.executescript(MIGRATE_BOOKINGS)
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
            self.conn.execute(
                "UPDATE bookings SET resource_name = ? WHERE resource_id = ? AND NOT resource_deleted",
                (name, resource_id),
            )

    def delete_resource(self, resource_id: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM resources WHERE id = ?", (resource_id,))
            self.conn.execute("UPDATE bookings SET resource_deleted = 1 WHERE resource_id = ?", (resource_id,))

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
            " WHERE resource_id = ? AND NOT resource_deleted AND status = 'active' AND start < ? AND end > ?",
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
    def get_booking(self, booking_id: int) -> dict | None:
        row = self.conn.execute(f"SELECT {BOOKING_COLUMNS} FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        return dict(row) if row else None

    def list_bookings(self, where: str = "", params: tuple = ()) -> list[dict]:
        rows = self.conn.execute(f"SELECT {BOOKING_COLUMNS} FROM bookings WHERE 1 {where} ORDER BY start, id", params)
        return [dict(r) for r in rows]

    def create_booking(self, resource_id: str, user_id: str, start: str, end: str) -> dict | None:
        """Inserts an active booking, or returns None if the time is not free."""
        with self.lock, self.conn:
            if self.busy_between(resource_id, start, end):
                return None
            cur = self.conn.execute(
                "INSERT INTO bookings (resource_id, resource_name, user_id, start, end, status)"
                " SELECT id, name, ?, ?, ?, 'active' FROM resources WHERE id = ?",
                (user_id, start, end, resource_id),
            )
        return self.get_booking(cur.lastrowid)

    def cancel_or_shorten(self, booking_id: int, now: str, new_end: str, reason: str) -> dict | None:
        """Cancels the booking if it has not started, else moves its end to new_end (cancelling it if that
        is its start). Returns None if the booking is cancelled or has ended."""
        with self.lock, self.conn:
            booking = self.get_booking(booking_id)
            if booking["status"] != "active" or booking["end"] <= now:
                return None
            if now < booking["start"] or new_end <= booking["start"]:
                self.conn.execute(
                    "UPDATE bookings SET status = 'cancelled', cancel_reason = ? WHERE id = ?", (reason, booking_id)
                )
            else:
                self.conn.execute(
                    "UPDATE bookings SET end = ? WHERE id = ?", (min(new_end, booking["end"]), booking_id)
                )
        return self.get_booking(booking_id)
