import pytest

from conftest import ADMIN


def test_create_list_rename_delete(client):
    for rid in ("room-b", "room-a", "2nd"):
        r = client.post("/resources", json={"id": rid, "name": rid.upper()}, headers=ADMIN)
        assert r.status_code == 201
        assert r.json() == {"id": rid, "name": rid.upper()}
    assert [x["id"] for x in client.get("/resources").json()["contents"]] == ["2nd", "room-a", "room-b"]

    r = client.patch("/resources/room-a", json={"name": "Big room", "id": "other"}, headers=ADMIN)
    assert r.status_code == 200
    assert r.json() == {"id": "room-a", "name": "Big room"}

    r = client.delete("/resources/room-a", headers=ADMIN)
    assert r.status_code == 200
    assert r.json() == {"affected": []}
    assert [x["id"] for x in client.get("/resources").json()["contents"]] == ["2nd", "room-b"]


@pytest.mark.parametrize("rid", ["", "Room", "room_a", "room a", "방", 5, None])
def test_invalid_id(client, rid):
    r = client.post("/resources", json={"id": rid, "name": "x"}, headers=ADMIN)
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)


@pytest.mark.parametrize("body", [{"id": "a"}, {"name": "A"}, {"id": "a", "name": 3}])
def test_missing_or_bad_field(client, body):
    r = client.post("/resources", json=body, headers=ADMIN)
    assert r.status_code == 400
    assert client.get("/resources").json()["contents"] == []


def test_duplicate(client):
    client.post("/resources", json={"id": "a", "name": "A"}, headers=ADMIN)
    r = client.post("/resources", json={"id": "a", "name": "B"}, headers=ADMIN)
    assert r.status_code == 409
    assert isinstance(r.json()["detail"], str)
    assert client.get("/resources").json()["contents"] == [{"id": "a", "name": "A"}]


def test_rename_invalid(client):
    client.post("/resources", json={"id": "a", "name": "A"}, headers=ADMIN)
    assert client.patch("/resources/a", json={}, headers=ADMIN).status_code == 400
    assert client.patch("/resources/a", json={"name": None}, headers=ADMIN).status_code == 400


@pytest.mark.parametrize("method,body", [("patch", {"name": "x"}), ("delete", None)])
def test_unknown(client, method, body):
    r = client.request(method, "/resources/ghost", json=body, headers=ADMIN)
    assert r.status_code == 404
    assert isinstance(r.json()["detail"], str)
