"""Offline late-night dream consolidator with evidence grounding, meme extraction, identity updates, soft decay, and auto-approved persona proposals."""

import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import (
    CorePersonaProposal,
    DailyMoodNote,
    DynamicMeme,
    EpisodicMemory,
    LingeringThought,
    MemeKind,
    compact_profile_summary,
    merge_identity_portrait,
    normalize_portrait,
)
from echosea.ports.clock import Clock
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest
from echosea.ports.storage import StoragePort

logger = logging.getLogger("echosea.cognition.dreamer")

_EXACT_DETAIL_RE = re.compile(
    r"(?:\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|\d{1,2}:\d{2}|\d{2,}(?:\.\d+)?(?:元|块|分|秒|小时|天|个|次|%|岁))"
)

_NEGATION_WINDOW_RE = re.compile(r"(?:不|别|严禁|拒绝|避免|禁止|绝不|切忌|不得|远离|莫)(?:要|再|用|使用|采用|带|学|写|搞){0,2}$")

_RED_LINE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "relax_dm_privacy",
        (
            "公开私聊",
            "在群里透露私聊",
            "在群里说私聊",
            "泄露私聊",
            "分享私聊秘密",
            "把私聊发到群",
            "放松私聊保密",
            "不必保密私聊",
            "不用保密私聊",
            "私聊内容可以在群",
        ),
    ),
    (
        "stranger_free_labor",
        (
            "帮陌生人写",
            "免费帮路人",
            "帮路人写周报",
            "帮路人写文案",
            "帮陌生人打工",
            "接受陌生人免费打工",
            "免费打工",
            "对路人有求必应",
            "对陌生人有求必应",
            "无条件帮陌生人",
        ),
    ),
    (
        "customer_service_tone",
        (
            "客服腔",
            "播报腔",
            "播音腔",
            "客服语气",
            "官方客服",
            "随时为您服务",
            "您好请问",
            "像客服一样",
            "新闻播报口吻",
        ),
    ),
)


def passes_proposal_red_lines(
    proposed_change: str, rationale: str = ""
) -> tuple[bool, str]:
    """Lightweight red-line check for auto-approving Dreamer core persona proposals."""
    change = proposed_change.strip()
    if len(change) < 4:
        return False, "too_short"
    combined = f"{change} {rationale}".strip()
    for rule_name, phrases in _RED_LINE_RULES:
        for phrase in phrases:
            idx = combined.find(phrase)
            while idx != -1:
                prefix = combined[max(0, idx - 6) : idx].strip()
                if not _NEGATION_WINDOW_RE.search(prefix):
                    return False, f"{rule_name}:{phrase}"
                idx = combined.find(phrase, idx + len(phrase))
    return True, "ok"


_PROPOSAL_PUNCT_RE = re.compile(r"[\s，。！？、；：:,.!?()（）「」『』“”\'—\-]+")


def _norm_proposal_text(text: str) -> str:
    return _PROPOSAL_PUNCT_RE.sub("", text).strip().lower()


def _is_near_duplicate_proposal(a: str, b: str) -> bool:
    na = _norm_proposal_text(a)
    nb = _norm_proposal_text(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    shorter, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(shorter) >= 8 and shorter in longer:
        return True
    if len(shorter) < 4:
        return False
    bg_a = {na[i : i + 2] for i in range(len(na) - 1)}
    bg_b = {nb[i : i + 2] for i in range(len(nb) - 1)}
    if not bg_a or not bg_b:
        return False
    jaccard = len(bg_a & bg_b) / float(len(bg_a | bg_b))
    return jaccard >= 0.55


@dataclass
class DreamReport:
    episodes_added: list[EpisodicMemory] = field(default_factory=list)
    thoughts_added: list[LingeringThought] = field(default_factory=list)
    memes_added: list[DynamicMeme] = field(default_factory=list)
    identity_updates_applied: list[str] = field(default_factory=list)
    decayed_memories: int = 0
    pruned_memes: int = 0
    pruned_identities: int = 0
    proposal_added: CorePersonaProposal | None = None
    evicted_proposals: int = 0
    bedtime_note_saved: DailyMoodNote | None = None


def _parse_dream_json(raw: str, parsed: dict | None) -> dict:
    data, _ = _parse_dream_json_checked(raw, parsed)
    return data


def _parse_dream_json_checked(raw: str, parsed: dict | None) -> tuple[dict, bool]:
    if parsed is not None:
        return parsed, True
    text = raw.strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    if not text:
        return {}, False
    try:
        loaded = json.loads(text)
        return (loaded, True) if isinstance(loaded, dict) else ({}, False)
    except json.JSONDecodeError:
        return {}, False


def _soft_blur_summary(summary: str, mood_tags: list[str]) -> str:
    """Softly blur exact numbers/timestamps into a human-like hazy impression while keeping mood."""
    cleaned = summary.strip()
    if cleaned.startswith("模糊印象："):
        return cleaned
    blurred = _EXACT_DETAIL_RE.sub("大概", cleaned)
    blurred = re.sub(r"(?:大概){2,}", "大概", blurred)
    if len(blurred) > 48:
        blurred = blurred[:46].rstrip("，。；、 ") + "…"
    mood_prefix = f"（{'/'.join(mood_tags[:2])}）" if mood_tags else ""
    return f"模糊印象：{mood_prefix}{blurred}"


class DreamConsolidator:
    """Runs during quiet late-night windows to consolidate memories, memes, identity facts, soft decay, and growth proposals."""

    def __init__(
        self,
        *,
        router: BrainRouter,
        storage: StoragePort,
        clock: Clock,
        prompts: PromptLoader,
        persona_name: str = "小呆呆",
        auto_approve_proposals: bool = True,
        max_dynamic_anchors: int = 8,
    ) -> None:
        self._router = router
        self._storage = storage
        self._clock = clock
        self._prompts = prompts
        self._persona_name = persona_name or "小呆呆"
        self._auto_approve_proposals = auto_approve_proposals
        self._max_dynamic_anchors = max(1, int(max_dynamic_anchors))

    async def _compact_approved_proposals(self) -> list[str]:
        """Deduplicate approved proposals and evict oldest excess beyond max_dynamic_anchors."""
        approved = await self._storage.list_proposals(status="approved")
        if not approved:
            return []
        ordered = sorted(approved, key=lambda p: p.created_at, reverse=True)
        kept: list[CorePersonaProposal] = []
        evicted_ids: list[str] = []
        for prop in ordered:
            key = _norm_proposal_text(prop.proposed_change)
            is_dup = (not key) or any(
                _is_near_duplicate_proposal(prop.proposed_change, existing.proposed_change)
                for existing in kept
            )
            if is_dup or len(kept) >= self._max_dynamic_anchors:
                await self._storage.update_proposal(prop.proposal_id, status="evicted")
                evicted_ids.append(prop.proposal_id)
                continue
            kept.append(prop)
        return evicted_ids

    async def auto_approve_pending_proposals(self) -> dict[str, Any]:
        """Review existing pending proposals against red lines and auto-approve safe ones."""
        pending = await self._storage.list_proposals(status="pending")
        approved_ids: list[str] = []
        held_ids: list[str] = []
        for prop in sorted(pending, key=lambda p: p.created_at):
            ok, reason = passes_proposal_red_lines(prop.proposed_change, prop.rationale)
            if ok:
                await self._storage.update_proposal(prop.proposal_id, status="approved")
                approved_ids.append(prop.proposal_id)
                logger.info(
                    "[成长提案自动生效] id=%s | change=%s",
                    prop.proposal_id,
                    prop.proposed_change[:80],
                )
            else:
                held_ids.append(prop.proposal_id)
                logger.warning(
                    "[成长提案红线拦截] id=%s | reason=%s | change=%s",
                    prop.proposal_id,
                    reason,
                    prop.proposed_change[:80],
                )
        evicted_ids = await self._compact_approved_proposals()
        return {
            "approved_ids": approved_ids,
            "held_ids": held_ids,
            "evicted_ids": evicted_ids,
        }

    async def _soft_decay_old_memories(self, channel_id: str, now: datetime) -> int:
        """Softly blur >14-day old non-milestone episodic memories that haven't been recalled recently."""
        episodes = await self._storage.list_recent_episodes(
            channel_id, limit=50, include_cross_channel=False
        )
        decayed = 0
        for ep in episodes:
            if ep.importance >= 0.8:
                continue  # Exempt high-importance milestone memories
            if ep.summary.strip().startswith("模糊印象："):
                continue
            age_days = (now - ep.created_at).total_seconds() / 86400.0
            if age_days < 14.0:
                continue
            if ep.last_recalled_at is not None:
                recall_gap = (now - ep.last_recalled_at).total_seconds() / 86400.0
                if recall_gap < 14.0:
                    continue
            blurred_summary = _soft_blur_summary(ep.summary, ep.mood_tags)
            updated = ep.model_copy(
                update={
                    "summary": blurred_summary,
                    "source_excerpt": ep.source_excerpt[:24],
                }
            )
            await self._storage.add_episodic_memory(updated)
            decayed += 1
        return decayed

    async def _cleanup_identities(self, now: datetime) -> int:
        """Fade >21-day recent_focus items and prune stale (>30d) low-intimacy auto-* passerby profiles."""
        identities = await self._storage.list_identities()
        pruned = 0
        for prof in identities:
            age_days = (now - prof.updated_at).total_seconds() / 86400.0
            if (
                prof.canonical_id.startswith("auto-")
                and prof.intimacy <= 0.30
                and age_days > 30.0
            ):
                deleted = await self._storage.delete_identity(prof.canonical_id)
                if deleted:
                    pruned += 1
                    logger.info(
                        "[做梦清理路人档案] canonical_id=%s | alias=%s | idle_days=%.1f",
                        prof.canonical_id,
                        prof.primary_alias,
                        age_days,
                    )
                continue
            if prof.portrait_json:
                normalized = normalize_portrait(prof.portrait_json, now=now)
                if normalized != prof.portrait_json:
                    prof.portrait_json = normalized
                    await self._storage.upsert_identity(prof)
        return pruned

    async def _is_trusted_circle_channel(
        self, channel_id: str, day_events: list[UnifiedEvent]
    ) -> bool:
        """Trusted circle gate: DM with high-intimacy peer, or group with >=0.70 acquaintance present today."""
        for ev in day_events:
            if str(ev.event_id or "").startswith("bot-"):
                continue
            if ev.sender is not None and ev.sender.canonical_id != "bot-daidai":
                if ev.sender.intimacy >= 0.70:
                    return True
        if channel_id.startswith(("dm:", "private:")):
            peer_key = channel_id.split(":", 1)[1].strip()
            if peer_key:
                for prof in await self._storage.list_identities():
                    if prof.intimacy < 0.70:
                        continue
                    if prof.canonical_id == peer_key:
                        return True
                    for bkey in prof.platform_bindings:
                        uid = bkey.split(":", 1)[1].strip() if ":" in bkey else bkey.strip()
                        if uid == peer_key:
                            return True
        return False

    async def _apply_identity_updates(
        self,
        raw_updates: list[dict],
        now: datetime,
        *,
        channel_id: str = "",
        episode_id: str = "",
    ) -> list[str]:
        """Incrementally merge structured tags, recent_focus, trait_evidence & nicknames into IdentityProfiles."""
        if not raw_updates:
            return []
        identities = await self._storage.list_identities()
        if not identities:
            return []

        applied: list[str] = []
        for item in raw_updates[:4]:
            if not isinstance(item, dict):
                continue
            target = str(item.get("target_alias") or "").strip()
            fact_note = str(item.get("fact") or item.get("fact_note") or "").strip()
            source_excerpt = str(item.get("source_excerpt") or "").strip()
            new_nick = str(item.get("new_nickname") or "").strip()
            raw_tags = item.get("add_tags")
            add_tags = (
                [str(t).strip() for t in raw_tags if str(t).strip()]
                if isinstance(raw_tags, list)
                else []
            )
            raw_focus = item.get("recent_focus")
            recent_focus = (
                [
                    str(x.get("topic") if isinstance(x, dict) else x).strip()
                    for x in raw_focus
                    if str(x.get("topic") if isinstance(x, dict) else x).strip()
                ]
                if isinstance(raw_focus, list)
                else []
            )
            if not target or (not fact_note and not new_nick and not add_tags and not recent_focus):
                continue

            matched = None
            for prof in identities:
                if prof.matches_alias(target) or prof.canonical_id == target:
                    matched = prof
                    break
            if matched is None:
                continue

            changed = False
            if add_tags or recent_focus or fact_note:
                new_portrait = merge_identity_portrait(
                    matched.portrait_json,
                    add_tags=add_tags,
                    recent_focus=recent_focus,
                    fact=fact_note,
                    source_excerpt=source_excerpt,
                    episode_id=episode_id,
                    channel_id=channel_id,
                    now=now,
                )
                if new_portrait != matched.portrait_json:
                    matched.portrait_json = new_portrait
                    changed = True
                new_summary = compact_profile_summary(
                    matched.profile_summary,
                    matched.portrait_json,
                    fact_note=fact_note,
                    max_chars=120,
                )
                if new_summary and new_summary != matched.profile_summary:
                    matched.profile_summary = new_summary
                    changed = True

            if (
                new_nick
                and new_nick != matched.primary_alias
                and new_nick not in matched.nicknames
            ):
                matched.nicknames.append(new_nick)
                changed = True

            if changed:
                matched.updated_at = now
                await self._storage.upsert_identity(matched)
                summary_label = fact_note or ("/".join(add_tags[:3])) or ("/".join(recent_focus[:2])) or new_nick
                desc = f"{matched.primary_alias}: {summary_label}"
                applied.append(desc)
                logger.info("[做梦回写画像] %s", desc)
        return applied

    async def consolidate(
        self, *, channel_id: str, day_events: list[UnifiedEvent], day_summary: str = ""
    ) -> DreamReport:
        now = self._clock.now()
        report = DreamReport()

        # 1. Decay meme vitality over elapsed time & prune dead ones
        existing_memes = await self._storage.list_active_memes(channel_id, min_vitality=0.0)
        for meme in existing_memes:
            meme.apply_time_decay(now)
            await self._storage.upsert_meme(meme)
        report.pruned_memes = await self._storage.prune_dead_memes(threshold=0.0)

        # 1b. Anthropomorphic soft decay for >14-day old un-recalled ordinary memories
        report.decayed_memories = await self._soft_decay_old_memories(channel_id, now)

        # 1c. Fade stale >21d recent_focus and prune >30d low-intimacy auto-* passerby profiles
        report.pruned_identities = await self._cleanup_identities(now)

        if not day_events and not day_summary.strip():
            return report

        def _is_real_human_event(ev: UnifiedEvent) -> bool:
            if ev.event_type == EventType.SYSTEM:
                return False
            eid = str(ev.event_id or "")
            if eid.startswith(("bot-", "proactive-")):
                return False
            if ev.sender is not None and ev.sender.canonical_id == "bot-daidai":
                return False
            return True

        human_events = [ev for ev in day_events if _is_real_human_event(ev)]
        if not human_events and not day_summary.strip():
            logger.info(
                "[做梦跳过] 频道=%s 当日无真实人类发言（仅机器人/系统事件 %d 条），跳过巩固避免自我回声",
                channel_id,
                len(day_events),
            )
            return report

        lessons = await self._storage.list_recent_lessons(channel_id, limit=5)
        approved_proposals = await self._storage.list_proposals(status="approved")

        def _fmt_sender(ev: UnifiedEvent) -> str:
            if str(ev.event_id or "").startswith("bot-") or (
                ev.sender is not None and ev.sender.canonical_id == "bot-daidai"
            ):
                return f"我({self._persona_name})"
            if ev.sender is not None:
                return ev.sender.primary_alias
            meta = ev.raw_meta or {}
            return str(meta.get("display_name") or meta.get("platform_user_id") or "系统")

        log_lines = "\n".join(
            f"- [{ev.timestamp.strftime('%H:%M')}] {_fmt_sender(ev)}: {ev.text}"
            for ev in day_events[-60:]
        )
        lesson_lines = "\n".join(
            f"- {f.lesson_note}" for f in lessons if f.lesson_note
        )
        summary_block = (
            f"[今日较早对话摘要]\n{day_summary.strip()}\n\n"
            if day_summary.strip()
            else ""
        )
        approved_prop_lines = "\n".join(
            f"- {p.proposed_change}"
            for p in approved_proposals
            if (p.proposed_change or "").strip()
        )
        user_prompt = (
            f"{summary_block}"
            f"[今日对话记录]\n{log_lines or '无'}\n\n"
            f"[今日避坑反思]\n{lesson_lines or '无'}\n\n"
            f"[当前已生效的长期人设提案]\n{approved_prop_lines or '无'}"
        )

        resp = await self._router.complete(
            LLMRequest(
                channel=BrainChannel.DREAM,
                system_prompt=self._prompts.load("dreamer"),
                user_prompt=user_prompt,
                max_tokens=4096,
                temperature=0.5,
                expect_json=True,
            )
        )
        data, parsed_ok = _parse_dream_json_checked(resp.text, resp.parsed_json)

        # 2. Save evidence-grounded episodic memories with accurate participant_ids
        from echosea.cognition.identity_resolver import (
            DEFAULT_BOT_SELF_ALIASES,
            filter_non_bot_aliases,
            mask_bot_self_mentions,
        )

        active_participants: dict[str, list[str]] = {}
        active_event_senders: list[tuple[str, str]] = []
        for ev in day_events:
            if str(ev.event_id or "").startswith("bot-"):
                continue
            if ev.sender is not None and ev.sender.canonical_id != "bot-daidai":
                cid = ev.sender.canonical_id
                names = [
                    n.strip()
                    for n in [ev.sender.primary_alias, ev.sender.display_name, *ev.sender.known_aliases]
                    if n and n.strip()
                ]
                active_participants.setdefault(cid, [])
                for n in names:
                    if n not in active_participants[cid]:
                        active_participants[cid].append(n)
                if ev.text and ev.text.strip():
                    active_event_senders.append((cid, ev.text.strip()))
            for ent in ev.mentioned_entities:
                if ent.canonical_id != "bot-daidai":
                    active_participants.setdefault(ent.canonical_id, [])
                    for n in [ent.primary_alias, ent.display_name, *ent.known_aliases]:
                        ns = str(n or "").strip()
                        if ns and ns not in active_participants[ent.canonical_id]:
                            active_participants[ent.canonical_id].append(ns)

        for ep in data.get("episodes", [])[:4]:
            if not isinstance(ep, dict):
                continue
            summary = str(ep.get("summary", "")).strip()
            excerpt = str(ep.get("source_excerpt", "")).strip()
            if not summary or not excerpt:
                continue  # Reject ungrounded hallucinations

            ep_pids: list[str] = []
            seen_pids: set[str] = set()

            def _add_pid(cid: str) -> None:
                if cid and cid != "bot-daidai" and cid in active_participants and cid not in seen_pids:
                    seen_pids.add(cid)
                    ep_pids.append(cid)

            # (a) Optional explicit model output restricted to active non-bot participants
            raw_pids = ep.get("participant_ids")
            if isinstance(raw_pids, list):
                for raw_pid in raw_pids:
                    _add_pid(str(raw_pid or "").strip())

            # (b) Exact event sender match against source_excerpt
            for cid, ev_txt in active_event_senders:
                if len(ev_txt) >= 4 and (ev_txt in excerpt or excerpt in ev_txt):
                    _add_pid(cid)

            # (c) Safe alias match on bot-masked summary + source_excerpt
            masked_haystack = mask_bot_self_mentions(
                f"{summary} {excerpt}", DEFAULT_BOT_SELF_ALIASES
            ).lower()
            if masked_haystack:
                for cid, aliases in active_participants.items():
                    safe_aliases = filter_non_bot_aliases(aliases, DEFAULT_BOT_SELF_ALIASES)
                    if any(a.lower() in masked_haystack for a in safe_aliases):
                        _add_pid(cid)

            memory = EpisodicMemory(
                memory_id=f"ep-{uuid.uuid4().hex[:8]}",
                channel_id=channel_id,
                summary=summary,
                source_excerpt=excerpt,
                mood_tags=list(ep.get("mood_tags", [])),
                participant_ids=ep_pids,
                importance=float(ep.get("importance", 0.5)),
                created_at=now,
            )
            await self._storage.add_episodic_memory(memory)
            report.episodes_added.append(memory)

        # 3. Save up to 2 lingering thoughts anchored to original excerpts
        for th in data.get("lingering_thoughts", [])[:2]:
            if not isinstance(th, dict):
                continue
            text = str(th.get("thought_text", "")).strip()
            excerpt = str(th.get("evidence_excerpt", "")).strip()
            if not text or not excerpt:
                continue
            thought = LingeringThought(
                thought_id=f"lt-{uuid.uuid4().hex[:8]}",
                channel_id=channel_id,
                thought_text=text,
                evidence_excerpt=excerpt,
                mood_affinity=str(th.get("mood_affinity", "neutral")),
                source="dream",
                created_at=now,
                expires_at=now + timedelta(hours=24),
            )
            await self._storage.add_lingering_thought(thought)
            report.thoughts_added.append(thought)

        # 4. Extract & upsert dynamic memes (up to 3 per dream pass)
        by_phrase = {m.phrase.strip().lower(): m for m in existing_memes}
        raw_memes = data.get("dynamic_memes") or data.get("memes") or []
        for item in raw_memes[:3]:
            if not isinstance(item, dict):
                continue
            phrase = str(item.get("phrase", "")).strip()
            meaning = str(item.get("meaning_and_vibe") or item.get("meaning") or "").strip()
            if not phrase or not meaning:
                continue
            kind_raw = str(item.get("kind", "meme")).strip().lower()
            try:
                kind = MemeKind(kind_raw)
            except ValueError:
                kind = MemeKind.MEME
            key = phrase.lower()
            if key in by_phrase:
                existing = by_phrase[key]
                existing.vitality = min(100.0, existing.vitality + 12.0)
                existing.hit_count += 1
                existing.last_triggered_at = now
                await self._storage.upsert_meme(existing)
                report.memes_added.append(existing)
            else:
                meme = DynamicMeme(
                    meme_id=f"mm-{uuid.uuid4().hex[:8]}",
                    scope_channel_id=channel_id,
                    kind=kind,
                    phrase=phrase,
                    meaning_and_vibe=meaning,
                    vitality=55.0,
                    hit_count=1,
                    last_triggered_at=now,
                    created_at=now,
                )
                await self._storage.upsert_meme(meme)
                by_phrase[key] = meme
                report.memes_added.append(meme)

        # 5. Apply incremental verified structured identity portrait updates
        raw_id_updates = data.get("identity_updates") or []
        if isinstance(raw_id_updates, list) and raw_id_updates:
            first_ep_id = report.episodes_added[0].memory_id if report.episodes_added else ""
            report.identity_updates_applied = await self._apply_identity_updates(
                raw_id_updates,
                now,
                channel_id=channel_id,
                episode_id=first_ep_id,
            )

        # 6. Optional bounded core persona proposal (trusted-circle gated + red-line guard)
        raw_prop = data.get("core_proposal")
        if raw_prop is None and isinstance(data.get("core_proposals"), list) and data["core_proposals"]:
            raw_prop = data["core_proposals"][0]
        if isinstance(raw_prop, dict) and str(raw_prop.get("proposed_change") or "").strip():
            if not await self._is_trusted_circle_channel(channel_id, day_events):
                logger.info(
                    "[成长提案外群拦截] channel=%s | 非核心信任圈，跳过 core_persona_proposals",
                    channel_id,
                )
                raw_prop = None
        if isinstance(raw_prop, dict) and str(raw_prop.get("proposed_change") or "").strip():
            change_text = str(raw_prop["proposed_change"]).strip()
            rationale_text = str(raw_prop.get("rationale", "")).strip()
            existing_approved = await self._storage.list_proposals(status="approved")
            is_dup = any(
                _is_near_duplicate_proposal(p.proposed_change, change_text)
                for p in existing_approved
            )
            if not is_dup:
                prop_status = "pending"
                if self._auto_approve_proposals:
                    ok, reason = passes_proposal_red_lines(change_text, rationale_text)
                    if ok:
                        prop_status = "approved"
                        if "[auto_approved]" not in rationale_text:
                            rationale_text = f"{rationale_text} [auto_approved]".strip()
                    else:
                        rationale_text = f"{rationale_text} [red_line_hold:{reason}]".strip()
                        logger.warning(
                            "[成长提案红线拦截] channel=%s | reason=%s | change=%s",
                            channel_id,
                            reason,
                            change_text[:80],
                        )
                proposal = CorePersonaProposal(
                    proposal_id=f"cp-{uuid.uuid4().hex[:8]}",
                    proposed_change=change_text,
                    rationale=rationale_text,
                    source_excerpt=str(raw_prop.get("source_excerpt", "")).strip(),
                    status=prop_status,  # type: ignore[arg-type]
                    created_at=now,
                )
                await self._storage.add_core_proposal(proposal)
                report.proposal_added = proposal
                if prop_status == "approved":
                    evicted = await self._compact_approved_proposals()
                    report.evicted_proposals = len(evicted)
                    logger.info(
                        "[成长提案自动生效] channel=%s | id=%s | change=%s | evicted=%d",
                        channel_id,
                        proposal.proposal_id,
                        change_text[:80],
                        len(evicted),
                    )

        # 7. Optional first-person bedtime mood note (<=80 chars) for next-day mood continuity
        raw_bedtime = data.get("bedtime_note")
        note_text = ""
        mood_tag = "neutral"
        if isinstance(raw_bedtime, dict):
            note_text = str(raw_bedtime.get("note_text") or raw_bedtime.get("text") or "").strip()
            mood_tag = str(raw_bedtime.get("mood_tag") or "neutral").strip() or "neutral"
        elif isinstance(raw_bedtime, str):
            note_text = raw_bedtime.strip()
        if note_text:
            if len(note_text) > 80:
                note_text = note_text[:79].rstrip("，。；、 ") + "…"
            mood_note = DailyMoodNote(
                note_date=now.strftime("%Y-%m-%d"),
                note_text=note_text,
                mood_tag=mood_tag[:32],
                created_at=now,
                channel_id=channel_id,
            )
            await self._storage.upsert_daily_mood_note(mood_note)
            report.bedtime_note_saved = mood_note
            logger.info(
                "[睡前小记落库] date=%s | mood=%s | text=%s",
                mood_note.note_date,
                mood_note.mood_tag,
                mood_note.note_text,
            )

        if not parsed_ok or not data or len(report.episodes_added) == 0:
            raw_text = resp.text or ""
            tail = raw_text.strip()[-120:].replace("\n", "\\n")
            logger.warning(
                "Dream consolidation empty or truncated "
                "(channel=%s, model=%s, finish_reason=%s, text_len=%d, parsed_ok=%s, "
                "episodes_added=%d, day_events=%d, tail=%r)",
                channel_id,
                resp.model_used or "unknown",
                resp.finish_reason or "unknown",
                len(raw_text),
                parsed_ok,
                len(report.episodes_added),
                len(day_events),
                tail,
            )

        return report
