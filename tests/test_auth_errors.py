import pytest

from conftest import ADMIN

ADMIN_CALLS = [
    ("post", "/resources", {"id": "a", "name": "A"}),
    ("patch", "/resources/a", {"name": "B"}),
    ("delete", "/resources/a", None),
    ("put", "/settings", {}),
    ("post", "/holidays", {"date": "2026-12-25", "name": "X"}),
    ("delete", "/holidays/2026-12-25", None),
    ("post", "/resources/a/closures", {"start": "2026-12-01T00:00", "end": "2026-12-02T00:00"}),
    ("delete", "/resources/a/closures/1", None),
    ("put", "/test/clock", {"now": "2026-12-15T14:20"}),
    ("post", "/test/reset", None),
]


@pytest.mark.parametrize("method,path,body", ADMIN_CALLS)
@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "secret-token"}, {"Authorization": "Basic secret-token"}],
)
def test_admin_endpoints_need_token(client, method, path, body, headers):
    client.post("/resources", json={"id": "a", "name": "A"}, headers=ADMIN)
    r = client.request(method, path, json=body, headers=headers)
    assert r.status_code == 401
    assert isinstance(r.json()["detail"], str)
    assert client.get("/resources").json()["contents"] == [{"id": "a", "name": "A"}]


@pytest.mark.parametrize(
    "content",
    [b"not json", b"[1, 2]", b'"text"', b""],
)
def test_malformed_body_is_400_with_string_detail(client, content):
    r = client.post("/resources", content=content, headers={**ADMIN, "Content-Type": "application/json"})
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)


def test_unknown_route_error_shape(client):
    r = client.get("/nope")
    assert r.status_code == 404
    assert isinstance(r.json()["detail"], str)
