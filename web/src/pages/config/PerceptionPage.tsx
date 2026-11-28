import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Clock, Plus, RefreshCw, Rss, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/FormControls';

interface HotSource {
  id: number;
  name: string;
  category: string;
  feed_url: string;
  is_enabled: boolean;
}

interface HotPreset {
  name: string;
  category: string;
  feed_url: string;
}

interface BriefingLatest {
  id?: number;
  briefing_date?: string;
  digest_text: string;
  source_items: Array<{ source?: string; title?: string }>;
}

interface ScheduleSlot {
  id: number;
  start_hour: number;
  end_hour: number;
  activity: string;
  default_mood: string;
  energy_target: number;
  is_sleeping: boolean;
}

export function PerceptionPage() {
  const qc = useQueryClient();
  const [name, setName] = useState('');
  const [category, setCategory] = useState('general');
  const [feedUrl, setFeedUrl] = useState('');

  const briefingQ = useQuery({
    queryKey: ['briefing-latest'],
    queryFn: () => apiFetch<BriefingLatest>('/api/ops/briefings/latest'),
  });
  const sourcesQ = useQuery({
    queryKey: ['hot-sources'],
    queryFn: () => apiFetch<HotSource[]>('/api/ops/hot-sources'),
  });
  const presetsQ = useQuery({
    queryKey: ['hot-presets'],
    queryFn: () => apiFetch<HotPreset[]>('/api/ops/hot-sources/presets'),
  });
  const scheduleQ = useQuery({
    queryKey: ['life-schedule'],
    queryFn: () => apiFetch<ScheduleSlot[]>('/api/ops/schedule'),
  });

  const refreshBriefingM = useMutation({
    mutationFn: () => apiFetch<{ ok: boolean; message?: string }>('/api/ops/briefings/refresh', { method: 'POST' }),
    onSuccess: r => {
      if (r.ok) toast.success('今日刷网简报已更新');
      else toast.warning(r.message || '未能拉取到新内容');
      qc.invalidateQueries({ queryKey: ['briefing-latest'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '刷新简报失败'),
  });

  const syncScheduleM = useMutation({
    mutationFn: () =>
      apiFetch<{ current_activity: string; mood: string }>('/api/ops/schedule/sync', {
        method: 'POST',
        body: '{}',
      }),
    onSuccess: r => toast.success(`自我作息已同步：${r.current_activity} (${r.mood})`),
    onError: err => toast.error(err instanceof Error ? err.message : '同步失败'),
  });

  const addSourceM = useMutation({
    mutationFn: () => {
      if (!name.trim() || !feedUrl.trim()) throw new Error('请填写渠道名称与 RSS 地址');
      return apiFetch('/api/ops/hot-sources', {
        method: 'POST',
        body: JSON.stringify({
          name: name.trim(),
          category: category.trim() || 'general',
          feed_url: feedUrl.trim(),
          is_enabled: true,
        }),
      });
    },
    onSuccess: () => {
      toast.success('热点渠道已添加');
      setName('');
      setFeedUrl('');
      qc.invalidateQueries({ queryKey: ['hot-sources'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '添加失败'),
  });

  const toggleSourceM = useMutation({
    mutationFn: ({ id, is_enabled }: { id: number; is_enabled: boolean }) =>
      apiFetch(`/api/ops/hot-sources/${id}`, {
        method: 'PATCH',
        body: JSON.stringify({ is_enabled }),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['hot-sources'] }),
  });

  const delSourceM = useMutation({
    mutationFn: (id: number) => apiFetch(`/api/ops/hot-sources/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      toast.success('已移除热点渠道');
      qc.invalidateQueries({ queryKey: ['hot-sources'] });
    },
  });

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
          联网热点与 24h 作息状态
        </h1>
        <p className="text-xs text-[var(--text-muted)]">
          配置每日刷网简报订阅源，以及驱动 EchoSea 精力、心情与昼夜节律的 24 小时生物钟
        </p>
      </div>

      {/* Latest Briefing */}
      <SectionCard
        title="今日刷网简报"
        description={
          briefingQ.data?.briefing_date
            ? `简报日期：${briefingQ.data.briefing_date} · 入选条目 ${briefingQ.data.source_items?.length || 0} 条`
            : '每日定时轮询启用信源并提炼群体话题常识'
        }
        actions={
          <Button size="sm" loading={refreshBriefingM.isPending} onClick={() => refreshBriefingM.mutate()}>
            <RefreshCw className="h-3.5 w-3.5" />
            立即刷新简报
          </Button>
        }
        isLoading={briefingQ.isLoading}
        isError={briefingQ.isError}
        error={briefingQ.error}
        onRetry={() => briefingQ.refetch()}
      >
        <div className="data-guardrail rounded-xl border border-[var(--border-subtle)] p-3.5 text-xs leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap">
          {briefingQ.data?.digest_text || '暂无今日刷网简报，请确保至少启用一个 RSS 信源后点击「立即刷新简报」'}
        </div>
      </SectionCard>

      {/* Hot Sources */}
      <SectionCard
        title="热点订阅源 (RSS / JSON Feed)"
        guardrail
        isLoading={sourcesQ.isLoading}
        isError={sourcesQ.isError}
        error={sourcesQ.error}
        onRetry={() => sourcesQ.refetch()}
      >
        <div className="space-y-4">
          {presetsQ.data && presetsQ.data.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-xs text-[var(--text-muted)]">一键填充常用源：</span>
              {presetsQ.data.map(p => (
                <Button
                  key={p.feed_url}
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    setName(p.name);
                    setCategory(p.category);
                    setFeedUrl(p.feed_url);
                  }}
                >
                  ＋ {p.name}
                </Button>
              ))}
            </div>
          )}

          {/* Responsive 2-row form (fixes old 4-col squeeze on tablet) */}
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
            <Field label="渠道名称">
              <Input value={name} onChange={e => setName(e.target.value)} placeholder="如：IT之家" />
            </Field>
            <Field label="分类标签">
              <Input value={category} onChange={e => setCategory(e.target.value)} placeholder="tech / acg" />
            </Field>
            <div className="sm:col-span-2 flex flex-col justify-end gap-2 sm:flex-row sm:items-end">
              <div className="flex-1">
                <Field label="Feed 地址">
                  <Input value={feedUrl} onChange={e => setFeedUrl(e.target.value)} placeholder="https://..." />
                </Field>
              </div>
              <Button loading={addSourceM.isPending} onClick={() => addSourceM.mutate()}>
                <Plus className="h-4 w-4" />
                添加源
              </Button>
            </div>
          </div>

          {!sourcesQ.data?.length ? (
            <EmptyState icon={<Rss className="h-6 w-6" />} title="尚未配置热点渠道" />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-[var(--border-strong)] font-mono text-[11px] text-[var(--text-muted)]">
                    <th className="py-2 pr-3">名称</th>
                    <th className="py-2 pr-3">分类</th>
                    <th className="py-2 pr-3">地址</th>
                    <th className="py-2 pr-3">状态</th>
                    <th className="py-2 text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {sourcesQ.data.map(s => (
                    <tr key={s.id}>
                      <td className="py-2.5 pr-3 font-semibold text-[var(--text-primary)]">{s.name}</td>
                      <td className="py-2.5 pr-3"><Badge variant="info">{s.category}</Badge></td>
                      <td className="py-2.5 pr-3 font-mono text-[11px] text-[var(--text-muted)] break-all max-w-xs">{s.feed_url}</td>
                      <td className="py-2.5 pr-3">
                        <Badge variant={s.is_enabled ? 'ok' : 'warn'}>{s.is_enabled ? '启用' : '停用'}</Badge>
                      </td>
                      <td className="py-2.5 text-right">
                        <div className="inline-flex gap-1.5">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => toggleSourceM.mutate({ id: s.id, is_enabled: !s.is_enabled })}
                          >
                            {s.is_enabled ? '停用' : '启用'}
                          </Button>
                          <Button
                            size="sm"
                            variant="danger"
                            onClick={() => delSourceM.mutate(s.id)}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </SectionCard>

      {/* 24h Biological Clock */}
      <SectionCard
        title="24 小时生物钟作息表"
        actions={
          <Button size="sm" variant="secondary" loading={syncScheduleM.isPending} onClick={() => syncScheduleM.mutate()}>
            <Clock className="h-3.5 w-3.5" />
            立即同步当前作息
          </Button>
        }
        isLoading={scheduleQ.isLoading}
        isError={scheduleQ.isError}
        error={scheduleQ.error}
        onRetry={() => scheduleQ.refetch()}
      >
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-[var(--border-strong)] font-mono text-[11px] text-[var(--text-muted)]">
                <th className="py-2 pr-4">时段</th>
                <th className="py-2 pr-4">当前活动</th>
                <th className="py-2 pr-4">基线心情</th>
                <th className="py-2">目标精力</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {(scheduleQ.data || []).map(sl => (
                <tr key={sl.id}>
                  <td className="py-2 pr-4 font-mono">{sl.start_hour}:00 - {sl.end_hour}:00</td>
                  <td className="py-2 pr-4 font-medium text-[var(--text-primary)]">{sl.activity}</td>
                  <td className="py-2 pr-4"><Badge variant="info">{sl.default_mood}</Badge></td>
                  <td className="py-2 font-mono">{sl.energy_target}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </SectionCard>
    </div>
  );
}
