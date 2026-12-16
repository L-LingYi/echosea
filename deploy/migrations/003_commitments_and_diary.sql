-- Stage 6 Round 1: Personal single-shot commitments & Dreamer bedtime mood continuity (idempotent)

CREATE TABLE IF NOT EXISTS scheduled_commitments (
    id                TEXT PRIMARY KEY,
    channel_id        TEXT NOT NULL,
    channel_type      TEXT NOT NULL DEFAULT 'group',
    instigator_id     TEXT NOT NULL DEFAULT '',
    instigator_alias  TEXT NOT NULL DEFAULT '',
    target_user_id    TEXT NOT NULL DEFAULT '',
    target_alias      TEXT NOT NULL DEFAULT '',
    action_summary    TEXT NOT NULL,
    due_at            TIMESTAMPTZ NOT NULL,
    max_runs          INT NOT NULL DEFAULT 1 CHECK (max_runs = 1),
    run_count         INT NOT NULL DEFAULT 0,
    status            TEXT NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'done', 'cancelled', 'expired')),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    executed_at       TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_commitments_status_due
    ON scheduled_commitments (status, due_at);

CREATE INDEX IF NOT EXISTS idx_commitments_channel_status
    ON scheduled_commitments (channel_id, status);

CREATE TABLE IF NOT EXISTS daily_mood_notes (
    note_date         TEXT PRIMARY KEY,
    note_text         TEXT NOT NULL,
    mood_tag          TEXT NOT NULL DEFAULT '',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_daily_mood_notes_created
    ON daily_mood_notes (created_at DESC);
