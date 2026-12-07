---
description: EchoSea tiered testing, single-roundtrip deployment, and dialogue quality guardrails
---

# EchoSea Workspace Guidelines

## 1. Tiered Testing & Low-Noise Output
- Always set `PYTHONPATH=d:\LingYi\echosea\backend` and use `.test_env\Scripts\python.exe -m pytest`.
- **Default for targeted edits / hotfixes**: Run only the affected test file(s) with `-q -W ignore --tb=short` (suppresses 200+ deprecation warnings to save time and tokens).
- **Full suite (`-n 4 -q -W ignore`)**: Run only before committing/pushing to GitHub or after cross-module core refactors. Do not use `-n auto` on timing-sensitive debouncer tests if CPU contention causes flakiness.

## 2. Frontend Build (Windows)
- In `web/`, invoke `npm.cmd run build` (not `npm`, which is blocked by PowerShell `npm.ps1` execution policy).
- When `frontend/assets/` hashes change, remove stale hashed assets on the server during sync.

## 3. Minimal-Roundtrip Server Deployment (`38.76.201.243:/opt/companion-system-v1`)
- **Persona / config-only updates** (`persona.json`, `daily_digest` settings): Update PostgreSQL (`persona_versions` / `system_configs`) directly without rebuilding `companion-core`.
- **Code / frontend deploys**: Avoid multi-file SFTP loops that can drop on SSH handshake. Bundle modified files as an in-memory `.tar.gz` (`base64`), upload + extract + run DB updates in a single SSH `exec_command` with connect retries, and launch `nohup bash -lc 'cd /opt/companion-system-v1 && docker compose up -d --build companion-core' >/tmp/echosea_build.log 2>&1 </dev/null &`.
- Use `schedule` to wait ~25–40s instead of spin-polling; if BuildKit fails with a missing snapshot error, run `docker builder prune -f` once before rebuilding.
- **Never DELETE rows from `qq_identities`** (`chat_messages` / `memory_episodes` cascade-delete). To clean a polluted profile, `UPDATE` `public_profile`/`private_profile` fields instead; take a `pg_dump` before any destructive SQL.

## 4. Dialogue Quality & Anti-Truncation Invariants
- Never rely solely on mid-sentence string deletion for `banned_phrases`; trigger `find_banned_phrase_hit()` colloquial rewrite first (`brain_service.py`) before `sanitize_anti_ai_flavor()`.
- Keep `disable_thinking=True` on short-budget / `soft_entry` `main_brain` calls and preserve the `finish_reason == "length"` thinking-disabled retry in `ModelHubService.chat_complete()` so reasoning tokens never truncate replies mid-sentence.
