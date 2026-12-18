import { QueryCache, QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { MotionConfig } from "framer-motion";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Loader2, LogOut, Moon, Settings, Sun, Waves } from "lucide-react";
import {
  ApiError,
  clearStoredToken,
  fetchProposals,
  loadStoredToken,
  saveStoredToken,
  verifyToken,
} from "./api/client";
import { AliveAura } from "./components/AliveAura";
import { BottomDock } from "./components/BottomDock";
import { DesktopSidebar } from "./components/DesktopSidebar";
import { LockScreen } from "./components/LockScreen";
import { useConsoleStream } from "./hooks/useConsoleStream";
import { useTheme } from "./hooks/useTheme";
import { PulsePage } from "./pages/PulsePage";
import type { TabId } from "./types/console";

const SettingsSheet = lazy(() =>
  import("./components/SettingsSheet").then((m) => ({ default: m.SettingsSheet }))
);
const PeoplePage = lazy(() => import("./pages/PeoplePage").then((m) => ({ default: m.PeoplePage })));
const StickersPage = lazy(() =>
  import("./pages/StickersPage").then((m) => ({ default: m.StickersPage }))
);
const EvolutionPage = lazy(() =>
  import("./pages/EvolutionPage").then((m) => ({ default: m.EvolutionPage }))
);

const TAB_TITLES: Record<TabId, { title: string; subtitle: string }> = {
  pulse: { title: "实时脉搏", subtitle: "查看当前状态与最近的对话决策" },
  bonds: { title: "羁绊图谱", subtitle: "熟人称呼、结构化画像与跨群记忆" },
  stickers: { title: "表情包图库", subtitle: "自主收藏的情绪标签与自然淘汰池" },
  evolution: { title: "长期蜕变", subtitle: "人设成长提案、活跃群梗与冲浪见闻" },
};

export function App() {
  const theme = useTheme();
  const [token, setToken] = useState<string>(() => loadStoredToken());
  const [authState, setAuthState] = useState<"checking" | "authed" | "locked">(() =>
    loadStoredToken() ? "checking" : "locked"
  );
  const [lockMessage, setLockMessage] = useState<string>("");
  const handleUnauthorized = useCallback(() => {
    clearStoredToken();
    setToken("");
    setLockMessage("登录状态已失效，请重新输入 UI Token");
    setAuthState("locked");
  }, []);

  useEffect(() => {
    if (authState !== "checking" || !token) return;
    let cancelled = false;
    verifyToken(token)
      .then((ok) => {
        if (cancelled) return;
        if (ok) {
          setAuthState("authed");
        } else {
          handleUnauthorized();
        }
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
          return;
        }
        if (err instanceof ApiError && err.code === "ui_token_not_configured") {
          setLockMessage("服务端尚未配置 ECHOSEA_UI_TOKEN，请先在服务器 .env 中配置");
        } else {
          setLockMessage("连接失败，可刷新页面重试或重新解锁");
        }
        setToken("");
        setAuthState("locked");
      });
    return () => {
      cancelled = true;
    };
  }, [authState, token, handleUnauthorized]);

  const handleAuthenticated = (newToken: string) => {
    saveStoredToken(newToken);
    setToken(newToken);
    setLockMessage("");
    setAuthState("authed");
  };

  const handleLogout = () => {
    clearStoredToken();
    setToken("");
    setLockMessage("");
    setAuthState("locked");
  };

  if (authState === "checking") {
    return (
      <div className="flex min-h-[100dvh] items-center justify-center">
        <div className="flex items-center gap-2.5 text-[14px] text-zinc-500 dark:text-zinc-400">
          <Loader2 className="h-4 w-4 animate-spin" />
          <span>正在连接 EchoSea…</span>
        </div>
      </div>
    );
  }

  if (authState === "locked") {
    return <LockScreen initialError={lockMessage} onAuthenticated={handleAuthenticated} />;
  }

  return (
    <MotionConfig reducedMotion="user">
      <ConsoleSession
        token={token}
        onLogout={handleLogout}
        onInvalid={handleUnauthorized}
        theme={theme}
      />
    </MotionConfig>
  );
}

// Mount a fresh cache and event stream for each unlocked session.
function ConsoleSession({
  token,
  onLogout,
  onInvalid,
  theme,
}: {
  token: string;
  onLogout: () => void;
  onInvalid: () => void;
  theme: ReturnType<typeof useTheme>;
}) {
  const mounted = useRef(false);
  const handleUnauthorized = useCallback(() => {
    if (mounted.current) onInvalid();
  }, [onInvalid]);
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { staleTime: 30_000, gcTime: 120_000, retry: false, refetchOnWindowFocus: false },
        },
        queryCache: new QueryCache({
          onError: (error) => {
            if (error instanceof ApiError && error.status === 401) handleUnauthorized();
          },
        }),
      })
  );
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      client.clear();
    };
  }, [client]);

  const { isDark, cycleMode } = theme;
  const [activeTab, setActiveTab] = useState<TabId>("pulse");
  const [selectedChannelId, setSelectedChannelId] = useState<string>("");
  const { data: pendingProposals = 0 } = useQuery(
    {
      queryKey: ["pendingCount"],
      queryFn: async () => (await fetchProposals(token, "pending")).length,
      enabled: activeTab !== "evolution",
    },
    client
  );
  const setPendingProposals = useCallback(
    (count: number) => {
      void client.cancelQueries({ queryKey: ["pendingCount"] });
      client.setQueryData(["pendingCount"], count);
    },
    [client]
  );
  const [settingsOpen, setSettingsOpen] = useState<boolean>(false);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [activeTab]);

  // Desktop keyboard shortcuts (1-4 switch tabs, "," opens Settings)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (settingsOpen) return;
      if (
        e.metaKey ||
        e.ctrlKey ||
        e.altKey ||
        e.isComposing ||
        document.querySelector('[aria-modal="true"]')
      )
        return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.key === "1") setActiveTab("pulse");
      else if (e.key === "2") setActiveTab("bonds");
      else if (e.key === "3") setActiveTab("stickers");
      else if (e.key === "4") setActiveTab("evolution");
      else if (e.key === ",") {
        e.preventDefault();
        setSettingsOpen(true);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [settingsOpen]);

  const { runtime, setRuntime, feed, energyHistory, streamStatus, refreshRuntime, runtimeFailed } =
    useConsoleStream({
      token,
      onUnauthorized: handleUnauthorized,
    });

  const stickerCount = runtime?.sticker_count;
  useEffect(() => {
    if (stickerCount !== undefined) void client.invalidateQueries({ queryKey: ["stickers"] });
  }, [client, stickerCount]);

  // Auto-select first available active channel when none selected
  const effectiveChannelId = useMemo(() => {
    const map =
      runtime?.channels && Object.keys(runtime.channels).length > 0
        ? runtime.channels
        : runtime?.active_channels || {};
    if (selectedChannelId && map[selectedChannelId]) {
      return selectedChannelId;
    }
    return Object.keys(map)[0] || "";
  }, [runtime, selectedChannelId]);

  const activeMood = useMemo(() => {
    const map =
      runtime?.channels && Object.keys(runtime.channels).length > 0
        ? runtime.channels
        : runtime?.active_channels || {};
    return effectiveChannelId && map[effectiveChannelId] ? map[effectiveChannelId].mood : 0;
  }, [runtime, effectiveChannelId]);

  const pageMeta = TAB_TITLES[activeTab];

  return (
    <QueryClientProvider client={client}>
      <div className="relative min-h-[100dvh] w-full">
        <AliveAura
          energy={runtime?.global_energy ?? 75}
          mood={activeMood}
          isAwake={runtime?.circadian?.is_awake ?? true}
        />

        {/* Desktop Left Sidebar (>= lg) */}
        <DesktopSidebar
          activeTab={activeTab}
          onSelect={setActiveTab}
          pendingProposals={pendingProposals}
          runtime={runtime}
          streamStatus={streamStatus}
          isDark={isDark}
          onToggleTheme={cycleMode}
          onOpenSettings={() => setSettingsOpen(true)}
          onLogout={onLogout}
        />

        {/* Main Responsive Shell */}
        <div
          className={`relative z-10 flex min-h-[100dvh] flex-col lg:pl-[240px] ${
            activeTab === "pulse" ? "lg:h-[100dvh]" : ""
          }`}
        >
          {/* Mobile / Tablet Compact Top Bar (< lg) */}
          <header className="relative z-20 mx-auto flex w-full max-w-5xl items-center justify-between px-4 pt-[max(14px,env(safe-area-inset-top))] pb-3 lg:hidden">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-[12px] ocean-day text-white shadow-sm">
                <Waves className="h-[18px] w-[18px]" strokeWidth={2.1} />
              </div>
              <div>
                <h1 className="text-[16px] font-semibold leading-tight tracking-tight text-zinc-900 dark:text-zinc-50">
                  EchoSea
                </h1>
                <p className="text-[11px] text-zinc-500 dark:text-zinc-400">{pageMeta.title}</p>
              </div>
            </div>

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setSettingsOpen(true)}
                aria-label="打开配置中心"
                title="配置中心"
                className="glass-pill flex h-11 w-11 items-center justify-center rounded-full border border-black/[0.06] text-zinc-700 transition hover:scale-105 active:scale-95 dark:border-white/[0.08] dark:text-zinc-200"
              >
                <Settings className="h-[18px] w-[18px]" />
              </button>
              <button
                type="button"
                onClick={cycleMode}
                aria-label="切换浅色/深色模式"
                className="glass-pill flex h-11 w-11 items-center justify-center rounded-full border border-black/[0.06] text-zinc-700 transition hover:scale-105 active:scale-95 dark:border-white/[0.08] dark:text-zinc-200"
              >
                {isDark ? (
                  <Sun className="h-[18px] w-[18px]" />
                ) : (
                  <Moon className="h-[18px] w-[18px]" />
                )}
              </button>
              <button
                type="button"
                onClick={onLogout}
                aria-label="退出登录"
                title="退出登录"
                className="glass-pill flex h-11 w-11 items-center justify-center rounded-full border border-black/[0.06] text-zinc-500 transition hover:text-rose-500 active:scale-95 dark:border-white/[0.08] dark:text-zinc-400 dark:hover:text-rose-400"
              >
                <LogOut className="h-[18px] w-[18px]" />
              </button>
            </div>
          </header>

          {/* Desktop Contextual Page Header (>= lg) */}
          <header className="hidden w-full max-w-[1440px] items-end justify-between px-8 pt-7 pb-4 lg:mx-auto lg:flex">
            <div>
              <h2 className="text-[28px] font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
                {pageMeta.title}
              </h2>
              <p className="mt-0.5 text-[13px] text-zinc-500 dark:text-zinc-400">{pageMeta.subtitle}</p>
            </div>
            {runtime?.shadow_mode && (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-indigo-500/12 px-3 py-1 text-[12px] font-medium text-indigo-700 dark:bg-indigo-400/18 dark:text-indigo-200">
                <span className="h-1.5 w-1.5 rounded-full bg-indigo-500" />
                Shadow 静音观察中
              </span>
            )}
          </header>

          {/* Main Canvas */}
          <main
            className={`mx-auto w-full max-w-5xl flex-1 px-4 pb-[calc(94px+env(safe-area-inset-bottom))] lg:max-w-[1440px] lg:px-8 ${
              activeTab === "pulse" ? "lg:flex lg:min-h-0 lg:flex-col lg:pb-0" : "lg:pb-10"
            }`}
          >
            {runtimeFailed && activeTab === "pulse" && (
              <div
                role="alert"
                className="mb-3 flex items-center justify-between rounded-inner bg-amber-500/10 px-4 py-2 text-sm"
              >
                {runtime ? "状态更新失败，显示上次数据" : "无法读取运行状态"}
                <button
                  className="min-h-10 font-medium text-blue-600 dark:text-blue-400"
                  onClick={refreshRuntime}
                >
                  重试
                </button>
              </div>
            )}
            {activeTab === "pulse" && (
              <PulsePage
                token={token}
                runtime={runtime}
                feed={feed}
                energyHistory={energyHistory}
                streamStatus={streamStatus}
                selectedChannelId={effectiveChannelId}
                onSelectChannel={setSelectedChannelId}
                onRuntimeUpdated={setRuntime}
                onUnauthorized={handleUnauthorized}
              />
            )}
            <Suspense
              fallback={
                <div role="status" className="py-12 text-center text-sm">
                  正在打开页面…
                </div>
              }
            >
              {activeTab === "bonds" && (
                <PeoplePage token={token} onUnauthorized={handleUnauthorized} />
              )}
              {activeTab === "stickers" && (
                <StickersPage token={token} onUnauthorized={handleUnauthorized} />
              )}
              {activeTab === "evolution" && (
                <EvolutionPage
                  token={token}
                  onUnauthorized={handleUnauthorized}
                  onPendingCountChange={setPendingProposals}
                />
              )}
            </Suspense>
          </main>
        </div>

        <BottomDock activeTab={activeTab} onSelect={setActiveTab} pendingProposals={pendingProposals} />

        {settingsOpen && (
          <Suspense
            fallback={
              <div
                role="status"
                className="fixed inset-0 z-50 grid place-items-center bg-black/30 text-white"
              >
                正在打开配置…
              </div>
            }
          >
            <SettingsSheet
              open
              token={token}
              onClose={() => setSettingsOpen(false)}
              onUnauthorized={handleUnauthorized}
              onSaved={refreshRuntime}
            />
          </Suspense>
        )}
      </div>
    </QueryClientProvider>
  );
}

export default App;
