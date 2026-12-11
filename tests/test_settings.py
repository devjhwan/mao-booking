import copy

import pytest

from conftest import ADMIN

DEFAULT = {
    "timezone": "Asia/Seoul",
    "weekly": {
        "mon": [["08:00", "18:00"]],
        "tue": [["08:00", "18:00"]],
        "wed": [["08:00", "18:00"]],
        "thu": [["08:00", "18:00"]],
        "fri": [["08:00", "18:00"]],
        "sat": [],
        "sun": [],
    },
    "date_overrides": {},
    "open_on_holidays": False,
    "booking_window": None,
}

VALID = {
    "timezone": "Europe/Madrid",
    "weekly": {
        "mon": [["09:00", "12:00"], ["13:00", "18:00"]],
        "tue": [["13:00", "18:00"], ["09:00", "13:00"]],
        "wed": [],
        "thu": [["00:00", "24:00"]],
        "fri": [["08:15", "17:45"]],
        "sat": [["10:00", "14:00"]],
        "sun": [],
    },
    "date_overrides": {"2026-12-24": [["08:00", "12:00"]], "2026-12-31": []},
    "open_on_holidays": True,
    "booking_window": {"unit": "week", "amount": 2},
}


def test_default(client):
    r = client.get("/settings")
    assert r.status_code == 200
    assert r.json() == DEFAULT


@pytest.mark.parametrize("window", [None, {"unit": "day", "amount": 1}, {"unit": "month", "amount": 3}, VALID["booking_window"],
                                    {"unit": "day", "amount": 365}, {"unit": "week", "amount": 52},
                                    {"unit": "month", "amount": 12}])
def test_put_replaces_whole(client, window):
    settings = {**VALID, "booking_window": window}
    r = client.put("/settings", json=settings, headers=ADMIN)
    assert r.status_code == 200
    assert r.json() == {"settings": settings, "affected": []}
    assert client.get("/settings").json() == settings


def mutate(path, value):
    settings = copy.deepcopy(VALID)
    target = settings
    for key in path[:-1]:
        target = target[key]
    if value is DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return settings


DELETE = object()

INVALID = [
    (("weekly", "mon"), [["09:10", "12:00"]]),  # not 15-minute boundary
    (("weekly", "mon"), [["09:00", "12:05"]]),
    (("date_overrides", "2026-12-24"), [["08:00", "08:07"]]),
    (("weekly", "mon"), [["12:00", "09:00"]]),  # start not before end
    (("weekly", "mon"), [["09:00", "09:00"]]),
    (("weekly", "mon"), [["09:00", "12:00"], ["11:45", "13:00"]]),  # overlap
    (("date_overrides", "2026-12-24"), [["08:00", "12:00"], ["10:00", "11:00"]]),
    (("weekly", "mon"), [["9:00", "12:00"]]),
    (("weekly", "mon"), [["25:00", "26:00"]]),
    (("weekly", "mon"), [["24:00", "24:15"]]),
    (("weekly", "mon"), [["09:00"]]),
    (("weekly", "mon"), None),
    (("timezone",), "Mars/Base"),
    (("timezone",), "+09:00"),
    (("timezone",), 9),
    (("weekly", "sun"), DELETE),  # weekly key missing
    (("weekly", "funday"), []),
    (("weekly",), []),
    (("date_overrides",), []),
    (("date_overrides", "2026-02-30"), []),
    (("date_overrides", "26-12-01"), []),
    (("open_on_holidays",), "yes"),
    (("booking_window",), {"unit": "year", "amount": 1}),
    (("booking_window",), {"unit": "day", "amount": 0}),
    (("booking_window",), {"unit": "day", "amount": 366}),
    (("booking_window",), {"unit": "week", "amount": 53}),
    (("booking_window",), {"unit": "month", "amount": 13}),
    (("booking_window",), {"unit": "day", "amount": 1.5}),
    (("booking_window",), {"unit": "day", "amount": True}),
    (("booking_window",), {"unit": "day"}),
    (("booking_window",), 3),
    (("timezone",), DELETE),  # no partial update
    (("booking_window",), DELETE),
]


@pytest.mark.parametrize("path,value", INVALID)
def test_invalid_is_400_and_changes_nothing(client, path, value):
    r = client.put("/settings", json=mutate(path, value), headers=ADMIN)
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)
    assert client.get("/settings").json() == DEFAULT


def test_settings_persist_across_restart(make_client):
    make_client().put("/settings", json=VALID, headers=ADMIN)
    assert make_client().get("/settings").json() == VALID
