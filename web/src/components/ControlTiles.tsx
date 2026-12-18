import { motion } from "framer-motion";
import {
  ChevronRight,
  Compass,
  Cpu,
  EyeOff,
  Images,
  Loader2,
  Mic,
  MoonStar,
  Radio,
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

  const tokenTotal = runtime?.token_usage?.total;
  const totalTokens = tokenTotal?.total_tokens ?? 0;
  const promptTokens = tokenTotal?.prompt_tokens ?? 0;
  const completionTokens = tokenTotal?.completion_tokens ?? 0;
  const cachedTokens = tokenTotal?.cached_tokens ?? 0;
  const requests = tokenTotal?.requests ?? 0;
  const cacheRate =
    promptTokens > 0 ? Math.round((cachedTokens / promptTokens) * 100) : 0;

  return (
    <section aria-label="快捷控制中心" className="grid grid-cols-2 gap-3">
      {/* Tile 1: SnowLuma Gateway Status & Uptime */}
      <div className="card-surface flex min-h-[108px] flex-col justify-between rounded-card p-4">
        <div className="flex items-center justify-between">
          <div
            className={`flex h-9 w-9 items-center justify-center rounded-full ${
              wsConnected
                ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                : "bg-rose-500/15 text-rose-600 dark:text-rose-400"
            }`}
          >
            <Radio className="h-[18px] w-[18px]" />
          </div>
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
              wsConnected
                ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300"
                : "bg-rose-500/12 text-rose-700 dark:text-rose-300"
            }`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                wsConnected ? "bg-emerald-500 animate-pulse" : "bg-rose-500"
              }`}
            />
            {wsConnected ? "在线" : "离线"}
          </span>
        </div>
        <div className="mt-3">
          <div className="text-[14px] font-semibold text-zinc-900 dark:text-zinc-50">
            SnowLuma
          </div>
          <div className="mt-0.5 tabular-nums text-[12px] text-zinc-500 dark:text-zinc-400">
            已运行 {runtime ? formatUptime(runtime.uptime_seconds) : "--"}
          </div>
        </div>
      </div>

      {/* Tile 2: Shadow Mode One-Tap Hot Toggle */}
      <motion.button
        type="button"
        whileTap={{ scale: 0.97 }}
        transition={{ type: "spring", stiffness: 360, damping: 32 }}
        disabled={!runtime || busyKey === "shadow_mode"}
        onClick={onToggleShadow}
        className={`flex min-h-[108px] flex-col justify-between rounded-card p-4 text-left transition ${
          shadowMode
            ? "bg-indigo-600 text-white shadow-md shadow-indigo-500/20 dark:bg-indigo-500"
            : "card-surface text-zinc-900 hover:border-black/[0.1] dark:text-zinc-50 dark:hover:border-white/[0.12]"
        }`}
      >
        <div className="flex w-full items-center justify-between">
          <div
            className={`flex h-9 w-9 items-center justify-center rounded-full ${
              shadowMode
                ? "bg-white/20 text-white"
                : "bg-zinc-900/[0.06] text-zinc-700 dark:bg-white/[0.09] dark:text-zinc-200"
            }`}
          >
            {busyKey === "shadow_mode" ? (
              <Loader2 className="h-[18px] w-[18px] animate-spin" />
            ) : shadowMode ? (
              <EyeOff className="h-[18px] w-[18px]" />
            ) : (
              <Volume2 className="h-[18px] w-[18px]" />
            )}
          </div>
          <span
            className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
              shadowMode
                ? "bg-white/20 text-white"
                : "bg-black/[0.05] text-zinc-500 dark:bg-white/[0.08] dark:text-zinc-400"
            }`}
          >
            {shadowMode ? "已开启" : "已关闭"}
          </span>
        </div>
        <div className="mt-3">
          <div className="text-[14px] font-semibold">Shadow 静音</div>
          <div
            className={`mt-0.5 text-[12px] ${
              shadowMode
                ? "text-indigo-100"
                : "text-zinc-500 dark:text-zinc-400"
            }`}
          >
            {shadowMode ? "仅思考不发言" : "正常对外发声"}
          </div>
        </div>
      </motion.button>

      {/* Tile 3: Manual Surf */}
      <motion.button
        type="button"
        whileTap={{ scale: 0.97 }}
        transition={{ type: "spring", stiffness: 360, damping: 32 }}
        disabled={!runtime || busyKey === "surf"}
        onClick={onTriggerSurf}
        className="card-surface flex min-h-[108px] flex-col justify-between rounded-card p-4 text-left transition hover:border-black/[0.1] disabled:opacity-70 dark:hover:border-white/[0.12]"
      >
        <div className="flex w-full items-center justify-between gap-1">
          <div className="flex h-9 w-9 items-center justify-center rounded-full bg-sky-500/15 text-sky-600 dark:text-sky-400">
            {busyKey === "surf" ? (
              <Loader2 className="h-[18px] w-[18px] animate-spin" />
            ) : (
              <Compass className="h-[18px] w-[18px]" />
            )}
          </div>
          <div className="flex items-center gap-1 text-[11px] text-zinc-500 dark:text-zinc-400">
            <span
              title="今日语音字数"
              className="inline-flex items-center gap-0.5 tabular-nums rounded-full bg-black/[0.04] px-2 py-0.5 dark:bg-white/[0.07]"
            >
              <Mic className="h-3 w-3" />
              {runtime?.tts_chars ?? 0}
            </span>
            <span
              title="表情包库存"
              className="inline-flex items-center gap-0.5 tabular-nums rounded-full bg-black/[0.04] px-2 py-0.5 dark:bg-white/[0.07]"
            >
              <Images className="h-3 w-3" />
              {runtime?.sticker_count ?? 0}
            </span>
          </div>
        </div>
        <div className="mt-3">
          <div className="text-[14px] font-semibold text-zinc-900 dark:text-zinc-50">
            {busyKey === "surf" ? "正在冲浪…" : "手动冲浪"}
          </div>
          <div className="mt-0.5 truncate text-[12px] text-zinc-500 dark:text-zinc-400">
            {surfFeedback || "点击消化最新见闻"}
          </div>
        </div>
      </motion.button>

      {/* Tile 4: Manual Dream Consolidation */}
      <motion.button
        type="button"
        whileTap={{ scale: 0.97 }}
        transition={{ type: "spring", stiffness: 360, damping: 32 }}
        disabled={!runtime || busyKey === "dream"}
        onClick={onTriggerDream}
        className="card-surface flex min-h-[108px] flex-col justify-between rounded-card p-4 text-left transition hover:border-black/[0.1] disabled:opacity-70 dark:hover:border-white/[0.12]"
      >
        <div className="flex w-full items-center justify-between gap-1">
          <div className="flex h-9 w-9 items-center justify-center rounded-full bg-indigo-500/15 text-indigo-600 dark:text-indigo-400">
            {busyKey === "dream" ? (
              <Loader2 className="h-[18px] w-[18px] animate-spin" />
            ) : (
              <MoonStar className="h-[18px] w-[18px]" />
            )}
          </div>
          <span className="rounded-full bg-black/[0.045] px-2 py-0.5 text-[10.5px] font-medium text-zinc-500 dark:bg-white/[0.07] dark:text-zinc-400">
            记忆沉淀
          </span>
        </div>
        <div className="mt-3">
          <div className="text-[14px] font-semibold text-zinc-900 dark:text-zinc-50">
            {busyKey === "dream" ? "正在做梦…" : "手动做梦"}
          </div>
          <div className="mt-0.5 truncate text-[12px] text-zinc-500 dark:text-zinc-400">
            {dreamFeedback || "立刻归档画像与群梗"}
          </div>
        </div>
      </motion.button>

      {/* Tile 5: More Switches Strip */}
      <motion.button
        type="button"
        whileTap={{ scale: 0.985 }}
        transition={{ type: "spring", stiffness: 360, damping: 32 }}
        onClick={onOpenMoreSwitches}
        className="card-surface col-span-2 flex items-center justify-between gap-3 rounded-card px-4 py-3 text-left transition hover:border-black/[0.1] dark:hover:border-white/[0.12]"
      >
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-amber-500/15 text-amber-600 dark:text-amber-400">
            <SlidersHorizontal className="h-[18px] w-[18px]" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-[13.5px] font-semibold text-zinc-900 dark:text-zinc-50">
                运行策略开关
              </span>
              <span className="tabular-nums rounded-full bg-black/[0.05] px-2 py-0.5 text-[11px] font-medium text-zinc-600 dark:bg-white/[0.08] dark:text-zinc-300">
                {activeExtraCount} / 3 开启
              </span>
            </div>
            <div className="mt-0.5 truncate text-[11.5px] text-zinc-500 dark:text-zinc-400">
              防刷屏保险丝 · QQ 空间 · 克制主动冒泡
            </div>
          </div>
        </div>
        <ChevronRight className="h-4 w-4 shrink-0 text-zinc-400 dark:text-zinc-500" />
      </motion.button>

      {/* Tile 6: Today's Token Usage -> Tap to Expand Brain Breakdown Sheet */}
      <motion.button
        type="button"
        whileTap={{ scale: 0.985 }}
        transition={{ type: "spring", stiffness: 360, damping: 32 }}
        onClick={onOpenTokenDetails}
        className="card-surface col-span-2 flex items-center justify-between gap-3 rounded-card px-4 py-3.5 text-left transition hover:border-black/[0.1] dark:hover:border-white/[0.12]"
      >
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-violet-500/14 text-violet-600 dark:text-violet-400">
            <Cpu className="h-[18px] w-[18px]" />
          </div>
          <div className="min-w-0">
            <div className="flex items-baseline gap-2">
              <span className="text-[13px] font-semibold text-zinc-900 dark:text-zinc-50">
                今日 Token
              </span>
              <span className="tabular-nums text-[16px] font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
                {formatCompactTokens(totalTokens)}
              </span>
              <span className="tabular-nums text-[11px] text-zinc-400 dark:text-zinc-500">
                {requests} 次请求
              </span>
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 tabular-nums text-[11px] text-zinc-500 dark:text-zinc-400">
              <span>入 {formatCompactTokens(promptTokens)}</span>
              <span>出 {formatCompactTokens(completionTokens)}</span>
              <span className="text-emerald-600 dark:text-emerald-400">
                缓存 {formatCompactTokens(cachedTokens)}
                {promptTokens > 0 ? ` (${cacheRate}%)` : ""}
              </span>
            </div>
          </div>
        </div>

        <ChevronRight className="h-4 w-4 shrink-0 text-zinc-400 dark:text-zinc-500" />
      </motion.button>
    </section>
  );
}
