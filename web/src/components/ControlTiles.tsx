import { useState } from "react";
import {
  ChevronRight,
  Compass,
  Cpu,
  EyeOff,
  Images,
  Loader2,
  Mic,
  MoonStar,
  ChevronDown,
  SlidersHorizontal,
  Volume2,
} from "lucide-react";
import type { RuntimeStatus } from "../types/console";

interface ControlTilesProps {
  runtime: RuntimeStatus | null;
  busyKey: string | null;
  surfFeedback: string | null;
  dreamFeedback: string | null;
  onToggleShadow: () => void;
  onOpenMoreSwitches: () => void;
  onOpenTokenDetails: () => void;
  onTriggerSurf: () => void;
  onTriggerDream: () => void;
}

function formatUptime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "刚启动";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d > 0) return `${d}天 ${h}小时`;
  if (h > 0) return `${h}小时 ${m}分`;
  if (m > 0) return `${m} 分钟`;
  return `${Math.floor(seconds)} 秒`;
}

export function formatCompactTokens(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0";
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 10_000) return `${(value / 1_000).toFixed(1)}k`;
  return value.toLocaleString("en-US");
}

export function ControlTiles({
  runtime,
  busyKey,
  surfFeedback,
  dreamFeedback,
  onToggleShadow,
  onOpenMoreSwitches,
  onOpenTokenDetails,
  onTriggerSurf,
  onTriggerDream,
}: ControlTilesProps) {
  const wsConnected = runtime?.ws_connected ?? false;
  const shadowMode = runtime?.shadow_mode ?? false;
  const activeExtraCount = [
    runtime?.qq_guard_enabled,
    runtime?.qzone_enabled,
    runtime?.proactive_bubble_enabled,
  ].filter(Boolean).length;

  const [expanded, setExpanded] = useState(false);
  const usage = runtime?.token_usage?.total;
  const blocked = !runtime || busyKey !== null;
  const row =
    "flex min-h-[60px] w-full items-center gap-3 py-2.5 text-left text-sm font-medium transition hover:text-blue-600 dark:hover:text-blue-400 disabled:opacity-60";
  const secondary = "ml-auto text-xs font-normal text-zinc-500 dark:text-zinc-400";
  const tile =
    "flex min-w-0 flex-col items-start gap-2 rounded-[16px] bg-zinc-500/[0.07] p-3.5 text-left text-sm font-medium transition hover:bg-blue-500/10 disabled:opacity-60";
  const SoundIcon = shadowMode ? EyeOff : Volume2;
  return (
    <section aria-label="快捷控制中心" className="card-surface rounded-card px-4 sm:px-5">
      <button
        type="button"
        aria-expanded={expanded}
        aria-controls="quick-controls"
        onClick={() => setExpanded(!expanded)}
        className="flex min-h-14 w-full items-center justify-between gap-2 lg:hidden"
      >
        <span className="flex items-center gap-2 text-sm font-semibold">
          <SlidersHorizontal size={17} className="text-blue-500" />
          快捷控制
        </span>
        <span className="ml-auto flex items-center gap-1.5 text-xs text-zinc-500 dark:text-zinc-400">
          <span
            className={`h-2 w-2 rounded-full ${!runtime ? "bg-zinc-400" : wsConnected ? "bg-emerald-500" : "bg-rose-500"}`}
          />
          {!runtime ? "同步中" : !wsConnected ? "网关离线" : shadowMode ? "静音观察" : "网关在线"}
        </span>
        <ChevronDown size={17} className={`text-zinc-500 transition ${expanded ? "rotate-180" : ""}`} />
      </button>
      <div id="quick-controls" className={expanded ? "block" : "hidden lg:block"}>
        <div className="flex min-h-14 items-center gap-2">
          <h2 className="hidden text-[16px] font-semibold lg:block">快捷控制</h2>
          <span className={secondary}>
            {runtime ? `已运行 ${formatUptime(runtime.uptime_seconds)}` : "正在同步"}
          </span>
        </div>
        <div className="grid grid-cols-2 gap-3 pb-2">
          <button type="button" className={tile} disabled={blocked} onClick={onTriggerSurf}>
            <span className="flex items-center gap-2">
              {busyKey === "surf" ? (
                <Loader2 size={18} className="animate-spin" />
              ) : (
                <Compass size={18} className="text-blue-500" />
              )}
              {busyKey === "surf" ? "正在冲浪…" : "手动冲浪"}
            </span>
            <span className="text-xs font-normal text-zinc-500 dark:text-zinc-400">
              {surfFeedback || "获取最新见闻"}
            </span>
          </button>
          <button type="button" className={tile} disabled={blocked} onClick={onTriggerDream}>
            <span className="flex items-center gap-2">
              {busyKey === "dream" ? (
                <Loader2 size={18} className="animate-spin" />
              ) : (
                <MoonStar size={18} className="text-indigo-500" />
              )}
              {busyKey === "dream" ? "正在做梦…" : "手动做梦"}
            </span>
            <span className="text-xs font-normal text-zinc-500 dark:text-zinc-400">
              {dreamFeedback || "整理记忆与群梗"}
            </span>
          </button>
        </div>
        <div className="divide-y divide-zinc-500/15">
          <button
            className={row}
            type="button"
            role="switch"
            aria-checked={shadowMode}
            disabled={blocked}
            onClick={onToggleShadow}
          >
            <SoundIcon size={19} className="shrink-0 text-blue-500" />
            <span>Shadow 静音</span>
            <span className={secondary}>{!runtime ? "—" : shadowMode ? "仅观察" : "允许发言"}</span>
            <span
              className={`flex h-7 w-12 shrink-0 items-center rounded-full px-[3px] transition ${shadowMode ? "bg-emerald-500" : "bg-zinc-300 dark:bg-zinc-600"}`}
            >
              <span
                className={`flex h-[22px] w-[22px] items-center justify-center rounded-full bg-white shadow transition-transform ${shadowMode ? "translate-x-5" : ""}`}
              >
                {busyKey === "shadow_mode" && (
                  <Loader2 size={14} className="animate-spin text-blue-500" />
                )}
              </span>
            </span>
          </button>
          <button className={row} type="button" disabled={!runtime} onClick={onOpenMoreSwitches}>
            <SlidersHorizontal size={19} className="text-orange-500" />
            <span>运行策略</span>
            <span className={secondary}>已开启 {activeExtraCount} / 3</span>
            <ChevronRight size={16} className="text-zinc-400" />
          </button>
          <button className={row} type="button" disabled={!runtime} onClick={onOpenTokenDetails}>
            <Cpu size={19} className="text-violet-500" />
            <span>今日 Token</span>
            <span className={secondary}>
              {usage ? `${formatCompactTokens(usage.total_tokens)} · ${usage.requests} 次` : "—"}
            </span>
            <ChevronRight size={16} className="text-zinc-400" />
          </button>
          <div className="flex flex-wrap items-center justify-between gap-2 py-4 text-xs tabular-nums text-zinc-500 dark:text-zinc-400">
            <span className="flex items-center gap-1.5">
              <Mic size={14} />
              今日语音 {runtime?.tts_chars ?? "—"} 字
            </span>
            <span className="flex items-center gap-1.5">
              <Images size={14} />
              表情包 {runtime?.sticker_count ?? "—"} 张
            </span>
          </div>
        </div>
      </div>
    </section>
  );
}
