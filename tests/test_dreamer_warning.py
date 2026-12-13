"""Unit test for DreamConsolidator warning log on empty or truncated JSON output."""

import logging
from datetime import datetime, timedelta, timezone

import pytest

from echosea.cognition import DreamConsolidator, PromptLoader
from echosea.domain.events import EventType, UnifiedEvent
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.llm import LLMRequest, LLMResponse

TZ_CN = timezone(timedelta(hours=8))


class _TruncatedDreamRouter:
    async def complete(self, request: LLMRequest) -> LLMResponse:
        return LLMResponse(
            text='{"episodes": [{"summary": "半截截断',
            parsed_json=None,
            model_used="glm-5.3",
            finish_reason="length",
        )


@pytest.mark.asyncio
async def test_dreamer_warns_on_truncated_or_empty_output(
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = datetime(2026, 12, 13, 3, 0, tzinfo=TZ_CN)
    clock = VirtualClock(now)
    storage = InMemoryStorage()
    dreamer = DreamConsolidator(
        router=_TruncatedDreamRouter(),
        storage=storage,
        clock=clock,
        prompts=PromptLoader(),
    )
    ev = UnifiedEvent(
        event_id="e-d1",
        event_type=EventType.MESSAGE,
        platform="qq",
        channel_id="group-1",
        channel_type="group",
        timestamp=now,
        text="今晚一起打游戏吧",
    )
    with caplog.at_level(logging.WARNING, logger="echosea.cognition.dreamer"):
        report = await dreamer.consolidate(channel_id="group-1", day_events=[ev])

    assert len(report.episodes_added) == 0
    assert any(
        "Dream consolidation empty or truncated" in rec.message
        and "finish_reason=length" in rec.message
        and "parsed_ok=False" in rec.message
        for rec in caplog.records
    )
