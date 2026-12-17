"""Stage 6.1 tests (updated for Stage 6.2 semantic commitments): bedtime_note, KV invariance, and circadian execution."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from echosea.cognition.commitments import (
    execute_due_commitments,
    maybe_extract_and_save_commitment,
)
from echosea.cognition.context_formatter import format_main_context
from echosea.cognition.dreamer import DreamConsolidator
from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import IdentityProfile, ScheduledCommitment
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.adapters.onebot_v11 import OneBotV11Adapter
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.gateway import OutgoingBubble
from echosea.ports.llm import BrainChannel, LLMRequest, LLMResponse

TZ_SH = timezone(timedelta(hours=8))
PROMPTS_DIR = Path(__file__).resolve().parents[1] / "config" / "prompts"


class _StubRouter:
    def __init__(self, responses: dict[BrainChannel, LLMResponse] | list[LLMResponse]) -> None:
        self._responses = responses
        self.calls: list[LLMRequest] = []

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.calls.append(req)
        if isinstance(self._responses, list):
            return self._responses.pop(0)
        return self._responses[req.channel]


class _CapturingGateway:
    def __init__(self) -> None:
        self.sent: list[OutgoingBubble] = []

    async def send_bubble(self, bubble: OutgoingBubble) -> str:
        self.sent.append(bubble)
        return f"msg-{len(self.sent)}"


def _make_event(
    *,
    text: str,
    now: datetime,
    intimacy: float,
    canonical_id: str = "u-friend",
    alias: str = "阿明",
    channel_id: str = "group:10001",
) -> UnifiedEvent:
    return UnifiedEvent(
        event_id="ev-1",
        platform="onebot_v11",
        channel_id=channel_id,
        channel_type="group",
        event_type=EventType.MENTION,
        text=text,
        timestamp=now,
        sender=IdentitySnapshot(
            canonical_id=canonical_id,
            primary_alias=alias,
            display_name=alias,
            intimacy=intimacy,
        ),
    )


@pytest.mark.asyncio
async def test_commitment_blocks_stranger_and_refusal_and_enforces_caps() -> None:
    now = datetime(2026, 12, 16, 23, 30, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    storage = InMemoryStorage()
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="u-target",
            primary_alias="老王",
            platform_bindings={"onebot_v11:20002": "老王"},
            intimacy=0.75,
            created_at=now,
            updated_at=now,
        )
    )

    agree_resp = LLMResponse(
        text="{}",
        parsed_json={
            "agreed": True,
            "in_capability": True,
            "is_future_commitment": True,
            "recurrence": "once",
            "action_summary": "明早醒了@老王喊吃早饭",
            "target_alias": "老王",
            "due_at_iso": "2026-12-17T07:05:00+08:00",
        },
        model_used="stub",
    )
    refuse_resp = LLMResponse(
        text="{}",
        parsed_json={
            "agreed": False,
            "in_capability": True,
            "is_future_commitment": True,
            "recurrence": "once",
            "action_summary": "",
            "target_alias": "",
            "due_at_iso": "",
        },
        model_used="stub",
    )

    router = _StubRouter([refuse_resp, agree_resp, agree_resp, agree_resp])

    # 1. Stranger / low intimacy (< 0.70) blocked before LLM
    stranger_ev = _make_event(text="明早醒了帮我@老王喊吃早饭", now=now, intimacy=0.35, canonical_id="u-stranger", alias="路人甲")
    res = await maybe_extract_and_save_commitment(
        router=router,
        storage=storage,
        clock=clock,
        event=stranger_ev,
        bot_bubbles=["行吧帮你喊一声"],
        commitment_candidate=True,
    )
    assert res is None
    assert len(router.calls) == 0

    # 2. High-intimacy acquaintance, but 小呆呆 refused -> semantic extractor returns agreed=False -> not saved
    friend_ev = _make_event(text="每天早上七点帮我@老王喊吃早饭", now=now, intimacy=0.85)
    res_refused = await maybe_extract_and_save_commitment(
        router=router,
        storage=storage,
        clock=clock,
        event=friend_ev,
        bot_bubbles=["我才不当闹钟工具人，你自己定个闹钟去"],
        commitment_candidate=True,
    )
    assert res_refused is None

    # 3. High-intimacy acquaintance coaxes & 小呆呆 agrees -> saved with recurrence=once & target_user_id resolved
    coax_ev = _make_event(text="呆呆拜托啦，就明天早上一次，醒了帮我@老王喊他吃早饭嘛", now=now, intimacy=0.85)
    cm1 = await maybe_extract_and_save_commitment(
        router=router,
        storage=storage,
        clock=clock,
        event=coax_ev,
        bot_bubbles=["行吧看你这么求我，就这一次啊，明早醒了顺手帮你喊他"],
        commitment_candidate=True,
    )
    assert cm1 is not None
    assert cm1.recurrence == "once"
    assert cm1.max_runs == 1
    assert cm1.run_count == 0
    assert cm1.status == "pending"
    assert cm1.target_user_id == "20002"
    assert cm1.target_alias == "老王"
    assert cm1.instigator_alias == "阿明"

    # 4. Max 2 pending per channel cap
    cm2 = await maybe_extract_and_save_commitment(
        router=router,
        storage=storage,
        clock=clock,
        event=coax_ev,
        bot_bubbles=["好吧记下了，就这一次"],
        commitment_candidate=True,
    )
    assert cm2 is not None
    cm3 = await maybe_extract_and_save_commitment(
        router=router,
        storage=storage,
        clock=clock,
        event=coax_ev,
        bot_bubbles=["行吧再答应你一次"],
        commitment_candidate=True,
    )
    assert cm3 is None
    assert len(await storage.list_commitments(channel_id="group:10001", status="pending")) == 2


@pytest.mark.asyncio
async def test_commitment_obeys_sleep_executes_after_wake_and_expires_after_6h() -> None:
    base = datetime(2026, 12, 17, 6, 30, tzinfo=TZ_SH)
    clock = VirtualClock(base)
    storage = InMemoryStorage()
    gateway = _CapturingGateway()
    prompts = PromptLoader(PROMPTS_DIR)
    state = AgentState(global_state=GlobalState(last_updated_at=base, sleep_state="sleeping"))

    cm_due = ScheduledCommitment(
        id="cm-due",
        channel_id="group:10001",
        channel_type="group",
        instigator_id="u-friend",
        instigator_alias="阿明",
        target_user_id="20002",
        target_alias="老王",
        action_summary="明早醒了喊老王吃早饭",
        due_at=datetime(2026, 12, 17, 6, 20, tzinfo=TZ_SH),
        max_runs=1,
        created_at=datetime(2026, 12, 16, 23, 30, tzinfo=TZ_SH),
    )
    cm_stale = ScheduledCommitment(
        id="cm-stale",
        channel_id="group:10001",
        channel_type="group",
        instigator_id="u-friend",
        instigator_alias="阿明",
        action_summary="半夜过期的小约定",
        due_at=datetime(2026, 12, 17, 0, 0, tzinfo=TZ_SH),
        max_runs=1,
        created_at=datetime(2026, 12, 16, 22, 0, tzinfo=TZ_SH),
    )
    assert await storage.add_commitment(cm_due)
    assert await storage.add_commitment(cm_stale)

    router = _StubRouter(
        {
            BrainChannel.MAIN: LLMResponse(
                text="起床吃早饭啦，顺便说一句是阿明昨晚非要我来喊你的哈哈哈",
                model_used="gemini-4-argon",
            )
        }
    )

    res_sleep = await execute_due_commitments(
        router=router, storage=storage, gateway=gateway, clock=clock, prompts=prompts, state=state
    )
    assert any(r["id"] == "cm-stale" and r["status"] == "expired" for r in res_sleep)
    assert len(gateway.sent) == 0
    assert len(router.calls) == 0

    woke_at = datetime(2026, 12, 17, 7, 5, tzinfo=TZ_SH)
    state.global_state.sleep_state = "awake"
    clock.set(datetime(2026, 12, 17, 7, 6, tzinfo=TZ_SH))
    res_wait = await execute_due_commitments(
        router=router,
        storage=storage,
        gateway=gateway,
        clock=clock,
        prompts=prompts,
        state=state,
        last_woken_at=woke_at,
        post_wake_delay_seconds=120.0,
    )
    assert res_wait == []
    assert len(gateway.sent) == 0

    clock.set(datetime(2026, 12, 17, 7, 10, tzinfo=TZ_SH))
    res_done = await execute_due_commitments(
        router=router,
        storage=storage,
        gateway=gateway,
        clock=clock,
        prompts=prompts,
        state=state,
        last_woken_at=woke_at,
        post_wake_delay_seconds=120.0,
    )
    assert len(res_done) == 1
    assert res_done[0]["status"] == "done"
    assert len(gateway.sent) == 1
    assert gateway.sent[0].mention_user_id == "20002"
    assert "阿明" in gateway.sent[0].text
    done_list = await storage.list_commitments(status="done")
    assert len(done_list) == 1
    assert done_list[0].run_count == 1
    assert done_list[0].executed_at == datetime(2026, 12, 17, 7, 10, tzinfo=TZ_SH)


@pytest.mark.asyncio
async def test_onebot_send_bubble_emits_at_segment() -> None:
    sent_payloads: list[dict] = []

    async def _rpc(action: str, params: dict) -> dict:
        sent_payloads.append({"action": action, "params": params})
        return {"message_id": 999}

    clock = VirtualClock(datetime(2026, 12, 17, 7, 10, tzinfo=TZ_SH))
    adapter = OneBotV11Adapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=QQGuard(clock=clock),
        rpc_transport=_rpc,
    )
    await adapter.send_bubble(
        OutgoingBubble(channel_id="group:10001", text="起来吃早饭", mention_user_id="20002")
    )
    assert len(sent_payloads) == 1
    segs = sent_payloads[0]["params"]["message"]
    assert segs[0] == {"type": "at", "data": {"qq": "20002"}}
    assert segs[1] == {"type": "text", "data": {"text": " 起来吃早饭"}}


@pytest.mark.asyncio
async def test_dreamer_bedtime_note_and_kv_prefix_invariance() -> None:
    now = datetime(2026, 12, 17, 3, 15, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    storage = InMemoryStorage()
    prompts = PromptLoader(PROMPTS_DIR)
    long_note = "今晚跟阿明和老王在群里斗嘴笑到停不下来，虽然有点犯困但心情暖暖的，明天醒来应该还是挺松弛的状态。" * 2
    router = _StubRouter(
        {
            BrainChannel.DREAM: LLMResponse(
                text="{}",
                parsed_json={
                    "episodes": [
                        {
                            "summary": "群里斗嘴很开心",
                            "source_excerpt": "明早喊老王吃早饭",
                            "mood_tags": ["开心"],
                            "importance": 0.6,
                        }
                    ],
                    "lingering_thoughts": [],
                    "dynamic_memes": [],
                    "identity_updates": [],
                    "core_proposal": None,
                    "bedtime_note": {
                        "note_text": long_note,
                        "mood_tag": "warm",
                    },
                },
                model_used="gemini-4-argon",
            )
        }
    )
    dreamer = DreamConsolidator(router=router, storage=storage, clock=clock, prompts=prompts)
    ev = _make_event(text="明早喊老王吃早饭", now=now - timedelta(hours=3), intimacy=0.85)
    report = await dreamer.consolidate(channel_id="group:10001", day_events=[ev])
    assert report.bedtime_note_saved is not None
    assert len(report.bedtime_note_saved.note_text) <= 80
    assert report.bedtime_note_saved.mood_tag == "warm"
    loaded = await storage.get_latest_daily_mood_note("group:10001")
    assert loaded is not None
    assert loaded.note_text == report.bedtime_note_saved.note_text

    morning = datetime(2026, 12, 17, 7, 30, tzinfo=TZ_SH)
    state = AgentState(global_state=GlobalState(last_updated_at=morning))
    ch_state = state.get_channel("group:10001", morning)
    day_ev = _make_event(text="早安呆呆", now=morning, intimacy=0.85)
    common_kwargs = dict(
        now=morning,
        global_state=state.global_state,
        channel_state=ch_state,
        latest_events=[day_ev],
        day_events=[day_ev],
        lessons=[],
        memes=[],
        world_items=[],
        episodes=[],
        day_summary="早些时候聊了早餐",
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
        persona_anchors=["住在网络里的数字生命体"],
    )
    ctx_none = format_main_context(**common_kwargs, bedtime_note="")
    ctx_note = format_main_context(**common_kwargs, bedtime_note=loaded.note_text)

    prefix_marker = "[当前时间与状态]"
    assert ctx_none.split(prefix_marker)[0] == ctx_note.split(prefix_marker)[0]
    assert f"- 昨晚睡前余温：{loaded.note_text}" in ctx_note.split(prefix_marker)[1]
    assert "昨晚睡前余温" not in ctx_none
