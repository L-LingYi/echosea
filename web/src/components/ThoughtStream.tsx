import { useMemo, useState } from "react";
import { Radio, Sparkles } from "lucide-react";
import type { StreamStatus } from "../hooks/useConsoleStream";
import type { ThoughtFilter, TurnEvent } from "../types/console";
import { ThoughtCard } from "./ThoughtCard";

interface ThoughtStreamProps {
  turns: TurnEvent[];
  streamStatus: StreamStatus;
}

const FILTERS: Array<{ id: ThoughtFilter; label: string }> = [
  { id: "all", label: "全部" },
  { id: "speak", label: "发言" },
  { id: "silent", label: "沉默" },
  { id: "light", label: "轻互动" },
  { id: "feedback", label: "复盘教训" },
];

function matchesFilter(ev: TurnEvent, filter: ThoughtFilter): boolean {
  const intent = ev.payload.intent;
  if (filter === "all") return true;
  if (filter === "speak") return intent === "speak";
  if (filter === "silent") return intent === "silent";
  if (filter === "light") {
    return (
      intent === "react_emoji" ||
      intent === "poke_back" ||
      intent === "send_sticker"
    );
  }
  return Boolean(ev.payload.feedback);
}

export function ThoughtStream({ turns, streamStatus }: ThoughtStreamProps) {
  const [filter, setFilter] = useState<ThoughtFilter>("all");

  const counts = useMemo(() => {
    const map: Record<ThoughtFilter, number> = {
      all: turns.length,
      speak: 0,
      silent: 0,
      light: 0,
      feedback: 0,
    };
    for (const t of turns) {
      if (t.payload.intent === "speak") map.speak += 1;
      else if (t.payload.intent === "silent") map.silent += 1;
      else map.light += 1;
      if (t.payload.feedback) map.feedback += 1;
    }
    return map;
  }, [turns]);

  const filtered = useMemo(
    () => turns.filter((ev) => matchesFilter(ev, filter)),
    [turns, filter]
  );

  return (
    <section aria-label="实时脑内独白流" className="space-y-3">
      <div className="flex items-center justify-between px-1">
        <div className="flex items-center gap-2">
          <h2 className="text-[15px] font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
            实时思维流
          </h2>
          <span className="tabular-nums rounded-full bg-black/[0.05] px-2 py-0.5 text-[11px] font-medium text-zinc-500 dark:bg-white/[0.08] dark:text-zinc-400">
            {filtered.length}
          </span>
        </div>

        <span className="inline-flex items-center gap-1.5 text-[12px] text-zinc-500 dark:text-zinc-400">
          <span
            className={`h-2 w-2 rounded-full ${
              streamStatus === "live"
                ? "bg-emerald-500"
                : streamStatus === "offline"
                ? "bg-rose-500"
                : "bg-amber-400 animate-pulse"
            }`}
          />
          {streamStatus === "live"
            ? "SSE 实时监听"
            : streamStatus === "offline"
            ? "网络已断开"
            : "正在重连…"}
        </span>
      </div>

      {/* Horizontal Filter Pills */}
      <div className="no-scrollbar -mx-1 flex items-center gap-2 overflow-x-auto px-1 pb-0.5">
        {FILTERS.map((item) => {
          const active = filter === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setFilter(item.id)}
              className={`flex min-h-[38px] shrink-0 items-center gap-1.5 rounded-full px-3.5 text-[13px] font-medium transition ${
                active
                  ? "bg-zinc-900 text-white shadow-sm dark:bg-zinc-100 dark:text-zinc-950"
                  : "card-surface text-zinc-600 hover:text-zinc-900 dark:text-zinc-300 dark:hover:text-zinc-50"
              }`}
            >
              <span>{item.label}</span>
              <span
                className={`tabular-nums text-[11px] ${
                  active
                    ? "text-white/75 dark:text-zinc-950/70"
                    : "text-zinc-400 dark:text-zinc-500"
                }`}
              >
                {counts[item.id]}
              </span>
            </button>
          );
        })}
      </div>

      {/* Feed */}
      {filtered.length === 0 ? (
        <div className="card-surface flex flex-col items-center justify-center rounded-card px-6 py-12 text-center">
          <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-full bg-black/[0.04] text-zinc-400 dark:bg-white/[0.06]">
            {turns.length === 0 ? (
              <Radio className="h-5 w-5" />
            ) : (
              <Sparkles className="h-5 w-5" />
            )}
          </div>
          <p className="text-[14px] font-medium text-zinc-700 dark:text-zinc-200">
            {turns.length === 0
              ? "正在等待她的下一条脑内活动"
              : "当前筛选下暂无记录"}
          </p>
          <p className="mt-1 text-[12px] text-zinc-400 dark:text-zinc-500">
            {turns.length === 0
              ? "群里或私聊有新消息时，独白、气泡与延迟复盘会实时浮现"
              : "切换上方筛选胶囊可查看其他类型的思维事件"}
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {filtered.map((ev) => (
            <ThoughtCard key={ev.event_id} event={ev} />
          ))}
        </div>
      )}
    </section>
  );
}
