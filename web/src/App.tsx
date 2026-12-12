import { useCallback, useEffect, useMemo, useState } from "react";
import { Loader2, LogOut, Moon, Settings, Sun, Waves } from "lucide-react";
import {
  ApiError,
  clearStoredToken,
  fetchProposals,
  fetchRuntime,
  loadStoredToken,
  saveStoredToken,
  verifyToken,
} from "./api/client";
import { AliveAura } from "./components/AliveAura";
import { BottomDock } from "./components/BottomDock";
import { LockScreen } from "./components/LockScreen";
import { SettingsSheet } from "./components/SettingsSheet";
import { useConsoleStream } from "./hooks/useConsoleStream";
import { useTheme } from "./hooks/useTheme";
import { EvolutionPage } from "./pages/EvolutionPage";
import { PeoplePage } from "./pages/PeoplePage";
import { PulsePage } from "./pages/PulsePage";
import { StickersPage } from "./pages/StickersPage";
import type { TabId } from "./types/console";

export function App() {
  const { isDark, cycleMode } = useTheme();
  const [token, setToken] = useState<string>(() => loadStoredToken());
  const [authState, setAuthState] = useState<"checking" | "authed" | "locked">(
    () => (loadStoredToken() ? "checking" : "locked")
  );
  const [lockMessage, setLockMessage] = useState<string>("");
  const [activeTab, setActiveTab] = useState<TabId>("pulse");
  const [selectedChannelId, setSelectedChannelId] = useState<string>("");
  const [pendingProposals, setPendingProposals] = useState<number>(0);
  const [settingsOpen, setSettingsOpen] = useState<boolean>(false);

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
        if (err instanceof ApiError && err.status === 503) {
          setLockMessage(
            "服务端尚未配置 ECHOSEA_UI_TOKEN，请先在服务器 .env 中配置"
          );
        } else {
          setLockMessage("密钥已失效或无法连接，请重新解锁");
        }
        clearStoredToken();
        setToken("");
        setAuthState("locked");
      });
    return () => {
      cancelled = true;
    };
  }, [authState, token, handleUnauthorized]);

  // Pre-fetch pending proposals count for dock badge
  useEffect(() => {
    if (authState !== "authed" || !token) return;
    let cancelled = false;
    fetchProposals(token, "pending")
      .then((list) => {
        if (!cancelled) setPendingProposals(list.length);
      })
      .catch(() => {
        // Non-blocking badge fetch
      });
    return () => {
      cancelled = true;
    };
  }, [authState, token]);

  const { runtime, setRuntime, feed, energyHistory, streamStatus } =
    useConsoleStream({
      token: authState === "authed" ? token : "",
      onUnauthorized: handleUnauthorized,
    });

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
    return effectiveChannelId && map[effectiveChannelId]
      ? map[effectiveChannelId].mood
      : 0;
  }, [runtime, effectiveChannelId]);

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
    setPendingProposals(0);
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
    return (
      <LockScreen
        initialError={lockMessage}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  return (
    <div className="relative min-h-[100dvh] w-full">
      <AliveAura
        energy={runtime?.global_energy ?? 75}
        mood={activeMood}
        isAwake={runtime?.circadian?.is_awake ?? true}
      />

      {/* Compact Top Bar */}
      <header className="relative z-20 mx-auto flex w-full max-w-5xl items-center justify-between px-4 pt-[max(14px,env(safe-area-inset-top))] pb-3">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-[12px] bg-zinc-900 text-white shadow-sm dark:bg-zinc-100 dark:text-zinc-950">
            <Waves className="h-[18px] w-[18px]" strokeWidth={2.1} />
          </div>
          <div>
            <h1 className="text-[16px] font-semibold leading-tight tracking-tight text-zinc-900 dark:text-zinc-50">
              EchoSea
            </h1>
            <p className="text-[11px] text-zinc-500 dark:text-zinc-400">
              生命体征与思维观察仪
            </p>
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
            {isDark ? <Sun className="h-[18px] w-[18px]" /> : <Moon className="h-[18px] w-[18px]" />}
          </button>
          <button
            type="button"
            onClick={handleLogout}
            aria-label="退出登录"
            title="退出登录"
            className="glass-pill flex h-11 w-11 items-center justify-center rounded-full border border-black/[0.06] text-zinc-500 transition hover:text-rose-500 active:scale-95 dark:border-white/[0.08] dark:text-zinc-400 dark:hover:text-rose-400"
          >
            <LogOut className="h-[18px] w-[18px]" />
          </button>
        </div>
      </header>

      {/* Main Canvas (Mobile-First, Desktop max-w-5xl centered) */}
      <main className="relative z-10 mx-auto w-full max-w-5xl px-4 pb-[calc(94px+env(safe-area-inset-bottom))]">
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
      </main>

      <BottomDock
        activeTab={activeTab}
        onSelect={setActiveTab}
        pendingProposals={pendingProposals}
      />

      <SettingsSheet
        open={settingsOpen}
        token={token}
        onClose={() => setSettingsOpen(false)}
        onUnauthorized={handleUnauthorized}
        onSaved={() => {
          fetchRuntime(token)
            .then((rt) => setRuntime(rt))
            .catch(() => {});
        }}
      />
    </div>
  );
}

export default App;
