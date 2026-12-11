import pytest

from conftest import ADMIN


@pytest.fixture
def room(client):
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    return "/resources/room/closures"


def test_create_list_delete(client, room):
    r = client.post(room, json={"start": "2026-12-20T09:00", "end": "2026-12-22T17:30", "reason": "paint"}, headers=ADMIN)
    assert r.status_code == 201
    first = r.json()["closure"]
    assert r.json()["affected"] == []
    assert isinstance(first["id"], int)
    assert first == {"id": first["id"], "resource_id": "room", "start": "2026-12-20T09:00", "end": "2026-12-22T17:30", "reason": "paint"}

    r = client.post(room, json={"start": "2026-12-01T00:00", "end": "2026-12-21T00:15"}, headers=ADMIN)
    assert r.status_code == 201
    second = r.json()["closure"]
    assert second["reason"] == ""

    r = client.get(room)
    assert r.status_code == 200
    assert r.json() == [second, first]

    r = client.delete(f"{room}/{second['id']}", headers=ADMIN)
    assert r.status_code == 204
    assert r.content == b""
    assert client.get(room).json() == [first]


@pytest.mark.parametrize(
    "body",
    [
        {"start": "2026-12-20T09:10", "end": "2026-12-20T10:00"},
        {"start": "2026-12-20T09:00", "end": "2026-12-20T10:01"},
        {"start": "2026-12-20T10:00", "end": "2026-12-20T09:00"},
        {"start": "2026-12-20T10:00", "end": "2026-12-20T10:00"},
        {"start": "2026-12-20 09:00", "end": "2026-12-20T10:00"},
        {"start": "2026-12-20T09:00:00", "end": "2026-12-20T10:00"},
        {"start": "2026-12-20T09:00+09:00", "end": "2026-12-20T10:00"},
        {"start": "2026-12-32T09:00", "end": "2026-12-20T10:00"},
        {"start": "2026-12-20T09:00"},
        {"end": "2026-12-20T10:00"},
        {"start": "2026-12-20T09:00", "end": "2026-12-20T10:00", "reason": 1},
    ],
)
def test_invalid(client, room, body):
    r = client.post(room, json=body, headers=ADMIN)
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)
    assert client.get(room).json() == []


def test_unknown_resource(client):
    body = {"start": "2026-12-20T09:00", "end": "2026-12-20T10:00"}
    assert client.post("/resources/ghost/closures", json=body, headers=ADMIN).status_code == 404
    assert client.get("/resources/ghost/closures").status_code == 404


def test_unknown_closure(client, room):
    closure = client.post(room, json={"start": "2026-12-20T09:00", "end": "2026-12-20T10:00"}, headers=ADMIN).json()["closure"]
    client.post("/resources", json={"id": "other", "name": "Other"}, headers=ADMIN)
    assert client.delete(f"{room}/999", headers=ADMIN).status_code == 404
    assert client.delete(f"{room}/abc", headers=ADMIN).status_code == 404
    assert client.delete(f"/resources/other/closures/{closure['id']}", headers=ADMIN).status_code == 404
    assert client.get(room).json() == [closure]


def test_deleting_resource_removes_its_closures(client, room):
    client.post(room, json={"start": "2026-12-20T09:00", "end": "2026-12-20T10:00"}, headers=ADMIN)
    client.delete("/resources/room", headers=ADMIN)
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    assert client.get(room).json() == []


def test_stored_as_local_strings(client, room):
    client.put("/settings", json={**client.get("/settings").json(), "timezone": "America/New_York"}, headers=ADMIN)
    client.post(room, json={"start": "2026-12-20T09:00", "end": "2026-12-20T10:00"}, headers=ADMIN)
    row = client.app.state.store.conn.execute("SELECT start, end FROM closures").fetchone()
    assert tuple(row) == ("2026-12-20T09:00", "2026-12-20T10:00")
