import { memo } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowDownRight,
  Brain,
  Hand,
  Image as ImageIcon,
  MessageCircle,
  Mic,
  Search,
  Smile,
  Sparkles,
  VolumeX,
} from "lucide-react";
import type { ErrorEvent, TurnEvent } from "../types/console";
import { formatChannelLabel } from "./VitalsCard";

interface ThoughtCardProps {
  event: TurnEvent;
}

interface ErrorThoughtCardProps {
  event: ErrorEvent;
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function formatStageLabel(stage: string): string {
  switch (stage) {
    case "subconscious":
      return "潜意识";
    case "main":
      return "主脑发言";
    case "dream":
      return "深夜做梦";
    case "surf":
      return "空闲冲浪";
    default:
      return stage || "运行异常";
  }
}

function resolveIntentBadge(event: TurnEvent): {
  label: string;
  className: string;
  icon: typeof MessageCircle;
} {
  const { intent, reason } = event.payload;
  if (reason === "proactive_bubble") {
    return {
      label: "主动冒泡",
      className:
        "bg-orange-500/14 text-orange-700 dark:bg-orange-500/20 dark:text-orange-300",
      icon: Sparkles,
    };
  }
  switch (intent) {
    case "speak":
      return {
        label: "发言",
        className:
          "bg-sky-500/14 text-sky-700 dark:bg-sky-500/20 dark:text-sky-300",
        icon: MessageCircle,
      };
    case "react_emoji":
      return {
        label: "贴表情",
        className:
          "bg-amber-500/15 text-amber-700 dark:bg-amber-500/20 dark:text-amber-300",
        icon: Smile,
      };
    case "poke_back":
      return {
        label: "回戳",
        className:
          "bg-violet-500/15 text-violet-700 dark:bg-violet-500/20 dark:text-violet-300",
        icon: Hand,
      };
    case "send_sticker":
      return {
        label: "表情包",
        className:
          "bg-emerald-500/15 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300",
        icon: ImageIcon,
      };
    default:
      return {
        label: "沉默",
        className:
          "bg-zinc-500/12 text-zinc-600 dark:bg-zinc-400/15 dark:text-zinc-300",
        icon: VolumeX,
      };
  }
}

function resolveFeedbackMeta(outcome: string): {
  label: string;
  className: string;
} {
  const upper = outcome.toUpperCase();
  if (upper.includes("WARM") || upper.includes("POSITIVE") || upper.includes("ENGAGED")) {
    return {
      label: "热络接茬",
      className:
        "bg-emerald-500/14 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300",
    };
  }
  if (upper.includes("COLD") || upper.includes("IGNORED") || upper.includes("NEGATIVE")) {
    return {
      label: "冷场复盘",
      className:
        "bg-rose-500/14 text-rose-700 dark:bg-rose-500/20 dark:text-rose-300",
    };
  }
  return {
    label: outcome || "已复盘",
    className:
      "bg-sky-500/14 text-sky-700 dark:bg-sky-500/20 dark:text-sky-300",
  };
}

export function ErrorThoughtCard({ event }: ErrorThoughtCardProps) {
  const p = event.payload;
  const channel = formatChannelLabel(event.channel_id || "", event.channel_name);
  return (
    <motion.article
      initial={{ opacity: 0, y: 12, scale: 0.985 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={{ type: "spring", stiffness: 360, damping: 32 }}
      className="rounded-card border border-rose-500/30 bg-rose-500/[0.06] p-4 shadow-sm backdrop-blur-md dark:border-rose-400/25 dark:bg-rose-500/[0.1]"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5 text-[12px] text-rose-700/80 dark:text-rose-200/80">
          {event.channel_id && (
            <span
              title={event.channel_id}
              className="inline-flex max-w-[170px] items-center gap-1 truncate rounded-full bg-rose-500/12 px-2 py-0.5 font-medium text-rose-800 dark:bg-rose-400/20 dark:text-rose-100"
            >
              <span className="truncate">{channel.primary}</span>
              {channel.hasCustomName && channel.shortId && (
                <span className="shrink-0 tabular-nums text-[10px] opacity-65">
                  {channel.shortId.length > 6
                    ? `…${channel.shortId.slice(-4)}`
                    : channel.shortId}
                </span>
              )}
            </span>
          )}
          <span className="shrink-0 tabular-nums text-[11px] opacity-75">
            · {formatTime(event.timestamp)}
          </span>
        </div>

        <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-rose-500/18 px-2.5 py-0.5 text-[11px] font-semibold text-rose-700 dark:bg-rose-500/25 dark:text-rose-200">
          <AlertTriangle className="h-3 w-3" />
          {formatStageLabel(p.stage)}
          {p.status_code ? ` · ${p.status_code}` : ""}
        </span>
      </div>

      <p className="mt-2.5 text-[13px] leading-relaxed text-rose-900 dark:text-rose-100">
        {p.message || "模型调用失败，请检查后端日志"}
      </p>
    </motion.article>
  );
}

export const ThoughtCard = memo(function ThoughtCard({ event }: ThoughtCardProps) {
  const p = event.payload;
  const badge = resolveIntentBadge(event);
  const BadgeIcon = badge.icon;
  const channel = formatChannelLabel(event.channel_id || "", event.channel_name);
  const isSilent = p.intent === "silent";
  const hasBubbles = Array.isArray(p.bubbles) && p.bubbles.length > 0;

  return (
    <motion.article
      initial={{ opacity: 0, y: 12, scale: 0.985 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={{ type: "spring", stiffness: 360, damping: 32 }}
      className="card-surface rounded-card p-4 sm:p-5"
    >
      {/* Header: Channel / Sender / Time + Intent Badge */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5 text-[12px] text-zinc-500 dark:text-zinc-400">
          {event.channel_id && (
            <span
              title={event.channel_id}
              className="inline-flex min-w-0 max-w-[48%] sm:max-w-[180px] items-center gap-1 rounded-full bg-black/[0.045] px-2 py-0.5 font-medium text-zinc-700 dark:bg-white/[0.08] dark:text-zinc-200"
            >
              <span className="truncate">{channel.primary}</span>
              {channel.hasCustomName && channel.shortId && (
                <span className="hidden shrink-0 tabular-nums text-[10px] text-zinc-500 dark:text-zinc-400 sm:inline">
                  {channel.shortId.length > 6
                    ? `…${channel.shortId.slice(-4)}`
                    : channel.shortId}
                </span>
              )}
            </span>
          )}
          {p.sender && (
            <span className="truncate font-medium text-zinc-700 dark:text-zinc-300">
              {p.sender}
            </span>
          )}
          <span className="shrink-0 tabular-nums text-[11px] text-zinc-500 dark:text-zinc-400">
            · {formatTime(event.timestamp)}
          </span>
        </div>

        <span
          className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${badge.className}`}
        >
          <BadgeIcon className="h-3 w-3" />
          {badge.label}
        </span>
      </div>

      {/* Muted Trigger Input */}
      {p.input_text && (
        <p className="mt-2.5 line-clamp-2 text-[14px] leading-relaxed text-zinc-600 dark:text-zinc-300">
          “{p.input_text}”
        </p>
      )}

      {/* Highlighted Inner Monologue Card */}
      {p.monologue && (
        <div className="mt-2.5 rounded-inner bg-gradient-to-br from-sky-500/[0.07] via-indigo-500/[0.04] to-transparent p-3 ring-1 ring-inset ring-sky-500/15 dark:from-sky-400/[0.1] dark:via-indigo-400/[0.06] dark:ring-sky-400/15">
          <div className="flex items-start gap-2">
            <Brain className="mt-0.5 h-4 w-4 shrink-0 text-sky-600 dark:text-sky-400" />
            <p className="text-[14px] leading-relaxed text-zinc-800 dark:text-zinc-100">
              {p.monologue}
            </p>
          </div>

          {(p.curiosity_query || p.degraded_from) && (
            <div className="mt-2 flex flex-wrap items-center gap-1.5 pl-6">
              {p.curiosity_query && (
                <span className="inline-flex items-center gap-1 rounded-full bg-indigo-500/12 px-2.5 py-0.5 text-[11px] font-medium text-indigo-700 dark:bg-indigo-400/20 dark:text-indigo-200">
                  <Search className="h-3 w-3" />
                  静默查梗：{p.curiosity_query}
                </span>
              )}
              {p.degraded_from && (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-700 dark:bg-amber-400/20 dark:text-amber-200">
                  <ArrowDownRight className="h-3 w-3" />
                  {p.degraded_from === "send_sticker"
                    ? "表情包未命中降级"
                    : `降级自 ${p.degraded_from}`}
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {/* Output: iMessage Stacked Bubbles / Silent Single-Line Reason / Light Action */}
      {isSilent ? (
        <div className="mt-2.5 flex items-center gap-1.5 text-[12px] text-zinc-500 dark:text-zinc-400">
          <VolumeX className="h-3.5 w-3.5 shrink-0" />
          <span className="truncate">
            保持沉默{p.reason ? ` · ${p.reason}` : ""}
          </span>
        </div>
      ) : hasBubbles ? (
        <div className="mt-3 flex flex-col items-end gap-1.5">
          {p.bubbles.map((bubble, idx) => (
            <div
              key={`${event.event_id}-b-${idx}`}
              className={`max-w-[88%] rounded-[18px] bg-blue-600 px-3.5 py-2 text-[14px] leading-snug text-white shadow-sm shadow-sky-500/15 dark:bg-blue-600 ${
                idx === p.bubbles.length - 1 ? "rounded-br-[6px]" : ""
              }`}
            >
              {bubble}
            </div>
          ))}
          {(p.voice_accent || p.interrupted) && (
            <div className="mt-0.5 flex items-center gap-1.5">
              {p.voice_accent && (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/12 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
                  <Mic className="h-3 w-3" />
                  附带语音点缀
                </span>
              )}
              {p.interrupted && (
                <span className="inline-flex items-center rounded-full bg-amber-500/12 px-2 py-0.5 text-[11px] font-medium text-amber-700 dark:text-amber-300">
                  中途被打断
                </span>
              )}
            </div>
          )}
        </div>
      ) : p.reaction ? (
        <div className="mt-2.5 inline-flex items-center gap-1.5 rounded-full bg-amber-500/10 px-3 py-1 text-[12px] font-medium text-amber-700 dark:text-amber-300">
          <Smile className="h-3.5 w-3.5" />
          <span>贴 QQ 表情 #{p.reaction.emoji}</span>
        </div>
      ) : p.poke_target ? (
        <div className="mt-2.5 inline-flex items-center gap-1.5 rounded-full bg-violet-500/10 px-3 py-1 text-[12px] font-medium text-violet-700 dark:text-violet-300">
          <Hand className="h-3.5 w-3.5" />
          <span>回戳对方 ({p.poke_target})</span>
        </div>
      ) : p.sticker_id ? (
        <div className="mt-2.5 inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-3 py-1 text-[12px] font-medium text-emerald-700 dark:text-emerald-300">
          <ImageIcon className="h-3.5 w-3.5" />
          <span>发送表情包 · {p.sticker_id.slice(0, 8)}</span>
        </div>
      ) : null}

      {/* Turn-ID Attached Delayed Feedback Lesson */}
      <AnimatePresence initial={false}>
        {p.feedback && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ type: "spring", stiffness: 360, damping: 32 }}
            className="overflow-hidden"
          >
            <div className="mt-3 flex flex-col gap-1.5 rounded-inner bg-black/[0.03] px-3 py-2.5 dark:bg-white/[0.045]">
              <div className="flex items-center justify-between gap-2">
                <span
                  className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                    resolveFeedbackMeta(p.feedback.outcome).className
                  }`}
                >
                  {resolveFeedbackMeta(p.feedback.outcome).label}
                </span>
                <span
                  className={`tabular-nums text-[11px] font-medium ${
                    p.feedback.delta_battery >= 0
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-rose-600 dark:text-rose-400"
                  }`}
                >
                  电量 {p.feedback.delta_battery >= 0 ? "+" : ""}
                  {p.feedback.delta_battery}
                </span>
              </div>
              {p.feedback.lesson_note && (
                <p className="text-[12px] leading-relaxed text-zinc-600 dark:text-zinc-300">
                  {p.feedback.lesson_note}
                </p>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.article>
  );
});
