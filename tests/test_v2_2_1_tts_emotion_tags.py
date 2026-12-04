"""EchoSea v2.2.1 regression tests: TTS emotion/style tags -> V3 additions.context_texts & multi-segment delivery."""
from __future__ import annotations

import base64
import json

import pytest

from app.core.prompt_builder import build_prompt_messages
from app.core.tts_service import (
    DoubaoTTSService,
    build_v3_context_text,
    clean_text_for_tts,
    estimate_mp3_duration_seconds,
    parse_tts_emotion_segments,
    resolve_style_speed,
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
    assert "情绪标签" in dynamic_sys


@pytest.mark.asyncio
async def test_v221_multi_emotion_segments_preserve_per_segment_context_and_clean_fallback(db_session):
    captured: list[tuple[str, dict, float]] = []

    async def fake_synth(cleaned_text: str, voice_cfg: dict, speed: float):
        captured.append((cleaned_text, dict(voice_cfg), speed))
        return b"FAKE_MP3_" + cleaned_text.encode("utf-8"), 3.6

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
    # Whole-first synthesis: short multi-tag passage stays ONE cohesive audio segment
    assert res["segment_count"] == 1
    assert res["style_tags"] == ["装委屈", "俏皮"]
    assert len(captured) == 1
    assert captured[0][0] == "行吧行吧，下回可不许这样了"
    assert "装委屈" in captured[0][1]["context_text"]
    assert "俏皮" in captured[0][1]["context_text"]

    # Verify DB TTSDelivery records the fused tag cleanly without raw brackets
    row0 = await db_session.get(TTSDelivery, res["segments"][0]["delivery_id"])
    assert row0 is not None
    assert "装委屈" in row0.emotion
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

        async def aclose(self):
            return None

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

        async def aclose(self):
            return None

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


@pytest.mark.asyncio
async def test_v222_over_limit_splits_minimally_with_continuity_and_speed_fix(db_session, monkeypatch):
    # 1. Gentle/slow tags must NOT inherit happy 1.08x speed
    assert resolve_style_speed("轻柔", emotion="happy") < 1.0
    assert resolve_style_speed("放缓", emotion="happy") < 1.0
    assert resolve_style_speed("豪迈激昂", emotion="relaxed") >= 1.0

    # 2. Long rich bracket tag (<=48 chars) is parsed and stripped completely
    long_tag_text = "[开头轻柔娓娓道来，中段放缓带笑意，尾句温柔坚定]今晚月色真美。"
    assert clean_text_for_tts(long_tag_text) == "今晚月色真美。"
    assert parse_tts_emotion_segments(long_tag_text)[0][0] == "开头轻柔娓娓道来，中段放缓带笑意，尾句温柔坚定"

    # 3. read_quote neutral still gets expressive reading context
    assert "抑扬顿挫" in build_v3_context_text([], emotion="neutral", intent="read_quote")

    # 4. Over-limit multi-tag passage splits ONLY to fit max_duration_seconds and adds continuity on chunk 2
    captured: list[tuple[str, dict, float]] = []

    async def fake_synth(cleaned_text: str, voice_cfg: dict, speed: float):
        captured.append((cleaned_text, dict(voice_cfg), speed))
        return b"MP3", 12.0

    tts = DoubaoTTSService(master_key="k" * 32, max_duration_seconds=15.0, max_segments=3, synthesizer=fake_synth)
    long_passage = (
        "[轻柔]第一句比较长，用来测试整段超出单条语音时长上限时的自动切分效果。"
        "[放缓]第二句接着说，应该会被自然合并到同一段或者顺延到下一段继续。"
        "[温柔]第三句收尾，确保整体情绪连贯不生硬。"
    )
    res = await tts.synthesize_segments_and_record(
        session=db_session,
        scene="group",
        target_id=486135657,
        text=long_passage,
        intent="answer_voice",
        emotion="happy",
        request_id="req_v222_split",
    )
    assert res["ok"] is True
    assert res["segment_count"] == 2
    assert len(captured) == 2
    assert "紧接上一段" in captured[1][1]["context_text"]

    # 5. V3 speech_rate multiplies extra_config.speed_ratio with emotion speed unless lock_speed_ratio=True
    master_key = "test-master-key-32-bytes-minimum!!"
    provider = ModelProvider(
        slot="tts",
        role="primary",
        name="volcengine/daidai-2",
        protocol="doubao_tts",
        base_url="https://openspeech.bytedance.com/api/v3/tts/unidirectional",
        model_name="S_vJW5YO3l2",
        api_key_enc=encrypt_secret("secret-key", master_key),
        extra_config={"cluster": "seed-icl-2.0", "speed_ratio": 1.0},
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

        async def aclose(self):
            return None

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

        async def aclose(self):
            return None

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", DummyClient)
    await DoubaoTTSService._call_doubao_api(
        provider=provider,
        api_key="secret-key",
        cleaned_text="测试语速倍率",
        emotion="sad",
        speed=0.90,
        context_text="轻声慢语",
    )
    assert sent_payloads[0]["req_params"]["audio_params"]["speech_rate"] == -10

    # 6. Pure-Python MP3 duration measurement
    assert estimate_mp3_duration_seconds(b"not-an-mp3") is None
    # MPEG1 Layer III, 128kbps (idx=9), 44100Hz (idx=0), no padding -> 417 bytes/frame (~0.02612s)
    frame_hdr = bytes([0xFF, 0xFB, 0x90, 0x00])
    fake_mp3 = (frame_hdr + b"\x00" * (417 - 4)) * 38
    dur = estimate_mp3_duration_seconds(fake_mp3)
    assert dur is not None and 0.95 <= dur <= 1.05

    # 7. Mixed slow+fast over-limit text must not hit exceeded_max_duration
    mixed_res = await tts.synthesize_segments_and_record(
        session=db_session,
        scene="group",
        target_id=486135657,
        text="[放缓]第一句慢慢说，内容稍微长一点点用来测试混合语速下的分段上限校验。[开心]第二句欢快地接上，确保总长度超过十五秒后会拆成两段且不会误触发时长拦截。",
        intent="answer_voice",
        emotion="happy",
        request_id="req_v222_mixed",
    )
    assert mixed_res["ok"] is True
    assert mixed_res["segment_count"] >= 2


@pytest.mark.asyncio
async def test_doubao_tts_3_0_headers_and_discover_models(db_session, monkeypatch):
    from app.core.alert_service import AlertService
    from app.core.model_hub import ModelHubService
    from app.core.tts_service import build_doubao_tts3_url, resolve_doubao_v3_resource_id

    assert resolve_doubao_v3_resource_id("zh_female_vv_uranus_bigtts", {}) == "seed-tts-3.0"
    assert resolve_doubao_v3_resource_id("S_clone_1", {}) == "seed-icl-2.0"
    assert resolve_doubao_v3_resource_id("zh_female_vv_uranus_bigtts", {"resource_id": "seed-tts-2.0"}) == "seed-tts-2.0"

    assert (
        build_doubao_tts3_url("https://voice.cn-beijing.volces.com/api/v3/text-to-speech", "multi_female_tuanzi_v3_uranus_bigtts")
        == "https://voice.cn-beijing.volces.com/api/v3/text-to-speech/multi_female_tuanzi_v3_uranus_bigtts/streaming"
    )
    assert (
        build_doubao_tts3_url("https://voice.cn-beijing.volces.com/api/v3/text-to-speech/{voice_id}/streaming", "v3_voice")
        == "https://voice.cn-beijing.volces.com/api/v3/text-to-speech/v3_voice/streaming"
    )

    master_key = "test-master-key-32-bytes-minimum!!"
    provider = ModelProvider(
        slot="tts",
        role="primary",
        name="volcengine/tts-3.0",
        protocol="doubao_tts",
        base_url="https://voice.cn-beijing.volces.com/api/v3/text-to-speech",
        model_name="multi_female_tuanzi_v3_uranus_bigtts",
        api_key_enc=encrypt_secret("secret-key", master_key),
        extra_config={"model_id": "doubao-seed-tts-3.0", "resource_id": "doubao-seed-tts-3.0", "pitch": 1},
        is_enabled=True,
    )

    captured_urls: list[str] = []
    captured_headers: list[dict] = []
    captured_payloads: list[dict] = []
    emit_error_mode = [False]

    class DummyStreamResp:
        def raise_for_status(self):
            return None

        async def aiter_lines(self):
            if emit_error_mode[0]:
                yield json.dumps({"event": "error", "error": {"message": "Unsupported language_code"}})
                return
            yield json.dumps({"event": "audio", "audio": base64.b64encode(b"MP3").decode("ascii")})
            yield json.dumps({"audio": base64.b64encode(b"V3").decode("ascii")})

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def aclose(self):
            return None

    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        def stream(self, method, url, headers=None, json=None):
            captured_urls.append(url)
            captured_headers.append(headers or {})
            captured_payloads.append(json or {})
            return DummyStreamResp()

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def aclose(self):
            return None

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", DummyClient)
    audio_bytes, _ = await DoubaoTTSService._call_doubao_api(
        provider=provider,
        api_key="secret-key",
        cleaned_text="豆包语音合成3.0上线啦",
        emotion="happy",
        speed=1.05,
        context_text="轻快开心",
    )
    assert audio_bytes == b"MP3V3"
    assert (
        captured_urls[0]
        == "https://voice.cn-beijing.volces.com/api/v3/text-to-speech/multi_female_tuanzi_v3_uranus_bigtts/streaming"
    )
    assert captured_headers[0]["X-Api-Key"] == "secret-key"
    assert "X-Request-Id" in captured_headers[0]
    assert "X-Api-Resource-Id" not in captured_headers[0]

    body = captured_payloads[0]
    assert body["model_id"] == "doubao-seed-tts-3.0"
    assert "language_code" not in body
    assert body["output_format"]["bit_rate"] == 160000
    assert body["voice_settings"]["instructions"] == ["轻快开心"]
    assert body["voice_settings"]["pitch"] == 1

    # Verify HTTP 200 JSONL error event raises RuntimeError
    emit_error_mode[0] = True
    with pytest.raises(RuntimeError, match="Doubao TTS 3.0 error"):
        await DoubaoTTSService._call_doubao_api(
            provider=provider,
            api_key="secret-key",
            cleaned_text="test error",
            emotion="neutral",
            speed=1.0,
        )

    hub = ModelHubService(master_key=master_key, alert_service=AlertService(master_key=master_key))
    tts_res = await hub.discover_models(
        db_session,
        slot="tts",
        protocol="doubao_tts",
        base_url="https://voice.cn-beijing.volces.com/api/v3/text-to-speech",
    )
    assert tts_res["ok"] is True
    assert tts_res["source"] == "preset"
    assert any(m["id"] == "multi_female_tuanzi_v3_uranus_bigtts" for m in tts_res["models"])

    # OpenAI-compatible /models discovery using DB-stored encrypted key when api_key is omitted
    llm_provider = ModelProvider(
        slot="main_brain",
        role="primary",
        name="TestLLM",
        protocol="openai_compatible",
        base_url="https://api.example.com/v1",
        model_name="gpt-4o-mini",
        api_key_enc=encrypt_secret("db-secret-token", master_key),
        is_enabled=True,
    )
    db_session.add(llm_provider)
    await db_session.flush()

    seen_auth: list[str] = []

    class DummyGetResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"id": "deepseek-chat", "owned_by": "deepseek"}, {"id": "gpt-4o-mini", "owned_by": "openai"}]}

    async def fake_get(url, headers=None, timeout=None):
        seen_auth.append((headers or {}).get("Authorization", ""))
        return DummyGetResp()

    monkeypatch.setattr(hub._http_client, "get", fake_get, raising=False)
    llm_res = await hub.discover_models(
        db_session,
        slot="main_brain",
        protocol="openai_compatible",
        base_url="https://api.example.com/v1",
        api_key="",
        provider_id=llm_provider.id,
    )
    assert llm_res["ok"] is True
    assert llm_res["source"] == "remote"
    assert seen_auth == ["Bearer db-secret-token"]
    assert [m["id"] for m in llm_res["models"]] == ["deepseek-chat", "gpt-4o-mini"]
    await hub.aclose()
