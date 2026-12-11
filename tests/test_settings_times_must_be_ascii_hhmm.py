"""Settings times must be "HH:MM". A time written with non-ASCII digits
(Arabic-Indic "٠٨:00") is not that format; it must be rejected with 400 and
settings must stay unchanged, instead of being stored and served back verbatim."""

import copy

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


def test_non_ascii_digit_time_is_rejected(client):
    body = copy.deepcopy(DEFAULT)
    body["weekly"]["mon"] = [["٠٨:00", "18:00"]]
    response = client.put("/settings", json=body, headers=ADMIN)
    assert response.status_code == 400, response.text
    assert client.get("/settings").json() == DEFAULT
