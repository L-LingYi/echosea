"""Stage 6.2 tests: OneBot rich segments, auto-@ upgrade, time anchor, and semantic-driven commitments."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from echosea.cognition.commitments import (
    cancel_commitments_by_ids,
    execute_due_commitments,
    maybe_extract_and_save_commitment,
    parse_strict_future_due_at,
    reset_ignored_streak_on_interaction,
)
from echosea.cognition.context_formatter import (
    format_main_context,
    format_subconscious_context,
    format_time_anchor,
)
from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import IdentityProfile, ScheduledCommitment
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.adapters.onebot_parser import parse_message_content
from echosea.infra.adapters.onebot_v11 import OneBotV11Adapter
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.gateway import OutgoingBubble
from echosea.ports.llm import BrainChannel, LLMRequest, LLMResponse

TZ_SH = timezone(timedelta(hours=8))
PROMPTS_DIR = Path(__file__).resolve().parents[1] / "config" / "prompts"


class _StubRouter:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[LLMRequest] = []

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.calls.append(req)
        return self._responses.pop(0)


class _CapturingGateway:
    def __init__(self, *, fail_send: bool = False) -> None:
        self.sent: list[OutgoingBubble] = []
        self._fail_send = fail_send

    async def send_bubble(self, bubble: OutgoingBubble) -> str:
        if self._fail_send:
            raise RuntimeError("simulated network blip")
        self.sent.append(bubble)
        return f"msg-{len(self.sent)}"


def test_onebot_parser_rich_segments_face_cards_video_file() -> None:
    card_json = json.dumps(
        {
            "prompt": "[分享] 哔哩哔哩",
            "meta": {
                "detail_1": {
                    "title": "EchoSea v3 架构解析",
                    "desc": "聊聊数字伴生体的记忆与生物钟设计",
                    "qqdocurl": "https://www.bilibili.com/video/BV1xx411c7mD?spm_id_from=333.1007&vd_source=abc",
                }
            },
        },
        ensure_ascii=False,
    )
    xml_card = '<?xml version="1.0"?><msg brief="[链接] 技术文章" url="https://example.com/post/42?utm_source=qq"><item><title>深海回声</title><summary>一篇关于异步代理的笔记</summary></item></msg>'

    segs = [
        {"type": "text", "data": {"text": "快看这个 "}},
        {"type": "face", "data": {"id": "264"}},
        {"type": "face", "data": {"id": "99999"}},
        {"type": "json", "data": {"data": card_json}},
        {"type": "xml", "data": {"data": xml_card}},
        {"type": "video", "data": {"file": "clip.mp4"}},
        {"type": "file", "data": {"name": "2026复盘.pdf"}},
        {"type": "forward", "data": {"id": "fwd-123"}},
    ]
    parsed = parse_message_content(segs, self_id="10000")
    assert "[表情:捂脸]" in parsed.text
    assert "[QQ表情]" in parsed.text
    assert "[分享卡片：《EchoSea v3 架构解析》- 聊聊数字伴生体的记忆与生物钟设计 (www.bilibili.com/video/BV1xx411c7mD)]" in parsed.text
    assert "spm_id_from" not in parsed.text
    assert "[分享卡片：《深海回声》- 一篇关于异步代理的笔记 (example.com/post/42)]" in parsed.text
    assert "[发了一段视频]" in parsed.text
    assert "[发了文件：2026复盘.pdf]" in parsed.text
    assert parsed.forward_ids == ["fwd-123"]

    # Malformed json card degrades cleanly
    bad_card = parse_message_content([{"type": "json", "data": {"data": "{bad json"}}], self_id="10000")
    assert bad_card.text == "[分享了一个卡片链接]"


@pytest.mark.asyncio
async def test_onebot_forward_expansion_depth_cap_and_fallback() -> None:
    clock = VirtualClock(datetime(2026, 12, 16, 22, 50, tzinfo=TZ_SH))

    async def _rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        assert action == "get_forward_msg"
        fid = params.get("id") or params.get("message_id")
        if fid == "fwd-root":
            return {
                "messages": [
                    {"sender": {"nickname": "阿明"}, "content": [{"type": "text", "data": {"text": "今晚吃啥"}}]},
                    {"sender": {"nickname": "老王"}, "content": [{"type": "forward", "data": {"id": "fwd-lv2"}}]},
                ]
            }
        if fid == "fwd-lv2":
            return {
                "messages": [
                    {"sender": {"nickname": "小黑"}, "content": [{"type": "text", "data": {"text": "火锅走起"}}]},
                    {"sender": {"nickname": "小黑"}, "content": [{"type": "forward", "data": {"id": "fwd-lv3-too-deep"}}]},
                ]
            }
        raise RuntimeError("rpc timeout")

    adapter = OneBotV11Adapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=QQGuard(clock=clock),
        rpc_transport=_rpc,
    )
    ev = await adapter.handle_raw_payload(
        {
            "post_type": "message",
            "message_type": "group",
            "self_id": "10000",
            "group_id": "999",
            "user_id": "20001",
            "message_id": "501",
            "sender": {"nickname": "阿明"},
            "message": [{"type": "forward", "data": {"id": "fwd-root"}}],
        }
    )
    assert ev is not None
    assert ev.text.startswith("[合并转发聊天记录：")
    assert "阿明: 今晚吃啥" in ev.text
    assert "小黑: 火锅走起" in ev.text
    assert "[嵌套合并聊天记录]" in ev.text
    assert len(ev.text) <= 1200

    # RPC failure gracefully falls back
    ev_fail = await adapter.handle_raw_payload(
        {
            "post_type": "message",
            "message_type": "group",
            "self_id": "10000",
            "group_id": "999",
            "user_id": "20001",
            "message_id": "502",
            "sender": {"nickname": "阿明"},
            "message": [{"type": "forward", "data": {"id": "fwd-broken"}}],
        }
    )
    assert ev_fail is not None
    assert ev_fail.text == "[分享了一段合并聊天记录]"


@pytest.mark.asyncio
async def test_outbound_auto_at_upgrade_unique_self_exclusion_and_ambiguity() -> None:
    clock = VirtualClock(datetime(2026, 12, 16, 22, 50, tzinfo=TZ_SH))
    sent_payloads: list[dict[str, Any]] = []
    member_rpc_count = 0

    async def _rpc(action: str, params: dict[str, Any]) -> Any:
        nonlocal member_rpc_count
        if action == "get_group_member_list":
            member_rpc_count += 1
            return [
                {"user_id": "10000", "card": "小呆呆", "nickname": "小呆呆"},  # bot itself
                {"user_id": "20002", "card": "老王", "nickname": "Wang"},
                {"user_id": "30001", "card": "重名哥", "nickname": "A"},
                {"user_id": "30002", "card": "重名哥", "nickname": "B"},
            ]
        sent_payloads.append({"action": action, "params": params})
        return {"message_id": 1001}

    async def _alias_resolver() -> dict[str, set[str]]:
        return {"阿明": {"20001"}, "小呆呆": {"10000"}}

    adapter = OneBotV11Adapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=QQGuard(clock=clock),
        rpc_transport=_rpc,
        self_id="10000",
        alias_resolver=_alias_resolver,
    )

    # 1. Unique profiled alias + unique group card -> upgraded to native `at` segments
    await adapter.send_bubble(
        OutgoingBubble(channel_id="group:999", text="@阿明 和 @老王 明天别迟到")
    )
    segs1 = sent_payloads[0]["params"]["message"]
    assert {"type": "at", "data": {"qq": "20001"}} in segs1
    assert {"type": "at", "data": {"qq": "20002"}} in segs1

    # 2. Bot self-name & ambiguous duplicate name -> stay plain text, never wrong @
    await adapter.send_bubble(
        OutgoingBubble(channel_id="group:999", text="@小呆呆 不艾特自己，@重名哥 也不乱艾特")
    )
    segs2 = sent_payloads[1]["params"]["message"]
    assert not any(s.get("type") == "at" for s in segs2)
    assert "@小呆呆" in segs2[0]["data"]["text"]
    assert "@重名哥" in segs2[0]["data"]["text"]

    # 3. Group member cache TTL (30m) avoided second RPC call
    assert member_rpc_count == 1


def test_time_anchor_weekday_and_kv_invariance() -> None:
    now = datetime(2026, 12, 16, 22, 50, tzinfo=TZ_SH)
    anchor = format_time_anchor(now)
    assert "2026-12-16" in anchor
    assert "星期三" in anchor
    assert "22:50" in anchor
    assert "深夜前" in anchor
    assert "+08:00" in anchor

    state = AgentState(global_state=GlobalState(last_updated_at=now))
    ch = state.get_channel("group:10001", now)
    ev = UnifiedEvent(
        event_id="ev-1",
        platform="onebot_v11",
        channel_id="group:10001",
        channel_type="group",
        event_type=EventType.MENTION,
        text="明早喊老王",
        timestamp=now,
    )
    cm = ScheduledCommitment(
        id="cm-abc",
        channel_id="group:10001",
        target_alias="老王",
        action_summary="喊老王吃早饭",
        due_at=datetime(2026, 12, 17, 7, 0, tzinfo=TZ_SH),
        recurrence="daily",
        created_at=now,
    )
    sub_ctx = format_subconscious_context(
        now=now,
        global_state=state.global_state,
        channel_state=ch,
        latest_events=[ev],
        recent_history=[ev],
        lessons=[],
        memes=[],
        world_items=[],
        active_commitments=[cm],
    )
    assert "星期三" in sub_ctx
    assert "[当前频道进行中的小约定]" in sub_ctx
    assert "[cm-abc] (每日)" in sub_ctx

    m1 = format_main_context(
        now=now,
        global_state=state.global_state,
        channel_state=ch,
        latest_events=[ev],
        day_events=[ev],
        lessons=[],
        memes=[],
        world_items=[],
        persona_name="小呆呆",
    )
    m2 = format_main_context(
        now=now + timedelta(minutes=20),
        global_state=state.global_state,
        channel_state=ch,
        latest_events=[ev],
        day_events=[ev],
        lessons=[],
        memes=[],
        world_items=[],
        persona_name="小呆呆",
    )
    assert m1.split("[当前时间与状态]")[0] == m2.split("[当前时间与状态]")[0]
    assert "星期三" in m1.split("[当前时间与状态]")[1]


@pytest.mark.asyncio
async def test_semantic_commitments_strict_time_capability_daily_idempotency_and_cancel() -> None:
    now = datetime(2026, 12, 16, 22, 50, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    storage = InMemoryStorage()
    prompts = PromptLoader(PROMPTS_DIR)
    aming = IdentitySnapshot(canonical_id="u-aming", primary_alias="阿明", display_name="阿明", intimacy=0.88)

    # Strict time parser rejects missing or <5m future (NO +1h fallback)
    assert parse_strict_future_due_at("", now) is None
    assert parse_strict_future_due_at("2026-12-16T22:53:00+08:00", now) is None
    assert parse_strict_future_due_at("2026-12-17T07:00:00+08:00", now) == datetime(2026, 12, 17, 7, 0, tzinfo=TZ_SH)

    ev_now = UnifiedEvent(
        event_id="ev-now", platform="onebot_v11", channel_id="group:10001", channel_type="group",
        event_type=EventType.MENTION, text="你@我试试", timestamp=now, sender=aming,
    )
    router_noop = _StubRouter([])
    # 1. commitment_candidate=False -> zero LLM calls, not saved
    assert await maybe_extract_and_save_commitment(
        router=router_noop, storage=storage, clock=clock, event=ev_now,
        bot_bubbles=["@阿明 喊你啦"], commitment_candidate=False,
    ) is None
    assert len(router_noop.calls) == 0

    # 2. Out of capability -> not saved; missing future time -> not saved; daily agreement -> saved
    router_ext = _StubRouter([
        LLMResponse(text="{}", parsed_json={"agreed": True, "in_capability": False, "is_future_commitment": True, "recurrence": "once", "action_summary": "帮我画一张猫图", "target_alias": "", "due_at_iso": "2026-12-17T08:00:00+08:00"}, model_used="deepseek-v4.1-flash"),
        LLMResponse(text="{}", parsed_json={"agreed": True, "in_capability": True, "is_future_commitment": True, "recurrence": "once", "action_summary": "哪天提醒我一下", "target_alias": "", "due_at_iso": ""}, model_used="deepseek-v4.1-flash"),
        LLMResponse(text="{}", parsed_json={"agreed": True, "in_capability": True, "is_future_commitment": True, "recurrence": "daily", "action_summary": "每天早上7点喊老王吃早饭", "target_alias": "老王", "due_at_iso": "2026-12-17T07:00:00+08:00"}, model_used="deepseek-v4.1-flash"),
    ])
    ev_cap = UnifiedEvent(
        event_id="ev-cap", platform="onebot_v11", channel_id="group:10001", channel_type="group",
        event_type=EventType.MENTION, text="明早帮我画张图发群里", timestamp=now, sender=aming,
    )
    assert await maybe_extract_and_save_commitment(
        router=router_ext, storage=storage, clock=clock, event=ev_cap,
        bot_bubbles=["行吧明早试试"], commitment_candidate=True,
    ) is None

    assert await maybe_extract_and_save_commitment(
        router=router_ext, storage=storage, clock=clock, event=ev_cap,
        bot_bubbles=["行吧哪天提醒你"], commitment_candidate=True,
    ) is None

    history_turn = UnifiedEvent(
        event_id="ev-h1", platform="onebot_v11", channel_id="group:10001", channel_type="group",
        event_type=EventType.MESSAGE, text="老王天天睡懒觉", timestamp=now - timedelta(minutes=2), sender=aming,
    )
    await storage.upsert_identity(
        IdentityProfile(canonical_id="u-laowang", primary_alias="老王", platform_bindings={"onebot_v11:20002": "老王"}, intimacy=0.8, created_at=now, updated_at=now)
    )
    cm_daily = await maybe_extract_and_save_commitment(
        router=router_ext, storage=storage, clock=clock, event=ev_cap,
        bot_bubbles=["行吧每天早上醒了顺手喊他一声"], commitment_candidate=True,
        recent_history=[history_turn],
    )
    assert cm_daily is not None
    assert cm_daily.recurrence == "daily"
    assert cm_daily.max_runs == 0
    assert "老王天天睡懒觉" in router_ext.calls[-1].user_prompt
    assert "星期三" in router_ext.calls[-1].user_prompt

    # 3. Daily execution advances due_at BEFORE gateway.send_bubble (idempotent even on send error)
    t_day1 = datetime(2026, 12, 17, 7, 10, tzinfo=TZ_SH)
    clock.set(t_day1)
    state = AgentState(global_state=GlobalState(last_updated_at=t_day1, sleep_state="awake"))
    gw_fail = _CapturingGateway(fail_send=True)
    router_exec = _StubRouter([
        LLMResponse(text="老王起床吃早饭啦", model_used="gemini-4-argon"),
        LLMResponse(text="老王第二天继续喊你起床", model_used="gemini-4-argon"),
    ])
    await execute_due_commitments(
        router=router_exec, storage=storage, gateway=gw_fail, clock=clock, prompts=prompts, state=state
    )
    pending_after = await storage.list_commitments(status="pending")
    assert len(pending_after) == 1
    assert pending_after[0].due_at == datetime(2026, 12, 18, 7, 0, tzinfo=TZ_SH)
    assert pending_after[0].run_count == 1
    assert pending_after[0].ignored_streak == 1

    # 4. Target interaction resets ignored_streak to 0
    reset_n = await reset_ignored_streak_on_interaction(
        storage, "group:10001", sender_canonical_id="", sender_uid="20002"
    )
    assert reset_n == 1
    assert (await storage.list_commitments(status="pending"))[0].ignored_streak == 0

    # 5. Ignored streak >= 3 gently expires daily commitment
    await storage.update_commitment(cm_daily.id, status="pending", ignored_streak=3)
    clock.set(datetime(2026, 12, 18, 7, 10, tzinfo=TZ_SH))
    gw_ok = _CapturingGateway()
    res_fade = await execute_due_commitments(
        router=router_exec, storage=storage, gateway=gw_ok, clock=clock, prompts=prompts, state=state
    )
    assert res_fade == [{"id": cm_daily.id, "channel_id": "group:10001", "status": "expired"}]
    assert len(gw_ok.sent) == 0

    # 6. Cancel by IDs marks status=cancelled
    cm2 = ScheduledCommitment(
        id="cm-stop", channel_id="group:10001", action_summary="喊起床",
        due_at=datetime(2026, 12, 19, 7, 0, tzinfo=TZ_SH), recurrence="daily", created_at=now,
    )
    assert await storage.add_commitment(cm2)
    cancelled = await cancel_commitments_by_ids(storage, "group:10001", ["cm-stop"])
    assert cancelled == ["cm-stop"]
    assert len(await storage.list_commitments(status="cancelled")) == 1
