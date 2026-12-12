"""Unit tests for Step 2.2: OneBot/SnowLuma adapters, QQGuard, StickerRepo, QzoneClient, and identity seed."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from echosea.domain.events import EventType
from echosea.infra.adapters.onebot_parser import parse_onebot_payload
from echosea.infra.adapters.qq_guard import ActionPolicy, QQGuard
from echosea.infra.adapters.snowluma import SnowLumaAdapter
from echosea.infra.adapters.sticker_repo import StickerRepo
from echosea.infra.identity_seed import seed_identities_from_yaml
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.gateway import OutgoingBubble
from echosea.ports.media import VisionResult

TZ_CN = timezone(timedelta(hours=8))


async def _noop_sleep(_sec: float) -> None:
    return None


@pytest.mark.asyncio
async def test_identity_seed_skips_placeholders_and_loads_real_entries(tmp_path: Path) -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 15, 0, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    cfg = tmp_path / "identities.yaml"
    cfg.write_text(
        """
identities:
  - canonical_id: "u-placeholder"
    primary_alias: "占位"
    platform: "snowluma"
    platform_user_id: "REPLACE_WITH_QQ"
  - canonical_id: "u-01"
    primary_alias: "01"
    nicknames: ["灵弈"]
    platform: "snowluma"
    platform_user_id: "10001"
    intimacy: 0.95
""",
        encoding="utf-8",
    )
    loaded = await seed_identities_from_yaml(storage, clock, cfg)
    assert loaded == 1
    prof = await storage.resolve_identity("snowluma", "10001")
    assert prof is not None and prof.primary_alias == "01"
    assert await storage.resolve_identity("snowluma", "REPLACE_WITH_QQ") is None


def test_onebot_parser_handles_array_cq_and_drops_self_echoes() -> None:
    now = datetime(2026, 12, 12, 21, 0, tzinfo=TZ_CN)

    # 1) Self-echoes MUST be dropped
    assert parse_onebot_payload({"post_type": "message_sent", "self_id": 999}, platform="snowluma", now=now) == (None, None)
    assert parse_onebot_payload(
        {"post_type": "message", "self_id": 999, "user_id": 999, "raw_message": "hi"},
        platform="snowluma",
        now=now,
    ) == (None, None)

    # 2) Array segment format with reply + at + image
    ev_arr, rid_arr = parse_onebot_payload(
        {
            "post_type": "message",
            "message_type": "group",
            "self_id": 999,
            "group_id": 888,
            "user_id": 10001,
            "message_id": 501,
            "sender": {"card": "灵丶弈"},
            "message": [
                {"type": "reply", "data": {"id": "499"}},
                {"type": "at", "data": {"qq": "999"}},
                {"type": "text", "data": {"text": " 看看这张图"}},
                {"type": "image", "data": {"url": "https://img.example/1.jpg"}},
            ],
        },
        platform="snowluma",
        now=now,
    )
    assert ev_arr is not None
    assert ev_arr.event_type == EventType.MENTION
    assert ev_arr.text == "看看这张图"
    assert rid_arr == "499"
    assert len(ev_arr.attachments) == 1

    # 3) CQ-code string format
    ev_cq, rid_cq = parse_onebot_payload(
        {
            "post_type": "message",
            "message_type": "group",
            "self_id": 999,
            "group_id": 888,
            "user_id": 10002,
            "message_id": 502,
            "raw_message": "[CQ:reply,id=501][CQ:at,qq=999]哈哈",
        },
        platform="snowluma",
        now=now,
    )
    assert ev_cq is not None and ev_cq.event_type == EventType.MENTION
    assert ev_cq.text == "哈哈" and rid_cq == "501"

    # 4) Poke & Friend Request
    ev_poke, _ = parse_onebot_payload(
        {"post_type": "notice", "notice_type": "notify", "sub_type": "poke", "self_id": 999, "target_id": 999, "user_id": 10001, "group_id": 888},
        platform="snowluma",
        now=now,
    )
    assert ev_poke is not None and ev_poke.event_type == EventType.POKE

    ev_req, _ = parse_onebot_payload(
        {"post_type": "request", "request_type": "friend", "self_id": 999, "user_id": 10003, "comment": "我是阿哲", "flag": "f-1"},
        platform="snowluma",
        now=now,
    )
    assert ev_req is not None and ev_req.event_type == EventType.FRIEND_REQUEST


@pytest.mark.asyncio
async def test_snowluma_quote_fallback_shadow_mode_and_graceful_degradation() -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 21, 0, tzinfo=TZ_CN))
    guard = QQGuard(clock=clock, sleep_fn=_noop_sleep)
    rpc_calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        rpc_calls.append((action, params))
        if action == "get_msg":
            return {"sender": {"card": "蓝豆"}, "raw_message": "今晚一定不熬夜"}
        if action == "set_msg_emoji_like":
            raise RuntimeError("unsupported API")
        return {"message_id": 777}

    adapter = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        shadow_mode=True,
        qzone_enabled=False,
        rpc_transport=fake_rpc,
    )

    # Quote resolution via get_msg RPC fallback
    ev = await adapter.handle_raw_payload(
        {
            "post_type": "message",
            "message_type": "group",
            "self_id": 999,
            "group_id": 888,
            "user_id": 10001,
            "message_id": 601,
            "raw_message": "[CQ:reply,id=600]真的吗",
        }
    )
    assert ev is not None and ev.quoted is not None
    assert ev.quoted.sender_label == "蓝豆" and ev.quoted.text == "今晚一定不熬夜"

    # Shadow mode physically blocks outbound sends (no send_group_msg RPC!)
    sent_id = await adapter.send_bubble(OutgoingBubble(channel_id="group:888", text="测试"))
    assert sent_id == "shadow-blocked"
    assert not any(a == "send_group_msg" for a, _ in rpc_calls)

    # Default-disabled Qzone blocks posting
    assert await adapter.qzone.post_status("测试空间") is False

    # Disable shadow mode and verify unsupported emoji reaction gracefully degrades capability
    adapter.shadow_mode = False
    assert adapter.capabilities.can_react_emoji is True
    await adapter.send_reaction("group:888", "601", "128")
    assert adapter.capabilities.can_react_emoji is False


@pytest.mark.asyncio
async def test_qq_guard_loose_fuse_toggle_and_sticker_dedup_eviction(tmp_path: Path) -> None:
    clock = VirtualClock(datetime(2026, 12, 13, 3, 0, tzinfo=TZ_CN))  # 03:00 AM
    guard = QQGuard.from_config(
        {
            "enabled": True,
            "policies": {
                "poke": {"max_count": 3, "window_seconds": 60, "min_jitter": 0.0, "max_jitter": 0.0},
                "qzone_post": {"max_count": 10, "window_seconds": 86400},
                "sticker_steal": {"max_count": 5, "window_seconds": 3600},
            },
        },
        clock=clock,
        sleep_fn=_noop_sleep,
    )

    # Curfew removed: Qzone post is allowed even at 03:00 AM (circadian clock decides naturally)
    assert await guard.acquire("qzone_post", target="self") is True

    # Consecutive pokes to the SAME target are smooth; only trips the loose anti-loop cap (>3/min)
    assert await guard.acquire("poke", target="10001") is True
    assert await guard.acquire("poke", target="10001") is True
    assert await guard.acquire("poke", target="10001") is True
    assert await guard.acquire("poke", target="10001") is False

    # Master toggle off bypasses all caps immediately
    guard.enabled = False
    assert await guard.acquire("poke", target="10001") is True
    guard.enabled = True

    # StickerRepo: 5MB cap, sha256 dedup BEFORE Vision, and capacity eviction deleting disk file
    vision_calls = 0

    class CountingVision:
        async def analyze_image(self, image_bytes: bytes, *, prompt: str = "", for_sticker: bool = False) -> VisionResult:
            nonlocal vision_calls
            vision_calls += 1
            return VisionResult(description="滑稽", emotion_tags=["吐槽"], vibe_note="阴阳怪气", is_sticker=True)

    repo = StickerRepo(
        storage_dir=tmp_path / "stickers",
        vision=CountingVision(),
        guard=guard,
        clock=clock,
        max_items=2,
        max_bytes=1024,
    )
    # Oversized rejected before Vision
    assert await repo.ingest_sticker(b"x" * 2048) is None
    assert vision_calls == 0

    # Same bytes twice -> Vision called ONCE
    s1 = await repo.ingest_sticker(b"img-one")
    s1_dup = await repo.ingest_sticker(b"img-one")
    assert s1 is not None and s1_dup is not None and s1.sha256 == s1_dup.sha256
    assert vision_calls == 1
    s1.vitality = 10.0  # Make s1 lowest vitality

    s2 = await repo.ingest_sticker(b"img-two")
    s3 = await repo.ingest_sticker(b"img-three")
    assert s2 is not None and s3 is not None
    assert repo.count() == 2
    assert repo.get_by_hash(s1.sha256) is None
    assert not Path(s1.local_path).exists()  # Evicted file deleted from disk
