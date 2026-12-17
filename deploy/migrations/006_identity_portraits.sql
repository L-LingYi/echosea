-- Idempotent migration: add structured portrait_json to identities table
ALTER TABLE identities
    ADD COLUMN IF NOT EXISTS portrait_json JSONB NOT NULL DEFAULT '{}'::jsonb;
