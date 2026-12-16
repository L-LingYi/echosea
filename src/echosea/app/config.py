"""Runtime configuration loader merging config/models.yaml with environment variables."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from echosea.app.config_store import parse_surf_feeds_from_raw


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_feed_urls(raw: str) -> dict[str, str]:
    feeds: dict[str, str] = {}
    for item in raw.split(","):
        part = item.strip()
        if not part:
            continue
        if "=" in part:
            name, url = part.split("=", 1)
            feeds[name.strip()] = url.strip()
        else:
            feeds[f"feed_{len(feeds) + 1}"] = part
    return feeds


@dataclass
class RuntimeConfig:
    models_yaml_path: Path
    identities_yaml_path: Path
    migrations_sql_path: Path
    prompts_dir: Path
    migrations_dir: Path = Path("deploy/migrations")
    web_dist_dir: Path = Path("web/dist")
    pg_dsn: str = ""
    redis_url: str = ""
    redis_db: int = 3
    redis_prefix: str = "es3:"
    snowluma_http_url: str = "http://127.0.0.1:3000"
    snowluma_ws_url: str = "ws://127.0.0.1:3001"
    snowluma_access_token: str = ""
    snowluma_http_access_token: str = ""
    shadow_mode: bool = False
    qzone_enabled: bool = False
    sticker_dir: Path = Path("data/stickers")
    sticker_max_items: int = 300
    voice_mode: str = "accent_only"
    tts_resource_id: str = "seed-icl-2.0"
    health_host: str = "127.0.0.1"
    health_port: int = 8093
    ui_token: str = ""
    log_level: str = "INFO"
    feedback_delay_seconds: float = 240.0
    surf_interval_seconds: float = 2700.0
    surf_feeds: dict[str, str] = field(default_factory=dict)
    search_strategy: str = "tavily_first"
    persona_name: str = "小呆呆"
    self_aliases: list[str] = field(default_factory=lambda: ["小呆呆", "呆呆"])
    persona_anchors: list[str] = field(default_factory=list)
    proactive_bubble_enabled: bool = False
    proactive_check_interval_seconds: float = 1800.0
    proactive_min_energy: float = 65.0
    proactive_min_battery: float = 60.0
    proactive_min_idle_minutes: float = 45.0
    proactive_cold_cooldown_hours: float = 12.0
    auto_approve_proposals: bool = True
    circadian_cfg: dict[str, Any] = field(default_factory=dict)
    qq_guard_cfg: dict[str, Any] = field(default_factory=dict)
    raw_models_cfg: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, repo_root: Path | None = None) -> "RuntimeConfig":
        candidate = repo_root or Path(__file__).resolve().parents[3]
        root = candidate if (candidate / "config" / "models.yaml").exists() else Path.cwd()
        models_path = Path(os.getenv("ECHOSEA_MODELS_YAML", str(root / "config" / "models.yaml")))
        identities_path = Path(
            os.getenv("ECHOSEA_IDENTITIES_YAML", str(root / "config" / "identities.yaml"))
        )
        migrations_dir = root / "deploy" / "migrations"
        migrations_path = migrations_dir / "001_init.sql"
        prompts_dir = root / "config" / "prompts"
        web_dist_dir = Path(os.getenv("ECHOSEA_WEB_DIST_DIR", str(root / "web" / "dist")))

        raw: dict[str, Any] = {}
        if models_path.exists():
            raw = yaml.safe_load(models_path.read_text(encoding="utf-8")) or {}

        storage_cfg = raw.get("storage") or {}
        platform_cfg = raw.get("platform_defaults") or {}
        media_cfg = (raw.get("channels") or {}).get("media") or {}
        persona_cfg = raw.get("persona") or {}

        persona_name = str(persona_cfg.get("name", "小呆呆")).strip() or "小呆呆"
        raw_aliases = persona_cfg.get("self_aliases")
        self_aliases = (
            [str(a).strip() for a in raw_aliases if str(a).strip()]
            if isinstance(raw_aliases, list) and raw_aliases
            else [persona_name]
        )
        raw_anchors = persona_cfg.get("anchors")
        persona_anchors = (
            [str(a).strip() for a in raw_anchors if str(a).strip()]
            if isinstance(raw_anchors, list)
            else []
        )

        pg_dsn_env = str(storage_cfg.get("pg_dsn_env", "ECHOSEA_V3_PG_DSN"))
        redis_url_env = str(storage_cfg.get("redis_url_env", "ECHOSEA_V3_REDIS_URL"))

        return cls(
            models_yaml_path=models_path,
            identities_yaml_path=identities_path,
            migrations_sql_path=migrations_path,
            migrations_dir=migrations_dir,
            prompts_dir=prompts_dir,
            web_dist_dir=web_dist_dir,
            pg_dsn=os.getenv(pg_dsn_env, "").strip(),
            redis_url=os.getenv(redis_url_env, "").strip(),
            redis_db=int(os.getenv("ECHOSEA_V3_REDIS_DB", str(storage_cfg.get("redis_db", 3)))),
            redis_prefix=str(storage_cfg.get("redis_prefix", "es3:")),
            snowluma_http_url=(os.getenv("SNOWLUMA_HTTP_URL") or os.getenv("SNOWLUM_HTTP_URL") or "http://snowluma:3000").strip(),
            snowluma_ws_url=(os.getenv("SNOWLUMA_WS_URL") or os.getenv("SNOWLUM_WS_URL") or "ws://snowluma:3001/").strip(),
            snowluma_access_token=(os.getenv("SNOWLUMA_ACCESS_TOKEN") or os.getenv("SNOWLUM_ACCESS_TOKEN") or "").strip(),
            snowluma_http_access_token=(os.getenv("SNOWLUMA_HTTP_ACCESS_TOKEN") or os.getenv("SNOWLUM_HTTP_ACCESS_TOKEN") or "").strip(),
            shadow_mode=_env_bool("ECHOSEA_SHADOW_MODE", bool(platform_cfg.get("shadow_mode", False))),
            qzone_enabled=_env_bool("ECHOSEA_QZONE_ENABLED", bool(platform_cfg.get("qzone_enabled", False))),
            sticker_dir=Path(os.getenv("ECHOSEA_STICKER_DIR", str(platform_cfg.get("sticker_dir", "data/stickers")))),
            sticker_max_items=int(platform_cfg.get("sticker_max_items", 300)),
            voice_mode=str(media_cfg.get("voice_mode", "accent_only")),
            tts_resource_id=str(media_cfg.get("tts_resource_id", "seed-icl-2.0")),
            health_host=os.getenv("ECHOSEA_HEALTH_HOST", "127.0.0.1").strip(),
            health_port=int(os.getenv("ECHOSEA_HEALTH_PORT", "8093")),
            ui_token=os.getenv("ECHOSEA_UI_TOKEN", "").strip(),
            log_level=os.getenv("ECHOSEA_LOG_LEVEL", "INFO").strip().upper(),
            feedback_delay_seconds=float(os.getenv("ECHOSEA_FEEDBACK_DELAY_SECONDS", "240")),
            surf_interval_seconds=float(os.getenv("ECHOSEA_SURF_INTERVAL_SECONDS", "2700")),
            surf_feeds={
                item["name"]: item["url"]
                for item in parse_surf_feeds_from_raw(
                    raw,
                    fallback_surf_feeds=_parse_feed_urls(os.getenv("ECHOSEA_SURF_FEEDS", "")),
                )
            },
            search_strategy=str(platform_cfg.get("search_strategy", "tavily_first")).strip() or "tavily_first",
            persona_name=persona_name,
            self_aliases=self_aliases,
            persona_anchors=persona_anchors,
            proactive_bubble_enabled=_env_bool(
                "ECHOSEA_PROACTIVE_BUBBLE_ENABLED",
                bool(platform_cfg.get("proactive_bubble_enabled", False)),
            ),
            proactive_check_interval_seconds=float(
                platform_cfg.get("proactive_check_interval_seconds", 1800.0)
            ),
            proactive_min_energy=float(platform_cfg.get("proactive_min_energy", 65.0)),
            proactive_min_battery=float(platform_cfg.get("proactive_min_battery", 60.0)),
            proactive_min_idle_minutes=float(platform_cfg.get("proactive_min_idle_minutes", 45.0)),
            proactive_cold_cooldown_hours=float(
                platform_cfg.get("proactive_cold_cooldown_hours", 12.0)
            ),
            auto_approve_proposals=_env_bool(
                "ECHOSEA_AUTO_APPROVE_PROPOSALS",
                bool(platform_cfg.get("auto_approve_proposals", True)),
            ),
            circadian_cfg=dict(raw.get("circadian") or {}),
            qq_guard_cfg=dict(raw.get("qq_guard") or {}),
            raw_models_cfg=raw,
        )
