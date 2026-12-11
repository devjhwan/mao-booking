"""SQLite storage. Dates and times are stored as facility-local strings.

Bookings hold only what is valid now; every change to bookings and every admin change is also written,
in the same transaction, as an entry of the append-only log."""

import json
import sqlite3
import threading
import uuid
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
    id TEXT PRIMARY KEY,
    resource_id TEXT NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    reason TEXT NOT NULL
);
-- Bookings outlive their resource and keep its last name.
-- resource_deleted marks bookings of a deleted resource, so a new resource with its id starts empty.
CREATE TABLE IF NOT EXISTS bookings (
    id TEXT PRIMARY KEY,
    resource_id TEXT NOT NULL,
    resource_name TEXT NOT NULL,
    user_id TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    resource_deleted INTEGER NOT NULL DEFAULT 0
);
-- Without AUTOINCREMENT ids restart at 1 once the log is emptied by a reset; entries are never deleted otherwise.
CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    type TEXT NOT NULL,
    actor TEXT NOT NULL,
    cause_id INTEGER,
    booking_id TEXT,
    resource_id TEXT,
    data TEXT NOT NULL
);
"""

BOOKING_COLUMNS = "id, resource_id, resource_name, user_id, start, end"
CLOSURE_COLUMNS = "id, resource_id, start, end, reason"
LOG_COLUMNS = "id, at, type, actor, cause_id, data"


def booking_fields(booking: dict) -> dict:
    return {"booking_id": booking["id"], **{key: booking[key] for key in ("resource_id", "user_id", "start", "end")}}


def closure_fields(closure: dict) -> dict:
    return {"closure_id": closure["id"], **{key: closure[key] for key in ("resource_id", "start", "end", "reason")}}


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
        with self.lock, self.conn:
            for table in ("bookings", "closures", "holidays", "resources", "logs"):
                self.conn.execute(f"DELETE FROM {table}")
            self.conn.execute("UPDATE settings SET data = ? WHERE id = 1", (json.dumps(DEFAULT_SETTINGS),))

    def page(self, query: str, params: tuple, order: str, page: int, size: int) -> tuple[list[dict], int]:
        """One page of the rows of `query` in `order`, and the number of all its rows."""
        total = self.conn.execute(f"SELECT COUNT(*) FROM ({query})", params).fetchone()[0]
        if (page - 1) * size >= total:
            return [], total
        rows = self.conn.execute(f"{query} ORDER BY {order} LIMIT ? OFFSET ?", (*params, size, (page - 1) * size))
        return [dict(r) for r in rows], total

    # log
    def _log(self, at: str, type_: str, actor: str, **fields) -> None:
        """Writes a log entry; callers run it inside the transaction of the change it records."""
        self.conn.execute(
            "INSERT INTO logs (at, type, actor, booking_id, resource_id, data) VALUES (?, ?, ?, ?, ?, ?)",
            (at, type_, actor, fields.get("booking_id"), fields.get("resource_id"), json.dumps(fields)),
        )

    def log_page(self, where: str, params: tuple, page: int, size: int) -> tuple[list[dict], int]:
        rows, total = self.page(
            f"SELECT {LOG_COLUMNS} FROM logs WHERE 1 {where}", params, "at DESC, id DESC", page, size
        )
        return [{**{k: v for k, v in r.items() if k != "data"}, **json.loads(r["data"])} for r in rows], total

    # settings
    def get_settings(self) -> dict:
        row = self.conn.execute("SELECT data FROM settings WHERE id = 1").fetchone()
        return json.loads(row["data"])

    def put_settings(self, settings: dict, at: str) -> None:
        with self.lock, self.conn:
            before = self.get_settings()
            self.conn.execute("UPDATE settings SET data = ? WHERE id = 1", (json.dumps(settings),))
            self._log(at, "settings.updated", "admin", before=before, after=settings)

    # resources
    def resource_page(self, page: int, size: int) -> tuple[list[dict], int]:
        return self.page("SELECT id, name FROM resources", (), "id", page, size)

    def get_resource(self, resource_id: str) -> dict | None:
        row = self.conn.execute("SELECT id, name FROM resources WHERE id = ?", (resource_id,)).fetchone()
        return dict(row) if row else None

    def create_resource(self, resource_id: str, name: str, at: str) -> bool:
        try:
            with self.conn:
                self.conn.execute("INSERT INTO resources (id, name) VALUES (?, ?)", (resource_id, name))
                self._log(at, "resource.added", "admin", resource_id=resource_id, name=name)
        except sqlite3.IntegrityError:
            return False
        return True

    def rename_resource(self, resource_id: str, name: str, at: str) -> None:
        with self.lock, self.conn:
            before = self.get_resource(resource_id)["name"]
            self.conn.execute("UPDATE resources SET name = ? WHERE id = ?", (name, resource_id))
            self.conn.execute(
                "UPDATE bookings SET resource_name = ? WHERE resource_id = ? AND NOT resource_deleted",
                (name, resource_id),
            )
            self._log(at, "resource.renamed", "admin", resource_id=resource_id, before_name=before, after_name=name)

    def delete_resource(self, resource_id: str, at: str) -> None:
        with self.lock, self.conn:
            name = self.get_resource(resource_id)["name"]
            self.conn.execute("DELETE FROM resources WHERE id = ?", (resource_id,))
            self.conn.execute("UPDATE bookings SET resource_deleted = 1 WHERE resource_id = ?", (resource_id,))
            self._log(at, "resource.deleted", "admin", resource_id=resource_id, name=name)

    # holidays
    def holiday_page(self, page: int, size: int) -> tuple[list[dict], int]:
        return self.page("SELECT date, name FROM holidays", (), "date", page, size)

    def create_holiday(self, day: str, name: str, at: str) -> bool:
        try:
            with self.conn:
                self.conn.execute("INSERT INTO holidays (date, name) VALUES (?, ?)", (day, name))
                self._log(at, "holiday.added", "admin", date=day, name=name)
        except sqlite3.IntegrityError:
            return False
        return True

    def is_holiday(self, day: str) -> bool:
        return self.conn.execute("SELECT 1 FROM holidays WHERE date = ?", (day,)).fetchone() is not None

    def delete_holiday(self, day: str, at: str) -> bool:
        with self.lock, self.conn:
            row = self.conn.execute("SELECT name FROM holidays WHERE date = ?", (day,)).fetchone()
            if row is None:
                return False
            self.conn.execute("DELETE FROM holidays WHERE date = ?", (day,))
            self._log(at, "holiday.deleted", "admin", date=day, name=row["name"])
        return True

    # closures
    def list_closures(self, resource_id: str) -> list[dict]:
        rows = self.conn.execute(
            f"SELECT {CLOSURE_COLUMNS} FROM closures WHERE resource_id = ? ORDER BY start, end", (resource_id,)
        )
        return [dict(r) for r in rows]

    def busy_between(self, resource_id: str, start: str, end: str) -> list[dict]:
        """Closures and bookings of the resource that overlap [start, end)."""
        rows = self.conn.execute(
            "SELECT start, end FROM closures WHERE resource_id = ? AND start < ? AND end > ?"
            " UNION ALL SELECT start, end FROM bookings"
            " WHERE resource_id = ? AND NOT resource_deleted AND start < ? AND end > ?",
            (resource_id, end, start) * 2,
        )
        return [dict(r) for r in rows]

    def create_closure(self, resource_id: str, start: str, end: str, reason: str, at: str) -> dict:
        closure = {"id": str(uuid.uuid4()), "resource_id": resource_id, "start": start, "end": end, "reason": reason}
        with self.conn:
            self.conn.execute(
                f"INSERT INTO closures ({CLOSURE_COLUMNS}) VALUES (:id, :resource_id, :start, :end, :reason)", closure
            )
            self._log(at, "closure.added", "admin", **closure_fields(closure))
        return closure

    def delete_closure(self, resource_id: str, closure_id: str, at: str) -> bool:
        with self.lock, self.conn:
            row = self.conn.execute(
                f"SELECT {CLOSURE_COLUMNS} FROM closures WHERE id = ? AND resource_id = ?", (closure_id, resource_id)
            ).fetchone()
            if row is None:
                return False
            self.conn.execute("DELETE FROM closures WHERE id = ?", (closure_id,))
            self._log(at, "closure.deleted", "admin", **closure_fields(dict(row)))
        return True

    # bookings
    def get_booking(self, booking_id: str) -> dict | None:
        row = self.conn.execute(f"SELECT {BOOKING_COLUMNS} FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        return dict(row) if row else None

    def list_bookings(self, where: str, params: tuple) -> list[dict]:
        rows = self.conn.execute(
            f"SELECT {BOOKING_COLUMNS} FROM bookings WHERE 1 {where} ORDER BY start, resource_id", params
        )
        return [dict(r) for r in rows]

    def booking_page(self, where: str, params: tuple, page: int, size: int) -> tuple[list[dict], int]:
        return self.page(
            f"SELECT {BOOKING_COLUMNS} FROM bookings WHERE 1 {where}", params, "start, resource_id", page, size
        )

    def create_booking(self, resource_id: str, user_id: str, start: str, end: str, at: str) -> dict | None:
        """Inserts a booking, or returns None if the time is not free."""
        with self.lock, self.conn:
            if self.busy_between(resource_id, start, end):
                return None
            booking_id = str(uuid.uuid4())
            self.conn.execute(
                f"INSERT INTO bookings ({BOOKING_COLUMNS})"
                " SELECT ?, id, name, ?, ?, ? FROM resources WHERE id = ?",
                (booking_id, user_id, start, end, resource_id),
            )
            booking = self.get_booking(booking_id)
            self._log(at, "booking.created", user_id, **booking_fields(booking))
        return booking

    def cancel_booking(self, booking_id: str, user_id: str | None, at: str) -> bool:
        """Removes the booking, of `user_id` unless that is None (the admin). False if there is no such booking."""
        with self.lock, self.conn:
            booking = self.get_booking(booking_id)
            if booking is None or user_id not in (None, booking["user_id"]):
                return False
            self.conn.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))
            self._log(at, "booking.cancelled", user_id or "admin", **booking_fields(booking))
        return True

    def end_bookings(self, now: str) -> None:
        """Removes the bookings whose end is at or before `now`, logging each as ended at its end."""
        with self.lock, self.conn:
            for booking in self.list_bookings(" AND end <= ?", (now,)):
                self.conn.execute("DELETE FROM bookings WHERE id = ?", (booking["id"],))
                self._log(f"{booking['end']}:00", "booking.ended", "system", **booking_fields(booking))
