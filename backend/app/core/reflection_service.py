"""Nightly Offline Reflection & Controlled Evolution Engine:
Distills L1/L2 streams into:
1. Dual-track 4D acquaintance profiles (group -> public_profile, private -> private_profile) with
   anti-joke candidate_clues confirmation, mandatory 7-14d recent_states TTL, and PII scrubbing.
2. Candidate group slang (GroupExpression status='pending').
3. Shared episodic memories & interaction anniversaries + 30-day L3 memory metabolism (decay + archive).
4. Implicit social feedback aggregation (120s cold_drop finalization, 7d guarded threshold tuning [0.68, 0.88],
   and high-praise pending Few-Shot candidate extraction).
5. Bot expression habit self-audit (recent 20 replies -> 48h TTL correction_hint + pending banned_phrases).
REDLINE: Never auto-rewrites PersonaVersion.system_prompt! Core personality suggestions stay pending for WebUI review.
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.config import get_settings, local_now
from app.core.memory_service import MemoryService
from app.core.model_hub import ModelHubService
from app.core.profile_schema import (
    normalize_profile,
    observe_profile_clue,
    observe_recent_state,
    relationship_tier,
    sanitize_clue_text,
)
from app.models.db import (
    ChatMessage,
    EvolutionSuggestion,
    ExpressionExample,
    GroupExpression,
    MemoryEpisode,
    OutboxDelivery,
    PersonaVersion,
    QQIdentity,
    StickerAsset,
    SystemConfig,
)

logger = logging.getLogger(__name__)

SLANG_PATTERN = re.compile(r"「([^」]{2,10})」|“([^”]{2,10})”")

INTEREST_CUES = {
    "原神": "原神",
    "崩铁": "崩坏：星穹铁道",
    "鸣潮": "鸣潮",
    "绝区零": "绝区零",
    "写代码": "编程开发",
    "露营": "户外露营",
    "火锅": "火锅美食",
    "烧烤": "烧烤",
    "健身": "健身",
    "猫": "吸猫",
    "狗": "撸狗",
    "摄影": "摄影",
    "二次元": "二次元",
    "看番": "追番",
    "咖啡": "咖啡",
    "羽毛球": "羽毛球",
    "骑行": "骑行",
    "游戏": "打游戏",
}

EXPERTISE_CUES = {
    "python": "Python",
    "写后端": "后端开发",
    "写前端": "前端开发",
    "剪辑": "视频剪辑",
    "画画": "绘画",
    "做饭": "下厨",
    "修电脑": "折腾硬件",
}

SCHEDULE_CUES = {
    "熬夜": "夜猫子",
    "通宵": "夜猫子",
    "凌晨睡": "夜猫子",
    "早起": "早起党",
    "加班": "常加班",
}

RECENT_STATE_CUES = (
    ("赶项目", "最近在赶项目", 10),
    ("换设备", "刚换新设备", 10),
    ("换手机", "刚换新手机", 10),
    ("换电脑", "刚换新电脑", 10),
    ("找工作", "最近在看工作机会", 14),
    ("面试", "最近在准备面试", 10),
    ("出差", "近期在出差", 7),
    ("考试", "最近在备考", 10),
    ("感冒", "这两天有点感冒", 7),
    ("发烧", "这两天身体不太舒服", 7),
)

BOUNDARY_RE = re.compile(r"(?:别提|不要提|别聊|少提|讨厌聊)([\u4e00-\u9fffA-Za-z0-9]{2,12})")
ANNIVERSARY_CUES = ("周年", "纪念日", "生日", "第一次", "认识一年", "认识一周年", "认识一百天", "认识一个月")
PROMO_OR_AD_CUES = (
    "邀请码",
    "http://",
    "https://",
    "活动链接",
    "有效期至",
    "助力",
    "砍一刀",
    "抽奖链接",
    "推广",
)
FEW_SHOT_REJECT_CUES = (
    "小石头",
    "搬石头",
    "小海獭",
    "overnight",
    "词穷",
    "懒得打字",
    "记账",
    "没人赔",
    "我不用睡",
    "凶？刚才",
    "发个表情就当说话",
)


def is_anniversary_candidate(text: str) -> bool:
    clean = (text or "").strip()
    if not clean or len(clean) > 160:
        return False
    lower = clean.lower()
    if any(ad in lower for ad in PROMO_OR_AD_CUES):
        return False
    return any(cue in clean for cue in ANNIVERSARY_CUES)
HIGH_PRIVACY_L2_CUES = (
    "手机号", "电话", "住址", "家庭地址", "身份证", "工资", "薪水", "银行卡", "密码",
    "分手", "离婚", "难过", "抑郁", "崩溃", "哭了", "焦虑", "别往外说", "别告诉", "保密", "千万别说",
)

# Threshold guardrail bounds
THRESHOLD_MIN = 0.58
THRESHOLD_MAX = 0.70
THRESHOLD_STEP = 0.02

OPENER_RE = re.compile(r"^[，,。！!？?\s~～]*([A-Za-z0-9]+|[\u4e00-\u9fff]{1,2})")
CLICHE_OPENER_CANDIDATES = {"确实", "不错", "可以", "接住", "记下", "当然", "没问题", "我觉得", "那确实", "哎呀", "哈哈", "哟"}


class ReflectionService:
    """Runs offline reflection using the 'reflection' model slot (or deterministic fallback extractor)."""

    def __init__(self, model_hub: ModelHubService, timezone_name: str = "Asia/Shanghai") -> None:
        self.model_hub = model_hub
        self.timezone_name = timezone_name
        self.memory_service = MemoryService()

    async def run_nightly_reflection(
        self,
        session: AsyncSession,
        group_id: int | None = None,
        lookback_hours: int = 24,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        now = now_utc or datetime.now(timezone.utc)
        today_local = local_now(self.timezone_name).date()
        today_str = today_local.isoformat()

        # 0. Finalize expired pending group feedback (>120s -> cold_drop)
        cold_drops_finalized = await self._finalize_cold_drops(session, now)

        # 1. Guarded 7-day group soft_entry_threshold tuning & high-praise Few-Shot extraction
        thresholds_tuned = await self._tune_group_thresholds(session, now, today_str, group_id_filter=group_id)
        few_shot_candidates = await self._extract_few_shot_candidates(session, now, group_id_filter=group_id)

        # 2. L3 memory metabolism (decay + archive >30d unhit ordinary episodes, never delete)
        metabolism = await self.memory_service.metabolize_episodes(session, archive_after_days=30, now_utc=now)

        # 3. Bot expression self-audit on recent 20 replies
        # Auto-expire stale pending evolution suggestions (>14d) so queue never piles up indefinitely
        stale_sug_cutoff = now - timedelta(days=14)
        stale_sugs = (
            await session.execute(
                select(EvolutionSuggestion).where(
                    EvolutionSuggestion.status == "pending",
                    EvolutionSuggestion.created_at < stale_sug_cutoff,
                )
            )
        ).scalars().all()
        for sug in stale_sugs:
            sug.status = "expired"
        audit = await self._audit_bot_expression_habits(session, now)

        # 3.5. Autonomous review of pending auto-collected stickers (LLM batch or safe heuristic)
        sticker_review = await self._review_pending_stickers(session)

        cutoff = now - timedelta(hours=lookback_hours)
        stmt = (
            select(ChatMessage)
            .where(ChatMessage.is_recalled.is_(False), ChatMessage.created_at >= cutoff)
            .order_by(ChatMessage.created_at.asc())
            .limit(400)
        )
        if group_id is not None:
            stmt = stmt.where(ChatMessage.group_id == group_id)
        msgs = list((await session.execute(stmt)).scalars().all())
        if not msgs:
            await session.flush()
            return {
                "processed_messages": 0,
                "profiles_updated": 0,
                "slang_discovered": 0,
                "episodes_created": 0,
                "cold_drops_finalized": cold_drops_finalized,
                "thresholds_tuned": thresholds_tuned,
                "few_shot_candidates": few_shot_candidates,
                "episodes_decayed": metabolism["decayed"],
                "episodes_archived": metabolism["archived"],
                "self_facts_created": 0,
                "stickers_approved": sticker_review["approved"],
                "stickers_rejected": sticker_review["rejected"],
                **audit,
            }

        # 4. Try reflection LLM slot if configured; otherwise run deterministic NLP extraction
        llm_extracted = await self._try_llm_reflection(session, msgs)

        # 5. Dual-track 4D acquaintance profiles (group -> public_profile, private -> private_profile)
        profiles_updated = await self._update_dual_track_profiles(session, msgs, llm_extracted, now)

        # 6. Discover candidate group slang (status='pending' for WebUI moderation)
        slang_discovered = await self._discover_group_slang(session, msgs, llm_extracted, group_id)

        # 7. Extract episodic milestones & interaction anniversaries
        episodes_created = await self._extract_episodes(session, msgs, llm_extracted, group_id, today_local)

        # 7.5. Extract bot self-consistency facts (scope='self')
        self_facts_created = await self._extract_self_facts(session, msgs, llm_extracted, today_local)

        # 8. Record any LLM core persona advice strictly as pending suggestions (NEVER mutate system_prompt!)
        persona_advices_created = await self._record_persona_advices(session, llm_extracted)

        await session.flush()
        return {
            "processed_messages": len(msgs),
            "profiles_updated": profiles_updated,
            "slang_discovered": slang_discovered,
            "episodes_created": episodes_created,
            "self_facts_created": self_facts_created,
            "cold_drops_finalized": cold_drops_finalized,
            "thresholds_tuned": thresholds_tuned,
            "few_shot_candidates": few_shot_candidates,
            "episodes_decayed": metabolism["decayed"],
            "episodes_archived": metabolism["archived"],
            "persona_advices_created": audit["persona_advices_created"] + persona_advices_created,
            "correction_hints_created": audit["correction_hints_created"],
            "banned_phrase_candidates": audit["banned_phrase_candidates"],
            "stickers_approved": sticker_review["approved"],
            "stickers_rejected": sticker_review["rejected"],
        }

    async def _finalize_cold_drops(self, session: AsyncSession, now_utc: datetime) -> int:
        cutoff = now_utc - timedelta(seconds=120)
        rows = list(
            (
                await session.execute(
                    select(OutboxDelivery).where(
                        OutboxDelivery.scene == "group",
                        OutboxDelivery.status == "sent",
                        OutboxDelivery.feedback_status == "pending",
                        OutboxDelivery.gatekeeper_action.is_not(None),
                        OutboxDelivery.created_at <= cutoff,
                    )
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            row.feedback_status = "cold_drop"
            row.feedback_updated_at = now_utc
        await session.flush()
        return len(rows)

    async def _tune_group_thresholds(
        self,
        session: AsyncSession,
        now_utc: datetime,
        today_str: str,
        group_id_filter: int | None = None,
    ) -> int:
        since = now_utc - timedelta(days=7)
        stmt = select(OutboxDelivery).where(
            OutboxDelivery.scene == "group",
            OutboxDelivery.status == "sent",
            OutboxDelivery.gatekeeper_action == "soft_entry",
            OutboxDelivery.created_at >= since,
            OutboxDelivery.feedback_status.in_(("engaged", "cold_drop", "rejected")),
        )
        if group_id_filter is not None:
            stmt = stmt.where(OutboxDelivery.target_id == group_id_filter)
        rows = list((await session.execute(stmt)).scalars().all())
        if not rows:
            return 0

        by_group: dict[int, dict[str, int]] = {}
        seen_requests: set[tuple[int, str]] = set()
        for r in rows:
            gid = int(r.target_id)
            req_key = (gid, r.request_id or f"id_{r.id}")
            if req_key in seen_requests:
                continue
            seen_requests.add(req_key)
            stats = by_group.setdefault(gid, {"engaged": 0, "cold_drop": 0, "rejected": 0})
            stats[r.feedback_status] = stats.get(r.feedback_status, 0) + 1

        tuned = 0
        for gid, stats in by_group.items():
            total = stats["engaged"] + stats["cold_drop"] + stats["rejected"]
            if total < 5:
                continue
            success_rate = stats["engaged"] / total
            reject_rate = stats["rejected"] / total
            alpha = 2.0 + float(stats["engaged"])
            beta = 2.0 + float(stats["cold_drop"]) + 2.0 * float(stats["rejected"])
            p_mean = alpha / (alpha + beta)

            cfg_stmt = select(SystemConfig).where(
                SystemConfig.scope_type == "group",
                SystemConfig.scope_id == str(gid),
            )
            cfg_row = (await session.execute(cfg_stmt)).scalar_one_or_none()
            cfg = dict(cfg_row.config_json or {}) if cfg_row else {}
            if cfg.get("last_threshold_tuned_date") == today_str:
                continue

            cur_thr = float(cfg.get("soft_entry_threshold", 0.70))
            delta = 0.0
            if p_mean >= 0.55 and reject_rate <= 0.05:
                delta = -THRESHOLD_STEP
            elif p_mean < 0.38 or reject_rate >= 0.15:
                delta = THRESHOLD_STEP

            if delta == 0.0:
                continue
            new_thr = max(THRESHOLD_MIN, min(THRESHOLD_MAX, round(cur_thr + delta, 2)))
            cfg["soft_entry_threshold"] = new_thr
            cfg["last_threshold_tuned_date"] = today_str
            cfg["last_7d_feedback"] = {**stats, "total": total, "success_rate": round(success_rate, 3)}
            cfg["bandit_posterior"] = {"alpha": round(alpha, 2), "beta": round(beta, 2), "p_mean": round(p_mean, 4)}
            if cfg_row is None:
                session.add(SystemConfig(scope_type="group", scope_id=str(gid), config_json=cfg))
            else:
                cfg_row.config_json = cfg
            tuned += 1

        await session.flush()
        return tuned

    async def _extract_few_shot_candidates(
        self,
        session: AsyncSession,
        now_utc: datetime,
        group_id_filter: int | None = None,
    ) -> int:
        since = now_utc - timedelta(days=3)
        stmt = (
            select(OutboxDelivery)
            .where(
                OutboxDelivery.scene == "group",
                OutboxDelivery.status == "sent",
                OutboxDelivery.feedback_status == "engaged",
                OutboxDelivery.created_at >= since,
                OutboxDelivery.trigger_msg_id.is_not(None),
            )
            .order_by(OutboxDelivery.created_at.desc())
            .limit(20)
        )
        if group_id_filter is not None:
            stmt = stmt.where(OutboxDelivery.target_id == group_id_filter)
        engaged_rows = list((await session.execute(stmt)).scalars().all())
        if not engaged_rows:
            return 0

        active_persona = (
            await session.execute(select(PersonaVersion).where(PersonaVersion.is_active.is_(True)).limit(1))
        ).scalar_one_or_none()
        existing_pairs = {
            (str(ex.get("user", "")).strip(), str(ex.get("assistant", "")).strip())
            for ex in (active_persona.few_shot_examples if active_persona else [])
            if isinstance(ex, dict)
        }
        existing_sugs = list(
            (
                await session.execute(
                    select(EvolutionSuggestion).where(EvolutionSuggestion.suggestion_type == "few_shot")
                )
            )
            .scalars()
            .all()
        )
        for s in existing_sugs:
            cj = s.content_json or {}
            existing_pairs.add((str(cj.get("user", "")).strip(), str(cj.get("assistant", "")).strip()))

        created = 0
        seen_req: set[str] = set()
        for row in engaged_rows:
            if created >= 5:
                break
            req_id = row.request_id or f"out_{row.id}"
            if req_id in seen_req:
                continue
            seen_req.add(req_id)
            trig = (
                await session.execute(
                    select(ChatMessage)
                    .where(ChatMessage.message_id == row.trigger_msg_id, ChatMessage.is_recalled.is_(False))
                    .limit(1)
                )
            ).scalar_one_or_none()
            if trig is None:
                continue
            u_text = (trig.raw_text or "").strip()
            a_text = (row.payload_text or "").strip()
            if not (4 <= len(u_text) <= 80 and 2 <= len(a_text) <= 80):
                continue
            if any(bad in a_text.lower() for bad in FEW_SHOT_REJECT_CUES):
                continue
            if (u_text, a_text) in existing_pairs:
                continue
            existing_pairs.add((u_text, a_text))
            session.add(
                EvolutionSuggestion(
                    suggestion_type="few_shot",
                    status="pending",
                    group_id=int(row.target_id),
                    source_request_id=row.request_id,
                    title=f"高赞回复候选：{a_text[:24]}",
                    content_json={"user": u_text, "assistant": a_text},
                    reason="群内 120 秒内获得正向接茬/互动反馈，建议审核加入 Few-Shot 示例。",
                )
            )
            created += 1

        await session.flush()
        return created

    async def _update_dual_track_profiles(
        self,
        session: AsyncSession,
        msgs: list[ChatMessage],
        llm_extracted: dict[str, Any],
        now_utc: datetime,
    ) -> int:
        # Track: (qq_id, "public" | "private") -> list of actions/clues
        ident_cache: dict[int, QQIdentity] = {}
        dirty_idents: set[int] = set()

        async def _get_ident(qq: int) -> QQIdentity | None:
            if qq in ident_cache:
                return ident_cache[qq]
            row = await session.get(QQIdentity, qq)
            if row is not None:
                ident_cache[qq] = row
            return row

        # Ensure bot's own QQ isn't profiled as a group member if present
        profiles_by_track: dict[tuple[int, str], dict[str, Any]] = {}

        async def _get_track_profile(qq: int, track: str) -> tuple[QQIdentity | None, dict[str, Any] | None]:
            ident = await _get_ident(qq)
            if ident is None:
                return None, None
            key = (qq, track)
            if key not in profiles_by_track:
                raw = ident.public_profile if track == "public" else ident.private_profile
                profiles_by_track[key] = normalize_profile(
                    raw, relationship_level=ident.relationship_level, now_utc=now_utc
                )
            return ident, profiles_by_track[key]

        bot_qqs = {int(m.sender_qq) for m in msgs if m.gatekeeper_decision == "bot_reply" and m.sender_qq}
        cfg_bot_qq = int(getattr(get_settings(), "bot_qq", 0) or 0)
        if cfg_bot_qq:
            bot_qqs.add(cfg_bot_qq)
        for m in msgs:
            if m.gatekeeper_decision == "bot_reply" or m.sender_qq in bot_qqs:
                continue
            track = "public" if m.scene == "group" else "private"
            strict_public = track == "public"
            ident, prof = await _get_track_profile(m.sender_qq, track)
            if ident is None or prof is None:
                continue

            msg_date = (m.created_at or now_utc).date().isoformat()
            raw_text = (m.raw_text or "").strip()
            if not raw_text:
                continue

            changed = False
            for kw, label in INTEREST_CUES.items():
                if kw in raw_text:
                    changed |= observe_profile_clue(prof, "interests", label, msg_date, now_utc, strict_public=strict_public)
            for kw, label in EXPERTISE_CUES.items():
                if kw.lower() in raw_text.lower():
                    changed |= observe_profile_clue(prof, "expertise", label, msg_date, now_utc, strict_public=strict_public)
            for kw, label in SCHEDULE_CUES.items():
                if kw in raw_text:
                    changed |= observe_profile_clue(
                        prof, "schedule_habits", label, msg_date, now_utc, strict_public=strict_public
                    )
            for kw, state_text, ttl_days in RECENT_STATE_CUES:
                if kw in raw_text:
                    changed |= observe_recent_state(prof, state_text, now_utc, ttl_days=ttl_days, strict_public=strict_public)
            b_match = BOUNDARY_RE.search(raw_text)
            if b_match:
                b_val = sanitize_clue_text(b_match.group(1), max_len=20, strict_public=strict_public)
                if b_val and b_val not in prof["relationship"]["boundaries"]:
                    prof["relationship"]["boundaries"].append(b_val)
                    prof["relationship"]["boundaries"] = prof["relationship"]["boundaries"][:8]
                    changed = True

            if changed:
                dirty_idents.add(m.sender_qq)

        # Merge LLM extracted clues respecting strict public/private track isolation
        group_sender_qqs = {
            int(m.sender_qq) for m in msgs if m.scene == "group" and m.gatekeeper_decision != "bot_reply" and m.sender_qq
        }
        private_sender_qqs = {
            int(m.sender_qq) for m in msgs if m.scene == "private" and m.gatekeeper_decision != "bot_reply" and m.sender_qq
        }
        msg_by_id = {int(m.id): m for m in msgs if getattr(m, "id", None) is not None}
        today_str = now_utc.date().isoformat()
        for item in llm_extracted.get("profile_clues", []):
            if not isinstance(item, dict):
                continue
            qq = int(item.get("qq_id") or 0)
            if not qq or qq in bot_qqs:
                continue
            scene_val = str(item.get("scene") or "").strip().lower()
            if scene_val not in ("group", "private"):
                # Never default untagged LLM clues into public_profile
                continue
            if scene_val == "group" and qq not in group_sender_qqs:
                continue
            if scene_val == "private" and qq not in private_sender_qqs:
                continue
            if item.get("_provenance_enforced") or ("evidence_msg_ids" in item):
                raw_ev = item.get("evidence_msg_ids")
                ev_ids = [int(x) for x in raw_ev if str(x).isdigit()] if isinstance(raw_ev, list) else []
                verified_ev = [
                    mid for mid in ev_ids
                    if mid in msg_by_id
                    and msg_by_id[mid].gatekeeper_decision != "bot_reply"
                    and int(msg_by_id[mid].sender_qq or 0) == qq
                    and msg_by_id[mid].scene == scene_val
                ]
                if not verified_ev:
                    continue
            track = "private" if scene_val == "private" else "public"
            strict_public = track == "public"
            ident, prof = await _get_track_profile(qq, track)
            if ident is None or prof is None:
                continue

            changed = False
            category = str(item.get("category") or "interests")
            val = str(item.get("value") or item.get("interest") or "").strip()
            if val:
                changed |= observe_profile_clue(prof, category, val, today_str, now_utc, strict_public=strict_public)
            r_state = str(item.get("recent_state") or "").strip()
            if r_state:
                ttl_days = int(item.get("ttl_days") or 10)
                changed |= observe_recent_state(prof, r_state, now_utc, ttl_days=ttl_days, strict_public=strict_public)
            style = sanitize_clue_text(str(item.get("interaction_style") or ""), max_len=20, strict_public=strict_public)
            if style and prof["relationship"]["interaction_style"] != style:
                prof["relationship"]["interaction_style"] = style
                changed = True
            addr = sanitize_clue_text(str(item.get("preferred_address") or ""), max_len=16, strict_public=strict_public)
            if addr and prof["relationship"]["preferred_address"] != addr:
                prof["relationship"]["preferred_address"] = addr
                changed = True
            boundary = sanitize_clue_text(str(item.get("boundary") or ""), max_len=24, strict_public=strict_public)
            if boundary and boundary not in prof["relationship"]["boundaries"]:
                prof["relationship"]["boundaries"].append(boundary)
                prof["relationship"]["boundaries"] = prof["relationship"]["boundaries"][:8]
                changed = True
            if changed:
                dirty_idents.add(qq)

        # Persist normalized profiles (and prune expired states)
        updated_count = 0
        for (qq, track), prof in profiles_by_track.items():
            ident = ident_cache[qq]
            tier_key, _ = relationship_tier(ident.relationship_level)
            prof["relationship"]["familiarity_tier"] = tier_key
            old_raw = ident.public_profile if track == "public" else ident.private_profile
            if qq in dirty_idents or prof != (old_raw or {}):
                if track == "public":
                    ident.public_profile = prof
                else:
                    ident.private_profile = prof
                if qq in dirty_idents:
                    updated_count += 1

        # Count unique identities meaningfully updated
        # v2.0: interaction-frequency progression & LLM semantic clue promotion
        msg_counts_by_qq: Counter[int] = Counter()
        for m in msgs:
            if m.gatekeeper_decision != "bot_reply" and m.sender_qq and m.sender_qq not in bot_qqs:
                msg_counts_by_qq[int(m.sender_qq)] += 1
        for qq, cnt in msg_counts_by_qq.items():
            ident = await _get_ident(qq)
            if ident is None:
                continue
            freq_bonus = min(3, cnt // 3)
            if freq_bonus > 0:
                ident.relationship_level = int(ident.relationship_level or 0) + freq_bonus
                dirty_idents.add(qq)

        # Promote semantically equivalent candidate_clues -> stable_traits
        for qq in list(ident_cache.keys()):
            if qq in bot_qqs:
                continue
            ident = ident_cache[qq]
            for track in ("public", "private"):
                raw = ident.public_profile if track == "public" else ident.private_profile
                prof = normalize_profile(raw, relationship_level=ident.relationship_level, now_utc=now_utc)
                cands = list(prof.get("candidate_clues") or [])
                if len(cands) >= 2:
                    promoted = await self._promote_semantic_candidate_clues(session, prof, strict_public=(track == "public"))
                    if promoted:
                        tier_key, _ = relationship_tier(ident.relationship_level)
                        prof["relationship"]["familiarity_tier"] = tier_key
                        if track == "public":
                            ident.public_profile = prof
                            flag_modified(ident, "public_profile")
                        else:
                            ident.private_profile = prof
                            flag_modified(ident, "private_profile")
                        dirty_idents.add(qq)

        await session.flush()
        return len(dirty_idents) if dirty_idents else updated_count

    async def _promote_semantic_candidate_clues(
        self,
        session: AsyncSession,
        profile: dict[str, Any],
        strict_public: bool = True,
    ) -> int:
        """Cluster & promote semantically equivalent candidate_clues into stable_traits (LLM + deterministic fallback)."""
        candidates = list(profile.get("candidate_clues") or [])
        if len(candidates) < 2:
            return 0

        merged_groups: list[dict[str, Any]] = []
        try:
            items_payload = [
                {"category": c.get("category", "interests"), "value": c.get("value", "")}
                for c in candidates
                if c.get("value")
            ]
            if len(items_payload) >= 2:
                prompt = (
                    "请把下列候选画像线索中语义相同或高度相近的项合并晋升为简洁稳定的特征标签（例如「打原神」与「玩原神」合并为「原神」）。"
                    '仅输出纯 JSON：{"promoted":[{"category":"interests|expertise|schedule_habits","value":"标准标签","sources":["原词1","原词2"]}]}\n\n'
                    + json.dumps(items_payload, ensure_ascii=False)
                )
                res = await self.model_hub.chat_complete(
                    session,
                    slot="reflection",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.1,
                    max_tokens=400,
                    source="reflection",
                    disable_thinking=True,
                )
                parsed = self._parse_llm_json(res.content)
                for p in parsed.get("promoted") or []:
                    if isinstance(p, dict) and p.get("value") and isinstance(p.get("sources"), list) and len(p["sources"]) >= 2:
                        merged_groups.append(p)
        except Exception:
            merged_groups = []

        # Deterministic semantic overlap fallback when reflection LLM unavailable or returned nothing
        if not merged_groups:
            def _core(txt: str) -> str:
                s = re.sub(r"^(打|玩|学|做|看|写|聊|喜欢)", "", txt.strip())
                return s.lower() or txt.strip().lower()

            by_cat: dict[tuple[str, str], list[str]] = {}
            for c in candidates:
                cat = str(c.get("category") or "interests")
                val = str(c.get("value") or "").strip()
                if not val:
                    continue
                core = _core(val)
                matched_key = None
                for (k_cat, k_core) in by_cat:
                    if k_cat == cat and (core in k_core or k_core in core or len(set(core) & set(k_core)) >= max(2, min(len(core), len(k_core)))):
                        matched_key = (k_cat, k_core)
                        break
                if matched_key is None:
                    by_cat[(cat, core)] = [val]
                else:
                    by_cat[matched_key].append(val)

            for (cat, core), vals in by_cat.items():
                if len(vals) >= 2:
                    canonical = min(vals, key=len)
                    if canonical.startswith(("打", "玩")) and len(core) >= 2:
                        canonical = core if any(ch.isalpha() for ch in core) else min((_core(v) for v in vals), key=len)
                    merged_groups.append({"category": cat, "value": canonical, "sources": vals})

        if not merged_groups:
            return 0

        promoted_count = 0
        traits = profile.setdefault("stable_traits", {"interests": [], "expertise": [], "schedule_habits": []})
        consumed_sources: set[str] = set()
        for grp in merged_groups:
            cat = str(grp.get("category") or "interests")
            if cat not in ("interests", "expertise", "schedule_habits"):
                cat = "interests"
            clean_val = sanitize_clue_text(str(grp.get("value") or ""), max_len=24, strict_public=strict_public)
            if not clean_val:
                continue
            cat_list = list(traits.get(cat) or [])
            if clean_val not in cat_list:
                cat_list.append(clean_val)
            traits[cat] = list(dict.fromkeys(cat_list))[:16]
            if cat == "interests":
                profile["interests"] = list(traits["interests"])
            for s in grp.get("sources") or []:
                consumed_sources.add(str(s).strip())
            promoted_count += 1

        if promoted_count > 0:
            profile["candidate_clues"] = [
                c for c in candidates if str(c.get("value") or "").strip() not in consumed_sources
            ]
        return promoted_count

    async def _discover_group_slang(
        self,
        session: AsyncSession,
        msgs: list[ChatMessage],
        llm_extracted: dict[str, Any],
        group_id: int | None,
    ) -> int:
        active_persona = (
            await session.execute(select(PersonaVersion).where(PersonaVersion.is_active.is_(True)).limit(1))
        ).scalar_one_or_none()
        excluded_phrases: set[str] = set()
        if active_persona is not None:
            for name in [active_persona.bot_name, *(active_persona.aliases or [])]:
                clean_name = str(name or "").strip().lower()
                if clean_name:
                    excluded_phrases.add(clean_name)

        def _is_valid_slang(phrase: str) -> bool:
            if not (2 <= len(phrase) <= 10):
                return False
            if phrase.lower() in excluded_phrases:
                return False
            if not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", phrase):
                return False
            return True

        slang_counter: Counter[tuple[int, str]] = Counter()
        slang_meanings: dict[tuple[int, str], str] = {}
        slang_origins: dict[tuple[int, str], str] = {}
        for m in msgs:
            if m.scene == "group" and m.group_id and m.gatekeeper_decision != "bot_reply":
                for match in SLANG_PATTERN.finditer(m.raw_text):
                    phrase = (match.group(1) or match.group(2) or "").strip()
                    if _is_valid_slang(phrase):
                        slang_counter[(m.group_id, phrase)] += 1
        for item in llm_extracted.get("slang_candidates", []):
            if not isinstance(item, dict):
                continue
            gid = int(item.get("group_id") or group_id or 0)
            phrase = str(item.get("phrase", "")).strip()
            meaning = str(item.get("meaning") or "").strip()[:80]
            origin = str(item.get("origin") or "").strip()[:120]
            if gid and _is_valid_slang(phrase):
                slang_counter[(gid, phrase)] += 2
                if meaning:
                    slang_meanings[(gid, phrase)] = meaning
                if origin:
                    slang_origins[(gid, phrase)] = origin

        slang_discovered = 0
        for (gid, phrase), count in slang_counter.items():
            if count < 2:
                continue
            ex_stmt = select(GroupExpression).where(GroupExpression.group_id == gid, GroupExpression.phrase == phrase)
            ex = (await session.execute(ex_stmt)).scalar_one_or_none()
            meaning = slang_meanings.get((gid, phrase)) or "离线反思自动发现（待审核）"
            origin_val = slang_origins.get((gid, phrase), "")
            if ex is None:
                session.add(
                    GroupExpression(
                        group_id=gid,
                        phrase=phrase,
                        meaning=meaning,
                        origin=origin_val,
                        status="pending",
                        usage_count=count,
                    )
                )
                slang_discovered += 1
            else:
                ex.usage_count += count
                if ex.meaning == "离线反思自动发现（待审核）" and slang_meanings.get((gid, phrase)):
                    ex.meaning = slang_meanings[(gid, phrase)]
                if not getattr(ex, "origin", "") and origin_val:
                    ex.origin = origin_val
                if (
                    ex.status == "pending"
                    and int(ex.usage_count or 0) >= 3
                    and ex.meaning
                    and ex.meaning != "离线反思自动发现（待审核）"
                    and 2 <= len(ex.phrase or "") <= 16
                ):
                    ex.status = "approved"
        await self._harvest_real_group_expressions(session, msgs)
        return slang_discovered

    async def _harvest_real_group_expressions(
        self,
        session: AsyncSession,
        msgs: list[ChatMessage],
        max_new: int = 3,
        max_total_bank: int = 60,
    ) -> int:
        """Distill short, natural real-human group replies into expression_bank (strictly excluding bot replies)."""
        existing_rows = list(
            (await session.execute(select(ExpressionExample).where(ExpressionExample.is_enabled.is_(True)))).scalars().all()
        )
        if len(existing_rows) >= max_total_bank:
            return 0
        existing_replies = {(r.style_reply or "").strip() for r in existing_rows}
        group_msgs = [
            m for m in msgs
            if m.scene == "group" and not m.is_recalled and m.gatekeeper_decision != "bot_reply" and (m.raw_text or "").strip()
        ]
        added = 0
        for prev, curr in zip(group_msgs, group_msgs[1:]):
            if added >= max_new:
                break
            if prev.group_id != curr.group_id or prev.sender_qq == curr.sender_qq:
                continue
            if prev.created_at and curr.created_at and (curr.created_at - prev.created_at).total_seconds() > 90:
                continue
            q_txt = (prev.raw_text or "").strip()
            a_txt = (curr.raw_text or "").strip()
            if not (6 <= len(q_txt) <= 45 and 4 <= len(a_txt) <= 18):
                continue
            if any(
                tok in q_txt or tok in a_txt
                for tok in (
                    "http://",
                    "https://",
                    "[CQ:",
                    "[分享卡片",
                    "[图片",
                    "[语音",
                    "[视频",
                    "[转发",
                    "用语音",
                    "发语音",
                    "读一段",
                    "锐评",
                    "测试",
                    "哪位",
                    "群友吗",
                    "高级引导",
                    "账户余额",
                    "实体卡",
                    "兑换码",
                    "卡包",
                    "抽到",
                    "超梦",
                    "永杰",
                    "500块",
                )
            ):
                continue
            # Reject repetitive filler prompts like "啊啊啊啊啊啊" or "哈哈哈哈哈"
            stripped_q = re.sub(r"[\s\W_]+", "", q_txt)
            if len(stripped_q) < 4 or len(set(stripped_q)) < 3:
                continue
            # Reject low-info repetitive fillers like "很好很好", "哈哈哈哈", "好的好的"
            stripped_a = re.sub(r"[\s\W_]+", "", a_txt)
            if len(stripped_a) < 4 or len(set(stripped_a)) <= 2:
                continue
            # Reject excessive consecutive punctuation or specific monetary amounts locked to one chat
            if re.search(r"([!！?？~～])\1{2,}", a_txt) or re.search(r"\d+(?:块|元)", a_txt):
                continue
            if a_txt in existing_replies:
                continue
            existing_replies.add(a_txt)
            session.add(
                ExpressionExample(
                    situation=f"群友说「{q_txt[:36]}」时自然接话",
                    style_reply=a_txt,
                    tone_tag="casual",
                    scene="group",
                    source="group_learned",
                    is_enabled=True,
                )
            )
            added += 1
        return added

    async def _extract_episodes(
        self,
        session: AsyncSession,
        msgs: list[ChatMessage],
        llm_extracted: dict[str, Any],
        group_id: int | None,
        today_local: Any,
    ) -> int:
        episodes_created = 0
        bot_qqs = {int(m.sender_qq) for m in msgs if m.gatekeeper_decision == "bot_reply" and m.sender_qq}
        cfg_bot_qq = int(getattr(get_settings(), "bot_qq", 0) or 0)
        if cfg_bot_qq:
            bot_qqs.add(cfg_bot_qq)
        group_ids_in_msgs = sorted({int(m.group_id) for m in msgs if m.scene == "group" and m.group_id})
        default_group_id = group_id or (group_ids_in_msgs[0] if len(group_ids_in_msgs) == 1 else None)
        group_sender_qqs = {
            int(m.sender_qq) for m in msgs if m.scene == "group" and m.gatekeeper_decision != "bot_reply" and m.sender_qq
        }
        private_sender_qqs = {
            int(m.sender_qq) for m in msgs if m.scene == "private" and m.gatekeeper_decision != "bot_reply" and m.sender_qq
        }

        async def _add_episode(
            *,
            scope: str,
            ep_group_id: int | None,
            ep_qq_id: int | None,
            title: str,
            content: str,
            importance: float,
            is_anniversary: bool,
            privacy_tier: str | None = None,
            privacy_summary: str = "",
            emotion_valence: float = 0.0,
            emotional_salience: float = 0.0,
            subject_qq: int | None = None,
            participant_qqs: list[int] | None = None,
            evidence_msg_ids: list[int] | None = None,
        ) -> None:
            resolved_tier = privacy_tier
            if scope == "private_dm":
                combined_txt = f"{title} {content}"
                if any(cue in combined_txt for cue in HIGH_PRIVACY_L2_CUES):
                    resolved_tier = "L2"
                    privacy_summary = ""
                elif str(resolved_tier or "").upper() not in ("L0", "L1", "L2", "L3"):
                    resolved_tier = "L2"
            emb = await self.model_hub.embed_text(session, f"{title} {content}")
            await self.memory_service.upsert_episode_with_resolution(
                session,
                scope=scope,
                group_id=ep_group_id,
                qq_id=ep_qq_id,
                title=title[:200],
                content=content,
                importance=importance,
                is_anniversary=is_anniversary,
                event_date=today_local,
                embedding=emb,
                model_hub=self.model_hub,
                privacy_tier=resolved_tier,
                privacy_summary=privacy_summary,
                emotion_valence=emotion_valence,
                emotional_salience=emotional_salience,
                subject_qq=subject_qq,
                participant_qqs=participant_qqs,
                evidence_msg_ids=evidence_msg_ids,
            )

        for m in msgs:
            if m.gatekeeper_decision == "bot_reply" or m.sender_qq in bot_qqs:
                continue
            if is_anniversary_candidate(m.raw_text):
                scope = "public_group" if m.scene == "group" else "private_dm"
                await _add_episode(
                    scope=scope,
                    ep_group_id=m.group_id if scope == "public_group" else None,
                    ep_qq_id=m.sender_qq,
                    title="互动纪念时刻",
                    content=f"{m.sender_display_name}: {m.raw_text[:200]}",
                    importance=0.85,
                    is_anniversary=True,
                    emotion_valence=0.65,
                    emotional_salience=0.85,
                )
                episodes_created += 1

        msg_by_id_ep = {int(m.id): m for m in msgs if getattr(m, "id", None) is not None}
        for ep in llm_extracted.get("episodes", []):
            if not isinstance(ep, dict):
                continue
            content = str(ep.get("content", "")).strip()
            if not content:
                continue
            raw_scope = str(ep.get("scope") or "").strip().lower()
            if raw_scope not in ("public_group", "private_dm"):
                continue
            ep_qq = int(ep["qq_id"]) if ep.get("qq_id") else None
            verified_ep_ev: list[int] = []
            if ep.get("_provenance_enforced") or ("evidence_msg_ids" in ep):
                raw_ev = ep.get("evidence_msg_ids")
                ev_ids = [int(x) for x in raw_ev if str(x).isdigit()] if isinstance(raw_ev, list) else []
                expected_scene = "group" if raw_scope == "public_group" else "private"
                verified_ep_ev = [
                    mid for mid in ev_ids
                    if mid in msg_by_id_ep
                    and msg_by_id_ep[mid].gatekeeper_decision != "bot_reply"
                    and msg_by_id_ep[mid].scene == expected_scene
                ]
                if not verified_ep_ev:
                    continue
            ep_subj_qq = int(ep["subject_qq"]) if ep.get("subject_qq") and str(ep.get("subject_qq")).isdigit() else ep_qq
            if ep_subj_qq in bot_qqs:
                ep_subj_qq = ep_qq
            raw_parts = ep.get("participant_qqs") if isinstance(ep.get("participant_qqs"), list) else []
            ep_part_set = {int(x) for x in raw_parts if str(x).isdigit() and int(x) not in bot_qqs}
            for mid in verified_ep_ev:
                sq = int(msg_by_id_ep[mid].sender_qq or 0)
                if sq and sq not in bot_qqs:
                    ep_part_set.add(sq)
            if ep_qq and ep_qq not in bot_qqs:
                ep_part_set.add(ep_qq)
            if ep_subj_qq and ep_subj_qq not in bot_qqs:
                ep_part_set.add(ep_subj_qq)
            ep["_verified_subject_qq"] = ep_subj_qq
            ep["_verified_participant_qqs"] = sorted(ep_part_set)
            ep["_verified_evidence_msg_ids"] = sorted(verified_ep_ev)
            if raw_scope == "private_dm":
                if ep_qq is None or ep_qq not in private_sender_qqs:
                    continue
                ep_gid = None
            else:
                ep_gid = int(ep["group_id"]) if ep.get("group_id") else default_group_id
                if ep_qq is not None and ep_qq not in group_sender_qqs:
                    ep_qq = None
                if ep_gid is None and ep_qq is None:
                    # Unbound episode could never be recalled by assemble_context
                    continue
            await _add_episode(
                scope=raw_scope,
                ep_group_id=ep_gid,
                ep_qq_id=ep_qq,
                title=str(ep.get("title", "共同经历")),
                content=content,
                importance=float(ep.get("importance", 0.7)),
                is_anniversary=bool(ep.get("is_anniversary", False)) and not any(ad in content.lower() for ad in PROMO_OR_AD_CUES),
                privacy_tier=str(ep.get("privacy_tier") or ("L0" if raw_scope == "public_group" else "L2")).upper(),
                privacy_summary=str(ep.get("privacy_summary") or ""),
                emotion_valence=float(ep.get("emotion_valence", 0.0) or 0.0),
                emotional_salience=float(ep.get("emotional_salience", 0.0) or 0.0),
                subject_qq=ep.get("_verified_subject_qq"),
                participant_qqs=ep.get("_verified_participant_qqs"),
                evidence_msg_ids=ep.get("_verified_evidence_msg_ids"),
            )
            episodes_created += 1
        return episodes_created

    async def _extract_self_facts(
        self,
        session: AsyncSession,
        msgs: list[ChatMessage],
        llm_extracted: dict[str, Any],
        today_local: Any,
    ) -> int:
        """Persist bot-stated self-consistency facts (scope='self') strictly backed by bot_reply group messages."""
        msg_by_id = {int(m.id): m for m in msgs if getattr(m, "id", None) is not None}
        created = 0
        for item in llm_extracted.get("self_facts") or []:
            if created >= 5:
                break
            if not isinstance(item, dict):
                continue
            raw_ev = item.get("evidence_msg_ids")
            if not isinstance(raw_ev, list):
                continue
            ev_ids = [
                int(x)
                for x in raw_ev
                if str(x).isdigit()
                and int(x) in msg_by_id
                and msg_by_id[int(x)].gatekeeper_decision == "bot_reply"
                and msg_by_id[int(x)].scene == "group"
            ]
            if not ev_ids:
                continue
            fact = str(item.get("fact") or "").strip()
            if not (4 <= len(fact) <= 80):
                continue
            if re.search(r"\d{6,}|\[CQ:|http", fact, re.IGNORECASE):
                continue
            kind = str(item.get("kind") or "preference").strip().lower()
            if kind not in ("preference", "experience", "opinion", "promise"):
                kind = "preference"
            emb = None
            try:
                emb = await self.model_hub.embed_text(session, fact)
            except Exception:
                emb = None
            await self.memory_service.upsert_episode_with_resolution(
                session,
                scope="self",
                group_id=None,
                qq_id=None,
                title=f"[{kind}]",
                content=fact,
                importance=0.75 if kind == "promise" else 0.6,
                event_date=today_local,
                embedding=emb,
                model_hub=self.model_hub,
                privacy_tier="L0",
                evidence_msg_ids=ev_ids,
            )
            created += 1
        return created

    async def _audit_bot_expression_habits(self, session: AsyncSession, now_utc: datetime) -> dict[str, int]:
        """Sample recent 20 bot replies for verbosity & repetitive openers; emit 48h hints & pending banned_phrases."""
        # Expire stale hints first
        active_hints = list(
            (
                await session.execute(
                    select(EvolutionSuggestion).where(
                        EvolutionSuggestion.suggestion_type == "correction_hint",
                        EvolutionSuggestion.status == "active",
                    )
                )
            )
            .scalars()
            .all()
        )
        for h in active_hints:
            exp = h.expires_at
            if exp is not None:
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                if exp <= now_utc:
                    h.status = "expired"

        replies = [
            r.strip()
            for r in (
                await session.execute(
                    select(ChatMessage.raw_text)
                    .where(ChatMessage.gatekeeper_decision == "bot_reply", ChatMessage.is_recalled.is_(False))
                    .order_by(ChatMessage.id.desc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
            if r and r.strip()
        ]
        if len(replies) < 5:
            replies = [
                r.strip()
                for r in (
                    await session.execute(
                        select(OutboxDelivery.payload_text)
                        .where(OutboxDelivery.status == "sent")
                        .order_by(OutboxDelivery.id.desc())
                        .limit(20)
                    )
                )
                .scalars()
                .all()
                if r and r.strip()
            ]

        if len(replies) < 5:
            return {"correction_hints_created": 0, "banned_phrase_candidates": 0, "persona_advices_created": 0}

        hint_parts: list[str] = []
        avg_len = sum(len(r) for r in replies) / len(replies)
        if avg_len > 45:
            hint_parts.append(f"近期回复平均偏长（约 {int(round(avg_len))} 字），接下来群聊尽量压到 10~25 字短句。")

        opener_counts: Counter[str] = Counter()
        for r in replies:
            m = OPENER_RE.match(r)
            if m:
                opener_counts[m.group(1)] += 1

        banned_created = 0
        if opener_counts:
            top_opener, top_cnt = opener_counts.most_common(1)[0]
            if top_cnt >= 3 and (top_cnt / len(replies)) >= 0.30:
                hint_parts.append(f"最近 {top_cnt}/{len(replies)} 条回复都以「{top_opener}」开头，请换不同起手式，防止复读模板味。")
                if top_opener in CLICHE_OPENER_CANDIDATES or (len(top_opener) >= 2 and (top_cnt / len(replies)) >= 0.45):
                    active_persona = (
                        await session.execute(select(PersonaVersion).where(PersonaVersion.is_active.is_(True)).limit(1))
                    ).scalar_one_or_none()
                    existing_banned = set(active_persona.banned_phrases or []) if active_persona else set()
                    dup_sug = (
                        await session.execute(
                            select(EvolutionSuggestion)
                            .where(
                                EvolutionSuggestion.suggestion_type == "banned_phrase",
                                EvolutionSuggestion.title == f"高频口癖词：{top_opener}",
                            )
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if top_opener not in existing_banned and dup_sug is None:
                        session.add(
                            EvolutionSuggestion(
                                suggestion_type="banned_phrase",
                                status="pending",
                                title=f"高频口癖词：{top_opener}",
                                content_json={"phrase": top_opener, "count": top_cnt, "sample_size": len(replies)},
                                reason=f"近 {len(replies)} 条回复中有 {top_cnt} 条以「{top_opener}」起手，建议审核心意加入禁用词。",
                            )
                        )
                        banned_created += 1

        hints_created = 0
        if hint_parts:
            combined_hint = " ".join(hint_parts)
            # Replace older active auto-hints so prompt stays clean and bounded
            for h in active_hints:
                if h.status == "active":
                    h.status = "expired"
            session.add(
                EvolutionSuggestion(
                    suggestion_type="correction_hint",
                    status="active",
                    title="48h 表达自纠偏提醒",
                    content_json={"hint": combined_hint, "avg_len": round(avg_len, 1), "sample_size": len(replies)},
                    reason="夜间抽检最近 20 条回复自动生成，48 小时后自动失效（不修改核心人设）。",
                    expires_at=now_utc + timedelta(hours=48),
                )
            )
            hints_created = 1

        await session.flush()
        return {
            "correction_hints_created": hints_created,
            "banned_phrase_candidates": banned_created,
            "persona_advices_created": 0,
        }

    async def _record_persona_advices(self, session: AsyncSession, llm_extracted: dict[str, Any]) -> int:
        existing_rows = (
            await session.execute(
                select(EvolutionSuggestion).where(
                    EvolutionSuggestion.suggestion_type == "persona_advice",
                    EvolutionSuggestion.status.in_(("pending", "approved")),
                )
            )
        ).scalars().all()
        seen_titles = {str(r.title or "").strip().lower() for r in existing_rows if r.title}
        seen_advices = {
            str((r.content_json or {}).get("advice") or "").strip().lower()
            for r in existing_rows
            if isinstance(r.content_json, dict) and r.content_json.get("advice")
        }

        created = 0
        for adv in llm_extracted.get("persona_advices", []):
            if created >= 2:
                break
            if not isinstance(adv, dict):
                continue
            advice_text = str(adv.get("advice") or adv.get("suggestion") or "").strip()
            if not advice_text:
                continue
            title = str(adv.get("title") or "人设微调建议（待人工审批）").strip()[:180]
            if title.lower() in seen_titles or advice_text.lower() in seen_advices:
                continue
            seen_titles.add(title.lower())
            seen_advices.add(advice_text.lower())
            session.add(
                EvolutionSuggestion(
                    suggestion_type="persona_advice",
                    status="pending",
                    title=title,
                    content_json={"advice": advice_text},
                    reason=str(adv.get("reason") or "夜间反思分析提出的核心性格建议，绝不自动覆盖 System Prompt。"),
                )
            )
            created += 1
        return created

    @staticmethod
    def _parse_llm_json(raw_text: str) -> dict[str, Any]:
        """Parse JSON robustly even when wrapped in markdown code fences or prose."""
        text = (raw_text or "").strip()
        if not text:
            return {}
        fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
        if fence_match:
            text = fence_match.group(1).strip()
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            start = text.find("{")
            end = text.rfind("}")
            if start != -1 and end > start:
                parsed = json.loads(text[start : end + 1])
                return parsed if isinstance(parsed, dict) else {}
            raise

    async def _run_scene_llm_reflection(
        self,
        session: AsyncSession,
        scene: str,
        scene_msgs: list[ChatMessage],
        bot_name: str = "小呆呆",
    ) -> dict[str, Any]:
        window_size = 80 if scene == "group" else 60
        transcript_lines: list[str] = []
        for m in scene_msgs[-window_size:]:
            txt = (m.raw_text or "").strip()
            if not txt:
                continue
            mid_tag = f"[M:{m.id}]" if getattr(m, "id", None) is not None else ""
            if m.gatekeeper_decision == "bot_reply":
                transcript_lines.append(f"{mid_tag}[我/机器人({bot_name})][群:{m.group_id or 'DM'}]: {txt}")
            else:
                transcript_lines.append(f"{mid_tag}[群友][群:{m.group_id or 'DM'}][QQ:{m.sender_qq}]{m.sender_display_name}: {txt}")
        transcript = "\n".join(transcript_lines)
        if not transcript.strip():
            return {}
        if scene == "group":
            prompt = (
                "请从以下【群聊】记录提炼纯 JSON（不要输出 markdown 代码块或额外解释；严禁写入手机号/住址/工资等隐私）：\n"
                "约束：\n"
                "1. profile_clues 只能依据该 qq_id 对应 [群友] 本人的发言原话提炼，必须填写 evidence_msg_ids（对应 [M:id] 里的纯数字），严禁依据 [我/机器人] 的吐槽或其他群友起哄给目标打标签；interaction_style 必须保持客观中性（如“爱分享联机游戏”），严禁带贬损、吐槽或负面定性标签。\n"
                "2. episodes 仅限提炼 [群友] 共同事件，必须填写 subject_qq（事件核心当事人QQ）、participant_qqs（所有涉及群友QQ数组）及 evidence_msg_ids（仅限 [群友] 的 [M:id]），content 必须写明具体群友称呼或昵称，严禁泛称“群友”导致人物张冠李戴，也严禁把 [我/机器人] 当成群友画像或写入 episodes。\n"
                "3. slang_candidates 仅收录群内反复出现且有辨识度的黑话/热梗（2-8字）及简短释义与来历，严禁收录机器人名字、单个emoji或普通完整句子。\n"
                "4. persona_advices 仅针对 [我/机器人] 自身的回复语气/节奏/习惯提出改进建议（若机器人本轮几乎未发言或无明显问题则输出空数组 []），严禁评价或建议人类群友如何发言。\n"
                "5. self_facts 仅提炼 [我/机器人] 在群里亲口说出的关于自己的稳定偏好/经历/观点/对某人的承诺（需在后续对话保持一致），evidence_msg_ids 必须填 [我/机器人] 自己的 [M:id]，严禁把对别人的玩笑或客套话算进去；没有则输出空数组 []。\n"
                '{"profile_clues":[{"qq_id":123,"evidence_msg_ids":[101],"category":"interests","value":"...","recent_state":"","ttl_days":10,"interaction_style":"","boundary":""}],'
                '"slang_candidates":[{"group_id":123,"phrase":"...","meaning":"简短释义","origin":"≤30字来历：谁在什么情境下说出来/怎么火的"}],'
                '"episodes":[{"group_id":123,"qq_id":123,"subject_qq":123,"participant_qqs":[123],"evidence_msg_ids":[101],"title":"...","content":"...","importance":0.7,"emotion_valence":0.0,"emotional_salience":0.4,"is_anniversary":false}],'
                '"self_facts":[{"evidence_msg_ids":[101],"kind":"preference|experience|opinion|promise","fact":"≤40字，第一人称，如\'我最近在追《葬送的芙莉莲》\'"}],'
                '"persona_advices":[{"title":"...","advice":"...","reason":"..."}]}\n\n'
                + transcript
            )
        else:
            prompt = (
                "请从以下【私聊】记录提炼纯 JSON（不要输出 markdown 代码块或额外解释；仅提炼该用户的私聊画像线索与共同记忆事件）：\n"
                "privacy_tier 分级标准：L0=普通游戏/动漫/吃饭等公开日常；L1=轻私密小约定/悄悄话（必须填极简脱敏存在性摘要 privacy_summary，不含具体细节）；L2=高度隐私/感情情绪倾诉/个人资料/不确定默认。\n"
                '{"profile_clues":[{"qq_id":123,"category":"interests","value":"...","recent_state":"","ttl_days":10,"interaction_style":"","boundary":""}],'
                '"episodes":[{"qq_id":123,"title":"...","content":"...","privacy_tier":"L2","privacy_summary":"","importance":0.7,"emotion_valence":0.0,"emotional_salience":0.5,"is_anniversary":false}]}\n\n'
                + transcript
            )
        try:
            res = await self.model_hub.chat_complete(
                session,
                slot="reflection",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=1500,
                source="reflection",
                disable_thinking=True,
            )
            parsed = self._parse_llm_json(res.content)
        except Exception as exc:
            logger.warning("Nightly reflection LLM extraction (%s) failed [%s]: %s", scene, type(exc).__name__, exc)
            return {}

        # Programmatically stamp scene/scope from source messages (never trust LLM to label privacy scope)
        has_msg_ids = any(getattr(m, "id", None) is not None for m in scene_msgs)
        payload_uses_provenance = any(
            isinstance(x, dict) and "evidence_msg_ids" in x
            for x in [*(parsed.get("profile_clues") or []), *(parsed.get("episodes") or [])]
        )
        for item in parsed.get("profile_clues") or []:
            if isinstance(item, dict):
                item["scene"] = scene
                if has_msg_ids and scene == "group" and payload_uses_provenance:
                    item["_provenance_enforced"] = True
        ep_scope = "public_group" if scene == "group" else "private_dm"
        for ep in parsed.get("episodes") or []:
            if isinstance(ep, dict):
                ep["scope"] = ep_scope
                if has_msg_ids and scene == "group" and payload_uses_provenance:
                    ep["_provenance_enforced"] = True
                if scene == "private":
                    ep["group_id"] = None
        if scene == "private":
            parsed["slang_candidates"] = []
            parsed["persona_advices"] = []
        return parsed

    async def _try_llm_reflection(self, session: AsyncSession, msgs: list[ChatMessage]) -> dict[str, Any]:
        active_persona = (
            await session.execute(select(PersonaVersion).where(PersonaVersion.is_active.is_(True)).limit(1))
        ).scalar_one_or_none()
        bot_name = active_persona.bot_name if active_persona else "小呆呆"

        group_msgs = [m for m in msgs if m.scene == "group"]
        private_msgs = [m for m in msgs if m.scene == "private" and m.gatekeeper_decision != "bot_reply"]
        merged: dict[str, list[Any]] = {
            "profile_clues": [],
            "slang_candidates": [],
            "episodes": [],
            "persona_advices": [],
        }
        for scene, bucket in (("group", group_msgs), ("private", private_msgs)):
            if not any(m.gatekeeper_decision != "bot_reply" for m in bucket):
                continue
            part = await self._run_scene_llm_reflection(session, scene, bucket, bot_name=bot_name)
            for key in merged:
                vals = part.get(key)
                if isinstance(vals, list):
                    merged[key].extend(vals)
        return merged

    async def _review_pending_stickers(self, session: AsyncSession, limit: int = 30) -> dict[str, int]:
        """Auto-review pending stickers during reflection using the reflection LLM (with safe heuristic fallback)."""
        stmt = (
            select(StickerAsset)
            .where(StickerAsset.status == "pending")
            .order_by(StickerAsset.positive_reactions.desc(), StickerAsset.appearance_count.desc(), StickerAsset.id.asc())
            .limit(limit)
        )
        pending = list((await session.execute(stmt)).scalars().all())
        if not pending:
            return {"approved": 0, "rejected": 0}

        from app.core.multimodal_service import download_image_bytes

        ephemeral_qq_hosts = ("multimedia.nt.qq.com.cn", "gchat.qpic.cn", "c2cpicdw.qpic.cn")
        approved = 0
        rejected = 0
        candidates: list[StickerAsset] = []
        for asset in pending:
            has_local = bool(asset.file_path and Path(asset.file_path).is_file())
            raw_url = (asset.source_url or "").strip()
            has_url = bool(raw_url.startswith(("http://", "https://")))
            if not has_local and not has_url:
                asset.status = "rejected"
                rejected += 1
                continue
            if not has_local and has_url and any(h in raw_url.lower() for h in ephemeral_qq_hosts):
                img_bytes = await download_image_bytes(raw_url, timeout=3.0)
                if not img_bytes:
                    asset.status = "rejected"
                    rejected += 1
                    continue
                try:
                    storage_dir = Path("data/stickers")
                    storage_dir.mkdir(parents=True, exist_ok=True)
                    safe_name = "".join(ch for ch in (asset.phash or f"stk_{asset.id}") if ch.isalnum() or ch in ("_", "-"))[:64]
                    dest = storage_dir / f"{safe_name}.bin"
                    dest.write_bytes(img_bytes)
                    asset.file_path = str(dest)
                except OSError:
                    pass
            candidates.append(asset)

        if not candidates:
            await session.flush()
            return {"approved": approved, "rejected": rejected}

        decisions_by_id: dict[int, dict[str, Any]] = {}
        try:
            payload_items = [
                {
                    "id": a.id,
                    "emotion_tags": a.emotion_tags or [],
                    "context_hint": (a.context_hint or "")[:140],
                    "appearance_count": a.appearance_count,
                    "positive_reactions": a.positive_reactions,
                }
                for a in candidates
            ]
            prompt = (
                "你是群聊陪伴机器人的夜间反思审核员。请根据以下待审核群聊表情包的标签、语境说明和热度，判断每张图是否适合收录进斗图库。\n"
                "规则：\n"
                "1. 若看起来像日常搞笑/吐槽/情绪表达表情包，且适合在群聊复用 -> decision='approved'，并可补充更精准的 2-3 个中文情绪标签与简短使用场景说明。\n"
                "2. 若看起来像代码/报错截图、聊天记录截图、付款码/二维码、广告、个人隐私照或毫无复用价值的普通图 -> decision='rejected'。\n"
                "3. 仅输出纯 JSON（不要 markdown 代码块）："
                '{"reviews":[{"id":1,"decision":"approved","emotion_tags":["无语","吐槽"],"context_hint":"看到离谱发言时使用"}]}\n\n'
                + json.dumps(payload_items, ensure_ascii=False)
            )
            res = await self.model_hub.chat_complete(
                session,
                slot="reflection",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=1200,
                source="reflection",
                disable_thinking=True,
            )
            parsed = self._parse_llm_json(res.content)
            for item in parsed.get("reviews") or []:
                if isinstance(item, dict) and item.get("id") is not None:
                    try:
                        decisions_by_id[int(item["id"])] = item
                    except (TypeError, ValueError):
                        continue
        except Exception as exc:
            logger.debug("Reflection sticker LLM review skipped/failed [%s]: %s", type(exc).__name__, exc)

        reject_cues = ("截图", "报错", "二维码", "收款码", "付款码", "验证码", "error", "traceback", "广告")
        for asset in candidates:
            item = decisions_by_id.get(asset.id)
            if item:
                dec = str(item.get("decision") or "").strip().lower()
                if dec == "approved":
                    asset.status = "approved"
                    tags = [str(t).strip()[:20] for t in (item.get("emotion_tags") or []) if str(t).strip()]
                    if tags:
                        asset.emotion_tags = list(dict.fromkeys(tags))[:5]
                    hint = str(item.get("context_hint") or "").strip()
                    if hint:
                        asset.context_hint = hint[:200]
                    approved += 1
                    continue
                if dec == "rejected":
                    asset.status = "rejected"
                    rejected += 1
                    continue

            # Safe deterministic fallback when reflection LLM is unavailable or undecided
            hint_lower = (asset.context_hint or "").lower()
            tags_clean = [str(t).strip().lower() for t in (asset.emotion_tags or []) if str(t).strip()]
            has_specific_tags = bool(tags_clean) and any(t not in ("fun", "未打标") for t in tags_clean)
            looks_like_noise = any(cue in hint_lower for cue in reject_cues)
            if looks_like_noise and asset.appearance_count <= 1 and asset.positive_reactions == 0:
                asset.status = "rejected"
                rejected += 1
            elif has_specific_tags or asset.appearance_count >= 2 or asset.positive_reactions >= 1:
                asset.status = "approved"
                approved += 1

        await session.flush()
        return {"approved": approved, "rejected": rejected}
