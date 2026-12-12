"""End-to-end tests for the 10-case Gaokao replay suite, interactive helpers, and live router config."""

from datetime import datetime, timedelta, timezone

import pytest

from echosea.cli.interactive import parse_duration, resolve_speaker_choice
from echosea.cli.mock_brain import MockBrainRouter
from echosea.cli.replay import run_suite
from echosea.cli.scenarios import seed_identities
from echosea.infra.router import OpenAICompatRouter
from echosea.ports.llm import BrainChannel


@pytest.mark.asyncio
async def test_gaokao_replay_suite_passes_all_10_scenarios() -> None:
    outcomes = await run_suite(MockBrainRouter())
    assert len(outcomes) == 14
    failed = [f"{o.scenario_id}: {o.detail}" for o in outcomes if not o.passed]
    assert not failed, f"Failed Gaokao scenarios: {failed}"


def test_openai_compat_router_loads_models_yaml() -> None:
    router = OpenAICompatRouter()
    sub_cfg = router.channel_config(BrainChannel.SUBCONSCIOUS)
    main_cfg = router.channel_config(BrainChannel.MAIN)
    dream_cfg = router.channel_config(BrainChannel.DREAM)

    assert sub_cfg["provider"] == "openai_compat"
    assert bool(main_cfg["model"])
    assert bool(dream_cfg["model"])


def test_interactive_duration_and_speaker_helpers() -> None:
    assert parse_duration("35m") == timedelta(minutes=35)
    assert parse_duration("6h") == timedelta(hours=6)
    assert parse_duration("90s") == timedelta(seconds=90)
    assert parse_duration("15") == timedelta(minutes=15)

    profiles = seed_identities(datetime(2026, 12, 12, 21, 0, tzinfo=timezone(timedelta(hours=8))))
    assert resolve_speaker_choice("01", profiles) == ("uid_01", "01")
    assert resolve_speaker_choice("阿哲", profiles) == ("uid_azhe", "阿哲")
    assert resolve_speaker_choice("豆子", profiles) == ("uid_landou", "蓝豆")
