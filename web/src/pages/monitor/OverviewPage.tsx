import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  Cpu,
  MessageSquare,
  Mic,
  Radio,
  ShieldCheck,
  Zap,
} from 'lucide-react';
import { apiFetch } from '@/lib/api';
import { Badge, Card, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { SLOT_LABELS, cn, formatCompactNum } from '@/lib/utils';

interface UsagePoint {
  date?: string;
  hour?: string;
  label: string;
  prompt_tokens: number;
  completion_tokens: number;
  tokens: number;
  tts_chars: number;
  calls: number;
}

interface OverviewResponse {
  window_days: number;
  tokens: {
    today_prompt_tokens: number;
    today_completion_tokens: number;
    today_cached_tokens: number;
    today_total_tokens: number;
    prompt_tokens: number;
    cached_tokens: number;
    completion_tokens: number;
    total_tokens: number;
    prompt_cache_hit_rate_pct: number;
    total_calls: number;
    avg_ttft_ms: number;
    p95_ttft_ms: number;
    slow_response_alerts: number;
    latency_excluded_calls: number;
  };
  cost: {
    window_cost_usd: number;
    today_spend_usd: number;
    daily_budget_usd: number;
    budget_fuse_active: boolean;
  };
  tts: {
    today_chars: number;
    total_chars: number;
    total_attempts: number;
    synthesized_count: number;
    onebot_accepted_count: number;
    success_rate_pct: number;
    onebot_accept_rate_pct: number | null;
  };
  by_slot: Array<{
    slot: string;
    unit?: string;
    prompt_tokens: number;
    completion_tokens: number;
    tokens: number;
    chars?: number;
    calls: number;
  }>;
  usage_series: { daily: UsagePoint[]; hourly: UsagePoint[] };
  gatekeeper: {
    total_messages: number;
    pass_rate_pct: number;
    breakdown: Record<string, number>;
  };
  counts: {
    qq_identities: number;
    outbox_sent: number;
    stickers_approved: number;
  };
  health: {
    gateway: { gateway: string; mode: string; connected: boolean };
    state_store: string;
    plugins: Array<{ name: string; version: string }>;
    mood_drift?: { valence: number; arousal: number; label: string };
  };
  recent_alerts: Array<{
    id: number;
    severity: string;
    category: string;
    title: string;
    created_at: string;
  }>;
}

export function OverviewPage() {
  const [days, setDays] = useState<1 | 7 | 30 | 90>(7);
  const [granularity, setGranularity] = useState<'daily' | 'hourly'>('daily');
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const tzOffset = -new Date().getTimezoneOffset();
  const query = useQuery({
    queryKey: ['dashboard-overview', days, tzOffset],
    queryFn: () =>
      apiFetch<OverviewResponse>(`/api/dashboard/overview?days=${days}&tz_offset_minutes=${tzOffset}`),
  });

  const d = query.data;
  const series = d ? (granularity === 'hourly' ? d.usage_series.hourly : d.usage_series.daily) : [];
  const maxTok = Math.max(1, ...series.map(p => p.tokens || 0));
  const selectedPoint = hoverIdx !== null ? series[hoverIdx] : series[series.length - 1];

  return (
    <div className="space-y-4">
      {/* Header + Window Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
            运行观测概览
          </h1>
          <p className="text-xs text-[var(--text-muted)]">
            实时聚合 Token 消耗、首 Token 响应时间（TTFT）、门卫放行率与网关健康状态
          </p>
        </div>
        <div className="flex items-center gap-1 rounded-xl border border-[var(--border-subtle)] p-1 glass-panel">
          {([1, 7, 30, 90] as const).map(w => (
            <button
              key={w}
              type="button"
              onClick={() => {
                setDays(w);
                setHoverIdx(null);
              }}
              className={cn(
                'rounded-lg px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer',
                days === w
                  ? 'bg-[var(--accent)] text-white shadow-xs'
                  : 'text-[var(--text-secondary)] hover:bg-black/5 dark:hover:bg-white/5',
              )}
            >
              近 {w} 天
            </button>
          ))}
        </div>
      </div>

      {/* KPI Row */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <SectionCard
          title="今日 Token 消耗"
          actions={<Cpu className="h-4 w-4 text-[var(--accent)]" />}
          isLoading={query.isLoading}
          isError={query.isError}
          error={query.error}
          onRetry={() => query.refetch()}
        >
          {d && (
            <div className="space-y-2">
              <div className="font-mono text-2xl font-bold tabular-nums text-[var(--text-primary)]">
                {d.tokens.today_total_tokens.toLocaleString()}
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-black/10 dark:bg-white/10">
                <div
                  className="h-full rounded-full bg-[var(--accent)]"
                  style={{ width: `${Math.min(100, d.tokens.prompt_cache_hit_rate_pct)}%` }}
                />
              </div>
              <div className="text-xs text-[var(--text-muted)]">
                近 {d.window_days} 天总计 <strong className="text-[var(--text-primary)]">{d.tokens.total_tokens.toLocaleString()}</strong> · 缓存命中 {d.tokens.prompt_cache_hit_rate_pct}%
              </div>
            </div>
          )}
        </SectionCard>

        <SectionCard
          title="首 Token 响应时间（TTFT）"
          actions={<Zap className="h-4 w-4 text-[var(--accent)]" />}
          isLoading={query.isLoading}
          isError={query.isError}
          error={query.error}
          onRetry={() => query.refetch()}
        >
          {d && (
            <div className="space-y-2">
              {d.tokens.total_calls === 0 ? (
                <div className="text-sm font-medium text-[var(--text-muted)] py-2">
                  近 {d.window_days} 天暂无生产对话样本
                </div>
              ) : (
                <div className="flex items-baseline gap-2">
                  <span className="font-mono text-2xl font-bold tabular-nums text-[var(--text-primary)]">
                    {d.tokens.avg_ttft_ms}ms
                  </span>
                  <span className="font-mono text-xs text-[var(--text-muted)]">
                    P95 {d.tokens.p95_ttft_ms}ms
                  </span>
                </div>
              )}
              <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]">
                <span>排除 {d.tokens.latency_excluded_calls} 条异常样本</span>
                {d.tokens.slow_response_alerts > 0 && (
                  <Link
                    to={`/monitor/traces?status=error&since=${days}d`}
                    className="no-underline"
                  >
                    <Badge variant="warn">
                      <AlertTriangle className="h-3 w-3" />
                      慢响应告警 {d.tokens.slow_response_alerts} → 排查
                    </Badge>
                  </Link>
                )}
              </div>
            </div>
          )}
        </SectionCard>

        <SectionCard
          title="门卫放行率"
          actions={<ShieldCheck className="h-4 w-4 text-[var(--accent)]" />}
          isLoading={query.isLoading}
          isError={query.isError}
          error={query.error}
          onRetry={() => query.refetch()}
        >
          {d && (
            <div className="space-y-2">
              <div className="font-mono text-2xl font-bold tabular-nums text-[var(--text-primary)]">
                {d.gatekeeper.pass_rate_pct}%
              </div>
              <div className="text-xs text-[var(--text-muted)]">
                近 {d.window_days} 天累计评估 <strong className="text-[var(--text-primary)]">{d.gatekeeper.total_messages.toLocaleString()}</strong> 条入站消息
              </div>
            </div>
          )}
        </SectionCard>

        <SectionCard
          title="语音合成字符 (TTS)"
          actions={<Mic className="h-4 w-4 text-[var(--accent)]" />}
          isLoading={query.isLoading}
          isError={query.isError}
          error={query.error}
          onRetry={() => query.refetch()}
        >
          {d && (
            <div className="space-y-2">
              <div className="font-mono text-2xl font-bold tabular-nums text-[var(--text-primary)]">
                {d.tts.today_chars.toLocaleString()} <span className="text-sm font-normal">字</span>
              </div>
              <div className="text-xs text-[var(--text-muted)]">
                近 {d.window_days} 天 {d.tts.total_chars.toLocaleString()} 字 · 成功率 {d.tts.success_rate_pct}% / 受理 {d.tts.onebot_accept_rate_pct ?? '-'}%
              </div>
            </div>
          )}
        </SectionCard>
      </div>

      {/* Health & Gatekeeper Breakdown */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <SectionCard
          title="系统健康与情绪基线"
          isLoading={query.isLoading}
          isError={query.isError}
          error={query.error}
          onRetry={() => query.refetch()}
        >
          {d && (
            <div className="space-y-3">
              <div className="flex flex-wrap gap-2">
                <Link to="/monitor/alerts" className="no-underline">
                  <Badge variant={d.health.gateway.connected ? 'ok' : 'err'}>
                    <Radio className="h-3 w-3" />
                    {d.health.gateway.gateway} · {d.health.gateway.connected ? '已连接' : '未连接 · 点击查看告警'}
                  </Badge>
                </Link>
                <Badge variant="info">状态库：{d.health.state_store}</Badge>
                <Badge variant="accent">已加载插件：{d.health.plugins.length} 个</Badge>
                {d.health.mood_drift?.label && (
                  <Badge variant={d.health.mood_drift.valence < -0.15 ? 'warn' : 'neutral'}>
                    情绪：{d.health.mood_drift.label} (V:{d.health.mood_drift.valence.toFixed(2)} / A:{d.health.mood_drift.arousal.toFixed(2)})
                  </Badge>
                )}
              </div>
              <div className="grid grid-cols-3 gap-2 rounded-xl border border-[var(--border-subtle)] p-3 text-center text-xs">
                <div>
                  <div className="font-mono text-base font-bold text-[var(--text-primary)]">
                    {d.counts.qq_identities}
                  </div>
                  <div className="text-[var(--text-muted)]">熟人档案</div>
                </div>
                <div>
                  <div className="font-mono text-base font-bold text-[var(--text-primary)]">
                    {d.counts.stickers_approved}
                  </div>
                  <div className="text-[var(--text-muted)]">启用表情</div>
                </div>
                <div>
                  <div className="font-mono text-base font-bold text-[var(--text-primary)]">
                    {d.counts.outbox_sent}
                  </div>
                  <div className="text-[var(--text-muted)]">出站投递</div>
                </div>
              </div>
              {d.cost.daily_budget_usd > 0 && (
                <div className="text-xs text-[var(--text-muted)]">
                  今日估算花费 ${d.cost.today_spend_usd.toFixed(4)} / 日预算上限 ${d.cost.daily_budget_usd.toFixed(2)}
                  {d.cost.budget_fuse_active && (
                    <Badge variant="err" className="ml-2">预算熔断已触发</Badge>
                  )}
                </div>
              )}
            </div>
          )}
        </SectionCard>

        <SectionCard
          title="门卫分层决策分布"
          actions={
            <Link to="/monitor/traces" className="no-underline">
              <Button size="sm" variant="ghost">
                查看追踪明细 →
              </Button>
            </Link>
          }
          isLoading={query.isLoading}
          isError={query.isError}
          error={query.error}
          onRetry={() => query.refetch()}
        >
          {d && (
            <div className="space-y-3">
              {[
                { key: 'direct_pass', label: '直接放行（@ / 引用 / 直呼小名）', color: 'var(--accent)' },
                { key: 'soft_entry', label: '降权软切入（主动接梗）', color: '#10b981' },
                { key: 'silent', label: '静默旁听（沉淀边缘记忆）', color: '#64748b' },
                { key: 'blocked_recall', label: '撤回即时拦截', color: '#ef4444' },
              ].map(row => {
                const count = d.gatekeeper.breakdown[row.key] || 0;
                const total = Math.max(1, d.gatekeeper.total_messages);
                const pct = ((count / total) * 100).toFixed(1);
                return (
                  <div key={row.key} className="space-y-1">
                    <div className="flex justify-between text-xs">
                      <span className="text-[var(--text-secondary)]">{row.label}</span>
                      <span className="font-mono text-[var(--text-primary)]">
                        {count} ({pct}%)
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-black/10 dark:bg-white/10">
                      <div
                        className="h-full rounded-full transition-all"
                        style={{ width: `${pct}%`, backgroundColor: row.color }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </SectionCard>
      </div>

      {/* Token Trend Chart */}
      <SectionCard
        title="Token 消耗趋势"
        description={
          selectedPoint
            ? `${selectedPoint.hour || selectedPoint.date} · 总计 ${selectedPoint.tokens.toLocaleString()} Token（输入 ${selectedPoint.prompt_tokens.toLocaleString()} / 输出 ${selectedPoint.completion_tokens.toLocaleString()}）· ${selectedPoint.calls} 次调用`
            : '悬停或点击柱条查看分时段明细'
        }
        actions={
          <div className="flex rounded-lg border border-[var(--border-subtle)] p-0.5 text-xs">
            <button
              type="button"
              onClick={() => { setGranularity('daily'); setHoverIdx(null); }}
              className={cn(
                'rounded-md px-2.5 py-1 cursor-pointer',
                granularity === 'daily' ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-semibold' : 'text-[var(--text-muted)]',
              )}
            >
              按天
            </button>
            <button
              type="button"
              onClick={() => { setGranularity('hourly'); setHoverIdx(null); }}
              className={cn(
                'rounded-md px-2.5 py-1 cursor-pointer',
                granularity === 'hourly' ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-semibold' : 'text-[var(--text-muted)]',
              )}
            >
              24 小时
            </button>
          </div>
        }
        isLoading={query.isLoading}
        isError={query.isError}
        error={query.error}
        onRetry={() => query.refetch()}
      >
        {!series.length ? (
          <EmptyState icon={<Activity className="h-6 w-6" />} title="暂无消耗趋势数据" />
        ) : (
          <div
            className={cn(
              'flex w-full items-stretch pt-2 pb-1',
              series.length <= 7
                ? 'gap-3'
                : series.length <= 14
                  ? 'gap-2'
                  : series.length <= 31
                    ? 'gap-1'
                    : 'gap-[2px]',
            )}
          >
            {series.map((pt, idx) => {
              const pct = pt.tokens > 0 ? Math.max(6, Math.round((pt.tokens / maxTok) * 100)) : 3;
              const isSelected = hoverIdx === idx;
              const isDense = series.length > 24;
              const labelStep =
                series.length <= 12 ? 1 : series.length <= 24 ? 3 : series.length <= 35 ? 5 : 15;
              const showTop =
                pt.tokens > 0 &&
                (isSelected || (!isDense && pt.tokens === maxTok) || series.length <= 12);
              const showLabel =
                labelStep === 1 || idx === 0 || idx === series.length - 1 || idx % labelStep === 0;
              return (
                <button
                  key={`${pt.label}-${idx}`}
                  type="button"
                  onMouseEnter={() => setHoverIdx(idx)}
                  onClick={() => setHoverIdx(idx)}
                  className="flex min-w-0 flex-1 flex-col items-center justify-end gap-1.5 cursor-pointer group"
                >
                  <div className="relative flex h-4 w-full shrink-0 items-center justify-center">
                    {showTop && (
                      <span className="pointer-events-none absolute left-1/2 -translate-x-1/2 whitespace-nowrap font-mono text-[10px] leading-4 text-[var(--text-muted)]">
                        {formatCompactNum(pt.tokens)}
                      </span>
                    )}
                  </div>
                  <div
                    className={cn(
                      'flex h-28 w-full shrink-0 items-end justify-center rounded bg-black/5 dark:bg-white/5',
                      series.length <= 14 ? 'max-w-[52px] px-0.5' : 'px-0',
                    )}
                  >
                    <div
                      className={cn(
                        'w-full rounded-t transition-all',
                        pt.tokens === 0
                          ? 'bg-black/10 dark:bg-white/10'
                          : isSelected
                            ? 'bg-[var(--accent-strong)]'
                            : 'bg-[var(--accent)] opacity-85 group-hover:opacity-100',
                      )}
                      style={{ height: `${pct}%` }}
                    />
                  </div>
                  <div className="relative flex h-5 w-full shrink-0 items-center justify-center border-t border-[var(--border-subtle)] pt-1">
                    {showLabel && (
                      <span className="pointer-events-none absolute left-1/2 -translate-x-1/2 whitespace-nowrap font-mono text-[10px] leading-4 text-[var(--text-muted)]">
                        {pt.label}
                      </span>
                    )}
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </SectionCard>

      {/* By-Slot Table */}
      <SectionCard
        title="各模型槽位生产调用明细"
        guardrail
        isLoading={query.isLoading}
        isError={query.isError}
        error={query.error}
        onRetry={() => query.refetch()}
      >
        {!d?.by_slot.length ? (
          <EmptyState icon={<MessageSquare className="h-6 w-6" />} title="暂无生产调用数据" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--border-strong)] font-mono text-[11px] text-[var(--text-muted)]">
                  <th className="py-2 pr-4">槽位</th>
                  <th className="py-2 pr-4">调用次数</th>
                  <th className="py-2 pr-4">Prompt Token</th>
                  <th className="py-2 pr-4">Completion Token</th>
                  <th className="py-2">总量 / 字符</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)] font-mono">
                {d.by_slot.map(s => (
                  <tr key={s.slot}>
                    <td className="py-2.5 pr-4 font-sans">
                      <Badge variant={s.unit === 'chars' ? 'accent' : 'info'}>
                        {SLOT_LABELS[s.slot] || s.slot}
                      </Badge>
                    </td>
                    <td className="py-2.5 pr-4">{s.calls}</td>
                    <td className="py-2.5 pr-4">{s.unit === 'chars' ? '-' : s.prompt_tokens.toLocaleString()}</td>
                    <td className="py-2.5 pr-4">{s.unit === 'chars' ? '-' : s.completion_tokens.toLocaleString()}</td>
                    <td className="py-2.5 font-semibold text-[var(--text-primary)]">
                      {s.unit === 'chars'
                        ? `${(s.chars || 0).toLocaleString()} 字`
                        : `${s.tokens.toLocaleString()} Token`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>

      <Card className="hidden" />
    </div>
  );
}
