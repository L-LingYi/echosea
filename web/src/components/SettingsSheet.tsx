import { useCallback, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import {
  AlertCircle,
  Brain,
  Check,
  ChevronLeft,
  Loader2,
  Minus,
  Plus,
  Radio,
  RotateCcw,
  Rss,
  Sparkles,
  Trash2,
  User,
  Volume2,
  X,
} from "lucide-react";
import { ApiError, fetchConfig, patchConfig } from "../api/client";
import type {
  BrainChannelKey,
  EditableConfig,
  ReasoningEffort,
} from "../types/console";

interface SettingsSheetProps {
  open: boolean;
  token: string;
  onClose: () => void;
  onUnauthorized: () => void;
  onSaved?: () => void;
}

const BRAIN_TABS: Array<{ key: BrainChannelKey; label: string; hint: string }> = [
  { key: "subconscious", label: "潜意识", hint: "快速决策与情绪感知" },
  { key: "main", label: "主脑", hint: "自然多气泡口语表达" },
  { key: "dream", label: "夜间做梦", hint: "记忆整理与人格反思" },
];

const REASONING_OPTIONS: Array<{ value: ReasoningEffort; label: string }> = [
  { value: "", label: "模型默认" },
  { value: "none", label: "关闭 none" },
  { value: "low", label: "轻思考 low" },
  { value: "medium", label: "中等 medium" },
];

const MAX_TOKEN_PRESETS = [512, 1024, 2048, 3072, 4096];

function cloneConfig(cfg: EditableConfig): EditableConfig {
  return JSON.parse(JSON.stringify(cfg)) as EditableConfig;
}

export function SettingsSheet({
  open,
  token,
  onClose,
  onUnauthorized,
  onSaved,
}: SettingsSheetProps) {
  const [baseline, setBaseline] = useState<EditableConfig | null>(null);
  const [draft, setDraft] = useState<EditableConfig | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [toast, setToast] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);

  const [activeBrain, setActiveBrain] = useState<BrainChannelKey>("main");
  const [presetTarget, setPresetTarget] = useState<"model" | "fallback_model">(
    "model"
  );
  const [aliasInput, setAliasInput] = useState("");
  const [anchorInput, setAnchorInput] = useState("");
  const [feedNameInput, setFeedNameInput] = useState("");
  const [feedUrlInput, setFeedUrlInput] = useState("");

  const showToast = useCallback((type: "success" | "error", text: string) => {
    setToast({ type, text });
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 3200);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const loadConfig = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setLoadError("");
    try {
      const cfg = await fetchConfig(token);
      setBaseline(cloneConfig(cfg));
      setDraft(cloneConfig(cfg));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setLoadError(
        err instanceof ApiError ? err.message : "加载配置失败，请稍后重试"
      );
    } finally {
      setLoading(false);
    }
  }, [token, onUnauthorized]);

  useEffect(() => {
    if (open) {
      void loadConfig();
    }
  }, [open, loadConfig]);

  // Close on Escape & lock background scroll
  useEffect(() => {
    if (!open) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onClose]);

  const isDirty = useMemo(() => {
    if (!baseline || !draft) return false;
    return JSON.stringify(baseline) !== JSON.stringify(draft);
  }, [baseline, draft]);

  if (!open || typeof document === "undefined") return null;

  const handleReset = () => {
    if (!baseline) return;
    setDraft(cloneConfig(baseline));
    setAliasInput("");
    setAnchorInput("");
    setFeedNameInput("");
    setFeedUrlInput("");
    showToast("success", "已还原未保存的更改");
  };

  const handleSave = async () => {
    if (!draft || saving) return;
    setSaving(true);
    try {
      const updated = await patchConfig(token, {
        persona: draft.persona,
        channels: draft.channels,
        behavior: draft.behavior,
      });
      setBaseline(cloneConfig(updated));
      setDraft(cloneConfig(updated));
      showToast("success", "配置已落盘并热生效");
      onSaved?.();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      const msg =
        err instanceof ApiError
          ? err.detail || err.message
          : "保存失败，请检查网络或参数";
      showToast("error", msg);
    } finally {
      setSaving(false);
    }
  };

  // --- Persona helpers ---
  const addAlias = () => {
    if (!draft) return;
    const val = aliasInput.trim();
    if (!val) return;
    if (draft.persona.self_aliases.includes(val)) {
      setAliasInput("");
      return;
    }
    if (draft.persona.self_aliases.length >= 12) {
      showToast("error", "外号最多保留 12 个");
      return;
    }
    setDraft({
      ...draft,
      persona: {
        ...draft.persona,
        self_aliases: [...draft.persona.self_aliases, val],
      },
    });
    setAliasInput("");
  };

  const removeAlias = (target: string) => {
    if (!draft) return;
    setDraft({
      ...draft,
      persona: {
        ...draft.persona,
        self_aliases: draft.persona.self_aliases.filter((a) => a !== target),
      },
    });
  };

  const updateAnchor = (index: number, value: string) => {
    if (!draft) return;
    const next = [...draft.persona.anchors];
    next[index] = value;
    setDraft({
      ...draft,
      persona: { ...draft.persona, anchors: next },
    });
  };

  const removeAnchor = (index: number) => {
    if (!draft) return;
    setDraft({
      ...draft,
      persona: {
        ...draft.persona,
        anchors: draft.persona.anchors.filter((_, i) => i !== index),
      },
    });
  };

  const addAnchor = () => {
    if (!draft) return;
    const val = anchorInput.trim();
    if (!val) return;
    if (draft.persona.anchors.length >= 6) {
      showToast("error", "生活底色锚点最多 6 条");
      return;
    }
    setDraft({
      ...draft,
      persona: {
        ...draft.persona,
        anchors: [...draft.persona.anchors, val],
      },
    });
    setAnchorInput("");
  };

  // --- Channel helpers ---
  const patchActiveChannel = (
    patch: Partial<EditableConfig["channels"][BrainChannelKey]>
  ) => {
    if (!draft) return;
    setDraft({
      ...draft,
      channels: {
        ...draft.channels,
        [activeBrain]: {
          ...draft.channels[activeBrain],
          ...patch,
        },
      },
    });
  };

  // --- Feed helpers ---
  const addFeed = () => {
    if (!draft) return;
    const name = feedNameInput.trim();
    const url = feedUrlInput.trim();
    if (!name || !url) {
      showToast("error", "请填写 RSS 源名称与链接");
      return;
    }
    if (!url.startsWith("http://") && !url.startsWith("https://")) {
      showToast("error", "RSS 链接必须以 http:// 或 https:// 开头");
      return;
    }
    setDraft({
      ...draft,
      behavior: {
        ...draft.behavior,
        surf_feeds: [...draft.behavior.surf_feeds, { name, url }],
      },
    });
    setFeedNameInput("");
    setFeedUrlInput("");
  };

  const removeFeed = (index: number) => {
    if (!draft) return;
    setDraft({
      ...draft,
      behavior: {
        ...draft.behavior,
        surf_feeds: draft.behavior.surf_feeds.filter((_, i) => i !== index),
      },
    });
  };

  const togglePresetFeed = (preset: { name: string; url: string }) => {
    if (!draft) return;
    const exists = draft.behavior.surf_feeds.some(
      (f) => f.url === preset.url || f.name === preset.name
    );
    if (exists) {
      setDraft({
        ...draft,
        behavior: {
          ...draft.behavior,
          surf_feeds: draft.behavior.surf_feeds.filter(
            (f) => f.url !== preset.url && f.name !== preset.name
          ),
        },
      });
    } else {
      if (draft.behavior.surf_feeds.length >= 20) {
        showToast("error", "冲浪订阅源最多配置 20 条");
        return;
      }
      setDraft({
        ...draft,
        behavior: {
          ...draft.behavior,
          surf_feeds: [
            ...draft.behavior.surf_feeds,
            { name: preset.name, url: preset.url },
          ],
        },
      });
    }
  };

  const activeCh = draft ? draft.channels[activeBrain] : null;

  return createPortal(
    <div
      className="fixed inset-0 z-[60] flex flex-col bg-[#F5F5F7]/92 backdrop-blur-2xl transition-opacity dark:bg-[#09090B]/94"
      role="dialog"
      aria-modal="true"
      aria-label="配置中心"
    >
      {/* Sticky Top Bar */}
      <header className="sticky top-0 z-20 border-b border-black/[0.06] bg-white/75 backdrop-blur-xl dark:border-white/[0.08] dark:bg-zinc-950/75">
        <div className="mx-auto flex w-full max-w-3xl items-center justify-between px-3 pt-[max(10px,env(safe-area-inset-top))] pb-2.5">
          <button
            type="button"
            onClick={onClose}
            className="flex h-11 min-w-[44px] items-center gap-0.5 rounded-full px-2 text-[15px] font-medium text-sky-600 transition active:scale-95 dark:text-sky-400"
          >
            <ChevronLeft className="h-5 w-5" />
            <span>返回</span>
          </button>

          <div className="text-center">
            <h2 className="text-[16px] font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
              配置中心
            </h2>
            <p className="text-[11px] text-zinc-500 dark:text-zinc-400">
              models.yaml · 改完即刻热生效
            </p>
          </div>

          <div className="flex h-11 min-w-[64px] items-center justify-end pr-2">
            {isDirty ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2.5 py-1 text-[11px] font-medium text-amber-700 dark:text-amber-300">
                未保存
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 text-[11px] text-zinc-400 dark:text-zinc-500">
                已同步
              </span>
            )}
          </div>
        </div>
      </header>

      {/* Toast Notification */}
      {toast && (
        <div className="pointer-events-none fixed inset-x-0 top-[calc(max(10px,env(safe-area-inset-top))+58px)] z-50 flex justify-center px-4">
          <div
            className={`flex max-w-md items-center gap-2 rounded-full px-4 py-2.5 text-[13px] font-medium shadow-lg backdrop-blur-xl ${
              toast.type === "success"
                ? "bg-emerald-600/95 text-white"
                : "bg-rose-600/95 text-white"
            }`}
          >
            {toast.type === "success" ? (
              <Check className="h-4 w-4 shrink-0" />
            ) : (
              <AlertCircle className="h-4 w-4 shrink-0" />
            )}
            <span className="leading-snug">{toast.text}</span>
          </div>
        </div>
      )}

      {/* Scrollable Body */}
      <div className="flex-1 overflow-y-auto overscroll-contain">
        <div className="mx-auto w-full max-w-3xl space-y-5 px-4 pt-4 pb-[calc(112px+env(safe-area-inset-bottom))]">
          {loading && !draft && (
            <div className="flex flex-col items-center justify-center gap-2.5 py-20 text-[14px] text-zinc-500 dark:text-zinc-400">
              <Loader2 className="h-5 w-5 animate-spin" />
              <span>正在读取配置…</span>
            </div>
          )}

          {loadError && !draft && (
            <div className="glass-card rounded-[24px] p-5 text-center">
              <p className="text-[14px] text-rose-600 dark:text-rose-400">
                {loadError}
              </p>
              <button
                type="button"
                onClick={() => void loadConfig()}
                className="mt-3 rounded-full bg-zinc-900 px-4 py-2 text-[13px] font-medium text-white dark:bg-zinc-100 dark:text-zinc-900"
              >
                重试
              </button>
            </div>
          )}

          {draft && activeCh && (
            <>
              {/* Section 1: 人格与自称 */}
              <section className="space-y-2">
                <div className="flex items-center gap-1.5 px-1 text-[12px] font-semibold tracking-wide text-zinc-500 dark:text-zinc-400">
                  <User className="h-3.5 w-3.5" />
                  <span>人格与自称</span>
                </div>

                <div className="glass-card space-y-4 rounded-[24px] border border-black/[0.06] p-4 dark:border-white/[0.08]">
                  {/* 主名字 */}
                  <div className="space-y-1.5">
                    <label
                      htmlFor="cfg-persona-name"
                      className="block text-[13px] font-medium text-zinc-700 dark:text-zinc-300"
                    >
                      主名字
                    </label>
                    <input
                      id="cfg-persona-name"
                      type="text"
                      value={draft.persona.name}
                      onChange={(e) =>
                        setDraft({
                          ...draft,
                          persona: { ...draft.persona, name: e.target.value },
                        })
                      }
                      placeholder="例如：小呆呆"
                      className="w-full rounded-[14px] border border-black/[0.08] bg-white/80 px-3.5 py-2.5 text-[16px] text-zinc-900 outline-none transition focus:border-sky-500 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50"
                    />
                  </div>

                  {/* 外号胶囊 */}
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-[13px] font-medium text-zinc-700 dark:text-zinc-300">
                        自称与外号
                      </span>
                      <span className="tabular-nums text-[11px] text-zinc-400">
                        {draft.persona.self_aliases.length} / 12
                      </span>
                    </div>

                    <div className="flex flex-wrap gap-2">
                      {draft.persona.self_aliases.map((alias) => (
                        <span
                          key={alias}
                          className="inline-flex items-center gap-1 rounded-full border border-black/[0.06] bg-zinc-900/[0.05] py-1.5 pr-2 pl-3 text-[13px] text-zinc-800 dark:border-white/[0.08] dark:bg-white/[0.08] dark:text-zinc-100"
                        >
                          <span>{alias}</span>
                          <button
                            type="button"
                            onClick={() => removeAlias(alias)}
                            aria-label={`删除外号 ${alias}`}
                            className="flex h-5 w-5 items-center justify-center rounded-full text-zinc-400 transition hover:bg-black/10 hover:text-zinc-700 dark:hover:bg-white/15 dark:hover:text-zinc-100"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </span>
                      ))}
                    </div>

                    <div className="flex gap-2">
                      <input
                        type="text"
                        value={aliasInput}
                        onChange={(e) => setAliasInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            addAlias();
                          }
                        }}
                        placeholder="输入新外号，回车或点添加"
                        className="min-w-0 flex-1 rounded-[14px] border border-black/[0.08] bg-white/80 px-3.5 py-2 text-[16px] text-zinc-900 outline-none transition focus:border-sky-500 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50"
                      />
                      <button
                        type="button"
                        onClick={addAlias}
                        className="flex h-11 shrink-0 items-center gap-1 rounded-[14px] bg-zinc-900 px-4 text-[14px] font-medium text-white transition active:scale-95 dark:bg-zinc-100 dark:text-zinc-900"
                      >
                        <Plus className="h-4 w-4" />
                        <span>添加</span>
                      </button>
                    </div>
                  </div>

                  {/* 生活底色锚点 */}
                  <div className="space-y-2 border-t border-black/[0.05] pt-3.5 dark:border-white/[0.07]">
                    <div className="flex items-center justify-between">
                      <span className="text-[13px] font-medium text-zinc-700 dark:text-zinc-300">
                        生活底色锚点
                      </span>
                      <span className="tabular-nums text-[11px] text-zinc-400">
                        {draft.persona.anchors.length} / 6
                      </span>
                    </div>

                    <div className="space-y-2">
                      {draft.persona.anchors.map((anchor, idx) => (
                        <div key={idx} className="flex items-start gap-2">
                          <input
                            type="text"
                            value={anchor}
                            onChange={(e) => updateAnchor(idx, e.target.value)}
                            className="min-w-0 flex-1 rounded-[14px] border border-black/[0.08] bg-white/80 px-3 py-2 text-[16px] text-zinc-900 outline-none transition focus:border-sky-500 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50"
                          />
                          <button
                            type="button"
                            onClick={() => removeAnchor(idx)}
                            aria-label={`删除锚点 ${idx + 1}`}
                            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[14px] border border-black/[0.06] text-zinc-400 transition hover:text-rose-500 active:scale-95 dark:border-white/[0.08]"
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        </div>
                      ))}
                    </div>

                    {draft.persona.anchors.length < 6 ? (
                      <div className="flex gap-2">
                        <input
                          type="text"
                          value={anchorInput}
                          onChange={(e) => setAnchorInput(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              addAnchor();
                            }
                          }}
                          placeholder="新增一条性格/生活锚点…"
                          className="min-w-0 flex-1 rounded-[14px] border border-dashed border-black/[0.14] bg-white/60 px-3.5 py-2 text-[16px] text-zinc-900 outline-none transition focus:border-sky-500 dark:border-white/[0.15] dark:bg-zinc-900/50 dark:text-zinc-50"
                        />
                        <button
                          type="button"
                          onClick={addAnchor}
                          className="flex h-11 shrink-0 items-center gap-1 rounded-[14px] border border-black/[0.08] bg-white/80 px-3.5 text-[14px] font-medium text-zinc-800 transition active:scale-95 dark:border-white/[0.1] dark:bg-zinc-800/80 dark:text-zinc-100"
                        >
                          <Plus className="h-4 w-4" />
                          <span>新增</span>
                        </button>
                      </div>
                    ) : (
                      <p className="text-[12px] text-zinc-400">
                        已达 6 条锚点上限，可先精简或直接修改现有条目。
                      </p>
                    )}
                  </div>
                </div>
              </section>

              {/* Section 2: 脑区模型与手感 */}
              <section className="space-y-2">
                <div className="flex items-center gap-1.5 px-1 text-[12px] font-semibold tracking-wide text-zinc-500 dark:text-zinc-400">
                  <Brain className="h-3.5 w-3.5" />
                  <span>脑区模型与手感</span>
                </div>

                <div className="glass-card space-y-4 rounded-[24px] border border-black/[0.06] p-4 dark:border-white/[0.08]">
                  {/* Brain Segmented Control */}
                  <div className="grid grid-cols-3 gap-1 rounded-[16px] bg-black/[0.05] p-1 dark:bg-white/[0.07]">
                    {BRAIN_TABS.map((tab) => {
                      const active = activeBrain === tab.key;
                      return (
                        <button
                          key={tab.key}
                          type="button"
                          onClick={() => setActiveBrain(tab.key)}
                          className={`flex h-10 flex-col items-center justify-center rounded-[12px] text-[13px] font-medium transition ${
                            active
                              ? "bg-white text-zinc-900 shadow-sm dark:bg-zinc-800 dark:text-zinc-50"
                              : "text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
                          }`}
                        >
                          <span>{tab.label}</span>
                        </button>
                      );
                    })}
                  </div>

                  <p className="text-[12px] text-zinc-500 dark:text-zinc-400">
                    {BRAIN_TABS.find((t) => t.key === activeBrain)?.hint}
                  </p>

                  {/* Model & Fallback Inputs */}
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <label className="flex items-center justify-between text-[13px] font-medium text-zinc-700 dark:text-zinc-300">
                        <span>主模型</span>
                        {presetTarget === "model" && (
                          <span className="text-[11px] text-sky-600 dark:text-sky-400">
                            预设填入目标
                          </span>
                        )}
                      </label>
                      <input
                        type="text"
                        value={activeCh.model}
                        onFocus={() => setPresetTarget("model")}
                        onChange={(e) =>
                          patchActiveChannel({ model: e.target.value })
                        }
                        placeholder="如 kimi-k3.1-pro"
                        className={`w-full rounded-[14px] border bg-white/80 px-3.5 py-2.5 text-[16px] text-zinc-900 outline-none transition dark:bg-zinc-900/70 dark:text-zinc-50 ${
                          presetTarget === "model"
                            ? "border-sky-500"
                            : "border-black/[0.08] dark:border-white/[0.1]"
                        }`}
                      />
                    </div>

                    <div className="space-y-1.5">
                      <label className="flex items-center justify-between text-[13px] font-medium text-zinc-700 dark:text-zinc-300">
                        <span>兜底模型</span>
                        {presetTarget === "fallback_model" && (
                          <span className="text-[11px] text-sky-600 dark:text-sky-400">
                            预设填入目标
                          </span>
                        )}
                      </label>
                      <input
                        type="text"
                        value={activeCh.fallback_model}
                        onFocus={() => setPresetTarget("fallback_model")}
                        onChange={(e) =>
                          patchActiveChannel({ fallback_model: e.target.value })
                        }
                        placeholder="留空则不设兜底"
                        className={`w-full rounded-[14px] border bg-white/80 px-3.5 py-2.5 text-[16px] text-zinc-900 outline-none transition dark:bg-zinc-900/70 dark:text-zinc-50 ${
                          presetTarget === "fallback_model"
                            ? "border-sky-500"
                            : "border-black/[0.08] dark:border-white/[0.1]"
                        }`}
                      />
                    </div>
                  </div>

                  {/* Quick Model Presets */}
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between text-[12px] text-zinc-500 dark:text-zinc-400">
                      <span className="inline-flex items-center gap-1">
                        <Sparkles className="h-3.5 w-3.5" />
                        <span>
                          快捷预设（点选填入
                          {presetTarget === "model" ? "主模型" : "兜底模型"}）
                        </span>
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setPresetTarget((prev) =>
                            prev === "model" ? "fallback_model" : "model"
                          )
                        }
                        className="text-sky-600 dark:text-sky-400"
                      >
                        切换目标
                      </button>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {draft.model_presets.map((preset) => {
                        const selected = activeCh[presetTarget] === preset;
                        return (
                          <button
                            key={preset}
                            type="button"
                            onClick={() =>
                              patchActiveChannel({ [presetTarget]: preset })
                            }
                            className={`rounded-full px-3 py-1.5 text-[12px] font-medium transition active:scale-95 ${
                              selected
                                ? "bg-sky-600 text-white shadow-sm"
                                : "border border-black/[0.07] bg-white/75 text-zinc-700 hover:bg-zinc-100 dark:border-white/[0.09] dark:bg-zinc-900/60 dark:text-zinc-300"
                            }`}
                          >
                            {preset}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  {/* Temperature Slider */}
                  <div className="space-y-2 border-t border-black/[0.05] pt-3.5 dark:border-white/[0.07]">
                    <div className="flex items-center justify-between">
                      <span className="text-[13px] font-medium text-zinc-700 dark:text-zinc-300">
                        温度（Temperature）
                      </span>
                      <span className="tabular-nums rounded-full bg-zinc-900/[0.06] px-2.5 py-0.5 text-[13px] font-semibold text-zinc-900 dark:bg-white/[0.1] dark:text-zinc-100">
                        {activeCh.temperature.toFixed(2)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={1.5}
                      step={0.05}
                      value={activeCh.temperature}
                      onChange={(e) =>
                        patchActiveChannel({
                          temperature: Number(
                            parseFloat(e.target.value).toFixed(2)
                          ),
                        })
                      }
                      className="h-2 w-full cursor-pointer appearance-none rounded-full bg-zinc-200 accent-sky-600 dark:bg-zinc-800"
                    />
                    <div className="flex justify-between tabular-nums text-[11px] text-zinc-400">
                      <span>0.00 冷静稳定</span>
                      <span>0.75 自然均衡</span>
                      <span>1.50 放飞发散</span>
                    </div>
                  </div>

                  {/* max_tokens Stepper + Quick Chips */}
                  <div className="space-y-2 border-t border-black/[0.05] pt-3.5 dark:border-white/[0.07]">
                    <div className="flex items-center justify-between">
                      <span className="text-[13px] font-medium text-zinc-700 dark:text-zinc-300">
                        输出上限（max_tokens）
                      </span>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() =>
                            patchActiveChannel({
                              max_tokens: Math.max(256, activeCh.max_tokens - 256),
                            })
                          }
                          aria-label="减少 max_tokens"
                          className="flex h-9 w-9 items-center justify-center rounded-full border border-black/[0.08] bg-white/80 text-zinc-700 active:scale-95 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-200"
                        >
                          <Minus className="h-4 w-4" />
                        </button>
                        <span className="w-16 text-center tabular-nums text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                          {activeCh.max_tokens}
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            patchActiveChannel({
                              max_tokens: Math.min(4096, activeCh.max_tokens + 256),
                            })
                          }
                          aria-label="增加 max_tokens"
                          className="flex h-9 w-9 items-center justify-center rounded-full border border-black/[0.08] bg-white/80 text-zinc-700 active:scale-95 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-200"
                        >
                          <Plus className="h-4 w-4" />
                        </button>
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {MAX_TOKEN_PRESETS.map((val) => (
                        <button
                          key={val}
                          type="button"
                          onClick={() => patchActiveChannel({ max_tokens: val })}
                          className={`tabular-nums rounded-full px-3 py-1 text-[12px] font-medium transition ${
                            activeCh.max_tokens === val
                              ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                              : "border border-black/[0.07] bg-white/70 text-zinc-600 dark:border-white/[0.08] dark:bg-zinc-900/50 dark:text-zinc-400"
                          }`}
                        >
                          {val}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* reasoning_effort Segmented Control */}
                  <div className="space-y-2 border-t border-black/[0.05] pt-3.5 dark:border-white/[0.07]">
                    <span className="block text-[13px] font-medium text-zinc-700 dark:text-zinc-300">
                      思考深度（reasoning_effort）
                    </span>
                    <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                      {REASONING_OPTIONS.map((opt) => {
                        const selected = activeCh.reasoning_effort === opt.value;
                        return (
                          <button
                            key={opt.value || "default"}
                            type="button"
                            onClick={() =>
                              patchActiveChannel({ reasoning_effort: opt.value })
                            }
                            className={`h-10 rounded-[12px] px-2 text-[12px] font-medium transition active:scale-95 ${
                              selected
                                ? "bg-sky-600 text-white shadow-sm"
                                : "border border-black/[0.07] bg-white/75 text-zinc-700 dark:border-white/[0.09] dark:bg-zinc-900/60 dark:text-zinc-300"
                            }`}
                          >
                            {opt.label}
                          </button>
                        );
                      })}
                    </div>
                    {activeBrain === "main" && (
                      <p className="text-[12px] leading-relaxed text-amber-700/90 dark:text-amber-300/90">
                        建议保持“默认”或“轻思考”，完全关闭可能降低吐槽灵气
                      </p>
                    )}
                  </div>
                </div>
              </section>

              {/* Section 3: 行为与感官 */}
              <section className="space-y-2">
                <div className="flex items-center gap-1.5 px-1 text-[12px] font-semibold tracking-wide text-zinc-500 dark:text-zinc-400">
                  <Radio className="h-3.5 w-3.5" />
                  <span>行为与感官</span>
                </div>

                <div className="glass-card space-y-4 rounded-[24px] border border-black/[0.06] p-4 dark:border-white/[0.08]">
                  {/* Voice Mode */}
                  <div className="space-y-2">
                    <div className="flex items-center gap-1.5 text-[13px] font-medium text-zinc-700 dark:text-zinc-300">
                      <Volume2 className="h-4 w-4 text-zinc-500" />
                      <span>语音点缀模式</span>
                    </div>
                    <div className="grid grid-cols-2 gap-1.5 rounded-[16px] bg-black/[0.05] p-1 dark:bg-white/[0.07]">
                      {(
                        [
                          { value: "accent_only", label: "情绪点缀 accent_only" },
                          { value: "off", label: "关闭 off" },
                        ] as const
                      ).map((opt) => {
                        const active = draft.behavior.voice_mode === opt.value;
                        return (
                          <button
                            key={opt.value}
                            type="button"
                            onClick={() =>
                              setDraft({
                                ...draft,
                                behavior: {
                                  ...draft.behavior,
                                  voice_mode: opt.value,
                                },
                              })
                            }
                            className={`h-10 rounded-[12px] text-[13px] font-medium transition ${
                              active
                                ? "bg-white text-zinc-900 shadow-sm dark:bg-zinc-800 dark:text-zinc-50"
                                : "text-zinc-500 dark:text-zinc-400"
                            }`}
                          >
                            {opt.label}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  {/* Proactive Bubble Switch + 4 Thresholds */}
                  <div className="space-y-3 border-t border-black/[0.05] pt-3.5 dark:border-white/[0.07]">
                    <div className="flex items-center justify-between">
                      <div>
                        <p className="text-[14px] font-medium text-zinc-900 dark:text-zinc-100">
                          主动冒泡
                        </p>
                        <p className="text-[12px] text-zinc-500 dark:text-zinc-400">
                          清醒高精力且满足静默条件时，克制地主动搭话
                        </p>
                      </div>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={draft.behavior.proactive_bubble_enabled}
                        onClick={() =>
                          setDraft({
                            ...draft,
                            behavior: {
                              ...draft.behavior,
                              proactive_bubble_enabled:
                                !draft.behavior.proactive_bubble_enabled,
                            },
                          })
                        }
                        className={`relative inline-flex h-8 w-14 shrink-0 items-center rounded-full transition-colors ${
                          draft.behavior.proactive_bubble_enabled
                            ? "bg-emerald-500"
                            : "bg-zinc-300 dark:bg-zinc-700"
                        }`}
                      >
                        <span
                          className={`inline-block h-6 w-6 transform rounded-full bg-white shadow transition-transform ${
                            draft.behavior.proactive_bubble_enabled
                              ? "translate-x-7"
                              : "translate-x-1"
                          }`}
                        />
                      </button>
                    </div>

                    <div className="grid grid-cols-2 gap-3">
                      <label className="space-y-1">
                        <span className="block text-[12px] text-zinc-500 dark:text-zinc-400">
                          最低精力 (0~100)
                        </span>
                        <input
                          type="number"
                          min={0}
                          max={100}
                          step={5}
                          value={draft.behavior.proactive_min_energy}
                          onChange={(e) =>
                            setDraft({
                              ...draft,
                              behavior: {
                                ...draft.behavior,
                                proactive_min_energy: Number(e.target.value),
                              },
                            })
                          }
                          className="w-full tabular-nums rounded-[12px] border border-black/[0.08] bg-white/80 px-3 py-2 text-[16px] text-zinc-900 outline-none focus:border-sky-500 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50"
                        />
                      </label>

                      <label className="space-y-1">
                        <span className="block text-[12px] text-zinc-500 dark:text-zinc-400">
                          最低社交电量 (0~100)
                        </span>
                        <input
                          type="number"
                          min={0}
                          max={100}
                          step={5}
                          value={draft.behavior.proactive_min_battery}
                          onChange={(e) =>
                            setDraft({
                              ...draft,
                              behavior: {
                                ...draft.behavior,
                                proactive_min_battery: Number(e.target.value),
                              },
                            })
                          }
                          className="w-full tabular-nums rounded-[12px] border border-black/[0.08] bg-white/80 px-3 py-2 text-[16px] text-zinc-900 outline-none focus:border-sky-500 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50"
                        />
                      </label>

                      <label className="space-y-1">
                        <span className="block text-[12px] text-zinc-500 dark:text-zinc-400">
                          频道静默分钟 (1~1440)
                        </span>
                        <input
                          type="number"
                          min={1}
                          max={1440}
                          step={5}
                          value={draft.behavior.proactive_min_idle_minutes}
                          onChange={(e) =>
                            setDraft({
                              ...draft,
                              behavior: {
                                ...draft.behavior,
                                proactive_min_idle_minutes: Math.round(
                                  Number(e.target.value)
                                ),
                              },
                            })
                          }
                          className="w-full tabular-nums rounded-[12px] border border-black/[0.08] bg-white/80 px-3 py-2 text-[16px] text-zinc-900 outline-none focus:border-sky-500 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50"
                        />
                      </label>

                      <label className="space-y-1">
                        <span className="block text-[12px] text-zinc-500 dark:text-zinc-400">
                          冷场退潮小时 (0.5~168)
                        </span>
                        <input
                          type="number"
                          min={0.5}
                          max={168}
                          step={0.5}
                          value={draft.behavior.proactive_cold_cooldown_hours}
                          onChange={(e) =>
                            setDraft({
                              ...draft,
                              behavior: {
                                ...draft.behavior,
                                proactive_cold_cooldown_hours: Number(
                                  e.target.value
                                ),
                              },
                            })
                          }
                          className="w-full tabular-nums rounded-[12px] border border-black/[0.08] bg-white/80 px-3 py-2 text-[16px] text-zinc-900 outline-none focus:border-sky-500 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50"
                        />
                      </label>
                    </div>
                  </div>

                  {/* Surf RSS Feeds */}
                  <div className="space-y-2.5 border-t border-black/[0.05] pt-3.5 dark:border-white/[0.07]">
                    <div className="flex items-center justify-between">
                      <span className="inline-flex items-center gap-1.5 text-[13px] font-medium text-zinc-700 dark:text-zinc-300">
                        <Rss className="h-4 w-4 text-zinc-500" />
                        <span>冲浪 RSS 源</span>
                      </span>
                      <span className="tabular-nums text-[11px] text-zinc-400">
                        {draft.behavior.surf_feeds.length} 条
                      </span>
                    </div>

                    {draft.surf_feed_presets && draft.surf_feed_presets.length > 0 && (
                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <p className="text-[12px] text-zinc-500 dark:text-zinc-400">
                            精选预设（建议保持 3~5 个，别把摘要冲淡）
                          </p>
                          {draft.behavior.surf_feeds.length > 5 && (
                            <span className="shrink-0 text-[11px] font-medium text-amber-600 dark:text-amber-400">
                              已超 5 个
                            </span>
                          )}
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {draft.surf_feed_presets.map((preset) => {
                            const active = draft.behavior.surf_feeds.some(
                              (f) => f.url === preset.url || f.name === preset.name
                            );
                            return (
                              <button
                                key={preset.name}
                                type="button"
                                onClick={() => togglePresetFeed(preset)}
                                className={`inline-flex items-center gap-1 rounded-full px-3 py-1.5 text-[12px] font-medium transition active:scale-95 ${
                                  active
                                    ? "bg-sky-600 text-white shadow-sm"
                                    : "border border-black/[0.07] bg-white/75 text-zinc-700 hover:bg-zinc-100 dark:border-white/[0.09] dark:bg-zinc-900/60 dark:text-zinc-300"
                                }`}
                              >
                                {active ? (
                                  <Check className="h-3 w-3" />
                                ) : (
                                  <Plus className="h-3 w-3 opacity-70" />
                                )}
                                <span>{preset.name}</span>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {draft.behavior.surf_feeds.length === 0 ? (
                      <p className="rounded-[14px] border border-dashed border-black/[0.1] px-3 py-2.5 text-[12px] text-zinc-400 dark:border-white/[0.1]">
                        暂未配置冲浪 RSS 源，可在下方添加。
                      </p>
                    ) : (
                      <div className="space-y-2">
                        {draft.behavior.surf_feeds.map((feed, idx) => (
                          <div
                            key={`${feed.name}-${idx}`}
                            className="flex items-center justify-between gap-2 rounded-[14px] border border-black/[0.06] bg-white/75 px-3 py-2 dark:border-white/[0.08] dark:bg-zinc-900/60"
                          >
                            <div className="min-w-0 flex-1">
                              <p className="truncate text-[13px] font-medium text-zinc-900 dark:text-zinc-100">
                                {feed.name}
                              </p>
                              <p className="truncate text-[11px] text-zinc-500 dark:text-zinc-400">
                                {feed.url}
                              </p>
                            </div>
                            <button
                              type="button"
                              onClick={() => removeFeed(idx)}
                              aria-label={`删除 RSS 源 ${feed.name}`}
                              className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-zinc-400 transition hover:text-rose-500 active:scale-95"
                            >
                              <Trash2 className="h-4 w-4" />
                            </button>
                          </div>
                        ))}
                      </div>
                    )}

                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-[120px_1fr_auto]">
                      <input
                        type="text"
                        value={feedNameInput}
                        onChange={(e) => setFeedNameInput(e.target.value)}
                        placeholder="源名称"
                        className="rounded-[14px] border border-black/[0.08] bg-white/80 px-3 py-2 text-[16px] text-zinc-900 outline-none focus:border-sky-500 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50"
                      />
                      <input
                        type="url"
                        value={feedUrlInput}
                        onChange={(e) => setFeedUrlInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            addFeed();
                          }
                        }}
                        placeholder="https://example.com/rss.xml"
                        className="min-w-0 rounded-[14px] border border-black/[0.08] bg-white/80 px-3 py-2 text-[16px] text-zinc-900 outline-none focus:border-sky-500 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50"
                      />
                      <button
                        type="button"
                        onClick={addFeed}
                        className="flex h-11 items-center justify-center gap-1 rounded-[14px] bg-zinc-900 px-4 text-[14px] font-medium text-white transition active:scale-95 dark:bg-zinc-100 dark:text-zinc-900"
                      >
                        <Plus className="h-4 w-4" />
                        <span>添加</span>
                      </button>
                    </div>
                  </div>
                </div>
              </section>
            </>
          )}
        </div>
      </div>

      {/* Floating Dirty-State Action Pill */}
      {isDirty && (
        <div className="pointer-events-none fixed inset-x-0 bottom-[max(16px,env(safe-area-inset-bottom))] z-40 flex justify-center px-4">
          <div className="pointer-events-auto flex items-center gap-2 rounded-full border border-black/[0.08] bg-white/88 p-1.5 shadow-2xl backdrop-blur-2xl dark:border-white/[0.12] dark:bg-zinc-900/90">
            <button
              type="button"
              onClick={handleReset}
              disabled={saving}
              className="flex h-11 items-center gap-1.5 rounded-full px-4 text-[14px] font-medium text-zinc-600 transition hover:bg-black/[0.05] active:scale-95 disabled:opacity-50 dark:text-zinc-300 dark:hover:bg-white/[0.08]"
            >
              <RotateCcw className="h-4 w-4" />
              <span>还原</span>
            </button>
            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={saving}
              className="flex h-11 items-center gap-2 rounded-full bg-sky-600 px-5 text-[14px] font-semibold text-white shadow-md transition hover:bg-sky-500 active:scale-95 disabled:opacity-60"
            >
              {saving ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Check className="h-4 w-4" />
              )}
              <span>{saving ? "保存中…" : "保存并热生效"}</span>
            </button>
          </div>
        </div>
      )}
    </div>,
    document.body
  );
}
