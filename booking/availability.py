"""Free time of a resource on one date, as facility-local minute spans."""

import calendar
from datetime import date, datetime, timedelta

from booking.validation import WEEKDAYS

SLOT_MINUTES = 15

Span = tuple[int, int]


def last_bookable_date(today: date, window: dict | None) -> date | None:
    if window is None:
        return None
    amount = window["amount"]
    if window["unit"] == "day":
        return today + timedelta(days=amount)
    if window["unit"] == "week":
        return today + timedelta(weeks=amount)
    month_index = today.month - 1 + amount
    year, month = today.year + month_index // 12, month_index % 12 + 1
    return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))


def operating_spans(day: date, settings: dict, is_holiday: bool) -> list[Span]:
    overrides = settings["date_overrides"]
    if day.isoformat() in overrides:
        intervals = overrides[day.isoformat()]
    elif is_holiday and not settings["open_on_holidays"]:
        intervals = []
    else:
        intervals = settings["weekly"][WEEKDAYS[day.weekday()]]
    return [(_to_minutes(start), _to_minutes(end)) for start, end in intervals]


def span_on(day: date, start: datetime, end: datetime) -> Span | None:
    """The part of [start, end) that falls on `day`, or None."""
    day_start = datetime.combine(day, datetime.min.time())
    lo = max(start, day_start)
    hi = min(end, day_start + timedelta(days=1))
    if lo >= hi:
        return None
    return (int((lo - day_start).total_seconds()) // 60, int((hi - day_start).total_seconds()) // 60)


def subtract(spans: list[Span], removed: list[Span]) -> list[Span]:
    result = []
    for start, end in spans:
        pieces = [(start, end)]
        for cut_start, cut_end in removed:
            pieces = [
                piece
                for lo, hi in pieces
                for piece in ((lo, min(hi, cut_start)), (max(lo, cut_end), hi))
                if piece[0] < piece[1]
            ]
        result.extend(pieces)
    return result


def merge(spans: list[Span]) -> list[Span]:
    merged: list[Span] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def free_intervals(
    day: date, now: datetime, settings: dict, is_holiday: bool, busy: list[tuple[datetime, datetime]]
) -> list[list[str]]:
    """Operating time of `day` minus `busy` periods, limited to [now, last bookable date]."""
    today = now.date()
    last = last_bookable_date(today, settings["booking_window"])
    if day < today or (last is not None and day > last):
        return []
    removed = [span for start, end in busy if (span := span_on(day, start, end))]
    if day == today:
        minutes = now.hour * 60 + now.minute
        removed.append((0, -(-minutes // SLOT_MINUTES) * SLOT_MINUTES))
    spans = merge(subtract(operating_spans(day, settings, is_holiday), removed))
    return [[_to_hhmm(start), _to_hhmm(end)] for start, end in spans]


def _to_minutes(value: str) -> int:
    return int(value[:2]) * 60 + int(value[3:])


def _to_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"
