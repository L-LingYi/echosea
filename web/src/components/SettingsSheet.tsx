import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import {
  Brain,
  Check,
  ChevronDown,
  ChevronUp,
  Compass,
  Eye,
  Loader2,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Server,
  Sparkles,
  Trash2,
  Volume2,
  X,
} from "lucide-react";
import {
  ApiError,
  fetchConfig,
  patchConfig,
  probeProviderModels,
  testWebSearch,
} from "../api/client";
import type {
  BrainChannelConfig,
  BrainChannelKey,
  EditableConfig,
  ProviderConfig,
  ProviderPreset,
  ReasoningEffort,
  SearchStrategy,
  SearchTestResponse,
} from "../types/console";

interface SettingsSheetProps {
  open: boolean;
  token: string;
  onClose: () => void;
  onSaved?: (cfg: EditableConfig) => void;
  onUnauthorized?: () => void;
}

type SettingsTab = "persona" | "models" | "senses" | "behavior";

const SETTINGS_TABS: Array<{
  key: SettingsTab;
  label: string;
  desc: string;
  icon: typeof Sparkles;
}> = [
  { key: "persona", label: "人设", desc: "称呼、外号与底色锚点", icon: Sparkles },
  { key: "models", label: "模型", desc: "供应商池与四脑区路由", icon: Brain },
  { key: "senses", label: "感官", desc: "语音音色与联网搜索", icon: Eye },
  { key: "behavior", label: "行为", desc: "主动冒泡与冲浪订阅源", icon: Compass },
];

const BRAIN_META: Array<{
  key: BrainChannelKey;
  label: string;
  desc: string;
}> = [
  {
    key: "subconscious",
    label: "潜意识",
    desc: "直觉独白与意图判定，建议低延迟快模型",
  },
  {
    key: "main",
    label: "主脑",
    desc: "日常气泡对话与语气表达，追求松弛自然",
  },
  {
    key: "dream",
    label: "夜间做梦",
    desc: "每日记忆沉淀、群梗进化与人格微调提案",
  },
  {
    key: "vision",
    label: "视觉看图",
    desc: "群聊按需看图与表情包偷图自动打标签",
  },
];

const REASONING_OPTIONS: Array<{ value: ReasoningEffort; label: string }> = [
  { value: "", label: "跟随默认" },
  { value: "none", label: "none" },
  { value: "low", label: "low" },
  { value: "medium", label: "medium" },
  { value: "high", label: "high" },
];

const SEARCH_STRATEGIES: Array<{
  value: SearchStrategy;
  label: string;
  hint: string;
}> = [
  {
    value: "tavily_first",
    label: "Tavily 优先",
    hint: "Tavily 失败或空结果自动降级 DeepSeek",
  },
  {
    value: "deepseek_first",
    label: "DeepSeek 优先",
    hint: "DeepSeek 官方搜索优先，失败降级 Tavily",
  },
  { value: "tavily_only", label: "仅 Tavily", hint: "仅使用 Tavily 搜索" },
  {
    value: "deepseek_only",
    label: "仅 DeepSeek",
    hint: "仅使用 DeepSeek 官方搜索",
  },
  {
    value: "searxng_only",
    label: "仅 SearXNG",
    hint: "仅使用自建 SearXNG 实例",
  },
];

const INPUT_CLASS =
  "w-full rounded-[14px] border border-black/[0.08] bg-[#F5F5F7]/80 px-3.5 py-2.5 text-[14px] text-zinc-900 placeholder:text-zinc-400 outline-none transition focus:border-blue-500 focus:bg-white dark:border-white/[0.1] dark:bg-white/[0.05] dark:text-zinc-50 dark:placeholder:text-zinc-500 dark:focus:border-blue-400 dark:focus:bg-[#1C1C20]";

function deepCloneConfig(cfg: EditableConfig): EditableConfig {
  return JSON.parse(JSON.stringify(cfg)) as EditableConfig;
}

export function SettingsSheet({
  open,
  token,
  onClose,
  onSaved,
  onUnauthorized,
}: SettingsSheetProps) {
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveToast, setSaveToast] = useState<string | null>(null);

  const [initial, setInitial] = useState<EditableConfig | null>(null);
  const [draft, setDraft] = useState<EditableConfig | null>(null);

  const [activeTab, setActiveTab] = useState<SettingsTab>("persona");
  const [activeBrain, setActiveBrain] = useState<BrainChannelKey>("subconscious");

  // Persona inputs
  const [aliasInput, setAliasInput] = useState("");
  const [anchorInput, setAnchorInput] = useState("");

  // Provider inputs & probe states
  const [expandedProviderId, setExpandedProviderId] = useState<string | null>(null);
  const [customModelInputs, setCustomModelInputs] = useState<Record<string, string>>({});
  const [probingId, setProbingId] = useState<string | null>(null);
  const [probeMessages, setProbeMessages] = useState<
    Record<string, { ok: boolean; text: string; fetchedModels?: string[] }>
  >({});

  // Search test state
  const [searchQuery, setSearchQuery] = useState("2026 B站热梗");
  const [testingSearch, setTestingSearch] = useState(false);
  const [searchResult, setSearchResult] = useState<SearchTestResponse | null>(null);

  // Feed inputs
  const [feedNameInput, setFeedNameInput] = useState("");
  const [feedUrlInput, setFeedUrlInput] = useState("");

  useEffect(() => {
    if (!open) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKey);
    };
  }, [open, onClose]);

  useEffect(() => {
    if (!open || !token) return;
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    setSaveError(null);
    setSaveToast(null);
    fetchConfig(token)
      .then((cfg) => {
        if (cancelled) return;
        setInitial(deepCloneConfig(cfg));
        setDraft(deepCloneConfig(cfg));
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized?.();
          return;
        }
        setLoadError(err instanceof Error ? err.message : "加载配置失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, token, onUnauthorized, reload]);

  const isDirty = useMemo(() => {
    if (!initial || !draft) return false;
    return (
      JSON.stringify({
        persona: initial.persona,
        providers: initial.providers,
        channels: initial.channels,
        behavior: initial.behavior,
      }) !==
      JSON.stringify({
        persona: draft.persona,
        providers: draft.providers,
        channels: draft.channels,
        behavior: draft.behavior,
      })
    );
  }, [initial, draft]);

  if (!open || typeof document === "undefined") return null;

  // --- Persona helpers ---
  const addAlias = () => {
    if (!draft) return;
    const v = aliasInput.trim();
    if (!v || draft.persona.self_aliases.includes(v)) {
      setAliasInput("");
      return;
    }
    setDraft({
      ...draft,
      persona: {
        ...draft.persona,
        self_aliases: [...draft.persona.self_aliases, v],
      },
    });
    setAliasInput("");
  };

  const removeAlias = (alias: string) => {
    if (!draft) return;
    setDraft({
      ...draft,
      persona: {
        ...draft.persona,
        self_aliases: draft.persona.self_aliases.filter((a) => a !== alias),
      },
    });
  };

  const addAnchor = () => {
    if (!draft) return;
    const v = anchorInput.trim();
    if (!v || draft.persona.anchors.length >= 6) return;
    setDraft({
      ...draft,
      persona: {
        ...draft.persona,
        anchors: [...draft.persona.anchors, v],
      },
    });
    setAnchorInput("");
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
        anchors: draft.persona.anchors.filter((_, idx) => idx !== index),
      },
    });
  };

  // --- Provider helpers ---
  const addProviderFromPreset = (preset: ProviderPreset) => {
    if (!draft) return;
    let newId = preset.id;
    let suffix = 2;
    while (draft.providers.some((p) => p.id === newId)) {
      newId = `${preset.id}_${suffix}`;
      suffix += 1;
    }
    const added: ProviderConfig = {
      id: newId,
      label: suffix > 2 ? `${preset.label} ${suffix - 1}` : preset.label,
      default_base_url: preset.default_base_url,
      base_url_env: preset.base_url_env,
      api_key_env: preset.api_key_env,
      fallback_api_key_env: preset.fallback_api_key_env,
      key_configured: false,
      extra_headers: { ...preset.extra_headers },
      models: [...preset.models],
    };
    setDraft({
      ...draft,
      providers: [...draft.providers, added],
    });
    setExpandedProviderId(newId);
  };

  const updateProvider = (id: string, patch: Partial<ProviderConfig>) => {
    if (!draft) return;
    setDraft({
      ...draft,
      providers: draft.providers.map((p) => (p.id === id ? { ...p, ...patch } : p)),
    });
  };

  const removeProvider = (id: string) => {
    if (!draft || draft.providers.length <= 1) return;
    const remaining = draft.providers.filter((p) => p.id !== id);
    const fallbackProvId = remaining[0].id;
    const nextChannels = { ...draft.channels };
    (["subconscious", "main", "dream", "vision"] as BrainChannelKey[]).forEach((k) => {
      if (nextChannels[k].provider === id) {
        nextChannels[k] = { ...nextChannels[k], provider: fallbackProvId };
      }
    });
    setDraft({
      ...draft,
      providers: remaining,
      channels: nextChannels,
    });
  };

  const addModelToProvider = (providerId: string, modelName?: string) => {
    if (!draft) return;
    const raw = (modelName ?? customModelInputs[providerId] ?? "").trim();
    if (!raw) return;
    const prov = draft.providers.find((p) => p.id === providerId);
    if (!prov || prov.models.includes(raw)) {
      setCustomModelInputs((prev) => ({ ...prev, [providerId]: "" }));
      return;
    }
    updateProvider(providerId, { models: [...prov.models, raw] });
    if (!modelName) {
      setCustomModelInputs((prev) => ({ ...prev, [providerId]: "" }));
    }
  };

  const removeModelFromProvider = (providerId: string, modelName: string) => {
    if (!draft) return;
    const prov = draft.providers.find((p) => p.id === providerId);
    if (!prov) return;
    updateProvider(providerId, {
      models: prov.models.filter((m) => m !== modelName),
    });
  };

  const handleProbeProvider = async (providerId: string) => {
    setProbingId(providerId);
    setProbeMessages((prev) => ({
      ...prev,
      [providerId]: { ok: true, text: "正在探测 /models…" },
    }));
    try {
      const res = await probeProviderModels(token, providerId);
      setProbeMessages((prev) => ({
        ...prev,
        [providerId]: {
          ok: res.ok,
          text: res.ok
            ? `拉取成功：共 ${res.count} 个模型（${res.elapsed_ms}ms），点选胶囊加入模型库`
            : res.error || "探测失败",
          fetchedModels: res.models,
        },
      }));
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized?.();
        return;
      }
      setProbeMessages((prev) => ({
        ...prev,
        [providerId]: {
          ok: false,
          text:
            err instanceof Error
              ? err.message
              : "拉取失败（如刚新增供应商，请先点击下方保存并热生效）",
        },
      }));
    } finally {
      setProbingId(null);
    }
  };

  // --- Channel helpers ---
  const updateChannel = (
    brain: BrainChannelKey,
    patch: Partial<BrainChannelConfig>
  ) => {
    if (!draft) return;
    setDraft({
      ...draft,
      channels: {
        ...draft.channels,
        [brain]: {
          ...draft.channels[brain],
          ...patch,
        },
      },
    });
  };

  // --- Search test ---
  const handleTestSearch = async () => {
    if (!draft || !searchQuery.trim()) return;
    setTestingSearch(true);
    setSearchResult(null);
    try {
      const res = await testWebSearch(
        token,
        searchQuery.trim(),
        draft.behavior.search_strategy
      );
      setSearchResult(res);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized?.();
        return;
      }
      setSearchResult({
        ok: false,
        query: searchQuery.trim(),
        strategy: draft.behavior.search_strategy,
        engine: "none",
        elapsed_ms: 0,
        items: [],
        errors: [err instanceof Error ? err.message : "测试请求失败"],
      });
    } finally {
      setTestingSearch(false);
    }
  };

  // --- Feed helpers ---
  const addFeed = () => {
    if (!draft) return;
    const name = feedNameInput.trim();
    const url = feedUrlInput.trim();
    if (!name || !url) return;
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
        surf_feeds: draft.behavior.surf_feeds.filter((_, idx) => idx !== index),
      },
    });
  };

  const togglePresetFeed = (name: string, url: string) => {
    if (!draft) return;
    const exists = draft.behavior.surf_feeds.some((f) => f.url === url);
    if (exists) {
      setDraft({
        ...draft,
        behavior: {
          ...draft.behavior,
          surf_feeds: draft.behavior.surf_feeds.filter((f) => f.url !== url),
        },
      });
    } else {
      setDraft({
        ...draft,
        behavior: {
          ...draft.behavior,
          surf_feeds: [...draft.behavior.surf_feeds, { name, url }],
        },
      });
    }
  };

  // --- Save & Reset ---
  const handleReset = () => {
    if (!initial) return;
    setDraft(deepCloneConfig(initial));
    setSaveError(null);
    setSaveToast(null);
  };

  const handleSave = async () => {
    if (!draft) return;
    setSaving(true);
    setSaveError(null);
    setSaveToast(null);
    try {
      const updated = await patchConfig(token, {
        persona: draft.persona,
        providers: draft.providers.map(({ key_configured: _kc, ...rest }) => rest),
        channels: draft.channels,
        behavior: draft.behavior,
      });
      setInitial(deepCloneConfig(updated));
      setDraft(deepCloneConfig(updated));
      setSaveToast("已写入 models.yaml 并即时热生效");
      onSaved?.(updated);
      window.setTimeout(() => setSaveToast(null), 2600);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized?.();
        return;
      }
      setSaveError(err instanceof Error ? err.message : "保存失败，请检查参数");
    } finally {
      setSaving(false);
    }
  };

  const currentBrainCfg = draft?.channels[activeBrain];
  const boundProvider = draft?.providers.find(
    (p) => p.id === currentBrainCfg?.provider
  );
  const modelCandidateList =
    boundProvider && boundProvider.models.length > 0
      ? boundProvider.models
      : draft?.model_presets || [];

  return createPortal(
    <div
      className="fixed inset-0 z-[60] flex items-end justify-center sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label="配置中心"
    >
      {/* Backdrop */}
      <div
        className="fixed inset-0 bg-black/35 backdrop-blur-[6px] dark:bg-black/60"
        onClick={onClose}
      />

      {/* Apple macOS System Settings / Xiaomi HyperOS Sheet Container */}
      <div className="relative z-10 flex h-[92dvh] w-full max-w-[600px] flex-col overflow-hidden rounded-t-[28px] border-t border-black/[0.08] bg-[#F5F5F7] shadow-2xl dark:border-white/[0.1] dark:bg-[#09090B] sm:h-[88dvh] sm:rounded-[26px] sm:border md:h-[84dvh] md:max-w-[920px]">
        {/* Top Frosted Header */}
        <div className="glass-surface shrink-0 border-b border-black/[0.06] px-5 pt-2.5 pb-3 dark:border-white/[0.08] md:px-6 md:py-4">
          <div className="mx-auto mb-2.5 h-1 w-10 rounded-full bg-zinc-300 dark:bg-zinc-700 sm:hidden" />

          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0">
              <h2 className="truncate text-[17px] font-semibold tracking-tight text-zinc-900 dark:text-zinc-50 md:text-[18px]">
                详细配置中心
              </h2>
              <p className="mt-0.5 truncate text-[12px] text-zinc-500 dark:text-zinc-400">
                编辑 models.yaml · 密钥由服务端环境变量提供
              </p>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭配置中心"
              className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-black/[0.05] text-zinc-600 transition hover:bg-black/[0.09] active:scale-95 dark:bg-white/[0.08] dark:text-zinc-300 dark:hover:bg-white/[0.14]"
            >
              <X className="h-5 w-5" />
            </button>
          </div>

          {/* Mobile Segmented 4-Tab Bar (< md) */}
          <div className="mt-3 grid grid-cols-4 gap-1 rounded-[14px] bg-black/[0.05] p-1 dark:bg-white/[0.07] md:hidden">
            {SETTINGS_TABS.map((t) => {
              const active = activeTab === t.key;
              return (
                <button
                  key={t.key}
                  type="button"
                  onClick={() => setActiveTab(t.key)}
                  className={`rounded-[10px] py-2 text-[13px] font-semibold transition ${
                    active
                      ? "bg-white text-zinc-900 shadow-sm dark:bg-zinc-800 dark:text-zinc-50"
                      : "text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
                  }`}
                >
                  {t.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* Responsive Body: Desktop Left Sidebar + Right Scrollable Pane */}
        <div className="flex min-h-0 flex-1 overflow-hidden">
          {/* macOS Settings Left Navigation (>= md) */}
          <nav
            aria-label="配置分类"
            className="hidden w-[216px] overflow-y-auto shrink-0 flex-col gap-1 border-r border-black/[0.06] bg-white/45 p-3 dark:border-white/[0.07] dark:bg-zinc-950/35 md:flex"
          >
            {SETTINGS_TABS.map((t) => {
              const active = activeTab === t.key;
              const TabIcon = t.icon;
              return (
                <button
                  key={t.key}
                  type="button"
                  onClick={() => setActiveTab(t.key)}
                  className={`flex items-center gap-2.5 rounded-[14px] px-3 py-2.5 text-left transition ${
                    active
                      ? "bg-blue-600 text-white shadow-sm"
                      : "text-zinc-700 hover:bg-black/[0.04] dark:text-zinc-300 dark:hover:bg-white/[0.06]"
                  }`}
                >
                  <span
                    className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-[9px] ${
                      active
                        ? "bg-white/15 text-white"
                        : "bg-black/[0.045] text-zinc-500 dark:bg-white/[0.07] dark:text-zinc-400"
                    }`}
                  >
                    <TabIcon className="h-3.5 w-3.5" />
                  </span>
                  <div className="min-w-0">
                    <div className="text-[13.5px] font-semibold leading-tight">
                      {t.label}
                    </div>
                    <div
                      className={`mt-0.5 truncate text-[11px] ${
                        active
                          ? "text-white/85"
                          : "text-zinc-400 dark:text-zinc-500"
                      }`}
                    >
                      {t.desc}
                    </div>
                  </div>
                </button>
              );
            })}
          </nav>

          {/* Scrollable Content */}
          <div key={activeTab} className="min-h-0 min-w-0 flex-1 overflow-y-auto px-4 py-4 pb-6 space-y-4 md:px-6 md:py-5">
          {loading ? (
            <div className="flex flex-col items-center justify-center py-20 text-zinc-500 dark:text-zinc-400">
              <Loader2 className="h-6 w-6 animate-spin text-blue-500" />
              <p className="mt-2.5 text-[13px]">正在读取配置…</p>
            </div>
          ) : loadError ? (
            <div className="rounded-[18px] border border-rose-500/20 bg-rose-50 p-4 text-[13px] text-rose-600 dark:bg-rose-500/10 dark:text-rose-400">
              {loadError}
              <button type="button" onClick={() => setReload((n) => n + 1)} className="ml-3 font-medium underline">重试</button>
            </div>
          ) : draft ? (
            <>
              {/* TAB 1: 人设 */}
              {activeTab === "persona" && (
                <section className="surface-card rounded-[22px] p-4 space-y-4">
                  <div className="flex items-center gap-2">
                    <div className="flex h-7 w-7 items-center justify-center rounded-full bg-blue-500/10 text-blue-600 dark:bg-blue-400/15 dark:text-blue-400">
                      <Sparkles className="h-3.5 w-3.5" />
                    </div>
                    <h3 className="text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                      人格底色与自称
                    </h3>
                  </div>

                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                      主名字
                    </label>
                    <input
                      type="text"
                      value={draft.persona.name}
                      onChange={(e) =>
                        setDraft({
                          ...draft,
                          persona: { ...draft.persona, name: e.target.value },
                        })
                      }
                      maxLength={32}
                      className={INPUT_CLASS}
                      placeholder="例如：小呆呆"
                    />
                  </div>

                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                      自称 / 群友常用外号（非 @ 也能自然感知）
                    </label>
                    <div className="mb-2.5 flex flex-wrap gap-1.5">
                      {draft.persona.self_aliases.map((alias) => (
                        <span
                          key={alias}
                          className="inline-flex items-center gap-1 rounded-full bg-blue-500/10 px-3 py-1 text-[12px] font-medium text-blue-600 dark:bg-blue-400/15 dark:text-blue-300"
                        >
                          {alias}
                          <button
                            type="button"
                            onClick={() => removeAlias(alias)}
                            className="rounded-full p-0.5 hover:bg-blue-500/15"
                            aria-label={`移除外号 ${alias}`}
                          >
                            <X className="h-3 w-3" />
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
                        placeholder="输入新称呼回车添加"
                        className={INPUT_CLASS}
                      />
                      <button
                        type="button"
                        onClick={addAlias}
                        className="inline-flex shrink-0 items-center gap-1 rounded-[14px] bg-blue-500/10 px-3.5 py-2 text-[13px] font-semibold text-blue-600 transition hover:bg-blue-500/15 active:scale-95 dark:bg-blue-400/15 dark:text-blue-300"
                      >
                        <Plus className="h-4 w-4" />
                        添加
                      </button>
                    </div>
                  </div>

                  <div>
                    <div className="mb-1.5 flex items-center justify-between">
                      <label className="text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                        生活底色锚点（最多 6 条）
                      </label>
                      <span className="text-[12px] tabular-nums text-zinc-400 dark:text-zinc-500">
                        {draft.persona.anchors.length}/6
                      </span>
                    </div>
                    <div className="space-y-2">
                      {draft.persona.anchors.map((anchor, idx) => (
                        <div key={idx} className="flex items-center gap-2">
                          <input
                            type="text"
                            value={anchor}
                            onChange={(e) => updateAnchor(idx, e.target.value)}
                            className={INPUT_CLASS}
                          />
                          <button
                            type="button"
                            onClick={() => removeAnchor(idx)}
                            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[14px] text-zinc-400 transition hover:bg-rose-500/10 hover:text-rose-500"
                            aria-label="删除底色锚点"
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        </div>
                      ))}
                      {draft.persona.anchors.length < 6 && (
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
                            placeholder="新增一条性格锚点…"
                            className={INPUT_CLASS}
                          />
                          <button
                            type="button"
                            onClick={addAnchor}
                            className="inline-flex shrink-0 items-center gap-1 rounded-[14px] bg-blue-500/10 px-3.5 py-2 text-[13px] font-semibold text-blue-600 transition hover:bg-blue-500/15 active:scale-95 dark:bg-blue-400/15 dark:text-blue-300"
                          >
                            <Plus className="h-4 w-4" />
                            添加
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                </section>
              )}

              {/* TAB 2: 模型（供应商与模型库 + 四脑区路由） */}
              {activeTab === "models" && (
                <>
                  {/* Card A: Providers & Model Library */}
                  <section className="surface-card rounded-[22px] p-4 space-y-3.5">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <div className="flex h-7 w-7 items-center justify-center rounded-full bg-blue-500/10 text-blue-600 dark:bg-blue-400/15 dark:text-blue-400">
                          <Server className="h-3.5 w-3.5" />
                        </div>
                        <h3 className="text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                          供应商与模型库
                        </h3>
                      </div>
                      <span className="text-[12px] text-zinc-400 dark:text-zinc-500">
                        共 {draft.providers.length} 个
                      </span>
                    </div>

                    <div className="space-y-2.5">
                      {draft.providers.map((prov) => {
                        const expanded = expandedProviderId === prov.id;
                        const probeInfo = probeMessages[prov.id];
                        return (
                          <div
                            key={prov.id}
                            className="rounded-[18px] border border-black/[0.06] bg-[#F5F5F7]/70 p-3.5 space-y-3 dark:border-white/[0.07] dark:bg-white/[0.03]"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <button
                                type="button"
                                onClick={() =>
                                  setExpandedProviderId(expanded ? null : prov.id)
                                }
                                className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
                              >
                                <span
                                  className={`h-2.5 w-2.5 shrink-0 rounded-full ${
                                    prov.key_configured
                                      ? "bg-emerald-500"
                                      : "bg-zinc-300 dark:bg-zinc-600"
                                  }`}
                                  title={
                                    prov.key_configured
                                      ? "环境变量 Key 已就绪"
                                      : "服务器环境变量未配置"
                                  }
                                />
                                <div className="min-w-0 flex-1">
                                  <div className="flex items-center gap-1.5">
                                    <span className="truncate text-[14px] font-semibold text-zinc-900 dark:text-zinc-50">
                                      {prov.label}
                                    </span>
                                    <span className="rounded-md bg-black/[0.05] px-1.5 py-0.5 font-mono text-[10px] text-zinc-500 dark:bg-white/[0.08] dark:text-zinc-400">
                                      {prov.id}
                                    </span>
                                  </div>
                                  <p className="mt-0.5 truncate font-mono text-[11px] text-zinc-500 dark:text-zinc-400">
                                    {prov.api_key_env} ·{" "}
                                    {prov.key_configured ? "Key 就绪" : "未配环境变量"}
                                  </p>
                                </div>
                                {expanded ? (
                                  <ChevronUp className="h-4 w-4 shrink-0 text-zinc-400" />
                                ) : (
                                  <ChevronDown className="h-4 w-4 shrink-0 text-zinc-400" />
                                )}
                              </button>

                              <div className="flex shrink-0 items-center gap-1.5">
                                <button
                                  type="button"
                                  onClick={() => handleProbeProvider(prov.id)}
                                  disabled={probingId === prov.id}
                                  className="inline-flex items-center gap-1 rounded-full bg-blue-500/10 px-3 py-1.5 text-[12px] font-semibold text-blue-600 transition hover:bg-blue-500/15 active:scale-95 disabled:opacity-50 dark:bg-blue-400/15 dark:text-blue-300"
                                >
                                  {probingId === prov.id ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                  ) : (
                                    <RefreshCw className="h-3.5 w-3.5" />
                                  )}
                                  拉取模型
                                </button>
                                {draft.providers.length > 1 && (
                                  <button
                                    type="button"
                                    onClick={() => removeProvider(prov.id)}
                                    className="flex h-8 w-8 items-center justify-center rounded-full text-zinc-400 transition hover:bg-rose-500/10 hover:text-rose-500"
                                    aria-label={`删除供应商 ${prov.label}`}
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                )}
                              </div>
                            </div>

                            {probeInfo && (
                              <div
                                className={`rounded-[14px] px-3 py-2.5 text-[12px] ${
                                  probeInfo.ok
                                    ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                    : "bg-rose-500/10 text-rose-600 dark:text-rose-400"
                                }`}
                              >
                                <p>{probeInfo.text}</p>
                                {probeInfo.fetchedModels &&
                                  probeInfo.fetchedModels.length > 0 && (
                                    <div className="mt-2 flex max-h-28 flex-wrap gap-1.5 overflow-y-auto">
                                      {probeInfo.fetchedModels.map((mid) => {
                                        const inLib = prov.models.includes(mid);
                                        return (
                                          <button
                                            key={mid}
                                            type="button"
                                            onClick={() =>
                                              inLib
                                                ? removeModelFromProvider(prov.id, mid)
                                                : addModelToProvider(prov.id, mid)
                                            }
                                            className={`rounded-full px-2.5 py-1 font-mono text-[11px] font-medium transition ${
                                              inLib
                                                ? "bg-emerald-500 text-white"
                                                : "bg-white text-zinc-700 hover:bg-emerald-500/15 dark:bg-zinc-800 dark:text-zinc-200"
                                            }`}
                                          >
                                            {inLib ? "✓ " : "+ "}
                                            {mid}
                                          </button>
                                        );
                                      })}
                                    </div>
                                  )}
                              </div>
                            )}

                            {/* Saved model capsules */}
                            <div className="flex flex-wrap gap-1.5">
                              {prov.models.map((m) => (
                                <span
                                  key={m}
                                  className="inline-flex items-center gap-1 rounded-full border border-black/[0.06] bg-white px-2.5 py-1 font-mono text-[11px] text-zinc-700 dark:border-white/[0.08] dark:bg-zinc-900 dark:text-zinc-200"
                                >
                                  {m}
                                  <button
                                    type="button"
                                    onClick={() => removeModelFromProvider(prov.id, m)}
                                    className="text-zinc-400 hover:text-rose-500"
                                    aria-label={`移除模型 ${m}`}
                                  >
                                    <X className="h-3 w-3" />
                                  </button>
                                </span>
                              ))}
                            </div>

                            {expanded && (
                              <div className="space-y-3 border-t border-black/[0.06] pt-3 dark:border-white/[0.07]">
                                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                                  <div>
                                    <label className="mb-1 block text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                                      显示名称
                                    </label>
                                    <input
                                      type="text"
                                      value={prov.label}
                                      onChange={(e) =>
                                        updateProvider(prov.id, { label: e.target.value })
                                      }
                                      className={INPUT_CLASS}
                                    />
                                  </div>
                                  <div>
                                    <label className="mb-1 block text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                                      Key 环境变量名（非明文 Key）
                                    </label>
                                    <input
                                      type="text"
                                      value={prov.api_key_env}
                                      onChange={(e) =>
                                        updateProvider(prov.id, {
                                          api_key_env: e.target.value.toUpperCase(),
                                        })
                                      }
                                      className={`${INPUT_CLASS} font-mono`}
                                    />
                                  </div>
                                </div>
                                <div>
                                  <label className="mb-1 block text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                                    OpenAI 兼容 Base URL
                                  </label>
                                  <input
                                    type="url"
                                    value={prov.default_base_url}
                                    onChange={(e) =>
                                      updateProvider(prov.id, {
                                        default_base_url: e.target.value,
                                      })
                                    }
                                    className={`${INPUT_CLASS} font-mono`}
                                  />
                                </div>
                                <div className="flex gap-2">
                                  <input
                                    type="text"
                                    value={customModelInputs[prov.id] || ""}
                                    onChange={(e) =>
                                      setCustomModelInputs((prev) => ({
                                        ...prev,
                                        [prov.id]: e.target.value,
                                      }))
                                    }
                                    onKeyDown={(e) => {
                                      if (e.key === "Enter") {
                                        e.preventDefault();
                                        addModelToProvider(prov.id);
                                      }
                                    }}
                                    placeholder="手动添加模型 ID（如 deepseek-chat）"
                                    className={`${INPUT_CLASS} font-mono`}
                                  />
                                  <button
                                    type="button"
                                    onClick={() => addModelToProvider(prov.id)}
                                    className="shrink-0 rounded-[14px] bg-blue-500/10 px-3.5 py-2 text-[13px] font-semibold text-blue-600 transition hover:bg-blue-500/15 dark:bg-blue-400/15 dark:text-blue-300"
                                  >
                                    加入库
                                  </button>
                                </div>
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>

                    {/* Add from presets */}
                    {draft.provider_presets && draft.provider_presets.length > 0 && (
                      <div>
                        <p className="mb-2 text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                          从内置预设快速添加
                        </p>
                        <div className="flex flex-wrap gap-1.5">
                          {draft.provider_presets.map((preset) => (
                            <button
                              key={preset.preset_id}
                              type="button"
                              onClick={() => addProviderFromPreset(preset)}
                              className="inline-flex items-center gap-1 rounded-full border border-black/[0.08] bg-white px-3 py-1.5 text-[12px] font-medium text-zinc-700 transition hover:border-blue-500/40 hover:bg-blue-500/5 hover:text-blue-600 active:scale-95 dark:border-white/[0.1] dark:bg-white/[0.04] dark:text-zinc-200 dark:hover:border-blue-400/40 dark:hover:text-blue-300"
                            >
                              <Plus className="h-3.5 w-3.5" />
                              {preset.label}
                            </button>
                          ))}
                        </div>
                      </div>
                    )}
                  </section>

                  {/* Card B: 4-Brain Channel Routing */}
                  <section className="surface-card rounded-[22px] p-4 space-y-4">
                    <div className="flex items-center gap-2">
                      <div className="flex h-7 w-7 items-center justify-center rounded-full bg-blue-500/10 text-blue-600 dark:bg-blue-400/15 dark:text-blue-400">
                        <Brain className="h-3.5 w-3.5" />
                      </div>
                      <h3 className="text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                        四脑区模型路由
                      </h3>
                    </div>

                    <div className="grid grid-cols-4 gap-1 rounded-[14px] bg-black/[0.05] p-1 dark:bg-white/[0.07]">
                      {BRAIN_META.map((b) => {
                        const active = activeBrain === b.key;
                        return (
                          <button
                            key={b.key}
                            type="button"
                            onClick={() => setActiveBrain(b.key)}
                            className={`rounded-[10px] py-2 text-[12px] font-semibold transition ${
                              active
                                ? "bg-white text-zinc-900 shadow-sm dark:bg-zinc-800 dark:text-zinc-50"
                                : "text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
                            }`}
                          >
                            {b.label}
                          </button>
                        );
                      })}
                    </div>

                    {currentBrainCfg && (
                      <div className="space-y-3.5">
                        <p className="text-[12px] text-zinc-500 dark:text-zinc-400">
                          {BRAIN_META.find((b) => b.key === activeBrain)?.desc}
                        </p>

                        <div>
                          <label className="mb-1.5 block text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                            绑定供应商
                          </label>
                          <select
                            value={currentBrainCfg.provider}
                            onChange={(e) =>
                              updateChannel(activeBrain, { provider: e.target.value })
                            }
                            className={INPUT_CLASS}
                          >
                            {draft.providers.map((p) => (
                              <option key={p.id} value={p.id}>
                                {p.label} ({p.id})
                                {p.key_configured ? " · Key就绪" : " · 未配Key"}
                              </option>
                            ))}
                          </select>
                        </div>

                        <div>
                          <label className="mb-1.5 block text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                            主模型 (model)
                          </label>
                          <input
                            type="text"
                            value={currentBrainCfg.model}
                            onChange={(e) =>
                              updateChannel(activeBrain, { model: e.target.value })
                            }
                            className={`${INPUT_CLASS} font-mono`}
                          />
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {modelCandidateList.map((preset) => {
                              const selected = currentBrainCfg.model === preset;
                              return (
                                <button
                                  key={preset}
                                  type="button"
                                  onClick={() =>
                                    updateChannel(activeBrain, { model: preset })
                                  }
                                  className={`rounded-full px-2.5 py-1 font-mono text-[11px] font-medium transition ${
                                    selected
                                      ? "bg-blue-500 text-white shadow-sm"
                                      : "bg-black/[0.05] text-zinc-600 hover:bg-blue-500/10 hover:text-blue-600 dark:bg-white/[0.07] dark:text-zinc-300 dark:hover:text-blue-300"
                                  }`}
                                >
                                  {preset}
                                </button>
                              );
                            })}
                          </div>
                        </div>

                        <div>
                          <label className="mb-1.5 block text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                            兜底模型 (fallback_model，留空则不回退)
                          </label>
                          <input
                            type="text"
                            value={currentBrainCfg.fallback_model}
                            onChange={(e) =>
                              updateChannel(activeBrain, {
                                fallback_model: e.target.value,
                              })
                            }
                            placeholder="例如：glm-5.3-flash"
                            className={`${INPUT_CLASS} font-mono`}
                          />
                        </div>

                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                          <div className="rounded-[16px] border border-black/[0.06] bg-[#F5F5F7]/70 p-3 dark:border-white/[0.07] dark:bg-white/[0.03]">
                            <div className="mb-2 flex items-center justify-between text-[12px]">
                              <span className="font-medium text-zinc-600 dark:text-zinc-300">
                                温度 (temperature)
                              </span>
                              <span className="font-mono font-semibold text-blue-600 dark:text-blue-400">
                                {currentBrainCfg.temperature.toFixed(2)}
                              </span>
                            </div>
                            <input
                              type="range"
                              min={0}
                              max={1.5}
                              step={0.05}
                              value={currentBrainCfg.temperature}
                              onChange={(e) =>
                                updateChannel(activeBrain, {
                                  temperature: Number(e.target.value),
                                })
                              }
                              className="w-full accent-blue-500"
                            />
                          </div>

                          <div className="rounded-[16px] border border-black/[0.06] bg-[#F5F5F7]/70 p-3 dark:border-white/[0.07] dark:bg-white/[0.03]">
                            <label className="mb-1.5 block text-[12px] font-medium text-zinc-600 dark:text-zinc-300">
                              最大输出 Token (256 ~ 4096)
                            </label>
                            <input
                              type="number"
                              min={256}
                              max={4096}
                              step={64}
                              value={currentBrainCfg.max_tokens}
                              onChange={(e) =>
                                updateChannel(activeBrain, {
                                  max_tokens: Number(e.target.value) || 256,
                                })
                              }
                              className={`${INPUT_CLASS} font-mono py-1.5`}
                            />
                          </div>
                        </div>

                        <div>
                          <label className="mb-1.5 block text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                            思考深度 (reasoning_effort)
                          </label>
                          <div className="flex flex-wrap gap-1.5">
                            {REASONING_OPTIONS.map((opt) => {
                              const selected =
                                currentBrainCfg.reasoning_effort === opt.value;
                              return (
                                <button
                                  key={opt.value || "default"}
                                  type="button"
                                  onClick={() =>
                                    updateChannel(activeBrain, {
                                      reasoning_effort: opt.value,
                                    })
                                  }
                                  className={`rounded-full px-3 py-1.5 text-[12px] font-medium transition ${
                                    selected
                                      ? "bg-blue-500 text-white shadow-sm"
                                      : "bg-black/[0.05] text-zinc-600 hover:bg-blue-500/10 hover:text-blue-600 dark:bg-white/[0.07] dark:text-zinc-300"
                                  }`}
                                >
                                  {opt.label}
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      </div>
                    )}
                  </section>
                </>
              )}

              {/* TAB 3: 感官（语音、看图与联网查梗） */}
              {activeTab === "senses" && (
                <>
                  {/* Voice Card */}
                  <section className="surface-card rounded-[22px] p-4 space-y-3.5">
                    <div className="flex items-center gap-2">
                      <div className="flex h-7 w-7 items-center justify-center rounded-full bg-blue-500/10 text-blue-600 dark:bg-blue-400/15 dark:text-blue-400">
                        <Volume2 className="h-3.5 w-3.5" />
                      </div>
                      <h3 className="text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                        语音点缀与克隆音色
                      </h3>
                    </div>

                    <div className="grid grid-cols-2 gap-2.5">
                      {(
                        [
                          {
                            value: "accent_only",
                            label: "仅情绪点缀",
                            hint: "被要求或情绪上头时发语音（不重复发字）",
                          },
                          {
                            value: "off",
                            label: "彻底关闭",
                            hint: "只发文字与表情包，不触发 TTS",
                          },
                        ] as const
                      ).map((opt) => {
                        const selected = draft.behavior.voice_mode === opt.value;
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
                            className={`rounded-[16px] border p-3.5 text-left transition ${
                              selected
                                ? "border-blue-500 bg-blue-500/[0.08] dark:border-blue-400 dark:bg-blue-400/10"
                                : "border-black/[0.07] bg-[#F5F5F7]/60 hover:border-black/15 dark:border-white/[0.08] dark:bg-white/[0.03]"
                            }`}
                          >
                            <p
                              className={`text-[13px] font-semibold ${
                                selected
                                  ? "text-blue-600 dark:text-blue-300"
                                  : "text-zinc-800 dark:text-zinc-100"
                              }`}
                            >
                              {opt.label}
                            </p>
                            <p className="mt-1 text-[11px] leading-relaxed text-zinc-500 dark:text-zinc-400">
                              {opt.hint}
                            </p>
                          </button>
                        );
                      })}
                    </div>

                    <div className="rounded-[14px] bg-[#F5F5F7] px-3.5 py-2.5 text-[12px] text-zinc-600 dark:bg-white/[0.04] dark:text-zinc-400">
                      引擎：
                      <span className="font-mono font-medium text-zinc-800 dark:text-zinc-200">
                        Doubao seed-icl-2.0
                      </span>{" "}
                      · 支持自然语言情感指令（context_texts）与语速微调，合成失败自动无缝回退文字。
                    </div>
                  </section>

                  {/* Vision Policy Card */}
                  <section className="surface-card rounded-[22px] p-4 space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <div className="flex h-7 w-7 items-center justify-center rounded-full bg-blue-500/10 text-blue-600 dark:bg-blue-400/15 dark:text-blue-400">
                          <Eye className="h-3.5 w-3.5" />
                        </div>
                        <h3 className="text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                          多模态视觉看图策略
                        </h3>
                      </div>
                      <span className="rounded-full bg-blue-500/10 px-2.5 py-0.5 font-mono text-[11px] font-medium text-blue-600 dark:bg-blue-400/15 dark:text-blue-300">
                        {draft.channels.vision.model}
                      </span>
                    </div>
                    <p className="text-[12px] leading-relaxed text-zinc-500 dark:text-zinc-400">
                      按需触发控成本：私聊发图、群聊 3 分钟热聊窗口内、直接 @ 小呆呆或高亲密度熟人（≥0.6）发图时自动调用视觉脑区看图；QQ 商城表情包优先零成本读取官方标签，冷场普通群图不浪费视觉额度。
                    </p>
                  </section>

                  {/* Web Search Dual Engine Card */}
                  <section className="surface-card rounded-[22px] p-4 space-y-3.5">
                    <div className="flex items-center gap-2">
                      <div className="flex h-7 w-7 items-center justify-center rounded-full bg-blue-500/10 text-blue-600 dark:bg-blue-400/15 dark:text-blue-400">
                        <Search className="h-3.5 w-3.5" />
                      </div>
                      <h3 className="text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                        联网查梗双引擎
                      </h3>
                    </div>

                    {/* Readiness badges */}
                    <div className="flex flex-wrap gap-2">
                      {[
                        {
                          label: "Tavily",
                          ready: draft.search_status?.tavily_configured,
                        },
                        {
                          label: "DeepSeek 搜索",
                          ready: draft.search_status?.deepseek_configured,
                        },
                        {
                          label: "SearXNG",
                          ready: draft.search_status?.searxng_configured,
                        },
                      ].map((eng) => (
                        <span
                          key={eng.label}
                          className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[12px] font-medium ${
                            eng.ready
                              ? "bg-emerald-500/10 text-emerald-700 dark:bg-emerald-400/15 dark:text-emerald-300"
                              : "bg-black/[0.05] text-zinc-400 dark:bg-white/[0.06] dark:text-zinc-500"
                          }`}
                        >
                          <span
                            className={`h-2 w-2 rounded-full ${
                              eng.ready
                                ? "bg-emerald-500"
                                : "bg-zinc-300 dark:bg-zinc-600"
                            }`}
                          />
                          {eng.label}
                          {eng.ready ? " 就绪" : " 未配"}
                        </span>
                      ))}
                    </div>

                    {/* Strategy selector */}
                    <div>
                      <label className="mb-1.5 block text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                        搜索路由策略
                      </label>
                      <div className="flex flex-wrap gap-1.5">
                        {SEARCH_STRATEGIES.map((st) => {
                          const selected =
                            draft.behavior.search_strategy === st.value;
                          return (
                            <button
                              key={st.value}
                              type="button"
                              onClick={() =>
                                setDraft({
                                  ...draft,
                                  behavior: {
                                    ...draft.behavior,
                                    search_strategy: st.value,
                                  },
                                })
                              }
                              className={`rounded-full px-3 py-1.5 text-[12px] font-medium transition ${
                                selected
                                  ? "bg-blue-500 text-white shadow-sm"
                                  : "bg-black/[0.05] text-zinc-600 hover:bg-blue-500/10 hover:text-blue-600 dark:bg-white/[0.07] dark:text-zinc-300"
                              }`}
                            >
                              {st.label}
                            </button>
                          );
                        })}
                      </div>
                      <p className="mt-1.5 text-[11px] text-zinc-400 dark:text-zinc-500">
                        {
                          SEARCH_STRATEGIES.find(
                            (s) => s.value === draft.behavior.search_strategy
                          )?.hint
                        }
                      </p>
                    </div>

                    {/* Live Search Test */}
                    <div className="space-y-2.5 border-t border-black/[0.06] pt-3 dark:border-white/[0.08]">
                      <label className="block text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                        实盘测试查梗
                      </label>
                      <div className="flex gap-2">
                        <input
                          type="text"
                          value={searchQuery}
                          onChange={(e) => setSearchQuery(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              handleTestSearch();
                            }
                          }}
                          placeholder="输入任意热梗或关键词测试"
                          className={INPUT_CLASS}
                        />
                        <button
                          type="button"
                          onClick={handleTestSearch}
                          disabled={testingSearch || !searchQuery.trim()}
                          className="inline-flex shrink-0 items-center gap-1.5 rounded-[14px] bg-blue-500 px-4 py-2 text-[13px] font-semibold text-white shadow-sm transition hover:bg-blue-600 active:scale-95 disabled:opacity-50"
                        >
                          {testingSearch ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                          ) : (
                            <Search className="h-4 w-4" />
                          )}
                          测试查梗
                        </button>
                      </div>

                      {searchResult && (
                        <div
                          className={`rounded-[16px] p-3 text-[12px] space-y-2 ${
                            searchResult.ok
                              ? "bg-emerald-500/10 dark:bg-emerald-500/15"
                              : "bg-rose-500/10 dark:bg-rose-500/15"
                          }`}
                        >
                          <div className="flex items-center justify-between text-[11px]">
                            <span
                              className={`font-semibold ${
                                searchResult.ok
                                  ? "text-emerald-700 dark:text-emerald-300"
                                  : "text-rose-600 dark:text-rose-400"
                              }`}
                            >
                              {searchResult.ok
                                ? `命中引擎：${searchResult.engine} · ${searchResult.elapsed_ms}ms`
                                : `未命中结果（${searchResult.elapsed_ms}ms）`}
                            </span>
                            <span className="font-mono text-zinc-500 dark:text-zinc-400">
                              {searchResult.strategy}
                            </span>
                          </div>
                          {searchResult.items.length > 0 ? (
                            <ul className="space-y-1.5">
                              {searchResult.items.map((item, idx) => (
                                <li
                                  key={idx}
                                  className="rounded-[12px] bg-white/90 px-3 py-2 dark:bg-[#141417]/90"
                                >
                                  <a
                                    href={item.url}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="line-clamp-1 font-medium text-blue-600 hover:underline dark:text-blue-400"
                                  >
                                    {item.title || item.url}
                                  </a>
                                  {item.snippet && (
                                    <p className="mt-0.5 line-clamp-2 text-[11px] text-zinc-500 dark:text-zinc-400">
                                      {item.snippet}
                                    </p>
                                  )}
                                </li>
                              ))}
                            </ul>
                          ) : (
                            searchResult.errors.length > 0 && (
                              <p className="text-[11px] text-rose-600 dark:text-rose-400">
                                {searchResult.errors.join("；")}
                              </p>
                            )
                          )}
                        </div>
                      )}
                    </div>
                  </section>
                </>
              )}

              {/* TAB 4: 行为（主动冒泡与看世界源） */}
              {activeTab === "behavior" && (
                <section className="surface-card rounded-[22px] p-4 space-y-4">
                  <div className="flex items-center gap-2">
                    <div className="flex h-7 w-7 items-center justify-center rounded-full bg-blue-500/10 text-blue-600 dark:bg-blue-400/15 dark:text-blue-400">
                      <Compass className="h-3.5 w-3.5" />
                    </div>
                    <h3 className="text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                      主动冒泡与看世界源
                    </h3>
                  </div>

                  {/* Proactive bubble toggle + 4 thresholds */}
                  <div className="rounded-[18px] border border-black/[0.06] bg-[#F5F5F7]/70 p-3.5 space-y-3.5 dark:border-white/[0.07] dark:bg-white/[0.03]">
                    <div className="flex items-center justify-between gap-3">
                      <div>
                        <p className="text-[14px] font-semibold text-zinc-900 dark:text-zinc-50">
                          克制主动冒泡
                        </p>
                        <p className="mt-0.5 text-[12px] text-zinc-500 dark:text-zinc-400">
                          精力与电量达标时偶尔找熟人或群里搭话，冷场自动退潮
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
                        className={`relative h-7 w-12 shrink-0 rounded-full transition-colors ${
                          draft.behavior.proactive_bubble_enabled
                            ? "bg-emerald-500"
                            : "bg-zinc-300 dark:bg-zinc-700"
                        }`}
                      >
                        <span
                          className={`absolute top-1 left-1 h-5 w-5 rounded-full bg-white shadow transition-transform ${
                            draft.behavior.proactive_bubble_enabled
                              ? "translate-x-5"
                              : "translate-x-0"
                          }`}
                        />
                      </button>
                    </div>

                    <div className="grid grid-cols-2 gap-2.5">
                      <div>
                        <label className="mb-1 block text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                          最低精力 (0~100)
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={100}
                          step={1}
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
                          className={`${INPUT_CLASS} font-mono py-2`}
                        />
                      </div>
                      <div>
                        <label className="mb-1 block text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                          最低社交电量 (0~100)
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={100}
                          step={1}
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
                          className={`${INPUT_CLASS} font-mono py-2`}
                        />
                      </div>
                      <div>
                        <label className="mb-1 block text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                          静默分钟 (1~1440)
                        </label>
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
                                proactive_min_idle_minutes: Number(e.target.value),
                              },
                            })
                          }
                          className={`${INPUT_CLASS} font-mono py-2`}
                        />
                      </div>
                      <div>
                        <label className="mb-1 block text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                          冷场退潮小时 (0.5~168)
                        </label>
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
                                proactive_cold_cooldown_hours: Number(e.target.value),
                              },
                            })
                          }
                          className={`${INPUT_CLASS} font-mono py-2`}
                        />
                      </div>
                    </div>
                  </div>

                  {/* Surf feeds */}
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <label className="text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                        看世界冲浪源（建议保持 3~5 个）
                      </label>
                      <span className="text-[12px] tabular-nums text-zinc-400 dark:text-zinc-500">
                        已启用 {draft.behavior.surf_feeds.length} 个
                      </span>
                    </div>

                    {draft.surf_feed_presets && draft.surf_feed_presets.length > 0 && (
                      <div className="rounded-[18px] border border-black/[0.06] bg-[#F5F5F7]/70 p-3.5 space-y-2.5 dark:border-white/[0.07] dark:bg-white/[0.03]">
                        <p className="text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                          精选预设库（点选启用 / 取消）
                        </p>
                        {Array.from(
                          new Set(draft.surf_feed_presets.map((p) => p.category))
                        ).map((cat) => (
                          <div key={cat} className="space-y-1.5">
                            <span className="text-[11px] font-semibold text-zinc-400 dark:text-zinc-500">
                              {cat}
                            </span>
                            <div className="flex flex-wrap gap-1.5">
                              {draft.surf_feed_presets
                                ?.filter((p) => p.category === cat)
                                .map((preset) => {
                                  const active = draft.behavior.surf_feeds.some(
                                    (f) => f.url === preset.url
                                  );
                                  return (
                                    <button
                                      key={preset.url}
                                      type="button"
                                      onClick={() =>
                                        togglePresetFeed(preset.name, preset.url)
                                      }
                                      className={`inline-flex items-center gap-1 rounded-full px-3 py-1 text-[12px] font-medium transition ${
                                        active
                                          ? "bg-blue-500 text-white shadow-sm"
                                          : "border border-black/[0.07] bg-white text-zinc-700 hover:border-blue-500/40 hover:text-blue-600 dark:border-white/[0.08] dark:bg-zinc-900 dark:text-zinc-200"
                                      }`}
                                    >
                                      {active && <Check className="h-3.5 w-3.5" />}
                                      {preset.name}
                                    </button>
                                  );
                                })}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    <div className="space-y-2">
                      {draft.behavior.surf_feeds.map((feed, idx) => (
                        <div
                          key={`${feed.name}-${idx}`}
                          className="flex items-center gap-2 rounded-[16px] border border-black/[0.06] bg-[#F5F5F7]/60 px-3.5 py-2.5 dark:border-white/[0.07] dark:bg-white/[0.03]"
                        >
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-[13px] font-medium text-zinc-900 dark:text-zinc-100">
                              {feed.name}
                            </p>
                            <p className="truncate font-mono text-[11px] text-zinc-400 dark:text-zinc-500">
                              {feed.url}
                            </p>
                          </div>
                          <button
                            type="button"
                            onClick={() => removeFeed(idx)}
                            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-zinc-400 transition hover:bg-rose-500/10 hover:text-rose-500"
                            aria-label={`移除订阅源 ${feed.name}`}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      ))}

                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-[120px_1fr_auto]">
                        <input
                          type="text"
                          value={feedNameInput}
                          onChange={(e) => setFeedNameInput(e.target.value)}
                          placeholder="源名称"
                          className={INPUT_CLASS}
                        />
                        <input
                          type="url"
                          value={feedUrlInput}
                          onChange={(e) => setFeedUrlInput(e.target.value)}
                          placeholder="https://... RSS / Atom / JSON 链接"
                          className={`${INPUT_CLASS} font-mono`}
                        />
                        <button
                          type="button"
                          onClick={addFeed}
                          className="inline-flex items-center justify-center gap-1 rounded-[14px] bg-blue-500/10 px-3.5 py-2 text-[13px] font-semibold text-blue-600 transition hover:bg-blue-500/15 dark:bg-blue-400/15 dark:text-blue-300"
                        >
                          <Plus className="h-4 w-4" />
                          添加
                        </button>
                      </div>
                    </div>
                  </div>
                </section>
              )}

              {saveError && (
                <div className="rounded-[16px] border border-rose-500/20 bg-rose-50 px-3.5 py-2.5 text-[13px] text-rose-600 dark:bg-rose-500/10 dark:text-rose-400">
                  {saveError}
                </div>
              )}

              {saveToast && (
                <div className="flex items-center gap-2 rounded-[16px] border border-emerald-500/20 bg-emerald-50 px-3.5 py-2.5 text-[13px] font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
                  <Check className="h-4 w-4" />
                  {saveToast}
                </div>
              )}
            </>
          ) : null}
          </div>
        </div>

        {/* Sticky Bottom Frosted Action Bar */}
        <div className="glass-surface flex shrink-0 items-center gap-2.5 border-t border-black/[0.06] px-4 pt-3 pb-[max(20px,env(safe-area-inset-bottom))] dark:border-white/[0.08]">
          <button
            type="button"
            onClick={handleReset}
            disabled={!isDirty || saving}
            className="inline-flex items-center justify-center gap-1.5 rounded-[14px] bg-black/[0.05] px-4 py-3 text-[13px] font-semibold text-zinc-700 transition hover:bg-black/[0.09] active:scale-[0.98] disabled:opacity-40 dark:bg-white/[0.08] dark:text-zinc-200 dark:hover:bg-white/[0.14]"
          >
            <RotateCcw className="h-4 w-4" />
            还原
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={!isDirty || saving || loading}
            className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-[14px] bg-blue-500 px-4 py-3 text-[14px] font-semibold text-white shadow-sm transition hover:bg-blue-600 active:scale-[0.98] disabled:opacity-40"
          >
            {saving ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Save className="h-4 w-4" />
            )}
            {saving ? "保存并热重载中…" : "保存并热生效"}
          </button>
        </div>
      </div>
    </div>,
    document.body
  );
}
