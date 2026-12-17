"""Tests for Stage 6.4 stability fixes, OneBot segments/notices, sticker synonyms, and bedtime_note isolation."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from echosea.cognition.speaker import parse_plain_text_bubbles
from echosea.domain.events import EventType
from echosea.domain.memory import DailyMoodNote
from echosea.infra.adapters.onebot_parser import parse_onebot_payload, split_text_and_face_segments
from echosea.infra.adapters.onebot_v11 import OneBotV11Adapter
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.sticker_repo import StickerEntry, StickerRepo
from echosea.infra.media_clients import sanitize_for_tts
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.gateway import OutgoingBubble
from echosea.ports.media import VisionResult

TZ_SH = timezone(timedelta(hours=8))


def test_parse_plain_text_bubbles_preserves_face_tag_and_drops_json_fragments() -> None:
    bubbles, _ = parse_plain_text_bubbles(
        '连彭于晏都吃闭门羹[表情:偷笑]\n{"bubbles": ["bad"]}\n[\n]\n"foo": "bar"\n["a", "b"]\n这波不亏'
    )
    assert bubbles == ["连彭于晏都吃闭门羹[表情:偷笑]", "这波不亏"]


def test_split_text_and_face_segments_and_tts_sanitize() -> None:
    segs = split_text_and_face_segments("哈哈[表情:偷笑]真的假的[表情:不存在]呀")
    assert segs == [
        {"type": "text", "data": {"text": "哈哈"}},
        {"type": "face", "data": {"id": "20"}},
        {"type": "text", "data": {"text": "真的假的"}},
        {"type": "text", "data": {"text": "呀"}},
    ]
    assert sanitize_for_tts("连彭于晏都吃闭门羹[表情:偷笑]") == "连彭于晏都吃闭门羹"


@pytest.mark.asyncio
async def test_onebot_outbound_sticker_subtype_and_face_segments(tmp_path: Path) -> None:
    now = datetime(2026, 12, 17, 16, 0, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    guard = QQGuard(clock=clock)
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        calls.append((action, params))
        return {"message_id": 101}

    adapter = OneBotV11Adapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        shadow_mode=False,
        rpc_transport=fake_rpc,
        self_id="99999",
    )

    # 1. send_bubble expands [表情:偷笑] to face segment and strips unknown
    await adapter.send_bubble(
        OutgoingBubble(channel_id="dm:12345", text="笑死我了[表情:偷笑][表情:不存在]")
    )
    assert calls[0][0] == "send_private_msg"
    assert calls[0][1]["message"] == [
        {"type": "text", "data": {"text": "笑死我了"}},
        {"type": "face", "data": {"id": "20"}},
    ]

    # 2. send_sticker includes sub_type=1 and summary
    stk_file = tmp_path / "meme.png"
    stk_file.write_bytes(b"\x89PNG\r\n\x1a\nfakepng")
    await adapter.send_sticker("group:555", str(stk_file))
    assert calls[1][0] == "send_group_msg"
    seg = calls[1][1]["message"][0]
    assert seg["type"] == "image"
    assert seg["data"]["sub_type"] == 1
    assert seg["data"]["summary"] == "[动画表情]"


@pytest.mark.asyncio
async def test_sticker_synonym_expansion(tmp_path: Path) -> None:
    now = datetime(2026, 12, 17, 16, 0, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    guard = QQGuard(clock=clock)

    class _DummyVision:
        async def analyze_image(self, image_bytes: bytes, *, prompt: str = "", for_sticker: bool = False) -> VisionResult:
            return VisionResult(description="搞笑猫", emotion_tags=["搞笑"], vibe_note="乐", is_sticker=True)

    repo = StickerRepo(storage_dir=tmp_path, vision=_DummyVision(), guard=guard, clock=clock)
    repo._by_hash["h1"] = StickerEntry(
        sticker_id="stk-1",
        sha256="h1",
        local_path=str(tmp_path / "a.png"),
        emotion_tags=["搞笑"],
        vibe_note="滑稽",
        vitality=60.0,
        created_at=now,
    )
    hits = repo.find_by_emotion("笑死")
    assert len(hits) == 1
    assert hits[0].sticker_id == "stk-1"


@pytest.mark.asyncio
async def test_peer_poke_and_group_member_notices_invalidate_cache() -> None:
    now = datetime(2026, 12, 17, 16, 0, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    guard = QQGuard(clock=clock)

    async def fake_rpc(action: str, params: dict[str, Any]) -> Any:
        if action == "get_group_member_list":
            return [
                {"user_id": "10001", "card": "樱酱", "nickname": "Sakura"},
                {"user_id": "10002", "card": "", "nickname": "阿明"},
            ]
        return {}

    adapter = OneBotV11Adapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        rpc_transport=fake_rpc,
        self_id="99999",
    )

    # 1. Peer poke: A (10002) pokes B (10001), neither is bot
    poke_ev = await adapter.handle_raw_payload(
        {
            "post_type": "notice",
            "notice_type": "notify",
            "sub_type": "poke",
            "self_id": 99999,
            "group_id": 888,
            "user_id": 10002,
            "target_id": 10001,
        }
    )
    assert poke_ev is not None
    assert poke_ev.event_type == EventType.POKE
    assert poke_ev.text == "戳了戳 樱酱"
    assert poke_ev.is_direct_to_bot() is False

    # Self-initiated poke must still be dropped
    self_poke, _ = parse_onebot_payload(
        {
            "post_type": "notice",
            "notice_type": "notify",
            "sub_type": "poke",
            "self_id": 99999,
            "group_id": 888,
            "user_id": 99999,
            "target_id": 10001,
        },
        platform="onebot_v11",
        now=now,
    )
    assert self_poke is None

    # Cache populated from poke lookup
    assert "888" in adapter._group_member_cache

    # 2. group_increase invalidates cache
    inc_ev = await adapter.handle_raw_payload(
        {
            "post_type": "notice",
            "notice_type": "group_increase",
            "sub_type": "approve",
            "self_id": 99999,
            "group_id": 888,
            "user_id": 10003,
            "operator_id": 10001,
        }
    )
    assert inc_ev is not None
    assert inc_ev.event_type == EventType.SYSTEM
    assert inc_ev.is_direct_to_bot() is False
    assert "加入了群聊" in inc_ev.text
    assert "888" not in adapter._group_member_cache

    # Re-populate cache then test group_decrease resolves name before invalidating
    await adapter.get_group_member_list("888")
    assert "888" in adapter._group_member_cache
    dec_ev = await adapter.handle_raw_payload(
        {
            "post_type": "notice",
            "notice_type": "group_decrease",
            "sub_type": "leave",
            "self_id": 99999,
            "group_id": 888,
            "user_id": 10002,
            "operator_id": 10002,
        }
    )
    assert dec_ev is not None
    assert dec_ev.event_type == EventType.SYSTEM
    assert dec_ev.text == "[群成员 阿明 退出了群聊]"
    assert dec_ev.is_direct_to_bot() is False
    assert "888" not in adapter._group_member_cache


@pytest.mark.asyncio
async def test_bedtime_note_isolated_by_channel() -> None:
    now = datetime(2026, 12, 17, 2, 30, tzinfo=TZ_SH)
    storage = InMemoryStorage()

    await storage.upsert_daily_mood_note(
        DailyMoodNote(
            note_date="2026-12-17",
            channel_id="dm:01",
            note_text="私聊里聊得很暖",
            mood_tag="warm",
            created_at=now,
        )
    )
    await storage.upsert_daily_mood_note(
        DailyMoodNote(
            note_date="2026-12-17",
            channel_id="group:small",
            note_text="小群互损笑疯了",
            mood_tag="happy",
            created_at=now + timedelta(minutes=1),
        )
    )

    dm_note = await storage.get_latest_daily_mood_note("dm:01")
    small_note = await storage.get_latest_daily_mood_note("group:small")
    big_note = await storage.get_latest_daily_mood_note("group:big51")

    assert dm_note is not None and dm_note.note_text == "私聊里聊得很暖"
    assert small_note is not None and small_note.note_text == "小群互损笑疯了"
    assert big_note is None
