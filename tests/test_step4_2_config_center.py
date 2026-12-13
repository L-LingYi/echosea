"""Step 4.2 tests: Config Center GET/PATCH /api/config, atomic YAML persistence, hot-reload, and secret isolation."""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from echosea.app.console_api import create_console_app
from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.cognition.world_sense import WorldSenseEngine
from echosea.domain.events import UnifiedEvent
from echosea.infra.memory_store import InMemoryStorage
from echosea.infra.router import OpenAICompatRouter
from echosea.infra.web_client import LiveWebSense
from echosea.ports.gateway import OutgoingBubble, PlatformCapabilities
from echosea.ports.llm import BrainChannel
from echosea.ports.media import TTSResult

REPO_ROOT = Path(__file__).resolve().parents[1]
TZ_CN = timezone(timedelta(hours=8))


class _FixedClock:
    def __init__(self, dt: datetime) -> None:
        self._dt = dt

    def now(self) -> datetime:
        return self._dt


class _DummyGateway:
    def __init__(self) -> None:
        self.capabilities = PlatformCapabilities()
        self.ws_connected = True
        self.shadow_mode = False

    async def send_bubble(self, bubble: OutgoingBubble) -> str:
        return "msg-1"

    async def send_reaction(self, channel_id: str, message_id: str, emoji: str) -> None:
        return None

    async def send_poke(self, channel_id: str, target_user_id: str) -> None:
        return None

    async def send_sticker(self, channel_id: str, local_path: str) -> str:
        return "stk-1"

    async def send_voice(self, channel_id: str, audio_bytes: bytes, audio_format: str = "mp3") -> str:
        return "voc-1"

    async def recall_message(self, message_id: str) -> None:
        return None

    async def handle_friend_request(self, flag: str, approve: bool, remark: str = "") -> None:
        return None

    async def get_recent_messages(self, channel_id: str, limit: int = 10) -> list[UnifiedEvent]:
        return []


class _DummyTTS:
    def __init__(self, voice_mode: str = "accent_only") -> None:
        self.voice_mode = voice_mode
        self.total_chars = 0

    async def synthesize(self, text: str) -> TTSResult:
        return TTSResult(audio_bytes=b"", char_count=0, segments=0)


def _build_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[EchoSeaRuntime, OpenAICompatRouter, _DummyTTS, LiveWebSense, Path]:
    models_copy = tmp_path / "models.yaml"
    shutil.copy2(REPO_ROOT / "config" / "models.yaml", models_copy)

    # Inject fake secrets into env to verify they are NEVER leaked by /api/config
    monkeypatch.setenv("ECHOSEA_OPENAI_API_KEY", "oc_sk_SUPER_SECRET_KEY_12345")
    monkeypatch.setenv("ECHOSEA_UI_TOKEN", "ui_secret_token_999")
    monkeypatch.setenv("ECHOSEA_V3_PG_DSN", "postgresql://user:super_secret_pw@pg:5432/echosea_v3")

    clock = _FixedClock(datetime(2026, 12, 13, 14, 0, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    gateway = _DummyGateway()
    router = OpenAICompatRouter(models_copy)
    prompts = PromptLoader(REPO_ROOT / "config" / "prompts")
    web = LiveWebSense(feed_urls={"env_feed": "https://example.com/env.xml"})
    world_sense = WorldSenseEngine(web=web, router=router, storage=storage, clock=clock, prompts=prompts)
    buffer = SensoryBuffer()
    subconscious = SubconsciousStream(
        router=router,
        storage=storage,
        clock=clock,
        prompts=prompts,
        world_sense=world_sense,
    )
    speaker = SpeakerEngine(
        router=router,
        gateway=gateway,
        storage=storage,
        sensory_buffer=buffer,
        clock=clock,
        prompts=prompts,
    )
    feedback = FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts)
    tts = _DummyTTS(voice_mode="accent_only")

    runtime = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gateway,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buffer,
        subconscious=subconscious,
        speaker=speaker,
        feedback_observer=feedback,
        world_sense=world_sense,
        tts=tts,
        router=router,
        models_yaml_path=models_copy,
        surf_feeds={"env_feed": "https://example.com/env.xml"},
    )
    return runtime, router, tts, web, models_copy


@pytest.mark.asyncio
async def test_config_endpoints_require_auth_and_never_leak_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _router, _tts, _web, _models_copy = _build_env(tmp_path, monkeypatch)
    app = create_console_app(runtime, ui_token="ui_secret_token_999")
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Unauthenticated rejected
        r_unauth = await client.get("/api/config")
        assert r_unauth.status_code == 401

        r_wrong = await client.patch(
            "/api/config",
            headers={"Authorization": "Bearer wrong-token"},
            json={"persona": {"name": "测试"}},
        )
        assert r_wrong.status_code == 401

        # Authenticated GET succeeds
        r_ok = await client.get(
            "/api/config",
            headers={"Authorization": "Bearer ui_secret_token_999"},
        )
        assert r_ok.status_code == 200
        raw_text = r_ok.text
        data = r_ok.json()

        # Structure checks
        assert set(data.keys()) == {
            "persona",
            "providers",
            "channels",
            "behavior",
            "search_status",
            "model_presets",
            "provider_presets",
            "surf_feed_presets",
        }
        assert data["persona"]["name"] == "小呆呆"
        assert data["channels"]["subconscious"]["reasoning_effort"] == "none"
        assert data["channels"]["main"]["reasoning_effort"] == ""
        assert "kimi-k3.1-pro" in data["model_presets"]
        assert len(data["surf_feed_presets"]) >= 10
        assert any(f["name"] == "微博热搜" for f in data["behavior"]["surf_feeds"])
        assert any(f["name"] == "B站综合热门" for f in data["behavior"]["surf_feeds"])

        # Strict secret isolation
        assert "oc_sk_SUPER_SECRET_KEY_12345" not in raw_text
        assert "super_secret_pw" not in raw_text
        assert "ui_secret_token_999" not in raw_text
        assert isinstance(data["providers"], list) and len(data["providers"]) >= 1
        assert data["providers"][0]["api_key_env"] == "ECHOSEA_OPENAI_API_KEY"
        assert data["providers"][0]["key_configured"] is True
        assert "storage" not in data


@pytest.mark.asyncio
async def test_patch_config_validation_rejects_bad_values_with_chinese_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _router, _tts, _web, _models_copy = _build_env(tmp_path, monkeypatch)
    app = create_console_app(runtime, ui_token="test-tok")
    headers = {"Authorization": "Bearer test-tok"}
    transport = httpx.ASGITransport(app=app)

    bad_payloads: list[tuple[dict[str, Any], str]] = [
        ({"persona": {"name": "   ", "self_aliases": [], "anchors": []}}, "不能为空"),
        (
            {
                "channels": {
                    "main": {
                        "model": "kimi-k3.1-pro",
                        "fallback_model": "minimax-m3",
                        "temperature": 2.0,
                        "max_tokens": 2048,
                        "reasoning_effort": "",
                    }
                }
            },
            "0.0 ~ 1.5",
        ),
        (
            {
                "channels": {
                    "main": {
                        "model": "kimi-k3.1-pro",
                        "fallback_model": "",
                        "temperature": 0.8,
                        "max_tokens": 128,
                        "reasoning_effort": "",
                    }
                }
            },
            "256 ~ 4096",
        ),
        (
            {
                "channels": {
                    "subconscious": {
                        "model": "deepseek-v4.1-flash",
                        "fallback_model": "",
                        "temperature": 0.6,
                        "max_tokens": 2048,
                        "reasoning_effort": "ultra",
                    }
                }
            },
            "reasoning_effort",
        ),
        (
            {
                "behavior": {
                    "voice_mode": "always",
                    "proactive_bubble_enabled": False,
                    "proactive_min_energy": 65,
                    "proactive_min_battery": 60,
                    "proactive_min_idle_minutes": 45,
                    "proactive_cold_cooldown_hours": 12,
                    "surf_feeds": [],
                }
            },
            "voice_mode",
        ),
        (
            {
                "behavior": {
                    "voice_mode": "off",
                    "proactive_bubble_enabled": False,
                    "proactive_min_energy": 65,
                    "proactive_min_battery": 60,
                    "proactive_min_idle_minutes": 45,
                    "proactive_cold_cooldown_hours": 12,
                    "surf_feeds": [{"name": "bad", "url": "ftp://evil.local/rss"}],
                }
            },
            "http://",
        ),
        ({"storage": {"pg_database": "hack"}}, "不允许修改"),
        (
            {"persona": {"name": "呆呆", "self_aliases": [], "anchors": [f"a{i}" for i in range(7)]}},
            "最多 6 条",
        ),
    ]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for payload, expected_substr in bad_payloads:
            resp = await client.patch("/api/config", headers=headers, json=payload)
            assert resp.status_code == 422, f"Expected 422 for {payload}, got {resp.status_code}"
            body = resp.json()
            assert body["error"] == "invalid_config"
            assert expected_substr in body["detail"], f"Expected '{expected_substr}' in '{body['detail']}'"


@pytest.mark.asyncio
async def test_patch_config_atomic_write_backup_and_hot_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, router, tts, web, models_copy = _build_env(tmp_path, monkeypatch)
    app = create_console_app(runtime, ui_token="test-tok")
    headers = {"Authorization": "Bearer test-tok"}
    transport = httpx.ASGITransport(app=app)

    patch_payload = {
        "persona": {
            "name": "呆呆酱",
            "self_aliases": ["呆呆酱", "小呆", "呆子"],
            "anchors": ["爱吃宵夜的夜猫子", "吐槽犀利但心软"],
        },
        "channels": {
            "subconscious": {
                "model": "glm-5.3-flash",
                "fallback_model": "deepseek-v4.1-flash",
                "temperature": 0.55,
                "max_tokens": 1024,
                "reasoning_effort": "",  # Must cleanly remove reasoning_effort / extra_body
            },
            "main": {
                "model": "kimi-k3.1-pro",
                "fallback_model": "glm-5.3",
                "temperature": 0.95,
                "max_tokens": 1536,
                "reasoning_effort": "low",
            },
            "dream": {
                "model": "glm-5.3",
                "fallback_model": "kimi-k3.1-pro",
                "temperature": 0.45,
                "max_tokens": 2048,
                "reasoning_effort": "medium",
            },
        },
        "behavior": {
            "voice_mode": "off",
            "proactive_bubble_enabled": True,
            "proactive_min_energy": 70.0,
            "proactive_min_battery": 55.0,
            "proactive_min_idle_minutes": 30,
            "proactive_cold_cooldown_hours": 8.0,
            "surf_feeds": [
                {"name": "HN", "url": "https://hnrss.org/frontpage"},
                {"name": "V2EX", "url": "https://www.v2ex.com/index.xml"},
            ],
        },
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.patch("/api/config", headers=headers, json=patch_payload)
        assert resp.status_code == 200
        updated = resp.json()

    # 1. Backup file created & untouched sections preserved in YAML
    bak_path = models_copy.with_name("models.yaml.bak")
    assert bak_path.is_file()
    raw_disk = yaml.safe_load(models_copy.read_text(encoding="utf-8"))
    assert "providers" in raw_disk and "openai_compat" in raw_disk["providers"]
    assert "storage" in raw_disk and raw_disk["storage"]["pg_database"] == "echosea_v3"
    assert "qq_guard" in raw_disk
    assert raw_disk["channels"]["embedding"]["model"] == "qwen3-embedding-8b"

    # 2. reasoning_effort="" cleanly removed from YAML & router
    sub_disk = raw_disk["channels"]["subconscious"]
    assert "extra_body" not in sub_disk
    assert raw_disk["channels"]["main"]["extra_body"] == {"reasoning_effort": "low"}
    assert raw_disk["channels"]["dream"]["extra_body"] == {"reasoning_effort": "medium"}

    # 3. Router hot-reloaded immediately
    sub_cfg = router.channel_config(BrainChannel.SUBCONSCIOUS)
    assert sub_cfg["model"] == "glm-5.3-flash"
    assert sub_cfg["temperature"] == 0.55
    assert sub_cfg["max_tokens"] == 1024
    assert "extra_body" not in sub_cfg
    main_cfg = router.channel_config(BrainChannel.MAIN)
    assert main_cfg["temperature"] == 0.95
    assert main_cfg["extra_body"] == {"reasoning_effort": "low"}

    # 4. Persona hot-reloaded across subconscious & speaker
    assert runtime._subconscious._persona_name == "呆呆酱"  # noqa: SLF001
    assert runtime._subconscious._self_aliases == ["呆呆酱", "小呆", "呆子"]  # noqa: SLF001
    assert runtime._subconscious._persona_anchors == ["爱吃宵夜的夜猫子", "吐槽犀利但心软"]  # noqa: SLF001
    assert runtime._speaker._bot_snapshot.display_name == "呆呆酱"  # noqa: SLF001
    assert runtime._speaker._bot_snapshot.known_aliases == ["小呆", "呆子"]  # noqa: SLF001

    # 5. TTS, proactive thresholds, and surf feeds hot-reloaded
    assert tts.voice_mode == "off"
    assert runtime.proactive_bubble_enabled is True
    assert runtime._proactive_min_energy == 70.0  # noqa: SLF001
    assert runtime._proactive_min_battery == 55.0  # noqa: SLF001
    assert runtime._proactive_min_idle_minutes == 30.0  # noqa: SLF001
    assert runtime._proactive_cold_cooldown_hours == 8.0  # noqa: SLF001
    assert runtime._surf_feeds == {  # noqa: SLF001
        "HN": "https://hnrss.org/frontpage",
        "V2EX": "https://www.v2ex.com/index.xml",
    }
    assert web._feed_urls == runtime._surf_feeds  # noqa: SLF001

    # 6. SSE state event emitted
    events = runtime.event_bus.history()
    state_events = [e for e in events if e.kind == "state" and e.payload.get("config_updated") is True]
    assert len(state_events) == 1
    assert state_events[0].payload["proactive_bubble_enabled"] is True
    assert updated["channels"]["subconscious"]["reasoning_effort"] == ""
