from datetime import datetime

import pytest

from booking.validation import DEFAULT_SETTINGS
from conftest import ADMIN


@pytest.mark.parametrize(
    "method,path,body",
    [("put", "/test/clock", {"now": "2026-12-15T14:20"}), ("post", "/test/reset", None)],
)
def test_test_paths_are_404_without_test_mode(make_client, method, path, body):
    client = make_client(test_mode=False)
    r = client.request(method, path, json=body, headers=ADMIN)
    assert r.status_code == 404
    assert isinstance(r.json()["detail"], str)


def test_set_clock(client):
    r = client.put("/test/clock", json={"now": "2026-12-15T14:20"}, headers=ADMIN)
    assert r.status_code == 200
    assert client.app.state.clock.now("Asia/Seoul") == datetime(2026, 12, 15, 14, 20)


@pytest.mark.parametrize("body", [{}, {"now": "2026-12-15 14:20"}, {"now": "2026-12-15T14:20+09:00"}, {"now": 5}])
def test_set_clock_invalid(client, body):
    r = client.put("/test/clock", json=body, headers=ADMIN)
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)


def test_real_clock_is_facility_local(client):
    now = client.app.state.clock.now("Asia/Seoul")
    assert now.tzinfo is None


def test_reset_deletes_everything_and_restores_default_settings(client):
    client.post("/resources", json={"id": "a", "name": "A"}, headers=ADMIN)
    client.post("/resources/a/closures", json={"start": "2026-12-01T00:00", "end": "2026-12-02T00:00"}, headers=ADMIN)
    client.post("/holidays", json={"date": "2026-12-25", "name": "X"}, headers=ADMIN)
    settings = {**DEFAULT_SETTINGS, "timezone": "UTC", "open_on_holidays": True}
    assert client.put("/settings", json=settings, headers=ADMIN).status_code == 200

    r = client.post("/test/reset", headers=ADMIN)
    assert r.status_code == 200
    assert client.get("/resources").json()["contents"] == []
    assert client.get("/holidays").json()["contents"] == []
    assert client.get("/settings").json() == DEFAULT_SETTINGS
    client.post("/resources", json={"id": "a", "name": "A"}, headers=ADMIN)
    assert client.get("/resources/a/closures").json() == []
