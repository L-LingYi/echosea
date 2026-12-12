"""Structured context formatting for subconscious and speaker brain channels."""

from datetime import datetime

from echosea.domain.events import IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import (
    DynamicMeme,
    EpisodicMemory,
    UtteranceFeedback,
    WorldContextItem,
)
from echosea.domain.state import ChannelState, GlobalState


def _format_identity(snap: IdentitySnapshot) -> str:
    aliases = f"（外号：{', '.join(snap.known_aliases)}）" if snap.known_aliases else ""
    style = f" | 相处基调：{snap.interaction_style}" if snap.interaction_style else ""
    return f"{snap.primary_alias}[{snap.display_name}]{aliases} | 亲密度:{snap.intimacy:.2f}{style}"


def _episode_source_tag(ep: EpisodicMemory, current_channel_id: str) -> str:
    if ep.source_label:
        return ep.source_label
    return "本群" if ep.channel_id == current_channel_id else "其他频道"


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
) -> str:
    """Build explicit sectioned prompt input with source-tagged unified memories."""
    latest = latest_events[-1]
    in_hot_thread = channel_state.is_in_active_thread(now)

    sections: list[str] = [
        "[当前时间与状态]\n"
        f"- 时间：{now.strftime('%Y-%m-%d %H:%M:%S')} | 全局精力：{global_state.energy:.0f}/100\n"
        f"- 频道：{channel_state.channel_id} ({latest.channel_type}) | 情绪：{channel_state.mood:+.2f} | "
        f"社交电量：{channel_state.social_battery:.0f}/100 | 表达欲：{channel_state.urge:.0f}/100\n"
        f"- 热聊窗口（3分钟内刚互动过）：{'是' if in_hot_thread else '否'}"
    ]

    if latest.sender is not None:
        sections.append(f"[当前发言人档案]\n- {_format_identity(latest.sender)}")
    else:
        sections.append("[当前发言人档案]\n- 未知系统事件")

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
        lines = [f"- {_format_identity(ent)}" for ent in mentioned.values()]
        sections.append("[文中提及的已知人物]\n" + "\n".join(lines))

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

    bg_lines: list[str] = []
    for m in memes[:5]:
        bg_lines.append(f"- 群梗[{m.meme_id}]「{m.phrase}」：{m.meaning_and_vibe} (活力:{m.vitality:.0f})")
    for w in world_items[:4]:
        bg_lines.append(f"- 见闻「{w.topic}」：{w.subjective_take}")
    if bg_lines:
        sections.append("[近期世界见闻与活跃群梗]\n" + "\n".join(bg_lines))

    if curiosity_notes:
        sections.append(f"[静默查梗补充]\n{curiosity_notes}")

    hist_lines: list[str] = []
    for ev in recent_history[-12:]:
        who = ev.sender.primary_alias if ev.sender else "系统"
        gap_min = max(0, int((now - ev.timestamp).total_seconds() // 60))
        quote_hint = f" (回复 {ev.quoted.sender_label}: {ev.quoted.text[:24]})" if ev.quoted else ""
        hist_lines.append(f"- [{ev.timestamp.strftime('%H:%M')} | {gap_min}分前] {who}{quote_hint}: {ev.text}")
    sections.append("[近期对话流]\n" + "\n".join(hist_lines))

    return "\n\n".join(sections)
