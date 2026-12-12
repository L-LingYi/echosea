"""Context-aware pre-storage credential sanitizer.

Only scrubs literal sensitive credentials (API keys, JWTs, CN mobile numbers,
and context-anchored verification codes / passwords). Never masks ordinary
prices, years, QQ numbers, or everyday chat memories.
"""

import re

_MASK = "[已脱敏凭据]"

# 1. Unmistakable token / API key prefixes
_API_KEY_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|"
    r"AIza[0-9A-Za-z\-_]{20,}|es_audit_[A-Za-z0-9_\-]{16,})\b"
)

# 2. JWT (header.payload.signature)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b")

# 3. Mainland China 11-digit mobile numbers (strictly bounded against longer IDs/QQ numbers)
_CN_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")

# 4. Context-anchored verification codes (MUST follow explicit keyword)
_VERIFY_CODE_RE = re.compile(
    r"((?:验证码|校验码|动态码|取件码|安全码|OTP)\s*(?:是|为|:|：)?\s*)(\d{4,8})(?!\d)",
    re.IGNORECASE,
)

# 5. Context-anchored passwords (MUST follow explicit password keyword)
_PASSWORD_RE = re.compile(
    r"((?:密码|登录密码|开机密码|WiFi密码|password|pwd)\s*(?:是|为|:|：|=)\s*)([^\s，,。！？!?;；]{4,64})",
    re.IGNORECASE,
)


def sanitize_credentials(text: str) -> str:
    """Scrub literal credentials before persistence while leaving normal numbers untouched."""
    if not text:
        return text
    cleaned = _API_KEY_RE.sub(_MASK, text)
    cleaned = _JWT_RE.sub(_MASK, cleaned)
    cleaned = _CN_PHONE_RE.sub(_MASK, cleaned)
    cleaned = _VERIFY_CODE_RE.sub(rf"\1{_MASK}", cleaned)
    cleaned = _PASSWORD_RE.sub(rf"\1{_MASK}", cleaned)
    return cleaned
