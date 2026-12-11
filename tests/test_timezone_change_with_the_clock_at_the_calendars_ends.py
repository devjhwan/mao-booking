"""A timezone change is a valid settings update wherever the test clock stands. With the clock at the first or the
last calendar date the same instant may read outside 0001-01-01..9999-12-31 in the new timezone; PUT /settings must
still answer, not crash with a server error (before admin changes reshaped bookings it answered 200)."""

from fastapi.testclient import TestClient

from booking.app import create_app
from conftest import ADMIN, TOKEN


def change_timezone(tmp_path, old, now, new):
    client = TestClient(create_app(str(tmp_path / "booking.db"), TOKEN, True), raise_server_exceptions=False)
    settings = client.get("/settings").json()
    assert client.put("/settings", json={**settings, "timezone": old}, headers=ADMIN).status_code == 200
    assert client.put("/test/clock", json={"now": now}, headers=ADMIN).status_code == 200
    return client, client.put("/settings", json={**settings, "timezone": new}, headers=ADMIN)


def test_timezone_change_with_the_clock_on_the_first_calendar_date_is_not_a_server_error(tmp_path):
    # Seoul 0001-01-01T05:00 is the instant 0000-12-31T20:00 in London.
    client, r = change_timezone(tmp_path, "Asia/Seoul", "0001-01-01T05:00", "Europe/London")
    assert r.status_code < 500, r.text
    assert client.get("/settings").status_code == 200


def test_timezone_change_with_the_clock_on_the_last_calendar_date_is_not_a_server_error(tmp_path):
    # London 9999-12-31T20:00 is the instant 10000-01-01T05:00 in Seoul.
    client, r = change_timezone(tmp_path, "Europe/London", "9999-12-31T20:00", "Asia/Seoul")
    assert r.status_code < 500, r.text
    assert client.get("/settings").status_code == 200
