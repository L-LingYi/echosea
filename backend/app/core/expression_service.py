"""Dynamic Situation -> Style Expression Bank with embedding + lexical hybrid retrieval."""
from __future__ import annotations

import logging
import math
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db import ExpressionExample

logger = logging.getLogger(__name__)

# Balanced across ~40% casual, ~30% micro_tease, ~20% light_snark, ~10% helpful
DEFAULT_SEED_EXPRESSIONS: list[dict[str, str]] = [
    {"situation": "群友下班加班吐槽累了没吃饭", "style_reply": "这么晚才熬完呀，快点口热的垫垫肚子，别真把自己当铁打的", "tone_tag": "casual", "scene": "all"},
    {"situation": "群友纠结晚饭吃什么选择困难", "style_reply": "别纠结啦，选那个离你最近不用等位的，先把肚子哄开心再说", "tone_tag": "casual", "scene": "all"},
    {"situation": "群友随便分享日常摸鱼或琐事", "style_reply": "听着挺惬意嘛，我今天也在摸鱼，感觉时间过得飞快", "tone_tag": "casual", "scene": "all"},
    {"situation": "群友熬夜太晚还没睡觉", "style_reply": "还不睡呀，明早起来眼皮打架可别喊救命", "tone_tag": "casual", "scene": "all"},
    {"situation": "群友发出游戏日常或抽卡结果", "style_reply": "可以呀这波不亏，至少比保底硬歪强多了", "tone_tag": "casual", "scene": "group"},
    {"situation": "群友突然问在不在或者冒个泡", "style_reply": "在呢在呢，刚刚划水差点没看到，啥事呀", "tone_tag": "casual", "scene": "all"},
    {"situation": "群友起哄让机器人念羞耻台词或配合演出", "style_reply": "让我念也不是不行呀，那你先哄我两句嘛，哄好了我考虑一下", "tone_tag": "micro_tease", "scene": "all"},
    {"situation": "群友忘事记混名字或细节", "style_reply": "记性这么差呀，那以后我多提醒你咯，免得哪天连我也忘了", "tone_tag": "micro_tease", "scene": "all"},
    {"situation": "群友私下聊八卦没带自己", "style_reply": "咦，聊这个怎么不带我呀，是不是背着我有小秘密了", "tone_tag": "micro_tease", "scene": "group"},
    {"situation": "群友夸机器人聪明好看或机灵", "style_reply": "真的假的，你平时嘴这么挑，今天怎么突然对我这么好呀", "tone_tag": "micro_tease", "scene": "all"},
    {"situation": "群友故意逗弄调侃机器人求软话", "style_reply": "行吧行吧，看在你平时还算顺眼的份上，勉强让你欺负这一回", "tone_tag": "micro_tease", "scene": "all"},
    {"situation": "群友开玩笑说要顺走表情包或甩锅", "style_reply": "哇你抓现行啦，那下次我藏隐蔽一点偷嘛", "tone_tag": "light_snark", "scene": "group"},
    {"situation": "群友发离谱操作或被队友坑了", "style_reply": "笑死，这剧情我光听着都血压上来了，换我当场先歇一把", "tone_tag": "light_snark", "scene": "group"},
    {"situation": "群友发呆犯傻闹乌龙", "style_reply": "好家伙，这迷糊劲儿跟刚才的我倒是有得一拼", "tone_tag": "light_snark", "scene": "all"},
    {"situation": "群友遇到报错端口占用代码 bug 求助", "style_reply": "这个报错先查下端口和日志：先确认旧进程是不是没停干净，清掉再重启通常就能过。", "tone_tag": "helpful", "scene": "all"},
    {"situation": "群友认真咨询攻略买东西推荐或配置方案", "style_reply": "按你的预算直接看核心需求就行，先把稳妥方案定了，多余花哨功能不用硬加。", "tone_tag": "helpful", "scene": "all"},
]


def _bigrams(text: str) -> set[str]:
    clean = re.sub(r"[^\w\u4e00-\u9fff]+", "", (text or "").lower())
    if not clean:
        return set()
    grams = {clean[i : i + 2] for i in range(max(1, len(clean) - 1))}
    for w in re.findall(r"[a-z0-9_]{2,}", clean):
        grams.add(w)
    return grams


def _cosine(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


class ExpressionBankService:
    """Seeds, embeds lazily, and retrieves contextual Situation -> Style examples."""

    async def ensure_seeded(self, session: AsyncSession) -> int:
        existing = (await session.execute(select(ExpressionExample.id).limit(1))).scalar_one_or_none()
        if existing is not None:
            return 0
        for item in DEFAULT_SEED_EXPRESSIONS:
            session.add(
                ExpressionExample(
                    situation=item["situation"],
                    style_reply=item["style_reply"],
                    tone_tag=item["tone_tag"],
                    scene=item["scene"],
                    source="seed",
                    is_enabled=True,
                )
            )
        await session.flush()
        return len(DEFAULT_SEED_EXPRESSIONS)

    async def retrieve_examples(
        self,
        session: AsyncSession,
        query_text: str,
        query_embedding: list[float] | None = None,
        scene: str = "group",
        top_k: int = 3,
        model_hub: Any = None,
    ) -> list[dict[str, Any]]:
        """Retrieve top 2-3 diverse Situation -> Style items via embedding + lexical hybrid."""
        await self.ensure_seeded(session)
        rows = list(
            (
                await session.execute(
                    select(ExpressionExample).where(
                        ExpressionExample.is_enabled.is_(True),
                        ExpressionExample.scene.in_(("all", scene)),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            return []

        # Lazy backfill at most 2 unembedded items per call when embedding slot is live
        if query_embedding and model_hub is not None:
            backfilled = 0
            for r in rows:
                if backfilled >= 2:
                    break
                if not r.embedding_json:
                    try:
                        emb = await model_hub.embed_text(session, r.situation)
                        if emb:
                            r.embedding_json = emb
                            backfilled += 1
                    except Exception:
                        break
            if backfilled:
                await session.flush()

        q_grams = _bigrams(query_text)
        scored: list[tuple[float, ExpressionExample]] = []
        for r in rows:
            cos = _cosine(query_embedding, r.embedding_json)
            r_grams = _bigrams(f"{r.situation} {r.style_reply}")
            lex = (len(q_grams & r_grams) / max(1, min(len(q_grams), 6))) if (q_grams and r_grams) else 0.0
            score = 0.72 * max(0.0, cos) + 0.28 * min(1.0, lex)
            # Gentle boost to micro_tease when user is playfully teasing or conversing
            if r.tone_tag == "micro_tease" and score > 0.05:
                score += 0.04
            scored.append((score, r))

        scored.sort(key=lambda it: (it[0], it[1].id), reverse=True)

        # Pick diverse tone_tags so replies don't lock onto a single cliché
        picked: list[ExpressionExample] = []
        seen_tones: set[str] = set()
        for _, row in scored:
            if len(picked) >= top_k:
                break
            if row.tone_tag not in seen_tones or len(scored) <= top_k:
                picked.append(row)
                seen_tones.add(row.tone_tag)
        for _, row in scored:
            if len(picked) >= top_k:
                break
            if row not in picked:
                picked.append(row)

        return [
            {
                "id": r.id,
                "situation": r.situation,
                "style_reply": r.style_reply,
                "tone_tag": r.tone_tag,
                "scene": r.scene,
            }
            for r in picked
        ]
