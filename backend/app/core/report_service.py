"""Group Period Highlight Report Builder (strictly public-group data only)."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import resolve_timezone
from app.core.profile_schema import normalize_profile, relationship_tier
from app.models.db import ChatMessage, GroupExpression, MemoryEpisode, QQIdentity


class GroupReportService:
    """Generates periodic group highlights, active speakers, top slang with origins, and a short summary."""

    async def build_group_report(
        self,
        session: AsyncSession,
        group_id: int,
        *,
        days: int = 30,
        now_utc: datetime | None = None,
        model_hub: Any = None,
        timezone_name: str = "Asia/Shanghai",
        bot_qqs: set[int] | None = None,
    ) -> dict[str, Any]:
        now = now_utc or datetime.now(timezone.utc)
        cutoff = now - timedelta(days=max(1, int(days)))
        tz = resolve_timezone(timezone_name)
        bot_set = {int(q) for q in (bot_qqs or set()) if q}

        msg_stmt = (
            select(ChatMessage)
            .where(
                ChatMessage.scene == "group",
                ChatMessage.group_id == group_id,
                ChatMessage.is_recalled.is_(False),
                ChatMessage.created_at >= cutoff,
            )
            .order_by(ChatMessage.created_at.asc())
        )
        msgs = list((await session.execute(msg_stmt)).scalars().all())

        speaker_counts: Counter[int] = Counter()
        speaker_names: dict[int, str] = {}
        hour_counts: Counter[int] = Counter()
        bot_replies = 0
        human_messages = 0

        for m in msgs:
            is_bot = m.gatekeeper_decision == "bot_reply" or int(m.sender_qq) in bot_set
            if m.created_at:
                dt_local = (m.created_at.replace(tzinfo=timezone.utc) if m.created_at.tzinfo is None else m.created_at).astimezone(tz)
                hour_counts[dt_local.hour] += 1
            if is_bot:
                bot_replies += 1
            else:
                human_messages += 1
                qq = int(m.sender_qq)
                speaker_counts[qq] += 1
                if (m.sender_display_name or "").strip():
                    speaker_names[qq] = str(m.sender_display_name).strip()

        top_qqs = [qq for qq, _ in speaker_counts.most_common(5)]
        ident_map: dict[int, QQIdentity] = {}
        if top_qqs:
            ident_rows = (await session.execute(select(QQIdentity).where(QQIdentity.qq_id.in_(top_qqs)))).scalars().all()
            ident_map = {int(row.qq_id): row for row in ident_rows}

        top_speakers: list[dict[str, Any]] = []
        for qq, cnt in speaker_counts.most_common(5):
            ident = ident_map.get(qq)
            rel_lvl = int(ident.relationship_level or 0) if ident else 0
            _, tier_label = relationship_tier(rel_lvl)
            preferred = ""
            if ident is not None:
                # Strictly normalize ONLY public_profile; NEVER touch private_profile!
                pub = normalize_profile(ident.public_profile or {}, relationship_level=rel_lvl, now_utc=now)
                preferred = str(pub["relationship"].get("preferred_address") or "")
                card_name = (ident.group_cards or {}).get(str(group_id)) or ident.nickname
            else:
                card_name = ""
            disp = str(card_name or speaker_names.get(qq) or qq).strip()
            top_speakers.append(
                {
                    "qq_id": qq,
                    "display_name": disp,
                    "count": cnt,
                    "relationship_tier": tier_label,
                    "preferred_address": preferred,
                }
            )

        slang_stmt = (
            select(GroupExpression)
            .where(GroupExpression.group_id == group_id, GroupExpression.status == "approved")
            .order_by(GroupExpression.usage_count.desc())
            .limit(6)
        )
        top_slang = [
            {
                "phrase": e.phrase,
                "meaning": e.meaning,
                "origin": str(getattr(e, "origin", "") or ""),
                "usage_count": int(e.usage_count or 0),
            }
            for e in (await session.execute(slang_stmt)).scalars().all()
        ]

        ep_stmt = (
            select(MemoryEpisode)
            .where(
                MemoryEpisode.scope == "public_group",
                MemoryEpisode.group_id == group_id,
                MemoryEpisode.is_archived.is_(False),
                MemoryEpisode.invalidated_at.is_(None),
                MemoryEpisode.created_at >= cutoff,
            )
            .order_by(MemoryEpisode.is_anniversary.desc(), MemoryEpisode.importance.desc(), MemoryEpisode.created_at.desc())
            .limit(5)
        )
        highlights = [
            {
                "id": ep.id,
                "title": ep.title,
                "content": ep.content,
                "is_anniversary": bool(ep.is_anniversary),
                "importance": float(ep.importance or 0.5),
                "created_at": ep.created_at.isoformat() if ep.created_at else None,
            }
            for ep in (await session.execute(ep_stmt)).scalars().all()
        ]

        peak_hour = hour_counts.most_common(1)[0][0] if hour_counts else None
        top_names_str = "、".join(s["display_name"] for s in top_speakers[:3]) or "各位群友"
        slang_str = "、".join(f"「{s['phrase']}」" for s in top_slang[:3])
        fallback_summary = (
            f"最近{days}天本群共产生 {human_messages} 条群友发言（活跃 {len(speaker_counts)} 人，小呆呆接话 {bot_replies} 次），"
            f"最常冒泡的是 {top_names_str}"
            + (f"，最热黑话有 {slang_str}" if slang_str else "")
            + (f"，共留下 {len(highlights)} 个群名场面。" if highlights else "。")
        )

        narrative_summary = fallback_summary
        if model_hub is not None and hasattr(model_hub, "chat_complete") and (human_messages > 0 or highlights):
            try:
                comp = await model_hub.chat_complete(
                    session,
                    slot="reflection",
                    messages=[
                        {
                            "role": "system",
                            "content": "你是小呆呆，用一段80字以内轻松温暖、带点群友口吻的中文总结这份群聊阶段报告，别写成公文。",
                        },
                        {
                            "role": "user",
                            "content": (
                                f"统计：群友发言{human_messages}条、最活跃：{top_names_str}、"
                                f"热梗：{slang_str or '暂无'}、名场面：{'；'.join(h['title'] for h in highlights[:3]) or '暂无'}"
                            ),
                        },
                    ],
                    temperature=0.6,
                    max_tokens=180,
                    source="report",
                    disable_thinking=True,
                )
                txt = (getattr(comp, "content", "") or "").strip()
                if txt:
                    narrative_summary = txt[:240]
            except Exception:
                narrative_summary = fallback_summary

        return {
            "group_id": group_id,
            "period": {
                "days": days,
                "start": cutoff.isoformat(),
                "end": now.isoformat(),
            },
            "message_stats": {
                "human_messages": human_messages,
                "bot_replies": bot_replies,
                "active_members": len(speaker_counts),
                "peak_hour": peak_hour,
            },
            "top_speakers": top_speakers,
            "top_slang": top_slang,
            "highlights": highlights,
            "narrative_summary": narrative_summary,
        }
