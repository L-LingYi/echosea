"""Protocol-safety-only post-filter for outgoing bubbles.

Strictly protects against:
1. Raw unparsed JSON brackets/objects leaking into chat.
2. Empty, whitespace-only, or control-char garbage bubbles.
3. Extreme anti-flood spam bursts exceeding protocol safety caps.

Does NOT regex-censor phrasing or muzzle natural replies.
"""

import re
from dataclasses import dataclass, field

from echosea.domain.constraints import HardConstraints

_RAW_JSON_LEAK_RE = re.compile(r"^\s*[\[\{].*[\]\}]\s*$", re.DOTALL)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


@dataclass
class FilterReport:
    bubbles: list[str]
    dropped_bubbles: int = 0
    blocked_json_leaks: int = 0
    truncated_chars: bool = False
    notes: list[str] = field(default_factory=list)


def enforce_bubble_constraints(
    raw_bubbles: list[str],
    constraints: HardConstraints,
) -> FilterReport:
    """Apply pure protocol safety checks without mutating natural speech style."""
    safe: list[str] = []
    blocked_leaks = 0

    for raw in raw_bubbles:
        text = _CONTROL_CHAR_RE.sub("", raw).strip()
        if not text:
            continue
        if _RAW_JSON_LEAK_RE.match(text):
            blocked_leaks += 1
            continue
        safe.append(text)

    dropped = max(0, len(safe) - constraints.safety_max_bubbles)
    safe = safe[: constraints.safety_max_bubbles]

    final_bubbles: list[str] = []
    remaining = constraints.safety_max_chars
    truncated = False

    for bubble in safe:
        if remaining <= 0:
            dropped += 1
            truncated = True
            break
        if len(bubble) <= remaining:
            final_bubbles.append(bubble)
            remaining -= len(bubble)
        else:
            final_bubbles.append(bubble[:remaining].rstrip())
            truncated = True
            break

    return FilterReport(
        bubbles=final_bubbles,
        dropped_bubbles=dropped,
        blocked_json_leaks=blocked_leaks,
        truncated_chars=truncated,
    )
