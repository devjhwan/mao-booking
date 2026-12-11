"""The longest booking window must still work when it reaches past the calendar's last date."""

import pytest
from fastapi.testclient import TestClient

from booking.app import create_app
from conftest import ADMIN, TOKEN


@pytest.mark.parametrize("unit,amount", [("day", 365), ("week", 52), ("month", 12)])
def test_longest_booking_window_past_the_calendars_end_does_not_crash_availability(tmp_path, unit, amount):
    client = TestClient(create_app(str(tmp_path / "booking.db"), TOKEN, True), raise_server_exceptions=False)
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    assert client.put("/test/clock", json={"now": "9999-12-14T09:00"}, headers=ADMIN).status_code == 200
    settings = client.get("/settings").json()
    settings["booking_window"] = {"unit": unit, "amount": amount}
    assert client.put("/settings", json=settings, headers=ADMIN).status_code == 200

    # Wednesday 9999-12-15 is inside the window and open 08:00-18:00.
    r = client.get("/resources/room/availability", params={"date": "9999-12-15"})
    assert r.status_code == 200, r.text
    assert r.json() == {"date": "9999-12-15", "free": [["08:00", "18:00"]]}
