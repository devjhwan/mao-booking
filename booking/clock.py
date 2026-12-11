from datetime import UTC, datetime
from zoneinfo import ZoneInfo


class Clock:
    """The current instant, read as facility-local time: the real clock, or an instant fixed in test mode."""

    def __init__(self) -> None:
        self.fixed: datetime | None = None

    def fix(self, local: datetime, timezone: str) -> None:
        """Fixes the instant that reads as `local` in `timezone`."""
        self.fixed = local.replace(tzinfo=ZoneInfo(timezone))

    def now(self, timezone: str) -> datetime:
        instant = self.fixed or datetime.now(UTC)
        return instant.astimezone(ZoneInfo(timezone)).replace(tzinfo=None, microsecond=0)
