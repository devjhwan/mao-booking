import pytest

from booking.validation import DEFAULT_SETTINGS
from conftest import ADMIN
from test_availability import set_now
from test_bookings import USER, assert_error, book

SETTINGS = {**DEFAULT_SETTINGS, "open_on_holidays": True}


def logs(client, **params):
    r = client.get("/logs", params={"size": 100, **params}, headers=ADMIN)
    assert r.status_code == 200
    return r.json()["contents"]


def entry(id_, at, type_, actor="admin", **fields):
    return {"id": id_, "at": at, "type": type_, "actor": actor, "cause_id": None, **fields}


def test_every_change_is_logged_with_the_keys_of_its_type(client):
    set_now(client, "2026-12-01T09:00")
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    client.patch("/resources/room", json={"name": "Big Room"}, headers=ADMIN)
    client.put("/settings", json=SETTINGS, headers=ADMIN)
    client.post("/holidays", json={"date": "2026-12-25", "name": "Xmas"}, headers=ADMIN)
    client.delete("/holidays/2026-12-25", headers=ADMIN)
    closure = client.post(
        "/resources/room/closures", json={"start": "2026-12-20T09:00", "end": "2026-12-20T10:00", "reason": "x"},
        headers=ADMIN,
    ).json()["closure"]
    client.delete(f"/resources/room/closures/{closure['id']}", headers=ADMIN)
    set_now(client, "2026-12-01T09:30")
    first = book(client, "2026-12-15T09:00", "2026-12-15T10:00").json()
    second = book(client, "2026-12-15T10:00", "2026-12-15T11:00", headers={"X-User-Id": "bob"}).json()
    third = book(client, "2026-12-15T11:00", "2026-12-15T12:00").json()
    client.delete(f"/bookings/{first['id']}", headers=USER)
    client.delete(f"/bookings/{second['id']}", headers=ADMIN)
    set_now(client, "2026-12-16T08:00")
    client.delete("/resources/room", headers=ADMIN)

    closure_fields = {"closure_id": closure["id"], "resource_id": "room", "start": "2026-12-20T09:00",
                      "end": "2026-12-20T10:00", "reason": "x"}

    def booking(b):
        return {"booking_id": b["id"], "resource_id": "room", "user_id": b["user_id"], "start": b["start"],
                "end": b["end"]}

    early, late = "2026-12-01T09:00:00", "2026-12-01T09:30:00"
    assert logs(client) == [
        entry(14, "2026-12-16T08:00:00", "resource.deleted", resource_id="room", name="Big Room"),
        entry(13, "2026-12-15T12:00:00", "booking.ended", "system", **booking(third)),
        entry(12, late, "booking.cancelled", **booking(second)),
        entry(11, late, "booking.cancelled", "alice", **booking(first)),
        entry(10, late, "booking.created", "alice", **booking(third)),
        entry(9, late, "booking.created", "bob", **booking(second)),
        entry(8, late, "booking.created", "alice", **booking(first)),
        entry(7, early, "closure.deleted", **closure_fields),
        entry(6, early, "closure.added", **closure_fields),
        entry(5, early, "holiday.deleted", date="2026-12-25", name="Xmas"),
        entry(4, early, "holiday.added", date="2026-12-25", name="Xmas"),
        entry(3, early, "settings.updated", before=DEFAULT_SETTINGS, after=SETTINGS),
        entry(2, early, "resource.renamed", resource_id="room", before_name="Room", after_name="Big Room"),
        entry(1, early, "resource.added", resource_id="room", name="Room"),
    ]


def test_rejected_changes_write_nothing(client):
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    client.post("/holidays", json={"date": "2026-12-25", "name": "Xmas"}, headers=ADMIN)
    set_now(client, "2026-12-01T09:00")
    booking = book(client, "2026-12-15T09:00", "2026-12-15T10:00").json()
    before = logs(client)
    rejected = [
        client.post("/resources", json={"id": "room", "name": "Again"}, headers=ADMIN),  # 409
        client.post("/resources", json={"id": "Bad Id", "name": "x"}, headers=ADMIN),  # 400
        client.post("/resources", json={"id": "x", "name": "x"}),  # 401
        client.patch("/resources/nope", json={"name": "x"}, headers=ADMIN),  # 404
        client.delete("/resources/nope", headers=ADMIN),
        client.put("/settings", json={}, headers=ADMIN),
        client.post("/holidays", json={"date": "2026-12-25", "name": "Again"}, headers=ADMIN),
        client.delete("/holidays/2026-12-24", headers=ADMIN),
        client.post("/resources/room/closures", json={"start": "x", "end": "y"}, headers=ADMIN),
        client.delete("/resources/room/closures/3f2b8c1e-9a4d-4c6b-8e2f-1a2b3c4d5e6f", headers=ADMIN),
        book(client, "2026-12-15T09:00", "2026-12-15T10:00"),  # 409
        book(client, "2026-12-15T07:00", "2026-12-15T08:00"),  # 400
        book(client, "2026-12-15T10:00", "2026-12-15T11:00", headers={}),  # 401
        client.delete(f"/bookings/{booking['id']}", headers={"X-User-Id": "bob"}),  # 404
        client.delete(f"/bookings/{booking['id']}"),  # 401
    ]
    assert {r.status_code for r in rejected} == {400, 401, 404, 409}
    assert logs(client) == before


def test_reset_deletes_entries_and_restarts_ids(client):
    client.post("/resources", json={"id": "a", "name": "A"}, headers=ADMIN)
    client.post("/resources", json={"id": "b", "name": "B"}, headers=ADMIN)
    client.post("/test/reset", headers=ADMIN)
    assert logs(client) == []
    client.post("/resources", json={"id": "c", "name": "C"}, headers=ADMIN)
    assert [e["id"] for e in logs(client)] == [1]


def test_ordered_by_at_then_id_descending(client):
    set_now(client, "2026-12-01T12:00")
    client.post("/resources", json={"id": "a", "name": "A"}, headers=ADMIN)
    client.post("/resources", json={"id": "b", "name": "B"}, headers=ADMIN)
    set_now(client, "2026-12-01T08:00")
    client.post("/resources", json={"id": "c", "name": "C"}, headers=ADMIN)
    assert [(e["id"], e["resource_id"]) for e in logs(client)] == [(2, "b"), (1, "a"), (3, "c")]


def test_filters(client):
    set_now(client, "2026-12-01T09:00")
    for rid in ("room", "hall"):
        client.post("/resources", json={"id": rid, "name": rid}, headers=ADMIN)
    first = book(client, "2026-12-15T09:00", "2026-12-15T10:00").json()
    second = book(client, "2026-12-15T09:00", "2026-12-15T10:00", resource="hall").json()
    client.post("/holidays", json={"date": "2026-12-25", "name": "Xmas"}, headers=ADMIN)
    set_now(client, "2026-12-03T09:00")
    client.delete(f"/bookings/{second['id']}", headers=USER)

    def ids(**params):
        return [e["id"] for e in logs(client, **params)]

    assert ids() == [6, 5, 4, 3, 2, 1]
    assert ids(type="booking.created") == [4, 3]
    assert ids(type="booking.shortened") == ids(type="booking.split") == []
    assert ids(booking_id=second["id"]) == [6, 4]
    assert ids(booking_id=second["id"].upper()) == [6, 4]
    assert ids(booking_id="3f2b8c1e-9a4d-4c6b-8e2f-1a2b3c4d5e6f") == []
    assert ids(resource_id="room") == [3, 1]
    assert ids(resource_id="nope") == []
    assert ids(**{"from": "2026-12-02"}) == [6]
    assert ids(to="2026-12-01") == [5, 4, 3, 2, 1]
    assert ids(**{"from": "2026-12-03", "to": "2026-12-03"}) == [6]
    assert ids(type="booking.created", resource_id="hall", booking_id=second["id"], to="2026-12-01") == [4]
    assert ids(booking_id=first["id"], type="booking.cancelled") == []


@pytest.mark.parametrize(
    "params",
    [
        {"type": "booking"}, {"type": ""}, {"type": "BOOKING.CREATED"},
        {"booking_id": "1"}, {"booking_id": ""}, {"booking_id": "3f2b8c1e9a4d4c6b8e2f1a2b3c4d5e6f"},
        {"from": "2026-12-1"}, {"to": "x"}, {"from": ""},
    ],
)
def test_bad_filter_is_400(client, params):
    assert_error(client.get("/logs", params=params, headers=ADMIN), 400)


@pytest.mark.parametrize("headers", [{}, USER, {"Authorization": "Bearer wrong"}])
def test_admin_only(client, headers):
    assert_error(client.get("/logs", headers=headers), 401)
