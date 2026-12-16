"""Lightweight, cached, desensitized runtime somatic sense (`system_sense`).

Periodically samples host/container health, uptime, OneBot WS reconnects, and
recent LLM latency/timeouts/fallbacks, then translates them into a single short
natural-language bodily feeling with ZERO raw numbers, percentages, MB/GB,
milliseconds, container names, or error stack traces.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
import os

from echosea.ports.clock import Clock


@dataclass(frozen=True)
class SystemMetricsSnapshot:
    """Internal raw health snapshot (never injected verbatim into LLM prompts)."""

    sampled_at: datetime
    cpu_load_ratio: float | None = None
    mem_used_ratio: float | None = None
    uptime_seconds: float = 3600.0
    ws_connected: bool = True
    recent_ws_reconnects: int = 0
    last_ws_reconnect_age_seconds: float | None = None
    avg_llm_latency_ms: float = 0.0
    recent_timeouts: int = 0
    recent_fallbacks: int = 0


def read_host_load_and_mem() -> tuple[float | None, float | None]:
    """Read normalized CPU load ratio and memory usage ratio silently; returns (None, None) on failure."""
    cpu_ratio: float | None = None
    mem_ratio: float | None = None

    # 1. Prefer low-overhead Linux /proc files inside container
    try:
        loadavg_path = Path("/proc/loadavg")
        if loadavg_path.is_file():
            first_token = loadavg_path.read_text(encoding="utf-8").split()[0]
            load_1m = float(first_token)
            cpus = max(1, os.cpu_count() or 1)
            cpu_ratio = max(0.0, load_1m / float(cpus))
    except Exception:
        cpu_ratio = None

    try:
        meminfo_path = Path("/proc/meminfo")
        if meminfo_path.is_file():
            total_kb = 0.0
            avail_kb = 0.0
            for line in meminfo_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    total_kb = float(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    avail_kb = float(line.split()[1])
            if total_kb > 0 and avail_kb >= 0:
                mem_ratio = max(0.0, min(1.0, (total_kb - avail_kb) / total_kb))
    except Exception:
        mem_ratio = None

    # 2. Optional psutil fallback if /proc unavailable (e.g., Windows dev host)
    if cpu_ratio is None or mem_ratio is None:
        try:
            import psutil  # type: ignore[import-not-found]

            if cpu_ratio is None:
                cpu_ratio = max(0.0, float(psutil.cpu_percent(interval=None)) / 100.0)
            if mem_ratio is None:
                mem_ratio = max(0.0, min(1.0, float(psutil.virtual_memory().percent) / 100.0))
        except Exception:
            pass

    return cpu_ratio, mem_ratio


def translate_metrics_to_feeling(
    snap: SystemMetricsSnapshot, *, include_calm: bool = False
) -> str:
    """Translate raw runtime metrics into a single desensitized somatic phrase."""
    if not snap.ws_connected:
        return "信号有点断断续续的，差点没听清"

    if (
        snap.recent_ws_reconnects >= 1
        and snap.last_ws_reconnect_age_seconds is not None
        and snap.last_ws_reconnect_age_seconds <= 300.0
    ):
        return "刚才恍惚断片了一瞬，刚回过神"

    if snap.uptime_seconds < 180.0:
        return "刚醒过来不久，还在慢慢缓神"

    high_cpu = snap.cpu_load_ratio is not None and snap.cpu_load_ratio >= 0.85
    high_mem = snap.mem_used_ratio is not None and snap.mem_used_ratio >= 0.88
    heavy_llm_strain = (
        snap.recent_timeouts >= 2
        or snap.recent_fallbacks >= 2
        or snap.avg_llm_latency_ms >= 12000.0
    )
    if high_cpu or high_mem or heavy_llm_strain:
        return "今天脑子有点发沉、转得慢"

    mild_cpu = snap.cpu_load_ratio is not None and snap.cpu_load_ratio >= 0.65
    mild_llm_strain = (
        snap.recent_timeouts >= 1
        or snap.recent_fallbacks >= 1
        or snap.avg_llm_latency_ms >= 6500.0
    )
    if mild_cpu or mild_llm_strain:
        return "稍微有点犯懒，反应比平时慢半拍"

    return "状态轻快平稳" if include_calm else ""


class SystemSense:
    """Cached, low-overhead somatic state sampler for EchoSea runtime."""

    def __init__(
        self,
        *,
        clock: Clock,
        gateway: Any | None = None,
        router: Any | None = None,
        started_at: datetime | None = None,
        cache_ttl_seconds: float = 45.0,
        host_sampler: Callable[[], tuple[float | None, float | None]] | None = None,
    ) -> None:
        self._clock = clock
        self._gateway = gateway
        self._router = router
        self._started_at = started_at or clock.now()
        self._cache_ttl_seconds = max(5.0, float(cache_ttl_seconds))
        self._host_sampler = host_sampler or read_host_load_and_mem
        self._cached: SystemMetricsSnapshot | None = None

    def set_started_at(self, started_at: datetime) -> None:
        self._started_at = started_at
        self._cached = None

    def invalidate_cache(self) -> None:
        self._cached = None

    def sample(
        self, now: datetime | None = None, *, force: bool = False
    ) -> SystemMetricsSnapshot:
        ts = now or self._clock.now()
        if (
            not force
            and self._cached is not None
            and abs((ts - self._cached.sampled_at).total_seconds())
            < self._cache_ttl_seconds
        ):
            return self._cached

        try:
            cpu_ratio, mem_ratio = self._host_sampler()
        except Exception:
            cpu_ratio, mem_ratio = None, None

        uptime_sec = max(0.0, (ts - self._started_at).total_seconds())

        ws_connected = True
        recent_reconnects = 0
        last_reconnect_age: float | None = None
        if self._gateway is not None:
            if hasattr(self._gateway, "ws_connected"):
                ws_connected = bool(getattr(self._gateway, "ws_connected"))
            rec_fn = getattr(self._gateway, "recent_reconnects", None)
            if callable(rec_fn):
                try:
                    recent_reconnects, last_reconnect_age = rec_fn(ts)
                except Exception:
                    recent_reconnects, last_reconnect_age = 0, None

        avg_latency = 0.0
        timeouts = 0
        fallbacks = 0
        if self._router is not None:
            health_fn = getattr(self._router, "recent_health_metrics", None)
            if callable(health_fn):
                try:
                    stats = health_fn() or {}
                    avg_latency = float(stats.get("avg_latency_ms", 0.0) or 0.0)
                    timeouts = int(stats.get("timeouts", 0) or 0)
                    fallbacks = int(stats.get("fallbacks", 0) or 0)
                except Exception:
                    avg_latency, timeouts, fallbacks = 0.0, 0, 0

        snap = SystemMetricsSnapshot(
            sampled_at=ts,
            cpu_load_ratio=cpu_ratio,
            mem_used_ratio=mem_ratio,
            uptime_seconds=uptime_sec,
            ws_connected=ws_connected,
            recent_ws_reconnects=recent_reconnects,
            last_ws_reconnect_age_seconds=last_reconnect_age,
            avg_llm_latency_ms=avg_latency,
            recent_timeouts=timeouts,
            recent_fallbacks=fallbacks,
        )
        self._cached = snap
        return snap

    def describe_feeling(
        self,
        now: datetime | None = None,
        *,
        force: bool = False,
        include_calm: bool = False,
    ) -> str:
        snap = self.sample(now, force=force)
        return translate_metrics_to_feeling(snap, include_calm=include_calm)
