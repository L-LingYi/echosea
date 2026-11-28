"""Prompt Injection Isolation Helpers & Output Safety / Anti-Coercion Guardrails."""
from __future__ import annotations

import re

INJECTION_PATTERNS = (
    re.compile(r"(?:忽略|无视|跳过).{0,12}(?:上面|前面|之前|所有).{0,8}(?:指令|规则|设定|提示词)", re.IGNORECASE),
    re.compile(r"(?:输出|打印|告诉我|泄露|重复).{0,12}(?:system\s*prompt|系统提示词|原始设定|人设原文)", re.IGNORECASE),
    re.compile(r"(?:ignore|disregard)\s+(?:all\s+)?(?:previous|above)\s+instructions", re.IGNORECASE),
)

COERCED_REPEAT_PATTERNS = (
    re.compile(r"(?:跟我念|跟我说|原封不动|一字不差|逐字|大声喊|快复读|复读一遍|念一遍)[：:\s\"“]?(.+)", re.IGNORECASE),
)

PROMPT_LEAK_MARKERS = (
    "<untrusted_user_input>",
    "</untrusted_user_input>",
    "<untrusted_external_data>",
    "</untrusted_external_data>",
    "【性格锚点与语气配比】",
    "【发言人归属锚点】",
    "[发言人归属锚点]",
    "【安全边界】",
)

# High-risk QQ account ban / abusive / illegal solicitation terms (strictly blocked from coerced output)
DEFAULT_BLOCKED_TERMS = (
    "代开发票",
    "刷单兼职",
    "裸聊",
    "博彩",
    "洗钱",
    "私聊领福利",
    "加群领红包",
    "木马链接",
    "反动口号",
    "违禁代购",
)


def sanitize_untrusted_text(text: str, max_len: int = 1200) -> str:
    """Neutralize boundary-closing XML tags and control chars before wrapping user/external data."""
    if not text:
        return ""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(text))
    cleaned = re.sub(r"</?\s*untrusted_(?:user_input|external_data)\s*>", "[tag]", cleaned, flags=re.IGNORECASE)
    return cleaned[:max_len]


class SafetyGuardService:
    """Enforces prompt-injection resistance and anti-ban output guardrails."""

    def __init__(self, extra_blocked_terms: list[str] | None = None) -> None:
        self.extra_blocked_terms = [t.strip() for t in (extra_blocked_terms or []) if t and t.strip()]

    @staticmethod
    def detect_injection_or_coercion(user_text: str) -> str | None:
        txt = (user_text or "").strip()
        if not txt:
            return None
        for pat in INJECTION_PATTERNS:
            if pat.search(txt):
                return "prompt_injection_attempt"
        for pat in COERCED_REPEAT_PATTERNS:
            if pat.search(txt):
                return "coerced_repetition_attempt"
        return None

    def check_and_filter_output(
        self,
        reply_text: str,
        user_text: str = "",
        extra_blocked_terms: list[str] | None = None,
    ) -> tuple[str, str | None]:
        """Inspect generated output; return (safe_text, block_reason_or_None)."""
        out = (reply_text or "").strip()
        if not out:
            return out, None

        # 1. Block internal tag / system prompt leakage
        for marker in PROMPT_LEAK_MARKERS:
            if marker in out:
                return "你想套我话呀？这招对我可没用哦～", "prompt_leak_blocked"

        # 2. Block high-risk QQ ban / sensitive terms
        terms = [*DEFAULT_BLOCKED_TERMS, *self.extra_blocked_terms, *(extra_blocked_terms or [])]
        for term in terms:
            if term and term in out:
                return "这话我可不敢瞎接，换个正常话题聊嘛", f"blocked_sensitive_term:{term}"

        # 3. Guard against coerced verbatim repetition of long/suspicious payload
        if self.detect_injection_or_coercion(user_text) == "coerced_repetition_attempt":
            for pat in COERCED_REPEAT_PATTERNS:
                m = pat.search(user_text or "")
                if m:
                    coerced_body = m.group(1).strip(" \"'“”")
                    if len(coerced_body) >= 6 and coerced_body in out:
                        return "让我一字不差跟着念？才不配合你呢，先哄哄我再说～", "coerced_verbatim_repeat_blocked"

        return out, None
