"""A clock that can be frozen or advanced, so a multi-day run can be tested in seconds."""
from __future__ import annotations
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")

class Clock:
    def __init__(self, start: datetime | None = None):
        self._fixed = start
    def now(self) -> datetime:
        return self._fixed if self._fixed else datetime.now(CAIRO)
    def set(self, when: datetime) -> None:
        self._fixed = when
    def advance(self, **kw) -> datetime:
        self._fixed = self.now() + timedelta(**kw)
        return self._fixed

DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def add_working_days(start: datetime, n: int, active_days: list[str]) -> datetime:
    """`start` plus n working days (Cairo week: Sunday to Thursday by default), same time of day.
    A message sent Wednesday is followed up 2 working days later on Sunday, not on Friday."""
    out = start
    while n > 0:
        out += timedelta(days=1)
        if DAY_NAMES[out.weekday()] in active_days:
            n -= 1
    return out
