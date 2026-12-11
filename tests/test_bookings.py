import asyncio

import httpx
import pytest

from conftest import ADMIN
from test_availability import close, free, put_settings, set_now

USER = {"X-User-Id": "alice"}


@pytest.fixture
def room(client):
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    client.post("/resources", json={"id": "hall", "name": "Hall"}, headers=ADMIN)
    set_now(client, "2026-12-01T00:00")
    return client


def book(client, start, end, resource="room", headers=USER):
    return client.post("/bookings", json={"resource_id": resource, "start": start, "end": end}, headers=headers)


def assert_error(response, status):
    assert response.status_code == status
    assert isinstance(response.json()["detail"], str)


def test_creates_booking_with_current_resource_name(room):
    room.patch("/resources/room", json={"name": "Big Room"}, headers=ADMIN)
    first = book(room, "2026-12-15T14:00", "2026-12-15T15:30")
    assert first.status_code == 201
    body = first.json()
    assert isinstance(body.pop("id"), int)
    assert body == {
        "resource_id": "room",
        "resource_name": "Big Room",
        "user_id": "alice",
        "start": "2026-12-15T14:00",
        "end": "2026-12-15T15:30",
        "status": "active",
        "cancel_reason": None,
    }
    second = book(room, "2026-12-15T16:00", "2026-12-15T17:00")
    assert second.json()["id"] != first.json()["id"]


@pytest.mark.parametrize("headers", [{}, {"X-User-Id": ""}])
def test_user_header_required(room, headers):
    assert_error(book(room, "2026-12-15T14:00", "2026-12-15T15:00", headers=headers), 401)


@pytest.mark.parametrize(
    "body",
    [
        [],
        "x",
        {"start": "2026-12-15T14:00", "end": "2026-12-15T15:00"},
        {"resource_id": "room", "end": "2026-12-15T15:00"},
        {"resource_id": "room", "start": "2026-12-15T14:00"},
        {"resource_id": 1, "start": "2026-12-15T14:00", "end": "2026-12-15T15:00"},
        {"resource_id": "room", "start": None, "end": "2026-12-15T15:00"},
        {"resource_id": "room", "start": "2026-12-15T14:00:00", "end": "2026-12-15T15:00"},
        {"resource_id": "room", "start": "2026-12-15T14:00+09:00", "end": "2026-12-15T15:00"},
        {"resource_id": "room", "start": "2026-12-15 14:00", "end": "2026-12-15T15:00"},
        {"resource_id": "room", "start": "2026-02-30T14:00", "end": "2026-12-15T15:00"},
        {"resource_id": "room", "start": "2026-12-15T14:10", "end": "2026-12-15T15:00"},
        {"resource_id": "room", "start": "2026-12-15T15:00", "end": "2026-12-15T15:00"},
        {"resource_id": "room", "start": "2026-12-15T16:00", "end": "2026-12-15T15:00"},
        {"resource_id": "room", "start": "2026-12-15T23:00", "end": "2026-12-16T01:00"},
        # malformed input is reported before an unknown resource
        {"resource_id": "nope", "start": "2026-12-15T14:00", "end": "2026-12-15T14:05"},
    ],
)
def test_malformed_input_is_400(room, body):
    assert_error(room.post("/bookings", json=body, headers=USER), 400)
    assert free(room, "2026-12-15") == [["08:00", "18:00"]]


def test_unknown_resource_is_404(room):
    assert_error(book(room, "2026-12-15T14:00", "2026-12-15T15:00", resource="nope"), 404)


@pytest.mark.parametrize(
    "start, end",
    [
        ("2026-12-15T07:45", "2026-12-15T09:00"),  # before opening
        ("2026-12-15T17:00", "2026-12-15T18:15"),  # after closing
        ("2026-12-15T11:00", "2026-12-15T14:00"),  # across lunch break
        ("2026-12-19T10:00", "2026-12-19T11:00"),  # closed Saturday
        ("2026-12-25T10:00", "2026-12-25T11:00"),  # holiday
        ("2026-12-16T10:00", "2026-12-16T11:00"),  # override closes the day
        ("2027-01-02T10:00", "2027-01-02T11:00"),  # beyond booking window
    ],
)
def test_facility_rules_are_400(room, start, end):
    put_settings(
        room,
        weekly={**{d: [["08:00", "12:00"], ["13:00", "18:00"]] for d in ("mon", "tue", "wed", "thu", "fri")},
                "sat": [], "sun": []},
        date_overrides={"2026-12-16": []},
        booking_window={"unit": "month", "amount": 1},
    )
    room.post("/holidays", json={"date": "2026-12-25", "name": "Christmas"}, headers=ADMIN)
    assert_error(book(room, start, end), 400)
    # facility rules are checked after the resource exists
    assert_error(book(room, start, end, resource="nope"), 404)


def test_override_and_open_holiday_allow_booking(room):
    put_settings(room, date_overrides={"2026-12-19": [["10:00", "12:00"]]}, open_on_holidays=True)
    room.post("/holidays", json={"date": "2026-12-25", "name": "Christmas"}, headers=ADMIN)
    assert book(room, "2026-12-19T10:00", "2026-12-19T12:00").status_code == 201
    assert book(room, "2026-12-25T10:00", "2026-12-25T11:00").status_code == 201
    assert book(room, "2027-12-24T10:00", "2027-12-24T11:00").status_code == 201  # no window limit


def test_start_must_not_have_passed(room):
    set_now(room, "2026-12-15T14:20")
    assert_error(book(room, "2026-12-15T14:15", "2026-12-15T15:00"), 400)
    assert_error(book(room, "2026-12-14T14:30", "2026-12-14T15:00"), 400)
    assert book(room, "2026-12-15T14:30", "2026-12-15T15:00").status_code == 201
    set_now(room, "2026-12-15T15:00")
    assert book(room, "2026-12-15T15:00", "2026-12-15T15:30").status_code == 201


def test_last_day_of_window_is_bookable(room):
    put_settings(room, booking_window={"unit": "day", "amount": 14})
    assert book(room, "2026-12-15T10:00", "2026-12-15T11:00").status_code == 201
    assert_error(book(room, "2026-12-16T10:00", "2026-12-16T11:00"), 400)


def test_overlaps_are_409_touching_and_other_resources_allowed(room):
    assert book(room, "2026-12-15T10:00", "2026-12-15T11:00").status_code == 201
    for start, end in [("10:00", "11:00"), ("09:00", "10:15"), ("10:45", "12:00"), ("10:15", "10:30"), ("09:00", "12:00")]:
        assert_error(book(room, f"2026-12-15T{start}", f"2026-12-15T{end}"), 409)
    assert book(room, "2026-12-15T09:00", "2026-12-15T10:00").status_code == 201
    assert book(room, "2026-12-15T11:00", "2026-12-15T12:00").status_code == 201
    assert book(room, "2026-12-15T10:00", "2026-12-15T11:00", resource="hall").status_code == 201


def test_overlap_with_closure_is_409(room):
    close(room, "2026-12-14T16:00", "2026-12-15T09:00")
    close(room, "2026-12-15T13:00", "2026-12-15T14:00", resource="hall")
    assert_error(book(room, "2026-12-15T08:00", "2026-12-15T09:15"), 409)
    assert book(room, "2026-12-15T09:00", "2026-12-15T10:00").status_code == 201
    assert book(room, "2026-12-15T13:00", "2026-12-15T14:00").status_code == 201


def test_availability_subtracts_active_bookings(room):
    book(room, "2026-12-15T10:00", "2026-12-15T11:30")
    book(room, "2026-12-15T11:30", "2026-12-15T12:00")
    assert free(room, "2026-12-15") == [["08:00", "10:00"], ["12:00", "18:00"]]
    assert free(room, "2026-12-15", "hall") == [["08:00", "18:00"]]
    assert free(room, "2026-12-16") == [["08:00", "18:00"]]


def test_concurrent_requests_for_one_slot(room):
    async def run():
        transport = httpx.ASGITransport(app=room.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            requests = [
                http.post(
                    "/bookings",
                    json={"resource_id": "room", "start": f"2026-12-15T{start}", "end": f"2026-12-15T{end}"},
                    headers={"X-User-Id": f"user-{i}"},
                )
                for i, (start, end) in enumerate([("10:00", "11:00")] * 20)
            ]
            return await asyncio.gather(*requests)

    statuses = sorted(r.status_code for r in asyncio.run(run()))
    assert statuses == [201] + [409] * 19
    assert free(room, "2026-12-15") == [["08:00", "10:00"], ["11:00", "18:00"]]


def test_reset_deletes_bookings(room):
    book(room, "2026-12-15T10:00", "2026-12-15T11:00")
    room.post("/test/reset", headers=ADMIN)
    room.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    assert book(room, "2026-12-15T10:00", "2026-12-15T11:00").status_code == 201
