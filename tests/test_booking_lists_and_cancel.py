import sqlite3

import pytest

from conftest import ADMIN
from test_availability import free, set_now
from test_bookings import USER, assert_error, book

BOB = {"X-User-Id": "bob"}


@pytest.fixture
def room(client):
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    client.post("/resources", json={"id": "hall", "name": "Hall"}, headers=ADMIN)
    set_now(client, "2026-12-01T00:00")
    return client


def booked(client, start, end, resource="room", headers=USER):
    r = book(client, start, end, resource, headers)
    assert r.status_code == 201
    return r.json()


def cancel(client, booking_id, headers=USER):
    return client.delete(f"/bookings/{booking_id}", headers=headers)


def admin_list(client, **params):
    r = client.get("/bookings", params=params, headers=ADMIN)
    assert r.status_code == 200
    return r.json()


@pytest.mark.parametrize("headers, reason", [(USER, "user"), (ADMIN, "admin"), ({**ADMIN, **BOB}, "admin")])
def test_cancel_before_start(room, headers, reason):
    booking = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    set_now(room, "2026-12-15T13:59")
    r = cancel(room, booking["id"], headers)
    assert r.status_code == 200
    assert r.json() == {**booking, "status": "cancelled", "cancel_reason": reason}
    assert free(room, "2026-12-15") == [["14:00", "18:00"]]
    assert book(room, "2026-12-15T14:00", "2026-12-15T16:00", headers=BOB).status_code == 201


@pytest.mark.parametrize(
    "now, end", [("14:20", "14:30"), ("14:30", "14:30"), ("14:31", "14:45"), ("15:50", "16:00"), ("15:59", "16:00")]
)
@pytest.mark.parametrize("headers", [USER, ADMIN])
def test_cancel_in_progress_shortens(room, now, end, headers):
    booking = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    set_now(room, f"2026-12-15T{now}")
    r = cancel(room, booking["id"], headers)
    assert r.status_code == 200
    assert r.json() == {**booking, "end": f"2026-12-15T{end}"}
    if end != "16:00":
        assert free(room, "2026-12-15") == [[end, "18:00"]]
        assert book(room, f"2026-12-15T{end}", "2026-12-15T16:00", headers=BOB).status_code == 201


def test_cancel_at_start_cancels(room):
    booking = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    set_now(room, "2026-12-15T14:00")
    r = cancel(room, booking["id"])
    assert r.status_code == 200
    assert r.json() == {**booking, "status": "cancelled", "cancel_reason": "user"}


def test_ended_or_cancelled_is_409(room):
    first = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    second = booked(room, "2026-12-16T14:00", "2026-12-16T16:00")
    assert cancel(room, second["id"]).status_code == 200
    set_now(room, "2026-12-15T16:00")
    for booking_id in (first["id"], second["id"]):
        assert_error(cancel(room, booking_id), 409)
        assert_error(cancel(room, booking_id, ADMIN), 409)
    assert admin_list(room) == [first, {**second, "status": "cancelled", "cancel_reason": "user"}]


@pytest.mark.parametrize("path", ["1", "999", "abc", "-1", "1.0", "²", "99999999999999999999999"])
def test_other_users_unknown_or_bad_id_is_404(room, path):
    booking = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    assert booking["id"] == 1
    for headers in (BOB, {**BOB, "Authorization": "Bearer wrong"}):
        assert_error(room.delete(f"/bookings/{path}", headers=headers), 404)
    if path != "1":
        assert_error(room.delete(f"/bookings/{path}", headers=ADMIN), 404)
    assert admin_list(room) == [booking]


@pytest.mark.parametrize("headers", [{}, {"X-User-Id": ""}, {"Authorization": "Bearer wrong"}])
def test_cancel_without_user_or_admin_is_401(room, headers):
    booking = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    assert_error(cancel(room, booking["id"], headers), 401)
    assert_error(cancel(room, 999, headers), 401)


def test_my_bookings(room):
    later = booked(room, "2026-12-16T09:00", "2026-12-16T10:00")
    running = booked(room, "2026-12-15T14:00", "2026-12-15T16:00", resource="hall")
    booked(room, "2026-12-15T09:00", "2026-12-15T10:00")  # ends before now
    cancelled = booked(room, "2026-12-17T09:00", "2026-12-17T10:00")
    cancel(room, cancelled["id"])
    booked(room, "2026-12-15T11:00", "2026-12-15T12:00", headers=BOB)
    set_now(room, "2026-12-15T15:00")
    r = room.get("/me/bookings", headers=USER)
    assert r.status_code == 200
    assert r.json() == [running, later]
    set_now(room, "2026-12-15T16:00")
    assert room.get("/me/bookings", headers=USER).json() == [later]
    assert room.get("/me/bookings", headers={"X-User-Id": "carol"}).json() == []


@pytest.mark.parametrize("headers", [{}, {"X-User-Id": ""}, ADMIN])
def test_my_bookings_needs_user(room, headers):
    assert_error(room.get("/me/bookings", headers=headers), 401)


def test_admin_list_sorted_and_filtered(room):
    b1 = booked(room, "2026-12-16T10:00", "2026-12-16T11:00")
    b2 = booked(room, "2026-12-15T10:00", "2026-12-15T11:00", resource="hall", headers=BOB)
    b3 = booked(room, "2026-12-16T10:00", "2026-12-16T11:00", resource="hall")
    b4 = booked(room, "2026-12-17T09:00", "2026-12-17T10:00")
    b4 = cancel(room, b4["id"], ADMIN).json()
    set_now(room, "2026-12-16T12:00")  # b1, b2 and b3 have ended
    assert admin_list(room) == [b2, b1, b3, b4]
    assert admin_list(room, resource_id="room") == [b1, b4]
    assert admin_list(room, resource_id="nope") == []
    assert admin_list(room, **{"from": "2026-12-16", "to": "2026-12-16"}) == [b1, b3]
    assert admin_list(room, **{"from": "2026-12-16"}) == [b1, b3, b4]
    assert admin_list(room, to="2026-12-16") == [b2, b1, b3]
    assert admin_list(room, resource_id="hall", to="2026-12-15") == [b2]
    assert admin_list(room, **{"from": "2026-12-17", "to": "2026-12-16"}) == []


@pytest.mark.parametrize("params", [{"from": "2026-13-01"}, {"to": "2026-12-1"}, {"from": ""}, {"to": "x"}])
def test_admin_list_bad_date_is_400(room, params):
    assert_error(room.get("/bookings", params=params, headers=ADMIN), 400)


@pytest.mark.parametrize("headers", [{}, USER, {"Authorization": "Bearer wrong"}])
def test_admin_list_needs_token(room, headers):
    assert_error(room.get("/bookings", headers=headers), 401)


def test_bookings_show_current_resource_name(room):
    ended = booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    cancelled = booked(room, "2026-12-16T09:00", "2026-12-16T10:00")
    cancel(room, cancelled["id"])
    active = booked(room, "2026-12-17T09:00", "2026-12-17T10:00")
    set_now(room, "2026-12-15T12:00")
    room.patch("/resources/room", json={"name": "Big Room"}, headers=ADMIN)
    assert {b["resource_name"] for b in admin_list(room)} == {"Big Room"}
    assert room.get("/me/bookings", headers=USER).json()[0]["resource_name"] == "Big Room"
    r = cancel(room, active["id"])
    assert r.json()["resource_name"] == "Big Room"
    assert ended["id"] < cancelled["id"] < active["id"]


def test_resource_deletion_keeps_bookings_and_ids(room):
    first = booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    second = booked(room, "2026-12-16T09:00", "2026-12-16T10:00")
    assert room.delete("/resources/room", headers=ADMIN).status_code == 200
    assert admin_list(room) == [first, second]
    new = booked(room, "2026-12-15T09:00", "2026-12-15T10:00", resource="hall")
    assert new["id"] > second["id"]
    room.post("/resources", json={"id": "room", "name": "Studio"}, headers=ADMIN)
    room.patch("/resources/room", json={"name": "Big Studio"}, headers=ADMIN)
    assert admin_list(room, resource_id="room") == [first, second]


def test_ids_are_not_reused_after_reset(room):
    first = booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    room.post("/test/reset", headers=ADMIN)
    room.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    assert booked(room, "2026-12-15T09:00", "2026-12-15T10:00")["id"] > first["id"]


def test_old_database_is_migrated(tmp_path, make_client):
    path = tmp_path / "db" / "booking.db"
    path.parent.mkdir()
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE resources (id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE bookings (
            id INTEGER PRIMARY KEY,
            resource_id TEXT NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
            status TEXT NOT NULL, cancel_reason TEXT
        );
        INSERT INTO resources VALUES ('room', 'Room');
        INSERT INTO bookings VALUES (7, 'room', 'alice', '2026-12-15T09:00', '2026-12-15T10:00', 'active', NULL);
        """
    )
    conn.close()
    client = make_client()
    old = {
        "id": 7, "resource_id": "room", "resource_name": "Room", "user_id": "alice",
        "start": "2026-12-15T09:00", "end": "2026-12-15T10:00", "status": "active", "cancel_reason": None,
    }
    assert admin_list(client) == [old]
    client.delete("/resources/room", headers=ADMIN)
    client.post("/resources", json={"id": "hall", "name": "Hall"}, headers=ADMIN)
    set_now(client, "2026-12-01T00:00")
    assert booked(client, "2026-12-16T09:00", "2026-12-16T10:00", resource="hall")["id"] == 8
    assert admin_list(client)[0] == old
