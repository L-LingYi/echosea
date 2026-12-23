"""PostgreSQL 17 + pgvector unified StoragePort with graceful non-embedding fallback.

Strictly designed for isolated database `echosea_v3`. Applies pre-storage
credential sanitization on all persisted text and supports cross-channel memory
recall with explicit source labels.
"""

import json
from datetime import datetime
from typing import Any

from echosea.domain.memory import (
    MAX_CORE_PROPOSALS_PENDING,
    CorePersonaProposal,
    DailyMoodNote,
    ScheduledCommitment,
    DynamicMeme,
    EpisodicMemory,
    FeedbackOutcome,
    IdentityProfile,
    LingeringThought,
    MemeKind,
    UtteranceFeedback,
    WorldContextItem,
)
from echosea.domain.state import AgentState
from echosea.infra.sanitizer import sanitize_credentials
from echosea.ports.media import EmbeddingPort


def _vec_literal(vec: list[float] | None) -> str | None:
    if not vec:
        return None
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


class PostgresStorage:
    """Async PostgreSQL + pgvector implementation of StoragePort (psycopg v3 pool)."""

    def __init__(
        self,
        pool: Any,
        *,
        embedder: EmbeddingPort | None = None,
    ) -> None:
        self._pool = pool
        self._embedder = embedder

    @classmethod
    async def from_dsn(
        cls, dsn: str, *, embedder: EmbeddingPort | None = None
    ) -> "PostgresStorage":
        """Create an async psycopg_pool connection pool for echosea_v3."""
        from psycopg_pool import AsyncConnectionPool

        pool = AsyncConnectionPool(conninfo=dsn, open=False, min_size=1, max_size=8)
        await pool.open()
        return cls(pool, embedder=embedder)

    async def close(self) -> None:
        await self._pool.close()

    async def _maybe_embed(self, text: str) -> str | None:
        if self._embedder is None or not text.strip():
            return None
        try:
            vec = await self._embedder.embed(text)
            return _vec_literal(vec)
        except Exception:
            return None

    # --- Identity Graph ---
    @staticmethod
    def _parse_portrait(raw: Any) -> dict[str, Any]:
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}
        return {}

    async def resolve_identity(
        self, platform: str, platform_user_id: str
    ) -> IdentityProfile | None:
        sql = """
            SELECT i.canonical_id, i.primary_alias, i.nicknames, i.intimacy,
                   i.interaction_style, i.profile_summary, i.updated_at, i.portrait_json
            FROM identity_bindings b
            JOIN identities i ON i.canonical_id = b.canonical_id
            WHERE b.platform = %s AND b.platform_user_id = %s
        """
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (platform, platform_user_id))
            row = await cur.fetchone()
        if row is None:
            return None
        return IdentityProfile(
            canonical_id=row[0],
            primary_alias=row[1],
            nicknames=list(row[2] or []),
            platform_bindings={f"{platform}:{platform_user_id}": row[1]},
            intimacy=float(row[3]),
            interaction_style=row[4] or "",
            profile_summary=row[5] or "",
            portrait_json=self._parse_portrait(row[7]),
            updated_at=row[6],
        )

    async def find_identities_by_text(self, text: str) -> list[IdentityProfile]:
        if not text.strip():
            return []
        sql = """
            SELECT canonical_id, primary_alias, nicknames, intimacy,
                   interaction_style, profile_summary, updated_at, portrait_json
            FROM identities
            WHERE %s ILIKE ('%%' || primary_alias || '%%')
               OR EXISTS (
                   SELECT 1 FROM unnest(nicknames) AS n
                   WHERE length(trim(n)) > 0 AND %s ILIKE ('%%' || n || '%%')
               )
        """
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (text, text))
            rows = await cur.fetchall()
        return [
            IdentityProfile(
                canonical_id=r[0],
                primary_alias=r[1],
                nicknames=list(r[2] or []),
                intimacy=float(r[3]),
                interaction_style=r[4] or "",
                profile_summary=r[5] or "",
                portrait_json=self._parse_portrait(r[7]),
                updated_at=r[6],
            )
            for r in rows
        ]

    async def list_identities(self) -> list[IdentityProfile]:
        sql_ids = """
            SELECT canonical_id, primary_alias, nicknames, intimacy,
                   interaction_style, profile_summary, updated_at, portrait_json
            FROM identities
            ORDER BY intimacy DESC, updated_at DESC
        """
        sql_binds = """
            SELECT canonical_id, platform, platform_user_id, last_display_name
            FROM identity_bindings
        """
        async with self._pool.connection() as conn:
            cur_i = await conn.execute(sql_ids)
            rows = await cur_i.fetchall()
            cur_b = await conn.execute(sql_binds)
            bind_rows = await cur_b.fetchall()
        binds_map: dict[str, dict[str, str]] = {}
        for cid, platform, uid, display in bind_rows:
            binds_map.setdefault(cid, {})[f"{platform}:{uid}"] = display or ""
        return [
            IdentityProfile(
                canonical_id=r[0],
                primary_alias=r[1],
                nicknames=list(r[2] or []),
                platform_bindings=binds_map.get(r[0], {}),
                intimacy=float(r[3]),
                interaction_style=r[4] or "",
                profile_summary=r[5] or "",
                portrait_json=self._parse_portrait(r[7]),
                updated_at=r[6],
            )
            for r in rows
        ]

    async def get_identity(self, canonical_id: str) -> IdentityProfile | None:
        sql_id = """
            SELECT canonical_id, primary_alias, nicknames, intimacy,
                   interaction_style, profile_summary, updated_at, portrait_json
            FROM identities
            WHERE canonical_id = %s
        """
        sql_binds = """
            SELECT platform, platform_user_id, last_display_name
            FROM identity_bindings
            WHERE canonical_id = %s
        """
        async with self._pool.connection() as conn:
            cur_i = await conn.execute(sql_id, (canonical_id,))
            row = await cur_i.fetchone()
            if row is None:
                return None
            cur_b = await conn.execute(sql_binds, (canonical_id,))
            bind_rows = await cur_b.fetchall()
        bindings = {f"{p}:{u}": (d or "") for p, u, d in bind_rows}
        return IdentityProfile(
            canonical_id=row[0],
            primary_alias=row[1],
            nicknames=list(row[2] or []),
            platform_bindings=bindings,
            intimacy=float(row[3]),
            interaction_style=row[4] or "",
            profile_summary=row[5] or "",
            portrait_json=self._parse_portrait(row[7]),
            updated_at=row[6],
        )

    async def upsert_identity(self, profile: IdentityProfile) -> None:
        clean_summary = sanitize_credentials(profile.profile_summary)
        portrait_payload = json.dumps(profile.portrait_json or {}, ensure_ascii=False)
        sql_id = """
            INSERT INTO identities (
                canonical_id, primary_alias, nicknames, intimacy,
                interaction_style, profile_summary, portrait_json, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
            ON CONFLICT (canonical_id) DO UPDATE SET
                primary_alias = EXCLUDED.primary_alias,
                nicknames = EXCLUDED.nicknames,
                intimacy = EXCLUDED.intimacy,
                interaction_style = EXCLUDED.interaction_style,
                profile_summary = EXCLUDED.profile_summary,
                portrait_json = EXCLUDED.portrait_json,
                updated_at = EXCLUDED.updated_at
        """
        sql_bind = """
            INSERT INTO identity_bindings (platform, platform_user_id, canonical_id, last_display_name)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (platform, platform_user_id) DO UPDATE SET
                canonical_id = EXCLUDED.canonical_id,
                last_display_name = EXCLUDED.last_display_name
        """
        async with self._pool.connection() as conn:
            await conn.execute(
                sql_id,
                (
                    profile.canonical_id,
                    profile.primary_alias,
                    profile.nicknames,
                    profile.intimacy,
                    profile.interaction_style,
                    clean_summary,
                    portrait_payload,
                    profile.updated_at,
                ),
            )
            for key, display in profile.platform_bindings.items():
                if ":" in key:
                    platform, uid = key.split(":", 1)
                    await conn.execute(sql_bind, (platform, uid, profile.canonical_id, display))

    async def delete_identity(self, canonical_id: str) -> bool:
        async with self._pool.connection() as conn:
            await conn.execute(
                "DELETE FROM identity_bindings WHERE canonical_id = %s",
                (canonical_id,),
            )
            cur = await conn.execute(
                "DELETE FROM identities WHERE canonical_id = %s",
                (canonical_id,),
            )
            return bool(cur.rowcount and cur.rowcount > 0)

    # --- Unified Cross-Channel Episodic Memories ---
    async def add_episodic_memory(self, memory: EpisodicMemory) -> None:
        clean_summary = sanitize_credentials(memory.summary)
        clean_excerpt = sanitize_credentials(memory.source_excerpt)
        vec = await self._maybe_embed(f"{clean_summary}\n{clean_excerpt}")
        sql = """
            INSERT INTO episodic_memories (
                memory_id, channel_id, source_label, summary, source_excerpt,
                mood_tags, participant_ids, importance, embedding, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s)
            ON CONFLICT (memory_id) DO UPDATE SET
                summary = EXCLUDED.summary,
                source_excerpt = EXCLUDED.source_excerpt,
                embedding = COALESCE(EXCLUDED.embedding, episodic_memories.embedding)
        """
        async with self._pool.connection() as conn:
            await conn.execute(
                sql,
                (
                    memory.memory_id,
                    memory.channel_id,
                    memory.source_label,
                    clean_summary,
                    clean_excerpt,
                    memory.mood_tags,
                    memory.participant_ids,
                    memory.importance,
                    vec,
                    memory.created_at,
                ),
            )

    async def list_recent_episodes(
        self,
        channel_id: str,
        *,
        limit: int = 10,
        include_cross_channel: bool = True,
        query: str = "",
    ) -> list[EpisodicMemory]:
        """Unified recall: vector search if embedder active, else recency + ILIKE fallback."""
        vec = await self._maybe_embed(query) if query.strip() else None

        if vec is not None:
            where = "" if include_cross_channel else "WHERE channel_id = %s"
            params: tuple[Any, ...] = (vec, limit) if include_cross_channel else (channel_id, vec, limit)
            sql = f"""
                SELECT memory_id, channel_id, source_label, summary, source_excerpt,
                       mood_tags, participant_ids, importance, created_at, last_recalled_at
                FROM episodic_memories
                {where}
                ORDER BY (embedding IS NULL) ASC, embedding <=> %s::vector ASC, created_at DESC
                LIMIT %s
            """
        elif query.strip():
            like = f"%{query.strip()}%"
            if include_cross_channel:
                sql = """
                    SELECT memory_id, channel_id, source_label, summary, source_excerpt,
                           mood_tags, participant_ids, importance, created_at, last_recalled_at
                    FROM episodic_memories
                    WHERE summary ILIKE %s OR source_excerpt ILIKE %s
                    ORDER BY (channel_id = %s) DESC, created_at DESC
                    LIMIT %s
                """
                params = (like, like, channel_id, limit)
            else:
                sql = """
                    SELECT memory_id, channel_id, source_label, summary, source_excerpt,
                           mood_tags, participant_ids, importance, created_at, last_recalled_at
                    FROM episodic_memories
                    WHERE channel_id = %s AND (summary ILIKE %s OR source_excerpt ILIKE %s)
                    ORDER BY created_at DESC
                    LIMIT %s
                """
                params = (channel_id, like, like, limit)
        else:
            if include_cross_channel:
                sql = """
                    SELECT memory_id, channel_id, source_label, summary, source_excerpt,
                           mood_tags, participant_ids, importance, created_at, last_recalled_at
                    FROM episodic_memories
                    ORDER BY (channel_id = %s) DESC, created_at DESC
                    LIMIT %s
                """
                params = (channel_id, limit)
            else:
                sql = """
                    SELECT memory_id, channel_id, source_label, summary, source_excerpt,
                           mood_tags, participant_ids, importance, created_at, last_recalled_at
                    FROM episodic_memories
                    WHERE channel_id = %s
                    ORDER BY created_at DESC
                    LIMIT %s
                """
                params = (channel_id, limit)

        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, params)
            rows = await cur.fetchall()
        return [
            EpisodicMemory(
                memory_id=r[0],
                channel_id=r[1],
                source_label=r[2] or "",
                summary=r[3],
                source_excerpt=r[4],
                mood_tags=list(r[5] or []),
                participant_ids=list(r[6] or []),
                importance=float(r[7]),
                created_at=r[8],
                last_recalled_at=r[9],
            )
            for r in rows
        ]

    async def list_episodes_for_identity(
        self,
        canonical_id: str,
        *,
        limit: int = 50,
        profile: IdentityProfile | None = None,
        exclude_aliases: list[str] | None = None,
    ) -> list[EpisodicMemory]:
        from echosea.cognition.identity_resolver import filter_non_bot_aliases

        if profile is None or profile.canonical_id != canonical_id:
            profile = await self.get_identity(canonical_id)
        raw_aliases = (
            [a.strip() for a in [profile.primary_alias, *profile.nicknames] if a.strip()]
            if profile is not None
            else []
        )
        aliases = filter_non_bot_aliases(raw_aliases, exclude_aliases)
        if aliases:
            patterns = [f"%{a}%" for a in aliases]
            sql = """
                SELECT memory_id, channel_id, source_label, summary, source_excerpt,
                       mood_tags, participant_ids, importance, created_at, last_recalled_at
                FROM episodic_memories
                WHERE %s = ANY(participant_ids)
                   OR (
                        cardinality(participant_ids) = 0
                        AND (summary ILIKE ANY(%s) OR source_excerpt ILIKE ANY(%s))
                   )
                ORDER BY created_at DESC
                LIMIT %s
            """
            params: tuple[Any, ...] = (canonical_id, patterns, patterns, limit)
        else:
            sql = """
                SELECT memory_id, channel_id, source_label, summary, source_excerpt,
                       mood_tags, participant_ids, importance, created_at, last_recalled_at
                FROM episodic_memories
                WHERE %s = ANY(participant_ids)
                ORDER BY created_at DESC
                LIMIT %s
            """
            params = (canonical_id, limit)
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, params)
            rows = await cur.fetchall()
        return [
            EpisodicMemory(
                memory_id=r[0],
                channel_id=r[1],
                source_label=r[2] or "",
                summary=r[3],
                source_excerpt=r[4],
                mood_tags=list(r[5] or []),
                participant_ids=list(r[6] or []),
                importance=float(r[7]),
                created_at=r[8],
                last_recalled_at=r[9],
            )
            for r in rows
        ]

    async def delete_episodic_memory(self, memory_id: str) -> bool:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "DELETE FROM episodic_memories WHERE memory_id = %s",
                (memory_id,),
            )
            return int(cur.rowcount or 0) > 0

    # --- Dynamic Meme Pool ---
    async def list_active_memes(
        self, channel_id: str, *, min_vitality: float = 10.0
    ) -> list[DynamicMeme]:
        sql = """
            SELECT meme_id, scope_channel_id, kind, phrase, meaning_and_vibe,
                   vitality, hit_count, positive_hits, negative_hits,
                   last_triggered_at, created_at
            FROM dynamic_memes
            WHERE scope_channel_id IN (%s, 'global') AND vitality >= %s
            ORDER BY vitality DESC
        """
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (channel_id, min_vitality))
            rows = await cur.fetchall()
        return [
            DynamicMeme(
                meme_id=r[0],
                scope_channel_id=r[1],
                kind=MemeKind(r[2]),
                phrase=r[3],
                meaning_and_vibe=r[4],
                vitality=float(r[5]),
                hit_count=int(r[6]),
                positive_hits=int(r[7]),
                negative_hits=int(r[8]),
                last_triggered_at=r[9],
                created_at=r[10],
            )
            for r in rows
        ]

    async def upsert_meme(self, meme: DynamicMeme) -> None:
        clean_meaning = sanitize_credentials(meme.meaning_and_vibe)
        sql = """
            INSERT INTO dynamic_memes (
                meme_id, scope_channel_id, kind, phrase, meaning_and_vibe,
                vitality, hit_count, positive_hits, negative_hits,
                last_triggered_at, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (meme_id) DO UPDATE SET
                vitality = EXCLUDED.vitality,
                hit_count = EXCLUDED.hit_count,
                positive_hits = EXCLUDED.positive_hits,
                negative_hits = EXCLUDED.negative_hits,
                last_triggered_at = EXCLUDED.last_triggered_at
        """
        async with self._pool.connection() as conn:
            await conn.execute(
                sql,
                (
                    meme.meme_id,
                    meme.scope_channel_id,
                    meme.kind.value,
                    sanitize_credentials(meme.phrase),
                    clean_meaning,
                    meme.vitality,
                    meme.hit_count,
                    meme.positive_hits,
                    meme.negative_hits,
                    meme.last_triggered_at,
                    meme.created_at,
                ),
            )

    async def list_all_memes(self, *, min_vitality: float = 0.0) -> list[DynamicMeme]:
        sql = """
            SELECT meme_id, scope_channel_id, kind, phrase, meaning_and_vibe,
                   vitality, hit_count, positive_hits, negative_hits,
                   last_triggered_at, created_at
            FROM dynamic_memes
            WHERE vitality >= %s
            ORDER BY vitality DESC, last_triggered_at DESC
        """
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (min_vitality,))
            rows = await cur.fetchall()
        return [
            DynamicMeme(
                meme_id=r[0],
                scope_channel_id=r[1],
                kind=MemeKind(r[2]),
                phrase=r[3],
                meaning_and_vibe=r[4],
                vitality=float(r[5]),
                hit_count=int(r[6]),
                positive_hits=int(r[7]),
                negative_hits=int(r[8]),
                last_triggered_at=r[9],
                created_at=r[10],
            )
            for r in rows
        ]

    async def delete_meme(self, meme_id: str) -> bool:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "DELETE FROM dynamic_memes WHERE meme_id = %s",
                (meme_id,),
            )
            return int(cur.rowcount or 0) > 0

    async def prune_dead_memes(self, *, threshold: float = 0.0) -> int:
        async with self._pool.connection() as conn:
            cur = await conn.execute("DELETE FROM dynamic_memes WHERE vitality <= %s", (threshold,))
            return int(cur.rowcount or 0)

    # --- Utterance Feedback, Lessons & Warm Highlights ---
    async def save_feedback(self, feedback: UtteranceFeedback) -> None:
        clean_bubbles = [sanitize_credentials(b) for b in feedback.bot_bubbles]
        clean_lesson = sanitize_credentials(feedback.lesson_note) if feedback.lesson_note else None
        sql = """
            INSERT INTO utterance_feedback (
                utterance_id, channel_id, bot_bubbles, used_meme_ids,
                inner_monologue, state_snapshot, outcome, delta_battery,
                lesson_note, created_at, evaluated_at
            ) VALUES (%s, %s, %s::jsonb, %s, %s, %s::jsonb, %s, %s, %s, %s, %s)
            ON CONFLICT (utterance_id) DO UPDATE SET
                outcome = EXCLUDED.outcome,
                delta_battery = EXCLUDED.delta_battery,
                lesson_note = EXCLUDED.lesson_note,
                evaluated_at = EXCLUDED.evaluated_at
        """
        async with self._pool.connection() as conn:
            await conn.execute(
                sql,
                (
                    feedback.utterance_id,
                    feedback.channel_id,
                    json.dumps(clean_bubbles, ensure_ascii=False),
                    feedback.used_meme_ids,
                    sanitize_credentials(feedback.inner_monologue),
                    json.dumps(feedback.state_snapshot),
                    feedback.outcome.value,
                    feedback.delta_battery,
                    clean_lesson,
                    feedback.created_at,
                    feedback.evaluated_at,
                ),
            )

    async def list_recent_lessons(
        self, channel_id: str, *, limit: int = 5
    ) -> list[UtteranceFeedback]:
        sql = """
            SELECT utterance_id, channel_id, bot_bubbles, used_meme_ids,
                   inner_monologue, state_snapshot, outcome, delta_battery,
                   lesson_note, created_at, evaluated_at
            FROM utterance_feedback
            WHERE channel_id = %s
              AND outcome IN ('cold_ignored', 'awkward_correction')
              AND lesson_note IS NOT NULL
            ORDER BY COALESCE(evaluated_at, created_at) DESC
            LIMIT %s
        """
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (channel_id, limit))
            rows = await cur.fetchall()
        return [self._row_to_feedback(r) for r in rows]

    async def list_warm_highlights(
        self, channel_id: str | None = None, *, limit: int = 3
    ) -> list[UtteranceFeedback]:
        is_dm_target = bool(channel_id and channel_id.startswith(("dm:", "private:")))
        if is_dm_target:
            sql = """
                SELECT utterance_id, channel_id, bot_bubbles, used_meme_ids,
                       inner_monologue, state_snapshot, outcome, delta_battery,
                       lesson_note, created_at, evaluated_at
                FROM utterance_feedback
                WHERE outcome = 'warm'
                  AND jsonb_array_length(bot_bubbles) > 0
                  AND (channel_id = %s OR (channel_id NOT LIKE 'dm:%%' AND channel_id NOT LIKE 'private:%%'))
                ORDER BY COALESCE(evaluated_at, created_at) DESC
                LIMIT %s
            """
            params: tuple[Any, ...] = (channel_id, limit)
        else:
            sql = """
                SELECT utterance_id, channel_id, bot_bubbles, used_meme_ids,
                       inner_monologue, state_snapshot, outcome, delta_battery,
                       lesson_note, created_at, evaluated_at
                FROM utterance_feedback
                WHERE outcome = 'warm'
                  AND jsonb_array_length(bot_bubbles) > 0
                  AND channel_id NOT LIKE 'dm:%%'
                  AND channel_id NOT LIKE 'private:%%'
                ORDER BY COALESCE(evaluated_at, created_at) DESC
                LIMIT %s
            """
            params = (limit,)
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, params)
            rows = await cur.fetchall()
        return [self._row_to_feedback(r) for r in rows]

    @staticmethod
    def _row_to_feedback(r: tuple[Any, ...]) -> UtteranceFeedback:
        bubbles = r[2] if isinstance(r[2], list) else json.loads(r[2])
        snap = r[5] if isinstance(r[5], dict) else json.loads(r[5])
        return UtteranceFeedback(
            utterance_id=r[0],
            channel_id=r[1],
            bot_bubbles=list(bubbles),
            used_meme_ids=list(r[3] or []),
            inner_monologue=r[4],
            state_snapshot=dict(snap),
            outcome=FeedbackOutcome(r[6]),
            delta_battery=float(r[7]),
            lesson_note=r[8],
            created_at=r[9],
            evaluated_at=r[10],
        )

    # --- Lingering Thoughts & World Context ---
    async def add_lingering_thought(self, thought: LingeringThought) -> None:
        sql = """
            INSERT INTO lingering_thoughts (
                thought_id, channel_id, thought_text, evidence_excerpt,
                mood_affinity, source, created_at, expires_at, used_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (thought_id) DO UPDATE SET used_at = COALESCE(EXCLUDED.used_at, lingering_thoughts.used_at)
        """
        async with self._pool.connection() as conn:
            await conn.execute(
                sql,
                (
                    thought.thought_id,
                    thought.channel_id,
                    sanitize_credentials(thought.thought_text),
                    sanitize_credentials(thought.evidence_excerpt),
                    thought.mood_affinity,
                    thought.source,
                    thought.created_at,
                    thought.expires_at,
                    thought.used_at,
                ),
            )

    async def mark_thought_used(self, thought_id: str, used_at: datetime) -> None:
        sql = "UPDATE lingering_thoughts SET used_at = %s WHERE thought_id = %s"
        async with self._pool.connection() as conn:
            await conn.execute(sql, (used_at, thought_id))

    async def list_active_thoughts(
        self, channel_id: str, now: datetime
    ) -> list[LingeringThought]:
        sql = """
            SELECT thought_id, channel_id, thought_text, evidence_excerpt,
                   mood_affinity, source, created_at, expires_at, used_at
            FROM lingering_thoughts
            WHERE channel_id = %s AND used_at IS NULL AND expires_at > %s
            ORDER BY created_at DESC
        """
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (channel_id, now))
            rows = await cur.fetchall()
        return [
            LingeringThought(
                thought_id=r[0], channel_id=r[1], thought_text=r[2],
                evidence_excerpt=r[3], mood_affinity=r[4], source=r[5],
                created_at=r[6], expires_at=r[7], used_at=r[8],
            )
            for r in rows
        ]

    async def list_all_active_thoughts(
        self, now: datetime, *, limit: int = 30
    ) -> list[LingeringThought]:
        sql = """
            SELECT thought_id, channel_id, thought_text, evidence_excerpt,
                   mood_affinity, source, created_at, expires_at, used_at
            FROM lingering_thoughts
            WHERE used_at IS NULL AND expires_at > %s
            ORDER BY created_at DESC
            LIMIT %s
        """
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (now, limit))
            rows = await cur.fetchall()
        return [
            LingeringThought(
                thought_id=r[0], channel_id=r[1], thought_text=r[2],
                evidence_excerpt=r[3], mood_affinity=r[4], source=r[5],
                created_at=r[6], expires_at=r[7], used_at=r[8],
            )
            for r in rows
        ]

    async def add_world_context(self, item: WorldContextItem) -> None:
        sql = """
            INSERT INTO world_context_items (
                item_id, topic, subjective_take, source_url,
                related_aliases, created_at, expires_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (item_id) DO NOTHING
        """
        async with self._pool.connection() as conn:
            await conn.execute(
                sql,
                (
                    item.item_id,
                    item.topic,
                    sanitize_credentials(item.subjective_take),
                    item.source_url,
                    item.related_aliases,
                    item.created_at,
                    item.expires_at,
                ),
            )

    async def list_valid_world_context(
        self, now: datetime, *, limit: int = 8
    ) -> list[WorldContextItem]:
        sql = """
            SELECT item_id, topic, subjective_take, source_url,
                   related_aliases, created_at, expires_at
            FROM world_context_items
            WHERE expires_at > %s
            ORDER BY created_at DESC
            LIMIT %s
        """
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (now, limit))
            rows = await cur.fetchall()
        return [
            WorldContextItem(
                item_id=r[0], topic=r[1], subjective_take=r[2],
                source_url=r[3], related_aliases=list(r[4] or []),
                created_at=r[5], expires_at=r[6],
            )
            for r in rows
        ]

    # --- Bounded Core Persona Proposals ---
    async def add_core_proposal(self, proposal: CorePersonaProposal) -> None:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT proposal_id FROM core_persona_proposals WHERE status = 'pending' ORDER BY created_at ASC"
            )
            pending = await cur.fetchall()
            if len(pending) >= MAX_CORE_PROPOSALS_PENDING:
                await conn.execute(
                    "UPDATE core_persona_proposals SET status = 'evicted' WHERE proposal_id = %s",
                    (pending[0][0],),
                )
            await conn.execute(
                """
                INSERT INTO core_persona_proposals (
                    proposal_id, proposed_change, rationale, source_excerpt, status, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    proposal.proposal_id,
                    proposal.proposed_change,
                    proposal.rationale,
                    sanitize_credentials(proposal.source_excerpt),
                    proposal.status,
                    proposal.created_at,
                ),
            )

    async def list_pending_proposals(self) -> list[CorePersonaProposal]:
        return await self.list_proposals(status="pending")

    async def list_proposals(
        self, *, status: str | None = None
    ) -> list[CorePersonaProposal]:
        async with self._pool.connection() as conn:
            if status is None:
                cur = await conn.execute(
                    "SELECT proposal_id, proposed_change, rationale, source_excerpt, status, created_at "
                    "FROM core_persona_proposals ORDER BY created_at DESC"
                )
            else:
                cur = await conn.execute(
                    "SELECT proposal_id, proposed_change, rationale, source_excerpt, status, created_at "
                    "FROM core_persona_proposals WHERE status = %s ORDER BY created_at DESC",
                    (status,),
                )
            rows = await cur.fetchall()
        return [
            CorePersonaProposal(
                proposal_id=r[0],
                proposed_change=r[1],
                rationale=r[2],
                source_excerpt=r[3] or "",
                status=r[4],
                created_at=r[5],
            )
            for r in rows
        ]

    async def update_proposal(
        self,
        proposal_id: str,
        *,
        status: str,
        proposed_change: str | None = None,
    ) -> CorePersonaProposal | None:
        async with self._pool.connection() as conn:
            if proposed_change is not None:
                cur = await conn.execute(
                    """
                    UPDATE core_persona_proposals
                    SET status = %s, proposed_change = %s
                    WHERE proposal_id = %s
                    RETURNING proposal_id, proposed_change, rationale, source_excerpt, status, created_at
                    """,
                    (status, proposed_change.strip(), proposal_id),
                )
            else:
                cur = await conn.execute(
                    """
                    UPDATE core_persona_proposals
                    SET status = %s
                    WHERE proposal_id = %s
                    RETURNING proposal_id, proposed_change, rationale, source_excerpt, status, created_at
                    """,
                    (status, proposal_id),
                )
            row = await cur.fetchone()
        if row is None:
            return None
        return CorePersonaProposal(
            proposal_id=row[0],
            proposed_change=row[1],
            rationale=row[2],
            source_excerpt=row[3] or "",
            status=row[4],
            created_at=row[5],
        )

    # --- Agent State ---
    async def load_state(self) -> AgentState | None:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT payload FROM agent_state_kv WHERE state_key = 'main'"
            )
            row = await cur.fetchone()
        if row is None:
            return None
        data = row[0] if isinstance(row[0], dict) else json.loads(row[0])
        return AgentState.model_validate(data)

    async def save_state(self, state: AgentState) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO agent_state_kv (state_key, payload, updated_at)
                VALUES ('main', %s::jsonb, now())
                ON CONFLICT (state_key) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    updated_at = now()
                """,
                (state.model_dump_json(),),
            )

    # --- Personal Sticker Library ---
    async def upsert_sticker(self, entry: Any) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO sticker_library
                    (sticker_id, sha256, local_path, emotion_tags, vibe_note, vitality, created_at, last_used_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (sha256) DO UPDATE SET
                    local_path = EXCLUDED.local_path,
                    emotion_tags = EXCLUDED.emotion_tags,
                    vibe_note = EXCLUDED.vibe_note,
                    vitality = EXCLUDED.vitality,
                    last_used_at = EXCLUDED.last_used_at
                """,
                (
                    entry.sticker_id,
                    entry.sha256,
                    entry.local_path,
                    list(entry.emotion_tags),
                    entry.vibe_note,
                    float(entry.vitality),
                    entry.created_at,
                    entry.last_used_at,
                ),
            )

    async def list_stickers_db(self) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                """
                SELECT sticker_id, sha256, local_path, emotion_tags, vibe_note,
                       vitality, created_at, last_used_at
                FROM sticker_library
                ORDER BY vitality DESC, created_at DESC
                """
            )
            rows = await cur.fetchall()
        return [
            {
                "sticker_id": r[0],
                "sha256": r[1],
                "local_path": r[2],
                "emotion_tags": list(r[3] or []),
                "vibe_note": r[4] or "",
                "vitality": float(r[5] if r[5] is not None else 50.0),
                "created_at": r[6],
                "last_used_at": r[7],
            }
            for r in rows
        ]

    async def delete_sticker_db(self, sticker_id: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "DELETE FROM sticker_library WHERE sticker_id = %s",
                (sticker_id,),
            )

    # --- Personal Commitments (Once & Daily) ---
    async def add_commitment(self, commitment: ScheduledCommitment) -> bool:
        recurrence = "daily" if commitment.recurrence == "daily" else "once"
        max_runs = 0 if recurrence == "daily" else max(1, int(commitment.max_runs))
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT COUNT(*) FROM scheduled_commitments WHERE channel_id = %s AND status = 'pending'",
                (commitment.channel_id,),
            )
            row = await cur.fetchone()
            if row and int(row[0]) >= 2:
                return False
            await conn.execute(
                """
                INSERT INTO scheduled_commitments (
                    id, channel_id, channel_type, instigator_id, instigator_alias,
                    target_user_id, target_alias, action_summary, due_at,
                    recurrence, max_runs, run_count, ignored_streak,
                    status, created_at, executed_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, 0, 'pending', %s, NULL)
                """,
                (
                    commitment.id,
                    commitment.channel_id,
                    commitment.channel_type,
                    commitment.instigator_id,
                    commitment.instigator_alias,
                    commitment.target_user_id,
                    commitment.target_alias,
                    sanitize_credentials(commitment.action_summary),
                    commitment.due_at,
                    recurrence,
                    max_runs,
                    commitment.created_at,
                ),
            )
        return True

    async def list_commitments(
        self, *, channel_id: str | None = None, status: str | None = None
    ) -> list[ScheduledCommitment]:
        clauses: list[str] = []
        params: list[Any] = []
        if channel_id is not None:
            clauses.append("channel_id = %s")
            params.append(channel_id)
        if status is not None:
            clauses.append("status = %s")
            params.append(status)
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = (
            "SELECT id, channel_id, channel_type, instigator_id, instigator_alias, "
            "target_user_id, target_alias, action_summary, due_at, recurrence, "
            "max_runs, run_count, ignored_streak, status, created_at, executed_at "
            f"FROM scheduled_commitments{where_sql} ORDER BY due_at ASC"
        )
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, tuple(params))
            rows = await cur.fetchall()
        return [
            ScheduledCommitment(
                id=r[0],
                channel_id=r[1],
                channel_type=r[2],
                instigator_id=r[3] or "",
                instigator_alias=r[4] or "",
                target_user_id=r[5] or "",
                target_alias=r[6] or "",
                action_summary=r[7],
                due_at=r[8],
                recurrence="daily" if r[9] == "daily" else "once",
                max_runs=int(r[10]),
                run_count=int(r[11]),
                ignored_streak=int(r[12] or 0),
                status=r[13],
                created_at=r[14],
                executed_at=r[15],
            )
            for r in rows
        ]

    async def update_commitment(
        self,
        commitment_id: str,
        *,
        status: str,
        run_count: int | None = None,
        executed_at: datetime | None = None,
        due_at: datetime | None = None,
        ignored_streak: int | None = None,
    ) -> ScheduledCommitment | None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                UPDATE scheduled_commitments
                SET status = %s,
                    run_count = COALESCE(%s, run_count),
                    executed_at = COALESCE(%s, executed_at),
                    due_at = COALESCE(%s, due_at),
                    ignored_streak = COALESCE(%s, ignored_streak)
                WHERE id = %s
                """,
                (status, run_count, executed_at, due_at, ignored_streak, commitment_id),
            )
            cur = await conn.execute(
                "SELECT id, channel_id, channel_type, instigator_id, instigator_alias, "
                "target_user_id, target_alias, action_summary, due_at, recurrence, "
                "max_runs, run_count, ignored_streak, status, created_at, executed_at "
                "FROM scheduled_commitments WHERE id = %s",
                (commitment_id,),
            )
            r = await cur.fetchone()
        if r is None:
            return None
        return ScheduledCommitment(
            id=r[0],
            channel_id=r[1],
            channel_type=r[2],
            instigator_id=r[3] or "",
            instigator_alias=r[4] or "",
            target_user_id=r[5] or "",
            target_alias=r[6] or "",
            action_summary=r[7],
            due_at=r[8],
            recurrence="daily" if r[9] == "daily" else "once",
            max_runs=int(r[10]),
            run_count=int(r[11]),
            ignored_streak=int(r[12] or 0),
            status=r[13],
            created_at=r[14],
            executed_at=r[15],
        )

    # --- Dreamer Bedtime Mood Notes ---
    async def upsert_daily_mood_note(self, note: DailyMoodNote) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO daily_mood_notes (note_date, channel_id, note_text, mood_tag, created_at)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (note_date, channel_id) DO UPDATE SET
                    note_text = EXCLUDED.note_text,
                    mood_tag = EXCLUDED.mood_tag,
                    created_at = EXCLUDED.created_at
                """,
                (
                    note.note_date,
                    note.channel_id or "",
                    sanitize_credentials(note.note_text),
                    note.mood_tag,
                    note.created_at,
                ),
            )

    async def get_latest_daily_mood_note(self, channel_id: str = "") -> DailyMoodNote | None:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT note_date, note_text, mood_tag, created_at, channel_id "
                "FROM daily_mood_notes WHERE channel_id = %s ORDER BY created_at DESC LIMIT 1",
                (channel_id or "",),
            )
            r = await cur.fetchone()
        if r is None:
            return None
        return DailyMoodNote(
            note_date=r[0],
            note_text=r[1],
            mood_tag=r[2] or "",
            created_at=r[3],
            channel_id=r[4] or "",
        )
