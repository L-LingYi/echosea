-- EchoSea v3 PostgreSQL 17 + pgvector schema
-- Strictly isolated in dedicated database: echosea_v3 (never shares tables with v2.6.1)

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. Canonical Identity Graph
CREATE TABLE IF NOT EXISTS identities (
    canonical_id      TEXT PRIMARY KEY,
    primary_alias     TEXT NOT NULL,
    nicknames         TEXT[] NOT NULL DEFAULT '{}',
    intimacy          REAL NOT NULL DEFAULT 0.3,
    interaction_style TEXT NOT NULL DEFAULT '',
    profile_summary   TEXT NOT NULL DEFAULT '',
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_identities_nicknames ON identities USING GIN (nicknames);

CREATE TABLE IF NOT EXISTS identity_bindings (
    platform          TEXT NOT NULL,
    platform_user_id  TEXT NOT NULL,
    canonical_id      TEXT NOT NULL REFERENCES identities(canonical_id) ON DELETE CASCADE,
    last_display_name TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (platform, platform_user_id)
);

-- 2. Unified Cross-Channel Episodic Memories (explicit source_label, nullable embedding for fallback)
CREATE TABLE IF NOT EXISTS episodic_memories (
    memory_id         TEXT PRIMARY KEY,
    channel_id        TEXT NOT NULL,
    source_label      TEXT NOT NULL DEFAULT '',
    summary           TEXT NOT NULL,
    source_excerpt    TEXT NOT NULL,
    mood_tags         TEXT[] NOT NULL DEFAULT '{}',
    participant_ids   TEXT[] NOT NULL DEFAULT '{}',
    importance        REAL NOT NULL DEFAULT 0.5,
    embedding         VECTOR(1024),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_recalled_at  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_episodic_created ON episodic_memories (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_episodic_vec ON episodic_memories USING hnsw (embedding vector_cosine_ops);

-- 3. Dynamic Meme / Expression Pool (natural-selection vitality)
CREATE TABLE IF NOT EXISTS dynamic_memes (
    meme_id           TEXT PRIMARY KEY,
    scope_channel_id  TEXT NOT NULL,
    kind              TEXT NOT NULL CHECK (kind IN ('meme', 'slang', 'habit', 'alias_hint')),
    phrase            TEXT NOT NULL,
    meaning_and_vibe  TEXT NOT NULL,
    vitality          REAL NOT NULL DEFAULT 50.0,
    hit_count         INT NOT NULL DEFAULT 1,
    positive_hits     INT NOT NULL DEFAULT 0,
    negative_hits     INT NOT NULL DEFAULT 0,
    embedding         VECTOR(1024),
    last_triggered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 4. Utterance Feedback Loop (4-state attribution + warm highlights + short-term lessons)
CREATE TABLE IF NOT EXISTS utterance_feedback (
    utterance_id      TEXT PRIMARY KEY,
    channel_id        TEXT NOT NULL,
    bot_bubbles       JSONB NOT NULL,
    used_meme_ids     TEXT[] NOT NULL DEFAULT '{}',
    inner_monologue   TEXT NOT NULL,
    state_snapshot    JSONB NOT NULL DEFAULT '{}',
    outcome           TEXT NOT NULL DEFAULT 'pending'
                      CHECK (outcome IN ('pending', 'warm', 'neutral_end', 'cold_ignored', 'awkward_correction')),
    delta_battery     REAL NOT NULL DEFAULT 0.0,
    lesson_note       TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    evaluated_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_feedback_channel_outcome ON utterance_feedback (channel_id, outcome, created_at DESC);

-- 5. Lingering Thoughts (dream / world_sense afterthoughts)
CREATE TABLE IF NOT EXISTS lingering_thoughts (
    thought_id        TEXT PRIMARY KEY,
    channel_id        TEXT NOT NULL,
    thought_text      TEXT NOT NULL,
    evidence_excerpt  TEXT NOT NULL,
    mood_affinity     TEXT NOT NULL DEFAULT 'neutral',
    source            TEXT NOT NULL DEFAULT 'dream' CHECK (source IN ('dream', 'world_sense')),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at        TIMESTAMPTZ NOT NULL,
    used_at           TIMESTAMPTZ
);

-- 6. Short-Term World Context (TTL-governed surfing impressions)
CREATE TABLE IF NOT EXISTS world_context_items (
    item_id           TEXT PRIMARY KEY,
    topic             TEXT NOT NULL,
    subjective_take   TEXT NOT NULL,
    source_url        TEXT NOT NULL DEFAULT '',
    related_aliases   TEXT[] NOT NULL DEFAULT '{}',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at        TIMESTAMPTZ NOT NULL
);

-- 7. Bounded Core Persona Proposals (hard cap = 10 pending)
CREATE TABLE IF NOT EXISTS core_persona_proposals (
    proposal_id       TEXT PRIMARY KEY,
    proposed_change   TEXT NOT NULL,
    rationale         TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'approved', 'rejected', 'evicted')),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 8. Personal Sticker Library (stolen & vision-tagged stickers)
CREATE TABLE IF NOT EXISTS sticker_library (
    sticker_id        TEXT PRIMARY KEY,
    sha256            TEXT UNIQUE NOT NULL,
    local_path        TEXT NOT NULL,
    emotion_tags      TEXT[] NOT NULL DEFAULT '{}',
    vibe_note         TEXT NOT NULL DEFAULT '',
    vitality          REAL NOT NULL DEFAULT 50.0,
    embedding         VECTOR(1024),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at      TIMESTAMPTZ
);

-- 9. Qzone Activity Log (dedup likes/comments/posts)
CREATE TABLE IF NOT EXISTS qzone_activity_log (
    activity_id       TEXT PRIMARY KEY,
    post_id           TEXT NOT NULL,
    author_id         TEXT NOT NULL DEFAULT '',
    action            TEXT NOT NULL CHECK (action IN ('post', 'like', 'comment')),
    content           TEXT NOT NULL DEFAULT '',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_qzone_dedup ON qzone_activity_log (post_id, action);

-- 10. Serialized Global + Per-Channel Agent State Snapshot
CREATE TABLE IF NOT EXISTS agent_state_kv (
    state_key         TEXT PRIMARY KEY,
    payload           JSONB NOT NULL,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
