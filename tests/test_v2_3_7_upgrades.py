"""Regression tests for v2.3.6 / v2.3.7 upgrades:
- Pure-Python MP3 silence-point lossless splitter (`tts_audio.py`)
- Punctuation-only TTS guard & broadened voice intents
- Chinese bubble splitting without spaces
- Roast/comment mode, substantive dating-talk mode, and group push-pull tone hint
- Gatekeeper calibrated thresholds & expression_bank seed cleanliness
"""
from __future__ import annotations

from app.core.expression_service import DEFAULT_SEED_EXPRESSIONS
from app.core.gatekeeper import GatekeeperService
from app.core.proactive_service import PROMISE_EVENT_RE
from app.core.profile_schema import format_relationship_tone_hint
from app.core.prompt_builder import (
    is_roast_comment_request,
    is_substantive_topic_request,
    split_natural_bubbles,
)
from app.core.tts_audio import estimate_mp3_duration_seconds, split_mp3_audio_by_silence
from app.core.tts_service import clean_text_for_tts, detect_voice_intent


def test_mp3_silence_splitter_cuts_at_quiet_pause():
    hdr = bytes([0xFF, 0xFB, 0x90, 0x00])  # MPEG1 Layer3 128kbps 44.1kHz (417B, ~26.12ms/frame)
    speech = bytes((i * 37 + 13) % 251 + 1 for i in range(413))
    silence = bytes(413)
    mp3 = b"".join(hdr + (silence if 1195 <= idx <= 1205 else speech) for idx in range(2500))

    total = estimate_mp3_duration_seconds(mp3)
    assert total is not None and total > 60.0
    chunks = split_mp3_audio_by_silence(mp3, max_chunk_seconds=48.0)
    assert chunks is not None and len(chunks) == 2
    d0 = estimate_mp3_duration_seconds(chunks[0][0])
    d1 = estimate_mp3_duration_seconds(chunks[1][0])
    assert d0 is not None and d1 is not None
    assert 30.5 <= d0 <= 32.5
    assert d0 <= 48.0 and d1 <= 48.0


def test_tts_punctuation_guard_and_voice_intents():
    assert clean_text_for_tts("[轻笑]……") == ""
    assert clean_text_for_tts("[轻笑]念就念") == "念就念"
    assert detect_voice_intent("用英语背诵将进酒") == "answer_voice"
    assert detect_voice_intent("用语言自我介绍") == "answer_voice"
    assert detect_voice_intent("用语言读", has_reply_quote=True) == "read_quote"


def test_chinese_bubble_splitting_without_spaces():
    text = "别光顾着讲道理，有时候人就是想听你哄一句嘛。真要谈的话记得留点偏心，换我就得先顺毛再讲理，你学会没？"
    bubbles = split_natural_bubbles(text)
    assert len(bubbles) == 2


def test_roast_and_dating_modes_and_tone_hint():
    assert is_roast_comment_request("锐评一下蓝豆")
    assert is_roast_comment_request("锐评一下他")
    assert is_substantive_topic_request("那谈恋爱要注意什么")
    hint = format_relationship_tone_hint("close_pal", "group")
    assert "反撩" in hint


def test_gatekeeper_calibrated_thresholds_and_clean_seeds():
    gk = GatekeeperService(store=None)  # type: ignore[arg-type]
    assert gk.soft_entry_threshold == 0.66
    assert gk.group_topic_warmth_floor == 0.55
    assert gk.group_topic_warmth_seconds == 300.0
    assert gk.compute_group_warmth_threshold(31.0) <= 0.60
    assert gk.compute_group_warmth_threshold(160.0) <= 0.65
    assert PROMISE_EVENT_RE.search("最近想玩这个游戏") is not None
    for item in DEFAULT_SEED_EXPRESSIONS:
        for bad in ("呀", "嘛", "咯", "好家伙", "笑死"):
            assert bad not in item["style_reply"], f"Seed contains {bad}: {item}"
