import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import * as Tabs from '@radix-ui/react-tabs';
import { Archive, Check, Edit3, MessageSquareCode, Search, Sparkles, Star, Trash2, X } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch, apiFetchWithTotal } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input, NativeSelect } from '@/components/ui/FormControls';
import { ConfirmAlertDialog, Dialog } from '@/components/ui/Overlays';
import { STATUS_LABELS, cn, formatLocalTime } from '@/lib/utils';

interface EpisodeItem {
  id: number;
  scope: string;
  group_id: number | null;
  qq_id: number | null;
  title: string;
  content: string;
  privacy_tier?: 'L0' | 'L1' | 'L2' | 'L3';
  privacy_summary?: string;
  importance: number;
  is_anniversary: boolean;
  recall_count: number;
  is_archived: boolean;
  created_at: string;
}

const PRIVACY_LABELS: Record<string, { label: string; variant: 'ok' | 'warn' | 'err' | 'info' }> = {
  L0: { label: 'L0 公开日常', variant: 'ok' },
  L1: { label: 'L1 卖关子', variant: 'warn' },
  L2: { label: 'L2 绝对封口', variant: 'err' },
  L3: { label: 'L3 授权转述', variant: 'info' },
};

interface ExpressionItem {
  id: number;
  group_id: number;
  phrase: string;
  meaning: string;
  status: string;
  usage_count: number;
}

interface AmbientItem {
  id: number;
  group_id: number;
  window_end: string;
  summary_text: string;
  message_count: number;
}

export function EpisodesPage() {
  const qc = useQueryClient();
  const [epQ, setEpQ] = useState('');
  const [epScope, setEpScope] = useState('');
  const [epGroupId, setEpGroupId] = useState('');
  const [includeArchived, setIncludeArchived] = useState(true);
  const [epOffset, setEpOffset] = useState(0);
  const epLimit = 30;
  const [delEpTarget, setDelEpTarget] = useState<EpisodeItem | null>(null);

  const [slangEdit, setSlangEdit] = useState<ExpressionItem | null>(null);
  const [slangMeaning, setSlangMeaning] = useState('');

  const epParams = useMemo(() => {
    const sp = new URLSearchParams();
    sp.set('limit', String(epLimit));
    sp.set('offset', String(epOffset));
    sp.set('include_archived', includeArchived ? 'true' : 'false');
    if (epQ.trim()) sp.set('q', epQ.trim());
    if (epScope) sp.set('scope', epScope);
    if (epGroupId.trim() && /^\d+$/.test(epGroupId.trim())) sp.set('group_id', epGroupId.trim());
    return sp.toString();
  }, [epLimit, epOffset, includeArchived, epQ, epScope, epGroupId]);

  const episodesQ = useQuery({
    queryKey: ['memory-episodes', epParams],
    queryFn: () => apiFetchWithTotal<EpisodeItem[]>(`/api/memory/episodes?${epParams}`),
  });

  const slangsQ = useQuery({
    queryKey: ['memory-slangs'],
    queryFn: () => apiFetch<ExpressionItem[]>('/api/memory/expressions'),
  });

  const ambientQ = useQuery({
    queryKey: ['memory-ambient'],
    queryFn: () => apiFetch<AmbientItem[]>('/api/memory/ambient'),
  });

  const patchEpM = useMutation({
    mutationFn: ({ id, patch }: { id: number; patch: Record<string, unknown> }) =>
      apiFetch(`/api/memory/episodes/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
    onSuccess: () => {
      toast.success('情景记忆已更新');
      qc.invalidateQueries({ queryKey: ['memory-episodes'] });
      qc.invalidateQueries({ queryKey: ['memory-graph'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '操作失败'),
  });

  const patchPrivacyM = useMutation({
    mutationFn: ({ id, tier }: { id: number; tier: 'L0' | 'L1' | 'L2' }) =>
      apiFetch(`/api/memory/episodes/${id}/privacy`, {
        method: 'PATCH',
        body: JSON.stringify({ privacy_tier: tier }),
      }),
    onSuccess: () => {
      toast.success('隐私边界层级已切换');
      qc.invalidateQueries({ queryKey: ['memory-episodes'] });
      qc.invalidateQueries({ queryKey: ['memory-graph'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '切换失败'),
  });

  const delEpM = useMutation({
    mutationFn: (id: number) => apiFetch(`/api/memory/episodes/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      toast.success('已永久删除该条情景记忆');
      setDelEpTarget(null);
      qc.invalidateQueries({ queryKey: ['memory-episodes'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '删除失败'),
  });

  const reviewSlangM = useMutation({
    mutationFn: ({ id, status, meaning }: { id: number; status: 'approved' | 'rejected'; meaning?: string }) =>
      apiFetch(`/api/memory/expressions/${id}`, {
        method: 'PATCH',
        body: JSON.stringify({ status, ...(meaning !== undefined ? { meaning } : {}) }),
      }),
    onSuccess: () => {
      toast.success('黑话状态与释义已更新');
      setSlangEdit(null);
      qc.invalidateQueries({ queryKey: ['memory-slangs'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '操作失败'),
  });

  const epTotal = episodesQ.data?.total || 0;

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
          情景记忆、群黑话与旁听摘要
        </h1>
        <p className="text-xs text-[var(--text-muted)]">
          检索 L3 情景与纪念日（支持公开/私聊半隔离过滤与归档切换）、审核 L4 群黑话并查阅 L2 边缘旁听沉淀
        </p>
      </div>

      <Tabs.Root defaultValue="episodes" className="space-y-4">
        <Tabs.List className="glass-panel inline-flex rounded-xl p-1 gap-1">
          {[
            ['episodes', 'L3 情景与纪念日'],
            ['slangs', 'L4 群黑话审核'],
            ['ambient', 'L2 边缘旁听摘要'],
          ].map(([val, lbl]) => (
            <Tabs.Trigger
              key={val}
              value={val}
              className="rounded-lg px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] data-[state=active]:bg-[var(--accent)] data-[state=active]:text-white cursor-pointer transition-colors"
            >
              {lbl}
            </Tabs.Trigger>
          ))}
        </Tabs.List>

        <Tabs.Content value="episodes" className="space-y-4">
          <SectionCard
            title={`情景记忆列表（共 ${epTotal} 条）`}
            guardrail
            isLoading={episodesQ.isLoading}
            isError={episodesQ.isError}
            error={episodesQ.error}
            onRetry={() => episodesQ.refetch()}
            actions={
              <div className="flex items-center gap-2 text-xs">
                <Button size="sm" variant="outline" disabled={epOffset === 0} onClick={() => setEpOffset(Math.max(0, epOffset - epLimit))}>上一页</Button>
                <Button size="sm" variant="outline" disabled={epOffset + epLimit >= epTotal} onClick={() => setEpOffset(epOffset + epLimit)}>下一页</Button>
              </div>
            }
          >
            <div className="mb-4 grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                <Input
                  value={epQ}
                  onChange={e => { setEpQ(e.target.value); setEpOffset(0); }}
                  placeholder="搜索标题或正文..."
                  className="pl-8"
                />
              </div>
              <NativeSelect value={epScope} onChange={e => { setEpScope(e.target.value); setEpOffset(0); }}>
                <option value="">全部隔离域</option>
                <option value="public_group">群聊公开 (public_group)</option>
                <option value="private_dm">私聊半隔离 (private_dm)</option>
                <option value="self">自我日记 (self)</option>
              </NativeSelect>
              <Input
                value={epGroupId}
                onChange={e => { setEpGroupId(e.target.value); setEpOffset(0); }}
                placeholder="按群号过滤..."
                inputMode="numeric"
              />
              <Button
                variant={includeArchived ? 'secondary' : 'outline'}
                onClick={() => { setIncludeArchived(v => !v); setEpOffset(0); }}
              >
                <Archive className="h-3.5 w-3.5" />
                {includeArchived ? '含已归档记忆' : '仅未归档'}
              </Button>
            </div>

            {!episodesQ.data?.items?.length ? (
              <EmptyState icon={<MessageSquareCode className="h-6 w-6" />} title="暂无匹配的情景记忆" />
            ) : (
              <div className="space-y-2.5">
                {episodesQ.data.items.map(ep => (
                  <div key={ep.id} className="rounded-xl border border-[var(--border-subtle)] p-3.5 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={ep.scope === 'private_dm' ? 'err' : 'info'}>
                          {ep.scope === 'private_dm' ? '私聊半隔离' : ep.scope === 'public_group' ? '群情景' : '自我'}
                        </Badge>
                        {(() => {
                          const tier = ep.privacy_tier || (ep.scope === 'private_dm' ? 'L2' : 'L0');
                          const meta = PRIVACY_LABELS[tier] || PRIVACY_LABELS.L2;
                          return <Badge variant={meta.variant}>{meta.label}</Badge>;
                        })()}
                        {ep.is_anniversary && <Badge variant="warn"><Star className="h-3 w-3" />纪念日</Badge>}
                        {ep.is_archived && <Badge variant="neutral">已归档</Badge>}
                        <span className="font-semibold text-sm text-[var(--text-primary)]">{ep.title || `情景 #${ep.id}`}</span>
                      </div>
                      <span className="font-mono text-[11px] text-[var(--text-muted)]">
                        {ep.group_id ? `群 ${ep.group_id} · ` : ''}{ep.qq_id ? `QQ ${ep.qq_id} · ` : ''}重要度 {ep.importance.toFixed(2)} · 召回 {ep.recall_count} 次 · {formatLocalTime(ep.created_at)}
                      </span>
                    </div>
                    <p className="text-xs leading-relaxed text-[var(--text-secondary)]">{ep.content}</p>
                    <div className="flex flex-wrap gap-2">
                      {(['L0', 'L1', 'L2'] as const).map(tier => {
                        const active = (ep.privacy_tier || (ep.scope === 'private_dm' ? 'L2' : 'L0')) === tier;
                        return (
                          <Button
                            key={tier}
                            size="sm"
                            variant={active ? 'primary' : 'outline'}
                            loading={patchPrivacyM.isPending}
                            onClick={() => patchPrivacyM.mutate({ id: ep.id, tier })}
                          >
                            {tier}
                          </Button>
                        );
                      })}
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => patchEpM.mutate({ id: ep.id, patch: { is_anniversary: !ep.is_anniversary } })}
                      >
                        <Star className={cn('h-3.5 w-3.5', ep.is_anniversary && 'text-amber-500')} />
                        {ep.is_anniversary ? '取消纪念日' : '标为纪念日'}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => patchEpM.mutate({ id: ep.id, patch: { is_archived: !ep.is_archived } })}
                      >
                        <Archive className="h-3.5 w-3.5" />
                        {ep.is_archived ? '取消归档' : '归档'}
                      </Button>
                      <Button size="sm" variant="danger" onClick={() => setDelEpTarget(ep)}>
                        <Trash2 className="h-3.5 w-3.5" />
                        删除
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </SectionCard>
        </Tabs.Content>

        <Tabs.Content value="slangs">
          <SectionCard
            title="L4 群黑话词库"
            guardrail
            isLoading={slangsQ.isLoading}
            isError={slangsQ.isError}
            error={slangsQ.error}
            onRetry={() => slangsQ.refetch()}
          >
            {!slangsQ.data?.length ? (
              <EmptyState icon={<Sparkles className="h-6 w-6" />} title="暂无群黑话词条" />
            ) : (
              <div className="divide-y divide-[var(--border-subtle)] text-xs">
                {slangsQ.data.map(s => (
                  <div key={s.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                    <div className="space-y-1">
                      <div className="flex items-center gap-2">
                        <strong className="text-sm text-[var(--text-primary)]">{s.phrase}</strong>
                        <Badge variant={s.status === 'approved' ? 'ok' : s.status === 'rejected' ? 'err' : 'warn'}>
                          {STATUS_LABELS[s.status] || s.status}
                        </Badge>
                        <span className="font-mono text-[11px] text-[var(--text-muted)]">
                          群 {s.group_id} · 出现 {s.usage_count} 次
                        </span>
                      </div>
                      <p className="text-[var(--text-secondary)]">{s.meaning || '暂无释义'}</p>
                    </div>
                    <div className="flex gap-1.5">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => { setSlangEdit(s); setSlangMeaning(s.meaning || ''); }}
                      >
                        <Edit3 className="h-3.5 w-3.5" />
                        改释义
                      </Button>
                      {s.status !== 'approved' && (
                        <Button
                          size="sm"
                          variant="secondary"
                          loading={reviewSlangM.isPending}
                          onClick={() => reviewSlangM.mutate({ id: s.id, status: 'approved' })}
                        >
                          <Check className="h-3.5 w-3.5" />
                          通过
                        </Button>
                      )}
                      {s.status !== 'rejected' && (
                        <Button
                          size="sm"
                          variant="danger"
                          loading={reviewSlangM.isPending}
                          onClick={() => reviewSlangM.mutate({ id: s.id, status: 'rejected' })}
                        >
                          <X className="h-3.5 w-3.5" />
                          拒绝
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </SectionCard>
        </Tabs.Content>

        <Tabs.Content value="ambient">
          <SectionCard
            title="L2 边缘旁听滑动摘要"
            guardrail
            isLoading={ambientQ.isLoading}
            isError={ambientQ.isError}
            error={ambientQ.error}
            onRetry={() => ambientQ.refetch()}
          >
            {!ambientQ.data?.length ? (
              <EmptyState title="暂无边缘旁听摘要" />
            ) : (
              <div className="divide-y divide-[var(--border-subtle)] text-xs">
                {ambientQ.data.map(a => (
                  <div key={a.id} className="py-3 space-y-1">
                    <div className="flex items-center justify-between">
                      <Badge variant="info">群 {a.group_id}</Badge>
                      <span className="font-mono text-[11px] text-[var(--text-muted)]">
                        沉淀 {a.message_count} 条 · {formatLocalTime(a.window_end)}
                      </span>
                    </div>
                    <p className="leading-relaxed text-[var(--text-secondary)]">{a.summary_text}</p>
                  </div>
                ))}
              </div>
            )}
          </SectionCard>
        </Tabs.Content>
      </Tabs.Root>

      <Dialog open={Boolean(slangEdit)} onOpenChange={v => { if (!v) setSlangEdit(null); }} title={`修订黑话「${slangEdit?.phrase || ''}」`}>
        <div className="space-y-4">
          <Field label="黑话释义">
            <Input value={slangMeaning} onChange={e => setSlangMeaning(e.target.value)} />
          </Field>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setSlangEdit(null)}>取消</Button>
            <Button
              loading={reviewSlangM.isPending}
              onClick={() => slangEdit && reviewSlangM.mutate({ id: slangEdit.id, status: 'approved', meaning: slangMeaning })}
            >
              保存并通过
            </Button>
          </div>
        </div>
      </Dialog>

      <ConfirmAlertDialog
        open={Boolean(delEpTarget)}
        onOpenChange={v => { if (!v) setDelEpTarget(null); }}
        title="确认删除情景记忆？"
        description={`即将永久删除情景记忆「${delEpTarget?.title || delEpTarget?.id || ''}」，删除后不可恢复。`}
        confirmLabel="确认删除"
        isPending={delEpM.isPending}
        onConfirm={() => { if (delEpTarget) delEpM.mutate(delEpTarget.id); }}
      />
    </div>
  );
}
