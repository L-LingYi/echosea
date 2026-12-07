"""Five-Layer Deep Memory Service with Ambient Memory & SQL-Enforced Public/Private Semi-Isolation.

Layers:
- L1 Working Memory: recent verbatim turns + 30-min Group->DM context bridge.
- L2 Ambient Memory: silent/downweighted group messages stored & distilled into rolling 1-2h digests.
- L3 Episodic Memory: shared experiences & milestones (scoped to public_group / private_dm / self).
- L4 Acquaintance Cards & Expression Bank: public_profile vs. private_profile strictly isolated in group chats.
- L5 Self Life Memory: energy, mood, current activity, diary.
Plus: One-Click Forget (Blind Spot #4) cascading across messages, summaries, episodes, and profiles.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, delete, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.multimodal_service import MultimodalService
from app.core.profile_schema import normalize_profile, relationship_tier
from app.models.db import (
    AmbientSummary,
    ChatMessage,
    GroupExpression,
    MemoryEpisode,
    QQIdentity,
    ScheduledFollowup,
    SelfLifeState,
)
from app.models.schemas import GatekeeperDecision, MessageEnvelope


class MemoryService:
    def __init__(self, dm_bridge_window_minutes: int = 30) -> None:
        self.dm_bridge_window_minutes = dm_bridge_window_minutes

    async def record_message(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        decision: GatekeeperDecision,
    ) -> ChatMessage:
        """Persist every message (both replied and ambient silent streams)."""
        msg = ChatMessage(
            message_id=envelope.message_id,
            scene=envelope.scene,
            group_id=envelope.group_id,
            peer_qq=envelope.sender_qq if envelope.scene == "private" else None,
            sender_qq=envelope.sender_qq,
            sender_display_name=envelope.display_name,
            raw_text=envelope.raw_text,
            expanded_reply_text=envelope.expanded_reply_text,
            mentioned_qqs=envelope.mentioned_qqs,
            media_meta=envelope.media_meta,
            gatekeeper_decision=decision.action,
            gatekeeper_score=decision.score,
            is_recalled=(decision.action == "blocked_recall"),
            is_ambient_only=(decision.action == "silent"),
        )
        session.add(msg)
        await session.flush()
        return msg

    async def mark_message_recalled(self, session: AsyncSession, message_id: str) -> int:
        stmt = select(ChatMessage).where(ChatMessage.message_id == message_id)
        res = await session.execute(stmt)
        msgs = list(res.scalars().all())
        for m in msgs:
            m.is_recalled = True
        await session.flush()
        return len(msgs)

    _AMBIENT_STOPWORDS = frozenset(
        {
            "什么", "怎么", "这个", "那个", "不是", "可以", "应该", "就是", "还是", "觉得",
            "因为", "所以", "如果", "真的", "大家", "自己", "我们", "你们", "他们", "没有",
            "知道", "现在", "今天", "明天", "昨天", "一下", "有点", "确实", "哈哈", "哈哈哈",
            "表情", "图片", "表情包", "qq表情", "http", "https", "www", "com", "cn",
        }
    )

    _PROMPT_BOILERPLATE_CUES = ("基础要求", "构图与镜头", "人物姿势", "参考图一")

    @classmethod
    def _extract_ambient_topics(cls, lines: list[str], max_topics: int = 5) -> list[str]:
        from collections import Counter

        counts: Counter[str] = Counter()
        for ln in lines:
            # Strip sender prefix and media bracket placeholders
            body = ln.split(":", 1)[1] if ":" in ln else ln
            body = body.strip()
            if len(body) > 160 or any(cue in body for cue in cls._PROMPT_BOILERPLATE_CUES):
                continue
            body = re.sub(r"\[[^\]]{1,60}\]", " ", body).lower()
            line_tokens: set[str] = set(re.findall(r"[a-z0-9_]{2,12}|[\u4e00-\u9fff]{2,6}", body))
            for run in re.findall(r"[\u4e00-\u9fff]{4,}", body):
                for i in range(len(run) - 1):
                    sub2 = run[i : i + 2]
                    if sub2 not in cls._AMBIENT_STOPWORDS:
                        line_tokens.add(sub2)
            for tok in line_tokens:
                if tok in cls._AMBIENT_STOPWORDS or tok.isdigit():
                    continue
                counts[tok] += 1
        topics = [tok for tok, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], -len(kv[0]), kv[0])) if cnt >= 2]
        return topics[:max_topics]

    async def build_ambient_summary(
        self,
        session: AsyncSession,
        group_id: int,
        hours: int = 2,
        summarizer: Any = None,
    ) -> AmbientSummary | None:
        """Distill recent silent/group messages into an L2 Ambient Rolling Summary."""
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=hours)
        stmt = (
            select(ChatMessage)
            .where(
                ChatMessage.scene == "group",
                ChatMessage.group_id == group_id,
                ChatMessage.is_recalled.is_(False),
                ChatMessage.created_at >= cutoff,
            )
            .order_by(ChatMessage.created_at.asc())
            .limit(80)
        )
        res = await session.execute(stmt)
        msgs = list(res.scalars().all())
        if not msgs:
            return None

        participants = sorted({m.sender_qq for m in msgs if m.gatekeeper_decision != "bot_reply"})
        url_desc_map = await MultimodalService.resolve_media_hints_map(session, [m.media_meta for m in msgs])
        lines: list[str] = []
        human_lines: list[str] = []
        for m in msgs:
            txt_part = (m.raw_text or "").strip()
            media_part = MultimodalService.format_media_placeholder(m.media_meta, url_desc_map)
            combined = " ".join(p for p in (txt_part, media_part) if p)
            if combined:
                entry = f"{m.sender_display_name}: {combined}"
                lines.append(entry)
                if m.gatekeeper_decision != "bot_reply":
                    human_lines.append(entry)
        if not lines:
            return None

        topics = self._extract_ambient_topics(human_lines or lines, max_topics=5)
        summary_text: str | None = None
        if summarizer is not None:
            summary_text = await summarizer(lines)
        if not summary_text:
            # Deterministic lightweight extractive summary when no reflection LLM is configured
            clean_lines = [
                item for item in lines
                if len(item) <= 160 and not any(cue in item for cue in self._PROMPT_BOILERPLATE_CUES)
            ] or lines
            snippet_parts: list[str] = []
            char_budget = 0
            for item in reversed(clean_lines[-8:]):
                clipped = item[:80]
                if snippet_parts and char_budget + len(clipped) + 3 > 300:
                    break
                snippet_parts.append(clipped)
                char_budget += len(clipped) + 3
            snippet = " | ".join(reversed(snippet_parts))
            topic_prefix = f"热点词：{'、'.join(topics)}。" if topics else ""
            summary_text = f"近{hours}小时群内共 {len(msgs)} 条消息，活跃 {len(participants)} 人。{topic_prefix}近期讨论片段：{snippet}"

        summary = AmbientSummary(
            group_id=group_id,
            window_start=msgs[0].created_at,
            window_end=msgs[-1].created_at,
            summary_text=summary_text,
            active_participants=participants,
            topics=topics,
            message_count=len(msgs),
        )
        session.add(summary)
        await session.flush()
        return summary

    @staticmethod
    def _tokenize_for_recall(text: str) -> set[str]:
        """Extract word tokens and CJK 2-grams for lightweight language-agnostic lexical scoring."""
        clean = (text or "").strip().lower()
        if not clean:
            return set()
        tokens = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", clean))
        cjk_runs = re.findall(r"[\u4e00-\u9fff]+", clean)
        for run in cjk_runs:
            if len(run) == 1:
                tokens.add(run)
            else:
                for i in range(len(run) - 1):
                    tokens.add(run[i : i + 2])
        return tokens

    @staticmethod
    def _compute_actr_activation(
        ep: Any,
        now_utc: datetime,
        decay_d: float = 0.5,
    ) -> float:
        """Compute ACT-R base-level activation mapped to (0, 1) via spaced repetition timestamps."""
        now_ts = (now_utc.replace(tzinfo=timezone.utc) if now_utc.tzinfo is None else now_utc).timestamp()
        access_ts: list[float] = []

        created_dt = getattr(ep, "created_at", None) or now_utc
        if created_dt.tzinfo is None:
            created_dt = created_dt.replace(tzinfo=timezone.utc)
        access_ts.append(created_dt.timestamp())

        raw_ts_list = getattr(ep, "recall_timestamps", None) or []
        valid_ts = [float(x) for x in raw_ts_list if isinstance(x, (int, float)) and 0 < float(x) <= now_ts]
        if valid_ts:
            access_ts.extend(valid_ts)
        else:
            last_rc = getattr(ep, "last_recalled_at", None)
            if last_rc is not None:
                if last_rc.tzinfo is None:
                    last_rc = last_rc.replace(tzinfo=timezone.utc)
                lts = last_rc.timestamp()
                if 0 < lts <= now_ts:
                    access_ts.append(lts)

        power_sum = 0.0
        for ts in access_ts:
            t_h = max(0.5, (now_ts - ts) / 3600.0)
            power_sum += t_h ** (-decay_d)
        base_level = math.log(max(1e-9, power_sum))
        return 1.0 / (1.0 + math.exp(-(base_level + 1.5)))

    @staticmethod
    def _cosine_similarity(vec_a: list[float] | None, vec_b: list[float] | None) -> float:
        if not vec_a or not vec_b or len(vec_a) != len(vec_b):
            return 0.0
        dot = sum(float(a) * float(b) for a, b in zip(vec_a, vec_b))
        na = math.sqrt(sum(float(a) * float(a) for a in vec_a))
        nb = math.sqrt(sum(float(b) * float(b) for b in vec_b))
        if na <= 1e-12 or nb <= 1e-12:
            return 0.0
        return dot / (na * nb)

    def _hybrid_rank_episodes(
        self,
        candidates: list[MemoryEpisode],
        query_text: str,
        query_embedding: list[float] | None,
        pg_fts_ranks: dict[int, float] | None,
        limit: int,
        pg_vec_sims: dict[int, float] | None = None,
        current_valence: float | None = None,
        sender_qq: int | None = None,
        mentioned_qqs: set[int] | None = None,
        scene: str = "group",
        min_vec_sim: float = 0.56,
        strict_relevance: bool = True,
    ) -> list[MemoryEpisode]:
        """Emotion-Attended Reciprocal Rank Fusion (EASM-RRF) across lexical match, vector similarity,
        importance, recency, emotional salience, and mood-congruent resonance."""
        if not candidates:
            return []
        q_tokens = self._tokenize_for_recall(query_text)
        now_utc = datetime.now(timezone.utc)

        scored: list[tuple[int, float, float, float, float, float, float]] = []
        for idx, ep in enumerate(candidates):
            doc_tokens = self._tokenize_for_recall(f"{ep.title} {ep.content}")
            overlap = (len(q_tokens & doc_tokens) / max(1, len(q_tokens))) if q_tokens else 0.0
            pg_bonus = (pg_fts_ranks or {}).get(ep.id, 0.0)
            lex = overlap + pg_bonus
            vec = (pg_vec_sims or {}).get(ep.id, 0.0)
            if vec <= 0.0 and query_embedding:
                vec = self._cosine_similarity(query_embedding, ep.embedding_json)
            imp = float(ep.importance or 0.5)
            actr = self._compute_actr_activation(ep, now_utc)
            salience = max(0.0, min(1.0, float(getattr(ep, "emotional_salience", 0.0) or 0.0)))
            ep_val = max(-1.0, min(1.0, float(getattr(ep, "emotion_valence", 0.0) or 0.0)))
            congruence = 0.0
            if current_valence is not None and abs(current_valence) >= 0.15 and abs(ep_val) >= 0.15:
                prod = ep_val * float(current_valence)
                if prod > 0:
                    congruence = min(1.0, prod * (0.5 + 0.5 * salience))
            scored.append((idx, lex, vec, imp, actr, salience, congruence))

        rrf: dict[int, float] = {i: 0.0 for i in range(len(candidates))}
        k = 60.0

        # Lexical rank (only contributes when lexical hit > 0)
        lex_hits = [s for s in scored if s[1] > 0.0]
        for rank, (idx, *_) in enumerate(sorted(lex_hits, key=lambda x: x[1], reverse=True), start=1):
            rrf[idx] += 2.2 / (k + rank)

        # Vector similarity rank (only contributes when positive similarity)
        if query_embedding or pg_vec_sims:
            vec_hits = [s for s in scored if s[2] > 0.0]
            for rank, (idx, *_) in enumerate(sorted(vec_hits, key=lambda x: x[2], reverse=True), start=1):
                rrf[idx] += 2.0 / (k + rank)

        # Importance and recency prior
        for rank, (idx, *_) in enumerate(sorted(scored, key=lambda x: x[3], reverse=True), start=1):
            rrf[idx] += 1.0 / (k + rank)
        for rank, (idx, *_) in enumerate(sorted(scored, key=lambda x: x[4], reverse=True), start=1):
            rrf[idx] += 0.6 / (k + rank)

        # EASM: emotional salience prior & mood-congruent recall resonance
        sal_hits = [s for s in scored if s[5] >= 0.35]
        for rank, (idx, *_) in enumerate(sorted(sal_hits, key=lambda x: x[5], reverse=True), start=1):
            rrf[idx] += 0.7 / (k + rank)
        cong_hits = [s for s in scored if s[6] > 0.0]
        for rank, (idx, *_) in enumerate(sorted(cong_hits, key=lambda x: x[6], reverse=True), start=1):
            rrf[idx] += 0.5 / (k + rank)

        # v2.4.0 Relevance-Gated Entity-Aware RRF + Exposure Decay
        m_qqs = mentioned_qqs or set()
        entity_allowed: dict[int, bool] = {}
        for idx, lex, vec, *_ in scored:
            ep = candidates[idx]
            # Exposure Decay: recent recall cooldown + recall_count saturation penalty
            cooldown = 1.0
            last_rc = ep.last_recalled_at
            if last_rc is not None:
                if last_rc.tzinfo is None:
                    last_rc = last_rc.replace(tzinfo=timezone.utc)
                hours_since = (now_utc - last_rc).total_seconds() / 3600.0
                if hours_since < 1.0 and lex < 0.45 and vec < 0.72:
                    cooldown = 0.25
                elif hours_since < 6.0 and lex < 0.35 and vec < 0.68:
                    cooldown = 0.50
                elif hours_since < 18.0 and lex < 0.35 and vec < 0.58:
                    cooldown = 0.72
            rc = int(getattr(ep, "recall_count", 0) or 0)
            sat = 1.0 / (1.0 + 0.08 * max(0, rc - 3))

            # Entity-Affinity Weighting (group scene cross-user isolation)
            entity_factor = 1.0
            allowed = True
            if scene == "group" and sender_qq is not None:
                ep_subj = getattr(ep, "subject_qq", None) or ep.qq_id
                ep_parts = set(int(x) for x in (getattr(ep, "participant_qqs", None) or []) if x)
                if ep_subj == sender_qq:
                    entity_factor = 1.0
                elif ep.qq_id == sender_qq or sender_qq in ep_parts:
                    entity_factor = 0.88
                elif m_qqs and (ep_subj in m_qqs or ep.qq_id in m_qqs or bool(ep_parts & m_qqs)):
                    entity_factor = 0.95
                else:
                    # Purely another group member's episode: only allow on strong lexical/semantic match
                    if lex >= 0.30 or vec >= 0.70 or bool(ep.is_anniversary):
                        entity_factor = 0.65
                    else:
                        allowed = False
            entity_allowed[idx] = allowed
            rrf[idx] *= entity_factor * cooldown * sat

        # Strict Relevance Floor: never pad with irrelevant high-importance episodes
        relevant_flags = [
            entity_allowed.get(s[0], True)
            and (
                (s[1] > 0.0)
                or (s[2] >= min_vec_sim)
                or bool(candidates[s[0]].is_anniversary)
                or (s[6] >= 0.35 and s[5] >= 0.75 and s[2] >= 0.45)
            )
            for s in scored
        ]
        ranked_indices = sorted(range(len(candidates)), key=lambda i: rrf[i], reverse=True)
        if q_tokens or query_embedding or pg_vec_sims:
            relevant_indices = [i for i in ranked_indices if relevant_flags[i]]
            if relevant_indices or strict_relevance:
                return [candidates[i] for i in relevant_indices[:limit]]
        allowed_default = [i for i in ranked_indices if entity_allowed.get(i, True)]
        return [candidates[i] for i in allowed_default[:limit]]

    async def reinforce_episodes(self, session: AsyncSession, episode_ids: list[int]) -> int:
        """Strengthen recalled L3 episodes when they contribute to positive social engagement."""
        unique_ids = [int(eid) for eid in dict.fromkeys(episode_ids or []) if eid]
        if not unique_ids:
            return 0
        now_utc = datetime.now(timezone.utc)
        now_ts = round(now_utc.timestamp(), 2)
        rows = list((await session.execute(select(MemoryEpisode).where(MemoryEpisode.id.in_(unique_ids)))).scalars().all())
        for ep in rows:
            prev_rc = ep.last_recalled_at
            if prev_rc is not None and prev_rc.tzinfo is None:
                prev_rc = prev_rc.replace(tzinfo=timezone.utc)
            ep.recall_count = int(ep.recall_count or 0) + 1
            ep.last_recalled_at = now_utc
            ts_list = [float(x) for x in (getattr(ep, "recall_timestamps", None) or []) if isinstance(x, (int, float))]
            if not ts_list or (now_ts - ts_list[-1]) >= 60.0:
                ts_list.append(now_ts)
                ep.recall_timestamps = ts_list[-16:]
            if prev_rc is None or (now_utc - prev_rc).total_seconds() >= 21600.0:
                ep.importance = min(0.95, round(float(ep.importance or 0.5) + 0.03, 4))
            ep.is_archived = False
        await session.flush()
        return len(rows)

    async def metabolize_episodes(
        self,
        session: AsyncSession,
        archive_after_days: int = 30,
        now_utc: datetime | None = None,
    ) -> dict[str, int]:
        """Decay unhit non-anniversary L3 episodes older than 30 days and archive low-importance ones (never delete)."""
        now = now_utc or datetime.now(timezone.utc)
        cutoff = now - timedelta(days=max(1, archive_after_days))
        stmt = select(MemoryEpisode).where(
            MemoryEpisode.is_anniversary.is_(False),
            MemoryEpisode.is_archived.is_(False),
        )
        rows = list((await session.execute(stmt)).scalars().all())
        decayed = 0
        archived = 0
        for ep in rows:
            ref_dt = ep.last_recalled_at or ep.created_at
            if ref_dt.tzinfo is None:
                ref_dt = ref_dt.replace(tzinfo=timezone.utc)
            if ref_dt > cutoff:
                continue
            sal = float(getattr(ep, "emotional_salience", 0.0) or 0.0)
            decay_factor = 0.88 if sal >= 0.7 else 0.75
            ep.importance = max(0.05, round(float(ep.importance or 0.5) * decay_factor, 4))
            decayed += 1
            actr = self._compute_actr_activation(ep, now)
            if (
                ep.importance <= 0.35
                or (int(ep.recall_count or 0) == 0 and ep.importance <= 0.50)
                or (actr < 0.18 and ep.importance < 0.65 and sal < 0.7)
            ):
                ep.is_archived = True
                archived += 1
        await session.flush()
        return {"decayed": decayed, "archived": archived}

    @staticmethod
    def _classify_memory_clarity(ep: Any, now_utc: datetime) -> str:
        """Fuzzy-Trace Theory + Flashbulb Memory clarity tier: vivid | impression | fuzzy_gist."""
        if bool(getattr(ep, "is_anniversary", False)):
            return "vivid"
        sal = float(getattr(ep, "emotional_salience", 0.0) or 0.0)
        if sal >= 0.70:
            return "vivid"
        created = getattr(ep, "created_at", None) or now_utc
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (now_utc - created).total_seconds() / 86400.0)
        if age_days <= 3.0:
            return "vivid"
        if age_days <= 14.0:
            return "impression"
        return "fuzzy_gist"

    def _spread_associative_recall(
        self,
        primary: list[MemoryEpisode],
        candidates: list[MemoryEpisode],
        now_utc: datetime,
        sender_qq: int | None = None,
        mentioned_qqs: set[int] | None = None,
        scene: str = "group",
    ) -> MemoryEpisode | None:
        """A-MEM / HippoRAG-lite 1-hop associative spread over already-fetched candidates (0 extra DB queries)."""
        if not primary or len(candidates) <= len(primary):
            return None
        picked_ids = {ep.id for ep in primary}
        seed = primary[0]
        seed_tokens = {
            t for t in self._tokenize_for_recall(f"{seed.title} {seed.content}")
            if len(t) >= 2 and t not in self._AMBIENT_STOPWORDS
        }
        if not seed_tokens:
            return None
        best_ep: MemoryEpisode | None = None
        best_overlap = 0
        m_qqs = mentioned_qqs or set()
        for cand in candidates:
            if cand.id in picked_ids:
                continue
            if scene == "group" and sender_qq is not None:
                c_subj = getattr(cand, "subject_qq", None) or cand.qq_id
                c_parts = set(int(x) for x in (getattr(cand, "participant_qqs", None) or []) if x)
                if (
                    c_subj != sender_qq
                    and cand.qq_id != sender_qq
                    and sender_qq not in c_parts
                    and not (m_qqs and (c_subj in m_qqs or cand.qq_id in m_qqs or bool(c_parts & m_qqs)))
                ):
                    continue
            last_rc = getattr(cand, "last_recalled_at", None)
            if last_rc is not None:
                if last_rc.tzinfo is None:
                    last_rc = last_rc.replace(tzinfo=timezone.utc)
                if (now_utc - last_rc).total_seconds() < 21600.0:
                    continue
            cand_tokens = {
                t for t in self._tokenize_for_recall(f"{cand.title} {cand.content}")
                if len(t) >= 2 and t not in self._AMBIENT_STOPWORDS
            }
            shared = len(seed_tokens & cand_tokens)
            if shared >= 2 and shared > best_overlap:
                best_overlap = shared
                best_ep = cand
        return best_ep

    async def assemble_context(
        self,
        session: AsyncSession,
        scene: str,
        sender_qq: int,
        group_id: int | None = None,
        working_limit: int = 16,
        query_text: str = "",
        query_embedding: list[float] | None = None,
        current_valence: float | None = None,
        mentioned_qqs: list[int] | None = None,
    ) -> dict[str, Any]:
        """Retrieve all 5 memory layers with STRICT SQL-level public/private semi-isolation.

        CRITICAL PRIVACY INVARIANT:
        - When scene == 'group': NEVER include sender's private_profile or any 'private_dm' episodes!
        - When scene == 'private': include both public_profile and private_profile, private_dm episodes,
          AND bridge recent group messages from this user within the last 30 minutes (L1 Group->DM bridge).
        """
        # L1 Working Memory
        if scene == "group":
            l1_stmt = (
                select(ChatMessage)
                .where(
                    ChatMessage.scene == "group",
                    ChatMessage.group_id == group_id,
                    ChatMessage.is_recalled.is_(False),
                )
                .order_by(ChatMessage.created_at.desc())
                .limit(working_limit)
            )
            l1_msgs = list(reversed((await session.execute(l1_stmt)).scalars().all()))
            group_bridge_msgs: list[ChatMessage] = []
        else:
            l1_stmt = (
                select(ChatMessage)
                .where(
                    ChatMessage.scene == "private",
                    or_(ChatMessage.peer_qq == sender_qq, ChatMessage.sender_qq == sender_qq),
                    ChatMessage.is_recalled.is_(False),
                )
                .order_by(ChatMessage.created_at.desc())
                .limit(working_limit)
            )
            l1_msgs = list(reversed((await session.execute(l1_stmt)).scalars().all()))

            # 30-minute Group -> DM context continuity bridge
            bridge_cutoff = datetime.now(timezone.utc) - timedelta(minutes=self.dm_bridge_window_minutes)
            bridge_stmt = (
                select(ChatMessage)
                .where(
                    ChatMessage.scene == "group",
                    ChatMessage.sender_qq == sender_qq,
                    ChatMessage.is_recalled.is_(False),
                    ChatMessage.created_at >= bridge_cutoff,
                )
                .order_by(ChatMessage.created_at.desc())
                .limit(6)
            )
            group_bridge_msgs = list(reversed((await session.execute(bridge_stmt)).scalars().all()))

        # L2 Ambient Rolling Summaries (group only, bounded to last 24h)
        ambient_summaries: list[str] = []
        if scene == "group" and group_id is not None:
            amb_cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
            amb_stmt = (
                select(AmbientSummary)
                .where(AmbientSummary.group_id == group_id, AmbientSummary.window_end >= amb_cutoff)
                .order_by(AmbientSummary.window_end.desc())
                .limit(2)
            )
            ambient_summaries = [s.summary_text for s in (await session.execute(amb_stmt)).scalars().all()]

        # L3 Episodic Memory (SQL-enforced 4-tier contextual privacy: L0/L1/L2/L3 + Hybrid RRF recall)
        clean_query = (query_text or "").strip()
        ep_limit = (4 if scene == "group" else 6) if (clean_query or query_embedding) else (2 if scene == "group" else 4)
        iso_filter = (
            and_(
                MemoryEpisode.is_archived.is_(False),
                MemoryEpisode.invalidated_at.is_(None),
                MemoryEpisode.scope == "public_group",
                or_(MemoryEpisode.group_id == group_id, MemoryEpisode.qq_id == sender_qq),
            )
            if scene == "group"
            else and_(
                MemoryEpisode.is_archived.is_(False),
                MemoryEpisode.invalidated_at.is_(None),
                or_(
                    and_(MemoryEpisode.scope == "private_dm", MemoryEpisode.qq_id == sender_qq),
                    and_(MemoryEpisode.scope == "public_group", MemoryEpisode.qq_id == sender_qq),
                ),
            )
        )
        recall_mode = "default"
        candidate_count = 0
        if clean_query or query_embedding:
            recall_mode = "hybrid"
            cand_stmt = (
                select(MemoryEpisode)
                .where(iso_filter)
                .order_by(MemoryEpisode.importance.desc(), MemoryEpisode.created_at.desc())
                .limit(50)
            )
            candidates = list((await session.execute(cand_stmt)).scalars().all())
            pg_fts_ranks: dict[int, float] = {}
            pg_vec_sims: dict[int, float] = {}
            bind = session.get_bind() if hasattr(session, "get_bind") else None
            dialect_name = getattr(getattr(bind, "dialect", None), "name", "")
            if dialect_name == "postgresql" and clean_query and candidates:
                try:
                    fts_sql = select(
                        MemoryEpisode.id,
                        text("ts_rank_cd(tsv, websearch_to_tsquery('simple', :q)) AS fts_rank").bindparams(q=clean_query),
                    ).where(iso_filter, text("tsv @@ websearch_to_tsquery('simple', :q)").bindparams(q=clean_query))
                    for eid, rnk in (await session.execute(fts_sql)).all():
                        pg_fts_ranks[int(eid)] = float(rnk or 0.0)
                except Exception:
                    pg_fts_ranks = {}
            if dialect_name == "postgresql" and query_embedding and len(query_embedding) == 1024 and candidates:
                try:
                    vec_literal = "[" + ",".join(f"{float(v):.6f}" for v in query_embedding) + "]"
                    vec_sql = select(
                        MemoryEpisode.id,
                        text("1.0 - (embedding <=> CAST(:qv AS vector)) AS vec_sim").bindparams(qv=vec_literal),
                    ).where(iso_filter, text("embedding IS NOT NULL"))
                    for eid, sim in (await session.execute(vec_sql)).all():
                        if sim is not None:
                            pg_vec_sims[int(eid)] = float(sim)
                except Exception:
                    pg_vec_sims = {}
            candidate_count = len(candidates)
            mentioned_set = {int(q) for q in (mentioned_qqs or []) if q}
            episodes = self._hybrid_rank_episodes(
                candidates,
                clean_query,
                query_embedding,
                pg_fts_ranks,
                ep_limit,
                pg_vec_sims=pg_vec_sims,
                current_valence=current_valence,
                sender_qq=sender_qq,
                mentioned_qqs=mentioned_set,
                scene=scene,
            )
            assoc_ep = self._spread_associative_recall(
                episodes,
                candidates,
                datetime.now(timezone.utc),
                sender_qq=sender_qq,
                mentioned_qqs=mentioned_set,
                scene=scene,
            )
            associative_ids = {assoc_ep.id} if assoc_ep is not None else set()
            if assoc_ep is not None:
                episodes = [*episodes, assoc_ep]
        else:
            ep_stmt = (
                select(MemoryEpisode)
                .where(iso_filter)
                .order_by(MemoryEpisode.importance.desc(), MemoryEpisode.created_at.desc())
                .limit(ep_limit)
            )
            episodes = list((await session.execute(ep_stmt)).scalars().all())
            candidate_count = len(episodes)
            associative_ids = set()

        # L3 Contextual Privacy tiers (L0 background daily + L1 existence-only tease) strictly EXCLUDING L2 at SQL level
        contextual_l0: list[dict[str, Any]] = []
        contextual_l1: list[dict[str, Any]] = []
        if scene == "group":
            ctx_stmt = (
                select(MemoryEpisode)
                .where(
                    MemoryEpisode.is_archived.is_(False),
                    MemoryEpisode.invalidated_at.is_(None),
                    MemoryEpisode.scope == "private_dm",
                    MemoryEpisode.qq_id == sender_qq,
                    MemoryEpisode.privacy_tier.in_(("L0", "L1")),
                )
                .order_by(MemoryEpisode.importance.desc(), MemoryEpisode.created_at.desc())
                .limit(12)
            )
            ctx_rows = list((await session.execute(ctx_stmt)).scalars().all())
            l0_rows = [ep for ep in ctx_rows if ep.privacy_tier == "L0"]
            if l0_rows:
                ranked_l0 = self._hybrid_rank_episodes(l0_rows, clean_query, query_embedding, None, limit=2, strict_relevance=False)
                for ep in ranked_l0:
                    contextual_l0.append(
                        {
                            "id": ep.id,
                            "title": ep.title,
                            "content": ep.content[:140],
                            "created_at": ep.created_at.isoformat() if ep.created_at else None,
                        }
                    )

            l1_rows = [ep for ep in ctx_rows if ep.privacy_tier == "L1"]
            if l1_rows and clean_query:
                secret_cues = ("秘密", "私聊", "小声", "偷偷", "答应", "约定", "吐槽", "说过", "啥事", "小秘密")
                q_toks = self._tokenize_for_recall(clean_query)
                asks_secret = any(cue in clean_query for cue in secret_cues)
                for ep in l1_rows:
                    summary_txt = (ep.privacy_summary or "").strip() or f"与「{ep.title[:20]}」有关的私下小事"
                    ep_toks = self._tokenize_for_recall(f"{ep.title} {summary_txt}")
                    if asks_secret or (q_toks and (q_toks & ep_toks)):
                        # NEVER inject raw ep.content for L1! Only existence summary.
                        contextual_l1.append({"id": ep.id, "title": ep.title, "summary": summary_txt[:120]})
                        if len(contextual_l1) >= 2:
                            break

        # L4 Acquaintance Card (Strict Semi-Isolation) & Approved Group Expressions
        identity = await session.get(QQIdentity, sender_qq)
        acquaintance_card: dict[str, Any] = {}
        if identity is not None:
            tier_key, tier_label = relationship_tier(identity.relationship_level)
            acquaintance_card = {
                "qq_id": identity.qq_id,
                "nickname": identity.nickname,
                "known_names": identity.known_names,
                "relationship_level": identity.relationship_level,
                "relationship_tier": tier_key,
                "relationship_tier_label": tier_label,
                "public_profile": identity.public_profile,
            }
            if scene == "private":
                # ONLY expose private_profile in private DM!
                acquaintance_card["private_profile"] = identity.private_profile

        approved_slang: list[dict[str, str]] = []
        if scene == "group" and group_id is not None:
            slang_stmt = (
                select(GroupExpression)
                .where(GroupExpression.group_id == group_id, GroupExpression.status == "approved")
                .order_by(GroupExpression.usage_count.desc())
                .limit(30)
            )
            raw_slang = list((await session.execute(slang_stmt)).scalars().all())
            recent_texts = [t for t in (clean_query, *[str(m.raw_text or "") for m in l1_msgs[-8:]]) if t]
            matched_slang: list[GroupExpression] = []
            other_slang: list[GroupExpression] = []
            for e in raw_slang:
                ph = (e.phrase or "").strip()
                if ph and any(ph in rt for rt in recent_texts):
                    matched_slang.append(e)
                else:
                    other_slang.append(e)
            approved_slang = [
                {"phrase": e.phrase, "meaning": e.meaning, "origin": str(getattr(e, "origin", "") or "")}
                for e in [*matched_slang, *other_slang][:8]
            ]

        # L3 Pending Followups & L5 Self Memories (consistent bot identity across chats)
        l3_pending_followups = await self.get_due_inline_followups(session, sender_qq, scene)
        l5_self_memories: list[dict[str, Any]] = []
        if clean_query:
            self_stmt = (
                select(MemoryEpisode)
                .where(
                    MemoryEpisode.scope == "self",
                    MemoryEpisode.is_archived.is_(False),
                    MemoryEpisode.invalidated_at.is_(None),
                )
                .order_by(MemoryEpisode.importance.desc(), MemoryEpisode.created_at.desc())
                .limit(30)
            )
            self_rows = list((await session.execute(self_stmt)).scalars().all())
            if self_rows:
                ranked_self = self._hybrid_rank_episodes(
                    self_rows,
                    clean_query,
                    query_embedding,
                    None,
                    limit=2,
                    scene="private",
                    strict_relevance=True,
                )
                l5_self_memories = [
                    {
                        "id": ep.id,
                        "title": ep.title,
                        "content": ep.content,
                        "created_at": ep.created_at.isoformat() if ep.created_at else None,
                    }
                    for ep in ranked_self
                ]

        # L5 Self Life State
        life_stmt = select(SelfLifeState).order_by(SelfLifeState.recorded_at.desc()).limit(1)
        life_state = (await session.execute(life_stmt)).scalar_one_or_none()
        self_state = (
            {
                "energy_level": life_state.energy_level,
                "mood": life_state.mood,
                "current_activity": life_state.current_activity,
                "diary_entry": life_state.diary_entry,
            }
            if life_state
            else {"energy_level": 80, "mood": "relaxed", "current_activity": "摸鱼看群", "diary_entry": ""}
        )

        url_desc_map = await MultimodalService.resolve_media_hints_map(
            session, [m.media_meta for m in l1_msgs]
        )

        l1_mentioned_qqs: set[int] = set()
        for m in l1_msgs:
            for q in (getattr(m, "mentioned_qqs", None) or []):
                if q:
                    l1_mentioned_qqs.add(int(q))

        ep_subj_qqs = {
            int(getattr(ep, "subject_qq", None) or ep.qq_id)
            for ep in episodes
            if (getattr(ep, "subject_qq", None) or ep.qq_id) is not None
        }
        ep_subject_names: dict[int, str] = {}
        l1_mention_names: dict[int, str] = {}
        lookup_qqs = ep_subj_qqs | l1_mentioned_qqs
        if lookup_qqs:
            subj_rows = (
                await session.execute(select(QQIdentity).where(QQIdentity.qq_id.in_(lookup_qqs)))
            ).scalars().all()
            gid_key = str(group_id) if group_id is not None else ""
            for row in subj_rows:
                qid = int(row.qq_id)
                ep_subject_names[qid] = str(row.nickname or "").strip()
                cards = row.group_cards if isinstance(row.group_cards, dict) else {}
                card_name = str(cards.get(gid_key) or "").strip() if gid_key else ""
                l1_mention_names[qid] = card_name or str(row.nickname or "").strip() or str(qid)

        return {
            "l1_working": [
                {
                    "sender_qq": m.sender_qq,
                    "sender": m.sender_display_name,
                    "text": m.raw_text,
                    "media_hint": MultimodalService.format_media_placeholder(m.media_meta, url_desc_map),
                    "reply_to": m.expanded_reply_text,
                    "mentioned_qqs": [int(q) for q in (getattr(m, "mentioned_qqs", None) or []) if q],
                    "mentioned_targets": [
                        {"qq": int(q), "name": l1_mention_names.get(int(q), str(q))}
                        for q in (getattr(m, "mentioned_qqs", None) or [])
                        if q
                    ],
                    "is_ambient_only": m.is_ambient_only,
                    "is_bot": (m.gatekeeper_decision == "bot_reply"),
                    "created_at": m.created_at.isoformat() if m.created_at else None,
                }
                for m in l1_msgs
            ],
            "l1_group_to_dm_bridge": [
                {"group_id": m.group_id, "text": m.raw_text, "created_at": m.created_at.isoformat()}
                for m in group_bridge_msgs
            ],
            "l2_ambient_summaries": ambient_summaries,
            "l3_episodes": [
                {
                    "id": ep.id,
                    "scope": ep.scope,
                    "qq_id": ep.qq_id,
                    "subject_qq": getattr(ep, "subject_qq", None) or ep.qq_id,
                    "subject_name": ep_subject_names.get(getattr(ep, "subject_qq", None) or ep.qq_id, ""),
                    "participant_qqs": list(getattr(ep, "participant_qqs", None) or []),
                    "is_other_user": bool(
                        scene == "group"
                        and (getattr(ep, "subject_qq", None) or ep.qq_id) not in (None, sender_qq)
                        and sender_qq not in set(getattr(ep, "participant_qqs", None) or [])
                    ),
                    "title": ep.title,
                    "content": ep.content,
                    "is_anniversary": ep.is_anniversary,
                    "emotion_valence": float(getattr(ep, "emotion_valence", 0.0) or 0.0),
                    "emotional_salience": float(getattr(ep, "emotional_salience", 0.0) or 0.0),
                    "clarity": self._classify_memory_clarity(ep, datetime.now(timezone.utc)),
                    "is_associative": (ep.id in associative_ids),
                    "created_at": ep.created_at.isoformat() if ep.created_at else None,
                }
                for ep in episodes
            ],
            "l3_contextual_l0": contextual_l0,
            "l3_contextual_l1": contextual_l1,
            "l3_pending_followups": l3_pending_followups,
            "l4_acquaintance": acquaintance_card,
            "l4_group_slang": approved_slang,
            "l5_self_state": self_state,
            "l5_self_memories": l5_self_memories,
            "l3_recall_meta": {
                "mode": recall_mode,
                "candidate_count": candidate_count,
                "recalled_count": len(episodes),
                "recalled_episode_ids": [ep.id for ep in episodes if ep.id is not None],
            },
        }

    @staticmethod
    async def get_due_inline_followups(
        session: AsyncSession,
        sender_qq: int,
        scene: str,
        now_utc: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Return up to 1 due/ready pending followup for inline natural check-in during active chat."""
        now = now_utc or datetime.now(timezone.utc)
        conds = [
            ScheduledFollowup.qq_id == sender_qq,
            ScheduledFollowup.status == "pending",
            or_(
                ScheduledFollowup.due_at <= now,
                and_(ScheduledFollowup.event_at.is_not(None), ScheduledFollowup.event_at <= now),
            ),
        ]
        if scene == "group":
            conds.append(ScheduledFollowup.sensitivity != "sensitive")
        stmt = select(ScheduledFollowup).where(*conds).order_by(ScheduledFollowup.due_at.asc()).limit(1)
        rows = list((await session.execute(stmt)).scalars().all())
        return [
            {
                "id": r.id,
                "topic": r.topic,
                "context_summary": r.context_summary,
                "event_at": r.event_at.isoformat() if getattr(r, "event_at", None) else None,
            }
            for r in rows
        ]

    async def forget_user_data(
        self,
        session: AsyncSession,
        qq_id: int,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        wipe_profile: bool = True,
        protected_names: set[str] | None = None,
    ) -> dict[str, int]:
        """One-Click Forget v2.4.0: true cascade-delete across user messages, paired bot_replies,
        owned & cross-user referenced episodes (subject_qq / participant_qqs / alias mentions),
        ambient summaries, and profile/alias fields."""
        identity_before = await session.get(QQIdentity, qq_id)
        target_tokens: list[str] = [str(qq_id)]
        prot = {n.strip().lower() for n in (protected_names or {"小呆呆", "呆呆", "大肥鱼", "小肥鱼", "小鱼"}) if n.strip()}
        if identity_before is not None:
            for cand_name in [identity_before.nickname, *(identity_before.known_names or [])]:
                clean_n = str(cand_name or "").strip()
                if len(clean_n) >= 2 and clean_n.lower() not in prot and clean_n not in target_tokens:
                    target_tokens.append(clean_n)

        msg_conds = [ChatMessage.sender_qq == qq_id]
        ep_conds = [MemoryEpisode.qq_id == qq_id]
        if start_time is not None:
            msg_conds.append(ChatMessage.created_at >= start_time)
            ep_conds.append(MemoryEpisode.created_at >= start_time)
        if end_time is not None:
            msg_conds.append(ChatMessage.created_at <= end_time)
            ep_conds.append(MemoryEpisode.created_at <= end_time)

        req_id_rows = (
            await session.execute(
                select(ChatMessage.request_id).where(and_(*msg_conds), ChatMessage.request_id.is_not(None))
            )
        ).scalars().all()
        paired_req_ids = [str(r) for r in req_id_rows if r]

        msg_res = await session.execute(delete(ChatMessage).where(and_(*msg_conds)))
        bot_replies_deleted = 0
        if paired_req_ids:
            br_res = await session.execute(
                delete(ChatMessage).where(
                    ChatMessage.gatekeeper_decision == "bot_reply",
                    ChatMessage.request_id.in_(paired_req_ids),
                )
            )
            bot_replies_deleted = br_res.rowcount or 0

        ep_res = await session.execute(delete(MemoryEpisode).where(and_(*ep_conds)))

        cross_ep_conds = []
        if start_time is not None:
            cross_ep_conds.append(MemoryEpisode.created_at >= start_time)
        if end_time is not None:
            cross_ep_conds.append(MemoryEpisode.created_at <= end_time)
        rem_ep_stmt = select(MemoryEpisode).where(and_(*cross_ep_conds)) if cross_ep_conds else select(MemoryEpisode)
        rem_eps = list((await session.execute(rem_ep_stmt)).scalars().all())
        cross_episodes_deleted = 0
        for ep in rem_eps:
            ep_parts = {int(x) for x in (getattr(ep, "participant_qqs", None) or []) if x}
            is_subj = getattr(ep, "subject_qq", None) == qq_id
            in_parts = qq_id in ep_parts
            haystack = f"{ep.title or ''} {ep.content or ''}"
            text_hit = wipe_profile and any(tok in haystack for tok in target_tokens)
            if is_subj or in_parts or text_hit:
                await session.delete(ep)
                cross_episodes_deleted += 1

        # Remove ambient summaries where this user participated in the affected window.
        # Push time-window bounds (and JSONB containment on PostgreSQL) into SQL;
        # SQLite falls back to filtering active_participants in Python.
        amb_conds = []
        if start_time is not None:
            amb_conds.append(AmbientSummary.window_end >= start_time)
        if end_time is not None:
            amb_conds.append(AmbientSummary.window_start <= end_time)

        dialect_name = getattr(getattr(session.bind, "dialect", None), "name", "")
        if dialect_name == "postgresql":
            from sqlalchemy import cast
            from sqlalchemy.dialects.postgresql import JSONB

            amb_conds.append(cast(AmbientSummary.active_participants, JSONB).contains([qq_id]))

        amb_stmt = select(AmbientSummary).where(and_(*amb_conds)) if amb_conds else select(AmbientSummary)
        amb_rows = list((await session.execute(amb_stmt)).scalars().all())
        amb_deleted = 0
        for row in amb_rows:
            if qq_id in (row.active_participants or []):
                await session.delete(row)
                amb_deleted += 1

        profile_wiped = 0
        if wipe_profile:
            identity = await session.get(QQIdentity, qq_id)
            if identity is not None:
                identity.public_profile = {}
                identity.private_profile = {}
                identity.relationship_level = 0
                identity.known_names = [identity.nickname] if (identity.nickname or "").strip() else []
                profile_wiped = 1

        await session.flush()
        return {
            "messages_deleted": msg_res.rowcount or 0,
            "bot_replies_deleted": bot_replies_deleted,
            "episodes_deleted": (ep_res.rowcount or 0) + cross_episodes_deleted,
            "cross_episodes_deleted": cross_episodes_deleted,
            "ambient_summaries_deleted": amb_deleted,
            "profiles_wiped": profile_wiped,
        }

    async def sync_episode_pgvector(
        self,
        session: AsyncSession,
        episode_id: int | None,
        embedding: list[float] | None,
    ) -> None:
        """Write 1024-dim bge-m3 embedding into PostgreSQL native pgvector column when available."""
        if not episode_id or not embedding or len(embedding) != 1024:
            return
        bind = session.get_bind() if hasattr(session, "get_bind") else None
        dialect_name = getattr(getattr(bind, "dialect", None), "name", "")
        if dialect_name != "postgresql":
            return
        vec_literal = "[" + ",".join(f"{float(v):.6f}" for v in embedding) + "]"
        await session.execute(
            text("UPDATE memory_episodes SET embedding = CAST(:qv AS vector) WHERE id = :id").bindparams(
                qv=vec_literal, id=int(episode_id)
            )
        )

    @staticmethod
    def _detect_state_contradiction(old_text: str, new_text: str) -> str | None:
        """Detect clear state flips on overlapping entities (e.g. 入坑 -> 退坑, 在职 -> 离职)."""
        positive_cues = ("入坑", "在玩", "开始玩", "喜欢", "买了", "在职", "入职", "住在", "用着")
        negative_cues = ("退坑", "不玩", "弃坑", "卸载", "讨厌", "卖了", "出掉了", "离职", "辞职", "搬走", "换掉", "分手")

        def _strip_cues(s: str) -> str:
            res = re.sub(r"[^\w\u4e00-\u9fff]+", "", (s or "").lower())
            for c in (*positive_cues, *negative_cues, "了", "啦", "呀", "啊", "的"):
                res = res.replace(c, "")
            return res

        new_neg = any(c in new_text for c in negative_cues)
        old_pos = any(c in old_text for c in positive_cues)
        new_pos = any(c in new_text for c in positive_cues)
        old_neg = any(c in old_text for c in negative_cues)
        if not ((new_neg and (old_pos or not old_neg)) or (new_pos and old_neg)):
            return None

        core_old = _strip_cues(old_text)
        core_new = _strip_cues(new_text)
        if not core_old or not core_new:
            return None
        g_old = {core_old[i : i + 2] for i in range(max(1, len(core_old) - 1))}
        g_new = {core_new[i : i + 2] for i in range(max(1, len(core_new) - 1))}
        overlap = len(g_old & g_new)
        if overlap >= 1 and (overlap / max(1, min(len(g_old), len(g_new)))) >= 0.4:
            return "UPDATE"
        return None

    async def upgrade_recent_dm_episodes_to_l2(
        self,
        session: AsyncSession,
        qq_id: int,
        hours: int = 72,
    ) -> int:
        """Immediately seal recent private_dm episodes for qq_id to L2 (physical SQL isolation)."""
        cutoff = datetime.now(timezone.utc) - timedelta(hours=max(1, hours))
        rows = list(
            (
                await session.execute(
                    select(MemoryEpisode).where(
                        MemoryEpisode.scope == "private_dm",
                        MemoryEpisode.qq_id == int(qq_id),
                        MemoryEpisode.privacy_tier != "L2",
                        MemoryEpisode.created_at >= cutoff,
                    )
                )
            )
            .scalars()
            .all()
        )
        for ep in rows:
            ep.privacy_tier = "L2"
            ep.privacy_summary = ""
        if rows:
            await session.flush()
        return len(rows)

    async def upsert_episode_with_resolution(
        self,
        session: AsyncSession,
        *,
        scope: str,
        group_id: int | None,
        qq_id: int | None,
        title: str,
        content: str,
        importance: float = 0.6,
        is_anniversary: bool = False,
        event_date: Any = None,
        embedding: list[float] | None = None,
        model_hub: Any = None,
        privacy_tier: str | None = None,
        privacy_summary: str = "",
        emotion_valence: float = 0.0,
        emotional_salience: float = 0.0,
        subject_qq: int | None = None,
        participant_qqs: list[int] | None = None,
        evidence_msg_ids: list[int] | None = None,
    ) -> tuple[str, MemoryEpisode | None]:
        """Resolve ADD / UPDATE / INVALIDATE before saving an episodic memory to prevent context rot."""
        now_utc = datetime.now(timezone.utc)
        conds = [
            MemoryEpisode.scope == scope,
            MemoryEpisode.is_archived.is_(False),
            MemoryEpisode.invalidated_at.is_(None),
        ]
        if qq_id is not None:
            conds.append(MemoryEpisode.qq_id == qq_id)
        if group_id is not None:
            conds.append(MemoryEpisode.group_id == group_id)
        existing = list(
            (
                await session.execute(
                    select(MemoryEpisode).where(and_(*conds)).order_by(MemoryEpisode.created_at.desc()).limit(20)
                )
            )
            .scalars()
            .all()
        )

        best_match: MemoryEpisode | None = None
        action = "ADD"
        combined_new = f"{title} {content}"

        for ep in existing:
            combined_old = f"{ep.title} {ep.content}"
            if self._detect_state_contradiction(combined_old, combined_new):
                best_match = ep
                action = "UPDATE"
                break

        if best_match is None and existing and (embedding or combined_new):
            q_tokens = self._tokenize_for_recall(combined_new)
            top_cand: tuple[float, MemoryEpisode] | None = None
            for ep in existing:
                old_txt = f"{ep.title} {ep.content}"
                t_old = self._tokenize_for_recall(old_txt)
                lex = (len(q_tokens & t_old) / max(1, len(q_tokens | t_old))) if (q_tokens and t_old) else 0.0
                vec = self._cosine_similarity(embedding, ep.embedding_json) if (embedding and ep.embedding_json) else 0.0
                sim = max(lex, vec)
                if top_cand is None or sim > top_cand[0]:
                    top_cand = (sim, ep)
            if top_cand and top_cand[0] >= 0.55 and model_hub is not None:
                cand_ep = top_cand[1]
                try:
                    import json as _json

                    res = await model_hub.chat_complete(
                        session,
                        slot="reflection",
                        messages=[
                            {
                                "role": "user",
                                "content": (
                                    "判断新记忆与旧记忆的关系：ADD（无关/补充并存）、UPDATE（同一件事状态更新，用新记忆替代旧记忆）"
                                    '或 INVALIDATE（旧记忆已彻底作废不再正确）。仅输出 JSON：{"action":"ADD|UPDATE|INVALIDATE"}\n'
                                    f"旧记忆：{cand_ep.title} - {cand_ep.content}\n新记忆：{title} - {content}"
                                ),
                            }
                        ],
                        temperature=0.1,
                        max_tokens=60,
                        source="reflection",
                        disable_thinking=True,
                    )
                    parsed = _json.loads((res.content or "{}").strip().strip("`").removeprefix("json").strip())
                    cand_act = str(parsed.get("action") or "ADD").upper()
                    if cand_act in ("UPDATE", "INVALIDATE"):
                        best_match = cand_ep
                        action = cand_act
                except Exception:
                    pass

        if action == "INVALIDATE" and best_match is not None:
            best_match.invalidated_at = now_utc
            await session.flush()
            return "INVALIDATE", None

        resolved_tier = str(privacy_tier or ("L0" if scope in ("public_group", "self") else "L2")).upper()
        if resolved_tier not in ("L0", "L1", "L2", "L3"):
            resolved_tier = "L0" if scope in ("public_group", "self") else "L2"

        resolved_subject = subject_qq if subject_qq is not None else qq_id
        resolved_parts = sorted({int(x) for x in [*(participant_qqs or []), *([qq_id] if qq_id else []), *([resolved_subject] if resolved_subject else [])] if x})
        resolved_ev = sorted({int(x) for x in (evidence_msg_ids or []) if x})
        new_ep = MemoryEpisode(
            scope=scope,
            group_id=group_id,
            qq_id=qq_id,
            subject_qq=resolved_subject,
            participant_qqs=resolved_parts,
            evidence_msg_ids=resolved_ev,
            title=title[:200],
            content=content,
            privacy_tier=resolved_tier,
            privacy_summary=(privacy_summary or "")[:300],
            importance=importance,
            emotion_valence=max(-1.0, min(1.0, float(emotion_valence or 0.0))),
            emotional_salience=max(0.0, min(1.0, float(emotional_salience or 0.0))),
            is_anniversary=is_anniversary,
            event_date=event_date,
            embedding_json=embedding,
        )
        session.add(new_ep)
        await session.flush()
        await self.sync_episode_pgvector(session, new_ep.id, embedding)

        if action == "UPDATE" and best_match is not None:
            best_match.invalidated_at = now_utc
            best_match.superseded_by_id = new_ep.id
            await session.flush()
            return "UPDATE", new_ep

        return "ADD", new_ep
