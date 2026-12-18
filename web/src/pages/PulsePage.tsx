import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { motion } from "framer-motion";
import { Loader2, MessageSquareHeart, Shield, Sparkles } from "lucide-react";
import {
  ApiError,
  patchRuntime,
  triggerManualDream,
  triggerManualSurf,
} from "../api/client";
import { BottomSheet } from "../components/BottomSheet";
import { ControlTiles, formatCompactTokens } from "../components/ControlTiles";
import { ThoughtStream } from "../components/ThoughtStream";
import { VitalsCard } from "../components/VitalsCard";
import type { StreamStatus } from "../hooks/useConsoleStream";
import type {
  BrainTokenBucket,
  EnergyPoint,
  RuntimeStatus,
  StreamFeedItem,
} from "../types/console";

interface PulsePageProps {
  token: string;
  runtime: RuntimeStatus | null;
  feed: StreamFeedItem[];
  energyHistory: EnergyPoint[];
  streamStatus: StreamStatus;
  selectedChannelId: string;
  onSelectChannel: (channelId: string) => void;
  onRuntimeUpdated: (next: RuntimeStatus) => void;
  onUnauthorized: () => void;
}

interface SwitchRowProps {
  icon: typeof Shield;
  title: string;
  description: string;
  checked: boolean;
  busy: boolean;
  disabled: boolean;
  accentClass: string;
  onToggle: () => void;
}

const KNOWN_BRAIN_META: Array<{
  key: string;
  label: string;
  sublabel: string;
  barClass: string;
}> = [
  {
    key: "subconscious",
    label: "潜意识",
    sublabel: "subconscious · 读群与意图决策",
    barClass: "bg-sky-500",
  },
  {
    key: "main",
    label: "主脑",
    sublabel: "main · 对话气泡生成",
    barClass: "bg-violet-500",
  },
  {
    key: "dream",
    label: "做梦",
    sublabel: "dream · 夜间记忆沉淀",
    barClass: "bg-indigo-500",
  },
  {
    key: "vision",
    label: "视觉",
    sublabel: "vision · 按需看图与表情包标签",
    barClass: "bg-amber-500",
  },
];

const EMPTY_BUCKET: BrainTokenBucket = {
  prompt_tokens: 0,
  completion_tokens: 0,
  cached_tokens: 0,
  total_tokens: 0,
  requests: 0,
};

function SwitchRow({
  icon: Icon,
  title,
  description,
  checked,
  busy,
  disabled,
  accentClass,
  onToggle,
}: SwitchRowProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={onToggle}
      className="flex min-h-[64px] w-full items-center justify-between gap-3 rounded-[16px] bg-black/[0.03] px-4 py-3 text-left transition hover:bg-black/[0.05] disabled:opacity-60 dark:bg-white/[0.045] dark:hover:bg-white/[0.07]"
    >
      <div className="flex min-w-0 items-center gap-3">
        <div
          className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full ${accentClass}`}
        >
          {busy ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <Icon className="h-[18px] w-[18px]" />
          )}
        </div>
        <div className="min-w-0">
          <div className="text-[14px] font-semibold text-zinc-900 dark:text-zinc-50">
            {title}
          </div>
          <div className="mt-0.5 text-[12px] leading-snug text-zinc-500 dark:text-zinc-400">
            {description}
          </div>
        </div>
      </div>

      {/* Apple / HyperOS Capsule Switch */}
      <div
        className={`relative h-[30px] w-[52px] shrink-0 rounded-full p-[3px] transition-colors ${
          checked
            ? "bg-emerald-500"
            : "bg-zinc-300/90 dark:bg-zinc-700"
        }`}
      >
        <motion.span
          layout
          transition={{ type: "spring", stiffness: 360, damping: 32 }}
          className={`block h-6 w-6 rounded-full bg-white shadow-sm ${
            checked ? "ml-auto" : "mr-auto"
          }`}
        />
      </div>
    </button>
  );
}

export function PulsePage({
  token,
  runtime,
  feed,
  energyHistory,
  streamStatus,
  selectedChannelId,
  onSelectChannel,
  onRuntimeUpdated,
  onUnauthorized,
}: PulsePageProps) {
  const client = useQueryClient();
  const [sheetOpen, setSheetOpen] = useState(false);
  const [tokenSheetOpen, setTokenSheetOpen] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [surfFeedback, setSurfFeedback] = useState<string | null>(null);
  const [dreamFeedback, setDreamFeedback] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const handlePatch = async (
    key:
      | "shadow_mode"
      | "qq_guard_enabled"
      | "qzone_enabled"
      | "proactive_bubble_enabled",
    nextVal: boolean
  ) => {
    if (!runtime) return;
    setBusyKey(key);
    setErrorBanner(null);
    try {
      const updated = await patchRuntime(token, { [key]: nextVal });
      onRuntimeUpdated(updated);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setErrorBanner("开关同步失败，请稍后重试");
    } finally {
      setBusyKey(null);
    }
  };

  const handleSurf = async () => {
    setBusyKey("surf");
    setErrorBanner(null);
    try {
      const res = await triggerManualSurf(token, selectedChannelId || undefined);
      void client.invalidateQueries({ queryKey: ["evolution", "world"] });
      setSurfFeedback(
        res.count > 0 ? `已消化 ${res.count} 条新见闻` : "刚逛了一圈，暂无新梗"
      );
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setSurfFeedback("冲浪请求失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleDream = async () => {
    setBusyKey("dream");
    setErrorBanner(null);
    try {
      const res = await triggerManualDream(token, selectedChannelId || undefined);
      if (res.error) {
        setDreamFeedback("做梦引擎暂不可用");
      } else {
        void client.invalidateQueries();
        const ep = Number(res.episodes_created ?? 0);
        const prop = Number(res.proposals_created ?? 0);
        const ch = Number(res.channels_processed ?? 0);
        if (ep > 0 || prop > 0) {
          setDreamFeedback(`沉淀 ${ep} 记忆 · ${prop} 提案`);
        } else if (ch > 0) {
          setDreamFeedback(`已整理 ${ch} 个频道归档`);
        } else {
          setDreamFeedback("已完成一次梦境巡检");
        }
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setDreamFeedback("做梦触发失败");
    } finally {
      setBusyKey(null);
    }
  };

  const tokenUsage = runtime?.token_usage;
  const totalBucket = tokenUsage?.total ?? EMPTY_BUCKET;
  const totalCachePct =
    totalBucket.prompt_tokens > 0
      ? Math.round((totalBucket.cached_tokens / totalBucket.prompt_tokens) * 100)
      : 0;

  const brainRows = useMemo(() => {
    const knownKeys = new Set(KNOWN_BRAIN_META.map((b) => b.key));
    const extras = Object.keys(tokenUsage?.by_brain || {})
      .filter((k) => !knownKeys.has(k))
      .map((k) => ({
        key: k,
        label: k,
        sublabel: `${k} · 其他脑区调用`,
        barClass: "bg-teal-500",
      }));
    return [...KNOWN_BRAIN_META, ...extras];
  }, [tokenUsage]);

  return (
    <div className="space-y-4 lg:flex lg:min-h-0 lg:flex-1 lg:flex-col">
      {errorBanner && (
        <div className="rounded-inner bg-rose-500/12 px-4 py-2.5 text-[13px] text-rose-700 dark:text-rose-300">
          {errorBanner}
        </div>
      )}

      {/* Desktop panes share the available height, not a scroll position. */}
      <div className="grid grid-cols-1 gap-5 lg:min-h-0 lg:flex-1 lg:grid-rows-1 lg:grid-cols-[minmax(320px,0.86fr)_minmax(0,1.14fr)]">
        <div
          role="region"
          aria-label="生命体征与快捷控制"
          tabIndex={0}
          className="pulse-pane space-y-3 lg:space-y-4"
        >
          <VitalsCard
            runtime={runtime}
            energyHistory={energyHistory}
            selectedChannelId={selectedChannelId}
            onSelectChannel={onSelectChannel}
          />
          <ControlTiles
            runtime={runtime}
            busyKey={busyKey}
            surfFeedback={surfFeedback}
            dreamFeedback={dreamFeedback}
            onToggleShadow={() =>
              void handlePatch("shadow_mode", !(runtime?.shadow_mode ?? false))
            }
            onOpenMoreSwitches={() => setSheetOpen(true)}
            onOpenTokenDetails={() => setTokenSheetOpen(true)}
            onTriggerSurf={() => void handleSurf()}
            onTriggerDream={() => void handleDream()}
          />
        </div>

        <div role="region" aria-label="实时思维流" tabIndex={0} className="pulse-pane">
          <ThoughtStream items={feed} streamStatus={streamStatus} />
        </div>
      </div>

      {/* More Switches Bottom Sheet */}
      <BottomSheet
        open={sheetOpen}
        title="运行策略开关"
        subtitle="所有更改即时生效，无需重启服务"
        onClose={() => setSheetOpen(false)}
      >
        <div className="space-y-2.5">
          <SwitchRow
            icon={Shield}
            title="防刷屏宽松保险丝"
            description="qq_guard · 仅拦异常死循环，不影响正常连续互动"
            checked={runtime?.qq_guard_enabled ?? true}
            disabled={busyKey !== null}
            busy={busyKey === "qq_guard_enabled"}
            accentClass="bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
            onToggle={() =>
              void handlePatch(
                "qq_guard_enabled",
                !(runtime?.qq_guard_enabled ?? true)
              )
            }
          />

          <SwitchRow
            icon={Sparkles}
            title="QQ 空间动态互动"
            description="qzone · 允许浏览熟人空间并按心情点赞或发说说"
            checked={runtime?.qzone_enabled ?? false}
            disabled={busyKey !== null}
            busy={busyKey === "qzone_enabled"}
            accentClass="bg-sky-500/15 text-sky-600 dark:text-sky-400"
            onToggle={() =>
              void handlePatch(
                "qzone_enabled",
                !(runtime?.qzone_enabled ?? false)
              )
            }
          />

          <SwitchRow
            icon={MessageSquareHeart}
            title="克制主动冒泡"
            description="proactive_bubble · 仅高精力且有余韵/熟人见闻时冒泡，冷场自动退潮 12h"
            checked={runtime?.proactive_bubble_enabled ?? false}
            disabled={busyKey !== null}
            busy={busyKey === "proactive_bubble_enabled"}
            accentClass="bg-orange-500/15 text-orange-600 dark:text-orange-400"
            onToggle={() =>
              void handlePatch(
                "proactive_bubble_enabled",
                !(runtime?.proactive_bubble_enabled ?? false)
              )
            }
          />
        </div>
      </BottomSheet>

      {/* Daily Token Usage Breakdown Bottom Sheet */}
      <BottomSheet
        open={tokenSheetOpen}
        title="今日 Token 分布"
        subtitle={
          tokenUsage?.date
            ? `${tokenUsage.date} · 按自然日重置，重启容器保留当日累计`
            : "按自然日统计各脑区 Token 用量与缓存命中"
        }
        onClose={() => setTokenSheetOpen(false)}
      >
        <div className="space-y-4">
          {/* Summary 4-column Strip */}
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
            <div className="rounded-[14px] bg-black/[0.03] px-3 py-2.5 dark:bg-white/[0.045]">
              <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
                今日总计
              </div>
              <div className="mt-1 tabular-nums text-[18px] font-semibold text-zinc-900 dark:text-zinc-50">
                {formatCompactTokens(totalBucket.total_tokens)}
              </div>
              <div className="mt-0.5 tabular-nums text-[10px] text-zinc-400">
                {totalBucket.requests} 次请求
              </div>
            </div>
            <div className="rounded-[14px] bg-black/[0.03] px-3 py-2.5 dark:bg-white/[0.045]">
              <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
                输入 Prompt
              </div>
              <div className="mt-1 tabular-nums text-[18px] font-semibold text-zinc-900 dark:text-zinc-50">
                {formatCompactTokens(totalBucket.prompt_tokens)}
              </div>
            </div>
            <div className="rounded-[14px] bg-black/[0.03] px-3 py-2.5 dark:bg-white/[0.045]">
              <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
                输出 Completion
              </div>
              <div className="mt-1 tabular-nums text-[18px] font-semibold text-zinc-900 dark:text-zinc-50">
                {formatCompactTokens(totalBucket.completion_tokens)}
              </div>
            </div>
            <div className="rounded-[14px] bg-emerald-500/[0.08] px-3 py-2.5 dark:bg-emerald-500/[0.12]">
              <div className="text-[11px] text-emerald-700 dark:text-emerald-300">
                缓存命中
              </div>
              <div className="mt-1 tabular-nums text-[18px] font-semibold text-emerald-700 dark:text-emerald-300">
                {formatCompactTokens(totalBucket.cached_tokens)}
              </div>
              <div className="mt-0.5 tabular-nums text-[10px] text-emerald-600/80 dark:text-emerald-400/80">
                命中率 {totalCachePct}%
              </div>
            </div>
          </div>

          {/* Per-Brain Breakdown */}
          <div className="space-y-2.5">
            {brainRows.map((brain) => {
              const row = tokenUsage?.by_brain?.[brain.key] ?? EMPTY_BUCKET;
              const share =
                totalBucket.total_tokens > 0
                  ? Math.round((row.total_tokens / totalBucket.total_tokens) * 100)
                  : 0;
              return (
                <div
                  key={brain.key}
                  className="rounded-[16px] bg-black/[0.03] px-4 py-3 dark:bg-white/[0.045]"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <div className="text-[14px] font-semibold text-zinc-900 dark:text-zinc-50">
                        {brain.label}
                      </div>
                      <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
                        {brain.sublabel}
                      </div>
                    </div>
                    <div className="text-right tabular-nums">
                      <div className="text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                        {row.total_tokens.toLocaleString("en-US")}
                      </div>
                      <div className="text-[11px] text-zinc-400 dark:text-zinc-500">
                        {row.requests} 次 · {share}%
                      </div>
                    </div>
                  </div>

                  <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-black/[0.06] dark:bg-white/[0.08]">
                    <div
                      className={`h-full rounded-full transition-all ${brain.barClass}`}
                      style={{
                        width: `${Math.max(row.total_tokens > 0 ? 4 : 0, share)}%`,
                      }}
                    />
                  </div>

                  <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 tabular-nums text-[11px] text-zinc-500 dark:text-zinc-400">
                    <span>输入 {row.prompt_tokens.toLocaleString("en-US")}</span>
                    <span>输出 {row.completion_tokens.toLocaleString("en-US")}</span>
                    <span className="text-emerald-600 dark:text-emerald-400">
                      缓存 {row.cached_tokens.toLocaleString("en-US")}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </BottomSheet>
    </div>
  );
}
