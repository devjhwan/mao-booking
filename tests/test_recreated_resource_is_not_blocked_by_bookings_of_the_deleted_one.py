"""A resource created with the id of a deleted one starts empty, as it did before bookings were kept on
deletion (its closures are removed too). Kept bookings of the deleted resource must not occupy its time."""

from conftest import ADMIN
from test_availability import free, set_now
from test_bookings import book

BOB = {"X-User-Id": "bob"}


def recreate_after_booking(client):
    client.post("/resources", json={"id": "room", "name": "Room"}, headers=ADMIN)
    set_now(client, "2026-12-01T00:00")
    assert book(client, "2026-12-15T09:00", "2026-12-15T10:00").status_code == 201
    assert client.delete("/resources/room", headers=ADMIN).status_code == 200
    assert client.post("/resources", json={"id": "room", "name": "Studio"}, headers=ADMIN).status_code == 201


def test_recreated_resource_shows_all_operating_time_free(client):
    recreate_after_booking(client)
    assert free(client, "2026-12-15") == [["08:00", "18:00"]]


def test_recreated_resource_can_be_booked_at_the_deleted_resources_booked_time(client):
    recreate_after_booking(client)
    r = book(client, "2026-12-15T09:00", "2026-12-15T10:00", headers=BOB)
    assert r.status_code == 201, r.json()
    assert r.json()["resource_name"] == "Studio"
