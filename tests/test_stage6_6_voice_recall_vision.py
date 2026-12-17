from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from echosea.app.runtime import (
    EchoSeaRuntime,
    split_long_bubbles_for_text_fallback,
)
from echosea.cognition.sensory_buffer import SensoryBatch, SensoryBuffer
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.state import ChannelState
from echosea.infra.adapters.onebot_v11 import OneBotV11Adapter
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.media_clients import (
    DoubaoSeedICLTTS,
    OpenAICompatSTT,
    STTResult,
    merge_mp3_chunks,
)


def _now(offset_sec: int = 0) -> datetime:
    return datetime(2026, 12, 17, 22, 0, 0, tzinfo=timezone.utc) + timedelta(
        seconds=offset_sec
    )


@pytest.mark.asyncio
async def test_doubao_v3_single_shot_long_text_up_to_450_chars(monkeypatch):
    tts = DoubaoSeedICLTTS(
        endpoint="https://openspeech.bytedance.com/api/v3/tts/unidirectional",
    )
    called_segments: list[str] = []

    def fake_call_segment(seg: str, *, speech_rate: int = 0, tone: str = "") -> bytes:
        called_segments.append(seg)
        return b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 10

    monkeypatch.setattr(tts, "_call_segment", fake_call_segment)

    long_story = (
        "从前有一只特别爱赖床的小橘猫，每天晚上都要缩在窗台的小毛毯里数星星。"
        "有一天夜里起风了，它听见楼下便利店的门铃叮咚响了一声，就眯着眼睛往外探头。"
        "原来是晚归的店员顺手给它放了一小碟温热的羊奶，旁边还搁着一根刚烤好的小鱼干。"
        "小橘猫蹭了蹭玻璃，慢吞吞地溜下楼舔干净，又踩着月光溜回被窝里打起了小呼噜。"
        "你也乖乖闭上眼睛吧，晚风都替你把今天的烦心事吹跑啦。"
    )
    assert 150 <= len(long_story) <= 400

    res = await tts.synthesize(long_story)
    assert res.segments == 1
    assert len(called_segments) == 1
    assert res.audio_bytes.startswith(b"ID3")


def test_merge_mp3_chunks_strips_duplicate_id3_headers():
    # ID3v2 header: "ID3" + ver(3,0) + flags(0) + synchsafe size(4) + 4 payload bytes
    hdr1 = b"ID3\x03\x00\x00\x00\x00\x00\x04AAAA"
    frames1 = b"\xff\xfb\x90\x00FRAME1"
    id3v1 = b"TAG" + b"\x00" * 125

    hdr2 = b"ID3\x03\x00\x00\x00\x00\x00\x04BBBB"
    frames2 = b"\xff\xfb\x90\x00FRAME2"

    merged = merge_mp3_chunks([hdr1 + frames1 + id3v1, hdr2 + frames2])
    assert merged.startswith(hdr1 + frames1)
    assert b"TAG" not in merged
    assert b"BBBB" not in merged
    assert merged.endswith(frames2)
    assert merged == hdr1 + frames1 + frames2


def test_split_long_bubbles_for_text_fallback():
    long_text = (
        "从前有一只特别爱赖床的小橘猫，每天晚上都要缩在窗台的小毛毯里数星星。"
        "有一天夜里起风了，它听见楼下便利店的门铃叮咚响了一声，就眯着眼睛往外探头。"
        "原来是晚归的店员顺手给它放了一小碟温热的羊奶，旁边还搁着一根刚烤好的小鱼干。"
        "小橘猫蹭了蹭玻璃，慢吞吞地溜下楼舔干净，又踩着月光溜回被窝里打起了小呼噜。"
        "你也乖乖闭上眼睛吧，晚风都替你把今天的烦心事吹跑啦。"
    )
    bubbles = split_long_bubbles_for_text_fallback([long_text], max_bubble_chars=80)
    assert len(bubbles) >= 3
    assert all(len(b) <= 80 for b in bubbles)
    assert "".join(bubbles) == long_text


@pytest.mark.asyncio
async def test_onebot_recall_restores_original_text_and_pure_image_quote():
    clock = SimpleNamespace(now=lambda: _now())
    adapter = OneBotV11Adapter(
        http_base_url="http://127.0.0.1:0",
        ws_url="ws://127.0.0.1:0",
        clock=clock,
        guard=QQGuard(clock=clock),
    )

    # 1. Inbound text message -> cached -> recalled
    msg_payload = {
        "post_type": "message",
        "message_type": "group",
        "self_id": 10000,
        "group_id": 123456,
        "user_id": 222222,
        "message_id": 9001,
        "message": [{"type": "text", "data": {"text": "其实我偷偷买了十杯奶茶"}}],
        "sender": {"nickname": "蓝豆", "card": "蓝豆"},
        "time": 1700000000,
    }
    ev_msg = await adapter.handle_raw_payload(msg_payload)
    assert ev_msg is not None
    assert "9001" in adapter._msg_cache

    recall_payload = {
        "post_type": "notice",
        "notice_type": "group_recall",
        "self_id": 10000,
        "group_id": 123456,
        "user_id": 222222,
        "operator_id": 222222,
        "message_id": 9001,
        "time": 1700000005,
    }
    ev_recall = await adapter.handle_raw_payload(recall_payload)
    assert ev_recall is not None
    assert ev_recall.text == "撤回了一条消息（撤回前发的是：其实我偷偷买了十杯奶茶）"
    assert ev_recall.raw_meta["recalled_text"] == "其实我偷偷买了十杯奶茶"

    # 2. Pure image message cached -> vision updated -> cached text updated
    img_payload = {
        "post_type": "message",
        "message_type": "group",
        "self_id": 10000,
        "group_id": 123456,
        "user_id": 222222,
        "message_id": 9002,
        "message": [{"type": "image", "data": {"url": "https://img.example/a.png"}}],
        "sender": {"nickname": "蓝豆"},
        "time": 1700000010,
    }
    await adapter.handle_raw_payload(img_payload)
    assert adapter._msg_cache["9002"].text == "[图片]"
    adapter.update_cached_message_text("9002", "[图片画面：一只戴墨镜的柴犬]")
    assert adapter._msg_cache["9002"].text == "[图片画面：一只戴墨镜的柴犬]"

    # 3. _resolve_quote on pure-image message via get_msg fallback (cache miss)
    async def fake_rpc(action: str, params: dict, timeout: float = 10.0):
        if action == "get_msg" and str(params.get("message_id")) == "9003":
            return {
                "sender": {"nickname": "小木"},
                "message": [
                    {"type": "image", "data": {"url": "https://img.example/b.png"}}
                ],
            }
        return {}

    adapter.call_rpc = fake_rpc  # type: ignore[method-assign]
    quote = await adapter._resolve_quote("9003", self_id="10000")
    assert quote is not None
    assert quote.sender_label == "小木"
    assert "[图片]" in quote.text


def test_sensory_buffer_group_burst_debounce_is_2s_and_dm_is_1_2s():
    buf = SensoryBuffer()
    now = _now()

    g_ev = UnifiedEvent(
        event_id="e1",
        platform="qq",
        channel_id="group:123",
        channel_type="group",
        event_type=EventType.MESSAGE,
        timestamp=now,
        text="在吗",
        raw_meta={"is_direct_to_bot": True},
    )
    buf.push(g_ev)
    assert buf.debounce_seconds("group:123", in_active_thread=True) == 2.0

    dm_ev = UnifiedEvent(
        event_id="e2",
        platform="qq",
        channel_id="dm:999",
        channel_type="dm",
        event_type=EventType.MESSAGE,
        timestamp=now,
        text="在吗",
        raw_meta={"is_direct_to_bot": True},
    )
    buf.push(dm_ev)
    assert buf.debounce_seconds("dm:999", in_active_thread=True) == 1.2


def _make_minimal_runtime(*, vision=None, stt=None, image_fetcher=None):
    clock = SimpleNamespace(now=lambda: _now())
    storage = SimpleNamespace()
    gateway = SimpleNamespace(
        capabilities=SimpleNamespace(can_steal_sticker=False),
        update_cached_message_text=lambda eid, txt: None,
    )
    identity = SimpleNamespace()
    buf = SensoryBuffer()
    sub = SimpleNamespace(
        _persona_name="小呆呆", _self_aliases=["小呆呆", "呆呆"], _persona_anchors=[]
    )
    speaker = SimpleNamespace()
    fb = SimpleNamespace()
    return EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gateway,
        identity_resolver=identity,
        sensory_buffer=buf,
        subconscious=sub,
        speaker=speaker,
        feedback_observer=fb,
        vision=vision,
        stt=stt,
        image_fetcher=image_fetcher,
    )


@pytest.mark.asyncio
async def test_inbound_voice_fallback_and_stt_transcription():
    # 1. Unconfigured STT -> graceful fallback placeholder
    rt_no_stt = _make_minimal_runtime(stt=OpenAICompatSTT(endpoint="", api_key=""))
    ev = UnifiedEvent(
        event_id="v1",
        platform="qq",
        channel_id="dm:01",
        channel_type="dm",
        event_type=EventType.MESSAGE,
        timestamp=_now(),
        text="",
        attachments=[
            {"type": "record", "file": "abc.amr", "url": "https://cdn.example/abc.amr"}
        ],
    )
    enriched = await rt_no_stt._enrich_inbound_voice_event(ev)
    assert enriched.text == "[发了一条语音消息（暂时没听清内容）]"

    # 2. Configured STT -> transcribes to [语音消息：<text>]
    class FakeSTT:
        is_configured = True

        async def transcribe(self, audio_bytes: bytes, *, fmt: str = "mp3") -> STTResult:
            return STTResult(text="晚安小呆呆", confidence=0.95)

    async def fake_fetch(url: str) -> bytes:
        return b"FAKEAUDIO"

    rt_with_stt = _make_minimal_runtime(stt=FakeSTT(), image_fetcher=fake_fetch)
    enriched2 = await rt_with_stt._enrich_inbound_voice_event(ev)
    assert enriched2.text == "[语音消息：晚安小呆呆]"
    assert enriched2.raw_meta["voice_transcript"] == "晚安小呆呆"


@pytest.mark.asyncio
async def test_non_hot_group_vision_throttle_3_per_60s_and_dm_at_exempt():
    calls: list[str] = []

    class FakeVision:
        async def analyze_image(
            self, img_bytes: bytes, *, prompt: str, for_sticker: bool = False
        ):
            calls.append(prompt)
            return SimpleNamespace(description="一只橘猫在打哈欠")

    async def fake_fetch(url: str) -> bytes:
        return b"\x89PNG\r\n\x1a\nFAKE"

    rt = _make_minimal_runtime(vision=FakeVision(), image_fetcher=fake_fetch)
    now = _now()
    acquaintance = IdentitySnapshot(
        canonical_id="u-landou",
        primary_alias="蓝豆",
        intimacy=0.82,
        display_name="蓝豆",
    )
    # Cold channel (not in active thread)
    ch_state = ChannelState(
        channel_id="group:777",
        last_updated_at=now - timedelta(minutes=20),
        active_thread_until=None,
    )

    def make_batch(
        idx: int, *, channel_type: str = "group", direct: bool = False
    ) -> SensoryBatch:
        cid = "dm:01" if channel_type == "dm" else "group:777"
        ev = UnifiedEvent(
            event_id=f"img-{idx}",
            platform="qq",
            channel_id=cid,
            channel_type=channel_type,
            event_type=EventType.MENTION if direct else EventType.MESSAGE,
            timestamp=now + timedelta(seconds=idx),
            sender=acquaintance,
            text="",
            attachments=[{"type": "image", "url": f"https://img.example/{idx}.png"}],
            raw_meta={},
        )
        return SensoryBatch(channel_id=cid, events=[ev], recent_history=[], epoch=idx)

    # 1..3 non-hot group images -> allowed
    for i in range(1, 4):
        b = make_batch(i)
        await rt._maybe_enrich_batch_vision(b, ch_state, now + timedelta(seconds=i))
        assert b.events[0].raw_meta.get("vision_desc") == "一只橘猫在打哈欠"
    assert len(calls) == 3

    # 4th non-hot group image within 60s -> throttled (no vision call)
    b4 = make_batch(4)
    await rt._maybe_enrich_batch_vision(b4, ch_state, now + timedelta(seconds=10))
    assert "vision_desc" not in b4.events[0].raw_meta
    assert len(calls) == 3

    # Direct @ mention in same group -> exempt from throttle
    b_at = make_batch(5, direct=True)
    await rt._maybe_enrich_batch_vision(b_at, ch_state, now + timedelta(seconds=12))
    assert b_at.events[0].raw_meta.get("vision_desc") == "一只橘猫在打哈欠"
    assert len(calls) == 4

    # DM image -> exempt from throttle
    dm_state = ChannelState(channel_id="dm:01", last_updated_at=now)
    b_dm = make_batch(6, channel_type="dm", direct=True)
    await rt._maybe_enrich_batch_vision(b_dm, dm_state, now + timedelta(seconds=15))
    assert b_dm.events[0].raw_meta.get("vision_desc") == "一只橘猫在打哈欠"
    assert len(calls) == 5
