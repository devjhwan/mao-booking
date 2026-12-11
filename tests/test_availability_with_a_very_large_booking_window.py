"""PUT /settings accepts any booking_window amount >= 1; availability must then still work."""

import pytest
from fastapi.testclient import TestClient

from booking.app import create_app
from conftest import ADMIN, TOKEN


@pytest.mark.parametrize("unit", ["day", "week", "month"])
def test_accepted_large_booking_window_does_not_crash_availability(tmp_path, unit):
    client = TestClient(create_app(str(tmp_path / "booking.db"), TOKEN, True), raise_server_exceptions=False)
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    assert client.put("/test/clock", json={"now": "2026-12-14T09:00"}, headers=ADMIN).status_code == 200
    settings = client.get("/settings").json()
    settings["booking_window"] = {"unit": unit, "amount": 10_000_000}
    assert client.put("/settings", json=settings, headers=ADMIN).status_code == 200

    # Tuesday 2026-12-15 is well inside the window and open 08:00-18:00.
    r = client.get("/resources/room/availability", params={"date": "2026-12-15"})
    assert r.status_code == 200, r.text
    assert r.json() == {"date": "2026-12-15", "free": [["08:00", "18:00"]]}
