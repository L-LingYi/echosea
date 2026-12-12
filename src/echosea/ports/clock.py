"""Injected clock port so domain/cognition never call datetime.now() directly."""

from datetime import datetime, timedelta, timezone, tzinfo
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    """Real wall-clock implementation for production runtime."""

    def __init__(self, tz: tzinfo = timezone(timedelta(hours=8))) -> None:
        self._tz = tz

    def now(self) -> datetime:
        return datetime.now(tz=self._tz)


class VirtualClock:
    """Controllable clock for deterministic replay and time-skipping tests."""

    def __init__(self, start: datetime) -> None:
        if start.tzinfo is None or start.utcoffset() is None:
            raise ValueError("VirtualClock start time must be timezone-aware")
        self._current = start

    def now(self) -> datetime:
        return self._current

    def set(self, target: datetime) -> datetime:
        if target.tzinfo is None or target.utcoffset() is None:
            raise ValueError("VirtualClock target time must be timezone-aware")
        self._current = target
        return self._current

    def advance(
        self,
        *,
        seconds: float = 0.0,
        minutes: float = 0.0,
        hours: float = 0.0,
        days: float = 0.0,
    ) -> datetime:
        self._current += timedelta(
            seconds=seconds, minutes=minutes, hours=hours, days=days
        )
        return self._current
