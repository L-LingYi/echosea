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
    {"situation": "群友下班加班吐槽累了没吃饭", "style_reply": "这么晚才熬完，快点口热的垫垫肚子", "tone_tag": "casual", "scene": "all"},
    {"situation": "群友纠结晚饭吃什么选择困难", "style_reply": "选离你最近不用排队的，先把饭吃上", "tone_tag": "casual", "scene": "all"},
    {"situation": "群友随便分享日常摸鱼或琐事", "style_reply": "听着挺舒服，今天时间过得真快", "tone_tag": "casual", "scene": "all"},
    {"situation": "群友熬夜太晚还没睡觉", "style_reply": "还不睡，明早起来眼皮打架可别喊救命", "tone_tag": "casual", "scene": "all"},
    {"situation": "群友发出游戏日常或抽卡结果", "style_reply": "这波不亏，比吃满保底强多了", "tone_tag": "casual", "scene": "group"},
    {"situation": "群友突然问在不在或者冒个泡", "style_reply": "在呢，刚刷屏差点没看到，啥事", "tone_tag": "casual", "scene": "all"},
    {"situation": "群友起哄让机器人念羞耻台词或配合演出", "style_reply": "想得挺美，先哄两句我再考虑", "tone_tag": "micro_tease", "scene": "all"},
    {"situation": "群友忘事记混名字或细节", "style_reply": "你这记性，哪天不会连我都忘了吧", "tone_tag": "micro_tease", "scene": "all"},
    {"situation": "群友私下聊八卦没带自己", "style_reply": "背着我聊啥呢，展开说说", "tone_tag": "micro_tease", "scene": "group"},
    {"situation": "群友夸机器人聪明好看或机灵", "style_reply": "难得听你夸一句，今天太阳打西边出来了", "tone_tag": "micro_tease", "scene": "all"},
    {"situation": "群友故意逗弄调侃机器人求软话", "style_reply": "差不多得了，这回先不跟你计较", "tone_tag": "micro_tease", "scene": "all"},
    {"situation": "群友开玩笑说要顺走表情包或甩锅", "style_reply": "抓现行了，下回我藏隐蔽点", "tone_tag": "light_snark", "scene": "group"},
    {"situation": "群友发离谱操作或被队友坑了", "style_reply": "离谱，这剧情看着都血压上来了，下把叫我帮你骂队友", "tone_tag": "light_snark", "scene": "group"},
    {"situation": "群友发呆犯傻闹乌龙", "style_reply": "这迷糊劲儿绝了，幸好有我盯着你", "tone_tag": "light_snark", "scene": "all"},
    {"situation": "群友遇到报错端口占用代码 bug 求助", "style_reply": "先看下端口和日志，把旧进程清干净再重启一般就能起。", "tone_tag": "helpful", "scene": "all"},
    {"situation": "群友认真咨询攻略买东西推荐或配置方案", "style_reply": "直接按核心需求和预算选稳妥的，花哨功能没必要硬加。", "tone_tag": "helpful", "scene": "all"},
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
            src = getattr(r, "source", "")
            # Only boost group_learned when it has real semantic/lexical overlap; penalize unrelated group quotes
            if src == "group_learned":
                if score >= 0.18:
                    score += 0.05
                elif score < 0.15:
                    score -= 0.10
            elif r.tone_tag == "micro_tease" and score > 0.05:
                score += 0.03
            scored.append((score, r))

        scored.sort(
            key=lambda it: (
                round(it[0], 4),
                1 if getattr(it[1], "source", "") != "group_learned" else 0,
                -int(it[1].usage_count or 0),
                int(it[1].id or 0),
            ),
            reverse=True,
        )

        # Pick diverse tone_tags so replies don't lock onto a single cliché
        picked: list[tuple[float, ExpressionExample]] = []
        seen_tones: set[str] = set()
        for sc, row in scored:
            if len(picked) >= top_k:
                break
            if row.tone_tag not in seen_tones or len(scored) <= top_k:
                picked.append((sc, row))
                seen_tones.add(row.tone_tag)
        for sc, row in scored:
            if len(picked) >= top_k:
                break
            if all(row is not p_row for _, p_row in picked):
                picked.append((sc, row))

        if picked and picked[0][0] >= 0.12:
            picked[0][1].usage_count = int(picked[0][1].usage_count or 0) + 1
            await session.flush()

        return [
            {
                "id": r.id,
                "situation": r.situation,
                "style_reply": r.style_reply,
                "tone_tag": r.tone_tag,
                "scene": r.scene,
            }
            for _, r in picked
        ]
