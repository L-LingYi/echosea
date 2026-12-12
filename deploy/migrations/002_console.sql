-- EchoSea v3 Stage 3 Console incremental migration (idempotent)
-- Safe to run repeatedly on existing echosea_v3 databases.

ALTER TABLE sticker_library
    ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE core_persona_proposals
    ADD COLUMN IF NOT EXISTS source_excerpt TEXT NOT NULL DEFAULT '';
