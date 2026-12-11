import pytest
from fastapi.testclient import TestClient

from booking.app import create_app

TOKEN = "secret-token"
ADMIN = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def make_client(tmp_path):
    def make(test_mode: bool = True) -> TestClient:
        return TestClient(create_app(str(tmp_path / "db" / "booking.db"), TOKEN, test_mode))

    return make


@pytest.fixture
def client(make_client):
    return make_client()
