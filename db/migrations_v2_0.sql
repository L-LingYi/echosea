-- EchoSea v2.0.0 Schema Migration (Idempotent)
-- 1. Migrate memory_episodes.embedding from vector(1536) to vector(1024) & backfill from embedding_json.
-- 2. Add contradiction-resolution columns (invalidated_at, superseded_by_id) on memory_episodes.
-- 3. Add sticker feedback weighting columns (negative_reactions, selection_weight) on sticker_assets.
-- 4. Expand model_providers.slot CHECK constraint to include 'asr'.
-- 5. Create expression_bank & scheduled_followups tables.

DO $$
DECLARE
    col_type TEXT;
BEGIN
    SELECT format_type(a.atttypid, a.atttypmod)
    INTO col_type
    FROM pg_attribute a
    JOIN pg_class c ON a.attrelid = c.oid
    WHERE c.relname = 'memory_episodes'
      AND a.attname = 'embedding'
      AND NOT a.attisdropped;

    IF col_type IS NOT NULL AND col_type <> 'vector(1024)' THEN
        ALTER TABLE memory_episodes
            ALTER COLUMN embedding TYPE vector(1024) USING NULL;
    ELSIF col_type IS NULL THEN
        ALTER TABLE memory_episodes
            ADD COLUMN embedding vector(1024);
    END IF;
END $$;

UPDATE memory_episodes
SET embedding = (embedding_json::text)::vector(1024)
WHERE embedding IS NULL
  AND embedding_json IS NOT NULL
  AND jsonb_typeof(embedding_json) = 'array'
  AND jsonb_array_length(embedding_json) = 1024;

ALTER TABLE memory_episodes
    ADD COLUMN IF NOT EXISTS invalidated_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS superseded_by_id BIGINT;

CREATE INDEX IF NOT EXISTS ix_memory_episodes_active_valid
    ON memory_episodes (is_archived, invalidated_at);

ALTER TABLE sticker_assets
    ADD COLUMN IF NOT EXISTS negative_reactions INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS selection_weight DOUBLE PRECISION NOT NULL DEFAULT 1.0;

DO $$
DECLARE
    con_name TEXT;
BEGIN
    FOR con_name IN
        SELECT conname
        FROM pg_constraint
        WHERE conrelid = 'model_providers'::regclass
          AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%slot%'
    LOOP
        EXECUTE format('ALTER TABLE model_providers DROP CONSTRAINT %I', con_name);
    END LOOP;

    ALTER TABLE model_providers
        ADD CONSTRAINT ck_model_providers_slot
        CHECK (slot IN ('main_brain', 'gatekeeper', 'reflection', 'embedding', 'tts', 'web_search', 'asr'));
END $$;

CREATE TABLE IF NOT EXISTS expression_bank (
    id                  BIGSERIAL PRIMARY KEY,
    situation           VARCHAR(256) NOT NULL,
    style_reply         TEXT NOT NULL,
    tone_tag            VARCHAR(32) NOT NULL DEFAULT 'casual',
    scene               VARCHAR(16) NOT NULL DEFAULT 'all',
    source              VARCHAR(24) NOT NULL DEFAULT 'seed',
    embedding_json      JSONB,
    is_enabled          BOOLEAN NOT NULL DEFAULT TRUE,
    usage_count         INTEGER NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS scheduled_followups (
    id                  BIGSERIAL PRIMARY KEY,
    scene               VARCHAR(16) NOT NULL DEFAULT 'group',
    group_id            BIGINT,
    qq_id               BIGINT NOT NULL,
    topic               VARCHAR(160) NOT NULL,
    context_summary     TEXT NOT NULL DEFAULT '',
    due_at              TIMESTAMPTZ NOT NULL,
    status              VARCHAR(24) NOT NULL DEFAULT 'pending',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sent_at             TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS ix_scheduled_followups_due_status
    ON scheduled_followups (status, due_at);
