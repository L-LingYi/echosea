-- EchoSea v2.4.0: Multi-Subject Episodic Memory & Provenance Verification
ALTER TABLE memory_episodes
    ADD COLUMN IF NOT EXISTS subject_qq BIGINT NULL,
    ADD COLUMN IF NOT EXISTS participant_qqs JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS evidence_msg_ids JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE INDEX IF NOT EXISTS ix_memory_episodes_subject_qq
    ON memory_episodes (subject_qq);

-- Backfill subject_qq from qq_id where unset
UPDATE memory_episodes
   SET subject_qq = qq_id
 WHERE subject_qq IS NULL AND qq_id IS NOT NULL;
