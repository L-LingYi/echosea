"""Restrained Proactive Outreach Service:
1. Casual Promise / Event Follow-up (`ScheduledFollowup`) - single gentle check-in after mentioned plans.
2. Cold-Group Interest Bubble - max 1/group/day, only when group silent >=6h and daily briefing matches group interests.
Zero spammy morning broadcasts.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import resolve_timezone
from app.core.prompt_builder import format_current_time_anchor
from app.models.db import (
    AmbientSummary,
    ChatMessage,
    DailyBriefing,
    GroupExpression,
    LifeScheduleSlot,
    QQIdentity,
    ScheduledFollowup,
)
from app.models.schemas import MessageEnvelope

logger = logging.getLogger(__name__)

PROMISE_EVENT_RE = re.compile(
    r"(今晚|明早|明天|下午|周末|一会儿|等会|晚上|最近|待会|改天)"
    r"[^，。！？\n]{0,14}"
    r"(面试|考试|开飞机|开黑|体检|出差|答辩|相亲|聚餐|出发|上号|汇报|手术|比赛|想玩|约会|加班|熬夜|睡觉|看电影|买|吃火锅|旅游|复诊)"
)


class ProactiveOutreachService:
    """Delivers restrained, context-driven follow-ups and cold-group interest bubbles."""

    def __init__(
        self,
        adapter: Any,
        model_hub: Any,
        store: Any,
        identity_service: Any,
        timezone_name: str = "Asia/Shanghai",
        enabled: bool = True,
    ) -> None:
        self.adapter = adapter
        self.model_hub = model_hub
        self.store = store
        self.identity_service = identity_service
        self.timezone_name = timezone_name
        self.enabled = enabled

    async def extract_and_schedule_followup(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        now_utc: datetime | None = None,
    ) -> ScheduledFollowup | None:
        """Detect upcoming plans/events in conversation and schedule one future casual check-in."""
        if not self.enabled or not envelope.raw_text:
            return None
        bot_qq = getattr(self.adapter, "bot_qq", 0)
        if bot_qq and envelope.sender_qq == bot_qq:
            return None

        m = PROMISE_EVENT_RE.search(envelope.raw_text)
        if not m:
            return None

        time_word, event_word = m.group(1), m.group(2)
        topic = f"{time_word}{event_word}"[:120]
        now = now_utc or datetime.now(timezone.utc)
        tz = resolve_timezone(self.timezone_name)
        local_dt = now.astimezone(tz)

        if time_word in ("明早", "明天"):
            target_local = (local_dt + timedelta(days=1)).replace(hour=10, minute=30, second=0, microsecond=0)
            if time_word == "明天":
                target_local = target_local.replace(hour=20, minute=0)
        elif time_word == "周末":
            target_local = local_dt + timedelta(hours=24)
        else:
            target_local = local_dt + timedelta(hours=5)

        # Snap to waking hours [09:30, 21:30]
        if target_local.hour >= 22:
            target_local = (target_local + timedelta(days=1)).replace(hour=10, minute=15, second=0, microsecond=0)
        elif target_local.hour < 9:
            target_local = target_local.replace(hour=10, minute=0, second=0, microsecond=0)

        due_utc = target_local.astimezone(timezone.utc)

        # Deduplicate pending/recent same-user topic within 24h
        recent_cutoff = now - timedelta(hours=24)
        dup_stmt = select(ScheduledFollowup.id).where(
            ScheduledFollowup.qq_id == envelope.sender_qq,
            ScheduledFollowup.topic == topic,
            ScheduledFollowup.created_at >= recent_cutoff,
        )
        if (await session.execute(dup_stmt)).scalar_one_or_none() is not None:
            return None

        row = ScheduledFollowup(
            scene=envelope.scene,
            group_id=envelope.group_id,
            qq_id=envelope.sender_qq,
            topic=topic,
            context_summary=f"{envelope.display_name} 提到「{envelope.raw_text.strip()[:120]}」",
            due_at=due_utc,
            status="pending",
        )
        session.add(row)
        await session.flush()
        return row

    async def _is_sleeping_hour(self, session: AsyncSession, local_hour: int) -> bool:
        if local_hour < 9 or local_hour >= 22:
            return True
        slots = list((await session.execute(select(LifeScheduleSlot))).scalars().all())
        for s in slots:
            if s.start_hour <= local_hour < s.end_hour and s.is_sleeping:
                return True
        return False

    async def _record_proactive_message(
        self,
        session: AsyncSession,
        scene: str,
        target_id: int,
        text: str,
        gateway_msg_id: str | None,
    ) -> None:
        bot_qq = getattr(self.adapter, "bot_qq", 0)
        if not bot_qq:
            return
        await self.identity_service.ensure_bot_identity_stub(session, bot_qq)
        import uuid

        session.add(
            ChatMessage(
                message_id=str(gateway_msg_id or f"pro_{uuid.uuid4().hex[:10]}"),
                scene=scene,
                group_id=target_id if scene == "group" else None,
                peer_qq=target_id if scene == "private" else None,
                sender_qq=bot_qq,
                sender_display_name="小呆呆",
                raw_text=text,
                gatekeeper_decision="bot_reply",
                gatekeeper_score=1.0,
                is_recalled=False,
                is_ambient_only=False,
            )
        )
        await session.flush()

    async def run_due_followups(self, session: AsyncSession, now_utc: datetime | None = None) -> int:
        if not self.enabled:
            return 0
        now = now_utc or datetime.now(timezone.utc)
        tz = resolve_timezone(self.timezone_name)
        local_dt = now.astimezone(tz)
        if await self._is_sleeping_hour(session, local_dt.hour):
            return 0

        due_rows = list(
            (
                await session.execute(
                    select(ScheduledFollowup)
                    .where(ScheduledFollowup.status == "pending", ScheduledFollowup.due_at <= now)
                    .order_by(ScheduledFollowup.due_at.asc())
                    .limit(5)
                )
            )
            .scalars()
            .all()
        )
        sent_count = 0
        today_str = local_dt.date().isoformat()
        for row in due_rows:
            if (now - (row.due_at.replace(tzinfo=timezone.utc) if row.due_at.tzinfo is None else row.due_at)).total_seconds() > 43200:
                row.status = "expired"
                continue
            target_id = row.group_id if row.scene == "group" and row.group_id else row.qq_id
            cap_key = f"proactive:daily:{row.scene}:{target_id}:{today_str}"
            if await self.store.get_json(cap_key):
                continue

            ident = await session.get(QQIdentity, row.qq_id)
            name = (ident.group_cards or {}).get(str(row.group_id)) if (ident and row.group_id) else None
            disp = str(name or (ident.nickname if ident else "") or row.qq_id).strip()

            fallback_line = f"对了{disp}，之前说「{row.topic}」咋样了呀？"
            text_to_send = fallback_line
            if self.model_hub is not None:
                try:
                    comp = await self.model_hub.chat_complete(
                        session=session,
                        slot="main_brain",
                        messages=[
                            {"role": "system", "content": "你是小呆呆，用一句 10-25 字自然随口的话回访群友之前提到的事，带点轻松关心和微甜熟络感，不要客服腔。"},
                            {"role": "user", "content": f"当前时间：{format_current_time_anchor(local_dt, self.timezone_name)}\n对方昵称：{disp}\n之前内容：{row.context_summary}"},
                        ],
                        temperature=0.95,
                        max_tokens=180,
                        source="production",
                        disable_thinking=True,
                    )
                    if comp.content and len(comp.content.strip()) <= 60:
                        text_to_send = comp.content.strip()
                except Exception:
                    text_to_send = fallback_line

            delivery = await self.adapter.send_message(session, row.scene, target_id, text_to_send)
            if delivery.status == "sent":
                row.status = "sent"
                row.sent_at = now
                await self.store.set_json(cap_key, True, ttl_seconds=90000)
                await self._record_proactive_message(session, row.scene, target_id, text_to_send, delivery.onebot_message_id)
                sent_count += 1
        await session.flush()
        return sent_count

    async def run_cold_group_bubbles(
        self,
        session: AsyncSession,
        now_utc: datetime | None = None,
        min_silence_seconds: float = 14400.0,
    ) -> int:
        """Send at most 1/day casual topic bubble in a long-silent group if today's briefing matches group interests."""
        if not self.enabled:
            return 0
        now = now_utc or datetime.now(timezone.utc)
        tz = resolve_timezone(self.timezone_name)
        local_dt = now.astimezone(tz)
        if local_dt.hour < 10 or await self._is_sleeping_hour(session, local_dt.hour):
            return 0

        briefing = (
            await session.execute(select(DailyBriefing).order_by(DailyBriefing.created_at.desc()).limit(1))
        ).scalar_one_or_none()
        if not briefing or not briefing.source_items:
            return 0

        # Active groups observed in chat_messages
        group_rows = (
            await session.execute(
                select(ChatMessage.group_id, func.max(ChatMessage.created_at))
                .where(ChatMessage.scene == "group", ChatMessage.group_id.is_not(None))
                .group_by(ChatMessage.group_id)
            )
        ).all()

        today_str = local_dt.date().isoformat()
        sent = 0
        for gid, last_at in group_rows:
            if not gid or last_at is None:
                continue
            last_utc = last_at.replace(tzinfo=timezone.utc) if last_at.tzinfo is None else last_at.astimezone(timezone.utc)
            if (now - last_utc).total_seconds() < min_silence_seconds:
                continue

            daily_key = f"proactive:cold:{gid}:{today_str}"
            if await self.store.get_json(daily_key):
                continue

            # Gather group topic keywords from ambient summaries + approved group expressions + member interests
            topic_tokens: set[str] = set()
            amb_rows = (
                await session.execute(
                    select(AmbientSummary).where(AmbientSummary.group_id == gid).order_by(AmbientSummary.window_end.desc()).limit(5)
                )
            ).scalars().all()
            for a in amb_rows:
                for t in (a.topics or []):
                    if len(str(t).strip()) >= 2:
                        topic_tokens.add(str(t).strip().lower())
            expr_rows = (
                await session.execute(select(GroupExpression.phrase).where(GroupExpression.group_id == gid, GroupExpression.status == "approved").limit(15))
            ).scalars().all()
            for p in expr_rows:
                if len(str(p).strip()) >= 2:
                    topic_tokens.add(str(p).strip().lower())

            best_item: dict[str, Any] | None = None
            best_score = 0.0
            if topic_tokens:
                for item in briefing.source_items:
                    title = str(item.get("title") or "").lower()
                    hits = sum(1 for tok in topic_tokens if tok in title)
                    if hits > 0:
                        score = min(1.0, 0.45 + 0.25 * (hits - 1))
                        if score > best_score:
                            best_score = score
                            best_item = item

            recent_amb_topic = ""
            if amb_rows:
                first_topics = [str(t).strip() for t in (amb_rows[0].topics or []) if len(str(t).strip()) >= 2]
                if first_topics:
                    recent_amb_topic = first_topics[0]

            import re as _re

            def _clean_headline(raw_title: str, max_len: int = 44) -> str:
                cleaned_t = _re.sub(r"^(?:\[[^\]]{1,16}\]|【[^】]{1,16}】)\s*", "", (raw_title or "").strip())
                cleaned_t = _re.sub(r"\s+", " ", cleaned_t).strip()
                if len(cleaned_t) <= max_len:
                    return cleaned_t
                cut = cleaned_t[:max_len]
                for sep in ("。", "！", "？", "；", "，", "：", " ", "—"):
                    pos = cut.rfind(sep)
                    if pos >= max(10, max_len // 2):
                        return cut[:pos].rstrip("，：: -—")
                return cut.rstrip("，：: -—")

            if best_item is not None and best_score >= 0.45:
                title = _clean_headline(str(best_item.get("title") or ""), max_len=48)
                prompt_hint = f"新闻标题：{title}"
                fallback_bubble = f"刚刷到个有意思的，{title}，你们有关注这茬没"
            elif recent_amb_topic:
                title = _clean_headline(recent_amb_topic, max_len=32)
                prompt_hint = f"群里前阵子聊过的话题：{title}（自然顺着带一句或问下进展，带点熟络轻撩感）"
                fallback_bubble = f"对了，之前聊的{title}后来咋样了"
            elif briefing.source_items:
                title = _clean_headline(str(briefing.source_items[0].get("title") or ""), max_len=44)
                if not title:
                    continue
                prompt_hint = f"今日热榜新闻：{title}"
                fallback_bubble = f"刚刷到「{title}」，有点意思"
            else:
                continue

            bubble = ""
            if self.model_hub is not None:
                try:
                    comp = await self.model_hub.chat_complete(
                        session=session,
                        slot="main_brain",
                        messages=[
                            {
                                "role": "system",
                                "content": (
                                    "你是小呆呆，群里安静了一阵，你随口抛个轻松话题搭话。"
                                    "要求：用 1 句 10-28 字自然中文口语吐槽或搭话，贴近日常生活或大家聊过的梗，"
                                    "禁止用「群里安静半天了」「你们都在摸鱼吗」「早安/大家在干嘛」等模板腔，"
                                    "禁止原封不动照搬新闻标题或夹杂英文词。"
                                ),
                            },
                            {"role": "user", "content": f"当前时间：{format_current_time_anchor(local_dt, self.timezone_name)}\n{prompt_hint}"},
                        ],
                        temperature=0.95,
                        max_tokens=180,
                        source="production",
                        disable_thinking=True,
                    )
                    cand = (comp.content or "").strip()
                    if cand and len(cand) <= 70:
                        bubble = cand
                except RuntimeError as exc:
                    if "No enabled model provider" in str(exc):
                        bubble = fallback_bubble
                    else:
                        bubble = ""
                except Exception:
                    bubble = ""
                if not bubble:
                    continue
            else:
                bubble = fallback_bubble

            delivery = await self.adapter.send_message(session, "group", int(gid), bubble)
            if delivery.status == "sent":
                await self.store.set_json(daily_key, True, ttl_seconds=90000)
                await self._record_proactive_message(session, "group", int(gid), bubble, delivery.onebot_message_id)
                sent += 1
        return sent
