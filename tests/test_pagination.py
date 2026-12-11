import pytest

from conftest import ADMIN
from test_availability import set_now
from test_bookings import assert_error, book

PAGED = ["/resources", "/holidays", "/bookings", "/logs"]


def fill(client, count):
    """Adds `count` items to each paginated list (and as many log entries as changes)."""
    set_now(client, "2026-12-01T00:00")
    for i in range(count):
        client.post("/resources", json={"id": f"r{i}", "name": f"R{i}"}, headers=ADMIN)
        client.post("/holidays", json={"date": f"2027-01-{i + 1:02d}", "name": "H"}, headers=ADMIN)
        assert book(client, "2026-12-15T09:00", "2026-12-15T10:00", resource=f"r{i}").status_code == 201


def get(client, path, **params):
    r = client.get(path, params=params, headers=ADMIN)
    assert r.status_code == 200
    return r.json()


@pytest.mark.parametrize("path", PAGED)
def test_empty_list(client, path):
    assert get(client, path) == {
        "contents": [], "page": 1, "size": 20, "content_length": 0, "total_length": 0, "total_pages": 0,
    }


@pytest.mark.parametrize("path", PAGED)
def test_pages(client, path):
    fill(client, 5)
    everything = get(client, path, size=100)["contents"]
    total = len(everything)
    assert total >= 5
    pages = -(-total // 2)
    for page in range(1, pages + 1):
        body = get(client, path, page=page, size=2)
        expected = everything[(page - 1) * 2:page * 2]
        assert body == {
            "contents": expected, "page": page, "size": 2, "content_length": len(expected),
            "total_length": total, "total_pages": pages,
        }
    past = get(client, path, page=pages + 1, size=2)
    assert past["contents"] == [] and past["content_length"] == 0 and past["total_length"] == total
    assert get(client, path, page=10**30)["contents"] == []


def test_default_size_is_20(client):
    set_now(client, "2026-12-01T00:00")
    for i in range(21):
        client.post("/resources", json={"id": f"r{i:02d}", "name": "R"}, headers=ADMIN)
    body = get(client, "/resources")
    assert [r["id"] for r in body["contents"]] == [f"r{i:02d}" for i in range(20)]
    assert (body["page"], body["size"], body["total_length"], body["total_pages"]) == (1, 20, 21, 2)
    assert [r["id"] for r in get(client, "/resources", page=2)["contents"]] == ["r20"]
    assert len(get(client, "/resources", size=100)["contents"]) == 21


def test_filters_apply_before_paging(client):
    fill(client, 3)
    body = get(client, "/bookings", resource_id="r1", size=1)
    assert [b["resource_id"] for b in body["contents"]] == ["r1"]
    assert (body["total_length"], body["total_pages"]) == (1, 1)
    body = get(client, "/logs", type="resource.added", size=2, page=2)
    assert [e["resource_id"] for e in body["contents"]] == ["r0"]
    assert (body["total_length"], body["total_pages"]) == (3, 2)


@pytest.mark.parametrize("path", PAGED)
@pytest.mark.parametrize(
    "params",
    [{"page": "0"}, {"page": "-1"}, {"page": "x"}, {"page": ""}, {"page": "1.0"}, {"page": "²"},
     {"size": "0"}, {"size": "101"}, {"size": "x"}, {"size": ""}, {"size": "-5"}],
)
def test_bad_page_or_size_is_400(client, path, params):
    assert_error(client.get(path, params=params, headers=ADMIN), 400)


def test_plain_lists_stay_lists(client):
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    assert client.get("/resources/room/closures").json() == []
    assert client.get("/me/bookings", headers={"X-User-Id": "alice"}).json() == []
