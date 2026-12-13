"""Safe YAML config reader/writer and Pydantic validator for the Web Console Config Center.

Security boundary: ONLY reads/writes `config/models.yaml`. NEVER reads, returns,
or modifies `.env` or any secret/credential fields (`providers`, `storage`, API keys, tokens).
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

MODEL_PRESETS: list[str] = [
    "deepseek-v4.1-flash",
    "glm-5.3-flash",
    "kimi-k3.1-pro",
    "minimax-m3",
    "glm-5.3",
    "deepseek-v4-pro",
    "qwen3.7-plus",
]

SURF_FEED_PRESETS: list[dict[str, str]] = [
    {"name": "微博热搜", "url": "https://weibo.com/ajax/side/hotSearch", "category": "热搜日常"},
    {"name": "B站综合热门", "url": "https://api.bilibili.com/x/web-interface/popular?ps=15&pn=1", "category": "热搜日常"},
    {"name": "B站热搜", "url": "https://app.bilibili.com/x/v2/search/trending/ranking?limit=15", "category": "热搜日常"},
    {"name": "抖音热搜", "url": "https://www.iesdouyin.com/web/api/v2/hotsearch/billboard/word/", "category": "热搜日常"},
    {"name": "游研社", "url": "https://www.yystv.cn/rss/feed", "category": "游戏二次元"},
    {"name": "机核GCORES", "url": "https://www.gcores.com/rss", "category": "游戏二次元"},
    {"name": "量子位", "url": "https://www.qbitai.com/feed", "category": "AI与极客"},
    {"name": "V2EX最热", "url": "https://www.v2ex.com/index.xml", "category": "AI与极客"},
    {"name": "Solidot", "url": "https://www.solidot.org/index.rss", "category": "AI与极客"},
    {"name": "阮一峰周刊", "url": "https://www.ruanyifeng.com/blog/atom.xml", "category": "AI与极客"},
    {"name": "HackerNews", "url": "https://hnrss.org/frontpage", "category": "AI与极客"},
    {"name": "IT之家", "url": "https://www.ithome.com/rss/", "category": "数码生活"},
    {"name": "少数派", "url": "https://sspai.com/feed", "category": "数码生活"},
    {"name": "爱范儿", "url": "https://www.ifanr.com/feed", "category": "数码生活"},
    {"name": "小众软件", "url": "https://www.appinn.com/feed/", "category": "数码生活"},
]

ALLOWED_REASONING_EFFORTS = {"", "none", "low", "medium", "high"}
ALLOWED_VOICE_MODES = {"accent_only", "off"}
BRAIN_CHANNELS = ("subconscious", "main", "dream")


class ConfigValidationError(ValueError):
    """Raised when incoming PATCH /api/config payload fails validation."""


class PersonaConfigPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    self_aliases: list[str] = Field(default_factory=list)
    anchors: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        cleaned = str(v).strip()
        if not cleaned:
            raise ValueError("人格主名字不能为空")
        if len(cleaned) > 32:
            raise ValueError("人格主名字不能超过 32 个字符")
        return cleaned

    @field_validator("self_aliases")
    @classmethod
    def _validate_aliases(cls, v: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for item in v:
            s = str(item).strip()
            if not s:
                continue
            if len(s) > 24:
                raise ValueError(f"外号「{s[:10]}…」长度不能超过 24 个字符")
            if s not in seen:
                seen.add(s)
                out.append(s)
        if len(out) > 12:
            raise ValueError("自称/外号最多保留 12 个")
        return out

    @field_validator("anchors")
    @classmethod
    def _validate_anchors(cls, v: list[str]) -> list[str]:
        out = [str(item).strip() for item in v if str(item).strip()]
        if len(out) > 6:
            raise ValueError("生活底色锚点最多 6 条")
        for item in out:
            if len(item) > 120:
                raise ValueError("单条生活底色锚点不能超过 120 个字符")
        return out


class ChannelConfigPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    fallback_model: str = ""
    temperature: float
    max_tokens: int
    reasoning_effort: Literal["", "none", "low", "medium", "high"] = ""

    @field_validator("model")
    @classmethod
    def _validate_model(cls, v: str) -> str:
        cleaned = str(v).strip()
        if not cleaned:
            raise ValueError("主模型名称不能为空")
        if len(cleaned) > 128:
            raise ValueError("主模型名称过长")
        return cleaned

    @field_validator("fallback_model")
    @classmethod
    def _validate_fallback(cls, v: str) -> str:
        cleaned = str(v).strip()
        if len(cleaned) > 128:
            raise ValueError("兜底模型名称过长")
        return cleaned

    @field_validator("temperature")
    @classmethod
    def _validate_temperature(cls, v: float) -> float:
        val = float(v)
        if val < 0.0 or val > 1.5:
            raise ValueError("温度 temperature 必须在 0.0 ~ 1.5 之间")
        return round(val, 2)

    @field_validator("max_tokens")
    @classmethod
    def _validate_max_tokens(cls, v: int) -> int:
        if isinstance(v, bool):
            raise ValueError("max_tokens 必须为整数")
        val = int(v)
        if val < 256 or val > 4096:
            raise ValueError("max_tokens 必须在 256 ~ 4096 之间")
        return val


class ChannelsConfigPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subconscious: ChannelConfigPayload | None = None
    main: ChannelConfigPayload | None = None
    dream: ChannelConfigPayload | None = None


class SurfFeedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    url: str

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        cleaned = str(v).strip()
        if not cleaned:
            raise ValueError("RSS 源名称不能为空")
        if len(cleaned) > 48:
            raise ValueError("RSS 源名称不能超过 48 个字符")
        return cleaned

    @field_validator("url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        cleaned = str(v).strip()
        if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ValueError("RSS 源链接必须以 http:// 或 https:// 开头")
        if len(cleaned) > 512:
            raise ValueError("RSS 源链接过长")
        return cleaned


class BehaviorConfigPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    voice_mode: Literal["accent_only", "off"] = "accent_only"
    proactive_bubble_enabled: bool = False
    proactive_min_energy: float = 65.0
    proactive_min_battery: float = 60.0
    proactive_min_idle_minutes: int = 45
    proactive_cold_cooldown_hours: float = 12.0
    surf_feeds: list[SurfFeedPayload] = Field(default_factory=list)

    @field_validator("proactive_min_energy")
    @classmethod
    def _validate_energy(cls, v: float) -> float:
        val = float(v)
        if val < 0.0 or val > 100.0:
            raise ValueError("主动冒泡最低精力必须在 0 ~ 100 之间")
        return round(val, 1)

    @field_validator("proactive_min_battery")
    @classmethod
    def _validate_battery(cls, v: float) -> float:
        val = float(v)
        if val < 0.0 or val > 100.0:
            raise ValueError("主动冒泡最低社交电量必须在 0 ~ 100 之间")
        return round(val, 1)

    @field_validator("proactive_min_idle_minutes")
    @classmethod
    def _validate_idle(cls, v: int) -> int:
        if isinstance(v, bool):
            raise ValueError("频道静默分钟数必须为整数")
        val = int(v)
        if val < 1 or val > 1440:
            raise ValueError("频道静默分钟数必须在 1 ~ 1440 之间")
        return val

    @field_validator("proactive_cold_cooldown_hours")
    @classmethod
    def _validate_cooldown(cls, v: float) -> float:
        val = float(v)
        if val < 0.5 or val > 168.0:
            raise ValueError("冷场退潮小时数必须在 0.5 ~ 168 之间")
        return round(val, 1)

    @field_validator("surf_feeds")
    @classmethod
    def _validate_feeds(cls, v: list[SurfFeedPayload]) -> list[SurfFeedPayload]:
        if len(v) > 20:
            raise ValueError("冲浪 RSS 源最多配置 20 条")
        return v


class ConsoleConfigPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persona: PersonaConfigPayload | None = None
    channels: ChannelsConfigPayload | None = None
    behavior: BehaviorConfigPayload | None = None


def _format_pydantic_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err.get("loc", ()))
        msg = str(err.get("msg", "参数不合法"))
        err_type = str(err.get("type", ""))
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, ") :]
        elif err_type == "literal_error":
            if "reasoning_effort" in loc:
                msg = "reasoning_effort 仅支持空值、none、low、medium 或 high"
            elif "voice_mode" in loc:
                msg = "voice_mode 仅支持 accent_only 或 off"
            else:
                msg = "选项值不在允许范围内"
        elif err_type == "extra_forbidden":
            msg = f"不允许修改受保护或未知字段：{loc}"
        elif err_type == "missing":
            msg = f"缺少必填字段：{loc}"
        parts.append(f"{loc}: {msg}" if loc and loc not in msg else msg)
    return "；".join(parts) if parts else "配置参数校验失败"


def parse_surf_feeds_from_raw(
    raw: dict[str, Any],
    fallback_surf_feeds: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Read surf_feeds from models.yaml (platform_defaults.surf_feeds or top-level), falling back to env dict."""
    platform_cfg = raw.get("platform_defaults") or {}
    source = platform_cfg.get("surf_feeds")
    if source is None:
        source = raw.get("surf_feeds")

    feeds: list[dict[str, str]] = []
    if isinstance(source, list):
        for item in source:
            if isinstance(item, dict):
                name = str(item.get("name", "")).strip()
                url = str(item.get("url", "")).strip()
                if name and url:
                    feeds.append({"name": name, "url": url})
    elif isinstance(source, dict):
        for k, v in source.items():
            name = str(k).strip()
            url = str(v).strip()
            if name and url:
                feeds.append({"name": name, "url": url})

    if not feeds and fallback_surf_feeds:
        for k, v in fallback_surf_feeds.items():
            name = str(k).strip()
            url = str(v).strip()
            if name and url:
                feeds.append({"name": name, "url": url})
    return feeds


def read_editable_config(
    models_yaml_path: Path,
    *,
    fallback_surf_feeds: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Return the structured, secret-free editable config snapshot for GET /api/config."""
    raw: dict[str, Any] = {}
    if models_yaml_path.exists():
        raw = yaml.safe_load(models_yaml_path.read_text(encoding="utf-8")) or {}

    persona_cfg = raw.get("persona") or {}
    name = str(persona_cfg.get("name", "小呆呆")).strip() or "小呆呆"
    raw_aliases = persona_cfg.get("self_aliases")
    self_aliases = (
        [str(a).strip() for a in raw_aliases if str(a).strip()]
        if isinstance(raw_aliases, list)
        else [name]
    )
    raw_anchors = persona_cfg.get("anchors")
    anchors = (
        [str(a).strip() for a in raw_anchors if str(a).strip()]
        if isinstance(raw_anchors, list)
        else []
    )

    raw_channels = raw.get("channels") or {}
    channels_out: dict[str, dict[str, Any]] = {}
    defaults = {
        "subconscious": ("deepseek-v4.1-flash", "glm-5.3-flash", 0.6, 2048),
        "main": ("kimi-k3.1-pro", "minimax-m3", 0.85, 2048),
        "dream": ("glm-5.3", "kimi-k3.1-pro", 0.5, 2048),
    }
    for brain in BRAIN_CHANNELS:
        ch = raw_channels.get(brain) or {}
        d_model, d_fb, d_temp, d_max = defaults[brain]
        extra_body = ch.get("extra_body") if isinstance(ch.get("extra_body"), dict) else {}
        re_val = str(extra_body.get("reasoning_effort") or "").strip().lower()
        if re_val not in ALLOWED_REASONING_EFFORTS:
            re_val = ""
        channels_out[brain] = {
            "model": str(ch.get("model", d_model)).strip() or d_model,
            "fallback_model": str(ch.get("fallback_model") or d_fb or "").strip(),
            "temperature": round(float(ch.get("temperature", d_temp)), 2),
            "max_tokens": int(ch.get("max_tokens", d_max)),
            "reasoning_effort": re_val,
        }

    media_cfg = raw_channels.get("media") or {}
    voice_mode = str(media_cfg.get("voice_mode", "accent_only")).strip()
    if voice_mode not in ALLOWED_VOICE_MODES:
        voice_mode = "accent_only"

    platform_cfg = raw.get("platform_defaults") or {}
    behavior_out = {
        "voice_mode": voice_mode,
        "proactive_bubble_enabled": bool(platform_cfg.get("proactive_bubble_enabled", False)),
        "proactive_min_energy": round(float(platform_cfg.get("proactive_min_energy", 65.0)), 1),
        "proactive_min_battery": round(float(platform_cfg.get("proactive_min_battery", 60.0)), 1),
        "proactive_min_idle_minutes": int(platform_cfg.get("proactive_min_idle_minutes", 45)),
        "proactive_cold_cooldown_hours": round(
            float(platform_cfg.get("proactive_cold_cooldown_hours", 12.0)), 1
        ),
        "surf_feeds": parse_surf_feeds_from_raw(raw, fallback_surf_feeds=fallback_surf_feeds),
    }

    return {
        "persona": {
            "name": name,
            "self_aliases": self_aliases,
            "anchors": anchors,
        },
        "channels": channels_out,
        "behavior": behavior_out,
        "model_presets": list(MODEL_PRESETS),
        "surf_feed_presets": [dict(p) for p in SURF_FEED_PRESETS],
    }


def write_editable_config(
    models_yaml_path: Path,
    patch_data: dict[str, Any],
    *,
    fallback_surf_feeds: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Validate patch, create .bak backup, atomically update models.yaml, and return fresh snapshot."""
    if not isinstance(patch_data, dict) or not patch_data:
        raise ConfigValidationError("请求体不能为空")

    try:
        validated = ConsoleConfigPatch.model_validate(patch_data)
    except ValidationError as exc:
        raise ConfigValidationError(_format_pydantic_error(exc)) from exc

    if validated.persona is None and validated.channels is None and validated.behavior is None:
        raise ConfigValidationError("未提供任何可修改的配置项")

    raw: dict[str, Any] = {}
    if models_yaml_path.exists():
        raw = yaml.safe_load(models_yaml_path.read_text(encoding="utf-8")) or {}

    if validated.persona is not None:
        raw["persona"] = {
            "name": validated.persona.name,
            "self_aliases": list(validated.persona.self_aliases),
            "anchors": list(validated.persona.anchors),
        }

    if validated.channels is not None:
        raw_channels = raw.setdefault("channels", {})
        for brain in BRAIN_CHANNELS:
            ch_patch: ChannelConfigPayload | None = getattr(validated.channels, brain)
            if ch_patch is None:
                continue
            existing = dict(raw_channels.get(brain) or {})
            existing.setdefault("provider", "openai_compat")
            existing["model"] = ch_patch.model
            if ch_patch.fallback_model:
                existing["fallback_model"] = ch_patch.fallback_model
            else:
                existing.pop("fallback_model", None)
            existing["temperature"] = ch_patch.temperature
            existing["max_tokens"] = ch_patch.max_tokens

            extra_body = dict(existing.get("extra_body") or {}) if isinstance(existing.get("extra_body"), dict) else {}
            if ch_patch.reasoning_effort:
                extra_body["reasoning_effort"] = ch_patch.reasoning_effort
                existing["extra_body"] = extra_body
            else:
                extra_body.pop("reasoning_effort", None)
                if extra_body:
                    existing["extra_body"] = extra_body
                else:
                    existing.pop("extra_body", None)

            raw_channels[brain] = existing

    if validated.behavior is not None:
        raw_channels = raw.setdefault("channels", {})
        media_cfg = dict(raw_channels.get("media") or {})
        media_cfg["voice_mode"] = validated.behavior.voice_mode
        raw_channels["media"] = media_cfg

        platform_cfg = dict(raw.get("platform_defaults") or {})
        platform_cfg["proactive_bubble_enabled"] = validated.behavior.proactive_bubble_enabled
        platform_cfg["proactive_min_energy"] = validated.behavior.proactive_min_energy
        platform_cfg["proactive_min_battery"] = validated.behavior.proactive_min_battery
        platform_cfg["proactive_min_idle_minutes"] = validated.behavior.proactive_min_idle_minutes
        platform_cfg["proactive_cold_cooldown_hours"] = validated.behavior.proactive_cold_cooldown_hours
        platform_cfg["surf_feeds"] = [
            {"name": f.name, "url": f.url} for f in validated.behavior.surf_feeds
        ]
        raw["platform_defaults"] = platform_cfg

    serialized = yaml.safe_dump(
        raw,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
    # Sanity-check parse before touching disk
    yaml.safe_load(serialized)

    models_yaml_path.parent.mkdir(parents=True, exist_ok=True)
    if models_yaml_path.exists():
        bak_path = models_yaml_path.with_name(models_yaml_path.name + ".bak")
        shutil.copy2(models_yaml_path, bak_path)

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{models_yaml_path.name}.",
        suffix=".tmp",
        dir=str(models_yaml_path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, models_yaml_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return read_editable_config(
        models_yaml_path,
        fallback_surf_feeds=fallback_surf_feeds,
    )
