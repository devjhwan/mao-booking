from datetime import date, timedelta

import pytest

from conftest import ADMIN

WEEKLY = {
    **{day: [["08:00", "18:00"]] for day in ("mon", "tue", "wed", "thu", "fri")},
    "sat": [],
    "sun": [],
}


@pytest.fixture
def room(client):
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    client.post("/resources", json={"id": "hall", "name": "Hall"}, headers=ADMIN)
    set_now(client, "2026-12-01T00:00")
    return client


def set_now(client, now):
    assert client.put("/test/clock", json={"now": now}, headers=ADMIN).status_code == 200


def put_settings(client, **changes):
    settings = {
        "timezone": "Asia/Seoul",
        "weekly": WEEKLY,
        "date_overrides": {},
        "open_on_holidays": False,
        "booking_window": None,
        **changes,
    }
    assert client.put("/settings", json=settings, headers=ADMIN).status_code == 200


def free(client, day, resource="room"):
    r = client.get(f"/resources/{resource}/availability", params={"date": day})
    assert r.status_code == 200
    assert r.json()["date"] == day
    return r.json()["free"]


def close(client, start, end, resource="room"):
    body = {"start": start, "end": end}
    assert client.post(f"/resources/{resource}/closures", json=body, headers=ADMIN).status_code == 201


def test_weekly_hours_without_auth(room):
    r = room.get("/resources/room/availability?date=2026-12-15")
    assert r.status_code == 200
    assert r.json() == {"date": "2026-12-15", "free": [["08:00", "18:00"]]}
    assert free(room, "2026-12-19") == []


def test_touching_intervals_merge_and_sort(room):
    put_settings(room, weekly={**WEEKLY, "tue": [["12:00", "18:00"], ["08:00", "12:00"], ["20:00", "24:00"]]})
    assert free(room, "2026-12-15") == [["08:00", "18:00"], ["20:00", "24:00"]]


def test_precedence(room):
    room.post("/holidays", json={"date": "2026-12-16", "name": "Holiday"}, headers=ADMIN)
    room.post("/holidays", json={"date": "2026-12-17", "name": "Holiday"}, headers=ADMIN)
    overrides = {"2026-12-15": [], "2026-12-16": [["10:00", "12:00"]], "2026-12-19": [["09:00", "10:00"]]}
    put_settings(room, date_overrides=overrides)
    assert free(room, "2026-12-15") == []
    assert free(room, "2026-12-16") == [["10:00", "12:00"]]
    assert free(room, "2026-12-17") == []
    assert free(room, "2026-12-19") == [["09:00", "10:00"]]

    put_settings(room, date_overrides=overrides, open_on_holidays=True)
    assert free(room, "2026-12-16") == [["10:00", "12:00"]]
    assert free(room, "2026-12-17") == [["08:00", "18:00"]]


def test_closures_subtracted_per_resource_and_day(room):
    close(room, "2026-12-14T17:00", "2026-12-16T09:30")
    close(room, "2026-12-16T12:00", "2026-12-16T13:00")
    close(room, "2026-12-16T13:00", "2026-12-16T13:15")
    close(room, "2026-12-17T07:00", "2026-12-17T08:00")
    close(room, "2026-12-18T00:00", "2026-12-18T10:00", resource="hall")
    assert free(room, "2026-12-14") == [["08:00", "17:00"]]
    assert free(room, "2026-12-15") == []
    assert free(room, "2026-12-16") == [["09:30", "12:00"], ["13:15", "18:00"]]
    assert free(room, "2026-12-17") == [["08:00", "18:00"]]
    assert free(room, "2026-12-18") == [["08:00", "18:00"]]
    assert free(room, "2026-12-18", resource="hall") == [["10:00", "18:00"]]


@pytest.mark.parametrize(
    "now, expected",
    [
        ("2026-12-15T14:20", [["14:30", "18:00"]]),
        ("2026-12-15T14:30", [["14:30", "18:00"]]),
        ("2026-12-15T14:31", [["14:45", "18:00"]]),
        ("2026-12-15T07:59", [["08:00", "18:00"]]),
        ("2026-12-15T17:46", []),
        ("2026-12-15T23:59", []),
    ],
)
def test_today_starts_at_next_boundary(room, now, expected):
    set_now(room, now)
    assert free(room, "2026-12-15") == expected


def test_past_dates_are_empty(room):
    set_now(room, "2026-12-15T09:00")
    assert free(room, "2026-12-14") == []
    assert free(room, "2026-12-16") == [["08:00", "18:00"]]


@pytest.mark.parametrize(
    "now, window, last",
    [
        ("2026-12-15T10:00", {"unit": "day", "amount": 3}, "2026-12-18"),
        ("2026-12-15T10:00", {"unit": "week", "amount": 2}, "2026-12-29"),
        ("2027-03-31T10:00", {"unit": "month", "amount": 1}, "2027-04-30"),
        ("2026-12-31T10:00", {"unit": "month", "amount": 2}, "2027-02-28"),
        ("2026-12-15T10:00", {"unit": "month", "amount": 12}, "2027-12-15"),
        ("2026-12-15T10:00", {"unit": "day", "amount": 365}, "2027-12-15"),
    ],
)
def test_booking_window(room, now, window, last):
    weekly = {day: [["08:00", "18:00"]] for day in WEEKLY}
    put_settings(room, weekly=weekly, booking_window=window)
    set_now(room, now)
    after = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
    assert free(room, last) == [["08:00", "18:00"]]
    assert free(room, after) == []


def test_timezone_change_keeps_the_instant_and_local_hours(room):
    set_now(room, "2026-12-15T23:10")  # Seoul, which is 09:10 in New York
    put_settings(room, timezone="America/New_York")
    assert free(room, "2026-12-15") == [["09:15", "18:00"]]
    assert free(room, "2026-12-16") == [["08:00", "18:00"]]


@pytest.mark.parametrize(
    "query", ["", "?date=", "?date=2026-13-01", "?date=2026-12-15T10:00", "?date=15-12-2026", "?date=2026-2-01"]
)
def test_invalid_date(room, query):
    r = room.get(f"/resources/room/availability{query}")
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)


def test_unknown_resource(room):
    r = room.get("/resources/ghost/availability?date=2026-12-15")
    assert r.status_code == 404
    assert isinstance(r.json()["detail"], str)
