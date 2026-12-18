import { useMemo } from "react";
import { motion } from "framer-motion";
import {
  BatteryCharging,
  BellOff,
  Coffee,
  Moon,
  Sparkles,
  Sun,
  User,
  Users,
} from "lucide-react";
import type {
  ChannelSnapshot,
  EnergyPoint,
  RuntimeStatus,
} from "../types/console";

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
  const hasCustomName = Boolean(
    trimmed && trimmed !== channelId && trimmed !== rawId
  );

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

function abbreviateId(rawId: string): string {
  if (!rawId) return "";
  return rawId.length > 6 ? `…${rawId.slice(-4)}` : rawId;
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

function buildSparklinePath(points: EnergyPoint[], w: number, h: number): {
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
    line += ` Q ${prev.x.toFixed(1)} ${prev.y.toFixed(1)}, ${midX} ${(
      (prev.y + curr.y) /
      2
    ).toFixed(1)}`;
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

  const spark = useMemo(
    () => buildSparklinePath(energyHistory, 136, 48),
    [energyHistory]
  );

  const energyTone = isNapping
    ? { stroke: "#8B5CF6", fill: "#A78BFA", label: napRemaining ? `小憩中 · 剩${napRemaining}` : "小憩中" }
    : !isAwake || energy < 35
    ? { stroke: "#6366F1", fill: "#6366F1", label: isAwake ? "有点犯困" : "深夜休眠" }
    : energy >= 70
    ? { stroke: "#0EA5E9", fill: "#38BDF8", label: "精力充沛" }
    : { stroke: "#F59E0B", fill: "#FB923C", label: "状态松弛" };

  const currentMood = activeChannel ? activeChannel[1].mood : 0;
  const currentBattery = activeChannel ? activeChannel[1].social_battery : 100;
  const activeMuteRemaining = activeChannel
    ? formatRemainingTime(activeChannel[1].muted_until)
    : null;
  const moodMeta = moodDescription(currentMood);
  const clampedMood = Math.max(-1, Math.min(1, currentMood));
  const moodPercent = Math.abs(clampedMood) * 50;

  return (
    <motion.section
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ type: "spring", stiffness: 360, damping: 32 }}
      className="card-surface rounded-card-lg p-5"
    >
      {/* Top row: Global Energy + Sparkline */}
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[12px] font-medium tracking-wide text-zinc-500 dark:text-zinc-400">
              全局精力
            </span>
            <span className="inline-flex items-center gap-1 rounded-full bg-black/[0.045] px-2.5 py-0.5 text-[11px] font-medium text-zinc-700 dark:bg-white/[0.08] dark:text-zinc-200">
              {isNapping ? (
                <Coffee className="h-3 w-3 text-violet-500" />
              ) : isAwake ? (
                <Sun className="h-3 w-3 text-amber-500" />
              ) : (
                <Moon className="h-3 w-3 text-indigo-400" />
              )}
              <span>{energyTone.label}</span>
              {circadian && (
                <span className="tabular-nums text-zinc-400 dark:text-zinc-500">
                  · {String(circadian.current_hour).padStart(2, "0")}:00
                </span>
              )}
            </span>
            {!isAwake && unreadChannels > 0 && (
              <span className="tabular-nums inline-flex items-center rounded-full bg-indigo-500/12 px-2 py-0.5 text-[10.5px] font-medium text-indigo-700 dark:bg-indigo-400/18 dark:text-indigo-200">
                休眠未读 {unreadChannels} 频道
              </span>
            )}
          </div>

          <div className="mt-2 flex items-baseline gap-1.5">
            <span className="tabular-nums text-[44px] font-semibold leading-none tracking-tight text-zinc-900 dark:text-zinc-50">
              {runtime ? energy.toFixed(1) : "--"}
            </span>
            <span className="text-[14px] font-medium text-zinc-400 dark:text-zinc-500">
              / 100
            </span>
          </div>
        </div>

        {/* Minimal SVG Energy Sparkline */}
        <div className="flex flex-col items-end">
          <svg
            width="136"
            height="48"
            viewBox="0 0 136 48"
            className="overflow-visible"
            aria-label="精力变化曲线"
          >
            <defs>
              <linearGradient id="energyAreaGrad" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={energyTone.fill} stopOpacity="0.28" />
                <stop offset="100%" stopColor={energyTone.fill} stopOpacity="0" />
              </linearGradient>
            </defs>
            <path d={spark.area} fill="url(#energyAreaGrad)" />
            <path
              d={spark.line}
              fill="none"
              stroke={energyTone.stroke}
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            <circle
              cx={spark.lastX}
              cy={spark.lastY}
              r="3.5"
              fill={energyTone.stroke}
            />
          </svg>
          {circadian && (
            <span className="mt-1 tabular-nums text-[11px] text-zinc-400 dark:text-zinc-500">
              作息 {formatClockTime(circadian.wake_hour, circadian.wake_minute ?? 0)}–
              {formatClockTime(circadian.sleep_start_hour, circadian.sleep_start_minute ?? 0)}
            </span>
          )}
        </div>
      </div>

      {/* Horizontal Active Channel Switcher */}
      <div className="mt-5">
        <div className="no-scrollbar -mx-1 flex items-center gap-2 overflow-x-auto px-1 pb-1">
          {channelEntries.length === 0 ? (
            <span className="inline-flex h-9 items-center rounded-full bg-black/[0.04] px-3.5 text-[12px] text-zinc-400 dark:bg-white/[0.06]">
              暂无活跃频道
            </span>
          ) : (
            channelEntries.map(([chId, ch]) => {
              const selected = activeChannel?.[0] === chId;
              const isMuted = Boolean(formatRemainingTime(ch.muted_until));
              const label = formatChannelLabel(
                chId,
                ch.channel_name || ch.display_name
              );
              return (
                <button
                  key={chId}
                  type="button"
                  title={chId}
                  onClick={() => onSelectChannel(chId)}
                  className={`flex min-h-[38px] shrink-0 items-center gap-1.5 rounded-full px-3.5 text-[12px] font-medium transition ${
                    selected
                      ? "bg-zinc-900 text-white shadow-sm dark:bg-zinc-100 dark:text-zinc-950"
                      : "bg-black/[0.04] text-zinc-600 hover:bg-black/[0.07] dark:bg-white/[0.06] dark:text-zinc-300 dark:hover:bg-white/[0.1]"
                  }`}
                >
                  {label.kind === "group" ? (
                    <Users className="h-3.5 w-3.5 shrink-0 opacity-80" />
                  ) : (
                    <User className="h-3.5 w-3.5 shrink-0 opacity-80" />
                  )}
                  <span className="max-w-[144px] truncate">{label.primary}</span>
                  {label.hasCustomName && label.shortId && (
                    <span
                      className={`tabular-nums text-[10px] ${
                        selected
                          ? "text-white/60 dark:text-zinc-950/55"
                          : "text-zinc-400 dark:text-zinc-500"
                      }`}
                    >
                      {abbreviateId(label.shortId)}
                    </span>
                  )}
                  {isMuted ? (
                    <BellOff className="h-3 w-3 shrink-0 text-rose-400" />
                  ) : ch.in_active_thread ? (
                    <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-400" />
                  ) : null}
                </button>
              );
            })
          )}
        </div>

        {/* Active Channel Mute Notice */}
        {activeMuteRemaining && (
          <div className="mt-2.5 flex items-center gap-2 rounded-[13px] bg-rose-500/[0.09] px-3 py-2 text-[12px] text-rose-700 dark:bg-rose-400/[0.14] dark:text-rose-200">
            <BellOff className="h-3.5 w-3.5 shrink-0" />
            <span>
              该频道当前处于禁言静默期（剩余约 {activeMuteRemaining}），仅记录对话不调用大模型
            </span>
          </div>
        )}

        {/* Channel Mood Bidirectional Bar & Social Battery Capsule */}
        <div className="mt-3.5 grid gap-3 rounded-inner bg-black/[0.025] p-3.5 dark:bg-white/[0.035] sm:grid-cols-2">
          {/* Bidirectional Mood Bar (-1 ~ +1) */}
          <div>
            <div className="flex items-center justify-between text-[12px]">
              <span className="inline-flex items-center gap-1 font-medium text-zinc-600 dark:text-zinc-300">
                <Sparkles className="h-3.5 w-3.5 text-zinc-400" />
                频道情绪
              </span>
              <span className={`tabular-nums font-medium ${moodMeta.toneClass}`}>
                {moodMeta.text} · {currentMood >= 0 ? "+" : ""}
                {currentMood.toFixed(2)}
              </span>
            </div>
            <div className="relative mt-2.5 h-3 w-full overflow-hidden rounded-full bg-black/[0.06] dark:bg-white/[0.08]">
              <div className="absolute inset-y-0 left-1/2 z-10 w-[1.5px] -translate-x-1/2 bg-zinc-400/50 dark:bg-zinc-500/60" />
              <motion.div
                initial={false}
                animate={{
                  width: `${Math.max(4, moodPercent)}%`,
                  left: clampedMood >= 0 ? "50%" : `${50 - Math.max(4, moodPercent)}%`,
                }}
                transition={{ type: "spring", stiffness: 360, damping: 32 }}
                className={`absolute inset-y-0 rounded-full ${
                  clampedMood >= 0
                    ? "bg-gradient-to-r from-sky-400 to-amber-400"
                    : "bg-gradient-to-l from-rose-400 to-rose-500"
                }`}
              />
            </div>
            <div className="mt-1 flex justify-between tabular-nums text-[10px] text-zinc-400 dark:text-zinc-500">
              <span>-1.0</span>
              <span>0</span>
              <span>+1.0</span>
            </div>
          </div>

          {/* Social Battery Thick Capsule Bar */}
          <div>
            <div className="flex items-center justify-between text-[12px]">
              <span className="inline-flex items-center gap-1 font-medium text-zinc-600 dark:text-zinc-300">
                <BatteryCharging className="h-3.5 w-3.5 text-zinc-400" />
                社交电量
              </span>
              <span className="tabular-nums font-semibold text-zinc-800 dark:text-zinc-100">
                {Math.round(currentBattery)}%
              </span>
            </div>
            <div className="mt-2.5 h-3 w-full overflow-hidden rounded-full bg-black/[0.06] dark:bg-white/[0.08]">
              <motion.div
                initial={false}
                animate={{
                  width: `${Math.max(0, Math.min(100, currentBattery))}%`,
                }}
                transition={{ type: "spring", stiffness: 360, damping: 32 }}
                className={`h-full rounded-full ${
                  currentBattery >= 60
                    ? "bg-gradient-to-r from-emerald-400 to-teal-500"
                    : currentBattery >= 30
                    ? "bg-gradient-to-r from-amber-400 to-orange-400"
                    : "bg-gradient-to-r from-rose-400 to-rose-500"
                }`}
              />
            </div>
            <div className="mt-1 flex justify-between text-[10px] text-zinc-400 dark:text-zinc-500">
              <span>低电省话</span>
              <span>满格健谈</span>
            </div>
          </div>
        </div>
      </div>
    </motion.section>
  );
}
