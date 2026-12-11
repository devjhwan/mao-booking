"""9999-12-31 is a real YYYY-MM-DD date, so availability must answer it, not crash."""

from fastapi.testclient import TestClient

from booking.app import create_app
from conftest import ADMIN, TOKEN


def test_last_calendar_date_is_answered_not_a_server_error(tmp_path):
    client = TestClient(create_app(str(tmp_path / "booking.db"), TOKEN, True), raise_server_exceptions=False)
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    assert client.put("/test/clock", json={"now": "2026-12-14T09:00"}, headers=ADMIN).status_code == 200

    # Default settings: no booking window, Friday 9999-12-31 is open 08:00-18:00.
    r = client.get("/resources/room/availability", params={"date": "9999-12-31"})
    assert r.status_code == 200, r.text
    assert r.json() == {"date": "9999-12-31", "free": [["08:00", "18:00"]]}
