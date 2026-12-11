"""Strings that cannot be stored as text (lone UTF-16 surrogates, valid in JSON
as "\\ud800") are invalid input: they must give 400 {"detail": str}, not a 500."""

import pytest
from fastapi.testclient import TestClient

from booking.app import create_app
from conftest import TOKEN

HEADERS = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}


@pytest.fixture
def raw_client(tmp_path):
    client = TestClient(create_app(str(tmp_path / "b.db"), TOKEN, True), raise_server_exceptions=False)
    assert client.post("/resources", content='{"id":"room","name":"Room"}', headers=HEADERS).status_code == 201
    return client


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("POST", "/resources", '{"id":"other","name":"\\ud800"}'),
        ("PATCH", "/resources/room", '{"name":"\\ud800"}'),
        ("POST", "/holidays", '{"date":"2026-12-25","name":"\\ud800"}'),
        (
            "POST",
            "/resources/room/closures",
            '{"start":"2026-12-15T10:00","end":"2026-12-15T11:00","reason":"\\udc00"}',
        ),
    ],
)
def test_lone_surrogate_text_is_400(raw_client, method, path, body):
    response = raw_client.request(method, path, content=body, headers=HEADERS)
    assert response.status_code == 400, response.text
    assert isinstance(response.json()["detail"], str)
