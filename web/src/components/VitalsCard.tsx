import { useMemo } from "react";

import { BatteryCharging, BellOff, Coffee, Moon, Sparkles, Sun, ChevronDown } from "lucide-react";
import type { ChannelSnapshot, EnergyPoint, RuntimeStatus } from "../types/console";

interface VitalsCardProps {
  runtime: RuntimeStatus | null;
  energyHistory: EnergyPoint[];
  selectedChannelId: string;
  onSelectChannel: (channelId: string) => void;
}

export function formatChannelLabel(
  channelId: string,
  displayName?: string
): {
  kind: "group" | "dm" | "other";
  primary: string;
  shortId: string;
  hasCustomName: boolean;
} {
  const isGroup = channelId.startsWith("group:");
  const isDm = channelId.startsWith("dm:") || channelId.startsWith("private:");
  const rawId = isGroup
    ? channelId.slice(6)
    : channelId.startsWith("dm:")
      ? channelId.slice(3)
      : channelId.startsWith("private:")
        ? channelId.slice(8)
        : channelId;

  const trimmed = (displayName || "").trim();
  const hasCustomName = Boolean(trimmed && trimmed !== channelId && trimmed !== rawId);

  if (isGroup) {
    return {
      kind: "group",
      primary: hasCustomName ? trimmed : `群 ${rawId}`,
      shortId: rawId,
      hasCustomName,
    };
  }
  if (isDm) {
    return {
      kind: "dm",
      primary: hasCustomName ? trimmed : `私聊 ${rawId}`,
      shortId: rawId,
      hasCustomName,
    };
  }
  return {
    kind: "other",
    primary: hasCustomName ? trimmed : channelId,
    shortId: rawId,
    hasCustomName,
  };
}

function formatClockTime(hour: number, minute = 0): string {
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

function formatRemainingTime(iso?: string | null): string | null {
  if (!iso) return null;
  const target = new Date(iso).getTime();
  if (Number.isNaN(target)) return null;
  const diffSec = Math.ceil((target - Date.now()) / 1000);
  if (diffSec <= 0) return null;
  const mins = Math.ceil(diffSec / 60);
  if (mins >= 60) {
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return m > 0 ? `${h}小时${m}分` : `${h}小时`;
  }
  return `${mins} 分钟`;
}

function buildSparklinePath(
  points: EnergyPoint[],
  w: number,
  h: number
): {
  line: string;
  area: string;
  lastX: number;
  lastY: number;
} {
  const safe =
    points.length >= 2
      ? points
      : points.length === 1
        ? [points[0], points[0]]
        : [
            { ts: 0, energy: 70 },
            { ts: 1, energy: 70 },
          ];

  const padY = 6;
  const usableH = h - padY * 2;
  const coords = safe.map((pt, idx) => {
    const x = (idx / Math.max(1, safe.length - 1)) * w;
    const clamped = Math.max(0, Math.min(100, pt.energy));
    const y = padY + usableH * (1 - clamped / 100);
    return { x, y };
  });

  let line = `M ${coords[0].x.toFixed(1)} ${coords[0].y.toFixed(1)}`;
  for (let i = 1; i < coords.length; i += 1) {
    const prev = coords[i - 1];
    const curr = coords[i];
    const midX = ((prev.x + curr.x) / 2).toFixed(1);
    line += ` Q ${prev.x.toFixed(1)} ${prev.y.toFixed(1)}, ${midX} ${((prev.y + curr.y) / 2).toFixed(
      1
    )}`;
  }
  const last = coords[coords.length - 1];
  line += ` T ${last.x.toFixed(1)} ${last.y.toFixed(1)}`;
  const area = `${line} L ${w} ${h} L 0 ${h} Z`;
  return { line, area, lastX: last.x, lastY: last.y };
}

function moodDescription(mood: number): { text: string; toneClass: string } {
  if (mood >= 0.45) {
    return { text: "开心上头", toneClass: "text-orange-500 dark:text-orange-400" };
  }
  if (mood >= 0.15) {
    return { text: "轻松愉悦", toneClass: "text-amber-500 dark:text-amber-400" };
  }
  if (mood <= -0.4) {
    return { text: "有点烦躁", toneClass: "text-rose-500 dark:text-rose-400" };
  }
  if (mood <= -0.15) {
    return { text: "略微低落", toneClass: "text-rose-400 dark:text-rose-300" };
  }
  return { text: "平静放松", toneClass: "text-sky-600 dark:text-sky-400" };
}

export function VitalsCard({
  runtime,
  energyHistory,
  selectedChannelId,
  onSelectChannel,
}: VitalsCardProps) {
  const energy = runtime?.global_energy ?? 0;
  const circadian = runtime?.circadian;
  const sleepState = circadian?.sleep_state || (circadian?.is_awake === false ? "sleeping" : "awake");
  const isNapping = sleepState === "napping";
  const isSleeping = sleepState === "sleeping" || circadian?.is_awake === false;
  const isAwake = !isNapping && !isSleeping;
  const napRemaining = formatRemainingTime(circadian?.nap_until);
  const unreadChannels = circadian?.sleep_unread_channels ?? 0;

  const channelEntries = useMemo(() => {
    const map: Record<string, ChannelSnapshot> =
      runtime?.channels && Object.keys(runtime.channels).length > 0
        ? runtime.channels
        : runtime?.active_channels || {};
    return Object.entries(map);
  }, [runtime]);

  const activeChannel = useMemo(() => {
    if (!channelEntries.length) return null;
    const found = channelEntries.find(([id]) => id === selectedChannelId);
    return found || channelEntries[0];
  }, [channelEntries, selectedChannelId]);

  const spark = useMemo(() => buildSparklinePath(energyHistory, 136, 48), [energyHistory]);

  const energyLabel = isNapping
    ? napRemaining
      ? `小憩中 · 剩${napRemaining}`
      : "小憩中"
    : !isAwake
      ? "深夜休眠"
      : energy < 35
        ? "有点犯困"
        : energy >= 70
          ? "精力充沛"
          : "状态松弛";
  const StateIcon = isNapping ? Coffee : isAwake ? Sun : Moon;
  const currentMood = activeChannel?.[1].mood ?? 0;
  const currentBattery = activeChannel?.[1].social_battery ?? 0;
  const activeMuteRemaining = activeChannel ? formatRemainingTime(activeChannel[1].muted_until) : null;
  const moodMeta = moodDescription(currentMood);
  const clampedMood = Math.max(-1, Math.min(1, currentMood));
  const moodPercent = Math.abs(clampedMood) * 50;

  return (
    <section className="card-surface overflow-hidden rounded-card-lg">
      <div
        className={`relative isolate overflow-hidden px-5 py-4 text-white ${isAwake && energy >= 35 ? "ocean-day" : "ocean-night"}`}
      >
        <svg
          aria-hidden="true"
          className="absolute inset-x-0 bottom-0 -z-10 h-4/5 w-full"
          viewBox="0 0 420 100"
          preserveAspectRatio="none"
        >
          <path fill="white" fillOpacity=".08" d="M0 76 Q94 110 230 51 T420 24 V100 H0Z" />
          <path fill="white" fillOpacity=".09" d="M0 38 C120 15 196 137 420 45 V100 H0Z" />
          <path fill="white" fillOpacity=".08" d="M0 93 C124 44 236 119 420 62 V100 H0Z" />
        </svg>
        <div className="flex items-center justify-between gap-2 text-[13px] font-medium">
          <span>全局精力</span>
          <span className="inline-flex items-center gap-1.5">
            <StateIcon size={16} />
            {runtime ? energyLabel : "正在同步"}
          </span>
        </div>
        <div className="mt-2 flex items-center justify-between gap-3">
          <div className="flex items-baseline gap-1.5 tabular-nums">
            <span className="text-[42px] font-semibold leading-none tracking-tight">
              {runtime ? energy.toFixed(1) : "—"}
            </span>
            <span className="text-sm text-white/85">/ 100</span>
          </div>
          {energyHistory.length > 0 && (
            <svg
              viewBox="0 0 136 48"
              className="w-[42%] max-w-[152px] overflow-visible"
              role="img"
              aria-label="最近的精力变化"
            >
              <defs>
                <linearGradient id="energyAreaGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop stopColor="white" stopOpacity=".28" />
                  <stop offset="100%" stopColor="white" stopOpacity="0" />
                </linearGradient>
              </defs>
              <path d={spark.area} fill="url(#energyAreaGrad)" />
              <path d={spark.line} fill="none" stroke="white" strokeWidth="2.2" strokeLinecap="round" />
              <circle cx={spark.lastX} cy={spark.lastY} r="4" fill="white" />
            </svg>
          )}
        </div>
        {circadian && (
          <div className="mt-2 flex flex-wrap justify-between gap-1 text-xs tabular-nums text-white/95">
            <span>
              作息 {formatClockTime(circadian.wake_hour, circadian.wake_minute)} –{" "}
              {formatClockTime(circadian.sleep_start_hour, circadian.sleep_start_minute)}
            </span>
            {!isAwake && unreadChannels > 0 && <span>休眠未读 {unreadChannels} 个频道</span>}
          </div>
        )}
      </div>
      <div className="px-4 pb-4 sm:px-5 sm:pb-5">
        {activeChannel ? (
          <>
            <label className="relative flex min-h-12 items-center justify-between gap-3 border-b border-zinc-500/15 text-[13px]">
              <span className="shrink-0 text-zinc-500 dark:text-zinc-400">当前频道</span>
              <select
                aria-label="切换频道"
                value={activeChannel[0]}
                onChange={(event) => onSelectChannel(event.target.value)}
                className="min-w-0 flex-1 cursor-pointer appearance-none truncate bg-transparent py-3 pr-5 text-right font-medium dark:[color-scheme:dark]"
              >
                {channelEntries.map(([id, channel]) => {
                  const label = formatChannelLabel(id, channel.channel_name || channel.display_name);
                  return (
                    <option value={id} key={id}>
                      {label.primary}
                      {label.hasCustomName ? ` · ${label.shortId}` : ""}
                      {formatRemainingTime(channel.muted_until)
                        ? "（禁言）"
                        : channel.in_active_thread
                          ? "（活跃）"
                          : ""}
                    </option>
                  );
                })}
              </select>
              <ChevronDown className="pointer-events-none absolute right-0 text-blue-500" size={16} />
            </label>
            {activeMuteRemaining && (
              <div className="mt-3 flex items-center gap-2 text-xs text-rose-600 dark:text-rose-300">
                <BellOff size={15} />
                禁言中，剩余约 {activeMuteRemaining}
              </div>
            )}
            <div className="mt-4 grid grid-cols-2 gap-5">
              <div>
                <div className="flex items-center gap-1.5 text-xs text-zinc-500 dark:text-zinc-400">
                  <Sparkles size={15} className="text-amber-500" />
                  频道情绪
                </div>
                <div className="mt-1.5 flex flex-wrap items-baseline gap-x-1.5 text-sm font-semibold">
                  {moodMeta.text}
                  <span className={`text-xs tabular-nums ${moodMeta.toneClass}`}>
                    {currentMood >= 0 ? "+" : ""}
                    {currentMood.toFixed(2)}
                  </span>
                </div>
                <div className="relative mt-2 h-1.5 overflow-hidden rounded-full bg-zinc-500/15">
                  <div className="absolute inset-y-0 left-1/2 w-px bg-zinc-400" />
                  <div
                    className={`absolute h-full rounded-full transition-all ${clampedMood >= 0 ? "bg-amber-400" : "bg-rose-500"}`}
                    style={{
                      width: `${moodPercent}%`,
                      left: `${clampedMood >= 0 ? 50 : 50 - moodPercent}%`,
                    }}
                  />
                </div>
              </div>
              <div>
                <div className="flex items-center gap-1.5 text-xs text-zinc-500 dark:text-zinc-400">
                  <BatteryCharging size={15} className="text-emerald-500" />
                  社交电量
                </div>
                <div className="mt-1.5 text-sm font-semibold tabular-nums">
                  {Math.round(currentBattery)}%
                </div>
                <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-zinc-500/15">
                  <div
                    className={`h-full rounded-full transition-all ${currentBattery >= 60 ? "bg-emerald-500" : currentBattery >= 30 ? "bg-orange-400" : "bg-rose-500"}`}
                    style={{ width: `${Math.max(0, Math.min(100, currentBattery))}%` }}
                  />
                </div>
              </div>
            </div>
          </>
        ) : (
          <p className="pt-4 text-sm text-zinc-500 dark:text-zinc-400">
            {runtime ? "暂无活跃频道" : "正在同步频道…"}
          </p>
        )}
      </div>
    </section>
  );
}
