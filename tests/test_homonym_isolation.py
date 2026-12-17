"""Tests ensuring homonymous group members (e.g. '呆呆') do not collide with bot self-aliases ('小呆呆'/'呆呆')."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from echosea.cognition.dreamer import DreamConsolidator
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import EpisodicMemory, IdentityProfile
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.llm import LLMRequest, LLMResponse

TZ_SH = timezone(timedelta(hours=8))
PROMPTS_DIR = Path(__file__).resolve().parents[1] / "config" / "prompts"


@pytest.mark.asyncio
async def test_list_episodes_for_identity_skips_bot_overlapping_alias() -> None:
    now = datetime(2026, 12, 17, 16, 0, tzinfo=TZ_SH)
    storage = InMemoryStorage()
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="auto-snowluma-test",
            primary_alias="呆呆",
            nicknames=[],
            platform_bindings={"snowluma:50001": "呆呆"},
            intimacy=0.35,
            updated_at=now,
        )
    )
    # Legacy episode mentioning only 01 and bot 小呆呆 (participant_ids empty)
    await storage.add_episodic_memory(
        EpisodicMemory(
            memory_id="ep-legacy-bot",
            channel_id="group:small",
            summary="01 拉着我(小呆呆)建了新群",
            source_excerpt="01: 小呆呆来新群聊聊",
            participant_ids=[],
            created_at=now,
        )
    )
    # Should NOT falsely match homonymous group member
    assert (
        await storage.list_episodes_for_identity(
            "auto-snowluma-test", exclude_aliases=["小呆呆", "呆呆", "小肥鱼"]
        )
        == []
    )

    # Episode with explicit participant_ids MUST match
    await storage.add_episodic_memory(
        EpisodicMemory(
            memory_id="ep-real-member",
            channel_id="group:big",
            summary="群友呆呆吐槽加班",
            source_excerpt="今天又要加班到十点",
            participant_ids=["auto-snowluma-test"],
            created_at=now + timedelta(minutes=5),
        )
    )
    hits = await storage.list_episodes_for_identity(
        "auto-snowluma-test", exclude_aliases=["小呆呆", "呆呆", "小肥鱼"]
    )
    assert [ep.memory_id for ep in hits] == ["ep-real-member"]


@pytest.mark.asyncio
async def test_dreamer_populates_accurate_participant_ids() -> None:
    now = datetime(2026, 12, 17, 3, 0, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    storage = InMemoryStorage()
    prompts = PromptLoader(PROMPTS_DIR)

    class _StubRouter:
        async def complete(self, req: LLMRequest) -> LLMResponse:
            return LLMResponse(
                text="{}",
                parsed_json={
                    "episodes": [
                        {
                            "summary": "01 拉着我(小呆呆)聊新功能，阿明在旁边凑热闹",
                            "source_excerpt": "新功能明天上线啦，小呆呆记得看",
                            "mood_tags": ["开心"],
                            "importance": 0.7,
                        }
                    ],
                    "lingering_thoughts": [],
                    "dynamic_memes": [],
                    "identity_updates": [],
                    "core_proposal": None,
                },
                model_used="gemini-4-argon",
            )

    dreamer = DreamConsolidator(router=_StubRouter(), storage=storage, clock=clock, prompts=prompts)
    s01 = IdentitySnapshot(canonical_id="u-01", primary_alias="01", display_name="01", intimacy=0.95)
    aming = IdentitySnapshot(canonical_id="u-aming", primary_alias="阿明", display_name="阿明", intimacy=0.6)
    homonym = IdentitySnapshot(canonical_id="auto-snowluma-test", primary_alias="呆呆", display_name="呆呆", intimacy=0.3)

    day_events = [
        UnifiedEvent(
            event_id="ev-1",
            event_type=EventType.MESSAGE,
            platform="snowluma",
            channel_id="group:dev",
            channel_type="group",
            timestamp=now - timedelta(hours=2),
            sender=s01,
            text="新功能明天上线啦，小呆呆记得看",
        ),
        UnifiedEvent(
            event_id="ev-2",
            event_type=EventType.MESSAGE,
            platform="snowluma",
            channel_id="group:dev",
            channel_type="group",
            timestamp=now - timedelta(hours=1),
            sender=aming,
            text="哇塞我也在围观",
        ),
        # Homonymous member spoke an unrelated message earlier — should NOT be attached to ep-1
        UnifiedEvent(
            event_id="ev-3",
            event_type=EventType.MESSAGE,
            platform="snowluma",
            channel_id="group:dev",
            channel_type="group",
            timestamp=now - timedelta(hours=3),
            sender=homonym,
            text="今天午饭吃黄焖鸡",
        ),
    ]

    report = await dreamer.consolidate(channel_id="group:dev", day_events=day_events)
    assert len(report.episodes_added) == 1
    pids = report.episodes_added[0].participant_ids
    assert "u-01" in pids
    assert "u-aming" in pids
    assert "auto-snowluma-test" not in pids
    assert "bot-daidai" not in pids


@pytest.mark.asyncio
async def test_identity_resolver_avoids_bot_self_alias_collision() -> None:
    now = datetime(2026, 12, 17, 16, 0, tzinfo=TZ_SH)
    storage = InMemoryStorage()
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="auto-snowluma-test",
            primary_alias="呆呆",
            nicknames=[],
            platform_bindings={"snowluma:50001": "呆呆"},
            intimacy=0.35,
            updated_at=now,
        )
    )
    resolver = IdentityResolver(storage, self_aliases=["小呆呆", "呆呆", "小肥鱼"])

    # 1. Calling "小呆呆 睡了吗" must NOT attach homonymous group member
    ev_call_bot = UnifiedEvent(
        event_id="ev-bot",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:big",
        channel_type="group",
        timestamp=now,
        text="小呆呆 睡了吗",
        raw_meta={"platform_user_id": "10001", "display_name": "01"},
    )
    enriched_bot = await resolver.enrich(ev_call_bot)
    assert [m.canonical_id for m in enriched_bot.mentioned_entities] == []

    # 2. Homonymous member speaking directly MUST bind sender accurately
    ev_self_speak = UnifiedEvent(
        event_id="ev-self",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:big",
        channel_type="group",
        timestamp=now,
        text="大家好呀",
        raw_meta={"platform_user_id": "50001", "display_name": "呆呆"},
    )
    enriched_self = await resolver.enrich(ev_self_speak)
    assert enriched_self.sender is not None
    assert enriched_self.sender.canonical_id == "auto-snowluma-test"

    # 3. True QQ @ mentioning 50001 MUST bind mentioned_entities accurately
    ev_at_member = UnifiedEvent(
        event_id="ev-at",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:big",
        channel_type="group",
        timestamp=now,
        text="[@50001] 吃了吗",
        raw_meta={"platform_user_id": "10001", "display_name": "01", "at_user_ids": ["50001"]},
    )
    enriched_at = await resolver.enrich(ev_at_member)
    assert [m.canonical_id for m in enriched_at.mentioned_entities] == ["auto-snowluma-test"]
