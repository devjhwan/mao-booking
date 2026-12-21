"""Parsing of request input. Every failure raises a 400 with a string detail."""

import re
from collections.abc import Mapping
from datetime import date, datetime
from zoneinfo import available_timezones

from fastapi import HTTPException

DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TIME_RE = re.compile(r"[0-9]{2}:[0-9]{2}")
DATETIME_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}")
RESOURCE_ID_RE = re.compile(r"[a-z0-9-]+")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
MAX_PAGE_SIZE = 100
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# The booking window reaches at most one year ahead.
MAX_WINDOW = {"day": 365, "week": 52, "month": 12}

DEFAULT_SETTINGS = {
    "timezone": "Asia/Seoul",
    "weekly": {
        **{day: [["08:00", "18:00"]] for day in WEEKDAYS[:5]},
        "sat": [],
        "sun": [],
    },
    "date_overrides": {},
    "open_on_holidays": False,
    "booking_window": None,
}


def bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=detail)


def require_object(body: object) -> dict:
    if not isinstance(body, dict):
        raise bad("request body must be a JSON object")
    return body


def require_str(body: dict, field: str) -> str:
    if field not in body:
        raise bad(f"missing field: {field}")
    value = body[field]
    if not isinstance(value, str):
        raise bad(f"{field} must be a string")
    return value


def parse_resource_id(value: object) -> str:
    if not isinstance(value, str) or not RESOURCE_ID_RE.fullmatch(value):
        raise bad("id must be non-empty and use only a-z, 0-9 and '-'")
    return value


def parse_date(value: object, field: str = "date") -> str:
    if isinstance(value, str) and DATE_RE.fullmatch(value):
        try:
            date.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise bad(f"{field} must be a valid date YYYY-MM-DD")


def parse_datetime(value: object, field: str) -> datetime:
    if isinstance(value, str) and DATETIME_RE.fullmatch(value):
        try:
            return datetime.strptime(value, "%Y-%m-%dT%H:%M")
        except ValueError:
            pass
    raise bad(f"{field} must be a valid date-time YYYY-MM-DDTHH:MM")


def parse_slot_datetime(value: object, field: str) -> datetime:
    parsed = parse_datetime(value, field)
    if parsed.minute % 15:
        raise bad(f"{field} must be on a 15-minute boundary")
    return parsed


def parse_booking_span(start: object, end: object) -> tuple[datetime, datetime]:
    """The start and end of a booking-shaped span: 15-minute boundaries, the same date, end after start."""
    start, end = parse_slot_datetime(start, "start"), parse_slot_datetime(end, "end")
    if start >= end:
        raise bad("start must be before end")
    if start.date() != end.date():
        raise bad("start and end must be on the same date")
    return start, end


def format_datetime(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M")


def format_instant(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S")


def parse_uuid(value: str, field: str) -> str:
    if not UUID_RE.fullmatch(value):
        raise bad(f"{field} must be a UUID")
    return value.lower()


def _parse_number(query: Mapping[str, str], field: str, default: int, maximum: int | None) -> int:
    if field not in query:
        return default
    value = query[field]
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= (maximum or int(value)):
        limit = f"1 to {maximum}" if maximum else "1 or more"
        raise bad(f"{field} must be an integer from {limit}")
    return int(value)


def parse_page(query: Mapping[str, str]) -> tuple[int, int]:
    """page (from 1, default 1) and size (1 to 100, default 20) of a paginated list."""
    return _parse_number(query, "page", 1, None), _parse_number(query, "size", 20, MAX_PAGE_SIZE)


def _minutes(value: object, where: str, allow_end_of_day: bool) -> int:
    if not isinstance(value, str) or not TIME_RE.fullmatch(value):
        raise bad(f"{where}: time must be HH:MM")
    hours, minutes = int(value[:2]), int(value[3:])
    if value == "24:00" and allow_end_of_day:
        return 24 * 60
    if hours > 23 or minutes > 59:
        raise bad(f"{where}: invalid time {value}")
    if minutes % 15:
        raise bad(f"{where}: {value} is not on a 15-minute boundary")
    return hours * 60 + minutes


def _parse_intervals(value: object, where: str) -> list[list[str]]:
    if not isinstance(value, list):
        raise bad(f"{where}: must be a list of [start, end] intervals")
    spans = []
    for interval in value:
        if not isinstance(interval, list) or len(interval) != 2:
            raise bad(f"{where}: each interval must be [start, end]")
        start = _minutes(interval[0], where, allow_end_of_day=False)
        end = _minutes(interval[1], where, allow_end_of_day=True)
        if start >= end:
            raise bad(f"{where}: interval start must be before its end")
        spans.append((start, end))
    spans.sort()
    for (_, prev_end), (next_start, _) in zip(spans, spans[1:]):
        if next_start < prev_end:
            raise bad(f"{where}: intervals overlap")
    return [list(interval) for interval in value]


def _parse_booking_window(value: object) -> dict | None:
    if value is None:
        return None
    if (
        not isinstance(value, dict)
        or set(value) != {"unit", "amount"}
        or value["unit"] not in MAX_WINDOW
        or not isinstance(value["amount"], int)
        or isinstance(value["amount"], bool)
        or not 1 <= value["amount"] <= MAX_WINDOW[value["unit"]]
    ):
        raise bad(
            'booking_window must be null or {"unit": "day"|"week"|"month", "amount": integer from 1},'
            " at most 365 days, 52 weeks or 12 months"
        )
    return {"unit": value["unit"], "amount": value["amount"]}


def parse_settings(body: object) -> dict:
    body = require_object(body)
    missing = set(DEFAULT_SETTINGS) - set(body)
    if missing:
        raise bad(f"missing field: {sorted(missing)[0]}")
    unknown = set(body) - set(DEFAULT_SETTINGS)
    if unknown:
        raise bad(f"unknown field: {sorted(unknown)[0]}")

    timezone = body["timezone"]
    if not isinstance(timezone, str) or timezone not in available_timezones():
        raise bad("timezone must be a valid IANA time zone name")

    weekly = body["weekly"]
    if not isinstance(weekly, dict):
        raise bad("weekly must be an object")
    for day in WEEKDAYS:
        if day not in weekly:
            raise bad(f"weekly: missing day {day}")
    if set(weekly) - set(WEEKDAYS):
        raise bad(f"weekly: unknown day {sorted(set(weekly) - set(WEEKDAYS))[0]}")

    overrides = body["date_overrides"]
    if not isinstance(overrides, dict):
        raise bad("date_overrides must be an object")

    if not isinstance(body["open_on_holidays"], bool):
        raise bad("open_on_holidays must be a boolean")

    return {
        "timezone": timezone,
        "weekly": {day: _parse_intervals(weekly[day], f"weekly.{day}") for day in WEEKDAYS},
        "date_overrides": {
            parse_date(day, "date_overrides key"): _parse_intervals(intervals, f"date_overrides.{day}")
            for day, intervals in sorted(overrides.items())
        },
        "open_on_holidays": body["open_on_holidays"],
        "booking_window": _parse_booking_window(body["booking_window"]),
    }
