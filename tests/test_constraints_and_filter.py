"""Tests for elastic state vibe, protocol-safety post_filter, and hardened JSON parsing."""

from datetime import datetime, timedelta, timezone

from echosea.cognition.speaker import _parse_speaker_json
from echosea.domain.constraints import StateVibe, compile_constraints
from echosea.domain.post_filter import enforce_bubble_constraints
from echosea.domain.state import ChannelState, GlobalState

TZ_CN = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 12, 22, 0, tzinfo=TZ_CN)


def test_tired_state_preserves_json_headroom_without_rigid_word_muzzle() -> None:
    g_state = GlobalState(energy=18.0, last_updated_at=NOW)
    c_state = ChannelState(channel_id="g1", social_battery=50.0, last_updated_at=NOW)

    c = compile_constraints(g_state, c_state, is_direct_to_bot=False)
    assert c.vibe == StateVibe.TIRED
    assert c.max_json_tokens >= 240
    assert c.safety_max_chars >= 200  # Protocol anti-flood cap, not 18-char muzzle


def test_post_filter_blocks_raw_json_leaks_and_preserves_natural_speech() -> None:
    g_state = GlobalState(energy=20.0, last_updated_at=NOW)
    c_state = ChannelState(channel_id="g1", social_battery=40.0, last_updated_at=NOW)
    constraints = compile_constraints(g_state, c_state, is_direct_to_bot=False)

    raw = [
        '["未解析的原始JSON数组"]',
        '{"bubbles": ["raw"]}',
        "   ",
        "困死了不想动，但你要是真有急事我可以听两句",
        "你认真的？",
    ]
    report = enforce_bubble_constraints(raw, constraints)
    assert report.blocked_json_leaks == 2
    assert report.bubbles == [
        "困死了不想动，但你要是真有急事我可以听两句",
        "你认真的？",
    ]


def test_parse_speaker_json_recovers_multiline_arrays() -> None:
    malformed = '["豆子敲木鱼？"]\n["这货不是通宵打游戏的吗，啥时候开始攒功德了"]'
    bubbles, memes = _parse_speaker_json(malformed, None)
    assert bubbles == ["豆子敲木鱼？", "这货不是通宵打游戏的吗，啥时候开始攒功德了"]
    assert memes == []
