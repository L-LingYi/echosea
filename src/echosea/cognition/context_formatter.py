"""Structured context formatting for subconscious and speaker brain channels."""

import re
from datetime import datetime

from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import (
    DynamicMeme,
    EpisodicMemory,
    IdentityProfile,
    ScheduledCommitment,
    UtteranceFeedback,
    WorldContextItem,
    normalize_portrait,
)
from echosea.domain.state import ChannelState, GlobalState


_WEEKDAYS_ZH = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def format_time_anchor(now: datetime) -> str:
    """Render clear, weekday+period+timezone-aware time anchor for LLM temporal reasoning."""
    weekday = _WEEKDAYS_ZH[now.weekday()]
    h = now.hour
    if h < 5:
        period = "深夜"
    elif h < 8:
        period = "清晨"
    elif h < 11:
        period = "上午"
    elif h < 13:
        period = "中午"
    elif h < 17:
        period = "下午"
    elif h < 19:
        period = "傍晚"
    elif h < 22:
        period = "晚上"
    else:
        period = "深夜前"
    offset = now.utcoffset()
    if offset is not None:
        total_min = int(offset.total_seconds() // 60)
        sign = "+" if total_min >= 0 else "-"
        hh, mm = divmod(abs(total_min), 60)
        tz_str = f"{sign}{hh:02d}:{mm:02d}"
    else:
        tz_str = "+08:00"
    return f"{now.strftime('%Y-%m-%d')} {weekday} {now.strftime('%H:%M')} ({period}) | 时区:{tz_str}"


_TOKEN_SPLIT_RE = re.compile(r'[\s,，。、；;：:！？!?()（）【】\[\]「」"·/\\\-_|]+')


_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_ASCII_RUN_RE = re.compile(r"[a-z0-9_]{2,}")
_CJK_STOP_CHARS = set(
    "的了是在我你他她它们这那就有不也都还要会可以没很太说吧呀嘛呢啊吗嘛被把给和与跟对从到让叫个一二三只总常最又才就挺真太超"
)


def _extract_match_tokens(text: str) -> list[str]:
    """Extract meaningful >=2-char ASCII words and non-stopword CJK bigrams for Chinese/English matching."""
    raw = str(text or "").strip().lower()
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        if len(tok) >= 2 and tok not in seen:
            seen.add(tok)
            tokens.append(tok)

    for w in _ASCII_RUN_RE.findall(raw):
        _add(w)
    for run in _CJK_RUN_RE.findall(raw):
        if len(run) <= 4 and not all(ch in _CJK_STOP_CHARS for ch in run):
            _add(run)
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if bg[0] in _CJK_STOP_CHARS or bg[1] in _CJK_STOP_CHARS:
                continue
            _add(bg)
    return tokens


def format_level1_portrait(
    profile: IdentityProfile | None, *, now: datetime | None = None
) -> str:
    """Render compact Level-1 resident portrait (tags + active recent_focus + brief impression)."""
    if profile is None:
        return ""
    portrait = normalize_portrait(profile.portrait_json, now=now)
    parts: list[str] = []
    tags = [str(t).strip() for t in (portrait.get("tags") or []) if str(t).strip()]
    if tags:
        parts.append(f"标签：{'、'.join(tags[:6])}")
    focus = [
        str(f.get("topic") or "").strip()
        for f in (portrait.get("recent_focus") or [])
        if isinstance(f, dict) and str(f.get("topic") or "").strip()
    ]
    if focus:
        parts.append(f"近期关注：{'、'.join(focus[:3])}")
    summary = (profile.profile_summary or "").strip()
    if summary:
        parts.append(f"印象：{summary[:80]}")
    return " | ".join(parts)


def extract_level2_trait_evidence(
    *,
    latest_events: list[UnifiedEvent],
    channel_id: str,
    identity_profiles: dict[str, IdentityProfile] | None,
    max_items: int = 2,
) -> list[str]:
    """On-demand Level-2 evidence lookup (KV-safe tail; strictly blocks dm: evidence in group: chats)."""
    if not identity_profiles or not latest_events or max_items <= 0:
        return []

    is_group_channel = channel_id.startswith("group:")
    query_text = " ".join(
        str(ev.text or "").strip() for ev in latest_events if str(ev.text or "").strip()
    ).lower()
    if not query_text:
        return []

    participant_ids: list[str] = []
    for ev in latest_events:
        if ev.sender is not None and ev.sender.canonical_id not in participant_ids:
            participant_ids.append(ev.sender.canonical_id)
        for ent in ev.mentioned_entities:
            if ent.canonical_id not in participant_ids:
                participant_ids.append(ent.canonical_id)

    hits: list[tuple[int, str]] = []
    seen_lines: set[str] = set()
    for cid in participant_ids:
        prof = identity_profiles.get(cid)
        if prof is None or not prof.portrait_json:
            continue
        portrait = normalize_portrait(prof.portrait_json)
        tags = [str(t).strip() for t in (portrait.get("tags") or []) if str(t).strip()]
        tag_tokens = [tok for t in tags for tok in _extract_match_tokens(t)]
        tag_matched = any(tok in query_text for tok in tag_tokens)

        evidences = list(portrait.get("trait_evidence") or [])
        for item in reversed(evidences):
            if not isinstance(item, dict):
                continue
            ev_channel = str(item.get("channel_id") or "").strip()
            # STRICT PRIVACY: never expand dm:/private: evidence into group: chat
            if is_group_channel and ev_channel.startswith(("dm:", "private:")):
                continue
            fact = str(item.get("fact") or "").strip()
            excerpt = str(item.get("source_excerpt") or "").strip()
            if not fact or not excerpt:
                continue
            haystack_l = f"{fact} {excerpt}".lower()
            fact_tokens = _extract_match_tokens(f"{fact} {excerpt}")
            score = sum(1 for tok in fact_tokens if tok in query_text)
            if score == 0 and tag_matched:
                matched_tags = [tok for tok in tag_tokens if tok in query_text]
                if any(mt in haystack_l for mt in matched_tags):
                    score = 1
            if score <= 0:
                continue
            line = f"- {prof.primary_alias}｜事实：{fact}（上次原话：「{excerpt[:60]}」）"
            if line not in seen_lines:
                seen_lines.add(line)
                hits.append((score, line))

    hits.sort(key=lambda x: x[0], reverse=True)
    return [line for _, line in hits[:max_items]]


def _format_identity(
    snap: IdentitySnapshot,
    *,
    profile: IdentityProfile | None = None,
    now: datetime | None = None,
) -> str:
    aliases = f"（外号：{', '.join(snap.known_aliases)}）" if snap.known_aliases else ""
    style = f" | 相处基调：{snap.interaction_style}" if snap.interaction_style else ""
    portrait_str = format_level1_portrait(profile, now=now)
    portrait_part = f" | {portrait_str}" if portrait_str else ""
    return f"{snap.primary_alias}[{snap.display_name}]{aliases} | 亲密度:{snap.intimacy:.2f}{style}{portrait_part}"


def _resolve_unprofiled_name(ev: UnifiedEvent) -> str:
    meta = ev.raw_meta or {}
    display_name = str(meta.get("display_name") or "").strip()
    if display_name:
        return display_name
    uid = str(meta.get("platform_user_id") or "").strip()
    return uid


def is_bot_self_event(ev: UnifiedEvent) -> bool:
    if str(ev.event_id or "").startswith("bot-"):
        return True
    if ev.sender is not None and ev.sender.canonical_id == "bot-daidai":
        return True
    return False


def _render_sender_label(
    ev: UnifiedEvent,
    persona_name: str = "",
    alias_map: dict[str, str] | None = None,
) -> str:
    if is_bot_self_event(ev):
        self_name = (
            persona_name.strip()
            or (ev.sender.primary_alias if ev.sender is not None else "")
            or "小呆呆"
        )
        return f"我({self_name})"
    if ev.sender is not None:
        if alias_map and ev.sender.canonical_id in alias_map:
            return alias_map[ev.sender.canonical_id]
        return ev.sender.primary_alias
    if alias_map:
        uid = str((ev.raw_meta or {}).get("platform_user_id") or "").strip()
        if uid:
            binding_key = f"{ev.platform}:{uid}"
            if binding_key in alias_map:
                return alias_map[binding_key]
    unprofiled = _resolve_unprofiled_name(ev)
    return unprofiled if unprofiled else "系统"


def _render_event_content(ev: UnifiedEvent) -> str:
    body = ev.text.strip()
    vision_desc = str((ev.raw_meta or {}).get("vision_desc") or "").strip()
    att_parts: list[str] = []
    vision_added = False
    image_placeholder_added = False

    for att in ev.attachments or []:
        att_type = str(att.get("type") or "").strip().lower()
        if att_type == "mface":
            summary = str(att.get("summary") or "").strip().strip("[]【】")
            if summary:
                att_parts.append(f"[表情包：{summary}]")
            elif vision_desc and not vision_added:
                att_parts.append(f"[图片画面：{vision_desc}]")
                vision_added = True
            else:
                att_parts.append("[发了一张图片/表情包]")
        elif att_type == "image":
            if vision_desc and not vision_added:
                att_parts.append(f"[图片画面：{vision_desc}]")
                vision_added = True
            elif not vision_desc and not image_placeholder_added:
                att_parts.append("[发了一张图片/表情包]")
                image_placeholder_added = True

    if vision_desc and not vision_added:
        att_parts.append(f"[图片画面：{vision_desc}]")

    combined = " ".join(p for p in [body, *att_parts] if p).strip()
    if ev.event_type == EventType.MENTION:
        return f"[@了你] {combined}" if combined else "[@了你] (仅@了一下，没说话)"
    return combined if combined else ev.text


def _episode_source_tag(ep: EpisodicMemory, current_channel_id: str) -> str:
    if ep.source_label:
        return ep.source_label
    return "本群" if ep.channel_id == current_channel_id else "其他频道"


def detect_self_alias_hits(
    events: list[UnifiedEvent], self_aliases: list[str]
) -> list[str]:
    """Detect whether any incoming message mentions the bot's own name/alias (even without @)."""
    hits: list[str] = []
    seen: set[str] = set()
    cleaned_aliases = [a.strip() for a in self_aliases if a.strip()]
    if not cleaned_aliases:
        return hits
    for ev in events:
        lowered = ev.text.lower()
        for alias in cleaned_aliases:
            key = alias.lower()
            if key in lowered and key not in seen:
                seen.add(key)
                hits.append(alias)
    return hits


def build_cross_channel_hint(
    *,
    prev_channel_id: str,
    prev_channel_type: str,
    prev_ts: datetime,
    current_channel_id: str,
    now: datetime,
    window_minutes: int = 15,
) -> str:
    """Build a privacy-safe continuity hint when the same acquaintance switches channels within 15m."""
    if not prev_channel_id or prev_channel_id == current_channel_id:
        return ""
    elapsed = (now - prev_ts).total_seconds()
    if elapsed < 0 or elapsed > window_minutes * 60:
        return ""
    time_label = "不到 1 分钟前" if elapsed < 60 else f"{max(1, int(round(elapsed / 60.0)))} 分钟前"
    is_prev_dm = prev_channel_type in {"dm", "private"} or prev_channel_id.startswith(("dm:", "private:"))
    if is_prev_dm:
        return f"提示：该熟人 {time_label}刚在私聊找过你，可自然流露连续感，但严禁泄露私聊具体内容"
    return f"提示：该熟人 {time_label}刚在另一个群聊和你互动过，可自然承接状态，别像刚认识一样重复寒暄"


def format_subconscious_context(
    *,
    now: datetime,
    global_state: GlobalState,
    channel_state: ChannelState,
    latest_events: list[UnifiedEvent],
    recent_history: list[UnifiedEvent],
    lessons: list[UtteranceFeedback],
    memes: list[DynamicMeme],
    world_items: list[WorldContextItem],
    episodes: list[EpisodicMemory] | None = None,
    curiosity_notes: str = "",
    persona_name: str = "",
    self_aliases: list[str] | None = None,
    persona_anchors: list[str] | None = None,
    cross_channel_hint: str = "",
    alias_map: dict[str, str] | None = None,
    system_sense_note: str = "",
    bedtime_note: str = "",
    active_commitments: list[ScheduledCommitment] | None = None,
    identity_profiles: dict[str, IdentityProfile] | None = None,
) -> str:
    """Build explicit sectioned prompt input with source-tagged unified memories and self-alias awareness."""
    latest = latest_events[-1]
    in_hot_thread = channel_state.is_in_active_thread(now)
    direct_at_any = any(e.is_direct_to_bot() for e in latest_events)
    has_at_other = any(bool((e.raw_meta or {}).get("at_others")) for e in latest_events)

    if in_hot_thread:
        hot_thread_label = "是"
    elif getattr(channel_state, "unanswered_chime_in", False) and not direct_at_any:
        hot_thread_label = "否（上次插嘴暂无人接茬，双人互聊时请保持沉默旁观）"
    elif has_at_other and not direct_at_any and latest.channel_type == "group":
        hot_thread_label = "否（本轮消息在 @ 其他群友，非对你说话，双人互聊时请保持沉默旁观）"
    else:
        hot_thread_label = "否"

    # Prefix-cache-friendly ordering: static persona first, slow-changing background next,
    # volatile timestamp/state/dialogue last so LLM KV prefix cache hits stay high.
    sections: list[str] = []

    aliases = list(self_aliases or ([persona_name] if persona_name else []))
    alias_hits = detect_self_alias_hits(latest_events, aliases) if aliases else []
    if persona_name or aliases or persona_anchors:
        p_lines: list[str] = []
        if persona_name or aliases:
            p_lines.append(
                f"- 名字：{persona_name or aliases[0]} | 常见称呼：{', '.join(aliases)}"
            )
        for anchor in (persona_anchors or [])[:13]:
            p_lines.append(f"- 底色：{anchor}")
        sections.append("[自我称呼与底色]\n" + "\n".join(p_lines))

    scoped_memes = [
        m for m in memes if m.scope_channel_id in (channel_state.channel_id, "global")
    ]
    bg_lines: list[str] = []
    for m in scoped_memes[:5]:
        bg_lines.append(f"- 群梗[{m.meme_id}]「{m.phrase}」：{m.meaning_and_vibe} (活力:{m.vitality:.0f})")
    for w in world_items[:4]:
        bg_lines.append(f"- 见闻「{w.topic}」：{w.subjective_take}")
    if bg_lines:
        sections.append("[近期世界见闻与活跃群梗]\n" + "\n".join(bg_lines))

    if episodes:
        ep_lines = [
            f"- [来源：{_episode_source_tag(ep, channel_state.channel_id)}] {ep.summary}"
            for ep in episodes[:5]
        ]
        sections.append("[跨频道记忆与印象]\n" + "\n".join(ep_lines))

    if lessons:
        lines = [f"- ({f.outcome.value}) {f.lesson_note}" for f in lessons if f.lesson_note]
        if lines:
            sections.append("[短期避坑反思]\n" + "\n".join(lines))

    id_map = identity_profiles or {}
    if latest.sender is not None:
        sections.append(
            f"[当前发言人档案]\n- {_format_identity(latest.sender, profile=id_map.get(latest.sender.canonical_id), now=now)}"
        )
    else:
        unprofiled_name = _resolve_unprofiled_name(latest)
        if unprofiled_name:
            sections.append(
                f"[当前发言人档案]\n- 群友「{unprofiled_name}」（未建档，亲密度:0.10）"
            )
        else:
            sections.append("[当前发言人档案]\n- 未知系统事件")

    if cross_channel_hint:
        sections.append(f"[跨频道近况提示]\n- {cross_channel_hint}")

    if latest.quoted is not None:
        sections.append(
            f"[引用消息]\n- 被引用发言人：{latest.quoted.sender_label}\n"
            f"- 原文：{latest.quoted.text}"
        )

    mentioned: dict[str, IdentitySnapshot] = {}
    for ev in latest_events:
        for ent in ev.mentioned_entities:
            mentioned[ent.canonical_id] = ent
    if mentioned:
        lines = [
            f"- {_format_identity(ent, profile=id_map.get(ent.canonical_id), now=now)}"
            for ent in mentioned.values()
        ]
        sections.append("[文中提及的已知人物]\n" + "\n".join(lines))

    l2_evidence = extract_level2_trait_evidence(
        latest_events=latest_events,
        channel_id=channel_state.channel_id,
        identity_profiles=id_map,
        max_items=2,
    )
    if l2_evidence:
        sections.append("[人物原话线索（按需展开）]\n" + "\n".join(l2_evidence))

    if curiosity_notes:
        sections.append(f"[静默查梗补充]\n{curiosity_notes}")

    if active_commitments:
        cm_lines: list[str] = []
        for cm in active_commitments[:5]:
            freq = "每日" if cm.recurrence == "daily" else "单次"
            target = cm.target_alias or "本频道"
            due_str = cm.due_at.strftime("%m-%d %H:%M")
            cm_lines.append(
                f"- [{cm.id}] ({freq}) 目标:{target} | 下次预计:{due_str} | 内容:{cm.action_summary}"
            )
        sections.append("[当前频道进行中的小约定]\n" + "\n".join(cm_lines))

    state_lines = [
        f"- 时间：{format_time_anchor(now)} | 全局精力：{global_state.energy:.0f}/100",
        f"- 频道：{channel_state.channel_id} ({latest.channel_type}) | 情绪：{channel_state.mood:+.2f} | "
        f"社交电量：{channel_state.social_battery:.0f}/100 | 表达欲：{channel_state.urge:.0f}/100",
        f"- 热聊窗口（3分钟内刚互动过）：{hot_thread_label}",
    ]
    if persona_name or aliases or persona_anchors:
        state_lines.append(
            "- 本轮是否被直接@：是（明确在叫你）"
            if direct_at_any
            else "- 本轮是否被直接@：否"
        )
        if alias_hits and not direct_at_any:
            state_lines.append(
                f"- 本轮非@自称感知：是（有人提到了「{'、'.join(alias_hits)}」，请自然提高关注度并自主决定是否回应）"
            )
        elif alias_hits:
            state_lines.append(f"- 本轮点名感知：是（直接呼唤「{'、'.join(alias_hits)}」）")
        else:
            state_lines.append("- 本轮非@自称感知：否")
    if system_sense_note.strip():
        state_lines.append(f"- 系统体感：{system_sense_note.strip()}")
    if bedtime_note.strip():
        state_lines.append(f"- 昨晚睡前余温：{bedtime_note.strip()}")
    sections.append("[当前时间与状态]\n" + "\n".join(state_lines))

    hist_lines: list[str] = []
    for ev in recent_history[-20:]:
        who = _render_sender_label(ev, persona_name=persona_name, alias_map=alias_map)
        gap_min = max(0, int((now - ev.timestamp).total_seconds() // 60))
        quote_hint = f" (回复 {ev.quoted.sender_label}: {ev.quoted.text[:24]})" if ev.quoted else ""
        rendered_text = _render_event_content(ev)
        hist_lines.append(
            f"- [{ev.timestamp.strftime('%H:%M')} | {gap_min}分前] {who}{quote_hint}: {rendered_text}"
        )
    sections.append("[近期对话流]\n" + "\n".join(hist_lines))

    return "\n\n".join(sections)


def format_main_context(
    *,
    now: datetime,
    global_state: GlobalState,
    channel_state: ChannelState,
    latest_events: list[UnifiedEvent],
    day_events: list[UnifiedEvent],
    lessons: list[UtteranceFeedback],
    memes: list[DynamicMeme],
    world_items: list[WorldContextItem],
    episodes: list[EpisodicMemory] | None = None,
    day_summary: str = "",
    curiosity_notes: str = "",
    persona_name: str = "",
    self_aliases: list[str] | None = None,
    persona_anchors: list[str] | None = None,
    cross_channel_hint: str = "",
    extra_hint: str = "",
    alias_map: dict[str, str] | None = None,
    system_sense_note: str = "",
    bedtime_note: str = "",
    identity_profiles: dict[str, IdentityProfile] | None = None,
) -> str:
    """Build KV-prefix-cache-friendly cumulative intra-day context for the main speaker brain.

    Prefix stability order:
      1. Static persona identity & anchors (constant across the whole day)
      2. Folded intra-day summary (changes only on rare half-block fold)
      3. Append-only intra-day dialogue stream (byte-stable lines without relative minutes)
      4. Slow-changing background & volatile per-turn state/timestamp at the tail
    """
    latest = latest_events[-1]
    in_hot_thread = channel_state.is_in_active_thread(now)
    direct_at_any = any(e.is_direct_to_bot() for e in latest_events)
    has_at_other = any(bool((e.raw_meta or {}).get("at_others")) for e in latest_events)

    if in_hot_thread:
        hot_thread_label = "是"
    elif getattr(channel_state, "unanswered_chime_in", False) and not direct_at_any:
        hot_thread_label = "否（上次插嘴暂无人接茬，双人互聊时请保持沉默旁观）"
    elif has_at_other and not direct_at_any and latest.channel_type == "group":
        hot_thread_label = "否（本轮消息在 @ 其他群友，非对你说话，双人互聊时请保持沉默旁观）"
    else:
        hot_thread_label = "否"

    sections: list[str] = []

    # 1. Static Persona Prefix
    aliases = list(self_aliases or ([persona_name] if persona_name else []))
    alias_hits = detect_self_alias_hits(latest_events, aliases) if aliases else []
    if persona_name or aliases or persona_anchors:
        p_lines: list[str] = []
        if persona_name or aliases:
            p_lines.append(
                f"- 名字：{persona_name or aliases[0]} | 常见称呼：{', '.join(aliases)}"
            )
        for anchor in (persona_anchors or [])[:13]:
            p_lines.append(f"- 底色：{anchor}")
        sections.append("[自我称呼与底色]\n" + "\n".join(p_lines))

    # 2. Block-Folded Earlier Intra-Day Summary (if any)
    if day_summary.strip():
        sections.append(f"[今日较早对话摘要]\n{day_summary.strip()}")

    # 3. Append-Only Intra-Day Dialogue Stream (byte-stable for KV prefix cache)
    stream_events = day_events if day_events else latest_events
    stream_lines: list[str] = []
    for ev in stream_events:
        who = _render_sender_label(ev, persona_name=persona_name, alias_map=alias_map)
        quote_hint = f" (回复 {ev.quoted.sender_label}: {ev.quoted.text[:24]})" if ev.quoted else ""
        rendered_text = _render_event_content(ev)
        stream_lines.append(
            f"- [{ev.timestamp.strftime('%H:%M')}] {who}{quote_hint}: {rendered_text}"
        )
    sections.append("[今日完整对话流]\n" + "\n".join(stream_lines))

    # 4. Background & Volatile Tail
    scoped_memes = [
        m for m in memes if m.scope_channel_id in (channel_state.channel_id, "global")
    ]
    bg_lines: list[str] = []
    for m in scoped_memes[:5]:
        bg_lines.append(f"- 群梗[{m.meme_id}]「{m.phrase}」：{m.meaning_and_vibe} (活力:{m.vitality:.0f})")
    for w in world_items[:4]:
        bg_lines.append(f"- 见闻「{w.topic}」：{w.subjective_take}")
    if bg_lines:
        sections.append("[近期世界见闻与活跃群梗]\n" + "\n".join(bg_lines))

    if episodes:
        ep_lines = [
            f"- [来源：{_episode_source_tag(ep, channel_state.channel_id)}] {ep.summary}"
            for ep in episodes[:5]
        ]
        sections.append("[跨频道记忆与印象]\n" + "\n".join(ep_lines))

    if lessons:
        lines = [f"- ({f.outcome.value}) {f.lesson_note}" for f in lessons if f.lesson_note]
        if lines:
            sections.append("[短期避坑反思]\n" + "\n".join(lines))

    id_map = identity_profiles or {}
    if latest.sender is not None:
        sections.append(
            f"[当前发言人档案]\n- {_format_identity(latest.sender, profile=id_map.get(latest.sender.canonical_id), now=now)}"
        )
    else:
        unprofiled_name = _resolve_unprofiled_name(latest)
        if unprofiled_name:
            sections.append(
                f"[当前发言人档案]\n- 群友「{unprofiled_name}」（未建档，亲密度:0.10）"
            )
        else:
            sections.append("[当前发言人档案]\n- 未知系统事件")

    if cross_channel_hint:
        sections.append(f"[跨频道近况提示]\n- {cross_channel_hint}")

    if extra_hint:
        sections.append(f"[当前情境提示]\n- {extra_hint}")

    if latest.quoted is not None:
        sections.append(
            f"[引用消息]\n- 被引用发言人：{latest.quoted.sender_label}\n"
            f"- 原文：{latest.quoted.text}"
        )

    mentioned: dict[str, IdentitySnapshot] = {}
    for ev in latest_events:
        for ent in ev.mentioned_entities:
            mentioned[ent.canonical_id] = ent
    if mentioned:
        lines = [
            f"- {_format_identity(ent, profile=id_map.get(ent.canonical_id), now=now)}"
            for ent in mentioned.values()
        ]
        sections.append("[文中提及的已知人物]\n" + "\n".join(lines))

    l2_evidence = extract_level2_trait_evidence(
        latest_events=latest_events,
        channel_id=channel_state.channel_id,
        identity_profiles=id_map,
        max_items=2,
    )
    if l2_evidence:
        sections.append("[人物原话线索（按需展开）]\n" + "\n".join(l2_evidence))

    if curiosity_notes:
        sections.append(f"[静默查梗补充]\n{curiosity_notes}")

    state_lines = [
        f"- 时间：{format_time_anchor(now)} | 全局精力：{global_state.energy:.0f}/100",
        f"- 频道：{channel_state.channel_id} ({latest.channel_type}) | 情绪：{channel_state.mood:+.2f} | "
        f"社交电量：{channel_state.social_battery:.0f}/100 | 表达欲：{channel_state.urge:.0f}/100",
        f"- 热聊窗口（3分钟内刚互动过）：{hot_thread_label}",
    ]
    if persona_name or aliases or persona_anchors:
        state_lines.append(
            "- 本轮是否被直接@：是（明确在叫你）"
            if direct_at_any
            else "- 本轮是否被直接@：否"
        )
        if alias_hits and not direct_at_any:
            state_lines.append(
                f"- 本轮非@自称感知：是（有人提到了「{'、'.join(alias_hits)}」，请自然提高关注度并自主决定是否回应）"
            )
        elif alias_hits:
            state_lines.append(f"- 本轮点名感知：是（直接呼唤「{'、'.join(alias_hits)}」）")
        else:
            state_lines.append("- 本轮非@自称感知：否")
    if system_sense_note.strip():
        state_lines.append(f"- 系统体感：{system_sense_note.strip()}")
    if bedtime_note.strip():
        state_lines.append(f"- 昨晚睡前余温：{bedtime_note.strip()}")
    sections.append("[当前时间与状态]\n" + "\n".join(state_lines))

    return "\n\n".join(sections)
