-- EchoSea v3 Stage 6.2: Idempotent migration extending scheduled_commitments
-- with recurrence ('once' | 'daily') and ignored_streak for anthropomorphic fade-out.

ALTER TABLE scheduled_commitments
    ADD COLUMN IF NOT EXISTS recurrence TEXT NOT NULL DEFAULT 'once';

ALTER TABLE scheduled_commitments
    ADD COLUMN IF NOT EXISTS ignored_streak INTEGER NOT NULL DEFAULT 0;
