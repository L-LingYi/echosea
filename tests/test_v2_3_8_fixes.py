from __future__ import annotations

import pytest

from app.config import Settings
from app.core.gatekeeper import GatekeeperService
from app.core.tts_service import clean_text_for_tts


def test_settings_gatekeeper_defaults_match_startup_wiring(monkeypatch):
    for key in (
        "SOFT_ENTRY_THRESHOLD",
        "GROUP_TOPIC_WARMTH_SECONDS",
        "GROUP_TOPIC_WARMTH_FLOOR",
    ):
        monkeypatch.delenv(key, raising=False)

    settings = Settings(_env_file=None)
    assert settings.soft_entry_threshold == pytest.approx(0.66)
    assert settings.group_topic_warmth_seconds == pytest.approx(300.0)
    assert settings.group_topic_warmth_floor == pytest.approx(0.55)

    gk = GatekeeperService(
        store=None,  # type: ignore[arg-type]
        soft_entry_threshold=settings.soft_entry_threshold,
        max_consecutive_turns=settings.max_consecutive_group_turns,
        attention_hot_seconds=settings.attention_hot_seconds,
        attention_decay_seconds=settings.attention_decay_seconds,
        max_attention_turns=settings.max_attention_group_turns,
        group_topic_warmth_seconds=settings.group_topic_warmth_seconds,
        group_topic_warmth_floor=settings.group_topic_warmth_floor,
    )
    assert gk.soft_entry_threshold == pytest.approx(0.66)
    assert gk.group_topic_warmth_seconds == pytest.approx(300.0)
    assert gk.group_topic_warmth_floor == pytest.approx(0.55)
    assert gk.compute_group_warmth_threshold(30.0) <= 0.60


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("[轻快]ありがとう", "ありがとう"),
        ("[开心]おはよう！", "おはよう！"),
        ("[温柔]かわいい", "かわいい"),
        ("[平淡]コーヒー", "コーヒー"),
        ("[偷笑]안녕", "안녕"),
        ("[轻笑]念就念", "念就念"),
        ("[轻笑]……", ""),
        ("！？~～ ——", ""),
        ("😀✨", ""),
        ("   ...   ", ""),
    ],
)
def test_tts_clean_text_preserves_multilingual_kana_and_blocks_punctuation(raw: str, expected: str):
    assert clean_text_for_tts(raw) == expected
