from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.config import resolve_timezone
from app.core.memory_service import MemoryService
from app.core.prompt_builder import (
    DEFAULT_SYSTEM_PROMPT,
    build_prompt_messages,
    format_current_time_anchor,
)
from app.models.db import ChatMessage, MemoryEpisode, PersonaVersion, QQIdentity
from app.models.schemas import GatekeeperDecision, MessageEnvelope


def _make_persona() -> PersonaVersion:
    return PersonaVersion(
        version_tag="test-time",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt=DEFAULT_SYSTEM_PROMPT,
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )


def _make_envelope(text: str = "今天几号", scene: str = "group") -> MessageEnvelope:
    return MessageEnvelope(
        message_id="msg_1",
        scene=scene,
        group_id=10001 if scene == "group" else None,
        sender_qq=20002,
        sender_nickname="灵、弈",
        raw_text=text,
    )


def _make_decision() -> GatekeeperDecision:
    return GatekeeperDecision(action="direct_pass", target="bot", score=0.95, reason="direct_call")


def _base_memory_ctx() -> dict:
    return {
        "l1_working": [],
        "l1_group_to_dm_bridge": [],
        "l2_ambient_summaries": [],
        "l3_episodes": [],
        "l3_contextual_l0": [],
        "l3_contextual_l1": [],
        "l4_acquaintance": {},
        "l4_group_slang": [],
        "l5_self_state": {"energy_level": 80, "mood": "relaxed", "current_activity": "摸鱼看群", "diary_entry": ""},
    }


@pytest.mark.parametrize(
    ("hour", "expected_period"),
    [
        (2, "凌晨"),
        (6, "早上"),
        (9, "上午"),
        (12, "中午"),
        (15, "下午"),
        (18, "傍晚"),
        (20, "晚上"),
        (23, "深夜"),
    ],
)
def test_format_current_time_anchor_periods_and_tz(hour: int, expected_period: str):
    tz_bj = resolve_timezone("Asia/Shanghai")
    dt = datetime(2026, 12, 4, hour, 5, tzinfo=tz_bj)  # 2026-12-04 is Friday
    formatted = format_current_time_anchor(dt, "Asia/Shanghai")
    assert formatted == f"2026年12月4日 星期五 {expected_period} {hour:02d}:05（北京时间）"

    tz_tokyo = resolve_timezone("Asia/Tokyo")
    dt_tokyo = datetime(2026, 12, 4, hour, 5, tzinfo=tz_tokyo)
    assert format_current_time_anchor(dt_tokyo, "Asia/Tokyo").endswith("（Asia/Tokyo）")


def test_build_prompt_messages_injects_time_in_dynamic_block_only():
    tz_bj = resolve_timezone("Asia/Shanghai")
    now_local = datetime(2026, 12, 4, 20, 1, tzinfo=tz_bj)
    msgs = build_prompt_messages(
        _make_persona(),
        _base_memory_ctx(),
        _make_envelope(),
        _make_decision(),
        current_time=now_local,
        timezone_name="Asia/Shanghai",
    )
    static_system = msgs[0]["content"]
    dynamic_system = msgs[-2]["content"]

    assert "2026年12月4日" not in static_system
    assert "[当前时间]" not in static_system
    assert dynamic_system.startswith("[当前时间] 2026年12月4日 星期五 晚上 20:01（北京时间）")


def test_build_prompt_messages_formats_l1_working_timestamps_and_stays_compatible():
    tz_bj = resolve_timezone("Asia/Shanghai")
    now_local = datetime(2026, 12, 4, 20, 1, tzinfo=tz_bj)

    ctx = _base_memory_ctx()
    ctx["l1_working"] = [
        {
            "sender_qq": 20002,
            "sender": "灵、弈",
            "text": "去年聊的",
            "is_bot": False,
            "created_at": datetime(2025, 11, 1, 9, 10, tzinfo=tz_bj).isoformat(),
        },
        {
            "sender_qq": 20002,
            "sender": "灵、弈",
            "text": "前个月聊的",
            "is_bot": False,
            "created_at": datetime(2026, 10, 15, 14, 20, tzinfo=tz_bj).isoformat(),
        },
        {
            "sender_qq": 20002,
            "sender": "灵、弈",
            "text": "前天说的",
            "is_bot": False,
            "created_at": (now_local - timedelta(days=2)).replace(hour=18, minute=30).isoformat(),
        },
        {
            "sender_qq": 20002,
            "sender": "灵、弈",
            "text": "昨天说的",
            "is_bot": False,
            "created_at": (now_local - timedelta(days=1)).replace(hour=21, minute=15).isoformat(),
        },
        {
            "sender_qq": 99999,
            "sender": "小呆呆",
            "text": "第一行\n第二行",
            "is_bot": True,
            "created_at": now_local.replace(hour=20, minute=0).isoformat(),
        },
        {
            "sender_qq": 20002,
            "sender": "灵、弈",
            "text": "无时间戳兼容消息",
            "is_bot": False,
        },
    ]

    msgs = build_prompt_messages(
        _make_persona(),
        ctx,
        _make_envelope("继续"),
        _make_decision(),
        current_time=now_local,
    )
    dynamic_system = msgs[-2]["content"]

    assert "[2025-11-01 09:10][灵、弈(QQ:20002)]: 去年聊的" in dynamic_system
    assert "[10-15 14:20][灵、弈(QQ:20002)]: 前个月聊的" in dynamic_system
    assert "[前天 18:30][灵、弈(QQ:20002)]: 前天说的" in dynamic_system
    assert "[昨天 21:15][灵、弈(QQ:20002)]: 昨天说的" in dynamic_system
    assert "[20:00][我(小呆呆)]: 第一行" in dynamic_system
    assert "\n[我(小呆呆)]: 第二行" in dynamic_system
    assert "\n[灵、弈(QQ:20002)]: 无时间戳兼容消息" in dynamic_system


def test_build_prompt_messages_formats_l3_episode_and_l0_time_tags():
    tz_bj = resolve_timezone("Asia/Shanghai")
    now_local = datetime(2026, 12, 4, 20, 1, tzinfo=tz_bj)

    ctx = _base_memory_ctx()
    ctx["l3_episodes"] = [
        {"title": "今天的事", "content": "A", "created_at": now_local.isoformat()},
        {"title": "昨天的事", "content": "B", "created_at": (now_local - timedelta(days=1)).isoformat()},
        {"title": "三天前的事", "content": "C", "created_at": (now_local - timedelta(days=3)).isoformat()},
        {"title": "上个月的事", "content": "D", "created_at": datetime(2026, 11, 2, 12, 0, tzinfo=tz_bj).isoformat()},
        {"title": "去年的事", "content": "E", "created_at": datetime(2025, 11, 2, 12, 0, tzinfo=tz_bj).isoformat()},
    ]
    ctx["l3_contextual_l0"] = [
        {"title": "前天私聊日常", "content": "F", "created_at": (now_local - timedelta(days=2)).isoformat()},
    ]

    msgs = build_prompt_messages(
        _make_persona(),
        ctx,
        _make_envelope(),
        _make_decision(),
        current_time=now_local,
    )
    dynamic_system = msgs[-2]["content"]

    assert "- [今天] 今天的事: A" in dynamic_system
    assert "- [昨天] 昨天的事: B" in dynamic_system
    assert "- [3天前] 三天前的事: C" in dynamic_system
    assert "- [11-02] 上个月的事: D" in dynamic_system
    assert "- [2025-11-02] 去年的事: E" in dynamic_system
    assert "- [前天] 前天私聊日常: F" in dynamic_system


def test_build_prompt_messages_search_tool_temporal_guidance():
    msgs = build_prompt_messages(
        _make_persona(),
        _base_memory_ctx(),
        _make_envelope("游戏啥时候发售"),
        _make_decision(),
        enable_search_tools=True,
    )
    static_system = msgs[0]["content"]
    assert "[联网工具使用准则]" in static_system
    assert "务必对照[当前时间]判断日期是已过去还是未来" in static_system


@pytest.mark.asyncio
async def test_memory_service_assemble_context_exposes_created_at(db_session):
    now_utc = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    sender_qq = 88001
    group_id = 77001

    db_session.add(QQIdentity(qq_id=sender_qq, nickname="Tester"))
    await db_session.flush()

    db_session.add(
        ChatMessage(
            message_id="m_time_1",
            scene="group",
            group_id=group_id,
            sender_qq=sender_qq,
            sender_display_name="Tester",
            raw_text="测试时间感知",
            created_at=now_utc - timedelta(minutes=5),
        )
    )
    db_session.add(
        MemoryEpisode(
            scope="public_group",
            group_id=group_id,
            qq_id=sender_qq,
            title="公开记忆",
            content="群里聊过游戏发售日",
            privacy_tier="L0",
            importance=0.9,
            created_at=now_utc - timedelta(days=2),
        )
    )
    db_session.add(
        MemoryEpisode(
            scope="private_dm",
            qq_id=sender_qq,
            title="私聊L0记忆",
            content="平时喜欢玩主机游戏",
            privacy_tier="L0",
            importance=0.9,
            created_at=now_utc - timedelta(days=1),
        )
    )
    await db_session.commit()

    svc = MemoryService()
    ctx = await svc.assemble_context(
        db_session,
        scene="group",
        sender_qq=sender_qq,
        group_id=group_id,
        query_text="游戏发售日",
    )

    assert len(ctx["l1_working"]) == 1
    assert isinstance(ctx["l1_working"][0]["created_at"], str)
    assert datetime.fromisoformat(ctx["l1_working"][0]["created_at"])

    assert len(ctx["l3_episodes"]) >= 1
    assert isinstance(ctx["l3_episodes"][0]["created_at"], str)
    assert datetime.fromisoformat(ctx["l3_episodes"][0]["created_at"])

    assert len(ctx["l3_contextual_l0"]) == 1
    assert isinstance(ctx["l3_contextual_l0"][0]["created_at"], str)
    assert datetime.fromisoformat(ctx["l3_contextual_l0"][0]["created_at"])
