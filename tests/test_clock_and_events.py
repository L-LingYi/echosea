"""Tests for VirtualClock, UnifiedEvent, and zero wall-clock leakage in domain."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from echosea.domain.events import EventType, IdentitySnapshot, QuotedContext, UnifiedEvent
from echosea.ports.clock import VirtualClock

TZ_CN = timezone(timedelta(hours=8))


def test_virtual_clock_advance_and_set() -> None:
    start = datetime(2026, 12, 12, 22, 0, tzinfo=TZ_CN)
    clock = VirtualClock(start)

    assert clock.now() == start
    clock.advance(minutes=2)
    assert clock.now() == datetime(2026, 12, 12, 22, 2, tzinfo=TZ_CN)
    clock.advance(minutes=35)
    assert clock.now() == datetime(2026, 12, 12, 22, 37, tzinfo=TZ_CN)

    dream_time = datetime(2026, 12, 13, 3, 0, tzinfo=TZ_CN)
    clock.set(dream_time)
    assert clock.now() == dream_time


def test_virtual_clock_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        VirtualClock(datetime(2026, 12, 12, 12, 0))


def test_unified_event_requires_tz_and_separates_quote() -> None:
    now = datetime(2026, 12, 12, 21, 5, tzinfo=TZ_CN)
    sender = IdentitySnapshot(
        canonical_id="u-01",
        display_name="灵丶弈",
        primary_alias="01",
        known_aliases=["灵弈"],
        intimacy=0.95,
    )
    landou = IdentitySnapshot(
        canonical_id="u-landou",
        display_name="蓝豆本豆",
        primary_alias="蓝豆",
        known_aliases=["豆子"],
        intimacy=0.7,
    )
    event = UnifiedEvent(
        event_id="evt-1",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group-100",
        channel_type="group",
        timestamp=now,
        sender=sender,
        text="蓝豆又鸽了",
        quoted=QuotedContext(
            message_id="evt-0",
            sender_canonical_id="u-landou",
            sender_label="蓝豆",
            text="今晚一定打游戏",
        ),
        mentioned_entities=[landou],
    )

    assert not event.is_direct_to_bot()
    assert event.quoted is not None
    assert event.quoted.sender_label == "蓝豆"
    assert event.mentioned_entities[0].primary_alias == "蓝豆"

    with pytest.raises(ValidationError):
        UnifiedEvent(
            event_id="evt-bad",
            event_type=EventType.MESSAGE,
            platform="cli",
            channel_id="dm-1",
            channel_type="dm",
            timestamp=datetime(2026, 12, 12, 21, 5),  # naive
            text="hi",
        )


def test_domain_has_no_direct_datetime_now_calls() -> None:
    domain_dir = Path(__file__).resolve().parents[1] / "src" / "echosea" / "domain"
    for py_file in domain_dir.glob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "datetime.now(" not in content, f"Direct datetime.now() found in {py_file.name}"
