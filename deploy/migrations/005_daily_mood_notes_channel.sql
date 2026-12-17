-- Idempotent migration: isolate daily_mood_notes by (note_date, channel_id)
ALTER TABLE daily_mood_notes
    ADD COLUMN IF NOT EXISTS channel_id TEXT NOT NULL DEFAULT '';

DO $$
DECLARE
    pk_cols INT;
BEGIN
    SELECT count(*) INTO pk_cols
    FROM pg_constraint c
    JOIN pg_class t ON t.oid = c.conrelid
    WHERE t.relname = 'daily_mood_notes'
      AND c.contype = 'p'
      AND array_length(c.conkey, 1) = 1;

    IF pk_cols > 0 THEN
        ALTER TABLE daily_mood_notes DROP CONSTRAINT IF EXISTS daily_mood_notes_pkey;
        ALTER TABLE daily_mood_notes ADD PRIMARY KEY (note_date, channel_id);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_daily_mood_notes_channel_created
    ON daily_mood_notes (channel_id, created_at DESC);
