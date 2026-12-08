"""Restrained Proactive Outreach Service:
1. Casual Promise / Event Follow-up (`ScheduledFollowup`) - single gentle check-in after mentioned plans.
2. Cold-Group Interest Bubble - max 1/group/day, only when group silent >=6h and daily briefing matches group interests.
Zero spammy morning broadcasts.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.config import resolve_timezone
from app.core.access_control import check_outbound_access, get_access_control, parse_id_list
from app.core.memory_service import MemoryService
from app.core.prompt_builder import extract_appraisal_block, format_current_time_anchor, sanitize_anti_ai_flavor
from app.models.db import (
    AmbientSummary,
    ChatMessage,
    DailyBriefing,
    GroupExpression,
    LifeScheduleSlot,
    QQIdentity,
    ScheduledFollowup,
    SystemConfig,
)
from app.models.schemas import MessageEnvelope

logger = logging.getLogger(__name__)

PROMISE_EVENT_RE = re.compile(
    r"(今晚|明早|明天|下午|周末|一会儿|等会|晚上|最近|待会|改天)"
    r"[^，。！？\n]{0,14}"
    r"(面试|考试|开飞机|开黑|体检|出差|答辩|相亲|聚餐|出发|上号|汇报|手术|比赛|想玩|约会|加班|熬夜|睡觉|看电影|买|吃火锅|旅游|复诊)"
)

FUTURE_CUE_RE = re.compile(
    r"(今晚|今天晚上|明早|明天|后天|大后天|周[一二三四五六日天末]|下周|下个?月|下礼拜|"
    r"过两天|过几天|月底|月初|待会|等会|一会儿|晚点|\d{1,2}[月号日]|\d{1,2}点)"
)


def _parse_json_obj(text: str | None) -> dict[str, Any]:
    """Parse first JSON object from an LLM reply (tolerating markdown code fences)."""
    raw = (text or "").strip()
    if not raw:
        return {}
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return {}
    try:
        parsed = json.loads(raw[start : end + 1])
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _tokens_ge2(text: str) -> set[str]:
    return {t for t in MemoryService._tokenize_for_recall(text) if len(t) >= 2}

DAILY_DIGEST_SCOPE = ("global", "daily_digest")

PREFERRED_TAG_PRESETS: list[str] = [
    "AI / 大模型",
    "科技数码",
    "开源 / GitHub",
    "游戏 / 二次元",
    "财经 / 投资",
    "社会民生",
    "职场 / 教育",
    "影视 / 文化",
    "国际大事",
    "科学探索",
]

EXCLUDED_TAG_PRESETS: list[str] = [
    "娱乐八卦",
    "明星绯闻",
    "饭圈吵架",
    "体育赛事",
    "加密货币 / 币圈",
    "房地产",
    "汽车",
    "情感水帖",
    "营销广告",
    "地方琐事",
]

DEFAULT_DAILY_DIGEST_CONFIG: dict[str, Any] = {
    "enabled": True,
    "allow_member_trigger": True,
    "send_hour": 9,
    "send_minute": 30,
    "target_groups": [],
    "max_items": 5,
    "preferred_tags": ["AI / 大模型", "科技数码", "开源 / GitHub", "社会民生"],
    "excluded_tags": ["娱乐八卦", "明星绯闻", "加密货币 / 币圈", "情感水帖"],
    "focus_hint": "",
}


def _normalize_tag_list(raw: Any, max_tags: int = 20) -> list[str]:
    """Normalize a tag list or delimited string into deduplicated short tags."""
    items: list[Any]
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        items = list(raw)
    elif isinstance(raw, str):
        items = [tok for tok in re.split(r"[,，;；\n|]+", raw.strip()) if tok]
    else:
        return []

    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        tag = str(item or "").strip()[:24]
        if not tag:
            continue
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            out.append(tag)
            if len(out) >= max_tags:
                break
    return out


def normalize_daily_digest_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize and clamp daily curated hot-topic digest configuration."""
    data = raw if isinstance(raw, dict) else {}
    try:
        send_hour = max(0, min(23, int(data.get("send_hour", DEFAULT_DAILY_DIGEST_CONFIG["send_hour"]))))
    except (TypeError, ValueError):
        send_hour = int(DEFAULT_DAILY_DIGEST_CONFIG["send_hour"])
    try:
        send_minute = max(0, min(59, int(data.get("send_minute", DEFAULT_DAILY_DIGEST_CONFIG["send_minute"]))))
    except (TypeError, ValueError):
        send_minute = int(DEFAULT_DAILY_DIGEST_CONFIG["send_minute"])
    try:
        max_items = max(3, min(8, int(data.get("max_items", DEFAULT_DAILY_DIGEST_CONFIG["max_items"]))))
    except (TypeError, ValueError):
        max_items = int(DEFAULT_DAILY_DIGEST_CONFIG["max_items"])

    raw_pref = data.get("preferred_tags")
    preferred_tags = (
        list(DEFAULT_DAILY_DIGEST_CONFIG["preferred_tags"])
        if raw_pref is None
        else _normalize_tag_list(raw_pref)
    )
    raw_excl = data.get("excluded_tags")
    excluded_tags = (
        list(DEFAULT_DAILY_DIGEST_CONFIG["excluded_tags"])
        if raw_excl is None
        else _normalize_tag_list(raw_excl)
    )
    focus_hint = str(data.get("focus_hint") or "").strip()[:200]
    return {
        "enabled": bool(data.get("enabled", DEFAULT_DAILY_DIGEST_CONFIG["enabled"])),
        "allow_member_trigger": bool(
            data.get("allow_member_trigger", DEFAULT_DAILY_DIGEST_CONFIG["allow_member_trigger"])
        ),
        "send_hour": send_hour,
        "send_minute": send_minute,
        "target_groups": parse_id_list(data.get("target_groups")),
        "max_items": max_items,
        "preferred_tags": preferred_tags,
        "excluded_tags": excluded_tags,
        "focus_hint": focus_hint,
    }


_STANDALONE_DIGEST_RE = re.compile(
    r"^[/#！!]?\s*"
    r"(?:(刷新|更新)\s*)?"
    r"(?:今日|今天|每日)?"
    r"\s*(?:([^\s，。！？?]{1,10}?)\s*)?"
    r"(?:热点(?:总结|汇总|速览|简报)?|热榜(?:总结|汇总|速览)?|速览|简报)"
    r"(?:\s*(刷新|更新|总结|汇总))?"
    r"\s*[？?!！。]*$"
)
_STANDALONE_EXACT_PREFIX_WORDS = (
    "今日热点",
    "今天热点",
    "每日热点",
    "热点总结",
    "热点汇总",
    "热点速览",
    "今日速览",
    "每日速览",
    "今日简报",
    "每日简报",
    "今日热榜",
    "每日热榜",
    "刷新热点",
    "更新热点",
)
_ADDRESSED_DIGEST_RE = re.compile(
    r"(?:"
    r"(?:今天|今日|每日|最近).{0,6}(?:有啥|有什么|发下|来份|来个|看看|讲讲|说说|汇总|总结).{0,6}(?:热点|热榜|大新闻|速览|简报)"
    r"|(?:总结|汇总|整理|发|来份|来个|看下|看看).{0,6}(?:今天|今日|每日)?(?:热点|热榜|速览|简报)"
    r"|(?:今日|今天|每日)(?:热点|热榜|速览|简报)"
    r")"
)
_TOPIC_CAPTURE_RE = re.compile(r"(?:关于|偏重|只看|只要)\s*([^\s，。！？?]{1,12}?)(?:的?(?:热点|热榜|速览|简报|新闻|资讯)|$|[，。！？?\s])")


def detect_daily_digest_request(text: str, *, addressed_to_bot: bool = False) -> tuple[bool, bool, str]:
    """Detect whether a group/DM message is asking for today's curated hot-topic digest.

    Returns (is_request, force_refresh, extra_topic).
    """
    raw = (text or "").strip()
    if not raw or len(raw) > 60:
        return False, False, ""

    # Strip leading @mentions when checking natural requests
    cleaned = re.sub(r"@\S+\s*", "", raw).strip()
    if not cleaned:
        return False, False, ""

    force_refresh = any(w in cleaned for w in ("刷新", "重新拉", "更新一下", "最新一版"))

    # 1. Explicit slash/hash or exact-prefix standalone trigger (works in group even without @bot)
    compact = re.sub(r"^[/#！!]+", "", cleaned).strip()
    is_slash_cmd = cleaned.startswith(("/", "#", "!", "！"))
    if any(compact.startswith(prefix) for prefix in _STANDALONE_EXACT_PREFIX_WORDS) and len(compact) <= 24:
        m_cmd = _STANDALONE_DIGEST_RE.match(cleaned)
        topic = (m_cmd.group(2) or "").strip() if m_cmd else ""
        if topic in ("今天", "今日", "每日", "下", "一下", "的"):
            topic = ""
        return True, force_refresh, topic

    # 2. Natural conversational request when addressed to bot (DM, @bot, or alias)
    if addressed_to_bot and not is_slash_cmd and _ADDRESSED_DIGEST_RE.search(cleaned):
        m_topic = _TOPIC_CAPTURE_RE.search(cleaned)
        topic = (m_topic.group(1) or "").strip() if m_topic else ""
        return True, force_refresh, topic

    # 3. Topic-scoped standalone command (e.g. "今日AI热点 刷新", "科技速览")
    m_standalone = _STANDALONE_DIGEST_RE.match(cleaned)
    if m_standalone:
        has_time_or_refresh = any(k in cleaned for k in ("今日", "今天", "每日", "刷新", "更新", "总结", "汇总", "速览", "简报"))
        topic = (m_standalone.group(2) or "").strip()
        if any(stop in topic for stop in ("今天", "今日", "每日", "总结", "汇总", "整理", "一下", "有啥", "有什么", "来份", "来个", "发下", "看看")):
            topic = ""
        if has_time_or_refresh and (is_slash_cmd or len(cleaned) <= 18):
            return True, force_refresh, topic

    return False, False, ""


async def get_daily_digest_config(session: AsyncSession) -> dict[str, Any]:
    """Load daily curated hot-topic digest config from SystemConfig."""
    row = (
        await session.execute(
            select(SystemConfig).where(
                SystemConfig.scope_type == DAILY_DIGEST_SCOPE[0],
                SystemConfig.scope_id == DAILY_DIGEST_SCOPE[1],
            )
        )
    ).scalar_one_or_none()
    if row is None or not isinstance(row.config_json, dict):
        return dict(DEFAULT_DAILY_DIGEST_CONFIG)
    return normalize_daily_digest_config(row.config_json)


async def save_daily_digest_config(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Persist normalized daily curated hot-topic digest config into SystemConfig."""
    normalized = normalize_daily_digest_config(payload)
    row = (
        await session.execute(
            select(SystemConfig).where(
                SystemConfig.scope_type == DAILY_DIGEST_SCOPE[0],
                SystemConfig.scope_id == DAILY_DIGEST_SCOPE[1],
            )
        )
    ).scalar_one_or_none()
    if row is None:
        session.add(
            SystemConfig(
                scope_type=DAILY_DIGEST_SCOPE[0],
                scope_id=DAILY_DIGEST_SCOPE[1],
                config_json=normalized,
            )
        )
    else:
        row.config_json = normalized
        flag_modified(row, "config_json")
    await session.flush()
    return normalized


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

    @staticmethod
    def _parse_event_local(raw_val: str | None, tz: Any) -> tuple[datetime | None, bool]:
        s = (raw_val or "").strip()
        if not s:
            return None, False
        s_norm = s.replace("/", "-").replace("T", " ")
        m_dt = re.search(r"(\d{4}-\d{1,2}-\d{1,2})\s+(\d{1,2}):(\d{1,2})", s_norm)
        if m_dt:
            try:
                y, mo, d = (int(p) for p in m_dt.group(1).split("-"))
                hh, mm = int(m_dt.group(2)), int(m_dt.group(3))
                return datetime(y, mo, d, hh, mm, tzinfo=tz), False
            except ValueError:
                return None, False
        m_d = re.search(r"(\d{4}-\d{1,2}-\d{1,2})", s_norm)
        if m_d:
            try:
                y, mo, d = (int(p) for p in m_d.group(1).split("-"))
                return datetime(y, mo, d, 0, 0, tzinfo=tz), True
            except ValueError:
                return None, False
        return None, False

    @staticmethod
    def _snap_waking_hours(target_local: datetime) -> datetime:
        if target_local.hour >= 22:
            return (target_local + timedelta(days=1)).replace(hour=10, minute=15, second=0, microsecond=0)
        if target_local.hour < 9 or (target_local.hour == 9 and target_local.minute < 30):
            return target_local.replace(hour=10, minute=0, second=0, microsecond=0)
        return target_local

    async def _can_schedule_followup(
        self,
        session: AsyncSession,
        qq_id: int,
        topic: str,
        now_utc: datetime,
    ) -> bool:
        pending_rows = list(
            (
                await session.execute(
                    select(ScheduledFollowup).where(
                        ScheduledFollowup.qq_id == qq_id,
                        ScheduledFollowup.status == "pending",
                    )
                )
            )
            .scalars()
            .all()
        )
        if len(pending_rows) >= 3:
            return False
        recent_cutoff = now_utc - timedelta(days=3)
        new_toks = _tokens_ge2(topic)
        for existing in pending_rows:
            ex_created = _as_utc(existing.created_at) if existing.created_at else now_utc
            if ex_created >= recent_cutoff:
                if existing.topic == topic:
                    return False
                if new_toks and (new_toks & _tokens_ge2(existing.topic)):
                    return False
        return True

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

        raw_text = envelope.raw_text.strip()
        if len(raw_text) < 4 or len(raw_text) > 300:
            return None

        now = now_utc or datetime.now(timezone.utc)
        tz = resolve_timezone(self.timezone_name)
        local_dt = now.astimezone(tz)

        topic = ""
        event_at_utc: datetime | None = None
        due_utc: datetime | None = None
        sensitivity = "normal"
        source = "regex"

        use_regex_fallback = False
        has_llm = self.model_hub is not None and hasattr(self.model_hub, "chat_complete")

        if has_llm and FUTURE_CUE_RE.search(raw_text):
            today_str = local_dt.date().isoformat()
            sender_rl_key = f"followup:extract:{envelope.sender_qq}"
            daily_rl_key = f"followup:extract:daily:{today_str}"
            rate_limited = False
            daily_cnt = 0
            if self.store is not None:
                try:
                    if await self.store.get_json(sender_rl_key):
                        rate_limited = True
                    else:
                        raw_cnt = await self.store.get_json(daily_rl_key)
                        daily_cnt = int(raw_cnt or 0)
                        if daily_cnt >= 60:
                            rate_limited = True
                except Exception:
                    rate_limited = False

            if rate_limited:
                return None

            quote_line = (
                f"\n引用/回复上文：{envelope.expanded_reply_text.strip()[:160]}"
                if getattr(envelope, "expanded_reply_text", None)
                else ""
            )
            prompt = (
                "请判断发言人是否在说自己接下来有具体计划/事件，事后值得像熟人一样顺口关心结果。只输出纯 JSON，不要任何多余文字。\n"
                f"当前时间：{format_current_time_anchor(local_dt, self.timezone_name)}\n"
                f"发言人：{envelope.display_name}\n"
                f"消息：{raw_text}{quote_line}\n\n"
                "规则：\n"
                "1. 仅当【发言人本人】有明确即将发生的事件或计划且事后有结果可关心（如考试、面试、看病/复诊、出差/旅游、快递快到、比赛、约好晚点打游戏等）时 follow=true。\n"
                "2. 疑问句喊别人（如“今晚有开飞机的嘛”）、否定（如“明天上午没课”）、假设闲聊、别人或机器人的事、日常固定作息（睡觉/吃饭）一律 follow=false。\n"
                "3. sensitivity：涉及生病看医/感情分手/家庭纠纷/经济困难填 sensitive，其余填 normal。\n"
                "4. topic 限 12 字以内简短概括（如“周三面试”）；event_local 填 YYYY-MM-DD HH:MM 或 YYYY-MM-DD（无法确定具体日期留空）。\n"
                '输出格式：{"follow":false,"topic":"","event_local":"","sensitivity":"normal"}'
            )
            parsed: dict[str, Any] = {}
            try:
                if self.store is not None:
                    await self.store.set_json(sender_rl_key, True, ttl_seconds=600)
                    await self.store.set_json(daily_rl_key, daily_cnt + 1, ttl_seconds=90000)
                comp = await self.model_hub.chat_complete(
                    session=session,
                    slot="reflection",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.1,
                    max_tokens=200,
                    source="followup_extract",
                    disable_thinking=True,
                )
                parsed = _parse_json_obj(getattr(comp, "content", ""))
            except Exception:
                parsed = {}

            if not parsed:
                use_regex_fallback = True
            else:
                if not bool(parsed.get("follow")):
                    return None
                topic = str(parsed.get("topic") or "").strip()[:120]
                if not topic:
                    return None
                raw_sens = str(parsed.get("sensitivity") or "normal").strip().lower()
                sensitivity = "sensitive" if raw_sens == "sensitive" else "normal"
                ev_local, date_only = self._parse_event_local(str(parsed.get("event_local") or ""), tz)
                if ev_local is None:
                    return None
                ev_utc = ev_local.astimezone(timezone.utc)
                if date_only:
                    if ev_local.date() < local_dt.date() or ev_local.date() > (local_dt + timedelta(days=21)).date():
                        return None
                    target_local = ev_local.replace(hour=20, minute=0, second=0, microsecond=0)
                    if target_local <= local_dt + timedelta(minutes=30):
                        target_local = (local_dt + timedelta(days=1)).replace(hour=10, minute=15, second=0, microsecond=0)
                else:
                    if ev_utc <= now + timedelta(minutes=30) or ev_utc >= now + timedelta(days=21):
                        return None
                    target_local = ev_local + timedelta(hours=3)
                target_local = self._snap_waking_hours(target_local)
                event_at_utc = ev_utc
                due_utc = target_local.astimezone(timezone.utc)
                source = "llm"
        else:
            use_regex_fallback = True

        if use_regex_fallback:
            m = PROMISE_EVENT_RE.search(raw_text)
            if not m:
                return None
            time_word, event_word = m.group(1), m.group(2)
            topic = f"{time_word}{event_word}"[:120]
            if time_word in ("明早", "明天"):
                target_local = (local_dt + timedelta(days=1)).replace(hour=10, minute=30, second=0, microsecond=0)
                if time_word == "明天":
                    target_local = target_local.replace(hour=20, minute=0)
            elif time_word == "周末":
                target_local = local_dt + timedelta(hours=24)
            else:
                target_local = local_dt + timedelta(hours=5)
            target_local = self._snap_waking_hours(target_local)
            due_utc = target_local.astimezone(timezone.utc)
            event_at_utc = None
            source = "regex"

        if not topic or due_utc is None:
            return None
        if not await self._can_schedule_followup(session, envelope.sender_qq, topic, now):
            return None

        row = ScheduledFollowup(
            scene=envelope.scene,
            group_id=envelope.group_id,
            qq_id=envelope.sender_qq,
            topic=topic,
            context_summary=f"{envelope.display_name} 提到「{raw_text[:120]}」",
            event_at=event_at_utc,
            due_at=due_utc,
            sensitivity=sensitivity,
            source=source,
            evidence_msg_id=getattr(envelope, "message_id", None),
            status="pending",
            created_at=now,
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
                    .limit(10)
                )
            )
            .scalars()
            .all()
        )
        access_cfg = await get_access_control(session)
        admin_qq = int(getattr(self.adapter, "admin_qq", 0) or 0)
        sent_count = 0
        today_str = local_dt.date().isoformat()
        for row in due_rows:
            due_dt = _as_utc(row.due_at)
            ev_dt = _as_utc(row.event_at) if getattr(row, "event_at", None) is not None else None
            created_dt = _as_utc(row.created_at) if row.created_at else due_dt

            if ev_dt is not None and now < ev_dt + timedelta(hours=1):
                continue
            if (now - due_dt).total_seconds() > 36 * 3600:
                row.status = "expired"
                continue

            # Cancel if user hasn't spoken anywhere in the last 14 days
            active_cutoff = now - timedelta(days=14)
            has_recent_msg = (
                await session.execute(
                    select(ChatMessage.id)
                    .where(
                        ChatMessage.sender_qq == row.qq_id,
                        ChatMessage.is_recalled.is_(False),
                        ChatMessage.created_at >= active_cutoff,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if has_recent_msg is None:
                row.status = "cancelled"
                continue

            # Cancel if user already reported/discussed the topic outcome after event/creation
            since_dt = ev_dt if ev_dt is not None else created_dt
            topic_toks = _tokens_ge2(row.topic)
            if topic_toks:
                after_msgs = (
                    await session.execute(
                        select(ChatMessage.raw_text)
                        .where(
                            ChatMessage.sender_qq == row.qq_id,
                            ChatMessage.is_recalled.is_(False),
                            ChatMessage.created_at > since_dt,
                        )
                        .order_by(ChatMessage.created_at.desc())
                        .limit(40)
                    )
                ).scalars().all()
                if any(topic_toks & _tokens_ge2(str(txt or "")) for txt in after_msgs):
                    row.status = "cancelled"
                    continue

            ident = await session.get(QQIdentity, row.qq_id)
            target_scene = row.scene
            target_id = row.group_id if row.scene == "group" and row.group_id else row.qq_id

            if getattr(row, "sensitivity", "normal") == "sensitive":
                rel_level = int(ident.relationship_level or 0) if ident else 0
                has_dm_history = (
                    await session.execute(
                        select(ChatMessage.id)
                        .where(
                            ChatMessage.scene == "private",
                            or_(ChatMessage.peer_qq == row.qq_id, ChatMessage.sender_qq == row.qq_id),
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if rel_level >= 3 and has_dm_history is not None:
                    target_scene = "private"
                    target_id = row.qq_id
                else:
                    row.status = "cancelled"
                    continue

            acl_ok, acl_reason = check_outbound_access(
                access_cfg,
                scene=target_scene,
                target_id=int(target_id or 0),
                admin_qq=admin_qq,
            )
            if not acl_ok:
                logger.info(
                    "Skipping scheduled followup #%s for %s:%s due to access_control (%s)",
                    row.id,
                    target_scene,
                    target_id,
                    acl_reason,
                )
                continue

            cap_key = f"proactive:daily:{target_scene}:{target_id}:{today_str}"
            if await self.store.get_json(cap_key):
                continue

            name = (ident.group_cards or {}).get(str(row.group_id)) if (ident and row.group_id) else None
            disp = str(name or (ident.nickname if ident else "") or row.qq_id).strip()

            fallback_line = f"{disp}，之前说「{row.topic}」咋样啦"
            text_to_send = fallback_line
            ev_hint = ev_dt.astimezone(tz).strftime("%Y-%m-%d %H:%M") if ev_dt is not None else "未知具体时刻"
            if self.model_hub is not None:
                try:
                    comp = await self.model_hub.chat_complete(
                        session=session,
                        slot="main_brain",
                        messages=[
                            {
                                "role": "system",
                                "content": "你是小呆呆，像熟人一样随口问一句对方之前提到的事结果如何，8-25字，口语，别用“对了”开头的套话，不要客服腔，不要感叹号堆叠。",
                            },
                            {
                                "role": "user",
                                "content": (
                                    f"当前时间：{format_current_time_anchor(local_dt, self.timezone_name)}\n"
                                    f"对方昵称：{disp}\n"
                                    f"事项：{row.topic}\n"
                                    f"原事件时间：{ev_hint}\n"
                                    f"之前内容：{row.context_summary}"
                                ),
                            },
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

            delivery = await self.adapter.send_message(session, target_scene, target_id, text_to_send)
            if delivery.status == "sent":
                row.status = "sent"
                row.sent_at = now
                await self.store.set_json(cap_key, True, ttl_seconds=90000)
                await self._record_proactive_message(session, target_scene, target_id, text_to_send, delivery.onebot_message_id)
                sent_count += 1
        await session.flush()
        return sent_count

    @staticmethod
    async def get_due_inline_followups(
        session: AsyncSession,
        sender_qq: int,
        scene: str,
        now_utc: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Delegate to MemoryService.get_due_inline_followups for due/ready inline check-ins."""
        return await MemoryService.get_due_inline_followups(session, sender_qq, scene, now_utc=now_utc)

    _PROACTIVE_BOUNDARY_RE = re.compile(
        r"(?:被窝|赖床|钻进被|伸出被|从兜里掏|手指头.{0,8}(?:冷|冻|伸|掏|僵)|"
        r"冻得.{0,8}(?:手|脚|僵|不想动)|嗓子疼|我去睡觉|先睡了|睡午觉|补觉)"
    )
    _COLD_WEATHER_TROPE_CUES = ("冷天", "降温", "冻得", "好冷", "太冷", "手指头", "被窝", "兜里", "热乎")

    @classmethod
    def is_proactive_boundary_violation(cls, text: str) -> bool:
        """Reject human-physiology/sleep clichés (e.g. cold fingers / staying under blanket) that violate persona."""
        return bool(cls._PROACTIVE_BOUNDARY_RE.search((text or "").strip()))

    @classmethod
    def _extract_char_bigrams(cls, text: str) -> set[str]:
        clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "", (text or "").lower())
        if len(clean) < 2:
            return {clean} if clean else set()
        return {clean[i : i + 2] for i in range(len(clean) - 1)}

    @classmethod
    def is_proactive_duplicate(
        cls,
        candidate: str,
        recent_texts: list[str],
        threshold: float = 0.32,
    ) -> bool:
        """Detect cross-group / same-group topic or phrasing duplication over recent proactive bubbles."""
        cand = (candidate or "").strip()
        if not cand or not recent_texts:
            return False
        cand_bg = cls._extract_char_bigrams(cand)
        cand_cold_hits = sum(1 for c in cls._COLD_WEATHER_TROPE_CUES if c in cand)
        for prev in recent_texts:
            prev_clean = (prev or "").strip()
            if not prev_clean:
                continue
            if cand == prev_clean:
                return True
            prev_bg = cls._extract_char_bigrams(prev_clean)
            if cand_bg and prev_bg:
                shared = len(cand_bg & prev_bg)
                ratio = shared / max(1, min(len(cand_bg), len(prev_bg)))
                if shared >= 3 and ratio >= threshold:
                    return True
            if cand_cold_hits >= 2 and sum(1 for c in cls._COLD_WEATHER_TROPE_CUES if c in prev_clean) >= 2:
                return True
        return False

    async def run_cold_group_bubbles(
        self,
        session: AsyncSession,
        now_utc: datetime | None = None,
        min_silence_seconds: float = 14400.0,
    ) -> int:
        """Send at most 1/day casual topic bubble in a long-silent group with cross-group dedup & persona boundaries."""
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

        recent_history_key = "proactive:cold:recent_history"
        raw_history = await self.store.get_json(recent_history_key)
        history_cutoff_ts = now.timestamp() - 48 * 3600
        recent_history: list[dict[str, Any]] = [
            item
            for item in (raw_history if isinstance(raw_history, list) else [])
            if isinstance(item, dict) and float(item.get("ts") or 0.0) >= history_cutoff_ts
        ][-12:]
        used_titles: set[str] = {
            str(it.get("title") or "").strip().lower() for it in recent_history if str(it.get("title") or "").strip()
        }
        recent_texts: list[str] = [
            str(it.get("text") or "").strip() for it in recent_history if str(it.get("text") or "").strip()
        ]

        access_cfg = await get_access_control(session)
        admin_qq = int(getattr(self.adapter, "admin_qq", 0) or 0)
        today_str = local_dt.date().isoformat()
        sent = 0
        for gid, last_at in group_rows:
            if not gid or last_at is None:
                continue
            acl_ok, acl_reason = check_outbound_access(
                access_cfg,
                scene="group",
                target_id=int(gid),
                admin_qq=admin_qq,
            )
            if not acl_ok:
                logger.info(
                    "Skipping cold-group bubble for group %s due to access_control (%s)",
                    gid,
                    acl_reason,
                )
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
                    title_raw = str(item.get("title") or "")
                    title_low = title_raw.lower()
                    hits = sum(1 for tok in topic_tokens if tok in title_low)
                    if hits > 0:
                        score = min(1.0, 0.45 + 0.25 * (hits - 1))
                        if title_low.strip() in used_titles:
                            score -= 0.25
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

            used_title = ""
            if best_item is not None and best_score >= 0.45:
                title = _clean_headline(str(best_item.get("title") or ""), max_len=48)
                used_title = title
                prompt_hint = f"新闻标题：{title}"
                fallback_bubble = f"刚刷到个有意思的，{title}，你们有关注这茬没"
            elif recent_amb_topic and recent_amb_topic.lower() not in used_titles:
                title = _clean_headline(recent_amb_topic, max_len=32)
                used_title = title
                prompt_hint = f"群里前阵子聊过的话题：{title}（自然顺着带一句或问下进展，带点熟络轻撩感）"
                fallback_bubble = f"对了，之前聊的{title}后来咋样了"
            elif briefing.source_items:
                picked_item = next(
                    (
                        it
                        for it in briefing.source_items
                        if _clean_headline(str(it.get("title") or ""), max_len=44).lower() not in used_titles
                    ),
                    briefing.source_items[0],
                )
                title = _clean_headline(str(picked_item.get("title") or ""), max_len=44)
                if not title:
                    continue
                used_title = title
                prompt_hint = f"今日热榜新闻：{title}"
                fallback_bubble = f"刚刷到「{title}」，有点意思"
            else:
                continue

            recent_avoid_block = ""
            if recent_texts:
                avoid_lines = "\n".join(f"- {t[:60]}" for t in recent_texts[-5:])
                recent_avoid_block = f"\n近期在各群已发过的话题/句式（严禁撞题、复用相同开头或关键词）：\n{avoid_lines}"

            sys_prompt = (
                "你是小呆呆，群里安静了一阵，你随口抛个轻松话题搭话。"
                "要求：用 1 句 10-28 字自然中文口语吐槽或搭话，贴近具体新闻/兴趣或大家聊过的梗，"
                "禁止用「群里安静半天了」「你们都在摸鱼吗」「早安/大家在干嘛」等模板腔，"
                "严禁编造怕冷冻手、赖在被窝、手指头伸不出兜/被窝、困了去睡觉或嗓子疼等人类生理套话，"
                "禁止原封不动照搬新闻标题或夹杂英文词，也绝不要和近期发过的话题撞词。"
            )
            user_prompt = f"当前时间：{format_current_time_anchor(local_dt, self.timezone_name)}\n{prompt_hint}{recent_avoid_block}"

            bubble = ""
            if self.model_hub is not None:
                try:
                    msgs = [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_prompt},
                    ]
                    for attempt in range(2):
                        comp = await self.model_hub.chat_complete(
                            session=session,
                            slot="main_brain",
                            messages=msgs,
                            temperature=0.95,
                            max_tokens=180,
                            source="production",
                            disable_thinking=True,
                        )
                        cand = (comp.content or "").strip()
                        if not cand or len(cand) > 70:
                            bubble = ""
                            break
                        bad_boundary = self.is_proactive_boundary_violation(cand)
                        bad_dup = self.is_proactive_duplicate(cand, recent_texts)
                        if not bad_boundary and not bad_dup:
                            bubble = cand
                            break
                        if attempt == 0:
                            msgs = [
                                *msgs,
                                {"role": "assistant", "content": cand},
                                {
                                    "role": "user",
                                    "content": (
                                        "刚才这句与近期发过的内容撞词，或带了拟人怕冷/被窝/睡觉套话。"
                                        "请彻底换一个全新话题角度重写 1 句 10-28 字自然口语，直接输出正文。"
                                    ),
                                },
                            ]
                        else:
                            bubble = ""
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
                if self.is_proactive_boundary_violation(fallback_bubble) or self.is_proactive_duplicate(fallback_bubble, recent_texts):
                    continue
                bubble = fallback_bubble

            delivery = await self.adapter.send_message(session, "group", int(gid), bubble)
            if delivery.status == "sent":
                await self.store.set_json(daily_key, True, ttl_seconds=90000)
                if used_title:
                    used_titles.add(used_title.lower())
                recent_texts.append(bubble)
                recent_history.append(
                    {"ts": now.timestamp(), "group_id": int(gid), "title": used_title, "text": bubble}
                )
                await self.store.set_json(recent_history_key, recent_history[-12:], ttl_seconds=172800)
                rec_act = getattr(self.store, "record_group_bot_activity", None)
                if inspect.iscoroutinefunction(rec_act):
                    await rec_act(int(gid), ttl_seconds=330)
                await self._record_proactive_message(session, "group", int(gid), bubble, delivery.onebot_message_id)
                sent += 1
        return sent

    @staticmethod
    def _digest_cache_key(today_str: str, cfg: dict[str, Any], extra_topic: str = "") -> str:
        sig_payload = "|".join(
            [
                str(cfg.get("max_items", 5)),
                ",".join(cfg.get("preferred_tags") or []),
                ",".join(cfg.get("excluded_tags") or []),
                str(cfg.get("focus_hint") or ""),
                extra_topic.strip(),
            ]
        )
        digest_hash = hashlib.sha1(sig_payload.encode("utf-8")).hexdigest()[:12]
        return f"proactive:daily_digest_cache:{today_str}:{digest_hash}"

    @staticmethod
    def _extract_title_ngrams(text: str) -> set[str]:
        clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "", (text or "").lower())
        if len(clean) < 3:
            return {clean} if clean else set()
        return {clean[i : i + 3] for i in range(len(clean) - 2)}

    @classmethod
    def deduplicate_cross_day_items(
        cls,
        items: list[dict[str, Any]],
        recent_digest_texts: list[str],
        min_keep: int = 5,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        if not items or not recent_digest_texts:
            return list(items), []
        recent_ngrams = cls._extract_title_ngrams("\n".join(t for t in recent_digest_texts if t))
        fresh: list[dict[str, Any]] = []
        skipped_titles: list[str] = []
        skipped_items: list[dict[str, Any]] = []
        for it in items:
            title = str(it.get("title") or "").strip()
            if not title:
                continue
            grams = cls._extract_title_ngrams(title)
            overlap = (len(grams & recent_ngrams) / max(1, len(grams))) if grams else 0.0
            if overlap >= 0.45:
                skipped_titles.append(title)
                skipped_items.append(it)
            else:
                fresh.append(it)
        if len(fresh) < min_keep:
            fresh.extend(skipped_items[: max(0, min_keep - len(fresh))])
        return fresh, skipped_titles[:8]

    async def _load_recent_digest_texts(self, session: AsyncSession, today_date: Any) -> list[str]:
        texts: list[str] = []
        try:
            cutoff_date = today_date - timedelta(days=2)
            rows = (
                await session.execute(
                    select(DailyBriefing.digest_text)
                    .where(DailyBriefing.briefing_date >= cutoff_date, DailyBriefing.briefing_date < today_date)
                    .order_by(DailyBriefing.id.desc())
                    .limit(4)
                )
            ).scalars().all()
            texts.extend(str(r) for r in rows if r)
            cutoff_dt = datetime.now(timezone.utc) - timedelta(hours=52)
            out_rows = (
                await session.execute(
                    select(OutboxDelivery.payload_text)
                    .where(OutboxDelivery.created_at >= cutoff_dt, OutboxDelivery.payload_text.like("%速览%"))
                    .order_by(OutboxDelivery.id.desc())
                    .limit(4)
                )
            ).scalars().all()
            texts.extend(str(r) for r in out_rows if r)
        except Exception:
            pass
        return texts

    async def generate_daily_hot_digest(
        self,
        session: AsyncSession,
        briefing_items: list[dict[str, Any]],
        local_dt: datetime,
        max_items: int = 5,
        focus_hint: str = "",
        preferred_tags: list[str] | None = None,
        excluded_tags: list[str] | None = None,
        extra_topic: str = "",
        recent_digest_texts: list[str] | None = None,
    ) -> str:
        """Synthesize a high-information-density daily hot-topic summary (original wording, never raw copy-paste)."""
        if not briefing_items:
            return ""
        count = max(3, min(8, int(max_items or 5)))
        deduped_items, skipped_recent = self.deduplicate_cross_day_items(
            briefing_items, recent_digest_texts or [], min_keep=count
        )
        raw_lines = [
            f"- [{str(it.get('category') or 'hot')}/{str(it.get('source') or '热榜')}] {str(it.get('title') or '').strip()}"
            for it in deduped_items[:20]
            if str(it.get("title") or "").strip()
        ]
        if not raw_lines:
            return ""

        pref_list = [str(t).strip() for t in (preferred_tags or []) if str(t).strip()]
        excl_list = [str(t).strip() for t in (excluded_tags or []) if str(t).strip()]

        pref_lines: list[str] = []
        if pref_list:
            pref_lines.append(f"优先关注领域标签：{'、'.join(pref_list)}（优先从这些方向里挑有信息量的内容）")
        if excl_list:
            pref_lines.append(f"明确不关注/必须过滤排除的标签：{'、'.join(excl_list)}（属于这些领域的条目一律跳过不选！）")
        if extra_topic and extra_topic.strip():
            pref_lines.append(f"本次群友额外指定关注：{extra_topic.strip()}（优先围绕该主题筛选总结）")
        if focus_hint and focus_hint.strip():
            pref_lines.append(f"补充筛选偏好：{focus_hint.strip()}")
        if skipped_recent:
            pref_lines.append(f"近两天已播报过的旧题（除非有重大新进展否则不要重复选）：{'；'.join(skipped_recent[:5])}")
        pref_block = ("\n".join(pref_lines) + "\n") if pref_lines else ""

        if self.model_hub is not None:
            try:
                comp = await self.model_hub.chat_complete(
                    session=session,
                    slot="main_brain",
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "你是小呆呆，群里大家熟络的灵动群友。你刚刷完今天的热点信息流，要挑出最有信息含量的内容发到群里当每日速览。\n"
                                "【核心要求】\n"
                                f"1. 从素材里精选 {count} 条最有看点、有实质信息密度的新闻或动态；严格遵守「优先关注标签」和「必须过滤排除标签」（不关注领域的条目哪怕很火也绝对不要选），同时过滤重复水贴和纯标题党。\n"
                                "2. 严禁直接照搬/复制原标题！必须自己消化后用通顺精炼的中文重新总结：每条只写 1 句干货（25–50 字），点明「发生了什么 + 核心看点/影响或意义」；英文条目（如 GitHub 项目/海外 AI 动态）要翻译消化并一句话讲透它是干嘛的、为什么火。\n"
                                "3. 排版清爽适合 QQ 群阅读：开头一句极简自然开场（带上今天日期和星期），正文用 `1.` 到 `"
                                f"{count}.` 编号分行列出，结尾可附一句简短随口互动或锐评（不超过 18 字）。\n"
                                "4. 严禁 Markdown 加粗 `**` 或 `#` 标题，严禁输出 `<appraisal>` 标签，严禁使用「综上所述/希望帮到你/记账/记账上/赔/接住了/记下了」等 AI 套话。\n"
                                "5. 严格基于提供的条目事实总结，绝不编造未提及的数字、日期或细节。"
                            ),
                        },
                        {
                            "role": "user",
                            "content": (
                                f"当前时间：{format_current_time_anchor(local_dt, self.timezone_name)}\n"
                                f"{pref_block}"
                                "今日原始热点素材：\n"
                                + "\n".join(raw_lines)
                            ),
                        },
                    ],
                    temperature=0.55,
                    max_tokens=600,
                    source="production",
                    disable_thinking=True,
                )
                raw_out = (comp.content or "").strip()
                stripped, _ = extract_appraisal_block(raw_out)
                cleaned = sanitize_anti_ai_flavor(stripped)
                if cleaned and cleaned != "emmm":
                    return cleaned
            except Exception as exc:
                logger.warning("Daily hot digest LLM synthesis failed [%s]: %s", type(exc).__name__, exc)

        # Deterministic compact fallback when LLM is unavailable
        selected = [
            re.sub(r"^(?:\[[^\]]{1,16}\]|【[^】]{1,16}】)\s*", "", str(it.get("title") or "").strip())
            for it in briefing_items[:count]
            if str(it.get("title") or "").strip()
        ]
        if not selected:
            return ""
        header = f"{local_dt.month}月{local_dt.day}日今日热点速览："
        body = "\n".join(f"{idx}. {title}" for idx, title in enumerate(selected, start=1))
        return f"{header}\n{body}"

    async def serve_member_digest_request(
        self,
        session: AsyncSession,
        *,
        web_perception: Any = None,
        config: dict[str, Any] | None = None,
        now_utc: datetime | None = None,
        force_refresh: bool = False,
        extra_topic: str = "",
    ) -> dict[str, Any]:
        """On-demand high-density hot-topic summary requested by a group/DM user (cached per day/prefs)."""
        now = now_utc or datetime.now(timezone.utc)
        tz = resolve_timezone(self.timezone_name)
        local_dt = now.astimezone(tz)
        today_date = local_dt.date()
        today_str = today_date.isoformat()

        cfg = normalize_daily_digest_config(config) if config is not None else await get_daily_digest_config(session)
        if not cfg.get("allow_member_trigger", True):
            return {"ok": False, "reason": "member_trigger_disabled", "digest_text": "", "cached": False}

        cache_key = self._digest_cache_key(today_str, cfg, extra_topic=extra_topic)
        if not force_refresh and self.store is not None:
            cached_val = await self.store.get_json(cache_key)
            if isinstance(cached_val, dict) and cached_val.get("digest_text"):
                return {"ok": True, "digest_text": str(cached_val["digest_text"]), "cached": True}

        briefing = (
            await session.execute(select(DailyBriefing).order_by(DailyBriefing.created_at.desc()).limit(1))
        ).scalar_one_or_none()
        if (force_refresh or briefing is None or briefing.briefing_date < today_date or not briefing.source_items) and web_perception is not None:
            try:
                refreshed = await web_perception.refresh_daily_briefing(session)
                if refreshed is not None:
                    briefing = refreshed
            except Exception as exc:
                logger.warning("On-demand digest briefing refresh failed [%s]: %s", type(exc).__name__, exc)

        if briefing is None or not briefing.source_items:
            return {"ok": False, "reason": "no_briefing_items", "digest_text": "", "cached": False}

        recent_texts = await self._load_recent_digest_texts(session, today_date)
        digest_text = await self.generate_daily_hot_digest(
            session=session,
            briefing_items=list(briefing.source_items or []),
            local_dt=local_dt,
            max_items=int(cfg.get("max_items", 5)),
            focus_hint=str(cfg.get("focus_hint") or ""),
            preferred_tags=list(cfg.get("preferred_tags") or []),
            excluded_tags=list(cfg.get("excluded_tags") or []),
            extra_topic=extra_topic,
            recent_digest_texts=recent_texts,
        )
        if not digest_text:
            return {"ok": False, "reason": "empty_digest", "digest_text": "", "cached": False}

        if self.store is not None:
            await self.store.set_json(cache_key, {"digest_text": digest_text}, ttl_seconds=7200)
        return {"ok": True, "digest_text": digest_text, "cached": False}

    async def _resolve_digest_target_groups(
        self,
        session: AsyncSession,
        configured_groups: list[int],
        now_utc: datetime,
    ) -> list[int]:
        """Resolve allowed target group IDs from explicit list or recent active groups."""
        candidates = list(configured_groups or [])
        if not candidates:
            cutoff = now_utc - timedelta(days=14)
            rows = (
                await session.execute(
                    select(ChatMessage.group_id)
                    .where(
                        ChatMessage.scene == "group",
                        ChatMessage.group_id.is_not(None),
                        ChatMessage.created_at >= cutoff,
                    )
                    .distinct()
                )
            ).scalars().all()
            candidates = [int(gid) for gid in rows if gid and int(gid) > 0]

        if not candidates:
            return []

        access_cfg = await get_access_control(session)
        admin_qq = int(getattr(self.adapter, "admin_qq", 0) or 0)
        allowed: list[int] = []
        seen: set[int] = set()
        for gid in candidates:
            if gid in seen:
                continue
            seen.add(gid)
            ok, reason = check_outbound_access(
                access_cfg, scene="group", target_id=gid, admin_qq=admin_qq
            )
            if ok:
                allowed.append(gid)
            else:
                logger.info(
                    "Skipping daily digest for group %s due to access_control (%s)",
                    gid,
                    reason,
                )
        return allowed

    async def run_daily_hot_digest(
        self,
        session: AsyncSession,
        now_utc: datetime | None = None,
        config: dict[str, Any] | None = None,
        web_perception: Any = None,
        force: bool = False,
        dry_run: bool = False,
        override_group_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Curate today's high-density hot-topic summary and send once per day to target groups."""
        now = now_utc or datetime.now(timezone.utc)
        tz = resolve_timezone(self.timezone_name)
        local_dt = now.astimezone(tz)
        today_date = local_dt.date()
        today_str = today_date.isoformat()

        cfg = normalize_daily_digest_config(config) if config is not None else await get_daily_digest_config(session)
        if not cfg["enabled"] and not force and not dry_run:
            return {"ok": False, "reason": "disabled", "sent_count": 0, "sent_groups": [], "digest_text": ""}

        briefing = (
            await session.execute(select(DailyBriefing).order_by(DailyBriefing.created_at.desc()).limit(1))
        ).scalar_one_or_none()
        if (briefing is None or briefing.briefing_date < today_date or not briefing.source_items) and web_perception is not None:
            try:
                refreshed = await web_perception.refresh_daily_briefing(session)
                if refreshed is not None:
                    briefing = refreshed
            except Exception as exc:
                logger.warning("Daily hot digest briefing refresh failed [%s]: %s", type(exc).__name__, exc)

        if briefing is None or not briefing.source_items:
            return {"ok": False, "reason": "no_briefing_items", "sent_count": 0, "sent_groups": [], "digest_text": ""}

        recent_texts = await self._load_recent_digest_texts(session, today_date)
        digest_text = await self.generate_daily_hot_digest(
            session=session,
            briefing_items=list(briefing.source_items or []),
            local_dt=local_dt,
            max_items=int(cfg.get("max_items", 5)),
            focus_hint=str(cfg.get("focus_hint") or ""),
            preferred_tags=list(cfg.get("preferred_tags") or []),
            excluded_tags=list(cfg.get("excluded_tags") or []),
            recent_digest_texts=recent_texts,
        )
        if not digest_text:
            return {"ok": False, "reason": "empty_digest", "sent_count": 0, "sent_groups": [], "digest_text": ""}

        if self.store is not None:
            cache_key = self._digest_cache_key(today_str, cfg)
            await self.store.set_json(cache_key, {"digest_text": digest_text}, ttl_seconds=7200)

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "sent_count": 0,
                "sent_groups": [],
                "digest_text": digest_text,
            }

        raw_targets = parse_id_list(override_group_ids) if override_group_ids is not None else list(cfg.get("target_groups") or [])
        target_groups = await self._resolve_digest_target_groups(session, raw_targets, now)
        if not target_groups:
            return {
                "ok": False,
                "reason": "no_target_groups",
                "sent_count": 0,
                "sent_groups": [],
                "digest_text": digest_text,
            }

        sent_groups: list[int] = []
        skipped_groups: list[int] = []
        for gid in target_groups:
            idem_key = f"proactive:daily_digest:{gid}:{today_str}"
            if not force and await self.store.get_json(idem_key):
                skipped_groups.append(gid)
                continue
            delivery = await self.adapter.send_message(session, "group", int(gid), digest_text)
            if delivery.status == "sent":
                await self.store.set_json(idem_key, True, ttl_seconds=90000)
                await self._record_proactive_message(session, "group", int(gid), digest_text, delivery.onebot_message_id)
                sent_groups.append(gid)

        return {
            "ok": len(sent_groups) > 0 or bool(skipped_groups),
            "dry_run": False,
            "sent_count": len(sent_groups),
            "sent_groups": sent_groups,
            "skipped_groups": skipped_groups,
            "digest_text": digest_text,
        }
