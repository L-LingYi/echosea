"""Global + per-channel internal state machine driven by injected clock time."""

from datetime import datetime, timedelta

from pydantic import BaseModel, Field


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class CircadianConfig(BaseModel):
    sleep_start_hour: int = 2
    sleep_start_minute: int = 30
    wake_hour: int = 7
    wake_minute: int = 0
    nap_start_hour: int = 12
    nap_start_minute: int = 30
    nap_end_hour: int = 14
    nap_end_minute: int = 30
    peak_hours: list[int] = Field(default_factory=lambda: [14, 15, 20, 21, 22])

    def target_energy(self, local_hour: int) -> float:
        """Return natural circadian energy baseline (0~100) for a given local hour."""
        if self.sleep_start_hour <= local_hour < self.wake_hour:
            return 16.0
        if local_hour == 0:
            return 35.0
        if local_hour in self.peak_hours:
            return 85.0
        return 68.0

    def is_sleep_window(self, local_hour: int) -> bool:
        return self.sleep_start_hour <= local_hour < self.wake_hour

    def is_sleep_time(self, now: datetime, *, wake_jitter_minutes: int = 0) -> bool:
        """Exact minute-level sleep window check (default 01:00 ~ 08:30 + jitter)."""
        minute_of_day = now.hour * 60 + now.minute
        start_min = self.sleep_start_hour * 60 + self.sleep_start_minute
        wake_min = self.wake_hour * 60 + self.wake_minute + max(0, int(wake_jitter_minutes))
        return start_min <= minute_of_day < wake_min

    def is_nap_window(self, now: datetime) -> bool:
        """Minute-level elastic nap window check (default 12:30 ~ 14:30)."""
        minute_of_day = now.hour * 60 + now.minute
        start_min = self.nap_start_hour * 60 + self.nap_start_minute
        end_min = self.nap_end_hour * 60 + self.nap_end_minute
        return start_min <= minute_of_day < end_min


class GlobalState(BaseModel):
    """Agent-wide circadian energy and sleep/nap state shared across all channels."""

    energy: float = Field(default=75.0, ge=0.0, le=100.0)
    last_late_night_wakeup_date: str | None = None
    sleep_state: str = "awake"  # "awake" | "sleeping" | "napping"
    wake_jitter_minutes: int = 10
    wake_date: str | None = None
    nap_until: datetime | None = None
    nap_date: str | None = None
    just_woke_from_nap_until: datetime | None = None
    sleep_defer_until: datetime | None = None
    just_woke_by_ping_until: datetime | None = None
    last_updated_at: datetime

    def is_just_woke_from_nap(self, now: datetime) -> bool:
        return (
            self.just_woke_from_nap_until is not None
            and now <= self.just_woke_from_nap_until
        )

    def is_sleep_interrupted(self, now: datetime) -> bool:
        return (
            self.just_woke_by_ping_until is not None
            and now <= self.just_woke_by_ping_until
        )

    def mark_late_night_activity(self, now: datetime) -> None:
        """Record that the bot stayed up / interacted during local 01:00~04:59."""
        if 1 <= now.hour < 5:
            self.last_late_night_wakeup_date = now.date().isoformat()

    def had_late_night_today(self, now: datetime) -> bool:
        return self.last_late_night_wakeup_date == now.date().isoformat()

    def drift_to(self, now: datetime, circadian: CircadianConfig) -> None:
        elapsed_hours = max(0.0, (now - self.last_updated_at).total_seconds() / 3600.0)
        if elapsed_hours <= 0.0:
            return
        target = circadian.target_energy(now.hour)
        # Smooth exponential pull toward circadian baseline (~35% per hour),
        # slightly slower morning recovery (09:30~11:30) after a late-night wakeup.
        minute_of_day = now.hour * 60 + now.minute
        rate = 0.35
        if (
            target > self.energy
            and self.had_late_night_today(now)
            and 570 <= minute_of_day <= 690
        ):
            rate = 0.20
        factor = min(1.0, elapsed_hours * rate)
        self.energy = _clamp(self.energy + (target - self.energy) * factor, 0.0, 100.0)
        self.last_updated_at = now

    def spend_energy(self, amount: float) -> None:
        self.energy = _clamp(self.energy - amount, 0.0, 100.0)


class ChannelState(BaseModel):
    """Channel-scoped mood, social battery, and expression urge."""

    channel_id: str
    mood: float = Field(default=0.15, ge=-1.0, le=1.0)
    social_battery: float = Field(default=75.0, ge=0.0, le=100.0)
    urge: float = Field(default=20.0, ge=0.0, le=100.0)
    active_thread_until: datetime | None = None
    unanswered_chime_in: bool = False
    last_updated_at: datetime

    def drift_to(self, now: datetime) -> None:
        elapsed_minutes = max(0.0, (now - self.last_updated_at).total_seconds() / 60.0)
        if elapsed_minutes <= 0.0:
            return
        # Mood gently returns toward neutral-warm (+0.10); battery recovers over idle hours
        mood_pull = min(1.0, elapsed_minutes / 180.0)
        self.mood = _clamp(self.mood + (0.10 - self.mood) * mood_pull, -1.0, 1.0)

        battery_recovery = (elapsed_minutes / 60.0) * 8.0
        self.social_battery = _clamp(self.social_battery + battery_recovery, 0.0, 100.0)

        # Expression urge decays quickly during silence so stale topics fade out
        urge_decay = elapsed_minutes * 1.2
        self.urge = _clamp(self.urge - urge_decay, 0.0, 100.0)
        self.last_updated_at = now

    def is_in_active_thread(self, now: datetime) -> bool:
        return self.active_thread_until is not None and now <= self.active_thread_until

    def mark_active_thread(self, now: datetime, window_seconds: int = 180) -> None:
        self.active_thread_until = now + timedelta(seconds=window_seconds)
        self.unanswered_chime_in = False

    def mark_unsolicited_chime_in(self) -> None:
        """Record a proactive group chime-in without lighting up the 3m active thread window."""
        self.unanswered_chime_in = True

    def apply_interaction(
        self,
        *,
        mood_delta: float = 0.0,
        battery_delta: float = 0.0,
        urge_delta: float = 0.0,
        now: datetime,
    ) -> None:
        self.mood = _clamp(self.mood + mood_delta, -1.0, 1.0)
        self.social_battery = _clamp(self.social_battery + battery_delta, 0.0, 100.0)
        self.urge = _clamp(self.urge + urge_delta, 0.0, 100.0)
        self.last_updated_at = now


class AgentState(BaseModel):
    """Composite state holding global energy plus isolated per-channel states."""

    circadian: CircadianConfig = Field(default_factory=CircadianConfig)
    global_state: GlobalState
    channels: dict[str, ChannelState] = Field(default_factory=dict)

    def get_channel(self, channel_id: str, now: datetime) -> ChannelState:
        self.global_state.drift_to(now, self.circadian)
        ch = self.channels.get(channel_id)
        if ch is None:
            ch = ChannelState(channel_id=channel_id, last_updated_at=now)
            self.channels[channel_id] = ch
        else:
            ch.drift_to(now)
        return ch
