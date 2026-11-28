import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Bell, CheckCircle2, Settings } from 'lucide-react';
import { apiFetch } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { NativeSelect } from '@/components/ui/FormControls';
import { SlideOverSheet } from '@/components/ui/Overlays';
import { SEVERITY_LABELS, formatLocalTime } from '@/lib/utils';

interface AlertEventItem {
  id: number;
  severity: 'info' | 'warning' | 'critical' | string;
  category: string;
  title: string;
  detail: string;
  delivered_channels: string[];
  created_at: string;
}

export function AlertsPage() {
  const [severityFilter, setSeverityFilter] = useState('');
  const [selected, setSelected] = useState<AlertEventItem | null>(null);

  const query = useQuery({
    queryKey: ['alert-events'],
    queryFn: () => apiFetch<AlertEventItem[]>('/api/alerts/events'),
  });

  const filtered = useMemo(() => {
    const items = query.data || [];
    if (!severityFilter) return items;
    return items.filter(e => e.severity === severityFilter);
  }, [query.data, severityFilter]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
            告警事件中心
          </h1>
          <p className="text-xs text-[var(--text-muted)]">
            展示最近 50 条系统异常与阈值通知记录，点击条目查看完整排障详情与投递回执
          </p>
        </div>
        <Link to="/config/alert-channels" className="no-underline">
          <Button variant="outline" size="sm">
            <Settings className="h-3.5 w-3.5" />
            管理告警通道
          </Button>
        </Link>
      </div>

      <SectionCard
        title="告警事件流水"
        guardrail
        isLoading={query.isLoading}
        isError={query.isError}
        error={query.error}
        onRetry={() => query.refetch()}
        actions={
          <div className="w-36">
            <NativeSelect
              value={severityFilter}
              onChange={e => setSeverityFilter(e.target.value)}
            >
              <option value="">全部级别</option>
              <option value="critical">严重 (critical)</option>
              <option value="warning">警告 (warning)</option>
              <option value="info">提示 (info)</option>
            </NativeSelect>
          </div>
        }
      >
        {!filtered.length ? (
          <EmptyState
            icon={<CheckCircle2 className="h-7 w-7 text-[var(--ok-fg)]" />}
            title="当前无告警异常"
            hint="所有监控指标与模型通道运行正常"
          />
        ) : (
          <div className="divide-y divide-[var(--border-subtle)]">
            {filtered.map(ev => {
              const v = ev.severity === 'critical' ? 'err' : ev.severity === 'warning' ? 'warn' : 'info';
              return (
                <div
                  key={ev.id}
                  onClick={() => setSelected(ev)}
                  className="flex flex-wrap items-center justify-between gap-3 py-3 px-2 rounded-lg hover:bg-black/5 dark:hover:bg-white/5 cursor-pointer transition-colors"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant={v}>{SEVERITY_LABELS[ev.severity] || ev.severity}</Badge>
                      <Badge variant="neutral">{ev.category}</Badge>
                      <span className="text-sm font-medium text-[var(--text-primary)]">{ev.title}</span>
                    </div>
                    <p className="truncate max-w-2xl text-xs text-[var(--text-muted)]">
                      {ev.detail}
                    </p>
                  </div>
                  <div className="flex items-center gap-2 text-xs text-[var(--text-muted)] font-mono">
                    {ev.delivered_channels?.length > 0 && (
                      <Badge variant="ok">已触达 {ev.delivered_channels.length} 路</Badge>
                    )}
                    <span>{formatLocalTime(ev.created_at)}</span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </SectionCard>

      <SlideOverSheet
        open={Boolean(selected)}
        onOpenChange={v => { if (!v) setSelected(null); }}
        title={selected?.title || '告警详情'}
        description={selected ? `${selected.category} · ${formatLocalTime(selected.created_at, true)}` : undefined}
      >
        {selected && (
          <div className="space-y-4 text-xs">
            <div className="flex items-center gap-2">
              <Bell className="h-4 w-4 text-[var(--accent)]" />
              <Badge
                variant={selected.severity === 'critical' ? 'err' : selected.severity === 'warning' ? 'warn' : 'info'}
              >
                {SEVERITY_LABELS[selected.severity] || selected.severity}
              </Badge>
              <Badge variant="neutral">{selected.category}</Badge>
            </div>
            <div className="data-guardrail rounded-xl border border-[var(--border-subtle)] p-3.5 leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap">
              {selected.detail}
            </div>
            <div className="space-y-1.5">
              <div className="font-semibold text-[var(--text-primary)]">投递回执</div>
              {selected.delivered_channels?.length ? (
                <div className="flex flex-wrap gap-1.5">
                  {selected.delivered_channels.map(ch => (
                    <Badge key={ch} variant="ok">{ch}</Badge>
                  ))}
                </div>
              ) : (
                <p className="text-[var(--text-muted)]">未投递外部通道（可能未配置启用的告警通道）</p>
              )}
            </div>
          </div>
        )}
      </SlideOverSheet>
    </div>
  );
}
