"""Regression tests for EchoSea v1.9.6 runtime diagnostics, memory gating, multimodal, reflection, RSS & probe."""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image
from sqlalchemy import select

from app.core.alert_service import AlertService
from app.core.brain_service import CompanionPipeline
from app.core.event_bus import PluginEventBus
from app.core.gatekeeper import GatekeeperService
from app.core.identity_service import IdentityService
from app.core.life_schedule_service import LifeScheduleService
from app.core.memory_service import MemoryService
from app.core.model_hub import ModelHubService
from app.core.multimodal_service import MultimodalService, _prepare_static_image_bytes
from app.core.redis_store import StateStore
from app.core.reflection_service import ReflectionService
from app.core.snowluma_adapter import SnowLumaAdapter
from app.core.sticker_service import StickerService
from app.core.web_perception_service import WebPerceptionService
from app.models.db import (
    AmbientSummary,
    ChatMessage,
    EvolutionSuggestion,
    GroupExpression,
    ImageVisionCache,
    MemoryEpisode,
    OutboxDelivery,
    PersonaVersion,
    SelfLifeState,
)
from app.models.schemas import GatekeeperDecision, MessageEnvelope


def _make_png_bytes(size: tuple[int, int] = (32, 32), color: tuple[int, int, int] = (40, 120, 200)) -> bytes:
    img = Image.new("RGB", size, color)
    if size[0] >= 16 and size[1] >= 16:
        for x in range(size[0] // 2, size[0]):
            for y in range(size[1] // 2):
                img.putpixel((x, y), (220, 80, 60))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_gif_bytes() -> bytes:
    buf = io.BytesIO()
    f1 = Image.new("RGB", (24, 24), (240, 40, 40))
    f2 = Image.new("RGB", (24, 24), (40, 200, 80))
    f1.save(buf, format="GIF", save_all=True, append_images=[f2], duration=100, loop=0)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_v196_group_feedback_closure_on_followups_and_pure_sticker_reply(db_session):
    async def mock_llm(_p, _k, _msgs, _t, _m, **_kw):
        return {"choices": [{"message": {"content": "行啊"}}]}

    async def mock_gk(_p, _k, _msgs, _t, _m, **_kw):
        return {"choices": [{"message": {"content": '{"target":"bot","score":0.80,"reason":"follow up"}'}}]}

    store = StateStore(force_memory=True)
    await store.connect()
    hub = ModelHubService("k-v196-fb", AlertService("k-v196-fb"), http_caller=mock_llm)
    await hub.upsert_provider(
        db_session,
        {
            "slot": "main_brain",
            "role": "primary",
            "name": "mock-brain",
            "base_url": "http://mock.local/v1",
            "model_name": "m1",
            "api_key": "k",
        },
    )
    id_svc = IdentityService()
    mem = MemoryService()
    await id_svc.upsert_from_message(db_session, qq_id=1001, nickname="群友A", group_id=4861)
    ep = MemoryEpisode(
        scope="public_group",
        group_id=4861,
        qq_id=1001,
        title="联机约定",
        content="群友A约好晚上一起联机",
        importance=0.70,
    )
    db_session.add(ep)
    await db_session.commit()

    pipe = CompanionPipeline(
        store=store,
        identity_service=id_svc,
        gatekeeper=GatekeeperService(store=store),
        memory_service=mem,
        model_hub=hub,
        adapter=SnowLumaAdapter(),
        event_bus=PluginEventBus(),
    )

    # 1. Direct pass creates pending OutboxDelivery
    r1 = await pipe.process_envelope(
        db_session,
        MessageEnvelope(
            message_id="m_init",
            scene="group",
            group_id=4861,
            sender_qq=1001,
            sender_nickname="群友A",
            raw_text="@小呆呆 晚上开黑吗",
            mentioned_qqs=[888888],
            self_qq=888888,
        ),
    )
    d1 = await db_session.get(OutboxDelivery, r1["deliveries"][0]["id"])
    d1.status = "sent"
    await db_session.commit()
    assert d1.feedback_status == "pending"

    # 2. Neutral-word continuation ("没错") inside attention window -> post-gatekeeper confirms engaged & reinforces ep!
    hub._http_caller = mock_gk
    # Restore main_brain reply while gatekeeper uses attention threshold
    async def mock_router(provider, api_key, msgs, t, m, **kw):
        if provider.slot == "gatekeeper":
            return await mock_gk(provider, api_key, msgs, t, m, **kw)
        return await mock_llm(provider, api_key, msgs, t, m, **kw)

    hub._http_caller = mock_router
    await pipe.process_envelope(
        db_session,
        MessageEnvelope(
            message_id="m_followup",
            scene="group",
            group_id=4861,
            sender_qq=1001,
            sender_nickname="群友A",
            raw_text="没错",
            self_qq=888888,
        ),
    )
    await db_session.refresh(d1)
    await db_session.refresh(ep)
    assert d1.feedback_status == "engaged"
    assert ep.recall_count == 1

    # 3. Pure sticker reply quoting bot -> also marks pending OutboxDelivery engaged
    d2 = OutboxDelivery(
        scene="group",
        target_id=4861,
        payload_text="那你快上线",
        status="sent",
        feedback_status="pending",
        gatekeeper_action="soft_entry",
        request_id="req_stk_fb",
    )
    db_session.add(d2)
    await db_session.commit()

    await pipe.process_envelope(
        db_session,
        MessageEnvelope(
            message_id="m_pure_stk",
            scene="group",
            group_id=4861,
            sender_qq=1001,
            sender_nickname="群友A",
            raw_text="",
            quoted_sender_qq=888888,
            reply_to_msg_id="bot_msg_1",
            media_meta=[{"type": "image", "url": "https://img.example.com/stk.png", "sub_type": 1}],
            self_qq=888888,
        ),
    )
    await db_session.refresh(d2)
    assert d2.feedback_status == "engaged"


@pytest.mark.asyncio
async def test_v196_l3_relevance_gate_and_l2_topics(db_session):
    id_svc = IdentityService()
    await id_svc.upsert_from_message(db_session, qq_id=2001, nickname="阿明", group_id=7100)
    mem = MemoryService()

    # Add 4 unrelated low-importance episodes + 1 relevant episode
    for i in range(4):
        db_session.add(
            MemoryEpisode(
                scope="public_group",
                group_id=7100,
                qq_id=2001,
                title=f"无关日常{i}",
                content=f"聊了吃午饭和天气第{i}次",
                importance=0.45,
            )
        )
    db_session.add(
        MemoryEpisode(
            scope="public_group",
            group_id=7100,
            qq_id=2001,
            title="Rust异步排查",
            content="用tokio排查了连接池死锁问题",
            importance=0.60,
        )
    )
    for idx in range(3):
        await mem.record_message(
            db_session,
            MessageEnvelope(
                message_id=f"amb_{idx}",
                scene="group",
                group_id=7100,
                sender_qq=2001,
                sender_nickname="阿明",
                raw_text="晚上一起玩我的世界科技包",
                self_qq=888888,
            ),
            GatekeeperDecision(action="silent", target="group_open", score=0.3, reason="amb"),
        )
    await db_session.commit()

    summary = await mem.build_ambient_summary(db_session, group_id=7100)
    assert summary is not None
    assert summary.topics and any("科技包" in t or "我的世界" in t for t in summary.topics)

    # Relevant query recalls only the relevant episode, NOT the 4 unrelated low-importance ones
    ctx_rel = await mem.assemble_context(
        db_session,
        scene="group",
        sender_qq=2001,
        group_id=7100,
        query_text="tokio连接池",
    )
    assert [e["title"] for e in ctx_rel["l3_episodes"]] == ["Rust异步排查"]

    # Completely unrelated query prunes low-importance noise
    ctx_miss = await mem.assemble_context(
        db_session,
        scene="group",
        sender_qq=2001,
        group_id=7100,
        query_text="量子力学",
    )
    assert ctx_miss["l3_episodes"] == []


@pytest.mark.asyncio
async def test_v196_multimodal_resize_neardup_gif_prompt_and_sticker_tags(db_session):
    small_png = _make_png_bytes((48, 48))
    out_small, mime_small = _prepare_static_image_bytes(small_png, max_edge=768)
    assert mime_small == "image/png"
    assert out_small == small_png

    huge_png = _make_png_bytes((1600, 1200))
    out_big, mime_big = _prepare_static_image_bytes(huge_png, max_edge=640)
    assert mime_big == "image/jpeg"
    with Image.open(io.BytesIO(out_big)) as resized:
        assert max(resized.size) <= 640

    # Near-duplicate dHash cache hit (Hamming <= 4)
    mm = MultimodalService()
    img1 = Image.new("RGB", (64, 64), (10, 20, 30))
    for x in range(32, 64):
        for y in range(64):
            img1.putpixel((x, y), (240, 240, 240))
    b1 = io.BytesIO()
    img1.save(b1, format="PNG")
    prep1 = await mm.lookup_or_prepare(db_session, b1.getvalue(), source_url="https://img.example.com/1.png")
    await mm.save_vision_description(db_session, prep1["phash"], "一只在睡觉的橘猫表情包")

    img2 = img1.copy()
    img2.putpixel((10, 10), (200, 200, 200))  # tiny perturbation -> small Hamming distance
    b2 = io.BytesIO()
    img2.save(b2, format="PNG")
    prep2 = await mm.lookup_or_prepare(db_session, b2.getvalue(), source_url="https://img.example.com/2.png")
    assert prep2["cache_hit"] is True
    assert "橘猫" in prep2["description"]

    # GIF 3x3 caption prompt explicitly explains frame sequence
    captured_prompts: list[str] = []

    async def fake_caption_llm(_p, _k, messages, _t, _m, **_kw):
        captured_prompts.append(str(messages[0]["content"]))
        return {"choices": [{"message": {"content": "粉发女孩挥手打招呼动态表情"}}]}

    hub = ModelHubService("k-gif", AlertService("k-gif"), http_caller=fake_caption_llm)
    await hub.upsert_provider(
        db_session,
        {
            "slot": "main_brain",
            "role": "primary",
            "name": "mock",
            "base_url": "http://mock.local/v1",
            "model_name": "m1",
            "api_key": "k",
        },
    )
    gif_bytes = _make_gif_bytes()
    pipe = CompanionPipeline(
        store=StateStore(force_memory=True),
        identity_service=IdentityService(),
        gatekeeper=GatekeeperService(store=StateStore(force_memory=True)),
        memory_service=MemoryService(),
        model_hub=hub,
        adapter=SnowLumaAdapter(),
        event_bus=PluginEventBus(),
        multimodal_service=mm,
    )
    cnt = await pipe.caption_image_items(
        [{"type": "image", "url": "https://img.example.com/anim.gif", "_prefetched_bytes": gif_bytes}],
        session=db_session,
    )
    assert cnt == 1
    assert "不是九宫格拼图" in captured_prompts[-1]

    # Deterministic tie-breaker for top sticker tags
    stk = StickerService()
    await stk.import_manual(
        db_session,
        [
            {"source_url": "https://img.example.com/s1.png", "emotion_tags": ["暴躁", "吃瓜"]},
            {"source_url": "https://img.example.com/s2.png", "emotion_tags": ["吃瓜", "暴躁"]},
        ],
    )
    top_tags = await stk.get_top_approved_tags(db_session, limit=2)
    assert top_tags == ["吃瓜", "暴躁"]  # alphabetical tie-breaker


@pytest.mark.asyncio
async def test_v196_reflection_identity_slang_filtering_and_advice_dedup(db_session):
    captured_prompts: list[str] = []

    async def mock_refl_llm(_p, _k, messages, _t, _m, **_kw):
        captured_prompts.append(str(messages[0]["content"]))
        return {
            "choices": [
                {
                    "message": {
                        "content": (
                            '{"profile_clues":[],'
                            '"slang_candidates":['
                            '{"group_id":9100,"phrase":"小呆呆","meaning":"机器人名字"},'
                            '{"group_id":9100,"phrase":"🦌","meaning":"emoji"},'
                            '{"group_id":9100,"phrase":"这是一句超过十个字的普通群聊长句子","meaning":"长句"},'
                            '{"group_id":9100,"phrase":"道爷我成了","meaning":"事成后的整活欢呼"}'
                            '],'
                            '"episodes":[],'
                            '"persona_advices":['
                            '{"title":"接梗适度","advice":"减少连续追问","reason":"自检"},'
                            '{"title":"接梗适度","advice":"减少连续追问","reason":"重复"},'
                            '{"title":"语气自然","advice":"少用反问","reason":"自检"},'
                            '{"title":"第三条超限","advice":"应被截断","reason":"上限"}'
                            ']}'
                        )
                    }
                }
            ]
        }

    hub = ModelHubService("k-refl", AlertService("k-refl"), http_caller=mock_refl_llm)
    await hub.upsert_provider(
        db_session,
        {
            "slot": "reflection",
            "role": "primary",
            "name": "mock-refl",
            "base_url": "http://mock.local/v1",
            "model_name": "m1",
            "api_key": "k",
        },
    )
    id_svc = IdentityService()
    await id_svc.upsert_from_message(db_session, qq_id=3001, nickname="张三", group_id=9100)
    await id_svc.upsert_from_message(db_session, qq_id=888888, nickname="小呆呆", group_id=9100)
    db_session.add(
        PersonaVersion(
            version_tag="v1.9.6-test",
            bot_name="小呆呆",
            aliases=["呆呆"],
            system_prompt="你是小呆呆。",
            is_active=True,
        )
    )
    db_session.add_all(
        [
            ChatMessage(
                message_id="r1",
                scene="group",
                group_id=9100,
                sender_qq=3001,
                sender_display_name="张三",
                raw_text="道爷我成了！",
                gatekeeper_decision="soft_entry",
            ),
            ChatMessage(
                message_id="r2",
                scene="group",
                group_id=9100,
                sender_qq=888888,
                sender_display_name="小呆呆",
                raw_text="恭喜恭喜，道爷发财",
                gatekeeper_decision="bot_reply",
            ),
        ]
    )
    await db_session.commit()

    refl = ReflectionService(model_hub=hub)
    await refl.run_nightly_reflection(db_session)
    await db_session.commit()

    assert captured_prompts
    assert "[我/机器人(小呆呆)]" in captured_prompts[0]
    assert "[群友]" in captured_prompts[0]

    slangs = (await db_session.execute(select(GroupExpression))).scalars().all()
    assert [s.phrase for s in slangs] == ["道爷我成了"]
    assert slangs[0].meaning == "事成后的整活欢呼"

    advices = (
        await db_session.execute(
            select(EvolutionSuggestion).where(EvolutionSuggestion.suggestion_type == "persona_advice")
        )
    ).scalars().all()
    assert len(advices) == 2


@pytest.mark.asyncio
async def test_v196_resilient_rss_parser_life_schedule_dedup_and_embedding_probe(db_session):
    # 1. Malformed RSS with unescaped '&' and control chars (like 36kr feed)
    bad_rss = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<rss version=\"2.0\"><channel><title>36氪</title>\n"
        "<item><title>AI &amp; 云计算新突破\x08</title></item>\n"
        "<item><title>科技与狠活 & 开源生态观察</title></item>\n"
        "</channel></rss>"
    )
    titles = WebPerceptionService._parse_feed_titles(bad_rss)
    assert titles == ["AI & 云计算新突破", "科技与狠活 & 开源生态观察"]

    severely_broken_rss = "<rss><channel><item><title><![CDATA[晚报 & 快讯 <2026>]]></title></item></rss>"
    assert WebPerceptionService._parse_feed_titles(severely_broken_rss) == ["晚报 & 快讯"]

    # 2. LifeScheduleService deduplicates identical same-day slot syncs
    sched = LifeScheduleService()
    s1 = await sched.sync_current_state(db_session, local_hour=19)
    s2 = await sched.sync_current_state(db_session, local_hour=19)
    s3 = await sched.sync_current_state(db_session, local_hour=22)
    await db_session.commit()
    rows = (await db_session.execute(select(SelfLifeState))).scalars().all()
    assert s1.id == s2.id
    assert s3.id != s1.id
    assert len(rows) == 2

    # 3. Embedding provider health update & probe_provider()
    hub = ModelHubService("k-emb", AlertService("k-emb"))

    class _EmbResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"embedding": [0.1, 0.2, 0.3, 0.4]}]}

    class _EmbClient:
        async def post(self, url, headers=None, json=None, timeout=None):
            assert url.endswith("/embeddings")
            return _EmbResp()

        async def aclose(self):
            return None

    await hub._http_client.aclose()
    hub._http_client = _EmbClient()  # type: ignore[assignment]
    emb_prov = await hub.upsert_provider(
        db_session,
        {
            "slot": "embedding",
            "role": "primary",
            "name": "local-bge",
            "base_url": "http://gateway.local/v1",
            "model_name": "BAAI/bge-m3",
            "api_key": "k",
        },
    )
    await db_session.commit()

    vec = await hub.embed_text(db_session, "hello")
    assert vec == [0.1, 0.2, 0.3, 0.4]
    await db_session.refresh(emb_prov)
    assert emb_prov.last_health_status == "healthy"
    assert emb_prov.last_health_ms is not None

    probe = await hub.probe_provider(db_session, emb_prov.id)
    assert probe["ok"] is True
    assert probe["sample_reply"] == "embedding_dim=4"
