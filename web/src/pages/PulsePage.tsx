import { useState } from "react";
import { motion } from "framer-motion";
import { Loader2, MessageSquareHeart, Shield, Sparkles } from "lucide-react";
import { ApiError, patchRuntime, triggerManualSurf } from "../api/client";
import { BottomSheet } from "../components/BottomSheet";
import { ControlTiles } from "../components/ControlTiles";
import { ThoughtStream } from "../components/ThoughtStream";
import { VitalsCard } from "../components/VitalsCard";
import type { StreamStatus } from "../hooks/useConsoleStream";
import type {
  EnergyPoint,
  RuntimeStatus,
  TurnEvent,
} from "../types/console";

interface PulsePageProps {
  token: string;
  runtime: RuntimeStatus | null;
  turns: TurnEvent[];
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
  accentClass: string;
  onToggle: () => void;
}

function SwitchRow({
  icon: Icon,
  title,
  description,
  checked,
  busy,
  accentClass,
  onToggle,
}: SwitchRowProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={busy}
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
  turns,
  energyHistory,
  streamStatus,
  selectedChannelId,
  onSelectChannel,
  onRuntimeUpdated,
  onUnauthorized,
}: PulsePageProps) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [surfFeedback, setSurfFeedback] = useState<string | null>(null);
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

  return (
    <div className="space-y-4">
      {errorBanner && (
        <div className="rounded-inner bg-rose-500/12 px-4 py-2.5 text-[13px] text-rose-700 dark:text-rose-300">
          {errorBanner}
        </div>
      )}

      {/* Top Bento Status Zone */}
      <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
        <div className="lg:col-span-7">
          <VitalsCard
            runtime={runtime}
            energyHistory={energyHistory}
            selectedChannelId={selectedChannelId}
            onSelectChannel={onSelectChannel}
          />
        </div>
        <div className="lg:col-span-5">
          <ControlTiles
            runtime={runtime}
            busyKey={busyKey}
            surfFeedback={surfFeedback}
            onToggleShadow={() =>
              void handlePatch("shadow_mode", !(runtime?.shadow_mode ?? false))
            }
            onOpenMoreSwitches={() => setSheetOpen(true)}
            onTriggerSurf={() => void handleSurf()}
          />
        </div>
      </div>

      {/* Bottom Real-Time SSE Thought Stream */}
      <ThoughtStream turns={turns} streamStatus={streamStatus} />

      {/* More Switches Bottom Sheet (prevents accidental one-hand taps) */}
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
    </div>
  );
}
