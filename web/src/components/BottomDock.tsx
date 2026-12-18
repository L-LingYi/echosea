import { motion } from "framer-motion";
import { Activity, HeartHandshake, Images, Sparkles } from "lucide-react";
import type { TabId } from "../types/console";

interface BottomDockProps {
  activeTab: TabId;
  onSelect: (tab: TabId) => void;
  pendingProposals?: number;
}

const NAV_ITEMS: Array<{
  id: TabId;
  label: string;
  icon: typeof Activity;
}> = [
  { id: "pulse", label: "脉搏", icon: Activity },
  { id: "bonds", label: "羁绊", icon: HeartHandshake },
  { id: "stickers", label: "图库", icon: Images },
  { id: "evolution", label: "蜕变", icon: Sparkles },
];

export function BottomDock({
  activeTab,
  onSelect,
  pendingProposals = 0,
}: BottomDockProps) {
  return (
    <nav
      aria-label="主导航"
      className="pointer-events-none fixed inset-x-0 bottom-0 z-30 flex justify-center px-4 pb-[max(14px,env(safe-area-inset-bottom))] lg:hidden"
    >
      <div className="glass-pill pointer-events-auto grid w-full max-w-[370px] grid-cols-4 items-center gap-1 rounded-full border border-black/[0.06] p-1.5 shadow-lg shadow-black/[0.07] dark:border-white/[0.09] dark:shadow-black/45">
        {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
          const active = activeTab === id;
          const showDot = id === "evolution" && pendingProposals > 0;
          return (
            <button
              key={id}
              type="button"
              aria-current={active ? "page" : undefined}
              onClick={() => onSelect(id)}
              className="relative flex min-h-[44px] min-w-0 items-center justify-center gap-1.5 rounded-full px-1 text-[13px] font-medium transition-colors"
            >
              {active && (
                <motion.span
                  layoutId="dock-active-pill"
                  transition={{ type: "spring", stiffness: 360, damping: 32 }}
                  className="absolute inset-0 rounded-full bg-blue-600"
                />
              )}
              <span
                className={`relative z-10 flex items-center gap-1.5 ${
                  active
                    ? "text-white"
                    : "text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
                }`}
              >
                <span className="relative inline-flex">
                  <Icon className="h-[17px] w-[17px]" strokeWidth={active ? 2.2 : 1.8} />
                  {showDot && (
                    <span className="absolute -top-1.5 -right-1 h-2 w-2 rounded-full bg-rose-500 ring-1 ring-white dark:ring-zinc-900" />
                  )}
                </span>
                <span>{label}</span>
              </span>
            </button>
          );
        })}
      </div>
    </nav>
  );
}
