"""Free time of a resource on one date, as facility-local minute spans."""

import calendar
from datetime import date, datetime, timedelta

from booking.validation import WEEKDAYS

SLOT_MINUTES = 15
DAY_MINUTES = 24 * 60

Span = tuple[int, int]


def last_bookable_date(today: date, window: dict | None) -> date | None:
    """None when there is no limit, including a window that reaches past the calendar's end."""
    if window is None:
        return None
    amount = window["amount"]
    if window["unit"] == "month":
        month_index = today.month - 1 + amount
        year, month = today.year + month_index // 12, month_index % 12 + 1
        if year > date.max.year:
            return None
        return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))
    days = amount * 7 if window["unit"] == "week" else amount
    if days > (date.max - today).days:
        return None
    return today + timedelta(days=days)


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
    if start.date() > day or end.date() < day:
        return None
    lo = 0 if start.date() < day else start.hour * 60 + start.minute
    hi = DAY_MINUTES if end.date() > day else end.hour * 60 + end.minute
    return (lo, hi) if lo < hi else None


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
        seconds = (now.hour * 60 + now.minute) * 60 + now.second
        removed.append((0, -(-seconds // (SLOT_MINUTES * 60)) * SLOT_MINUTES))
    spans = merge(subtract(operating_spans(day, settings, is_holiday), removed))
    return [[_to_hhmm(start), _to_hhmm(end)] for start, end in spans]


def booking_error(start: datetime, end: datetime, now: datetime, settings: dict, is_holiday: bool) -> str | None:
    """Why a same-date booking [start, end) breaks a facility rule, or None if it does not."""
    day = start.date()
    span = span_on(day, start, end)
    if not any(lo <= span[0] and span[1] <= hi for lo, hi in operating_spans(day, settings, is_holiday)):
        return "booking must lie within one operating interval"
    if start < now:
        return "start has already passed"
    last = last_bookable_date(now.date(), settings["booking_window"])
    if last is not None and day > last:
        return "date is beyond the booking window"
    return None


def usable_parts(
    start: datetime, end: datetime, today: date, settings: dict, is_holiday: bool, closures: list[tuple[datetime, datetime]]
) -> list[list[str]]:
    """The pieces of a same-date booking [start, end) that each lie inside one operating interval, outside every
    closure, on a date inside the booking window; earliest first, as [start, end] date-times."""
    day = start.date()
    last = last_bookable_date(today, settings["booking_window"])
    if last is not None and day > last:
        return []
    lo, hi = span_on(day, start, end)
    inside = [(max(lo, a), min(hi, b)) for a, b in operating_spans(day, settings, is_holiday) if max(lo, a) < min(hi, b)]
    closed = [span for c_start, c_end in closures if (span := span_on(day, c_start, c_end))]
    return [[f"{day}T{_to_hhmm(a)}", f"{day}T{_to_hhmm(b)}"] for a, b in sorted(subtract(inside, closed))]


def _to_minutes(value: str) -> int:
    return int(value[:2]) * 60 + int(value[3:])


def _to_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"
