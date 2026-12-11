from conftest import ADMIN
from test_availability import set_now
from test_booking_lists_and_cancel import admin_list, booked, room  # noqa: F401
from test_bookings import USER


def ended_entries(client):
    return client.get("/logs", params={"type": "booking.ended"}, headers=ADMIN).json()["contents"]


def test_booking_ends_when_its_end_is_reached(room):
    booking = booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    set_now(room, "2026-12-15T09:59")
    assert admin_list(room) == [booking]
    set_now(room, "2026-12-15T10:00")
    assert admin_list(room) == []
    assert room.get("/me/bookings", headers=USER).json() == []
    assert ended_entries(room) == [
        {
            "id": 4, "at": "2026-12-15T10:00:00", "type": "booking.ended", "actor": "system", "cause_id": None,
            "booking_id": booking["id"], "resource_id": "room", "user_id": "alice",
            "start": "2026-12-15T09:00", "end": "2026-12-15T10:00",
        }
    ]
    set_now(room, "2026-12-15T09:00")
    assert admin_list(room) == []
    assert len(ended_entries(room)) == 1


def test_setting_the_clock_ends_bookings_by_the_time_before_the_change(room):
    store = room.app.state.store
    first = booked(room, "2026-12-15T09:00", "2026-12-15T10:00")
    second = booked(room, "2026-12-15T11:00", "2026-12-15T12:00", resource="hall")
    set_now(room, "2026-12-20T00:00")
    assert store.get_booking(first["id"]) and store.get_booking(second["id"])
    assert room.get("/nope").status_code == 404  # any request, even to an unknown path
    assert store.get_booking(first["id"]) is None and store.get_booking(second["id"]) is None
    assert [(e["booking_id"], e["at"]) for e in ended_entries(room)] == [
        (second["id"], "2026-12-15T12:00:00"),
        (first["id"], "2026-12-15T10:00:00"),
    ]
