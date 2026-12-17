"""Elastic state-to-vibe mapping and protocol-level safety bounds.

Code enforces only physical safety boundaries (JSON token headroom, anti-spam cap);
speaking style and length tendencies are guided elastically by state and self-evolution.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from echosea.domain.state import ChannelState, GlobalState


class StateVibe(StrEnum):
    TIRED = "tired"              # Low global energy; prefers brief replies or lurking
    LOW_BATTERY = "low_battery"  # Low channel social battery; guarded/blunt
    CASUAL = "casual"            # Everyday relaxed vibe
    ENERGETIC = "energetic"      # High energy & battery


@dataclass(frozen=True)
class HardConstraints:
    """Protocol safety bounds + elastic behavioral vibe (no rigid word-count muzzle)."""

    vibe: StateVibe
    max_json_tokens: int          # Generous headroom so structured JSON never truncates
    safety_max_chars: int         # Anti-flood protocol cap only (not a style muzzle)
    safety_max_bubbles: int       # Anti-spam bubble cap only
    allow_tool_call: bool         # Avoid slow external searches when exhausted
    friction_bias: float          # 0~1 baseline bluntness/teasing tendency
    vibe_override: str = ""       # Optional circadian transition feeling override

    def vibe_guidance(self) -> str:
        """Elastic state feeling injected into prompts (breakable by strong triggers)."""
        if self.vibe_override:
            return self.vibe_override
        if self.vibe == StateVibe.TIRED:
            return "困倦低精力（默认懒得打长字或只想潜水，但熟人直球或突发吐槽欲可以自然打破）"
        if self.vibe == StateVibe.LOW_BATTERY:
            return "社交电量偏低（懒得客套，说话偏直接或简短，熟人或有趣话题仍可自然接）"
        if self.vibe == StateVibe.CASUAL:
            return "日常松弛（随口聊，习惯随口拆成短气泡聊，允许轻微反驳、调侃和互损）"
        return "兴致不错（精神在线，可以顺着玩梗或拆成 2~3 条碎气泡聊）"


def _circadian_vibe_override(
    global_state: GlobalState, ref_now: datetime
) -> str:
    """Return physiological transition vibe for post-nap, late-night, early-morning, or post-late-night."""
    if global_state.is_sleep_interrupted(ref_now):
        return (
            "半梦半醒刚被熟人吵醒，脑子发懵带着点迷糊起床气，"
            "慢半拍简短糊弄或轻怼一两句就想接着睡，绝不要自己报幕说“我有起床气”"
        )
    if global_state.is_just_woke_from_nap(ref_now):
        return "刚午睡醒有点懵，脑子还有点迷糊，说话慢半拍带点刚睡醒的懒散劲儿"
    minute_of_day = ref_now.hour * 60 + ref_now.minute
    energy = global_state.energy
    if 60 <= minute_of_day < 300:
        return "凌晨熬夜犯困，脑子发飘懒得打长字，熟人叫到才随口搭两句"
    if 300 <= minute_of_day <= 570 and energy < 55.0:
        return (
            "大清早刚被吵醒，脑子还迷糊着、没缓过神，带着点起床气和慢半拍"
            "（心里犯嘀咕这人怎么起这么早，嘴上直接糊弄、轻怼或甩一两个字，"
            "绝不要自己解释“我有起床气”）"
        )
    if 570 < minute_of_day <= 690 and global_state.had_late_night_today(ref_now) and energy < 70.0:
        return "昨晚睡太晚还没完全缓过来，说话懒洋洋的"
    return ""


def compile_constraints(
    global_state: GlobalState,
    channel_state: ChannelState,
    *,
    is_direct_to_bot: bool,
    base_friction: float = 0.45,
    now: datetime | None = None,
) -> HardConstraints:
    """Compile current internal state into elastic vibe + protocol safety caps."""
    energy = global_state.energy
    battery = channel_state.social_battery
    mood = channel_state.mood
    ref_now = now or global_state.last_updated_at
    vibe_override = _circadian_vibe_override(global_state, ref_now)

    if energy < 25.0:
        return HardConstraints(
            vibe=StateVibe.TIRED,
            max_json_tokens=2048,
            safety_max_chars=240,
            safety_max_bubbles=4,
            allow_tool_call=is_direct_to_bot,
            friction_bias=min(1.0, base_friction + 0.30),
            vibe_override=vibe_override,
        )

    if battery < 30.0:
        return HardConstraints(
            vibe=StateVibe.LOW_BATTERY,
            max_json_tokens=2048,
            safety_max_chars=240,
            safety_max_bubbles=4,
            allow_tool_call=is_direct_to_bot,
            friction_bias=min(1.0, base_friction + 0.25),
            vibe_override=vibe_override,
        )

    if energy < 65.0 or battery < 65.0:
        return HardConstraints(
            vibe=StateVibe.CASUAL,
            max_json_tokens=2048,
            safety_max_chars=240,
            safety_max_bubbles=4,
            allow_tool_call=True,
            friction_bias=min(1.0, base_friction + (0.15 if mood < 0 else 0.0)),
            vibe_override=vibe_override,
        )

    return HardConstraints(
        vibe=StateVibe.ENERGETIC,
        max_json_tokens=2048,
        safety_max_chars=240,
        safety_max_bubbles=4,
        allow_tool_call=True,
        friction_bias=max(0.2, base_friction - 0.10),
        vibe_override=vibe_override,
    )
