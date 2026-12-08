"""Three-Layer Attribution Gatekeeper with Soft-Entry Downweight & Air Guardrail.

Key rules from Companion System v1.0 Spec:
1. Direct pass on @bot, accurate reply-to-bot, or direct alias call (even without @).
2. Layer 1 Hard Rules: Detect @other_user (without @bot) -> silent; recalled message -> blocked_recall.
3. Layer 2 Semantics: Distinguish direct call vs. third-person mention about bot -> downweighted soft-entry.
4. Layer 3 Active Thread Tracking (Redis): Avoid interrupting active peer-to-peer chat between two group members.
5. Soft-entry downweight: Third-person banter or high-relevance open topic can short-reply if score >= threshold and air-guardrail passes.
6. Zero random probability! Strictly deterministic + semantic scoring.
7. Silent messages are NEVER discarded: should_record_ambient=True feeds L2 Ambient Memory.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Awaitable, Callable

from app.core.proactive_service import detect_daily_digest_request
from app.core.redis_store import StateStore
from app.core.tts_service import detect_voice_intent
from app.models.schemas import GatekeeperDecision, MessageEnvelope

logger = logging.getLogger(__name__)

# Patterns indicating third-person discussion ABOUT the bot rather than calling the bot directly
THIRD_PERSON_CUES = (
    "刚才",
    "笑死",
    "这家伙",
    "它",
    "他",
    "她",
    "是不是",
    "居然",
    "竟然",
    "好像",
    "天天",
    "每次",
    "真笨",
    "好蠢",
    "太强了",
)

# High-engagement / banter cues for open-topic or third-person soft entry
BANTER_OR_HOOK_CUES = (
    "笑死",
    "哈哈",
    "离谱",
    "刚才在聊啥",
    "刚才聊啥",
    "怎么看",
    "有人吗",
    "救命",
    "草",
    "蚌埠",
    "离大谱",
    "?",
    "？",
)


SHORT_FILLER_TOKENS = frozenset(
    {
        "6", "66", "666", "6666", "草", "哈哈", "哈哈哈", "哈哈哈哈", "笑死",
        "我了", "我了我了", "哦", "哦哦", "嗯", "嗯嗯", "啊", "行", "好", "好的",
        "可以", "牛", "牛逼", "nb", "?", "？", "??", "？？", "...", "。。。",
        "彳亍", "寄", "润", "确实", "懂了", "乐", "典", "蚌", "麻了", "一般",
    }
)


def is_pure_face_only(text: str, media_meta: list[dict[str, Any]] | None) -> bool:
    """Return True when message has no text and only QQ built-in face emojis (no image/mface)."""
    if (text or "").strip():
        return False
    items = [m for m in (media_meta or []) if isinstance(m, dict)]
    if not items:
        return False
    return any(m.get("type") == "face" for m in items) and not any(m.get("type") in ("image", "mface") for m in items)


def is_short_filler(text: str, *, has_media: bool = False, has_link: bool = False) -> bool:
    """Detect low-information short group fillers that real humans usually ignore or react to with an emoji."""
    if has_media or has_link:
        return False
    clean = (text or "").strip()
    if not clean:
        return True
    lower = clean.lower()
    if lower in SHORT_FILLER_TOKENS:
        return True
    if any(ch in clean for ch in ("?", "？", "吗", "啥", "怎么", "为啥", "哪里", "多少", "谁")):
        return False
    # Repeated 1-2 char burst like "我了我了", "哈哈哈哈", "。。。"
    stripped = clean.strip(" ~!！.。、,，")
    if not stripped:
        return True
    if len(stripped) <= 1:
        return True
    if 3 <= len(stripped) <= 4 and len(set(stripped)) <= 2:
        return True
    return False


_CONTEXTLESS_SHORT_FRAGMENT_RE = re.compile(
    r"^(?:不到|不道|我不道|不知道|不晓得|没呀|没有|没啊|没呢|不是吧|对啊|是啊|行吧|算了|还好|还行|一般吧|"
    r"差不多|应该吧|可能吧|好像吧|那行|那好|就这样|先这样|没事|没啥|随便|都可以|无所谓|看情况|不好说|说不清|"
    r"难说|不至于|未必|不一定|我也|我不|也没|都没|还不)[啊呀吧呢嘛咯哦啦哈~～!！.。]*$"
)
_DIRECT_SECOND_PERSON_FOLLOWUP_RE = re.compile(
    r"(?:想你|爱你|喜欢你|怪你|哄你|陪你|找你|问你|给你|对你|跟你|信你|看你|等[着]?你|听你|"
    r"因为.{0,8}你|所以.{0,8}你|可是.{0,8}你|但是.{0,8}你|那你|就你|你不|你在|你是|你怎么|你咋|你呢|你说你|你刚才|你刚说)"
)


def is_contextless_short_fragment(
    text: str,
    *,
    has_media: bool = False,
    has_link: bool = False,
    has_quote: bool = False,
) -> bool:
    """Detect isolated ultra-short elliptical fragments (e.g. '不到啊') lacking context in a cold group."""
    if has_media or has_link or has_quote:
        return False
    clean = (text or "").strip()
    if not clean or len(clean) > 6:
        return False
    if any(ch in clean for ch in ("?", "？")):
        return False
    return bool(_CONTEXTLESS_SHORT_FRAGMENT_RE.match(clean))


def is_direct_second_person_followup(text: str) -> bool:
    """Detect direct second-person emotional or continuation replies (e.g. '因为我想你了') right after bot interaction."""
    clean = (text or "").strip()
    if not clean or "你" not in clean:
        return False
    if any(cue in clean for cue in GOODBYE_CUES):
        return False
    return bool(_DIRECT_SECOND_PERSON_FOLLOWUP_RE.search(clean))


GOODBYE_CUES = ("没事了", "好了", "退下", "拜拜", "先忙了", "不用了", "闭嘴", "行了")

LISTENING_HOLD_CUES = (
    "听我说完",
    "等我说完",
    "让我说完",
    "听我讲完",
    "等我讲完",
    "让我讲完",
    "别插嘴",
    "别打断",
    "先别插话",
)
LISTENING_HOLD_RELEASE_CUES = ("说完了", "讲完了", "你说呢", "怎么看", "对吧", "懂了吧", "明白了吧", "?", "？")
FRAGMENT_CONTINUATION_PREFIXES = (
    "但是",
    "然后",
    "而且",
    "并且",
    "还有",
    "另外",
    "也就是说",
    "意思是",
    "接着",
    "不过",
    "关键是",
    "重点是",
)


def is_listening_hold_request(text: str) -> bool:
    clean = (text or "").strip()
    return bool(clean) and any(cue in clean for cue in LISTENING_HOLD_CUES)


def is_unfinished_fragment(text: str) -> bool:
    """Detect mid-thought multi-message fragments ('但是...', '然后...') that should not be interrupted."""
    clean = (text or "").strip()
    if not clean or len(clean) > 22:
        return False
    if any(ch in clean for ch in ("?", "？", "吗", "呢")):
        return False
    return any(clean.startswith(prefix) for prefix in FRAGMENT_CONTINUATION_PREFIXES)


from app.core.prompt_builder import classify_intent_mode

class GatekeeperService:
    def __init__(
        self,
        store: StateStore,
        soft_entry_threshold: float = 0.70,
        max_consecutive_turns: int = 4,
        attention_hot_seconds: float = 60.0,
        attention_decay_seconds: float = 240.0,
        max_attention_turns: int | None = None,
        group_topic_warmth_seconds: float = 300.0,
        group_topic_warmth_floor: float = 0.60,
    ) -> None:
        self.store = store
        self.soft_entry_threshold = soft_entry_threshold
        self.max_consecutive_turns = max_consecutive_turns
        self.attention_hot_seconds = attention_hot_seconds
        self.attention_decay_seconds = attention_decay_seconds
        self.max_attention_turns = max_attention_turns if max_attention_turns is not None else max(max_consecutive_turns * 2, 8)
        self.group_topic_warmth_seconds = group_topic_warmth_seconds
        self.group_topic_warmth_floor = group_topic_warmth_floor

    async def evaluate(
        self,
        envelope: MessageEnvelope,
        bot_name: str,
        aliases: list[str],
        replied_to_bot: bool = False,
        budget_fuse_active: bool = False,
        admin_qq: int = 0,
        llm_scorer: Callable[[MessageEnvelope, str], Awaitable[dict[str, Any] | None]] | None = None,
        soft_entry_threshold: float | None = None,
        extra_soft_threshold_delta: float = 0.0,
    ) -> GatekeeperDecision:
        decision = await self._evaluate_core(
            envelope=envelope,
            bot_name=bot_name,
            aliases=aliases,
            replied_to_bot=replied_to_bot,
            budget_fuse_active=budget_fuse_active,
            admin_qq=admin_qq,
            llm_scorer=llm_scorer,
            soft_entry_threshold=soft_entry_threshold,
            extra_soft_threshold_delta=extra_soft_threshold_delta,
        )
        if decision.action in ("direct_pass", "soft_entry"):
            has_media = any(
                isinstance(m, dict) and m.get("type") in ("image", "mface")
                for m in (envelope.media_meta or [])
            )
            has_quote = bool(
                (getattr(envelope, "expanded_reply_text", None) or "").strip()
                or (getattr(envelope, "quoted_text", None) or "").strip()
                or getattr(envelope, "reply_to_msg_id", None)
                or getattr(envelope, "quoted_sender_qq", None)
            )
            other_mentioned = [q for q in (envelope.mentioned_qqs or []) if q != envelope.self_qq]
            llm_mode = decision.intent_mode if decision.intent_mode != "casual_chat" else None
            mode, needs_prof = classify_intent_mode(
                envelope.raw_text or "",
                has_media=has_media,
                has_quote=has_quote,
                mentioned_other_qqs=other_mentioned,
                llm_intent_mode=llm_mode,
            )
            decision.intent_mode = mode  # type: ignore[assignment]
            decision.needs_profile = needs_prof
        return decision

    async def _evaluate_core(
        self,
        envelope: MessageEnvelope,
        bot_name: str,
        aliases: list[str],
        replied_to_bot: bool = False,
        budget_fuse_active: bool = False,
        admin_qq: int = 0,
        llm_scorer: Callable[[MessageEnvelope, str], Awaitable[dict[str, Any] | None]] | None = None,
        soft_entry_threshold: float | None = None,
        extra_soft_threshold_delta: float = 0.0,
    ) -> GatekeeperDecision:
        # 0. Instant recall interception
        if await self.store.is_recalled(envelope.message_id):
            return GatekeeperDecision(
                action="blocked_recall",
                target="group_open",
                score=0.0,
                reason="Message was recalled before processing",
                should_record_ambient=False,
            )

        # Private DM always passes (unless budget fuse blocks non-admin? Spec: budget fuse keeps admin + explicit @)
        if envelope.scene == "private":
            if budget_fuse_active and admin_qq and envelope.sender_qq != admin_qq:
                return GatekeeperDecision(
                    action="silent",
                    target="bot",
                    score=0.2,
                    reason="Daily budget circuit breaker active (non-admin DM paused)",
                    should_record_ambient=True,
                )
            return GatekeeperDecision(
                action="direct_pass",
                target="bot",
                score=1.0,
                reason="Private DM direct conversation",
                should_record_ambient=False,
                suggested_max_chars=220,
            )

        group_id = envelope.group_id or 0
        text = (envelope.raw_text or "").strip()
        all_names = [n.strip() for n in [bot_name, *aliases] if n and n.strip()]
        has_media_image = any(
            isinstance(m, dict) and m.get("type") in ("image", "mface")
            for m in (envelope.media_meta or [])
        )
        has_topic_hook = bool(
            has_media_image
            or (envelope.reply_to_msg_id and not replied_to_bot)
            or any(c in text for c in ("?", "？", "吗", "啥", "哪个", "谁", "怎么"))
        )

        # --- Layer 1: Hard Rules (@, Reply, Peer Tracking, Colliding Alias Exclusion) ---
        bot_mentioned = envelope.self_qq > 0 and envelope.self_qq in envelope.mentioned_qqs
        other_mentioned = [q for q in envelope.mentioned_qqs if q != envelope.self_qq]
        replying_to_other = bool(envelope.reply_to_msg_id and not replied_to_bot)
        raw_matched_alias = self._match_alias(text, all_names)
        # Never let a colliding short alias (e.g. group member nicknamed "呆呆" != bot_name) wake bot up
        # when explicitly @ing or replying to another member; calling full bot_name still allows asking bot about @other.
        alias_blocked_by_other = bool(
            ((other_mentioned and not bot_mentioned) or replying_to_other)
            and raw_matched_alias
            and raw_matched_alias != bot_name.strip()
        )
        matched_alias = None if alias_blocked_by_other else raw_matched_alias
        is_direct_alias = bool(matched_alias and self._is_direct_call(text, matched_alias))

        voice_intent = detect_voice_intent(text, has_reply_quote=bool(envelope.expanded_reply_text))
        is_explicit_voice_cmd = voice_intent in ("answer_voice", "read_quote")

        # When quoting another member in QQ, OneBot auto-injects @quoted_sender; if the user is giving
        # an explicit voice command while the bot was recently active in this group, let it reach the bot.
        if (
            is_explicit_voice_cmd
            and replying_to_other
            and not bot_mentioned
            and not replied_to_bot
            and (
                not other_mentioned
                or (envelope.quoted_sender_qq and set(other_mentioned) <= {envelope.quoted_sender_qq})
            )
        ):
            att_age = await self.store.get_user_attention_age_seconds(group_id, envelope.sender_qq)
            grp_age = await self.store.get_group_bot_activity_age_seconds(group_id)
            if (att_age is not None and att_age <= self.attention_decay_seconds) or (
                grp_age is not None and grp_age <= self.group_topic_warmth_seconds
            ):
                await self.store.record_user_attention(group_id, envelope.sender_qq, int(self.attention_decay_seconds) + 20)
                await self.store.record_group_bot_activity(group_id, ttl_seconds=max(180, int(self.group_topic_warmth_seconds) + 30))
                await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=False)
                await self.store.record_bot_turn(group_id, reset=True)
                return GatekeeperDecision(
                    action="direct_pass",
                    target="bot",
                    score=0.95,
                    reason="Explicit voice instruction on quoted message during active bot conversation",
                    should_record_ambient=True,
                    suggested_max_chars=180,
                )

        # Record peer-to-peer interaction & Adjacency Pair A->B when user explicitly @s or replies to another group member
        if other_mentioned and not bot_mentioned and not replied_to_bot and not is_direct_alias:
            in_active_bot_chat = False
            if (
                llm_scorer is not None
                and not any(cue in text for cue in GOODBYE_CUES)
                and not replying_to_other
            ):
                att_age = await self.store.get_user_attention_age_seconds(group_id, envelope.sender_qq)
                in_active_bot_chat = att_age is not None and att_age <= self.attention_decay_seconds
            if not in_active_bot_chat:
                await self.store.clear_user_attention(group_id, envelope.sender_qq)
                for peer_qq in other_mentioned:
                    await self.store.record_peer_interaction(group_id, envelope.sender_qq, peer_qq)
                    await self.store.set_pending_pair(group_id, envelope.sender_qq, peer_qq, ttl_seconds=90)
                await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=True)
                return GatekeeperDecision(
                    action="silent",
                    target="other_user",
                    score=0.05,
                    reason="Hard rule: message explicitly @mentions another member, not bot",
                    should_record_ambient=True,
                )

        if replying_to_other and envelope.quoted_sender_qq and envelope.quoted_sender_qq != envelope.sender_qq:
            await self.store.set_pending_pair(group_id, envelope.sender_qq, envelope.quoted_sender_qq, ttl_seconds=90)

        # Explicit @bot or accurate reply-to-bot -> High-priority direct pass
        if bot_mentioned or replied_to_bot:
            if is_listening_hold_request(text):
                await self.store.set_listening_hold(group_id, envelope.sender_qq, ttl_seconds=35)
            else:
                await self.store.clear_listening_hold(group_id)
            await self.store.record_user_attention(group_id, envelope.sender_qq, int(self.attention_decay_seconds) + 20)
            await self.store.record_group_bot_activity(group_id, ttl_seconds=max(180, int(self.group_topic_warmth_seconds) + 30))
            await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=False)
            await self.store.record_bot_turn(group_id, reset=True)
            return GatekeeperDecision(
                action="direct_pass",
                target="bot",
                score=1.0,
                reason="Explicit @mention or reply to bot",
                should_record_ambient=True,
                suggested_max_chars=180,
            )

        # Budget 100% fuse: only allow admin or explicit @ (already handled above)
        if budget_fuse_active:
            if admin_qq and envelope.sender_qq == admin_qq:
                return GatekeeperDecision(
                    action="direct_pass",
                    target="bot",
                    score=0.95,
                    reason="Budget fuse active: admin override allowed",
                    should_record_ambient=True,
                )
            await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=has_topic_hook)
            return GatekeeperDecision(
                action="silent",
                target="group_open",
                score=0.0,
                reason="Daily budget circuit breaker active: proactive group entry paused",
                should_record_ambient=True,
            )

        # On-demand daily hot-topic digest command/request in group (works even without @bot)
        if not other_mentioned and not replying_to_other:
            is_digest_req, _, _ = detect_daily_digest_request(text, addressed_to_bot=is_direct_alias)
            if is_digest_req:
                await self.store.record_user_attention(group_id, envelope.sender_qq, int(self.attention_decay_seconds) + 20)
                await self.store.record_group_bot_activity(group_id, ttl_seconds=max(180, int(self.group_topic_warmth_seconds) + 30))
                await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=False)
                await self.store.record_bot_turn(group_id, reset=True)
                return GatekeeperDecision(
                    action="direct_pass",
                    target="bot",
                    score=1.0,
                    reason="On-demand daily hot-topic digest request",
                    should_record_ambient=True,
                    suggested_max_chars=500,
                )

        # --- Layer 2: Direct Alias Call vs. Third-Person Mention ---
        if matched_alias:
            if is_direct_alias:
                await self.store.record_user_attention(group_id, envelope.sender_qq, int(self.attention_decay_seconds) + 20)
                await self.store.record_group_bot_activity(group_id, ttl_seconds=max(180, int(self.group_topic_warmth_seconds) + 30))
                await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=False)
                await self.store.record_bot_turn(group_id, reset=True)
                return GatekeeperDecision(
                    action="direct_pass",
                    target="bot",
                    score=0.95,
                    reason=f"Direct alias call without @: '{matched_alias}'",
                    should_record_ambient=True,
                    suggested_max_chars=160,
                )
            # Third-person mention about bot -> downweighted soft-entry candidate
            await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=has_topic_hook)
            return await self._evaluate_soft_entry(
                envelope=envelope,
                target="third_person_about_bot",
                base_score=0.72,
                llm_scorer=llm_scorer,
                default_threshold=soft_entry_threshold,
                extra_threshold_delta=extra_soft_threshold_delta,
            )

        # --- Layer 3: Active Peer-to-Peer Thread Guard, Adjacency Pair Yield & Air Guardrail ---
        if is_explicit_voice_cmd and not other_mentioned:
            att_age = await self.store.get_user_attention_age_seconds(group_id, envelope.sender_qq)
            grp_age = await self.store.get_group_bot_activity_age_seconds(group_id)
            if (att_age is not None and att_age <= self.attention_decay_seconds) or (
                grp_age is not None and grp_age <= self.group_topic_warmth_seconds
            ):
                await self.store.record_user_attention(group_id, envelope.sender_qq, int(self.attention_decay_seconds) + 20)
                await self.store.record_group_bot_activity(group_id, ttl_seconds=max(180, int(self.group_topic_warmth_seconds) + 30))
                await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=False)
                await self.store.record_bot_turn(group_id, reset=True)
                return GatekeeperDecision(
                    action="direct_pass",
                    target="bot",
                    score=0.95,
                    reason="Explicit voice instruction during active bot conversation",
                    should_record_ambient=True,
                    suggested_max_chars=180,
                )

        was_expected_respondent = await self.store.resolve_pending_pairs_for(group_id, envelope.sender_qq)
        active_pairs = await self.store.get_active_pending_pairs(group_id)
        if was_expected_respondent or any(int(p.get("from_qq", 0)) != envelope.sender_qq for p in active_pairs):
            await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=True)
            return GatekeeperDecision(
                action="silent",
                target="other_user",
                score=0.08,
                reason="Adjacency pair pending (A→B): yielding floor",
                should_record_ambient=True,
            )

        active_peer = await self.store.get_active_peer(group_id, envelope.sender_qq)
        if active_peer and active_peer != envelope.self_qq:
            await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=True)
            return GatekeeperDecision(
                action="silent",
                target="other_user",
                score=0.12,
                reason=f"Active peer-to-peer thread detected with QQ {active_peer}; staying silent",
                should_record_ambient=True,
            )

        # Active listening hold: when someone just asked "听我说完/别插嘴", stay quiet until they wrap up or ask
        hold_state = await self.store.get_listening_hold(group_id)
        if is_listening_hold_request(text):
            await self.store.set_listening_hold(group_id, envelope.sender_qq, ttl_seconds=35)
            await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=False)
            return GatekeeperDecision(
                action="silent",
                target="bot",
                score=0.2,
                reason="Listening hold activated: speaker asked to finish talking",
                should_record_ambient=True,
            )
        if hold_state and int(hold_state.get("speaker_qq", 0)) == envelope.sender_qq:
            if any(cue in text for cue in LISTENING_HOLD_RELEASE_CUES):
                await self.store.clear_listening_hold(group_id)
            else:
                await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=False)
                return GatekeeperDecision(
                    action="silent",
                    target="bot",
                    score=0.22,
                    reason="Listening hold active: letting speaker finish without interrupting",
                    should_record_ambient=True,
                )

        # Time-Decaying Per-User Attention Window (0-60s hot -> 60-240s linear decay)
        # Check whether a third party interrupted after this user's last bot interaction
        last_human = await self.store.get_last_group_human_message(group_id)
        attention_age = await self.store.get_user_attention_age_seconds(group_id, envelope.sender_qq)
        attention_meta = await self.store.get_user_attention_meta(group_id, envelope.sender_qq)
        await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=has_topic_hook)

        if attention_age is not None and attention_age <= self.attention_decay_seconds:
            # Explicit goodbye or replying to someone else clears attention immediately
            if any(cue in text for cue in GOODBYE_CUES) or (envelope.reply_to_msg_id and not replied_to_bot):
                await self.store.clear_user_attention(group_id, envelope.sender_qq)
            else:
                base_thr = self.soft_entry_threshold if soft_entry_threshold is None else soft_entry_threshold
                eff_threshold = self.compute_attention_threshold(attention_age, soft_entry_threshold=soft_entry_threshold)
                base = 0.72 if attention_age <= self.attention_hot_seconds else 0.50
                has_link = ("http://" in text) or ("https://" in text)
                if is_pure_face_only(text, envelope.media_meta):
                    return GatekeeperDecision(
                        action="silent",
                        target="group_open",
                        score=0.18,
                        reason="Pure QQ face emoji without text or mention; staying silent",
                        should_record_ambient=True,
                    )
                if is_short_filler(text, has_media=has_media_image, has_link=has_link):
                    # Real group members don't write full replies to "我了" / "666" even right after chatting
                    eff_threshold = max(base_thr, 0.86)
                    base = 0.25
                interrupted_by_other = bool(
                    last_human
                    and int(last_human.get("qq", 0)) != envelope.sender_qq
                    and attention_meta is not None
                    and (
                        int(last_human.get("seq", 0)) > int(attention_meta.get("seq", 0))
                        or float(last_human.get("ts", 0.0)) > float(attention_meta.get("ts", 0.0))
                    )
                )
                direct_2p_followup = (
                    not interrupted_by_other
                    and not is_short_filler(text, has_media=has_media_image, has_link=has_link)
                    and is_direct_second_person_followup(text)
                )
                if interrupted_by_other:
                    if last_human.get("has_hook"):
                        # Third party asked a question, sent an image, or replied to someone -> revoke hot discount
                        eff_threshold = base_thr
                        base = 0.35
                    else:
                        eff_threshold = min(base_thr, round(eff_threshold + 0.25, 3))
                        base = 0.45
                elif direct_2p_followup:
                    # Recent same-speaker direct second-person emotional/continuation line (e.g. "因为我想你了")
                    eff_threshold = min(eff_threshold, max(0.35, round(eff_threshold - 0.12, 3)), 0.44)
                    base = max(base, 0.68)

                decision = await self._evaluate_soft_entry(
                    envelope=envelope,
                    target="bot" if ((attention_age <= self.attention_hot_seconds or direct_2p_followup) and not interrupted_by_other) else "group_open",
                    base_score=base,
                    llm_scorer=llm_scorer,
                    threshold_override=eff_threshold,
                    default_threshold=soft_entry_threshold,
                    attention_age_seconds=attention_age,
                    in_attention_window=True,
                    interrupted_by_other=interrupted_by_other,
                    extra_threshold_delta=extra_soft_threshold_delta,
                )
                if decision.action in ("direct_pass", "soft_entry"):
                    await self.store.record_user_attention(group_id, envelope.sender_qq, int(self.attention_decay_seconds) + 20)
                return decision

        # Group-level topic warmth window: when bot recently spoke in group, let other members riff on the topic
        group_warmth_age: float | None = None
        warmth_threshold: float | None = None
        if not (envelope.reply_to_msg_id and not replied_to_bot):
            raw_group_age = await self.store.get_group_bot_activity_age_seconds(group_id)
            if raw_group_age is not None and raw_group_age <= self.group_topic_warmth_seconds:
                group_warmth_age = raw_group_age
                warmth_threshold = self.compute_group_warmth_threshold(raw_group_age, soft_entry_threshold=soft_entry_threshold)

        if is_pure_face_only(text, envelope.media_meta):
            return GatekeeperDecision(
                action="silent",
                target="group_open",
                score=0.15,
                reason="Pure QQ face emoji without text or mention; staying silent",
                should_record_ambient=True,
            )

        open_base_score = 0.35
        open_thr = warmth_threshold
        open_target = "group_open"
        has_link = ("http://" in text) or ("https://" in text)
        has_quote_flag = bool(envelope.reply_to_msg_id or envelope.expanded_reply_text)
        last_human_is_other = bool(last_human and int(last_human.get("qq", 0)) != envelope.sender_qq)
        if is_short_filler(text, has_media=has_media_image, has_link=has_link):
            base_thr_val = self.soft_entry_threshold if soft_entry_threshold is None else soft_entry_threshold
            open_thr = max(base_thr_val, 0.86)
            open_base_score = 0.20
        elif group_warmth_age is None and is_contextless_short_fragment(
            text, has_media=has_media_image, has_link=has_link, has_quote=has_quote_flag
        ):
            base_thr_val = self.soft_entry_threshold if soft_entry_threshold is None else soft_entry_threshold
            open_thr = max(base_thr_val, 0.85)
            open_base_score = 0.22
        elif (
            group_warmth_age is not None
            and warmth_threshold is not None
            and not last_human_is_other
            and is_direct_second_person_followup(text)
        ):
            open_thr = min(0.45, max(0.40, round(warmth_threshold - 0.18, 3)))
            open_base_score = 0.62
            open_target = "bot"

        # Open group message -> evaluate soft-entry with strict air-guardrail
        return await self._evaluate_soft_entry(
            envelope=envelope,
            target=open_target,
            base_score=open_base_score,
            llm_scorer=llm_scorer,
            threshold_override=open_thr,
            default_threshold=soft_entry_threshold,
            group_warmth_age_seconds=group_warmth_age,
            extra_threshold_delta=extra_soft_threshold_delta,
        )

    def compute_attention_threshold(
        self,
        age_seconds: float,
        soft_entry_threshold: float | None = None,
    ) -> float:
        """0..60s -> 0.35 (hot); 60..240s -> linear decay from 0.35 back to soft_entry_threshold (0.78)."""
        base_thr = self.soft_entry_threshold if soft_entry_threshold is None else soft_entry_threshold
        hot_floor = 0.35
        if age_seconds <= self.attention_hot_seconds:
            return hot_floor
        if age_seconds >= self.attention_decay_seconds:
            return base_thr
        span = max(1.0, self.attention_decay_seconds - self.attention_hot_seconds)
        progress = (age_seconds - self.attention_hot_seconds) / span
        return round(hot_floor + progress * (base_thr - hot_floor), 3)

    def compute_group_warmth_threshold(
        self,
        age_seconds: float,
        soft_entry_threshold: float | None = None,
    ) -> float:
        """0..group_topic_warmth_seconds -> linear decay from warmth_floor (0.65) back to soft_entry_threshold (0.78)."""
        base_thr = self.soft_entry_threshold if soft_entry_threshold is None else soft_entry_threshold
        if age_seconds <= 0.0:
            return self.group_topic_warmth_floor
        if age_seconds >= self.group_topic_warmth_seconds:
            return base_thr
        span = max(1.0, self.group_topic_warmth_seconds)
        progress = age_seconds / span
        return round(self.group_topic_warmth_floor + progress * (base_thr - self.group_topic_warmth_floor), 3)

    async def _evaluate_soft_entry(
        self,
        envelope: MessageEnvelope,
        target: str,
        base_score: float,
        llm_scorer: Callable[[MessageEnvelope, str], Awaitable[dict[str, Any] | None]] | None = None,
        threshold_override: float | None = None,
        default_threshold: float | None = None,
        attention_age_seconds: float | None = None,
        in_attention_window: bool = False,
        group_warmth_age_seconds: float | None = None,
        interrupted_by_other: bool = False,
        extra_threshold_delta: float = 0.0,
    ) -> GatekeeperDecision:
        group_id = envelope.group_id or 0
        consecutive_turns = await self.store.get_consecutive_bot_turns(group_id)
        turn_cap = self.max_attention_turns if in_attention_window else self.max_consecutive_turns
        if consecutive_turns >= turn_cap:
            return GatekeeperDecision(
                action="silent",
                target=target,  # type: ignore[arg-type]
                score=0.1,
                reason=f"Air guardrail: reached max {'attention ' if in_attention_window else ''}consecutive turns ({turn_cap})",
                should_record_ambient=True,
            )

        score = base_score
        text = (envelope.raw_text or "").strip()

        # Heuristic semantic boost for banter / direct group question / teasing
        cue_hits = sum(1 for cue in BANTER_OR_HOOK_CUES if cue in text)
        if cue_hits:
            score = min(0.92, score + 0.12 * min(cue_hits, 2))

        # Optional lightweight Gatekeeper LLM scoring (structured JSON)
        reason = "Heuristic soft-entry evaluation"
        llm_intent_mode: str | None = None
        if llm_scorer is not None:
            try:
                llm_result = await llm_scorer(envelope, target)
                if llm_result and "score" in llm_result:
                    score = max(0.0, min(1.0, float(llm_result["score"])))
                    reason = str(llm_result.get("reason", "Gatekeeper LLM decision"))
                    raw_im = str(llm_result.get("intent_mode") or "").strip()
                    if raw_im in ("casual_chat", "comment_content", "roast_person", "serious_advice"):
                        llm_intent_mode = raw_im
                    if llm_result.get("target") == "other_user":
                        if in_attention_window:
                            await self.store.clear_user_attention(group_id, envelope.sender_qq)
                        for peer_qq in envelope.mentioned_qqs:
                            if peer_qq != envelope.self_qq:
                                await self.store.record_peer_interaction(group_id, envelope.sender_qq, peer_qq)
                        return GatekeeperDecision(
                            action="silent",
                            target="other_user",
                            score=score,
                            reason=reason,
                            should_record_ambient=True,
                        )
                    if llm_result.get("target") == "bot" and target == "third_person_about_bot" and score >= 0.5:
                        await self.store.record_user_attention(group_id, envelope.sender_qq, int(self.attention_decay_seconds) + 20)
                        await self.store.record_group_bot_activity(group_id, ttl_seconds=max(180, int(self.group_topic_warmth_seconds) + 30))
                        await self.store.record_group_human_message(group_id, envelope.sender_qq, has_hook=False)
                        await self.store.record_bot_turn(group_id, reset=True)
                        return GatekeeperDecision(
                            action="direct_pass",
                            target="bot",
                            score=round(max(score, 0.85), 3),
                            reason=f"Direct alias call confirmed by Gatekeeper: {reason}",
                            should_record_ambient=True,
                            suggested_max_chars=160,
                            intent_mode=(llm_intent_mode or "casual_chat"),  # type: ignore[arg-type]
                            needs_profile=(llm_intent_mode == "roast_person"),
                        )
            except Exception as exc:
                logger.warning("Gatekeeper LLM scorer failed, using heuristic fallback [%s]: %s", type(exc).__name__, exc)

        base_thr = default_threshold if default_threshold is not None else self.soft_entry_threshold
        eff_thr = threshold_override if threshold_override is not None else base_thr
        if extra_threshold_delta:
            eff_thr = max(0.35, min(0.94, round(eff_thr + float(extra_threshold_delta), 3)))
        tighten_start = max(2, self.max_consecutive_turns - 1)
        if in_attention_window and consecutive_turns >= tighten_start:
            # Progressive tightening instead of hard cutoff: filters weak filler while keeping clear follow-ups alive
            extra_turns = consecutive_turns - tighten_start + 1
            eff_thr = min(0.84, round(eff_thr + 0.04 * extra_turns, 3))
        if (in_attention_window or group_warmth_age_seconds is not None) and is_unfinished_fragment(text):
            eff_thr = min(0.88, round(eff_thr + 0.14, 3))

        tags: list[str] = []
        if attention_age_seconds is not None:
            tags.append(f"attention={int(attention_age_seconds)}s")
        if interrupted_by_other:
            tags.append("interrupted")
        if group_warmth_age_seconds is not None:
            tags.append(f"warmth={int(group_warmth_age_seconds)}s")
        if in_attention_window and consecutive_turns >= self.max_consecutive_turns:
            tags.append(f"turn={consecutive_turns}")
        tag_suffix = f", {', '.join(tags)}" if tags else ""

        if score >= eff_thr:
            await self.store.record_bot_turn(group_id, reset=False)
            await self.store.record_group_bot_activity(group_id, ttl_seconds=max(180, int(self.group_topic_warmth_seconds) + 30))
            return GatekeeperDecision(
                action="soft_entry",
                target=target,  # type: ignore[arg-type]
                score=round(score, 3),
                reason=f"Soft-entry passed ({score:.2f} >= {eff_thr:.2f}{tag_suffix}): {reason}",
                should_record_ambient=True,
                suggested_max_chars=60,  # Soft-entry stays brief & punchy
                intent_mode=(llm_intent_mode or "casual_chat"),  # type: ignore[arg-type]
                needs_profile=(llm_intent_mode == "roast_person"),
            )

        return GatekeeperDecision(
            action="silent",
            target=target,  # type: ignore[arg-type]
            score=round(score, 3),
            reason=f"Downweighted silent ({score:.2f} < {eff_thr:.2f}{tag_suffix}); recorded to ambient memory",
            should_record_ambient=True,
        )

    @staticmethod
    def _match_alias(text: str, names: list[str]) -> str | None:
        lower = text.lower()
        for name in sorted(names, key=len, reverse=True):
            if name.lower() in lower:
                return name
        return None

    @staticmethod
    def _is_direct_call(text: str, alias: str) -> bool:
        """Distinguish direct addressing ('小呆呆，帮我看下') from 3rd-person gossip ('小呆呆刚才笑死我了')."""
        stripped = text.strip()
        if stripped == alias:
            return True
        has_second_person = "你" in stripped
        has_third_person_cue = any(cue in stripped for cue in THIRD_PERSON_CUES) and not has_second_person
        escaped = re.escape(alias)
        # Direct vocative at start with punctuation (e.g. '小呆呆，他怎么称呼' / '小呆呆: 刚才那个')
        if re.match(rf"^{escaped}\s*[,，、!！?？~～:：]", stripped):
            return True
        if re.match(rf"^{escaped}\s+", stripped):
            return not has_third_person_cue
        if re.match(rf"^[@＠]?(?:喂|诶|哎|哈喽|hello|hi)?[!！?？~～:：、\s,，]*{escaped}", stripped, re.IGNORECASE):
            return not has_third_person_cue
        # Ends with calling the bot ("...对吧小呆呆", "...在吗小呆呆")
        if re.search(rf"{escaped}[\s?？!！~～]*$", stripped) and not has_third_person_cue:
            return True
        return False
