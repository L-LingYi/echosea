"""EchoSea v2.2.1 regression tests: TTS emotion/style tags -> V3 additions.context_texts & multi-segment delivery."""
from __future__ import annotations

import base64
import json

import pytest

from app.core.prompt_builder import build_prompt_messages
from app.core.tts_service import (
    DoubaoTTSService,
    parse_tts_emotion_segments,
    resolve_v1_emotion,
    resolve_v3_context_text,
    strip_tts_emotion_tags,
)
from app.models.db import ModelProvider, PersonaVersion, TTSDelivery
from app.models.schemas import GatekeeperDecision, MessageEnvelope
from app.security import encrypt_secret


def test_v221_parse_and_strip_emotion_tags():
    segs = parse_tts_emotion_segments("[装委屈]行吧行吧，[俏皮]下回可不许这样了")
    assert segs == [("装委屈", "行吧行吧，"), ("俏皮", "下回可不许这样了")]

    # Sticker tags are NOT treated as emotion tags
    segs_sticker = parse_tts_emotion_segments("[sticker:laugh] 笑死我了")
    assert segs_sticker == [(None, "[sticker:laugh] 笑死我了")]

    assert strip_tts_emotion_tags("[轻快偷笑]真的假的，[俏皮]今天太阳打西边出来了") == "真的假的，今天太阳打西边出来了"
    assert resolve_v1_emotion("轻快偷笑") == "happy"
    assert resolve_v1_emotion("装委屈") == "sad"
    assert resolve_v1_emotion("有点气鼓鼓") == "angry"
    assert "轻快偷笑" in resolve_v3_context_text("轻快偷笑")
    assert resolve_v3_context_text(None, emotion="neutral") == ""
    assert resolve_v3_context_text(None, emotion="happy") != ""


def test_v221_prompt_builder_voice_protocol_includes_emotion_tag_guidance():
    persona = PersonaVersion(
        version_tag="v2.2.1",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是小呆呆。",
        few_shot_examples=[],
        banned_phrases=[],
    )
    env = MessageEnvelope(
        message_id="m_voice_1",
        scene="private",
        sender_qq=2445955246,
        sender_nickname="灵丶弈",
        raw_text="用语音夸我两句",
        self_qq=2164459727,
    )
    dec = GatekeeperDecision(action="direct_pass", target="bot", score=1.0, reason="dm")
    mem = {
        "l4_acquaintance": {"relationship_level": 50},
        "l5_self_state": {"energy_level": 80, "mood": "relaxed", "current_activity": ""},
        "l1_working": [],
        "l1_group_to_dm_bridge": [],
        "l2_ambient_summaries": [],
        "l3_episodes": [],
    }
    msgs = build_prompt_messages(persona=persona, memory_ctx=mem, envelope=env, decision=dec)
    dynamic_sys = msgs[-2]["content"]
    assert "<tts>" in dynamic_sys
    assert "语气标签" in dynamic_sys


@pytest.mark.asyncio
async def test_v221_multi_emotion_segments_preserve_per_segment_context_and_clean_fallback(db_session):
    captured: list[tuple[str, dict, float]] = []

    async def fake_synth(cleaned_text: str, voice_cfg: dict, speed: float):
        captured.append((cleaned_text, dict(voice_cfg), speed))
        return b"FAKE_MP3_" + cleaned_text.encode("utf-8"), 1.8

    tts = DoubaoTTSService(master_key="k" * 32, synthesizer=fake_synth, max_segments=3)
    res = await tts.synthesize_segments_and_record(
        session=db_session,
        scene="group",
        target_id=486135657,
        text="[装委屈]行吧行吧，[俏皮]下回可不许这样了",
        intent="answer_voice",
        emotion="relaxed",
        request_id="req_v221_1",
    )
    assert res["ok"] is True
    assert res["segment_count"] == 2
    assert len(captured) == 2
    assert captured[0][0] == "行吧行吧，"
    assert captured[0][1]["style_tag"] == "装委屈"
    assert captured[0][1]["emotion"] == "sad"
    assert "装委屈" in captured[0][1]["context_text"]
    assert captured[1][0] == "下回可不许这样了"
    assert captured[1][1]["style_tag"] == "俏皮"
    assert captured[1][1]["emotion"] == "happy"
    assert "俏皮" in captured[1][1]["context_text"]

    # Verify DB TTSDelivery records the parsed tag cleanly
    row0 = await db_session.get(TTSDelivery, res["segments"][0]["delivery_id"])
    assert row0 is not None
    assert row0.emotion == "装委屈"
    assert "[" not in row0.cleaned_text

    # Fallback text must strip raw [tags]
    async def failing_synth(cleaned_text: str, voice_cfg: dict, speed: float):
        raise RuntimeError("boom")

    tts_fail = DoubaoTTSService(master_key="k" * 32, synthesizer=failing_synth)
    fail_res = await tts_fail.synthesize_segments_and_record(
        session=db_session,
        scene="private",
        target_id=2445955246,
        text="[轻快偷笑]今天状态不错",
        intent="answer_voice",
        emotion="relaxed",
        request_id="req_v221_fail",
    )
    assert fail_res["ok"] is False
    assert fail_res["fallback_text"] == "今天状态不错"


@pytest.mark.asyncio
async def test_v221_doubao_v3_payload_serializes_additions_context_texts_and_model_type(monkeypatch):
    master_key = "test-master-key-32-bytes-minimum!!"
    provider = ModelProvider(
        slot="tts",
        role="primary",
        name="volcengine/daidai-2",
        protocol="doubao_tts",
        base_url="https://openspeech.bytedance.com/api/v3/tts/unidirectional",
        model_name="S_vJW5YO3l2",
        api_key_enc=encrypt_secret("secret-key", master_key),
        extra_config={"cluster": "seed-icl-2.0"},
        is_enabled=True,
    )

    sent_payloads: list[dict] = []

    class DummyStreamResp:
        def raise_for_status(self):
            return None

        async def aiter_lines(self):
            yield json.dumps({"code": 0, "data": base64.b64encode(b"MP3CHUNK").decode("ascii")})
            yield json.dumps({"code": 20000000})

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        def stream(self, method, url, headers=None, json=None):
            sent_payloads.append(json)
            return DummyStreamResp()

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", DummyClient)
    audio_bytes, _ = await DoubaoTTSService._call_doubao_api(
        provider=provider,
        api_key="secret-key",
        cleaned_text="真的假的，你今天怎么突然这么会说话",
        emotion="happy",
        speed=1.08,
        context_text="用「轻快偷笑」的语气自然说出来",
    )
    assert audio_bytes == b"MP3CHUNK"
    assert len(sent_payloads) == 1
    req_params = sent_payloads[0]["req_params"]
    assert isinstance(req_params["additions"], str)
    additions = json.loads(req_params["additions"])
    assert additions["model_type"] == 4
    assert additions["context_texts"] == ["用「轻快偷笑」的语气自然说出来"]
    assert "[" not in req_params["text"]
