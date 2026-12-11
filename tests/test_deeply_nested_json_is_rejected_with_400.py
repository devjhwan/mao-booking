"""A malformed (absurdly nested) JSON body is invalid input: 400 {"detail": str}, not a 500."""

from fastapi.testclient import TestClient

from booking.app import create_app
from conftest import TOKEN

HEADERS = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}


def test_deeply_nested_body_is_400(tmp_path):
    client = TestClient(create_app(str(tmp_path / "b.db"), TOKEN, True), raise_server_exceptions=False)
    response = client.post("/resources", content="[" * 100000, headers=HEADERS)
    assert response.status_code == 400, response.text
    assert isinstance(response.json()["detail"], str)
