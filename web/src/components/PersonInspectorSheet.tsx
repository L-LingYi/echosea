import { useEffect, useState } from "react";
import {
  Bookmark,
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  Loader2,
  Plus,
  Quote,
  Sparkles,
  Tag,
  Trash2,
  X,
} from "lucide-react";
import {
  ApiError,
  deleteMemory,
  fetchIdentityMemories,
  patchIdentity,
} from "../api/client";
import type { EpisodicMemory, IdentityProfile } from "../types/console";
import { BottomSheet } from "./BottomSheet";

interface PersonDetailPanelProps {
  person: IdentityProfile;
  token: string;
  onUpdated: (updated: IdentityProfile) => void;
  onUnauthorized: () => void;
  compact?: boolean;
}

interface PersonInspectorSheetProps {
  person: IdentityProfile | null;
  token: string;
  onClose: () => void;
  onUpdated: (updated: IdentityProfile) => void;
  onUnauthorized: () => void;
}

function sourceBadgeMeta(ep: EpisodicMemory): { label: string; tone: string } {
  const raw = (ep.source_label || "").trim();
  const isDm = raw.includes("私聊") || ep.channel_id.startsWith("dm:");
  const isGroup = raw.includes("群") || ep.channel_id.startsWith("group:");
  if (isDm) {
    return {
      label: raw ? `来源：${raw}` : "来源：私聊",
      tone: "bg-violet-500/12 text-violet-700 dark:bg-violet-400/15 dark:text-violet-300",
    };
  }
  if (isGroup) {
    return {
      label: raw ? `来源：${raw}` : "来源：本群",
      tone: "bg-emerald-500/12 text-emerald-700 dark:bg-emerald-400/15 dark:text-emerald-300",
    };
  }
  return {
    label: raw ? `来源：${raw}` : `来源：${ep.channel_id || "未知"}`,
    tone: "bg-sky-500/12 text-sky-700 dark:bg-sky-400/15 dark:text-sky-300",
  };
}

function formatShortDate(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function formatDayOnly(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
  });
}

export function PersonDetailPanel({
  person,
  token,
  onUpdated,
  onUnauthorized,
  compact = false,
}: PersonDetailPanelProps) {
  const [primaryAlias, setPrimaryAlias] = useState("");
  const [nicknames, setNicknames] = useState<string[]>([]);
  const [newAlias, setNewAlias] = useState("");
  const [intimacy, setIntimacy] = useState(0.3);
  const [confirmZero, setConfirmZero] = useState(false);
  const [style, setStyle] = useState("");
  const [profileSummary, setProfileSummary] = useState("");
  const [saving, setSaving] = useState(false);
  const [savedFlash, setSavedFlash] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  const [memories, setMemories] = useState<EpisodicMemory[]>([]);
  const [loadingMemories, setLoadingMemories] = useState(false);
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const [expandedEvidenceIds, setExpandedEvidenceIds] = useState<
    Record<number, boolean>
  >({});
  const [showAllEvidence, setShowAllEvidence] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  useEffect(() => {
    setPrimaryAlias(person.primary_alias);
    setNicknames(person.nicknames || []);
    setNewAlias("");
    setIntimacy(person.intimacy);
    setConfirmZero(false);
    setStyle(person.interaction_style || "");
    setProfileSummary(person.profile_summary || "");
    setSavedFlash(false);
    setErrorMsg("");
    setExpandedIds({});
    setExpandedEvidenceIds({});
    setShowAllEvidence(false);
    setConfirmDeleteId(null);

    let cancelled = false;
    setLoadingMemories(true);
    fetchIdentityMemories(token, person.canonical_id)
      .then((list) => {
        if (!cancelled) setMemories(list);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
        } else {
          setMemories([]);
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingMemories(false);
      });

    return () => {
      cancelled = true;
    };
  }, [person.canonical_id, person.updated_at, token, onUnauthorized]);

  const portrait = person.portrait_json || {};
  const portraitTags = portrait.tags || [];
  const recentFocus = portrait.recent_focus || [];
  const traitEvidence = portrait.trait_evidence || [];
  const hasPortrait =
    portraitTags.length > 0 || recentFocus.length > 0 || traitEvidence.length > 0;
  const needsZeroGuard = person.intimacy >= 0.5 && intimacy <= 0.001;

  const handleAddAlias = () => {
    const trimmed = newAlias.trim();
    if (!trimmed) return;
    if (!nicknames.includes(trimmed)) {
      setNicknames((prev) => [...prev, trimmed]);
    }
    setNewAlias("");
  };

  const handleRemoveAlias = (target: string) => {
    setNicknames((prev) => prev.filter((item) => item !== target));
  };

  const handleSave = async () => {
    if (saving) return;
    setSaving(true);
    setErrorMsg("");
    setSavedFlash(false);
    try {
      const updated = await patchIdentity(token, person.canonical_id, {
        primary_alias: primaryAlias.trim() || person.primary_alias,
        nicknames,
        intimacy,
        interaction_style: style.trim(),
        profile_summary: profileSummary.trim(),
        ...(needsZeroGuard ? { confirm_zero_intimacy: confirmZero } : {}),
      });
      onUpdated(updated);
      setSavedFlash(true);
      window.setTimeout(() => setSavedFlash(false), 1800);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setErrorMsg("保存失败，请稍后重试");
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteMemory = async (memoryId: string) => {
    if (deletingId) return;
    setDeletingId(memoryId);
    try {
      await deleteMemory(token, memoryId);
      setMemories((prev) => prev.filter((m) => m.memory_id !== memoryId));
      setConfirmDeleteId(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setErrorMsg("删除记忆失败，请稍后重试");
    } finally {
      setDeletingId(null);
    }
  };

  const visibleEvidence = showAllEvidence
    ? traitEvidence
    : traitEvidence.slice(-4).reverse();

  return (
    <div className="space-y-5 pb-2">
      {/* Structured Portrait Card (Stage 6.7) */}
      {hasPortrait && (
        <div className="space-y-3 rounded-[20px] border border-sky-500/15 bg-gradient-to-br from-sky-500/[0.06] via-indigo-500/[0.03] to-transparent p-4 dark:border-sky-400/15 dark:from-sky-400/[0.09] dark:via-indigo-400/[0.05]">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-[13px] font-semibold text-zinc-900 dark:text-zinc-50">
              <Sparkles className="h-4 w-4 text-sky-500" />
              <span>结构化人物画像</span>
            </div>
            <span className="tabular-nums text-[11px] text-zinc-400 dark:text-zinc-500">
              {portraitTags.length} 标签 · {recentFocus.length} 近期关注 ·{" "}
              {traitEvidence.length} 原话线索
            </span>
          </div>

          {portraitTags.length > 0 && (
            <div className="space-y-1.5">
              <div className="flex items-center gap-1 text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                <Tag className="h-3 w-3" />
                <span>印象标签</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {portraitTags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded-full bg-white/80 px-2.5 py-0.5 text-[12px] font-medium text-zinc-700 ring-1 ring-black/[0.05] dark:bg-zinc-900/75 dark:text-zinc-200 dark:ring-white/[0.08]"
                  >
                    #{tag}
                  </span>
                ))}
              </div>
            </div>
          )}

          {recentFocus.length > 0 && (
            <div className="space-y-1.5">
              <div className="flex items-center gap-1 text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                <Bookmark className="h-3 w-3" />
                <span>近期关注（21天自然衰减）</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {recentFocus.map((item) => (
                  <span
                    key={`${item.topic}-${item.updated_at || ""}`}
                    className="inline-flex items-center gap-1.5 rounded-[11px] bg-indigo-500/[0.09] px-2.5 py-1 text-[12px] text-indigo-800 dark:bg-indigo-400/[0.15] dark:text-indigo-200"
                  >
                    <span>{item.topic}</span>
                    {item.updated_at && (
                      <span className="tabular-nums text-[10.5px] opacity-70">
                        {formatDayOnly(item.updated_at)}
                      </span>
                    )}
                  </span>
                ))}
              </div>
            </div>
          )}

          {traitEvidence.length > 0 && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1 text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                  <Quote className="h-3 w-3" />
                  <span>特征原话线索</span>
                </span>
                {traitEvidence.length > 4 && (
                  <button
                    type="button"
                    onClick={() => setShowAllEvidence((v) => !v)}
                    className="text-[11px] font-medium text-sky-600 hover:underline dark:text-sky-400"
                  >
                    {showAllEvidence
                      ? "收起"
                      : `查看全部 ${traitEvidence.length} 条`}
                  </button>
                )}
              </div>
              <div className="space-y-1.5">
                {visibleEvidence.map((ev, idx) => {
                  const open = Boolean(expandedEvidenceIds[idx]);
                  return (
                    <div
                      key={`${ev.fact}-${idx}`}
                      className="rounded-[12px] bg-white/75 px-3 py-2 text-[12.5px] dark:bg-zinc-900/65"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span className="leading-relaxed text-zinc-800 dark:text-zinc-100">
                          {ev.fact}
                        </span>
                        {ev.recorded_at && (
                          <span className="inline-flex shrink-0 items-center gap-0.5 tabular-nums text-[10.5px] text-zinc-400">
                            <Clock className="h-2.5 w-2.5" />
                            {formatDayOnly(ev.recorded_at)}
                          </span>
                        )}
                      </div>
                      {ev.source_excerpt && (
                        <div className="mt-1">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedEvidenceIds((prev) => ({
                                ...prev,
                                [idx]: !prev[idx],
                              }))
                            }
                            className="inline-flex items-center gap-1 text-[11px] text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
                          >
                            {open ? (
                              <>
                                <ChevronUp className="h-3 w-3" />
                                <span>收起原话</span>
                              </>
                            ) : (
                              <>
                                <ChevronDown className="h-3 w-3" />
                                <span>展开原话</span>
                              </>
                            )}
                          </button>
                          {open && (
                            <p className="mt-1 rounded-[10px] bg-black/[0.03] px-2.5 py-1.5 text-[11.5px] leading-relaxed text-zinc-600 dark:bg-white/[0.05] dark:text-zinc-300">
                              “{ev.source_excerpt}”
                            </p>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Editable Profile Form */}
      <div className={`grid gap-4 ${compact ? "grid-cols-1" : "grid-cols-1 xl:grid-cols-2"}`}>
        {/* Primary Alias */}
        <div className="space-y-1.5">
          <label className="text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
            主称呼
          </label>
          <input
            type="text"
            value={primaryAlias}
            onChange={(e) => setPrimaryAlias(e.target.value)}
            placeholder="输入主称呼"
            className="min-h-[42px] w-full rounded-[14px] border border-black/[0.08] bg-white/80 px-3.5 text-zinc-900 outline-none transition focus:border-zinc-900 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50 dark:focus:border-zinc-300"
          />
        </div>

        {/* Intimacy Slider */}
        <div className="space-y-2 rounded-[16px] bg-black/[0.03] p-3.5 dark:bg-white/[0.04]">
          <div className="flex items-center justify-between">
            <span className="text-[12.5px] font-medium text-zinc-700 dark:text-zinc-200">
              亲密度
              {intimacy >= 0.7 && (
                <span className="ml-1.5 rounded-full bg-amber-500/15 px-2 py-0.5 text-[10.5px] font-medium text-amber-700 dark:text-amber-300">
                  核心信任圈
                </span>
              )}
            </span>
            <span className="tabular-nums text-[14px] font-semibold text-zinc-900 dark:text-zinc-50">
              {Math.round(intimacy * 100)}%
            </span>
          </div>
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={intimacy}
            onChange={(e) => setIntimacy(parseFloat(e.target.value))}
            aria-label="亲密度滑块"
            className="h-2 w-full cursor-pointer accent-zinc-900 dark:accent-zinc-100"
          />
          {needsZeroGuard && (
            <label className="flex cursor-pointer items-center gap-2 pt-1 text-[11.5px] text-rose-600 dark:text-rose-400">
              <input
                type="checkbox"
                checked={confirmZero}
                onChange={(e) => setConfirmZero(e.target.checked)}
                className="h-3.5 w-3.5 rounded accent-rose-600"
              />
              <span>确认将高亲密度熟人归零（勾选后生效，防止误触）</span>
            </label>
          )}
        </div>
      </div>

      {/* Aliases Capsules + Add Input */}
      <div className="space-y-2">
        <label className="text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
          外号与别称
        </label>
        {nicknames.length > 0 ? (
          <div className="flex flex-wrap gap-2">
            {nicknames.map((alias) => (
              <span
                key={alias}
                className="inline-flex min-h-[34px] items-center gap-1 rounded-full bg-black/[0.05] pl-3 pr-1.5 text-[13px] text-zinc-800 dark:bg-white/[0.08] dark:text-zinc-100"
              >
                <span>{alias}</span>
                <button
                  type="button"
                  onClick={() => handleRemoveAlias(alias)}
                  aria-label={`删除外号 ${alias}`}
                  className="flex h-7 w-7 items-center justify-center rounded-full text-zinc-400 transition hover:bg-black/[0.08] hover:text-zinc-800 dark:hover:bg-white/[0.12] dark:hover:text-zinc-100"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </span>
            ))}
          </div>
        ) : (
          <p className="text-[12px] text-zinc-400 dark:text-zinc-500">
            暂未记录外号，可以在下方添加
          </p>
        )}

        <div className="flex items-center gap-2">
          <input
            type="text"
            value={newAlias}
            onChange={(e) => setNewAlias(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                handleAddAlias();
              }
            }}
            placeholder="输入新外号，回车或点添加"
            className="min-h-[42px] flex-1 rounded-[14px] border border-black/[0.08] bg-white/80 px-3.5 text-zinc-900 outline-none transition focus:border-zinc-900 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50 dark:focus:border-zinc-300"
          />
          <button
            type="button"
            onClick={handleAddAlias}
            disabled={!newAlias.trim()}
            className="inline-flex min-h-[42px] shrink-0 items-center justify-center gap-1 rounded-[14px] bg-zinc-900 px-4 text-[13.5px] font-medium text-white transition active:scale-95 disabled:opacity-40 dark:bg-zinc-100 dark:text-zinc-950"
          >
            <Plus className="h-4 w-4" />
            <span>添加</span>
          </button>
        </div>
      </div>

      {/* Interaction Style & Profile Summary */}
      <div className={`grid gap-4 ${compact ? "grid-cols-1" : "grid-cols-1 xl:grid-cols-2"}`}>
        <div className="space-y-1.5">
          <label className="text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
            相处基调
          </label>
          <textarea
            rows={2}
            value={style}
            onChange={(e) => setStyle(e.target.value)}
            placeholder="例如：熟络互损、温柔倾听、聊技术很投缘…"
            className="w-full rounded-[14px] border border-black/[0.08] bg-white/80 px-3.5 py-2.5 leading-relaxed text-zinc-900 outline-none transition focus:border-zinc-900 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50 dark:focus:border-zinc-300"
          />
        </div>

        <div className="space-y-1.5">
          <div className="flex items-center justify-between">
            <label className="text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
              人物印象摘要
            </label>
            <span className="tabular-nums text-[11px] text-zinc-400">
              {profileSummary.length} / 120
            </span>
          </div>
          <textarea
            rows={2}
            maxLength={120}
            value={profileSummary}
            onChange={(e) => setProfileSummary(e.target.value)}
            placeholder="精炼的一句话人物画像，会随做梦自动蒸馏同步…"
            className="w-full rounded-[14px] border border-black/[0.08] bg-white/80 px-3.5 py-2.5 leading-relaxed text-zinc-900 outline-none transition focus:border-zinc-900 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50 dark:focus:border-zinc-300"
          />
        </div>
      </div>

      {errorMsg && (
        <p className="text-[13px] text-rose-600 dark:text-rose-400">{errorMsg}</p>
      )}

      <button
        type="button"
        onClick={handleSave}
        disabled={saving}
        className="flex min-h-[44px] w-full items-center justify-center gap-2 rounded-[15px] bg-zinc-900 text-[14px] font-medium text-white transition hover:opacity-95 active:scale-[0.99] disabled:opacity-60 dark:bg-zinc-100 dark:text-zinc-950"
      >
        {saving ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : savedFlash ? (
          <Check className="h-4 w-4" />
        ) : null}
        <span>{savedFlash ? "已保存并即时同步称呼" : "保存档案修改"}</span>
      </button>

      {/* Cross-Channel Memories Timeline */}
      <div className="space-y-2.5 pt-2">
        <div className="flex items-center justify-between">
          <h3 className="text-[14px] font-semibold text-zinc-900 dark:text-zinc-100">
            跨群记忆时间线
          </h3>
          <span className="tabular-nums text-[12px] text-zinc-400 dark:text-zinc-500">
            {memories.length} 条
          </span>
        </div>

        {loadingMemories ? (
          <div className="flex items-center justify-center py-6 text-[13px] text-zinc-400">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            正在拉取记忆…
          </div>
        ) : memories.length === 0 ? (
          <div className="rounded-[16px] bg-black/[0.03] px-4 py-6 text-center text-[13px] text-zinc-500 dark:bg-white/[0.04] dark:text-zinc-400">
            还没有沉淀下与 TA 相关的长期记忆
          </div>
        ) : (
          <div className="space-y-2.5">
            {memories.map((ep) => {
              const badge = sourceBadgeMeta(ep);
              const expanded = Boolean(expandedIds[ep.memory_id]);
              const confirming = confirmDeleteId === ep.memory_id;
              return (
                <div
                  key={ep.memory_id}
                  className="rounded-[16px] border border-black/[0.05] bg-white/75 p-3.5 dark:border-white/[0.07] dark:bg-zinc-900/60"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-medium ${badge.tone}`}
                    >
                      [{badge.label}]
                    </span>
                    <span className="tabular-nums text-[11px] text-zinc-400 dark:text-zinc-500">
                      {formatShortDate(ep.created_at)}
                    </span>
                  </div>

                  <p className="mt-2 text-[14px] leading-relaxed text-zinc-800 dark:text-zinc-100">
                    {ep.summary}
                  </p>

                  {ep.mood_tags && ep.mood_tags.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {ep.mood_tags.map((tag) => (
                        <span
                          key={tag}
                          className="rounded-full bg-black/[0.04] px-2 py-0.5 text-[11px] text-zinc-500 dark:bg-white/[0.06] dark:text-zinc-400"
                        >
                          #{tag}
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="mt-2.5 flex items-center justify-between gap-2">
                    {ep.source_excerpt ? (
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedIds((prev) => ({
                            ...prev,
                            [ep.memory_id]: !prev[ep.memory_id],
                          }))
                        }
                        className="inline-flex min-h-[34px] items-center gap-1 text-[12px] font-medium text-zinc-500 transition hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
                      >
                        {expanded ? (
                          <>
                            <ChevronUp className="h-3.5 w-3.5" />
                            <span>收起原文摘录</span>
                          </>
                        ) : (
                          <>
                            <ChevronDown className="h-3.5 w-3.5" />
                            <span>查看原文摘录</span>
                          </>
                        )}
                      </button>
                    ) : (
                      <span />
                    )}

                    {confirming ? (
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => setConfirmDeleteId(null)}
                          className="min-h-[34px] rounded-full bg-black/[0.05] px-3 text-[12px] text-zinc-600 dark:bg-white/[0.08] dark:text-zinc-300"
                        >
                          取消
                        </button>
                        <button
                          type="button"
                          disabled={deletingId === ep.memory_id}
                          onClick={() => handleDeleteMemory(ep.memory_id)}
                          className="min-h-[34px] rounded-full bg-rose-600 px-3 text-[12px] font-medium text-white disabled:opacity-50"
                        >
                          {deletingId === ep.memory_id ? "删除中…" : "确认忘掉"}
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteId(ep.memory_id)}
                        aria-label="删除误记"
                        className="inline-flex min-h-[34px] items-center gap-1 rounded-full px-2.5 text-[12px] text-zinc-400 transition hover:bg-rose-500/10 hover:text-rose-600 dark:hover:text-rose-400"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        <span>删除</span>
                      </button>
                    )}
                  </div>

                  {expanded && ep.source_excerpt && (
                    <div className="mt-2 rounded-[12px] bg-black/[0.03] px-3 py-2 text-[12px] leading-relaxed text-zinc-600 dark:bg-white/[0.05] dark:text-zinc-300">
                      {ep.source_excerpt}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

export function PersonInspectorSheet({
  person,
  token,
  onClose,
  onUpdated,
  onUnauthorized,
}: PersonInspectorSheetProps) {
  return (
    <BottomSheet
      open={Boolean(person)}
      title={person?.primary_alias || "人物档案"}
      subtitle={person ? `ID · ${person.canonical_id}` : undefined}
      onClose={onClose}
    >
      {person && (
        <PersonDetailPanel
          person={person}
          token={token}
          onUpdated={onUpdated}
          onUnauthorized={onUnauthorized}
          compact
        />
      )}
    </BottomSheet>
  );
}
