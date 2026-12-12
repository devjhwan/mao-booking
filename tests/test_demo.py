import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from booking import app as app_module
from booking import demo
from booking.app import create_app
from booking.validation import DEFAULT_SETTINGS
from conftest import ADMIN, TOKEN
from test_availability import set_now
from test_bookings import assert_error, book
from test_server import ROOT, run_env

CAROL = {"X-User-Id": "demo-carol"}


@pytest.fixture
def make_demo(tmp_path):
    def make() -> TestClient:
        return TestClient(create_app(str(tmp_path / "booking.db"), TOKEN, test_mode=True, demo_mode=True))

    return make


@pytest.fixture
def demo_client(make_demo):
    client = make_demo()
    set_now(client, "2026-12-15T09:00")  # a Tuesday
    assert client.post("/demo/reset").status_code == 200
    return client


def resources(client):
    return client.get("/resources").json()["contents"]


def carol_bookings(client):
    return [(b["resource_id"], b["start"], b["end"]) for b in client.get("/me/bookings", headers=CAROL).json()]


def log_count(client):
    return client.get("/logs", headers=ADMIN).json()["total_length"]


def test_off_without_demo_mode(make_client):
    client = make_client()
    assert_error(client.post("/demo/reset"), 404)
    assert_error(client.post("/demo/reset", headers=ADMIN), 404)
    assert client.get("/settings").json() == DEFAULT_SETTINGS
    assert resources(client) == []
    assert client.post("/resources", json={"id": "a", "name": "x" * 41}, headers=ADMIN).status_code == 201


def test_initial_data(demo_client):
    client = demo_client
    assert client.get("/settings").json() == {
        "timezone": "America/Chicago",
        "weekly": {**{day: [["08:00", "18:00"]] for day in ("mon", "tue", "wed", "thu", "fri")}, "sat": [], "sun": []},
        "date_overrides": {},
        "open_on_holidays": False,
        "booking_window": None,
    }
    assert resources(client) == [
        {"id": "board-room", "name": "Board Room"},
        {"id": "focus-booth", "name": "Focus Booth"},
        {"id": "room-a", "name": "Room A"},
        {"id": "room-b", "name": "Room B"},
    ]
    closures = client.get("/resources/board-room/closures").json()
    assert [(c["start"], c["end"]) for c in closures] == [("2026-12-18T12:00", "2026-12-18T18:00")]  # Friday
    for other in ("room-a", "room-b", "focus-booth"):
        assert client.get(f"/resources/{other}/closures").json() == []
    assert carol_bookings(client) == [
        ("board-room", "2026-12-16T09:00", "2026-12-16T10:00"),
        ("room-a", "2026-12-16T10:00", "2026-12-16T11:00"),
        ("room-b", "2026-12-16T13:00", "2026-12-16T14:30"),
        ("focus-booth", "2026-12-17T09:00", "2026-12-17T10:00"),
    ]
    free = client.get("/resources/room-a/availability", params={"date": "2026-12-16"}).json()["free"]
    assert free == [["08:00", "10:00"], ["11:00", "18:00"]]
    assert_error(book(client, "2026-12-16T10:30", "2026-12-16T11:30", resource="room-a"), 409)
    assert_error(book(client, "2026-12-18T13:00", "2026-12-18T14:00", resource="board-room"), 409)


def test_initial_holidays_are_the_us_federal_holidays_of_this_and_next_year(demo_client):
    holidays = demo_client.get("/holidays", params={"size": 100}).json()["contents"]
    assert len(holidays) == 22
    assert [h for h in holidays if h["date"] >= "2027-01-01"] == [
        {"date": "2027-01-01", "name": "New Year's Day"},
        {"date": "2027-01-18", "name": "Martin Luther King Jr. Day"},
        {"date": "2027-02-15", "name": "Washington's Birthday"},
        {"date": "2027-05-31", "name": "Memorial Day"},
        {"date": "2027-06-18", "name": "Juneteenth (observed)"},
        {"date": "2027-07-05", "name": "Independence Day (observed)"},
        {"date": "2027-09-06", "name": "Labor Day"},
        {"date": "2027-10-11", "name": "Columbus Day"},
        {"date": "2027-11-11", "name": "Veterans Day"},
        {"date": "2027-11-25", "name": "Thanksgiving Day"},
        {"date": "2027-12-24", "name": "Christmas Day (observed)"},
    ]
    assert {"date": "2026-07-03", "name": "Independence Day (observed)"} in holidays


def test_bookings_skip_weekends_and_holidays(demo_client):
    set_now(demo_client, "2026-12-24T09:00")  # Thursday; the 25th is Christmas, then a weekend
    demo_client.post("/demo/reset")
    assert carol_bookings(demo_client) == [
        ("board-room", "2026-12-28T09:00", "2026-12-28T10:00"),
        ("room-a", "2026-12-28T10:00", "2026-12-28T11:00"),
        ("room-b", "2026-12-28T13:00", "2026-12-28T14:30"),
        ("focus-booth", "2026-12-29T09:00", "2026-12-29T10:00"),
    ]
    closures = demo_client.get("/resources/board-room/closures").json()
    assert [c["start"] for c in closures] == ["2027-01-08T12:00"]  # the 25th and Jan 1 are holidays


@pytest.mark.parametrize("now,friday", [("2026-12-16T09:00", "2026-12-18"), ("2026-12-18T09:00", "2027-01-08")])
def test_board_room_closure_is_on_the_first_open_friday_after_the_reset_day(demo_client, now, friday):
    set_now(demo_client, now)
    demo_client.post("/demo/reset")
    [closure] = demo_client.get("/resources/board-room/closures").json()
    assert (closure["start"], closure["end"]) == (f"{friday}T12:00", f"{friday}T18:00")
    board_room = demo_client.get("/resources/board-room/availability", params={"date": friday}).json()["free"]
    room_a = demo_client.get("/resources/room-a/availability", params={"date": friday}).json()["free"]
    assert (board_room, room_a) == ([["08:00", "12:00"]], [["08:00", "18:00"]])


def test_written_on_start(make_demo):
    client = make_demo()
    assert client.get("/settings").json() == demo.SETTINGS
    assert len(resources(client)) == 4
    assert len(client.get("/me/bookings", headers=CAROL).json()) == 4


def test_reset_restores_the_initial_data_without_a_token(demo_client):
    client = demo_client
    initial = (resources(client), carol_bookings(client), log_count(client))
    client.post("/resources", json={"id": "extra", "name": "Extra"}, headers=ADMIN)
    client.delete("/resources/room-a", headers=ADMIN)
    client.post("/holidays", json={"date": "2026-12-21", "name": "X"}, headers=ADMIN)
    r = client.post("/demo/reset")
    assert r.status_code == 200
    assert (resources(client), carol_bookings(client), log_count(client)) == initial
    assert not any(h["date"] == "2026-12-21" for h in client.get("/holidays", params={"size": 100}).json()["contents"])


def test_next_reset():
    assert demo.next_reset(datetime(2026, 12, 15, 3, 59)) == datetime(2026, 12, 15, 4, 0)
    assert demo.next_reset(datetime(2026, 12, 15, 4, 0)) == datetime(2026, 12, 16, 4, 0)
    assert demo.next_reset(datetime(2026, 12, 31, 23, 0)) == datetime(2027, 1, 1, 4, 0)


def test_daily_reset_runs_at_4_in_chicago(demo_client):
    client = demo_client
    set_now(client, "2026-12-16T03:00")
    daily = demo.DailyReset(client.app.state.store, client.app.state.clock)
    client.delete("/resources/room-a", headers=ADMIN)
    set_now(client, "2026-12-16T03:59")
    assert not daily.tick()
    assert len(resources(client)) == 3
    set_now(client, "2026-12-16T04:00")
    assert daily.tick()
    assert len(resources(client)) == 4
    assert carol_bookings(client)[0][1] == "2026-12-17T09:00"
    client.delete("/resources/room-a", headers=ADMIN)
    set_now(client, "2026-12-17T03:59")
    assert not daily.tick()
    set_now(client, "2026-12-17T04:00")
    assert daily.tick()
    assert len(resources(client)) == 4


def test_daily_reset_time_is_chicago_time_whatever_the_settings(demo_client):
    client = demo_client
    set_now(client, "2026-12-16T03:00")
    daily = demo.DailyReset(client.app.state.store, client.app.state.clock)
    assert client.put("/settings", json={**demo.SETTINGS, "timezone": "Asia/Seoul"}, headers=ADMIN).status_code == 200
    set_now(client, "2026-12-16T19:00")  # 04:00 in Chicago
    assert daily.tick()
    assert client.get("/settings").json()["timezone"] == "America/Chicago"


def test_reset_time_that_passed_while_down_is_skipped(demo_client):
    set_now(demo_client, "2026-12-16T04:30")
    daily = demo.DailyReset(demo_client.app.state.store, demo_client.app.state.clock)
    assert not daily.tick()
    assert daily.due == datetime(2026, 12, 17, 4, 0)


def test_server_runs_the_daily_check(make_demo, monkeypatch):
    monkeypatch.setattr(app_module, "DAILY_RESET_CHECK_SECONDS", 0.01)
    with make_demo() as client:
        client.delete("/resources/room-a", headers=ADMIN)
        client.app.state.daily_reset.due = datetime(2000, 1, 1)
        deadline = time.time() + 5
        while len(resources(client)) != 4:
            assert time.time() < deadline
            time.sleep(0.02)


def test_resource_cap(demo_client):
    for i in range(46):
        assert demo_client.post("/resources", json={"id": f"r{i}", "name": "R"}, headers=ADMIN).status_code == 201
    assert_error(demo_client.post("/resources", json={"id": "one-more", "name": "R"}, headers=ADMIN), 409)
    demo_client.delete("/resources/r0", headers=ADMIN)
    assert demo_client.post("/resources", json={"id": "one-more", "name": "R"}, headers=ADMIN).status_code == 201


def test_booking_cap(demo_client):
    store = demo_client.app.state.store
    for i in range(2000 - 4):
        day, slot = 21 + i // 400, i % 400
        resource = ("room-a", "room-b", "focus-booth", "board-room")[slot % 4]
        hour, minute = 8 + slot // 40, (slot // 4) % 10
        store.create_booking(resource, "x", f"2026-12-{day:02d}T{hour:02d}:{minute:02d}",
                             f"2026-12-{day:02d}T{hour:02d}:{minute + 1:02d}", "2026-12-15T09:00:00")
    assert store.count("bookings") == 2000
    assert_error(book(demo_client, "2027-01-04T09:00", "2027-01-04T10:00", resource="room-a"), 409)
    cancel = demo_client.get("/me/bookings", headers=CAROL).json()[0]["id"]
    assert demo_client.delete(f"/bookings/{cancel}", headers=CAROL).status_code == 204
    assert book(demo_client, "2027-01-04T09:00", "2027-01-04T10:00", resource="room-a").status_code == 201


def test_log_keeps_the_newest_20000_entries(demo_client):
    store = demo_client.app.state.store
    initial = log_count(demo_client)
    with store.conn:
        for _ in range(20000 - initial):
            store._log("2026-12-15T09:00:00", "holiday.added", "admin", date="2026-12-01", name="X")
    assert log_count(demo_client) == 20000
    demo_client.post("/resources", json={"id": "a", "name": "A"}, headers=ADMIN)
    demo_client.post("/resources", json={"id": "b", "name": "B"}, headers=ADMIN)
    page = demo_client.get("/logs", params={"size": 2}, headers=ADMIN).json()
    assert page["total_length"] == 20000
    assert [e["resource_id"] for e in page["contents"]] == ["b", "a"]
    ids = [r[0] for r in store.conn.execute("SELECT id FROM logs ORDER BY id")]
    assert (ids[0], ids[-1], len(ids)) == (3, 20002, 20000)


@pytest.mark.parametrize("length,status", [(40, 201), (41, 400)])
def test_body_strings_at_most_40_characters(demo_client, length, status):
    r = demo_client.post("/resources", json={"id": "a", "name": "é" * length}, headers=ADMIN)
    assert r.status_code == status


@pytest.mark.parametrize(
    "method,path,kwargs",
    [
        ("post", "/holidays", {"json": {"date": "2026-12-21", "name": "x" * 41}, "headers": ADMIN}),
        ("post", "/resources/room-a/closures",
         {"json": {"start": "2026-12-21T09:00", "end": "2026-12-21T10:00", "reason": "x" * 41}, "headers": ADMIN}),
        ("put", "/settings", {"json": {**demo.SETTINGS, "date_overrides": {"x" * 41: []}}, "headers": ADMIN}),
        ("post", "/bookings", {"json": {"resource_id": "x" * 41, "start": "2026-12-21T09:00",
                                        "end": "2026-12-21T10:00"}, "headers": CAROL}),
        ("get", "/me/bookings", {"headers": {"X-User-Id": "x" * 41}}),
        ("get", "/logs", {"params": {"resource_id": "x" * 41}, "headers": ADMIN}),
    ],
)
def test_long_strings_are_rejected_everywhere(demo_client, method, path, kwargs):
    before = log_count(demo_client)
    assert_error(demo_client.request(method, path, **kwargs), 400)
    assert log_count(demo_client) == before


@pytest.mark.parametrize("extra,status", [({"BOOKING_DEMO": "1"}, 200), ({}, 404), ({"BOOKING_DEMO": "0"}, 404)])
def test_demo_mode_is_on_only_with_booking_demo_1(tmp_path, extra, status):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = run_env(tmp_path, BOOKING_ADMIN_TOKEN="t", BOOKING_PORT=str(port), **extra)
    proc = subprocess.Popen([sys.executable, "-m", "booking"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 20
        while True:
            try:
                with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/demo/reset", method="POST")) as r:
                    code = r.status
                break
            except urllib.error.HTTPError as e:
                code = e.code
                break
            except OSError:
                assert time.time() < deadline
                time.sleep(0.2)
        assert code == status
    finally:
        proc.terminate()
        proc.wait(timeout=10)
