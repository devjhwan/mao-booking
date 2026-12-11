"""Admin changes cut the not-ended bookings they affect down to their usable part, and log why."""

import pytest

from conftest import ADMIN, is_uuid4
from test_availability import WEEKLY, set_now
from test_bookings import USER, book
from test_logs import logs

SETTINGS = {
    "timezone": "Asia/Seoul",
    "weekly": WEEKLY,
    "date_overrides": {},
    "open_on_holidays": False,
    "booking_window": None,
}


@pytest.fixture
def room(client):
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    client.post("/resources", json={"id": "hall", "name": "Hall"}, headers=ADMIN)
    set_now(client, "2026-12-01T09:00")
    return client


def booked(client, start, end, resource="room"):
    r = book(client, start, end, resource)
    assert r.status_code == 201
    return r.json()


def bookings(client):
    r = client.get("/bookings", params={"size": 100}, headers=ADMIN)
    return [(b["resource_id"], b["start"], b["end"]) for b in r.json()["contents"]]


def put_settings(client, **changes):
    r = client.put("/settings", json={**SETTINGS, **changes}, headers=ADMIN)
    assert r.status_code == 200
    assert r.json()["settings"] == {**SETTINGS, **changes}
    return r.json()["affected"]


def caused_by(client, cause_type):
    """The log entries caused by the latest entry of `cause_type`, oldest first, after checking how they relate."""
    entries = logs(client)[::-1]
    cause = [e for e in entries if e["type"] == cause_type][-1]
    caused = [e for e in entries if e["cause_id"] == cause["id"]]
    for e in caused:
        assert e["id"] > cause["id"] and e["at"] == cause["at"] and e["actor"] == "admin"
    return caused


def test_shortened_booking(room):
    b = booked(room, "2026-12-15T09:00", "2026-12-15T12:00")
    affected = put_settings(room, weekly={**WEEKLY, "tue": [["10:00", "18:00"]]})
    assert affected == [{"booking_id": b["id"], "action": "shortened", "before": ["2026-12-15T09:00", "2026-12-15T12:00"],
                         "after": ["2026-12-15T10:00", "2026-12-15T12:00"]}]
    assert bookings(room) == [("room", "2026-12-15T10:00", "2026-12-15T12:00")]
    [entry] = caused_by(room, "settings.updated")
    assert {k: v for k, v in entry.items() if k not in ("id", "at", "cause_id")} == {
        "type": "booking.shortened", "actor": "admin", "booking_id": b["id"], "resource_id": "room",
        "user_id": "alice", "start": "2026-12-15T10:00", "end": "2026-12-15T12:00",
        "before": {"start": "2026-12-15T09:00", "end": "2026-12-15T12:00"},
    }


def test_split_booking_keeps_the_earliest_piece(room):
    b = booked(room, "2026-12-15T09:00", "2026-12-15T13:00")
    weekly = {**WEEKLY, "tue": [["08:00", "10:00"], ["10:30", "11:00"], ["12:00", "18:00"]]}
    [entry] = put_settings(room, weekly=weekly)
    new_ids = entry.pop("new_booking_ids")
    assert entry == {"booking_id": b["id"], "action": "split", "before": ["2026-12-15T09:00", "2026-12-15T13:00"],
                     "after": ["2026-12-15T09:00", "2026-12-15T10:00"]}
    assert len(new_ids) == 2 and all(map(is_uuid4, new_ids))
    mine = {x["id"]: (x["start"], x["end"]) for x in room.get("/me/bookings", headers=USER).json()}
    assert mine == {
        b["id"]: ("2026-12-15T09:00", "2026-12-15T10:00"),
        **dict(zip(new_ids, [("2026-12-15T10:30", "2026-12-15T11:00"), ("2026-12-15T12:00", "2026-12-15T13:00")])),
    }
    split, *created = caused_by(room, "settings.updated")
    assert split["type"] == "booking.split" and split["booking_id"] == b["id"]
    assert (split["start"], split["end"]) == ("2026-12-15T09:00", "2026-12-15T10:00")
    assert split["before"] == {"start": "2026-12-15T09:00", "end": "2026-12-15T13:00"}
    assert split["new_booking_ids"] == new_ids
    assert [(e["type"], e["booking_id"], e["user_id"], e["resource_id"], e["start"]) for e in created] == [
        ("booking.created", new_ids[0], "alice", "room", "2026-12-15T10:30"),
        ("booking.created", new_ids[1], "alice", "room", "2026-12-15T12:00"),
    ]


@pytest.mark.parametrize("changes", [
    {"date_overrides": {"2026-12-15": []}},
    {"date_overrides": {"2026-12-15": [["13:00", "18:00"]]}},
    {"booking_window": {"unit": "day", "amount": 7}},
])
def test_booking_with_nothing_left_is_cancelled(room, changes):
    b = booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    assert put_settings(room, **changes) == [
        {"booking_id": b["id"], "action": "cancelled", "before": ["2026-12-15T09:00", "2026-12-15T10:00"]}
    ]
    assert bookings(room) == []
    [entry] = caused_by(room, "settings.updated")
    assert (entry["type"], entry["booking_id"], entry["start"]) == ("booking.cancelled", b["id"], "2026-12-15T09:00")


def test_unchanged_bookings_are_left_alone(room):
    booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    assert put_settings(room) == []
    assert put_settings(room, weekly={**WEEKLY, "tue": [["09:00", "12:00"]]},
                       booking_window={"unit": "day", "amount": 14}) == []
    assert bookings(room) == [("room", "2026-12-15T09:00", "2026-12-15T10:00")]
    assert [e for e in logs(room) if e["cause_id"] is not None] == []


def test_holiday_cancels_bookings_on_its_date_unless_open(room):
    on_day = booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    booked(room, "2026-12-16T09:00", "2026-12-16T10:00")
    r = room.post("/holidays", json={"date": "2026-12-15", "name": "H"}, headers=ADMIN)
    assert r.status_code == 201
    assert r.json() == {"holiday": {"date": "2026-12-15", "name": "H"}, "affected": [
        {"booking_id": on_day["id"], "action": "cancelled", "before": ["2026-12-15T09:00", "2026-12-15T10:00"]}
    ]}
    assert [e["type"] for e in caused_by(room, "holiday.added")] == ["booking.cancelled"]
    assert room.delete("/holidays/2026-12-15", headers=ADMIN).status_code == 204
    assert bookings(room) == [("room", "2026-12-16T09:00", "2026-12-16T10:00")]


@pytest.mark.parametrize("changes", [{"open_on_holidays": True}, {"date_overrides": {"2026-12-15": [["08:00", "12:00"]]}}])
def test_holiday_keeps_bookings_when_open(room, changes):
    put_settings(room, **changes)
    booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    r = room.post("/holidays", json={"date": "2026-12-15", "name": "H"}, headers=ADMIN)
    assert r.json()["affected"] == []
    assert bookings(room) == [("room", "2026-12-15T09:00", "2026-12-15T10:00")]


def test_closure_reshapes_only_its_resource(room):
    b = booked(room, "2026-12-15T09:00", "2026-12-15T12:00")
    booked(room, "2026-12-15T09:00", "2026-12-15T12:00", resource="hall")
    body = {"start": "2026-12-14T00:00", "end": "2026-12-15T10:00"}
    r = room.post("/resources/room/closures", json=body, headers=ADMIN)
    assert r.status_code == 201
    assert r.json()["affected"] == [{"booking_id": b["id"], "action": "shortened",
                                     "before": ["2026-12-15T09:00", "2026-12-15T12:00"],
                                     "after": ["2026-12-15T10:00", "2026-12-15T12:00"]}]
    assert [e["type"] for e in caused_by(room, "closure.added")] == ["booking.shortened"]
    closure_id = r.json()["closure"]["id"]
    assert room.delete(f"/resources/room/closures/{closure_id}", headers=ADMIN).status_code == 204
    assert bookings(room) == [("hall", "2026-12-15T09:00", "2026-12-15T12:00"),
                              ("room", "2026-12-15T10:00", "2026-12-15T12:00")]


def test_deleting_a_resource_cancels_its_bookings_also_one_in_progress(room):
    first = booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    second = booked(room, "2026-12-16T09:00", "2026-12-16T10:00")
    booked(room, "2026-12-15T09:00", "2026-12-15T10:00", resource="hall")
    set_now(room, "2026-12-15T09:30")
    r = room.delete("/resources/room", headers=ADMIN)
    assert r.status_code == 200
    assert sorted(r.json()["affected"], key=lambda a: a["before"]) == [
        {"booking_id": first["id"], "action": "cancelled", "before": ["2026-12-15T09:00", "2026-12-15T10:00"]},
        {"booking_id": second["id"], "action": "cancelled", "before": ["2026-12-16T09:00", "2026-12-16T10:00"]},
    ]
    assert [e["type"] for e in caused_by(room, "resource.deleted")] == ["booking.cancelled"] * 2
    room.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    assert bookings(room) == [("hall", "2026-12-15T09:00", "2026-12-15T10:00")]


def test_timezone_change_keeps_the_instant_and_cancels_bookings_ended_by_it(room):
    put_settings(room, timezone="Europe/London")
    set_now(room, "2026-12-15T11:00")
    ended = booked(room, "2026-12-15T14:00", "2026-12-15T15:00")
    booked(room, "2026-12-16T09:00", "2026-12-16T10:00")
    affected = put_settings(room, timezone="Asia/Seoul")
    assert room.app.state.clock.now("Asia/Seoul").isoformat() == "2026-12-15T20:00:00"
    assert affected == [
        {"booking_id": ended["id"], "action": "cancelled", "before": ["2026-12-15T14:00", "2026-12-15T15:00"]}
    ]
    assert [e["type"] for e in caused_by(room, "settings.updated")] == ["booking.cancelled"]
    assert [e for e in logs(room) if e["type"] == "booking.ended"] == []
    assert bookings(room) == [("room", "2026-12-16T09:00", "2026-12-16T10:00")]


def test_rejected_changes_change_no_booking(room):
    booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    room.post("/holidays", json={"date": "2026-12-25", "name": "X"}, headers=ADMIN)
    before = logs(room)
    rejected = [
        room.put("/settings", json={**SETTINGS, "booking_window": {"unit": "day", "amount": 366},
                                    "date_overrides": {"2026-12-15": []}}, headers=ADMIN),
        room.post("/holidays", json={"date": "2026-12-25", "name": "Again"}, headers=ADMIN),
        room.post("/resources/room/closures", json={"start": "2026-12-15T10:00", "end": "2026-12-15T09:00"},
                  headers=ADMIN),
        room.post("/resources/ghost/closures", json={"start": "2026-12-15T09:00", "end": "2026-12-15T10:00"},
                  headers=ADMIN),
        room.delete("/resources/ghost", headers=ADMIN),
    ]
    assert [r.status_code for r in rejected] == [400, 409, 400, 404, 404]
    assert logs(room) == before
    assert bookings(room) == [("room", "2026-12-15T09:00", "2026-12-15T10:00")]
