import pytest

from conftest import ADMIN, is_uuid4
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
    r = client.get("/bookings", params={"size": 100, **params}, headers=ADMIN)
    assert r.status_code == 200
    return r.json()["contents"]


def test_booking_has_only_valid_booking_fields(room):
    booking = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    assert set(booking) == {"id", "resource_id", "resource_name", "user_id", "start", "end"}
    assert is_uuid4(booking["id"])
    assert admin_list(room) == [booking]
    assert room.get("/me/bookings", headers=USER).json() == [booking]


@pytest.mark.parametrize("headers", [USER, ADMIN, {**ADMIN, **BOB}])
def test_cancel_before_start(room, headers):
    booking = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    set_now(room, "2026-12-15T13:59")
    r = cancel(room, booking["id"], headers)
    assert r.status_code == 204
    assert r.content == b""
    assert admin_list(room) == []
    assert free(room, "2026-12-15") == [["14:00", "18:00"]]
    assert book(room, "2026-12-15T14:00", "2026-12-15T16:00", headers=BOB).status_code == 201


@pytest.mark.parametrize("now, free_from", [("14:00", "14:00"), ("14:20", "14:30"), ("14:30", "14:30"), ("15:59", "16:00")])
@pytest.mark.parametrize("headers", [USER, ADMIN])
def test_cancel_in_progress_removes_booking(room, now, free_from, headers):
    booking = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    set_now(room, f"2026-12-15T{now}")
    r = cancel(room, booking["id"], headers)
    assert r.status_code == 204
    assert admin_list(room) == []
    assert room.get("/me/bookings", headers=USER).json() == []
    assert free(room, "2026-12-15") == [[free_from, "18:00"]]
    if free_from != "16:00":
        assert book(room, f"2026-12-15T{free_from}", "2026-12-15T16:00", headers=BOB).status_code == 201


def test_ended_or_cancelled_is_404(room):
    first = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    second = booked(room, "2026-12-16T14:00", "2026-12-16T16:00")
    assert cancel(room, second["id"]).status_code == 204
    set_now(room, "2026-12-15T16:00")
    for booking_id in (first["id"], second["id"]):
        assert_error(cancel(room, booking_id), 404)
        assert_error(cancel(room, booking_id, ADMIN), 404)
    assert admin_list(room) == []


@pytest.mark.parametrize("path", ["1", "abc", "-1", "²", "3f2b8c1e-9a4d-4c6b-8e2f-1a2b3c4d5e6f", "UPPER"])
def test_other_users_unknown_or_bad_id_is_404(room, path):
    booking = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    path = booking["id"].upper() if path == "UPPER" else path
    for headers in (BOB, {**BOB, "Authorization": "Bearer wrong"}):
        assert_error(room.delete(f"/bookings/{path}", headers=headers), 404)
        assert_error(room.delete(f"/bookings/{booking['id']}", headers=headers), 404)
    assert_error(room.delete(f"/bookings/{path}", headers=ADMIN), 404)
    assert admin_list(room) == [booking]


@pytest.mark.parametrize("headers", [{}, {"X-User-Id": ""}, {"Authorization": "Bearer wrong"}])
def test_cancel_without_user_or_admin_is_401(room, headers):
    booking = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    assert_error(cancel(room, booking["id"], headers), 401)
    assert_error(cancel(room, "3f2b8c1e-9a4d-4c6b-8e2f-1a2b3c4d5e6f", headers), 401)
    assert admin_list(room) == [booking]


def test_my_bookings(room):
    later = booked(room, "2026-12-16T09:00", "2026-12-16T10:00")
    running = booked(room, "2026-12-15T14:00", "2026-12-15T16:00", resource="hall")
    beside = booked(room, "2026-12-15T14:00", "2026-12-15T16:00")
    booked(room, "2026-12-15T09:00", "2026-12-15T10:00")  # ends before now
    cancelled = booked(room, "2026-12-17T09:00", "2026-12-17T10:00")
    cancel(room, cancelled["id"])
    booked(room, "2026-12-15T11:00", "2026-12-15T12:00", headers=BOB)
    set_now(room, "2026-12-15T15:00")
    r = room.get("/me/bookings", headers=USER)
    assert r.status_code == 200
    assert r.json() == [running, beside, later]  # by start, then resource_id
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
    b5 = booked(room, "2026-12-18T09:00", "2026-12-18T10:00")
    cancel(room, b5["id"], ADMIN)
    assert admin_list(room) == [b2, b3, b1, b4]  # by start, then resource_id
    assert admin_list(room, resource_id="room") == [b1, b4]
    assert admin_list(room, resource_id="nope") == []
    assert admin_list(room, **{"from": "2026-12-16", "to": "2026-12-16"}) == [b3, b1]
    assert admin_list(room, **{"from": "2026-12-16"}) == [b3, b1, b4]
    assert admin_list(room, to="2026-12-16") == [b2, b3, b1]
    assert admin_list(room, resource_id="hall", to="2026-12-15") == [b2]
    assert admin_list(room, **{"from": "2026-12-17", "to": "2026-12-16"}) == []
    set_now(room, "2026-12-16T10:30")  # b2 has ended; b1 and b3 are in progress
    assert admin_list(room) == [b3, b1, b4]


@pytest.mark.parametrize("params", [{"from": "2026-13-01"}, {"to": "2026-12-1"}, {"from": ""}, {"to": "x"}])
def test_admin_list_bad_date_is_400(room, params):
    assert_error(room.get("/bookings", params=params, headers=ADMIN), 400)


@pytest.mark.parametrize("headers", [{}, USER, {"Authorization": "Bearer wrong"}])
def test_admin_list_needs_token(room, headers):
    assert_error(room.get("/bookings", headers=headers), 401)


def test_bookings_show_current_resource_name(room):
    booked(room, "2026-12-16T09:00", "2026-12-16T10:00")
    booked(room, "2026-12-17T09:00", "2026-12-17T10:00", headers=BOB)
    room.patch("/resources/room", json={"name": "Big Room"}, headers=ADMIN)
    assert [b["resource_name"] for b in admin_list(room)] == ["Big Room", "Big Room"]
    assert room.get("/me/bookings", headers=USER).json()[0]["resource_name"] == "Big Room"


def test_resource_deletion_keeps_bookings(room):
    first = booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    second = booked(room, "2026-12-16T09:00", "2026-12-16T10:00")
    assert room.delete("/resources/room", headers=ADMIN).status_code == 200
    assert admin_list(room) == [first, second]
    room.post("/resources", json={"id": "room", "name": "Studio"}, headers=ADMIN)
    room.patch("/resources/room", json={"name": "Big Studio"}, headers=ADMIN)
    assert admin_list(room, resource_id="room") == [first, second]
    assert cancel(room, first["id"]).status_code == 204
    assert admin_list(room) == [second]
