import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Copy, Filter, Route, Search } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetchWithTotal } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Input, NativeSelect } from '@/components/ui/FormControls';
import { SlideOverSheet } from '@/components/ui/Overlays';
import { STAGE_LABELS, STATUS_LABELS, cn, formatLocalTime } from '@/lib/utils';

interface TraceItem {
  id: number;
  request_id: string;
  scene: string;
  group_id: number | null;
  stage: string;
  status: string;
  latency_ms: number;
  error_type: string | null;
  meta: Record<string, unknown>;
  created_at: string;
}

interface GroupedTrace {
  request_id: string;
  scene: string;
  group_id: number | null;
  started_at: string;
  total_ms: number;
  stages: TraceItem[];
  outcome: 'delivered' | 'silent' | 'error' | 'incomplete';
  outcomeLabel: string;
  outcomeVariant: 'ok' | 'warn' | 'err' | 'info';
}

const OK_STATUSES = new Set(['ok', 'accepted', 'submitted', 'synthesized', 'direct_pass', 'soft_entry']);

function classifyRequestGroup(stages: TraceItem[]): Pick<GroupedTrace, 'outcome' | 'outcomeLabel' | 'outcomeVariant'> {
  const hasError = stages.some(s => s.status === 'error' || s.status === 'failed' || Boolean(s.error_type));
  if (hasError) {
    return { outcome: 'error', outcomeLabel: '阶段报错', outcomeVariant: 'err' };
  }
  const hasDelivered = stages.some(s => s.stage === 'onebot' && OK_STATUSES.has(s.status));
  if (hasDelivered) {
    return { outcome: 'delivered', outcomeLabel: '已投递', outcomeVariant: 'ok' };
  }
  const hasSilent = stages.some(s => s.status === 'silent' || s.status === 'blocked_recall');
  if (hasSilent) {
    return { outcome: 'silent', outcomeLabel: '门卫静默', outcomeVariant: 'warn' };
  }
  return { outcome: 'incomplete', outcomeLabel: '缺失后续回执', outcomeVariant: 'info' };
}

export function TracesPage() {
  const [searchParams] = useSearchParams();
  const [requestId, setRequestId] = useState(searchParams.get('request_id') || '');
  const [groupId, setGroupId] = useState(searchParams.get('group_id') || '');
  const [stage, setStage] = useState(searchParams.get('stage') || '');
  const [status, setStatus] = useState(searchParams.get('status') || '');
  const [since, setSince] = useState(searchParams.get('since') || '24h');
  const [offset, setOffset] = useState(0);
  const limit = 120;

  const [selectedReqId, setSelectedReqId] = useState<string | null>(null);

  const queryString = useMemo(() => {
    const sp = new URLSearchParams();
    sp.set('limit', String(limit));
    sp.set('offset', String(offset));
    if (requestId.trim()) sp.set('request_id', requestId.trim());
    if (groupId.trim() && /^\d+$/.test(groupId.trim())) sp.set('group_id', groupId.trim());
    if (stage) sp.set('stage', stage);
    if (status) sp.set('status', status);
    if (since) sp.set('since', since);
    return sp.toString();
  }, [limit, offset, requestId, groupId, stage, status, since]);

  const query = useQuery({
    queryKey: ['dashboard-traces', queryString],
    queryFn: () => apiFetchWithTotal<TraceItem[]>(`/api/dashboard/traces?${queryString}`),
  });

  const grouped = useMemo<GroupedTrace[]>(() => {
    const rows = query.data?.items || [];
    const map = new Map<string, TraceItem[]>();
    for (const r of rows) {
      const list = map.get(r.request_id) || [];
      list.push(r);
      map.set(r.request_id, list);
    }
    const groups: GroupedTrace[] = [];
    for (const [reqId, list] of map.entries()) {
      const sorted = [...list].sort(
        (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime() || a.id - b.id,
      );
      const totalMs = sorted.reduce((acc, s) => acc + Number(s.latency_ms || 0), 0);
      const first = sorted[0];
      groups.push({
        request_id: reqId,
        scene: first.scene,
        group_id: first.group_id,
        started_at: first.created_at,
        total_ms: totalMs,
        stages: sorted,
        ...classifyRequestGroup(sorted),
      });
    }
    return groups;
  }, [query.data]);

  const selectedGroup = grouped.find(g => g.request_id === selectedReqId) || null;
  const totalCount = query.data?.total || 0;

  const copyId = async (id: string) => {
    try {
      await navigator.clipboard.writeText(id);
      toast.success(`已复制 ${id}`);
    } catch {
      toast.error('剪贴板复制失败');
    }
  };

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
          全链路请求追踪
        </h1>
        <p className="text-xs text-[var(--text-muted)]">
          按 request_id 自动折叠为阶段瀑布图，一眼区分「门卫静默」「阶段报错」与「投递缺失」
        </p>
      </div>

      {/* Filters */}
      <SectionCard
        title="筛选条件"
        actions={
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setRequestId('');
              setGroupId('');
              setStage('');
              setStatus('');
              setSince('24h');
              setOffset(0);
            }}
          >
            <Filter className="h-3.5 w-3.5" />
            重置
          </Button>
        }
      >
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
            <Input
              value={requestId}
              onChange={e => { setRequestId(e.target.value); setOffset(0); }}
              placeholder="请求 ID（如 req_...）"
              className="pl-8 font-mono text-xs"
            />
          </div>
          <Input
            value={groupId}
            onChange={e => { setGroupId(e.target.value); setOffset(0); }}
            placeholder="群号 (group_id)"
            inputMode="numeric"
            className="font-mono text-xs"
          />
          <NativeSelect value={stage} onChange={e => { setStage(e.target.value); setOffset(0); }}>
            <option value="">全部阶段</option>
            <option value="inbound">入站接收 (inbound)</option>
            <option value="gatekeeper">门卫决策 (gatekeeper)</option>
            <option value="main_brain">主脑生成 (main_brain)</option>
            <option value="tts">语音合成 (tts)</option>
            <option value="onebot">OneBot 投递</option>
          </NativeSelect>
          <NativeSelect value={status} onChange={e => { setStatus(e.target.value); setOffset(0); }}>
            <option value="">全部状态</option>
            <option value="ok">正常 (ok)</option>
            <option value="direct_pass">直接放行</option>
            <option value="soft_entry">软切入</option>
            <option value="silent">门卫静默 (silent)</option>
            <option value="error">报错 (error)</option>
          </NativeSelect>
          <NativeSelect value={since} onChange={e => { setSince(e.target.value); setOffset(0); }}>
            <option value="1h">最近 1 小时</option>
            <option value="6h">最近 6 小时</option>
            <option value="24h">最近 24 小时</option>
            <option value="7d">最近 7 天</option>
            <option value="30d">最近 30 天</option>
            <option value="">全部历史</option>
          </NativeSelect>
        </div>
      </SectionCard>

      {/* Aggregated List */}
      <SectionCard
        title={`追踪会话列表（共 ${totalCount} 条阶段日志 / ${grouped.length} 次请求）`}
        guardrail
        isLoading={query.isLoading}
        isError={query.isError}
        error={query.error}
        onRetry={() => query.refetch()}
        actions={
          <div className="flex items-center gap-2 text-xs">
            <Button
              size="sm"
              variant="outline"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - limit))}
            >
              上一页
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={offset + limit >= totalCount}
              onClick={() => setOffset(offset + limit)}
            >
              下一页
            </Button>
          </div>
        }
      >
        {!grouped.length ? (
          <EmptyState icon={<Route className="h-6 w-6" />} title="没有符合筛选条件的追踪记录" />
        ) : (
          <div className="divide-y divide-[var(--border-subtle)]">
            {grouped.map(g => (
              <div
                key={g.request_id}
                onClick={() => setSelectedReqId(g.request_id)}
                className="flex flex-wrap items-center justify-between gap-3 py-3 px-2 rounded-lg hover:bg-black/5 dark:hover:bg-white/5 cursor-pointer transition-colors"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant={g.outcomeVariant}>{g.outcomeLabel}</Badge>
                    <code className="text-xs font-semibold text-[var(--text-primary)]">
                      {g.request_id}
                    </code>
                    <span className="text-xs text-[var(--text-muted)]">
                      {g.scene}{g.group_id ? ` · 群 ${g.group_id}` : ''}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                    {g.stages.map((st, idx) => (
                      <span key={st.id} className="inline-flex items-center gap-1 text-[var(--text-secondary)]">
                        {idx > 0 && <span className="text-[var(--text-muted)]">→</span>}
                        <span
                          className={cn(
                            'rounded px-1.5 py-0.5 font-mono',
                            st.status === 'error' || st.error_type
                              ? 'bg-[var(--err-bg)] text-[var(--err-fg)]'
                              : 'bg-black/5 dark:bg-white/8',
                          )}
                        >
                          {STAGE_LABELS[st.stage] || st.stage} ({st.latency_ms}ms)
                        </span>
                      </span>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-3 text-right font-mono text-xs">
                  <div>
                    <div className="font-semibold text-[var(--text-primary)]">{g.total_ms}ms</div>
                    <div className="text-[11px] text-[var(--text-muted)]">
                      {formatLocalTime(g.started_at, true)}
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </SectionCard>

      {/* 480px Waterfall Drawer */}
      <SlideOverSheet
        open={Boolean(selectedGroup)}
        onOpenChange={v => {
          if (!v) setSelectedReqId(null);
        }}
        title={
          selectedGroup ? (
            <div className="flex items-center gap-2">
              <span className="font-mono text-sm">{selectedGroup.request_id}</span>
              <Button
                size="icon"
                variant="ghost"
                onClick={() => copyId(selectedGroup.request_id)}
                aria-label="复制 request_id"
              >
                <Copy className="h-3.5 w-3.5" />
              </Button>
            </div>
          ) : '请求瀑布详情'
        }
        description={
          selectedGroup
            ? `${selectedGroup.scene}${selectedGroup.group_id ? ` · 群 ${selectedGroup.group_id}` : ''} · 累计 ${selectedGroup.total_ms}ms`
            : undefined
        }
      >
        {selectedGroup && (
          <div className="space-y-5">
            <div className="flex items-center justify-between rounded-xl border border-[var(--border-subtle)] p-3 text-xs">
              <span>请求终态判断</span>
              <Badge variant={selectedGroup.outcomeVariant}>{selectedGroup.outcomeLabel}</Badge>
            </div>

            <div className="space-y-3">
              <div className="text-xs font-semibold text-[var(--text-primary)]">
                阶段瀑布时间轴（Waterfall）
              </div>
              {selectedGroup.stages.map(st => {
                const denom = Math.max(1, selectedGroup.total_ms);
                const widthPct = Math.max(6, Math.round((st.latency_ms / denom) * 100));
                const isErr = st.status === 'error' || Boolean(st.error_type);
                return (
                  <div
                    key={st.id}
                    className="data-guardrail rounded-xl border border-[var(--border-subtle)] p-3 space-y-2"
                  >
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-semibold text-[var(--text-primary)]">
                        {STAGE_LABELS[st.stage] || st.stage}
                      </span>
                      <div className="flex items-center gap-1.5">
                        <Badge variant={isErr ? 'err' : st.status === 'silent' ? 'warn' : 'ok'}>
                          {STATUS_LABELS[st.status] || st.status}
                        </Badge>
                        <span className="font-mono text-[var(--text-muted)]">{st.latency_ms}ms</span>
                      </div>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-black/10 dark:bg-white/10">
                      <div
                        className={cn('h-full rounded-full', isErr ? 'bg-rose-500' : 'bg-[var(--accent)]')}
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                    {st.error_type && (
                      <div className="text-xs font-medium text-[var(--err-fg)]">
                        异常类型：{st.error_type}
                      </div>
                    )}
                    {st.meta && Object.keys(st.meta).length > 0 && (
                      <pre className="overflow-x-auto rounded-lg bg-black/5 dark:bg-white/5 p-2 font-mono text-[11px] text-[var(--text-secondary)]">
                        {JSON.stringify(st.meta, null, 2)}
                      </pre>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </SlideOverSheet>
    </div>
  );
}
