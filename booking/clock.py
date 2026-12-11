from datetime import datetime
from zoneinfo import ZoneInfo


class Clock:
    """Facility-local "now": the real clock, or a fixed time set in test mode."""

    def __init__(self) -> None:
        self.fixed: datetime | None = None

    def now(self, timezone: str) -> datetime:
        if self.fixed is not None:
            return self.fixed
        return datetime.now(ZoneInfo(timezone)).replace(tzinfo=None, second=0, microsecond=0)
