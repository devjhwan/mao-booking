import pytest

from conftest import ADMIN
from test_availability import WEEKLY, close, put_settings, set_now
from test_demo import make_demo  # noqa: F401

USER = {"X-User-Id": "alice"}
SPAN = {"start": "2026-12-15T10:00", "end": "2026-12-15T11:00"}


@pytest.fixture
def rooms(client):
    for rid, name in (("c", "Board Room"), ("a", "focus booth"), ("b", "Room A"), ("d", "Room A")):
        client.post("/resources", json={"id": rid, "name": name}, headers=ADMIN)
    set_now(client, "2026-12-01T09:10")
    return client


def search(client, **params):
    r = client.get("/availability", params={**SPAN, **params})
    assert r.status_code == 200
    return r.json()


def ids(body):
    return [x["id"] for x in body["contents"]]


def book(client, resource, start, end):
    body = {"resource_id": resource, "start": start, "end": end}
    assert client.post("/bookings", json=body, headers=USER).status_code == 201


def test_free_rooms_are_listed_by_name_then_id(rooms):
    assert search(rooms) == {
        "contents": [
            {"id": "c", "name": "Board Room"},
            {"id": "b", "name": "Room A"},
            {"id": "d", "name": "Room A"},
            {"id": "a", "name": "focus booth"},
        ],
        "page": 1,
        "size": 20,
        "content_length": 4,
        "total_length": 4,
        "total_pages": 1,
        "reason": None,
    }


def test_overlapping_booking_or_closure_excludes_the_room(rooms):
    book(rooms, "b", "2026-12-15T10:45", "2026-12-15T12:00")
    close(rooms, "2026-12-14T20:00", "2026-12-15T10:15", resource="c")
    book(rooms, "a", "2026-12-15T11:00", "2026-12-15T12:00")  # touches the span only
    close(rooms, "2026-12-15T09:00", "2026-12-15T10:00", resource="d")  # touches the span only
    assert ids(search(rooms)) == ["d", "a"]


def test_pagination(rooms):
    body = search(rooms, page=2, size=3)
    assert ids(body) == ["a"]
    assert (body["page"], body["size"], body["content_length"], body["total_length"], body["total_pages"]) == (
        2, 3, 1, 4, 2,
    )
    assert search(rooms, page=3, size=3)["contents"] == []
    assert rooms.get("/availability", params={**SPAN, "size": 0}).status_code == 400


def test_q_filters_by_name_ignoring_case(rooms):
    assert ids(search(rooms, q="ROOM")) == ["c", "b", "d"]
    assert ids(search(rooms, q="Booth")) == ["a"]
    assert search(rooms, q="hall")["total_length"] == 0
    assert ids(search(rooms, q="")) == ["c", "b", "d", "a"]


@pytest.mark.parametrize(
    "span,reason",
    [
        (("2026-12-15T17:00", "2026-12-15T19:00"), "booking must lie within one operating interval"),
        (("2026-12-19T10:00", "2026-12-19T11:00"), "booking must lie within one operating interval"),
        (("2026-12-25T10:00", "2026-12-25T11:00"), "booking must lie within one operating interval"),
        (("2026-12-01T09:00", "2026-12-01T10:00"), "start has already passed"),
        (("2026-12-09T10:00", "2026-12-09T11:00"), "date is beyond the booking window"),
    ],
)
def test_facility_rule_gives_empty_list_and_reason(rooms, span, reason):
    put_settings(rooms, booking_window={"unit": "week", "amount": 1})
    rooms.post("/holidays", json={"date": "2026-12-25", "name": "Christmas"}, headers=ADMIN)
    start, end = span
    body = search(rooms, start=start, end=end)
    assert (body["contents"], body["total_length"], body["total_pages"], body["reason"]) == ([], 0, 0, reason)
    r = rooms.post("/bookings", json={"resource_id": "a", "start": start, "end": end}, headers=USER)
    assert r.json()["detail"] == reason


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"start": SPAN["start"]},
        {"end": SPAN["end"]},
        {**SPAN, "start": "2026-12-15 10:00"},
        {**SPAN, "start": "2026-12-15T10:10"},
        {**SPAN, "end": "2026-12-15T10:00"},
        {**SPAN, "end": "2026-12-15T09:00"},
        {**SPAN, "end": "2026-12-16T11:00"},
        {**SPAN, "start": "2026-02-30T10:00", "end": "2026-02-30T11:00"},
    ],
)
def test_malformed_span_is_400(rooms, params):
    r = rooms.get("/availability", params=params)
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)


def test_resources_q(rooms):
    def listed(**params):
        r = rooms.get("/resources", params=params)
        assert r.status_code == 200
        return r.json()

    assert ids(listed(q="room a")) == ["b", "d"]
    assert listed(q="room a", size=1)["total_pages"] == 2
    assert ids(listed()) == ["a", "b", "c", "d"]


@pytest.mark.parametrize("path", ["/resources", "/availability"])
def test_q_longer_than_the_demo_limit_is_400(make_demo, path):
    client = make_demo()
    assert client.get(path, params={**SPAN, "q": "x" * 41}).status_code == 400
    assert client.get(path, params={**SPAN, "q": "x" * 40}).status_code == 200


def days(client, start, end, resource="a"):
    r = client.get(f"/resources/{resource}/availability", params={"from": start, "to": end})
    assert r.status_code == 200
    return r.json()["days"]


def test_multi_day_matches_each_single_day(rooms):
    put_settings(rooms, booking_window={"unit": "day", "amount": 3})
    rooms.post("/holidays", json={"date": "2026-12-02", "name": "Holiday"}, headers=ADMIN)
    book(rooms, "a", "2026-12-03T10:00", "2026-12-03T11:00")
    close(rooms, "2026-11-30T12:00", "2026-12-01T12:00", resource="a")
    result = days(rooms, "2026-11-30", "2026-12-05")
    assert result == [
        {"date": "2026-11-30", "free": []},
        {"date": "2026-12-01", "free": [["12:00", "18:00"]]},
        {"date": "2026-12-02", "free": []},
        {"date": "2026-12-03", "free": [["08:00", "10:00"], ["11:00", "18:00"]]},
        {"date": "2026-12-04", "free": [["08:00", "18:00"]]},
        {"date": "2026-12-05", "free": []},
    ]
    for day in result:
        assert rooms.get("/resources/a/availability", params={"date": day["date"]}).json() == day


def test_multi_day_removes_the_past_part_of_today(rooms):
    set_now(rooms, "2026-12-01T13:05")
    assert days(rooms, "2026-12-01", "2026-12-01") == [{"date": "2026-12-01", "free": [["13:15", "18:00"]]}]


def test_multi_day_range_limit(rooms):
    put_settings(rooms, weekly={**WEEKLY, "sat": [["08:00", "18:00"]], "sun": [["08:00", "18:00"]]})
    result = days(rooms, "2026-12-02", "2027-01-01")
    assert len(result) == 31
    assert result[-1] == {"date": "2027-01-01", "free": [["08:00", "18:00"]]}
    r = rooms.get("/resources/a/availability", params={"from": "2026-12-02", "to": "2027-01-02"})
    assert r.status_code == 400


@pytest.mark.parametrize(
    "params",
    [
        {"from": "2026-12-05", "to": "2026-12-04"},
        {"from": "2026-12-05"},
        {"to": "2026-12-05"},
        {"date": "2026-12-05", "from": "2026-12-05", "to": "2026-12-05"},
        {"date": "2026-12-05", "from": "2026-12-05"},
        {"date": "2026-12-05", "to": "2026-12-05"},
        {"from": "2026-12-5", "to": "2026-12-06"},
        {"from": "2026-12-05", "to": "2026-13-01"},
    ],
)
def test_bad_multi_day_parameters_are_400(rooms, params):
    r = rooms.get("/resources/a/availability", params=params)
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)


def test_multi_day_unknown_resource_is_404(rooms):
    r = rooms.get("/resources/ghost/availability", params={"from": "2026-12-05", "to": "2026-12-06"})
    assert r.status_code == 404


def test_openapi_declares_the_query_parameters(client):
    paths = client.get("/openapi.json").json()["paths"]

    def declared(path):
        return {p["name"] for p in paths[path]["get"]["parameters"] if p["in"] == "query"}

    assert declared("/availability") == {"start", "end", "q", "page", "size"}
    assert declared("/resources") == {"q", "page", "size"}
    assert declared("/resources/{resource_id}/availability") == {"date", "from", "to"}
