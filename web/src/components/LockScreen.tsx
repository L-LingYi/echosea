import { FormEvent, useState } from "react";
import { motion } from "framer-motion";
import { ArrowRight, KeyRound, Loader2, ShieldAlert, Waves } from "lucide-react";
import { ApiError, verifyToken } from "../api/client";

interface LockScreenProps {
  initialError?: string;
  onAuthenticated: (token: string) => void;
}

export function LockScreen({ initialError, onAuthenticated }: LockScreenProps) {
  const [token, setToken] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(initialError || "");
  const [isServerUnconfigured, setIsServerUnconfigured] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = token.trim();
    if (!trimmed) {
      setError("请输入访问密钥（ECHOSEA_UI_TOKEN）");
      return;
    }

    setSubmitting(true);
    setError("");
    setIsServerUnconfigured(false);
    try {
      const ok = await verifyToken(trimmed);
      if (ok) {
        onAuthenticated(trimmed);
      } else {
        setError("密钥校验未通过，请重试");
      }
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "ui_token_not_configured") {
          setIsServerUnconfigured(true);
          setError(
            "服务端尚未配置 ECHOSEA_UI_TOKEN，请先在服务器 .env 中设置后重启服务"
          );
        } else if (err.status === 401) {
          setError("密钥不正确，请检查后重新输入");
        } else {
          setError(`连接失败（HTTP ${err.status}），请稍后重试`);
        }
      } else {
        setError("无法连接控制台服务，请检查网络或代理状态");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="relative flex min-h-[100dvh] w-full flex-col items-center justify-center px-5 py-10 safe-top safe-bottom">
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 overflow-hidden"
      >
        <div
          className="absolute left-1/2 top-[18%] h-[300px] w-[340px] -translate-x-1/2 rounded-full blur-3xl"
          style={{
            background:
              "radial-gradient(circle, rgba(56,189,248,0.22) 0%, rgba(99,102,241,0.12) 55%, transparent 75%)",
          }}
        />
      </div>

      <motion.div
        initial={{ opacity: 0, y: 18, scale: 0.97 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ type: "spring", stiffness: 360, damping: 32 }}
        className="glass-surface relative z-10 w-full max-w-[380px] rounded-[26px] border border-black/[0.06] p-7 shadow-xl shadow-black/[0.04] dark:border-white/[0.08] dark:shadow-black/30"
      >
        <div className="mb-7 flex flex-col items-center text-center">
          <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-[18px] bg-gradient-to-br from-sky-400/20 to-indigo-500/20 text-sky-600 ring-1 ring-sky-500/20 dark:text-sky-400">
            <Waves className="h-7 w-7" strokeWidth={1.9} />
          </div>
          <h1 className="text-[22px] font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
            EchoSea v3
          </h1>
          <p className="mt-1.5 text-[13px] text-zinc-500 dark:text-zinc-400">
            生命体征与思维观察仪
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="relative">
            <KeyRound
              className="pointer-events-none absolute left-3.5 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-zinc-400"
              strokeWidth={1.8}
            />
            <input
              type="password"
              inputMode="text"
              autoComplete="current-password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="输入 UI Token 解锁"
              className="h-12 w-full rounded-[14px] border border-black/[0.08] bg-white/80 pl-10 pr-4 text-[16px] text-zinc-900 outline-none transition placeholder:text-zinc-400 focus:border-sky-500/60 focus:ring-4 focus:ring-sky-500/15 dark:border-white/[0.1] dark:bg-zinc-900/75 dark:text-zinc-50 dark:placeholder:text-zinc-500"
              disabled={submitting}
            />
          </div>

          {error && (
            <motion.div
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              className={`flex items-start gap-2 rounded-[14px] px-3.5 py-2.5 text-[13px] leading-relaxed ${
                isServerUnconfigured
                  ? "bg-amber-500/10 text-amber-700 dark:text-amber-300"
                  : "bg-rose-500/10 text-rose-600 dark:text-rose-300"
              }`}
            >
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{error}</span>
            </motion.div>
          )}

          <motion.button
            type="submit"
            disabled={submitting}
            whileTap={{ scale: 0.98 }}
            transition={{ type: "spring", stiffness: 360, damping: 32 }}
            className="flex h-12 w-full items-center justify-center gap-2 rounded-full bg-zinc-900 text-[15px] font-medium text-white shadow-sm transition hover:bg-zinc-800 disabled:opacity-60 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-white"
          >
            {submitting ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>验证中</span>
              </>
            ) : (
              <>
                <span>解锁观察仪</span>
                <ArrowRight className="h-4 w-4" />
              </>
            )}
          </motion.button>
        </form>

        <p className="mt-5 text-center text-[12px] text-zinc-400 dark:text-zinc-500">
          密钥仅保存在当前设备本地浏览器
        </p>
      </motion.div>
    </div>
  );
}
