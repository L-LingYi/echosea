"""Protocol-safety-only post-filter for outgoing bubbles.

Strictly protects against:
1. Raw unparsed JSON brackets/objects leaking into chat.
2. Empty, whitespace-only, or control-char garbage bubbles.
3. Pseudo-dialogue-log echoing (e.g., ``[01:51] 01: ...`` copied from context).
4. Extreme anti-flood spam bursts exceeding protocol safety caps.

Does NOT regex-censor phrasing or muzzle natural replies.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from echosea.domain.constraints import HardConstraints

_RAW_JSON_LEAK_RE = re.compile(r"^\s*[\[\{].*[\]\}]\s*$", re.DOTALL)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_LOG_PREFIX_RE = re.compile(
    r"^(?:-\s*)?\[\d{1,2}:\d{2}(?:\s*\|\s*[^\]]{1,12})?\]\s*([^:：\n]{1,24})[:：]\s*"
)


@dataclass
class FilterReport:
    bubbles: list[str]
    dropped_bubbles: int = 0
    blocked_json_leaks: int = 0
    blocked_log_echoes: int = 0
    truncated_chars: bool = False
    notes: list[str] = field(default_factory=list)


def _norm_echo(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _is_self_speaker_label(label: str, self_labels: set[str]) -> bool:
    cleaned = label.strip()
    if not cleaned:
        return False
    if cleaned == "我" or cleaned.startswith(("我(", "我（")):
        return True
    return cleaned.lower() in self_labels


def enforce_bubble_constraints(
    raw_bubbles: list[str],
    constraints: HardConstraints,
    *,
    inbound_texts: Iterable[str] | None = None,
    self_labels: Iterable[str] | None = None,
) -> FilterReport:
    """Apply pure protocol safety checks without mutating natural speech style."""
    safe: list[str] = []
    notes: list[str] = []
    blocked_leaks = 0
    blocked_log_echoes = 0

    norm_inbounds: set[str] = {
        _norm_echo(t) for t in (inbound_texts or ()) if _norm_echo(t)
    }
    norm_self_labels: set[str] = {
        s.strip().lower() for s in (self_labels or ()) if s and s.strip()
    }

    for raw in raw_bubbles:
        text = _CONTROL_CHAR_RE.sub("", raw).strip()
        if not text:
            continue
        if _RAW_JSON_LEAK_RE.match(text):
            blocked_leaks += 1
            continue

        log_match = _LOG_PREFIX_RE.match(text)
        if log_match is not None:
            speaker_label = log_match.group(1).strip()
            body = text[log_match.end() :].strip()
            norm_body = _norm_echo(body)
            is_inbound_echo = bool(
                norm_body
                and (
                    norm_body in norm_inbounds
                    or (
                        len(norm_body) >= 4
                        and any(norm_body in src for src in norm_inbounds)
                    )
                )
            )
            if not body or is_inbound_echo:
                blocked_log_echoes += 1
                notes.append("dropped_log_echo")
                continue
            if _is_self_speaker_label(speaker_label, norm_self_labels):
                text = body
                notes.append("stripped_self_log_prefix")
            else:
                blocked_log_echoes += 1
                notes.append("dropped_other_speaker_log")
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
        blocked_log_echoes=blocked_log_echoes,
        truncated_chars=truncated,
        notes=notes,
    )
