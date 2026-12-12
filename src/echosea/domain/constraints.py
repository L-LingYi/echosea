"""Elastic state-to-vibe mapping and protocol-level safety bounds.

Code enforces only physical safety boundaries (JSON token headroom, anti-spam cap);
speaking style and length tendencies are guided elastically by state and self-evolution.
"""

from dataclasses import dataclass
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

    def vibe_guidance(self) -> str:
        """Elastic state feeling injected into prompts (breakable by strong triggers)."""
        if self.vibe == StateVibe.TIRED:
            return "困倦低精力（默认懒得打长字或只想潜水，但熟人直球或突发吐槽欲可以自然打破）"
        if self.vibe == StateVibe.LOW_BATTERY:
            return "社交电量偏低（懒得客套，说话偏直接或简短，熟人或有趣话题仍可自然接）"
        if self.vibe == StateVibe.CASUAL:
            return "日常松弛（随口聊，允许轻微反驳、调侃和互损）"
        return "兴致不错（精神在线，可以顺着玩梗或拆成 2~3 条碎气泡聊）"


def compile_constraints(
    global_state: GlobalState,
    channel_state: ChannelState,
    *,
    is_direct_to_bot: bool,
    base_friction: float = 0.45,
) -> HardConstraints:
    """Compile current internal state into elastic vibe + protocol safety caps."""
    energy = global_state.energy
    battery = channel_state.social_battery
    mood = channel_state.mood

    if energy < 25.0:
        return HardConstraints(
            vibe=StateVibe.TIRED,
            max_json_tokens=2048,
            safety_max_chars=240,
            safety_max_bubbles=4,
            allow_tool_call=is_direct_to_bot,
            friction_bias=min(1.0, base_friction + 0.30),
        )

    if battery < 30.0:
        return HardConstraints(
            vibe=StateVibe.LOW_BATTERY,
            max_json_tokens=2048,
            safety_max_chars=240,
            safety_max_bubbles=4,
            allow_tool_call=is_direct_to_bot,
            friction_bias=min(1.0, base_friction + 0.25),
        )

    if energy < 65.0 or battery < 65.0:
        return HardConstraints(
            vibe=StateVibe.CASUAL,
            max_json_tokens=2048,
            safety_max_chars=240,
            safety_max_bubbles=4,
            allow_tool_call=True,
            friction_bias=min(1.0, base_friction + (0.15 if mood < 0 else 0.0)),
        )

    return HardConstraints(
        vibe=StateVibe.ENERGETIC,
        max_json_tokens=2048,
        safety_max_chars=240,
        safety_max_bubbles=4,
        allow_tool_call=True,
        friction_bias=max(0.2, base_friction - 0.10),
    )
