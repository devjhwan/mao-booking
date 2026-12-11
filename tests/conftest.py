import re

import pytest
from fastapi.testclient import TestClient

from booking.app import create_app

TOKEN = "secret-token"
ADMIN = {"Authorization": f"Bearer {TOKEN}"}
UUID4_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


@pytest.fixture
def make_client(tmp_path):
    def make(test_mode: bool = True) -> TestClient:
        return TestClient(create_app(str(tmp_path / "db" / "booking.db"), TOKEN, test_mode))

    return make


@pytest.fixture
def client(make_client):
    return make_client()


def is_uuid4(value) -> bool:
    return isinstance(value, str) and UUID4_RE.fullmatch(value) is not None
