"""Tests for v2.6.1: @other context visibility, explicit alias teaching, and autonomous same-group @ / poke."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.brain_service import CompanionPipeline
from app.core.memory_service import MemoryService
from app.core.prompt_builder import build_prompt_messages
from app.core.redis_store import StateStore
from app.core.social_action_service import SocialActionService
from app.models.db import ChatMessage, PendingAdminApproval, PersonaVersion, QQIdentity
from app.models.schemas import GatekeeperDecision, MessageEnvelope


class _FakeSocialAdapter:
    def __init__(self, bot_qq: int = 2164459727) -> None:
        self.bot_qq = bot_qq
        self.capabilities = {"send_group_msg": True, "group_poke": True, "friend_poke": True, "send_poke": True}
        self.pings: list[tuple[int, int, str]] = []
        self.pokes: list[tuple[int | None, int]] = []

    async def send_group_ping(self, *, session, group_id: int, target_qq: int, text: str, request_id: str):
        self.pings.append((group_id, target_qq, text))
        return SimpleNamespace(
            status="sent",
            onebot_message_id=f"ob_ping_{len(self.pings)}",
            onebot_status="accepted",
            payload_text=f"@{target_qq} {text}",
            error_message=None,
        )

    async def get_group_member_list_ids(self, group_id: int) -> list[int]:
        return [1111, 2222, 3333, 4444] if group_id in (1001, 2002) else []

    async def send_message(self, session, scene: str, target_id: int, text: str, reply_to_msg_id=None):
        return SimpleNamespace(status="sent", onebot_message_id="ob_adm_1")

    async def send_poke(self, group_id: int | None, target_qq: int):
        self.pokes.append((group_id, target_qq))
        return {"ok": True, "group_id": group_id, "target_qq": target_qq}


@pytest.mark.asyncio
async def test_other_mention_visibility_in_l1_and_current_turn(db_session) -> None:
    db_session.add_all(
        [
            QQIdentity(qq_id=2445955246, nickname="灵丶弈"),
            QQIdentity(qq_id=1983133592, nickname="蓝豆", group_cards={"486135657": "蓝豆"}),
            ChatMessage(
                message_id="m_at_hist",
                scene="group",
                group_id=486135657,
                sender_qq=2445955246,
                sender_display_name="灵丶弈",
                raw_text="这个叫蓝豆",
                mentioned_qqs=[1983133592],
                gatekeeper_decision="soft_entry",
            ),
        ]
    )
    await db_session.commit()

    mem = MemoryService()
    ctx = await mem.assemble_context(
        db_session,
        scene="group",
        sender_qq=2445955246,
        group_id=486135657,
        query_text="",
    )
    assert ctx["l1_working"][0]["mentioned_targets"] == [{"qq": 1983133592, "name": "蓝豆"}]

    persona = PersonaVersion(
        version_tag="t_mentions",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是群聊里的小呆呆。",
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )
    dec = GatekeeperDecision(action="direct_pass", target="bot", score=1.0, reason="at")

    # Case 1: current turn (different text so L1 history item stays visible) mentioning another member
    env_text = MessageEnvelope(
        message_id="cur_1",
        scene="group",
        group_id=486135657,
        sender_qq=2445955246,
        sender_nickname="灵丶弈",
        raw_text="记住了吗他叫啥",
        mentioned_qqs=[1983133592],
        self_qq=2164459727,
    )
    msgs_1 = build_prompt_messages(
        persona=persona,
        memory_ctx=ctx,
        envelope=env_text,
        decision=dec,
        mentioned_users=["蓝豆(QQ:1983133592) [好感/熟度:10]"],
    )
    user_1 = msgs_1[-1]["content"]
    sys_1 = "\n".join(m["content"] for m in msgs_1 if m["role"] == "system" and isinstance(m["content"], str))
    assert "[@了 @蓝豆(QQ:1983133592)] 这个叫蓝豆" in sys_1
    assert "[本句@了: @蓝豆(QQ:1983133592)] 记住了吗他叫啥" in user_1

    # Case 2: empty raw_text mentioning both bot and another member (must NOT say "只艾特了你")
    env_empty = MessageEnvelope(
        message_id="cur_2",
        scene="group",
        group_id=486135657,
        sender_qq=2445955246,
        sender_nickname="灵丶弈",
        raw_text="",
        mentioned_qqs=[2164459727, 1983133592],
        self_qq=2164459727,
    )
    msgs_2 = build_prompt_messages(
        persona=persona,
        memory_ctx=ctx,
        envelope=env_empty,
        decision=dec,
        mentioned_users=["蓝豆(QQ:1983133592) [好感/熟度:10]"],
    )
    user_2 = msgs_2[-1]["content"]
    assert "只艾特了你" not in user_2
    assert "同时艾特了 @蓝豆(QQ:1983133592)" in user_2


@pytest.mark.asyncio
async def test_learn_explicit_mentioned_alias_and_reject_stopwords(db_session) -> None:
    db_session.add(QQIdentity(qq_id=1983133592, nickname="阴天", known_names=["阴天"], public_profile={}))
    await db_session.commit()

    # Instantiate lightweight pipeline stub just to invoke _learn_explicit_mentioned_alias
    pipe = CompanionPipeline.__new__(CompanionPipeline)

    env_teach = MessageEnvelope(
        message_id="teach_1",
        scene="group",
        group_id=486135657,
        sender_qq=2445955246,
        sender_nickname="灵丶弈",
        raw_text="这个叫蓝豆",
        mentioned_qqs=[1983133592],
        self_qq=2164459727,
    )
    learned = await pipe._learn_explicit_mentioned_alias(db_session, env_teach, bot_qq=2164459727)
    assert learned == "蓝豆"

    ident = await db_session.get(QQIdentity, 1983133592)
    assert ident is not None
    assert "蓝豆" in ident.known_names
    assert ident.public_profile["relationship"]["preferred_address"] == "蓝豆"

    # Stopword / ordinary verb phrase must NOT be learned as alias
    env_stop = MessageEnvelope(
        message_id="teach_2",
        scene="group",
        group_id=486135657,
        sender_qq=2445955246,
        sender_nickname="灵丶弈",
        raw_text="今天还能叫故事吗",
        mentioned_qqs=[1983133592],
        self_qq=2164459727,
    )
    assert await pipe._learn_explicit_mentioned_alias(db_session, env_stop, bot_qq=2164459727) is None


@pytest.mark.asyncio
async def test_same_group_ping_active_member_and_send_poke_cooldown(db_session) -> None:
    now_utc = datetime.now(timezone.utc)
    db_session.add_all(
        [
            QQIdentity(qq_id=1111, nickname="提问者", relationship_level=3),
            QQIdentity(qq_id=2222, nickname="活跃蓝豆", relationship_level=1),
            QQIdentity(qq_id=3333, nickname="跨群潜水", relationship_level=1),
            ChatMessage(
                message_id="sg_1",
                scene="group",
                group_id=1001,
                sender_qq=1111,
                sender_display_name="提问者",
                raw_text="喊一下蓝豆",
                created_at=now_utc - timedelta(minutes=2),
            ),
            ChatMessage(
                message_id="sg_2",
                scene="group",
                group_id=1001,
                sender_qq=2222,
                sender_display_name="活跃蓝豆",
                raw_text="我刚冒个泡",
                created_at=now_utc - timedelta(minutes=3),
            ),
            ChatMessage(
                message_id="cg_3",
                scene="group",
                group_id=2002,
                sender_qq=3333,
                sender_display_name="跨群潜水",
                raw_text="以前在2002群",
                created_at=now_utc - timedelta(days=2),
            ),
        ]
    )
    await db_session.commit()

    store = StateStore(force_memory=True)
    await store.connect()
    try:
        adapter = _FakeSocialAdapter()
        svc = SocialActionService(adapter=adapter, store=store, admin_qq=999999)
        # Mock quiet hours active (always True) to prove same-group active member skips HITL while cross-group triggers HITL
        svc.is_quiet_hours = lambda cfg, now_dt=None: True  # type: ignore[method-assign]

        ok_sg, res_sg = await svc.execute_tool_call(
            db_session,
            fn_name="ping_group_member",
            args={"group_id": 1001, "target_qq": 2222, "message": "来啦老弟"},
            actor_qq=1111,
            actor_name="提问者",
            origin_scene="group",
            origin_group_id=1001,
            origin_message_id="sg_1",
            request_id="req_sg_1",
        )
        assert ok_sg is True
        assert res_sg["ok"] is True
        assert "不必再重复" in res_sg.get("instruction", "")
        assert len(adapter.pings) == 1

        # Cross-group ping during quiet hours still triggers HITL approval
        ok_cg, res_cg = await svc.execute_tool_call(
            db_session,
            fn_name="ping_group_member",
            args={"group_id": 2002, "target_qq": 3333, "message": "快回来"},
            actor_qq=1111,
            actor_name="提问者",
            origin_scene="group",
            origin_group_id=1001,
            origin_message_id="sg_1",
            request_id="req_cg_1",
        )
        assert ok_cg is False
        assert res_cg["status"] == "pending_admin_approval"
        approvals = (await db_session.execute(select(PendingAdminApproval))).scalars().all()
        assert len(approvals) == 1

        # Group send_poke on another active member (4444) works first time and enters cooldown on immediate repeat
        db_session.add(QQIdentity(qq_id=4444, nickname="阿四", relationship_level=5))
        await db_session.commit()
        ok_p1, _ = await svc.execute_tool_call(
            db_session,
            fn_name="send_poke",
            args={"group_id": 1001, "target_qq": 4444},
            actor_qq=1111,
            actor_name="提问者",
            origin_scene="group",
            origin_group_id=1001,
            origin_message_id="sg_1",
            request_id="req_p1",
        )
        assert ok_p1 is True
        assert adapter.pokes == [(1001, 4444)]

        ok_p2, res_p2 = await svc.execute_tool_call(
            db_session,
            fn_name="send_poke",
            args={"group_id": 1001, "target_qq": 4444},
            actor_qq=1111,
            actor_name="提问者",
            origin_scene="group",
            origin_group_id=1001,
            origin_message_id="sg_1",
            request_id="req_p2",
        )
        assert ok_p2 is False
        assert res_p2["status"] == "cooldown"
    finally:
        await store.close()
