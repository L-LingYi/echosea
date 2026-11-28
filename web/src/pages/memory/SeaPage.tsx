import React, { Suspense, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Archive, Battery, Edit3, Orbit, Search, Trash2, Users } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch, apiFetchWithTotal } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/FormControls';
import { ConfirmAlertDialog } from '@/components/ui/Overlays';
import { IdentityProfileSheet, type IdentityRecord } from './IdentityProfileSheet';

const LazySeaCanvas = React.lazy(() => import('./ConsciousnessSeaCanvas'));

interface SelfStateResponse {
  energy_level: number;
  mood: string;
  current_activity: string;
  diary_entry: string;
  mood_drift?: { valence: number; arousal: number; label: string };
}

export function SeaPage() {
  const qc = useQueryClient();
  const [viewMode, setViewMode] = useState<'list' | '3d'>('list');
  const [q, setQ] = useState('');
  const [groupFilter, setGroupFilter] = useState('');
  const [includeArchived, setIncludeArchived] = useState(false);
  const [offset, setOffset] = useState(0);
  const limit = 30;

  const [editingIdentity, setEditingIdentity] = useState<IdentityRecord | null>(null);
  const [forgetQq, setForgetQq] = useState<number | null>(null);

  const selfStateQ = useQuery({
    queryKey: ['memory-self-state'],
    queryFn: () => apiFetch<SelfStateResponse>('/api/memory/self-state'),
  });

  const queryParams = useMemo(() => {
    const sp = new URLSearchParams();
    sp.set('limit', String(limit));
    sp.set('offset', String(offset));
    if (q.trim()) sp.set('q', q.trim());
    if (groupFilter.trim() && /^\d+$/.test(groupFilter.trim())) sp.set('group_id', groupFilter.trim());
    return sp.toString();
  }, [limit, offset, q, groupFilter]);

  const identitiesQ = useQuery({
    queryKey: ['memory-identities', queryParams],
    queryFn: () => apiFetchWithTotal<IdentityRecord[]>(`/api/memory/identities?${queryParams}`),
  });

  const forgetM = useMutation({
    mutationFn: (qq_id: number) =>
      apiFetch<{ messages_deleted: number }>('/api/memory/forget', {
        method: 'POST',
        body: JSON.stringify({ qq_id, wipe_profile: true }),
      }),
    onSuccess: res => {
      toast.success(`已连根清理：删除消息 ${res.messages_deleted} 条及全部画像`);
      setForgetQq(null);
      qc.invalidateQueries({ queryKey: ['memory-identities'] });
      qc.invalidateQueries({ queryKey: ['memory-graph'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '忘却清理失败'),
  });

  const totalIdentities = identitiesQ.data?.total || 0;
  const selfState = selfStateQ.data;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
            意识海与熟人档案
          </h1>
          <p className="text-xs text-[var(--text-muted)]">
            默认进入可按 QQ 号与群名片检索的熟人档案列表；3D 星海按需懒加载，保证移动端与首屏极速流畅
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant={includeArchived ? 'secondary' : 'outline'}
            onClick={() => setIncludeArchived(v => !v)}
          >
            <Archive className="h-3.5 w-3.5" />
            {includeArchived ? '已显示归档记忆' : '隐藏归档记忆'}
          </Button>
          <div className="glass-panel inline-flex rounded-xl p-1 gap-1">
            <Button
              size="sm"
              variant={viewMode === 'list' ? 'primary' : 'ghost'}
              onClick={() => setViewMode('list')}
            >
              <Users className="h-3.5 w-3.5" />
              熟人列表
            </Button>
            <Button
              size="sm"
              variant={viewMode === '3d' ? 'primary' : 'ghost'}
              onClick={() => setViewMode('3d')}
            >
              <Orbit className="h-3.5 w-3.5" />
              3D 星海图谱
            </Button>
          </div>
        </div>
      </div>

      {/* L5 Self-State Banner */}
      <SectionCard
        title="L5 自我意识实时状态"
        isLoading={selfStateQ.isLoading}
        isError={selfStateQ.isError}
        error={selfStateQ.error}
        onRetry={() => selfStateQ.refetch()}
      >
        {selfState && (
          <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="accent">
                <Battery className="h-3 w-3" />
                精力 {selfState.energy_level}
              </Badge>
              <Badge variant="info">心情：{selfState.mood}</Badge>
              <Badge variant="neutral">当前：{selfState.current_activity}</Badge>
            </div>
            {selfState.diary_entry && (
              <span className="text-[var(--text-secondary)]">{selfState.diary_entry}</span>
            )}
          </div>
        )}
      </SectionCard>

      {viewMode === '3d' ? (
        <Suspense
          fallback={
            <SectionCard title="正在按需加载 3D 意识海...">
              <div className="h-72 animate-pulse rounded-xl bg-black/5 dark:bg-white/5" />
            </SectionCard>
          }
        >
          <LazySeaCanvas
            includeArchived={includeArchived}
            onEditIdentity={ident => setEditingIdentity(ident)}
            onForgetUser={qq => setForgetQq(qq)}
          />
        </Suspense>
      ) : (
        <SectionCard
          title={`熟人档案列表（共 ${totalIdentities} 位 · 按 QQ 号强绑定）`}
          guardrail
          isLoading={identitiesQ.isLoading}
          isError={identitiesQ.isError}
          error={identitiesQ.error}
          onRetry={() => identitiesQ.refetch()}
          actions={
            <div className="flex items-center gap-2">
              <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>
                上一页
              </Button>
              <Button size="sm" variant="outline" disabled={offset + limit >= totalIdentities} onClick={() => setOffset(offset + limit)}>
                下一页
              </Button>
            </div>
          }
        >
          <div className="mb-4 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
              <Input
                value={q}
                onChange={e => { setQ(e.target.value); setOffset(0); }}
                placeholder="按 QQ 号、昵称、曾用名或群名片精确检索..."
                className="pl-8"
              />
            </div>
            <Input
              value={groupFilter}
              onChange={e => { setGroupFilter(e.target.value); setOffset(0); }}
              placeholder="按群号过滤（如 1001）..."
              inputMode="numeric"
            />
          </div>

          {!identitiesQ.data?.items?.length ? (
            <EmptyState icon={<Users className="h-6 w-6" />} title="暂无匹配的 QQ 熟人记录" />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-[var(--border-strong)] font-mono text-[11px] text-[var(--text-muted)]">
                    <th className="py-2 pr-3">QQ 号</th>
                    <th className="py-2 pr-3">主昵称</th>
                    <th className="py-2 pr-3">历史群名片 / 别名</th>
                    <th className="py-2 pr-3">熟度等级</th>
                    <th className="py-2 text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {identitiesQ.data.items.map(i => (
                    <tr key={i.qq_id}>
                      <td className="py-2.5 pr-3 font-mono font-semibold text-[var(--text-primary)]">{i.qq_id}</td>
                      <td className="py-2.5 pr-3 font-medium text-[var(--text-primary)]">{i.nickname || '-'}</td>
                      <td className="py-2.5 pr-3">
                        <div className="flex flex-wrap gap-1">
                          {(i.known_names || []).slice(0, 6).map(n => (
                            <Badge key={n} variant="info">{n}</Badge>
                          ))}
                          {Object.entries(i.group_cards || {}).slice(0, 3).map(([gid, card]) => (
                            <Badge key={gid} variant="neutral">群{gid}:{card}</Badge>
                          ))}
                        </div>
                      </td>
                      <td className="py-2.5 pr-3">
                        <Badge variant={i.relationship_tier === 'close_pal' ? 'ok' : i.relationship_tier === 'acquaintance' ? 'info' : 'warn'}>
                          {i.relationship_tier_label || '初识'} ({i.relationship_level})
                        </Badge>
                      </td>
                      <td className="py-2.5 text-right">
                        <div className="inline-flex gap-1.5">
                          <Button size="sm" variant="outline" onClick={() => setEditingIdentity(i)}>
                            <Edit3 className="h-3.5 w-3.5" />
                            编辑画像
                          </Button>
                          <Button size="sm" variant="danger" onClick={() => setForgetQq(i.qq_id)}>
                            <Trash2 className="h-3.5 w-3.5" />
                            一键忘却
                          </Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </SectionCard>
      )}

      <IdentityProfileSheet
        key={editingIdentity?.qq_id ?? 'none'}
        identity={editingIdentity}
        open={Boolean(editingIdentity)}
        onOpenChange={v => { if (!v) setEditingIdentity(null); }}
      />

      <ConfirmAlertDialog
        open={forgetQq !== null}
        onOpenChange={v => { if (!v) setForgetQq(null); }}
        title={`确认连根清理 QQ ${forgetQq ?? ''} 的全部记忆？`}
        description="该操作将级联删除该用户的所有历史聊天记录、情景记忆、旁听参与记录以及四维画像，且不可恢复！"
        confirmLabel="确认连根清理"
        isPending={forgetM.isPending}
        onConfirm={() => { if (forgetQq !== null) forgetM.mutate(forgetQq); }}
      />
    </div>
  );
}
