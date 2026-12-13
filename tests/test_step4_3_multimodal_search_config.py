"""Tests for unprofiled group member rendering, Vision channel & on-demand dialogue vision,
dual Tavily/DeepSeek search, and 4-tab multi-provider Config Center APIs.
"""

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
from echosea.cognition.context_formatter import format_subconscious_context
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.cognition.world_sense import WorldSenseEngine
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.media_clients import OpenAICompatVision
from echosea.infra.memory_store import InMemoryStorage
from echosea.infra.router import OpenAICompatRouter
from echosea.infra.web_client import LiveWebSense
from echosea.ports.gateway import OutgoingBubble, PlatformCapabilities
from echosea.ports.llm import LLMRequest, LLMResponse
from echosea.ports.media import TTSResult, VisionResult
from echosea.ports.web import WebSearchItem, WebSummary

REPO_ROOT = Path(__file__).resolve().parents[1]
TZ_CN = timezone(timedelta(hours=8))


class _FixedClock:
    def __init__(self, dt: datetime) -> None:
        self._dt = dt

    def now(self) -> datetime:
        return self._dt


class _DummyGateway:
    def __init__(self) -> None:
        self.capabilities = PlatformCapabilities(can_steal_sticker=True)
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


class _SilentRouter:
    def __init__(self) -> None:
        self.last_user_prompt = ""

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.last_user_prompt = request.user_prompt
        return LLMResponse(
            text='{"monologue":"看到了","urge_delta":0,"intent":"silent","reason":"先看看"}',
            parsed_json={"monologue": "看到了", "urge_delta": 0, "intent": "silent", "reason": "先看看"},
            model="fake",
        )


class _RecordingVision:
    def __init__(self, desc: str = "一只橘猫在打哈欠") -> None:
        self.calls: int = 0
        self.reloaded: int = 0
        self._desc = desc

    def reload(self) -> None:
        self.reloaded += 1

    async def analyze_image(
        self, image_bytes: bytes, *, prompt: str = "", for_sticker: bool = False
    ) -> VisionResult:
        self.calls += 1
        return VisionResult(
            description=self._desc,
            emotion_tags=["猫猫", "困"],
            vibe_note="犯困摸鱼",
            is_sticker=for_sticker,
        )


class _DummyTTS:
    def __init__(self) -> None:
        self.voice_mode = "accent_only"
        self.total_chars = 0

    async def synthesize(self, text: str) -> TTSResult:
        return TTSResult(audio_bytes=b"", char_count=0, segments=0)


# --- 1. Unprofiled group member & attachment rendering ---


def test_unprofiled_group_member_and_attachments_rendering() -> None:
    now = datetime(2026, 12, 13, 15, 0, tzinfo=TZ_CN)
    state = AgentState(global_state=GlobalState(energy=80.0, last_updated_at=now))
    ch = state.get_channel("group:1001", now)

    ev_named = UnifiedEvent(
        event_id="e1",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:1001",
        channel_type="group",
        timestamp=now,
        sender=None,
        text="哈哈哈",
        attachments=[{"type": "mface", "summary": "[笑死]"}],
        raw_meta={"platform_user_id": "998877", "display_name": "路人甲"},
    )
    ev_uid_only = UnifiedEvent(
        event_id="e2",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:1001",
        channel_type="group",
        timestamp=now,
        sender=None,
        text="",
        attachments=[{"type": "image", "url": "https://img.example.com/1.png"}],
        raw_meta={"platform_user_id": "556677"},
    )
    ev_vision = UnifiedEvent(
        event_id="e3",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:1001",
        channel_type="group",
        timestamp=now,
        sender=None,
        text="看我拍的",
        attachments=[{"type": "image", "url": "https://img.example.com/cat.png"}],
        raw_meta={
            "platform_user_id": "998877",
            "display_name": "路人甲",
            "vision_desc": "一只橘猫在窗台晒太阳",
        },
    )
    ev_sys = UnifiedEvent(
        event_id="e4",
        event_type=EventType.SYSTEM,
        platform="snowluma",
        channel_id="group:1001",
        channel_type="group",
        timestamp=now,
        sender=None,
        text="群公告更新",
        raw_meta={},
    )

    ctx = format_subconscious_context(
        now=now,
        global_state=state.global_state,
        channel_state=ch,
        latest_events=[ev_named],
        recent_history=[ev_named, ev_uid_only, ev_vision, ev_sys],
        lessons=[],
        memes=[],
        world_items=[],
    )

    assert "群友「路人甲」（未建档，亲密度:0.10）" in ctx
    assert "未知系统事件" not in ctx
    assert "路人甲: 哈哈哈 [表情包：笑死]" in ctx
    assert "556677: [发了一张图片/表情包]" in ctx
    assert "路人甲: 看我拍的 [图片画面：一只橘猫在窗台晒太阳]" in ctx
    assert "系统: 群公告更新" in ctx

    # Pure system event falls back to 未知系统事件
    ctx_sys = format_subconscious_context(
        now=now,
        global_state=state.global_state,
        channel_state=ch,
        latest_events=[ev_sys],
        recent_history=[ev_sys],
        lessons=[],
        memes=[],
        world_items=[],
    )
    assert "未知系统事件" in ctx_sys


# --- 2. Vision channel config & on-demand dialogue vision ---


def test_openai_compat_vision_loads_models_yaml_and_reloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_copy = tmp_path / "models.yaml"
    shutil.copy2(REPO_ROOT / "config" / "models.yaml", models_copy)
    monkeypatch.setenv("ECHOSEA_OPENAI_API_KEY", "test-key")
    monkeypatch.delenv("ECHOSEA_VISION_BASE_URL", raising=False)
    monkeypatch.delenv("ECHOSEA_VISION_API_KEY", raising=False)

    vision = OpenAICompatVision(models_copy)
    base_url, api_key, headers, models, timeout, temp, max_tok, _ = vision._resolve_channel()  # noqa: SLF001
    assert "opencode.ai" in base_url
    assert api_key == "test-key"
    assert isinstance(headers, dict)
    assert models == ["glm-5.3-flash", "qwen3.7-plus"]
    assert max_tok == 256

    # Modify models.yaml and hot-reload
    raw = yaml.safe_load(models_copy.read_text(encoding="utf-8"))
    raw["channels"]["vision"]["model"] = "qwen3.7-plus"
    raw["channels"]["vision"]["fallback_model"] = ""
    raw["providers"]["openai_compat"]["extra_headers"] = {"X-Custom-Header": "test-val"}
    models_copy.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    vision.reload()
    _, _, headers2, models2, _, _, _, _ = vision._resolve_channel()  # noqa: SLF001
    assert headers2.get("X-Custom-Header") == "test-val"
    assert models2 == ["qwen3.7-plus"]


@pytest.mark.asyncio
async def test_on_demand_dialogue_vision_triggers_selectively() -> None:
    now = datetime(2026, 12, 13, 16, 0, tzinfo=TZ_CN)
    clock = _FixedClock(now)
    storage = InMemoryStorage()
    gateway = _DummyGateway()
    router = _SilentRouter()
    prompts = PromptLoader(REPO_ROOT / "config" / "prompts")
    buffer = SensoryBuffer()
    vision = _RecordingVision("电脑屏幕上的报错截图")

    async def _fake_fetch(url: str) -> bytes:
        return b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

    rt = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gateway,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buffer,
        subconscious=SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts),
        speaker=SpeakerEngine(
            router=router, gateway=gateway, storage=storage, sensory_buffer=buffer, clock=clock, prompts=prompts
        ),
        feedback_observer=FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts),
        vision=vision,
        image_fetcher=_fake_fetch,
    )

    # Case A: Cold group message from unprofiled stranger -> should SKIP vision
    cold_ev = UnifiedEvent(
        event_id="g-cold",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:999",
        channel_type="group",
        timestamp=now,
        sender=None,
        text="随手发张图",
        attachments=[{"type": "image", "url": "https://img.example.com/cold.png"}],
        raw_meta={"platform_user_id": "111", "display_name": "路人"},
    )
    rt._buffer.push(cold_ev)  # noqa: SLF001
    await rt.process_channel_now("group:999")
    assert vision.calls == 0
    assert "vision_desc" not in cold_ev.raw_meta
    assert "[发了一张图片/表情包]" in router.last_user_prompt

    # Case B: DM image -> should RUN vision and inject [图片画面：...]
    dm_ev = UnifiedEvent(
        event_id="dm-img",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="dm:222",
        channel_type="dm",
        timestamp=now,
        sender=None,
        text="你看这个",
        attachments=[{"type": "image", "url": "https://img.example.com/dm.png"}],
        raw_meta={"platform_user_id": "222", "display_name": "小凌"},
    )
    rt._buffer.push(dm_ev)  # noqa: SLF001
    await rt.process_channel_now("dm:222")
    assert vision.calls == 1
    assert dm_ev.raw_meta["vision_desc"] == "电脑屏幕上的报错截图"
    assert "[图片画面：电脑屏幕上的报错截图]" in router.last_user_prompt

    # Case C: Group image from high-intimacy friend (>= 0.6) -> should RUN vision
    friend_ev = UnifiedEvent(
        event_id="g-friend",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:888",
        channel_type="group",
        timestamp=now,
        sender=IdentitySnapshot(
            canonical_id="p_friend",
            display_name="老友",
            primary_alias="老友",
            intimacy=0.75,
        ),
        text="",
        attachments=[{"type": "image", "url": "https://img.example.com/friend.png"}],
        raw_meta={"platform_user_id": "333"},
    )
    rt._buffer.push(friend_ev)  # noqa: SLF001
    await rt.process_channel_now("group:888")
    assert vision.calls == 2
    assert friend_ev.raw_meta["vision_desc"] == "电脑屏幕上的报错截图"


# --- 3. Dual Search Engine (Tavily + DeepSeek) ---


@pytest.mark.asyncio
async def test_dual_search_strategy_fallback_and_deepseek_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-fake")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds-fake")
    monkeypatch.delenv("SEARXNG_BASE_URL", raising=False)

    web = LiveWebSense(search_strategy="tavily_first")
    call_log: list[str] = []

    def _fail_tavily(query: str, limit: int, api_key: str) -> list[WebSearchItem]:
        call_log.append("tavily")
        raise RuntimeError("tavily 429")

    def _ok_deepseek(query: str, limit: int, api_key: str) -> list[WebSearchItem]:
        call_log.append("deepseek")
        return [
            WebSearchItem(
                title="DeepSeek 结果",
                snippet="测试摘要",
                url="https://example.com/ds",
                source="deepseek",
            )
        ]

    monkeypatch.setattr(web, "_search_tavily", _fail_tavily)
    monkeypatch.setattr(web, "_search_deepseek", _ok_deepseek)

    # tavily_first falls back to deepseek
    res = await web.test_search("测试热梗")
    assert res["ok"] is True
    assert res["engine"] == "deepseek"
    assert call_log == ["tavily", "deepseek"]
    assert res["items"][0]["title"] == "DeepSeek 结果"

    # deepseek_first calls deepseek directly
    call_log.clear()
    web.update_search_strategy("deepseek_first")
    res2 = await web.test_search("测试热梗")
    assert res2["ok"] is True
    assert res2["engine"] == "deepseek"
    assert call_log == ["deepseek"]

    # tavily_only does NOT fall back to deepseek
    call_log.clear()
    res3 = await web.test_search("测试热梗", strategy_override="tavily_only")
    assert res3["ok"] is False
    assert res3["engine"] == "none"
    assert call_log == ["tavily"]

    # fetch_summary falls back to DeepSeek /v1/tools/fetch on HTTP error
    monkeypatch.setattr(web, "_get_text", lambda url, timeout: (_ for _ in ()).throw(RuntimeError("403")))
    monkeypatch.setattr(
        web,
        "_fetch_deepseek_url",
        lambda url, key: WebSummary(url=url, title="DS抓取", summary="正文内容足够长" * 10),
    )
    summary = await web.fetch_summary("https://blocked.example.com/post")
    assert summary is not None
    assert summary.title == "DS抓取"


# --- 4. Multi-Provider Config Center APIs (probe, search test, hot-reload) ---


@pytest.mark.asyncio
async def test_multi_provider_config_center_patch_probe_and_search_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_copy = tmp_path / "models.yaml"
    shutil.copy2(REPO_ROOT / "config" / "models.yaml", models_copy)
    monkeypatch.setenv("ECHOSEA_OPENAI_API_KEY", "oc_sk_SECRET_SHOULD_NOT_LEAK")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds-SECRET_SHOULD_NOT_LEAK")
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-SECRET_SHOULD_NOT_LEAK")

    clock = _FixedClock(datetime(2026, 12, 13, 18, 0, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    gateway = _DummyGateway()
    router = OpenAICompatRouter(models_copy)
    prompts = PromptLoader(REPO_ROOT / "config" / "prompts")
    web = LiveWebSense(search_strategy="tavily_first")
    world_sense = WorldSenseEngine(web=web, router=router, storage=storage, clock=clock, prompts=prompts)
    buffer = SensoryBuffer()
    vision = _RecordingVision()

    rt = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gateway,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buffer,
        subconscious=SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts, world_sense=world_sense),
        speaker=SpeakerEngine(router=router, gateway=gateway, storage=storage, sensory_buffer=buffer, clock=clock, prompts=prompts),
        feedback_observer=FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts),
        world_sense=world_sense,
        vision=vision,
        tts=_DummyTTS(),
        router=router,
        models_yaml_path=models_copy,
    )
    app = create_console_app(rt, ui_token="tok-123")
    headers = {"Authorization": "Bearer tok-123"}
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. GET /api/config exposes search_status, providers, vision channel, ZERO secrets
        r_get = await client.get("/api/config", headers=headers)
        assert r_get.status_code == 200
        assert "SECRET_SHOULD_NOT_LEAK" not in r_get.text
        cfg = r_get.json()
        assert cfg["search_status"]["tavily_configured"] is True
        assert cfg["search_status"]["deepseek_configured"] is True
        assert cfg["channels"]["vision"]["model"] == "glm-5.3-flash"
        assert len(cfg["provider_presets"]) >= 6

        # 2. Reject plaintext key in api_key_env or Authorization in extra_headers
        r_bad_env = await client.patch(
            "/api/config",
            headers=headers,
            json={
                "providers": [
                    {
                        "id": "badprov",
                        "label": "Bad",
                        "default_base_url": "https://api.example.com/v1",
                        "api_key_env": "sk-plaintext-key",
                        "models": [],
                    }
                ]
            },
        )
        assert r_bad_env.status_code == 422

        r_bad_hdr = await client.patch(
            "/api/config",
            headers=headers,
            json={
                "providers": [
                    {
                        "id": "badhdr",
                        "label": "BadHdr",
                        "default_base_url": "https://api.example.com/v1",
                        "api_key_env": "DEEPSEEK_API_KEY",
                        "extra_headers": {"Authorization": "Bearer leak"},
                        "models": [],
                    }
                ]
            },
        )
        assert r_bad_hdr.status_code == 422

        # 3. Valid PATCH adds deepseek provider, updates vision & search_strategy, hot-reloads
        r_patch = await client.patch(
            "/api/config",
            headers=headers,
            json={
                "providers": [
                    {
                        "id": "openai_compat",
                        "label": "OpenCode Go",
                        "default_base_url": "https://opencode.ai/inference/go/openai/v1",
                        "base_url_env": "ECHOSEA_OPENAI_BASE_URL",
                        "api_key_env": "ECHOSEA_OPENAI_API_KEY",
                        "fallback_api_key_env": "DEEPSEEK_API_KEY",
                        "extra_headers": {"User-Agent": "AstrBot/4.29.4"},
                        "models": ["deepseek-v4.1-flash", "glm-5.3-flash"],
                    },
                    {
                        "id": "deepseek",
                        "label": "DeepSeek 官方",
                        "default_base_url": "https://api.deepseek.com/v1",
                        "api_key_env": "DEEPSEEK_API_KEY",
                        "models": ["deepseek-chat", "deepseek-reasoner"],
                    },
                ],
                "channels": {
                    "vision": {
                        "provider": "openai_compat",
                        "model": "qwen3.7-plus",
                        "fallback_model": "glm-5.3-flash",
                        "temperature": 0.2,
                        "max_tokens": 300,
                        "reasoning_effort": "",
                    }
                },
                "behavior": {
                    **cfg["behavior"],
                    "search_strategy": "deepseek_first",
                },
            },
        )
        assert r_patch.status_code == 200
        assert vision.reloaded >= 1
        assert web.search_strategy == "deepseek_first"
        assert (tmp_path / "models.yaml.bak").exists()

        # 4. POST /api/config/search/test
        monkeypatch.setattr(
            web,
            "_search_deepseek",
            lambda q, lim, k: [
                WebSearchItem(title="热梗百科", snippet="解释", url="https://ex.com", source="deepseek")
            ],
        )
        r_search = await client.post(
            "/api/config/search/test",
            headers=headers,
            json={"query": "B站热梗"},
        )
        assert r_search.status_code == 200
        sbody = r_search.json()
        assert sbody["ok"] is True
        assert sbody["engine"] == "deepseek"
        assert sbody["items"][0]["title"] == "热梗百科"

        # 5. POST /api/config/providers/{id}/probe
        monkeypatch.setattr(
            "echosea.app.runtime.probe_provider_models",
            lambda path, pid: {
                "ok": True,
                "provider_id": pid,
                "models": ["deepseek-chat", "deepseek-reasoner"],
                "count": 2,
                "elapsed_ms": 120,
            },
        )
        r_probe = await client.post(
            "/api/config/providers/deepseek/probe",
            headers=headers,
        )
        assert r_probe.status_code == 200
        pbody = r_probe.json()
        assert pbody["ok"] is True
        assert pbody["models"] == ["deepseek-chat", "deepseek-reasoner"]
