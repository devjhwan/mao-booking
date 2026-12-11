import pytest

from conftest import ADMIN


def test_create_list_delete(client):
    for day in ("2026-12-25", "2026-01-01", "2026-09-25"):
        r = client.post("/holidays", json={"date": day, "name": f"H {day}"}, headers=ADMIN)
        assert r.status_code == 201
        assert r.json() == {"holiday": {"date": day, "name": f"H {day}"}, "affected": []}
    r = client.get("/holidays")
    assert r.status_code == 200
    assert [h["date"] for h in r.json()["contents"]] == ["2026-01-01", "2026-09-25", "2026-12-25"]

    r = client.delete("/holidays/2026-09-25", headers=ADMIN)
    assert r.status_code == 204
    assert r.content == b""
    assert [h["date"] for h in client.get("/holidays").json()["contents"]] == ["2026-01-01", "2026-12-25"]


def test_duplicate(client):
    client.post("/holidays", json={"date": "2026-12-25", "name": "A"}, headers=ADMIN)
    r = client.post("/holidays", json={"date": "2026-12-25", "name": "B"}, headers=ADMIN)
    assert r.status_code == 409
    assert client.get("/holidays").json()["contents"] == [{"date": "2026-12-25", "name": "A"}]


@pytest.mark.parametrize(
    "body",
    [
        {"date": "2026-02-30", "name": "x"},
        {"date": "2026-12-25T00:00", "name": "x"},
        {"date": "25/12/2026", "name": "x"},
        {"date": "2026-1-5", "name": "x"},
        {"date": 20261225, "name": "x"},
        {"name": "x"},
        {"date": "2026-12-25"},
    ],
)
def test_invalid(client, body):
    r = client.post("/holidays", json=body, headers=ADMIN)
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)
    assert client.get("/holidays").json()["contents"] == []


def test_delete_unknown(client):
    r = client.delete("/holidays/2026-12-25", headers=ADMIN)
    assert r.status_code == 404
    assert isinstance(r.json()["detail"], str)
