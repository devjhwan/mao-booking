"""Demo mode (BOOKING_DEMO=1): limits for a public demo, and the demo data that a reset restores."""

from datetime import date, datetime, time, timedelta

from booking.clock import Clock
from booking.store import Store
from booking.validation import WEEKDAYS, format_instant

TIMEZONE = "America/Chicago"
RESET_TIME = time(4, 0)
MAX_RESOURCES = 50
MAX_BOOKINGS = 2000
MAX_LOGS = 20000
MAX_INPUT_LENGTH = 40
DEMO_USER = "demo-carol"

SETTINGS = {
    "timezone": TIMEZONE,
    "weekly": {**{day: [["08:00", "18:00"]] for day in WEEKDAYS[:5]}, "sat": [], "sun": []},
    "date_overrides": {},
    "open_on_holidays": False,
    "booking_window": None,
}
RESOURCES = (("room-a", "Room A"), ("room-b", "Room B"), ("focus-booth", "Focus Booth"), ("board-room", "Board Room"))
# Board Room is closed on the afternoon of the first open Friday after the reset day.
BOARD_ROOM_CLOSURE = ("board-room", "12:00", "18:00", "Closed Friday afternoon")
# (resource, open days after the reset day, start, end)
BOOKINGS = (
    ("room-a", 1, "10:00", "11:00"),
    ("board-room", 1, "09:00", "10:00"),
    ("room-b", 1, "13:00", "14:30"),
    ("focus-booth", 2, "09:00", "10:00"),
)


def longest_string(value: object) -> int:
    """The length of the longest string in a JSON value, its object keys included."""
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return max((max(len(k), longest_string(v)) for k, v in value.items()), default=0)
    if isinstance(value, list):
        return max(map(longest_string, value), default=0)
    return 0


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th `weekday` (0 = Monday) of the month; n = -1 is the last."""
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    last = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: date) -> date:
    """A fixed-date holiday on a Saturday is observed the Friday before, on a Sunday the Monday after."""
    return day + timedelta(days={5: -1, 6: 1}.get(day.weekday(), 0))


def federal_holidays(year: int) -> list[tuple[str, str]]:
    """The US federal holidays of `year` as (observed date, name)."""
    fixed = [
        (date(year, 1, 1), "New Year's Day"),
        (date(year, 6, 19), "Juneteenth"),
        (date(year, 7, 4), "Independence Day"),
        (date(year, 11, 11), "Veterans Day"),
        (date(year, 12, 25), "Christmas Day"),
    ]
    holidays = [(_observed(day), name if _observed(day) == day else f"{name} (observed)") for day, name in fixed]
    holidays += [
        (_nth_weekday(year, 1, 0, 3), "Martin Luther King Jr. Day"),
        (_nth_weekday(year, 2, 0, 3), "Washington's Birthday"),
        (_nth_weekday(year, 5, 0, -1), "Memorial Day"),
        (_nth_weekday(year, 9, 0, 1), "Labor Day"),
        (_nth_weekday(year, 10, 0, 2), "Columbus Day"),
        (_nth_weekday(year, 11, 3, 4), "Thanksgiving Day"),
    ]
    return sorted((day.isoformat(), name) for day, name in holidays)


def reset(store: Store, now: datetime) -> None:
    """Replaces all data with the demo data of the day of `now` (America/Chicago local time)."""
    at, today = format_instant(now), now.date()
    store.reset(SETTINGS)
    holidays = dict(federal_holidays(today.year) + federal_holidays(today.year + 1))
    for day, name in holidays.items():
        store.create_holiday(day, name, at, today)
    for resource_id, name in RESOURCES:
        store.create_resource(resource_id, name, at)

    def open_days():
        day = today
        while True:
            day += timedelta(days=1)
            if day.weekday() < 5 and day.isoformat() not in holidays:
                yield day

    resource_id, start, end, reason = BOARD_ROOM_CLOSURE
    friday = next(day for day in open_days() if day.weekday() == 4)
    store.create_closure(resource_id, f"{friday}T{start}", f"{friday}T{end}", reason, at, today)

    days = open_days()
    open_days = [next(days) for _ in range(max(n for _, n, _, _ in BOOKINGS))]
    for resource_id, n, start, end in BOOKINGS:
        day = open_days[n - 1]
        store.create_booking(resource_id, DEMO_USER, f"{day}T{start}", f"{day}T{end}", at)


def next_reset(now: datetime) -> datetime:
    """The first daily reset time after `now`, both America/Chicago local times."""
    today = datetime.combine(now.date(), RESET_TIME)
    return today if today > now else today + timedelta(days=1)


class DailyReset:
    """Resets the demo data once the daily reset time has come; a reset time that passes while the server
    is down is skipped."""

    def __init__(self, store: Store, clock: Clock) -> None:
        self.store = store
        self.clock = clock
        self.due = next_reset(self.now())

    def now(self) -> datetime:
        return self.clock.now(TIMEZONE)

    def run(self) -> None:
        """Resets the demo data now."""
        reset(self.store, self.now())

    def tick(self) -> bool:
        """Resets the demo data if the reset time has come; True if it did."""
        now = self.now()
        if now < self.due:
            return False
        reset(self.store, now)
        self.due = next_reset(now)
        return True
