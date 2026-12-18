import { useQuery, useQueryClient } from "@tanstack/react-query";
import { LoadError } from "../components/LoadError";
import { useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import {
  Check,
  ChevronDown,
  ChevronUp,
  Compass,
  ExternalLink,
  Flame,
  Loader2,
  MoonStar,
  Pencil,
  RefreshCw,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import {
  ApiError,
  decideProposal,
  deleteMeme,
  fetchMemes,
  fetchProposals,
  fetchWorld,
  triggerManualDream,
} from "../api/client";
import type {
  CorePersonaProposal,
  DynamicMeme,
} from "../types/console";

type EvolutionSegment = "proposals" | "memes" | "world";
type ProposalFilter = "all" | "pending" | "approved" | "archived";

interface EvolutionPageProps {
  token: string;
  onUnauthorized: () => void;
  onPendingCountChange?: (count: number) => void;
}

function splitProposalDiff(proposal: CorePersonaProposal): {
  before: string;
  after: string;
} {
  const raw = (proposal.proposed_change || "").trim();
  const arrowMatch = raw.match(/^([\s\S]+?)\s*(?:→|->|=>)\s*([\s\S]+)$/);
  if (arrowMatch) {
    return {
      before: arrowMatch[1].trim(),
      after: arrowMatch[2].trim(),
    };
  }
  return {
    before: proposal.rationale || "当前人设底色",
    after: raw,
  };
}

function formatDateTime(iso: string): string {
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

export function EvolutionPage({
  token,
  onUnauthorized,
  onPendingCountChange,
}: EvolutionPageProps) {
  const [segment, setSegment] = useState<EvolutionSegment>("proposals");
  const [proposalFilter, setProposalFilter] = useState<ProposalFilter>("all");
  const client = useQueryClient();
  const proposalQuery = useQuery({
    queryKey: ["evolution", "proposals"], queryFn: () => fetchProposals(token), enabled: segment === "proposals",
  });
  const memeQuery = useQuery({
    queryKey: ["evolution", "memes"], queryFn: () => fetchMemes(token), enabled: segment === "memes",
  });
  const worldQuery = useQuery({
    queryKey: ["evolution", "world"], queryFn: () => fetchWorld(token), enabled: segment === "world",
  });
  const current = { proposals: proposalQuery, memes: memeQuery, world: worldQuery }[segment];
  const proposals = proposalQuery.data ?? [];
  const memes = memeQuery.data ?? [];
  const world = worldQuery.data ?? { world_items: [], lingering_thoughts: [] };
  const [actionError, setActionError] = useState("");
  const [dreaming, setDreaming] = useState(false);
  const [dreamToast, setDreamToast] = useState<string | null>(null);

  // Proposal UI state
  const [expandedEvidence, setExpandedEvidence] = useState<
    Record<string, boolean>
  >({});
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [decidingId, setDecidingId] = useState<string | null>(null);

  // Meme delete confirm
  const [confirmMemeId, setConfirmMemeId] = useState<string | null>(null);
  const [deletingMemeId, setDeletingMemeId] = useState<string | null>(null);

  const proposalCounts = useMemo(() => {
    let pending = 0;
    let approved = 0;
    let archived = 0;
    for (const p of proposals) {
      if (p.status === "pending") pending += 1;
      else if (p.status === "approved") approved += 1;
      else archived += 1;
    }
    return { all: proposals.length, pending, approved, archived };
  }, [proposals]);

  const filteredProposals = useMemo(() => {
    if (proposalFilter === "all") return proposals;
    if (proposalFilter === "pending")
      return proposals.filter((p) => p.status === "pending");
    if (proposalFilter === "approved")
      return proposals.filter((p) => p.status === "approved");
    return proposals.filter(
      (p) => p.status === "rejected" || p.status === "evicted"
    );
  }, [proposals, proposalFilter]);

  useEffect(() => {
    if (proposalQuery.data) onPendingCountChange?.(proposalCounts.pending);
  }, [proposalQuery.data, proposalCounts.pending, onPendingCountChange]);

  const handleTriggerDream = async () => {
    if (dreaming) return;
    setDreaming(true);
    setDreamToast(null);
    try {
      const res = await triggerManualDream(token);
      if (res.error) {
        setDreamToast("做梦引擎暂不可用");
      } else {
        setDreamToast("梦境沉淀已完成，正在刷新记录…");
        await client.invalidateQueries();
        window.setTimeout(() => setDreamToast(null), 2600);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setDreamToast("触发做梦失败");
    } finally {
      setDreaming(false);
    }
  };

  const handleDecide = async (
    proposalId: string,
    decision: "approve" | "reject",
    editedChange?: string
  ) => {
    if (decidingId) return;
    setActionError("");
    setDecidingId(proposalId);
    try {
      const updated = await decideProposal(
        token,
        proposalId,
        decision,
        editedChange
      );
      await client.cancelQueries({ queryKey: ["evolution", "proposals"] });
      client.setQueryData<CorePersonaProposal[]>(["evolution", "proposals"], (prev) =>
        prev?.map((p) => (p.proposal_id === updated.proposal_id ? updated : p))
      );
      if (editingId === proposalId) {
        setEditingId(null);
        setEditDraft("");
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
      } else {
        setActionError("操作未完成，请稍后重试");
      }
    } finally {
      setDecidingId(null);
    }
  };

  const handleDeleteMeme = async (memeId: string) => {
    if (deletingMemeId) return;
    setActionError("");
    setDeletingMemeId(memeId);
    try {
      await deleteMeme(token, memeId);
      await client.cancelQueries({ queryKey: ["evolution", "memes"] });
      client.setQueryData<DynamicMeme[]>(["evolution", "memes"], (prev) =>
        prev?.filter((m) => m.meme_id !== memeId)
      );
      setConfirmMemeId(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
      } else {
        setActionError("操作未完成，请稍后重试");
      }
    } finally {
      setDeletingMemeId(null);
    }
  };

  const segments: Array<{
    id: EvolutionSegment;
    label: string;
    badge?: number;
  }> = [
    { id: "proposals", label: "人设提案", badge: proposalCounts.pending },
    { id: "memes", label: "活跃群梗" },
    { id: "world", label: "见闻与余韵" },
  ];

  const filterOptions: Array<{ id: ProposalFilter; label: string }> = [
    { id: "all", label: "全部" },
    { id: "pending", label: "待审批" },
    { id: "approved", label: "已生效" },
    { id: "archived", label: "已归档" },
  ];

  return (
    <div className="space-y-4">
      {/* Apple Segmented Control + Quick Dream + Refresh */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="glass-pill relative grid min-w-[260px] flex-1 grid-cols-3 rounded-full border border-black/[0.06] p-1 dark:border-white/[0.08] lg:max-w-[440px]">
          {segments.map((seg) => {
            const active = segment === seg.id;
            return (
              <button
                key={seg.id}
                type="button"
                onClick={() => setSegment(seg.id)}
                className="relative flex min-w-0 min-h-[40px] items-center justify-center gap-1.5 rounded-full px-2 text-[13px] font-medium transition-colors"
              >
                {active && (
                  <motion.span
                    layoutId="evolution-segment-pill"
                    transition={{ type: "spring", stiffness: 360, damping: 32 }}
                    className="absolute inset-0 rounded-full bg-white shadow-sm dark:bg-zinc-800"
                  />
                )}
                <span
                  className={`relative z-10 flex items-center gap-1.5 ${
                    active
                      ? "text-zinc-900 dark:text-zinc-50"
                      : "text-zinc-500 dark:text-zinc-400"
                  }`}
                >
                  <span>{seg.label}</span>
                  {seg.badge !== undefined && seg.badge > 0 && (
                    <span className="tabular-nums inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-rose-500 px-1.5 text-[11px] font-semibold text-white">
                      {seg.badge}
                    </span>
                  )}
                </span>
              </button>
            );
          })}
        </div>

        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            disabled={dreaming}
            onClick={() => void handleTriggerDream()}
            className="surface-card inline-flex h-[46px] items-center gap-1.5 rounded-full px-4 text-[13px] font-medium text-indigo-700 transition hover:border-indigo-500/25 active:scale-95 disabled:opacity-60 dark:text-indigo-300"
          >
            {dreaming ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <MoonStar className="h-4 w-4" />
            )}
            <span>{dreaming ? "正在做梦…" : "立即做梦"}</span>
          </button>

          <button
            type="button"
            disabled={current.isFetching}
            onClick={() => { setActionError(""); void current.refetch(); }}
            aria-label="刷新蜕变数据"
            className="surface-card flex h-[46px] w-[46px] shrink-0 items-center justify-center rounded-full text-zinc-600 transition hover:border-black/[0.1] active:scale-95 dark:text-zinc-300 dark:hover:border-white/[0.14]"
          >
            <RefreshCw className={`h-4 w-4 ${current.isFetching ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {actionError && <p role="alert" className="text-sm text-rose-500">{actionError}</p>}
      {dreamToast && (
        <div className="rounded-[14px] bg-indigo-500/10 px-4 py-2.5 text-[13px] text-indigo-700 dark:bg-indigo-400/15 dark:text-indigo-200">
          {dreamToast}
        </div>
      )}

      {current.isError && <LoadError retry={() => void current.refetch()} stale={!!current.data} />}
      {current.isError && !current.data ? null : current.isPending ? (
        <div className="surface-card flex items-center justify-center rounded-[24px] py-16 text-[14px] text-zinc-400">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          正在拉取蜕变记录…
        </div>
      ) : segment === "proposals" ? (
        /* --- 人设提案 --- */
        <div className="space-y-3.5">
          {/* Status Filter Pills */}
          {proposals.length > 0 && (
            <div className="no-scrollbar flex items-center gap-2 overflow-x-auto pb-0.5">
              {filterOptions.map((opt) => {
                const active = proposalFilter === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setProposalFilter(opt.id)}
                    className={`flex min-h-[36px] shrink-0 items-center gap-1.5 rounded-full px-3.5 text-[12.5px] font-medium transition ${
                      active
                        ? "bg-blue-600 text-white shadow-sm"
                        : "surface-card text-zinc-600 hover:text-zinc-900 dark:text-zinc-300 dark:hover:text-zinc-50"
                    }`}
                  >
                    <span>{opt.label}</span>
                    <span
                      className={`tabular-nums text-[11px] ${
                        active
                          ? "text-white/90"
                          : "text-zinc-400 dark:text-zinc-500"
                      }`}
                    >
                      {proposalCounts[opt.id]}
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          {filteredProposals.length === 0 ? (
            <div className="surface-card flex flex-col items-center justify-center rounded-[24px] px-6 py-16 text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-black/[0.04] text-zinc-400 dark:bg-white/[0.07]">
                <Sparkles className="h-6 w-6" />
              </div>
              <p className="mt-3 text-[15px] font-medium text-zinc-800 dark:text-zinc-200">
                {proposals.length === 0
                  ? "暂无人设成长提案"
                  : "当前筛选下暂无提案记录"}
              </p>
              <p className="mt-1 text-[13px] text-zinc-500 dark:text-zinc-400">
                夜间做梦整理出核心人设微调建议时，会记录并展示在这里
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
              {filteredProposals.map((p) => {
                const diff = splitProposalDiff(p);
                const expanded = Boolean(expandedEvidence[p.proposal_id]);
                const isEditing = editingId === p.proposal_id;
                const isPending = p.status === "pending";
                const busy = decidingId === p.proposal_id;

                return (
                  <div
                    key={p.proposal_id}
                    className="surface-card flex flex-col justify-between space-y-3 rounded-[22px] p-4"
                  >
                    <div className="space-y-3">
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                            p.status === "pending"
                              ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                              : p.status === "approved"
                              ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                              : "bg-zinc-500/15 text-zinc-600 dark:text-zinc-400"
                          }`}
                        >
                          {p.status === "pending"
                            ? "待审批"
                            : p.status === "approved"
                            ? "已生效"
                            : p.status === "rejected"
                            ? "已驳回"
                            : "已淘汰"}
                        </span>
                        <span className="tabular-nums text-[11px] text-zinc-400 dark:text-zinc-500">
                          {formatDateTime(p.created_at)}
                        </span>
                      </div>

                      {/* Soft Red / Green Diff */}
                      <div className="space-y-2">
                        <div className="rounded-[14px] bg-rose-500/[0.07] px-3.5 py-2.5 text-[13px] leading-relaxed text-rose-900 dark:bg-rose-400/[0.1] dark:text-rose-200">
                          <span className="mr-1.5 inline-block rounded bg-rose-500/15 px-1.5 py-0.5 text-[11px] font-semibold">
                            当前
                          </span>
                          <span>{diff.before}</span>
                        </div>
                        <div className="rounded-[14px] bg-emerald-500/[0.08] px-3.5 py-2.5 text-[13px] leading-relaxed text-emerald-950 dark:bg-emerald-400/[0.12] dark:text-emerald-200">
                          <span className="mr-1.5 inline-block rounded bg-emerald-500/15 px-1.5 py-0.5 text-[11px] font-semibold">
                            建议
                          </span>
                          <span>{diff.after}</span>
                        </div>
                      </div>

                      {p.rationale && diff.before !== p.rationale && (
                        <p className="text-[12px] leading-relaxed text-zinc-500 dark:text-zinc-400">
                          动因：{p.rationale}
                        </p>
                      )}

                      {/* Collapsible Source Evidence */}
                      {p.source_excerpt && (
                        <div>
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedEvidence((prev) => ({
                                ...prev,
                                [p.proposal_id]: !prev[p.proposal_id],
                              }))
                            }
                            className="inline-flex min-h-[34px] items-center gap-1 text-[12px] font-medium text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
                          >
                            {expanded ? (
                              <>
                                <ChevronUp className="h-3.5 w-3.5" />
                                <span>收起原文证据</span>
                              </>
                            ) : (
                              <>
                                <ChevronDown className="h-3.5 w-3.5" />
                                <span>展开原文证据</span>
                              </>
                            )}
                          </button>
                          {expanded && (
                            <div className="mt-1.5 rounded-[12px] bg-black/[0.03] px-3 py-2 text-[12px] leading-relaxed text-zinc-600 dark:bg-white/[0.05] dark:text-zinc-300">
                              {p.source_excerpt}
                            </div>
                          )}
                        </div>
                      )}
                    </div>

                    {/* Inline Edit Mode */}
                    {isPending && isEditing && (
                      <div className="space-y-2 rounded-[16px] bg-black/[0.03] p-3 dark:bg-white/[0.05]">
                        <textarea
                          rows={3}
                          value={editDraft}
                          onChange={(e) => setEditDraft(e.target.value)}
                          className="w-full rounded-[12px] border border-black/[0.08] bg-white px-3 py-2 text-zinc-900 outline-none focus:border-zinc-900 dark:border-white/[0.1] dark:bg-zinc-900 dark:text-zinc-50"
                        />
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => setEditingId(null)}
                            className="min-h-[42px] flex-1 rounded-[12px] bg-black/[0.06] text-[13px] font-medium text-zinc-700 dark:bg-white/[0.09] dark:text-zinc-200"
                          >
                            取消
                          </button>
                          <button
                            type="button"
                            disabled={busy || !editDraft.trim()}
                            onClick={() =>
                              handleDecide(
                                p.proposal_id,
                                "approve",
                                editDraft.trim()
                              )
                            }
                            className="min-h-[42px] flex-1 rounded-[12px] bg-emerald-600 text-[13px] font-medium text-white disabled:opacity-50"
                          >
                            {busy ? "提交中…" : "确认微调并批准"}
                          </button>
                        </div>
                      </div>
                    )}

                    {/* Decision Buttons */}
                    {isPending && !isEditing && (
                      <div className="grid grid-cols-3 gap-2 pt-1">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleDecide(p.proposal_id, "approve")}
                          className="flex min-h-[42px] items-center justify-center gap-1 rounded-[14px] bg-emerald-600 px-2 text-[13px] font-medium text-white transition active:scale-95 disabled:opacity-50"
                        >
                          <Check className="h-4 w-4" />
                          <span>批准生效</span>
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => {
                            setEditingId(p.proposal_id);
                            setEditDraft(p.proposed_change);
                          }}
                          className="flex min-h-[42px] items-center justify-center gap-1 rounded-[14px] bg-black/[0.06] px-2 text-[13px] font-medium text-zinc-800 transition active:scale-95 dark:bg-white/[0.09] dark:text-zinc-100"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                          <span>微调后批准</span>
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleDecide(p.proposal_id, "reject")}
                          className="flex min-h-[42px] items-center justify-center gap-1 rounded-[14px] bg-rose-500/12 px-2 text-[13px] font-medium text-rose-600 transition active:scale-95 dark:bg-rose-400/15 dark:text-rose-300"
                        >
                          <X className="h-4 w-4" />
                          <span>驳回</span>
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : segment === "memes" ? (
        /* --- 活跃群梗 --- */
        memes.length === 0 ? (
          <div className="surface-card flex flex-col items-center justify-center rounded-[24px] px-6 py-16 text-center">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-black/[0.04] text-zinc-400 dark:bg-white/[0.07]">
              <Flame className="h-6 w-6" />
            </div>
            <p className="mt-3 text-[15px] font-medium text-zinc-800 dark:text-zinc-200">
              还没有活跃群梗
            </p>
            <p className="mt-1 text-[13px] text-zinc-500 dark:text-zinc-400">
              群聊里反复出现的热梗与口头禅会自动沉淀并按活力值优胜劣汰
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 xl:grid-cols-3">
            {memes.map((m) => {
              const vitality = Math.max(
                0,
                Math.min(100, Math.round(m.vitality))
              );
              const confirming = confirmMemeId === m.meme_id;
              return (
                <div
                  key={m.meme_id}
                  className="surface-card flex flex-col justify-between gap-3 rounded-[22px] p-4"
                >
                  <div className="space-y-2">
                    <div className="flex items-start justify-between gap-2">
                      <h3 className="text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                        「{m.phrase}」
                      </h3>
                      <span className="tabular-nums shrink-0 rounded-full bg-black/[0.045] px-2.5 py-0.5 text-[11px] font-medium text-zinc-600 dark:bg-white/[0.08] dark:text-zinc-300">
                        命中 {m.hit_count} 次
                      </span>
                    </div>
                    <p className="text-[13px] leading-relaxed text-zinc-600 dark:text-zinc-300">
                      {m.meaning_and_vibe}
                    </p>
                  </div>

                  <div className="space-y-2.5">
                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-[11px] text-zinc-500 dark:text-zinc-400">
                        <span>活力值</span>
                        <span className="tabular-nums font-medium">
                          {vitality}/100
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-black/[0.06] dark:bg-white/[0.08]">
                        <div
                          style={{ width: `${Math.max(4, vitality)}%` }}
                          className="h-full rounded-full bg-gradient-to-r from-amber-400 to-orange-500"
                        />
                      </div>
                    </div>

                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-[11px] text-zinc-400 dark:text-zinc-500">
                        {m.scope_channel_id}
                      </span>

                      {confirming ? (
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => setConfirmMemeId(null)}
                            className="min-h-[34px] rounded-full bg-black/[0.05] px-3 text-[12px] text-zinc-600 dark:bg-white/[0.08] dark:text-zinc-300"
                          >
                            取消
                          </button>
                          <button
                            type="button"
                            disabled={deletingMemeId === m.meme_id}
                            onClick={() => handleDeleteMeme(m.meme_id)}
                            className="min-h-[34px] rounded-full bg-rose-600 px-3 text-[12px] font-medium text-white disabled:opacity-50"
                          >
                            {deletingMemeId === m.meme_id
                              ? "处理中…"
                              : "确认忘掉"}
                          </button>
                        </div>
                      ) : (
                        <button
                          type="button"
                          onClick={() => setConfirmMemeId(m.meme_id)}
                          className="inline-flex min-h-[34px] items-center gap-1 rounded-full px-3 text-[12px] font-medium text-zinc-500 transition hover:bg-rose-500/10 hover:text-rose-600 dark:text-zinc-400 dark:hover:text-rose-400"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          <span>忘掉</span>
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )
      ) : (
        /* --- 见闻与余韵 (Desktop 2-Column Split) --- */
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          {/* 冲浪见闻 */}
          <section className="space-y-2.5">
            <div className="flex items-center justify-between px-1">
              <h2 className="flex items-center gap-1.5 text-[14px] font-semibold text-zinc-900 dark:text-zinc-100">
                <Compass className="h-4 w-4 text-sky-500" />
                <span>冲浪见闻</span>
              </h2>
              <span className="tabular-nums text-[12px] text-zinc-400">
                {world.world_items.length} 条
              </span>
            </div>

            {world.world_items.length === 0 ? (
              <div className="surface-card rounded-[20px] px-4 py-8 text-center text-[13px] text-zinc-500 dark:text-zinc-400">
                近期还没有冲浪见闻，可在「脉搏」页点一下手动冲浪
              </div>
            ) : (
              <div className="space-y-2.5">
                {world.world_items.map((item) => (
                  <div
                    key={item.item_id}
                    className="surface-card space-y-2 rounded-[20px] p-4"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <h3 className="text-[15px] font-semibold text-zinc-900 dark:text-zinc-50">
                        {item.topic}
                      </h3>
                      {item.source_url && (
                        <a
                          href={item.source_url}
                          target="_blank"
                          rel="noreferrer"
                          aria-label="打开原文链接"
                          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-black/[0.04] text-zinc-500 hover:text-zinc-900 dark:bg-white/[0.07] dark:text-zinc-400 dark:hover:text-zinc-100"
                        >
                          <ExternalLink className="h-3.5 w-3.5" />
                        </a>
                      )}
                    </div>
                    <p className="text-[13px] leading-relaxed text-zinc-600 dark:text-zinc-300">
                      {item.subjective_take}
                    </p>
                    {item.related_aliases && item.related_aliases.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 pt-0.5">
                        {item.related_aliases.map((alias) => (
                          <span
                            key={alias}
                            className="rounded-full bg-sky-500/12 px-2.5 py-0.5 text-[11px] font-medium text-sky-700 dark:bg-sky-400/15 dark:text-sky-300"
                          >
                            @{alias}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* 待消费余韵 */}
          <section className="space-y-2.5">
            <div className="flex items-center justify-between px-1">
              <h2 className="flex items-center gap-1.5 text-[14px] font-semibold text-zinc-900 dark:text-zinc-100">
                <Sparkles className="h-4 w-4 text-violet-500" />
                <span>待消费余韵</span>
              </h2>
              <span className="tabular-nums text-[12px] text-zinc-400">
                {world.lingering_thoughts.length} 条
              </span>
            </div>

            {world.lingering_thoughts.length === 0 ? (
              <div className="surface-card rounded-[20px] px-4 py-8 text-center text-[13px] text-zinc-500 dark:text-zinc-400">
                当前没有挂在心上的待消费余韵
              </div>
            ) : (
              <div className="space-y-2.5">
                {world.lingering_thoughts.map((t) => (
                  <div
                    key={t.thought_id}
                    className="surface-card space-y-2 rounded-[20px] p-4"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="rounded-full bg-violet-500/12 px-2.5 py-0.5 text-[11px] font-medium text-violet-700 dark:bg-violet-400/15 dark:text-violet-300">
                        {t.source === "dream" ? "梦境余韵" : "见闻惦记"}
                      </span>
                      <span className="text-[11px] text-zinc-400 dark:text-zinc-500">
                        {t.channel_id}
                      </span>
                    </div>
                    <p className="text-[14px] leading-relaxed text-zinc-800 dark:text-zinc-100">
                      {t.thought_text}
                    </p>
                    {t.evidence_excerpt && (
                      <p className="rounded-[12px] bg-black/[0.03] px-3 py-2 text-[12px] text-zinc-500 dark:bg-white/[0.05] dark:text-zinc-400">
                        引子：{t.evidence_excerpt}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
