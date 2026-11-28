-- EchoSea v2.1.1 Schema Migration (Idempotent)
-- 1. Add 4-tier contextual privacy columns on memory_episodes.
-- 2. Create action_audit_logs and pending_admin_approvals tables.

ALTER TABLE memory_episodes
    ADD COLUMN IF NOT EXISTS privacy_tier VARCHAR(8) NOT NULL DEFAULT 'L2',
    ADD COLUMN IF NOT EXISTS privacy_summary TEXT NOT NULL DEFAULT '';

UPDATE memory_episodes
SET privacy_tier = 'L0'
WHERE scope IN ('public_group', 'self')
  AND privacy_tier = 'L2';

CREATE INDEX IF NOT EXISTS ix_memory_episodes_privacy_tier
    ON memory_episodes (privacy_tier, scope, is_archived);

CREATE TABLE IF NOT EXISTS action_audit_logs (
    id                  BIGSERIAL PRIMARY KEY,
    request_id          VARCHAR(64),
    action_type         VARCHAR(48) NOT NULL,
    actor_qq            BIGINT,
    target_qq           BIGINT,
    group_id            BIGINT,
    decision_source     VARCHAR(32) NOT NULL DEFAULT 'auto',
    status              VARCHAR(32) NOT NULL DEFAULT 'ok',
    summary             TEXT NOT NULL DEFAULT '',
    receipt_json        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_action_audit_logs_type_created
    ON action_audit_logs (action_type, created_at DESC);

CREATE INDEX IF NOT EXISTS ix_action_audit_logs_actor
    ON action_audit_logs (actor_qq);

CREATE TABLE IF NOT EXISTS pending_admin_approvals (
    id                  BIGSERIAL PRIMARY KEY,
    approval_code       VARCHAR(16) UNIQUE NOT NULL,
    event_type          VARCHAR(32) NOT NULL,
    flag                VARCHAR(256) NOT NULL DEFAULT '',
    sub_type            VARCHAR(32) NOT NULL DEFAULT '',
    requester_qq        BIGINT NOT NULL,
    requester_name      VARCHAR(128) NOT NULL DEFAULT '',
    group_id            BIGINT,
    comment             TEXT NOT NULL DEFAULT '',
    payload_json        JSONB NOT NULL DEFAULT '{}'::jsonb,
    status              VARCHAR(24) NOT NULL DEFAULT 'pending',
    resolved_by         BIGINT,
    resolution_note     TEXT NOT NULL DEFAULT '',
    expires_at          TIMESTAMPTZ NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at         TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS ix_pending_admin_approvals_status_exp
    ON pending_admin_approvals (status, expires_at);
