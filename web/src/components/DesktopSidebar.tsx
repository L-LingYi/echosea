import { motion } from "framer-motion";
import {
  Activity,
  HeartHandshake,
  Images,
  LogOut,
  Moon,
  Settings,
  Sparkles,
  Sun,
  Waves,
} from "lucide-react";
import type { StreamStatus } from "../hooks/useConsoleStream";
import type { RuntimeStatus, TabId } from "../types/console";
import { formatCompactTokens } from "./ControlTiles";

interface DesktopSidebarProps {
  activeTab: TabId;
  onSelect: (tab: TabId) => void;
  pendingProposals: number;
  runtime: RuntimeStatus | null;
  streamStatus: StreamStatus;
  isDark: boolean;
  onToggleTheme: () => void;
  onOpenSettings: () => void;
  onLogout: () => void;
}

const NAV_ITEMS: Array<{
  id: TabId;
  label: string;
  desc: string;
  shortcut: string;
  icon: typeof Activity;
}> = [
  { id: "pulse", label: "脉搏", desc: "生命体征与实时思维流", shortcut: "1", icon: Activity },
  { id: "bonds", label: "羁绊", desc: "人物档案、画像与记忆", shortcut: "2", icon: HeartHandshake },
  { id: "stickers", label: "图库", desc: "收藏表情包与情绪标签", shortcut: "3", icon: Images },
  { id: "evolution", label: "蜕变", desc: "人设提案、群梗与见闻", shortcut: "4", icon: Sparkles },
];

function resolveSleepLabel(runtime: RuntimeStatus | null): string {
  const c = runtime?.circadian;
  if (!c) return "状态同步中";
  if (c.sleep_state === "napping") return "小憩片刻";
  if (c.sleep_state === "sleeping" || !c.is_awake) return "深夜休眠";
  return "清醒在线";
}

export function DesktopSidebar({
  activeTab,
  onSelect,
  pendingProposals,
  runtime,
  streamStatus,
  isDark,
  onToggleTheme,
  onOpenSettings,
  onLogout,
}: DesktopSidebarProps) {
  const energy = runtime?.global_energy ?? 0;
  const wsConnected = runtime?.ws_connected ?? false;
  const totalTokens = runtime?.token_usage?.total?.total_tokens ?? 0;
  const sleepLabel = resolveSleepLabel(runtime);

  return (
    <aside
      aria-label="桌面端侧边导航"
      className="glass-sidebar fixed inset-y-0 left-0 z-30 hidden w-[260px] flex-col border-r border-black/[0.06] px-4 py-5 dark:border-white/[0.08] lg:flex"
    >
      {/* Brand Header */}
      <div className="flex items-center justify-between gap-2.5 px-1.5">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-[14px] bg-zinc-900 text-white shadow-sm dark:bg-zinc-100 dark:text-zinc-950">
            <Waves className="h-[19px] w-[19px]" strokeWidth={2.1} />
          </div>
          <div className="min-w-0">
            <h1 className="text-[16px] font-semibold leading-tight tracking-tight text-zinc-900 dark:text-zinc-50">
              EchoSea
            </h1>
            <p className="mt-0.5 text-[11px] text-zinc-500 dark:text-zinc-400">
              生命体征与思维观察仪
            </p>
          </div>
        </div>
      </div>

      {/* Connection Status Pill */}
      <div className="mt-4 flex items-center justify-between rounded-[14px] bg-black/[0.03] px-3 py-2 text-[11.5px] dark:bg-white/[0.045]">
        <span className="inline-flex items-center gap-1.5 font-medium text-zinc-700 dark:text-zinc-200">
          <span
            className={`h-2 w-2 rounded-full ${
              wsConnected ? "bg-emerald-500" : "bg-rose-500"
            }`}
          />
          {wsConnected ? "SnowLuma 在线" : "SnowLuma 离线"}
        </span>
        <span className="inline-flex items-center gap-1 text-[11px] text-zinc-400 dark:text-zinc-500">
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              streamStatus === "live"
                ? "bg-sky-500"
                : streamStatus === "offline"
                ? "bg-rose-400"
                : "bg-amber-400 animate-pulse"
            }`}
          />
          {streamStatus === "live" ? "SSE" : streamStatus === "offline" ? "断开" : "重连"}
        </span>
      </div>

      {/* Primary Navigation */}
      <nav aria-label="主导航" className="mt-5 flex-1 space-y-1">
        {NAV_ITEMS.map(({ id, label, desc, shortcut, icon: Icon }) => {
          const active = activeTab === id;
          const showBadge = id === "evolution" && pendingProposals > 0;
          return (
            <button
              key={id}
              type="button"
              onClick={() => onSelect(id)}
              className="group relative flex w-full items-center gap-3 rounded-[16px] px-3 py-2.5 text-left transition-colors"
            >
              {active && (
                <motion.span
                  layoutId="sidebar-active-pill"
                  transition={{ type: "spring", stiffness: 380, damping: 34 }}
                  className="absolute inset-0 rounded-[16px] bg-zinc-900 shadow-sm dark:bg-zinc-100"
                />
              )}
              <span
                className={`relative z-10 flex h-8 w-8 shrink-0 items-center justify-center rounded-[11px] transition ${
                  active
                    ? "bg-white/15 text-white dark:bg-black/10 dark:text-zinc-950"
                    : "bg-black/[0.04] text-zinc-500 group-hover:bg-black/[0.07] group-hover:text-zinc-800 dark:bg-white/[0.06] dark:text-zinc-400 dark:group-hover:bg-white/[0.1] dark:group-hover:text-zinc-100"
                }`}
              >
                <Icon className="h-[16px] w-[16px]" strokeWidth={active ? 2.2 : 1.85} />
              </span>

              <div className="relative z-10 min-w-0 flex-1">
                <div className="flex items-center justify-between gap-2">
                  <span
                    className={`text-[14px] font-semibold tracking-tight ${
                      active
                        ? "text-white dark:text-zinc-950"
                        : "text-zinc-800 group-hover:text-zinc-950 dark:text-zinc-200 dark:group-hover:text-white"
                    }`}
                  >
                    {label}
                  </span>
                  {showBadge ? (
                    <span className="tabular-nums inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-rose-500 px-1.5 text-[10.5px] font-semibold text-white">
                      {pendingProposals}
                    </span>
                  ) : (
                    <kbd
                      className={`hidden rounded px-1.5 py-0.5 font-sans text-[10px] font-medium xl:inline-block ${
                        active
                          ? "bg-white/15 text-white/75 dark:bg-black/10 dark:text-zinc-900/70"
                          : "bg-black/[0.04] text-zinc-400 opacity-0 transition group-hover:opacity-100 dark:bg-white/[0.06] dark:text-zinc-500"
                      }`}
                    >
                      {shortcut}
                    </kbd>
                  )}
                </div>
                <p
                  className={`mt-0.5 truncate text-[11px] ${
                    active
                      ? "text-white/70 dark:text-zinc-950/65"
                      : "text-zinc-400 dark:text-zinc-500"
                  }`}
                >
                  {desc}
                </p>
              </div>
            </button>
          );
        })}
      </nav>

      {/* Bottom Vitals Mini-Card & System Actions */}
      <div className="space-y-2.5 pt-3 border-t border-black/[0.05] dark:border-white/[0.07]">
        <div className="rounded-[18px] bg-black/[0.03] p-3 dark:bg-white/[0.04]">
          <div className="flex items-center justify-between text-[11.5px]">
            <span className="font-medium text-zinc-600 dark:text-zinc-300">
              {sleepLabel}
            </span>
            <span className="tabular-nums font-semibold text-zinc-900 dark:text-zinc-50">
              精力 {runtime ? energy.toFixed(0) : "--"}
            </span>
          </div>
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-black/[0.06] dark:bg-white/[0.08]">
            <div
              style={{ width: `${Math.max(4, Math.min(100, energy))}%` }}
              className="h-full rounded-full bg-gradient-to-r from-sky-400 via-indigo-400 to-violet-400 transition-all duration-500"
            />
          </div>
          <div className="mt-2 flex items-center justify-between tabular-nums text-[11px] text-zinc-400 dark:text-zinc-500">
            <span>今日 Token</span>
            <span className="font-medium text-zinc-600 dark:text-zinc-300">
              {formatCompactTokens(totalTokens)}
            </span>
          </div>
        </div>

        <div className="grid grid-cols-3 gap-1.5">
          <button
            type="button"
            onClick={onOpenSettings}
            title="详细配置中心 (,)"
            className="flex h-10 items-center justify-center gap-1 rounded-[13px] bg-black/[0.035] text-[12px] font-medium text-zinc-700 transition hover:bg-black/[0.07] active:scale-95 dark:bg-white/[0.05] dark:text-zinc-200 dark:hover:bg-white/[0.09]"
          >
            <Settings className="h-4 w-4" />
            <span>配置</span>
          </button>
          <button
            type="button"
            onClick={onToggleTheme}
            title="切换浅色/深色主题"
            className="flex h-10 items-center justify-center gap-1 rounded-[13px] bg-black/[0.035] text-[12px] font-medium text-zinc-700 transition hover:bg-black/[0.07] active:scale-95 dark:bg-white/[0.05] dark:text-zinc-200 dark:hover:bg-white/[0.09]"
          >
            {isDark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            <span>{isDark ? "浅色" : "深色"}</span>
          </button>
          <button
            type="button"
            onClick={onLogout}
            title="退出锁定"
            className="flex h-10 items-center justify-center gap-1 rounded-[13px] bg-black/[0.035] text-[12px] font-medium text-zinc-500 transition hover:bg-rose-500/12 hover:text-rose-600 active:scale-95 dark:bg-white/[0.05] dark:text-zinc-400 dark:hover:text-rose-400"
          >
            <LogOut className="h-4 w-4" />
            <span>锁定</span>
          </button>
        </div>
      </div>
    </aside>
  );
}
