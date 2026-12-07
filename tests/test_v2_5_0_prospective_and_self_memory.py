"""Tests for v2.5.0: prospective memory v2, inline followups, self memory consistency, and slang origins."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.identity_service import IdentityService
from app.core.memory_service import MemoryService
from app.core.proactive_service import ProactiveOutreachService
from app.core.prompt_builder import build_prompt_messages
from app.core.reflection_service import ReflectionService
from app.core.redis_store import StateStore
from app.models.db import (
    ChatMessage,
    GroupExpression,
    MemoryEpisode,
    PersonaVersion,
    QQIdentity,
    ScheduledFollowup,
)
from app.models.schemas import GatekeeperDecision, MessageEnvelope


class _FakeHub:
    def __init__(self, content: str | None = None, exc: Exception | None = None) -> None:
        self.content = content
        self.exc = exc
        self.calls: list[dict] = []

    async def chat_complete(self, session, **kwargs):
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return SimpleNamespace(content=self.content or "", finish_reason="stop")

    async def embed_text(self, session, text: str):
        return None


class _FakeAdapter:
    def __init__(self, bot_qq: int = 2164459727) -> None:
        self.bot_qq = bot_qq
        self.sent: list[tuple[str, int, str]] = []

    async def send_message(self, session, scene: str, target_id: int, text: str, reply_to_msg_id=None):
        self.sent.append((scene, target_id, text))
        return SimpleNamespace(status="sent", onebot_message_id=f"ob_{len(self.sent)}")


@pytest.mark.asyncio
async def test_prospective_llm_extraction_and_schedule_snapping(db_session) -> None:
    ident_svc = IdentityService()
    await ident_svc.upsert_from_message(db_session, 10011, "小A", group_id=486135657)
    store = StateStore(force_memory=True)
    await store.connect()
    try:
        # 2026-12-07 Mon 18:00 Asia/Shanghai (10:00 UTC)
        now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
        hub = _FakeHub(
            json.dumps(
                {
                    "follow": True,
                    "topic": "周三下午面试",
                    "event_local": "2026-12-09 14:00",
                    "sensitivity": "normal",
                },
                ensure_ascii=False,
            )
        )
        pro = ProactiveOutreachService(adapter=_FakeAdapter(), model_hub=hub, store=store, identity_service=ident_svc)
        env = MessageEnvelope(
            message_id="m_interview_1",
            scene="group",
            group_id=486135657,
            sender_qq=10011,
            sender_nickname="小A",
            raw_text="我周三下午两点面试，有点慌",
            self_qq=2164459727,
        )
        row = await pro.extract_and_schedule_followup(db_session, env, now_utc=now)
        assert row is not None
        assert row.source == "llm"
        assert row.sensitivity == "normal"
        assert row.topic == "周三下午面试"
        assert row.event_at is not None
        # 2026-12-09 14:00 Asia/Shanghai = 06:00 UTC; due = event + 3h (17:00 CST = 09:00 UTC)
        assert row.event_at.replace(tzinfo=timezone.utc) == datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)
        assert row.due_at.replace(tzinfo=timezone.utc) == datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_prospective_llm_false_does_not_fallback_to_regex(db_session) -> None:
    ident_svc = IdentityService()
    await ident_svc.upsert_from_message(db_session, 10012, "小B", group_id=486135657)
    store = StateStore(force_memory=True)
    await store.connect()
    try:
        hub = _FakeHub('{"follow": false, "topic": "", "event_local": "", "sensitivity": "normal"}')
        pro = ProactiveOutreachService(adapter=_FakeAdapter(), model_hub=hub, store=store, identity_service=ident_svc)
        # Contains regex-matching phrase "明早面试", must still obey LLM follow=false
        env = MessageEnvelope(
            message_id="m_skip_1",
            scene="group",
            group_id=486135657,
            sender_qq=10012,
            sender_nickname="小B",
            raw_text="我明早面试好紧张",
            self_qq=2164459727,
        )
        row = await pro.extract_and_schedule_followup(
            db_session, env, now_utc=datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
        )
        assert row is None
        assert len(hub.calls) == 1
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_prospective_llm_exception_falls_back_to_regex(db_session) -> None:
    ident_svc = IdentityService()
    await ident_svc.upsert_from_message(db_session, 10013, "小C", group_id=486135657)
    store = StateStore(force_memory=True)
    await store.connect()
    try:
        hub = _FakeHub(exc=RuntimeError("provider down"))
        pro = ProactiveOutreachService(adapter=_FakeAdapter(), model_hub=hub, store=store, identity_service=ident_svc)
        env = MessageEnvelope(
            message_id="m_regex_1",
            scene="group",
            group_id=486135657,
            sender_qq=10013,
            sender_nickname="小C",
            raw_text="我明早面试好紧张",
            self_qq=2164459727,
        )
        row = await pro.extract_and_schedule_followup(
            db_session, env, now_utc=datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
        )
        assert row is not None
        assert row.source == "regex"
        assert row.topic == "明早面试"
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_run_due_followups_cancels_when_user_already_reported_outcome(db_session) -> None:
    ident_svc = IdentityService()
    await ident_svc.upsert_from_message(db_session, 10014, "小D", group_id=486135657)
    await ident_svc.upsert_from_message(db_session, 10015, "小E", group_id=486135657)

    event_time = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)
    due_time = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
    now_run = datetime(2026, 12, 8, 9, 30, tzinfo=timezone.utc)  # 17:30 CST

    # Both users spoke recently; 10014 also already talked about 面试 outcome after event_at
    db_session.add_all(
        [
            ChatMessage(
                message_id="d_recent",
                scene="group",
                group_id=486135657,
                sender_qq=10014,
                sender_display_name="小D",
                raw_text="刚面试完感觉稳了",
                gatekeeper_decision="silent",
                created_at=event_time + timedelta(minutes=30),
            ),
            ChatMessage(
                message_id="e_recent",
                scene="group",
                group_id=486135657,
                sender_qq=10015,
                sender_display_name="小E",
                raw_text="今天好冷啊",
                gatekeeper_decision="silent",
                created_at=event_time + timedelta(minutes=20),
            ),
            ScheduledFollowup(
                scene="group",
                group_id=486135657,
                qq_id=10014,
                topic="周二面试",
                context_summary="小D 提到面试",
                event_at=event_time,
                due_at=due_time,
                sensitivity="normal",
                source="llm",
                status="pending",
                created_at=event_time - timedelta(days=1),
            ),
            ScheduledFollowup(
                scene="group",
                group_id=486135657,
                qq_id=10015,
                topic="答辩汇报",
                context_summary="小E 提到答辩汇报",
                event_at=event_time,
                due_at=due_time,
                sensitivity="normal",
                source="llm",
                status="pending",
                created_at=event_time - timedelta(days=1),
            ),
        ]
    )
    await db_session.commit()

    store = StateStore(force_memory=True)
    await store.connect()
    adapter = _FakeAdapter()
    try:
        pro = ProactiveOutreachService(adapter=adapter, model_hub=None, store=store, identity_service=ident_svc)
        sent = await pro.run_due_followups(db_session, now_utc=now_run)
        assert sent == 1
        assert len(adapter.sent) == 1
        assert "答辩" in adapter.sent[0][2]

        rows = (await db_session.execute(select(ScheduledFollowup).order_by(ScheduledFollowup.qq_id))).scalars().all()
        by_qq = {r.qq_id: r for r in rows}
        assert by_qq[10014].status == "cancelled"
        assert by_qq[10015].status == "sent"
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_sensitive_followup_in_group_without_private_history_is_cancelled(db_session) -> None:
    ident_svc = IdentityService()
    await ident_svc.upsert_from_message(db_session, 10016, "小F", group_id=486135657)
    event_time = datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc)
    due_time = datetime(2026, 12, 8, 8, 0, tzinfo=timezone.utc)
    now_run = datetime(2026, 12, 8, 8, 30, tzinfo=timezone.utc)

    db_session.add_all(
        [
            ChatMessage(
                message_id="f_msg",
                scene="group",
                group_id=486135657,
                sender_qq=10016,
                sender_display_name="小F",
                raw_text="今天去医院复诊",
                gatekeeper_decision="silent",
                created_at=now_run - timedelta(hours=4),
            ),
            ScheduledFollowup(
                scene="group",
                group_id=486135657,
                qq_id=10016,
                topic="医院复诊",
                context_summary="小F 提到去医院复诊",
                event_at=event_time,
                due_at=due_time,
                sensitivity="sensitive",
                source="llm",
                status="pending",
                created_at=event_time - timedelta(days=1),
            ),
        ]
    )
    await db_session.commit()

    store = StateStore(force_memory=True)
    await store.connect()
    adapter = _FakeAdapter()
    try:
        pro = ProactiveOutreachService(adapter=adapter, model_hub=None, store=store, identity_service=ident_svc)
        sent = await pro.run_due_followups(db_session, now_utc=now_run)
        assert sent == 0
        assert adapter.sent == []
        row = (await db_session.execute(select(ScheduledFollowup).where(ScheduledFollowup.qq_id == 10016))).scalar_one()
        assert row.status == "cancelled"
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_inline_followup_in_assemble_context_and_prompt_builder(db_session) -> None:
    ident_svc = IdentityService()
    await ident_svc.upsert_from_message(db_session, 10017, "小G", group_id=486135657)
    now = datetime.now(timezone.utc)
    db_session.add_all(
        [
            ScheduledFollowup(
                scene="group",
                group_id=486135657,
                qq_id=10017,
                topic="周三体检",
                context_summary="小G 提到去体检",
                due_at=now - timedelta(hours=1),
                sensitivity="sensitive",
                source="llm",
                status="pending",
            ),
            ScheduledFollowup(
                scene="group",
                group_id=486135657,
                qq_id=10017,
                topic="考科目二",
                context_summary="小G 提到今天考科目二",
                due_at=now - timedelta(minutes=30),
                sensitivity="normal",
                source="llm",
                status="pending",
            ),
            ScheduledFollowup(
                scene="group",
                group_id=486135657,
                qq_id=99999,
                topic="别人考试",
                context_summary="别人",
                due_at=now - timedelta(minutes=30),
                sensitivity="normal",
                source="llm",
                status="pending",
            ),
        ]
    )
    await db_session.commit()

    mem = MemoryService()
    ctx = await mem.assemble_context(
        db_session,
        scene="group",
        sender_qq=10017,
        group_id=486135657,
        query_text="刚到家歇会",
    )
    assert len(ctx["l3_pending_followups"]) == 1
    assert ctx["l3_pending_followups"][0]["topic"] == "考科目二"

    persona = PersonaVersion(
        version_tag="t_inline_fup",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是群聊里的小呆呆。",
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )
    env = MessageEnvelope(
        message_id="g_in_1",
        scene="group",
        group_id=486135657,
        sender_qq=10017,
        sender_nickname="小G",
        raw_text="刚到家歇会",
        self_qq=2164459727,
    )
    dec = GatekeeperDecision(action="soft_entry", target="bot", score=0.8, reason="ok")
    msgs = build_prompt_messages(persona=persona, memory_ctx=ctx, envelope=env, decision=dec)
    sys_text = "\n".join(m["content"] for m in msgs if m["role"] == "system" and isinstance(m["content"], str))
    assert "可以顺口关心" in sys_text
    assert "考科目二" in sys_text
    assert "周三体检" not in sys_text


@pytest.mark.asyncio
async def test_self_facts_extraction_and_isolation_from_l3_episodes(db_session) -> None:
    ident_svc = IdentityService()
    await ident_svc.upsert_from_message(db_session, 2164459727, "小呆呆", group_id=486135657)
    await ident_svc.upsert_from_message(db_session, 10018, "小H", group_id=486135657)

    bot_msg = ChatMessage(
        message_id="bot_m1",
        scene="group",
        group_id=486135657,
        sender_qq=2164459727,
        sender_display_name="小呆呆",
        raw_text="我最近在追葬送的芙莉莲，超好看",
        gatekeeper_decision="bot_reply",
    )
    human_msg = ChatMessage(
        message_id="hum_m1",
        scene="group",
        group_id=486135657,
        sender_qq=10018,
        sender_display_name="小H",
        raw_text="我也喜欢看动漫",
        gatekeeper_decision="silent",
    )
    db_session.add_all([bot_msg, human_msg])
    await db_session.commit()

    refl = ReflectionService(model_hub=_FakeHub())  # type: ignore[arg-type]
    llm_extracted = {
        "self_facts": [
            {"evidence_msg_ids": [bot_msg.id], "kind": "preference", "fact": "我最近在追葬送的芙莉莲"},
            {"evidence_msg_ids": [human_msg.id], "kind": "preference", "fact": "假冒人类说的话不应该入库"},
        ]
    }
    created = await refl._extract_self_facts(
        db_session, [bot_msg, human_msg], llm_extracted, datetime.now(timezone.utc).date()
    )
    await db_session.commit()
    assert created == 1

    self_rows = (
        await db_session.execute(select(MemoryEpisode).where(MemoryEpisode.scope == "self"))
    ).scalars().all()
    assert len(self_rows) == 1
    assert self_rows[0].content == "我最近在追葬送的芙莉莲"

    mem = MemoryService()
    ctx = await mem.assemble_context(
        db_session,
        scene="group",
        sender_qq=10018,
        group_id=486135657,
        query_text="你最近在追芙莉莲吗",
    )
    assert any("芙莉莲" in x["content"] for x in ctx["l5_self_memories"])
    assert all(ep["scope"] != "self" for ep in ctx["l3_episodes"])


@pytest.mark.asyncio
async def test_slang_relevance_ordering_and_origin_injection(db_session) -> None:
    ident_svc = IdentityService()
    await ident_svc.upsert_from_message(db_session, 10019, "小I", group_id=486135657)
    db_session.add_all(
        [
            GroupExpression(
                group_id=486135657,
                phrase="手欠",
                meaning="总爱手痒乱点按钮",
                origin="灵弈瞎点插件把bot搞重启",
                status="approved",
                usage_count=2,
            ),
            GroupExpression(
                group_id=486135657,
                phrase="爆金币",
                meaning="调侃朋友请客花钱",
                origin="春色抽奖翻车后大家起哄",
                status="approved",
                usage_count=25,
            ),
            ChatMessage(
                message_id="slang_l1_1",
                scene="group",
                group_id=486135657,
                sender_qq=10019,
                sender_display_name="小I",
                raw_text="刚才又手欠点错了",
                gatekeeper_decision="silent",
            ),
        ]
    )
    await db_session.commit()

    mem = MemoryService()
    ctx = await mem.assemble_context(
        db_session,
        scene="group",
        sender_qq=10019,
        group_id=486135657,
        query_text="真无语哈哈",
    )
    assert len(ctx["l4_group_slang"]) == 2
    assert ctx["l4_group_slang"][0]["phrase"] == "手欠"
    assert ctx["l4_group_slang"][0]["origin"] == "灵弈瞎点插件把bot搞重启"

    persona = PersonaVersion(
        version_tag="t_slang",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是群聊里的小呆呆。",
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )
    env = MessageEnvelope(
        message_id="slang_env_1",
        scene="group",
        group_id=486135657,
        sender_qq=10019,
        sender_nickname="小I",
        raw_text="真无语哈哈",
        self_qq=2164459727,
    )
    dec = GatekeeperDecision(action="soft_entry", target="bot", score=0.8, reason="ok")
    msgs = build_prompt_messages(persona=persona, memory_ctx=ctx, envelope=env, decision=dec)
    sys_text = "\n".join(m["content"] for m in msgs if m["role"] == "system" and isinstance(m["content"], str))
    assert "来历:灵弈瞎点插件把bot搞重启" in sys_text
