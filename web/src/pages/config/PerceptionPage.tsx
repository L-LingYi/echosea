import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Clock, Eye, Plus, RefreshCw, Rss, Save, Send, Trash2, X } from 'lucide-react';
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

interface DailyDigestConfig {
  enabled: boolean;
  allow_member_trigger: boolean;
  send_hour: number;
  send_minute: number;
  target_groups: number[];
  max_items: number;
  preferred_tags: string[];
  excluded_tags: string[];
  focus_hint: string;
  last_daily_digest_date?: string | null;
  preferred_tag_presets?: string[];
  excluded_tag_presets?: string[];
}

interface DailyDigestSendRes {
  ok: boolean;
  dry_run?: boolean;
  reason?: string;
  sent_count: number;
  sent_groups: number[];
  digest_text: string;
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

  const [digestEnabled, setDigestEnabled] = useState(true);
  const [allowMemberTrigger, setAllowMemberTrigger] = useState(true);
  const [digestTime, setDigestTime] = useState('09:30');
  const [digestMaxItems, setDigestMaxItems] = useState(5);
  const [digestGroups, setDigestGroups] = useState('');
  const [preferredTags, setPreferredTags] = useState<string[]>([]);
  const [excludedTags, setExcludedTags] = useState<string[]>([]);
  const [customPrefInput, setCustomPrefInput] = useState('');
  const [customExclInput, setCustomExclInput] = useState('');
  const [digestFocus, setDigestFocus] = useState('');
  const [digestPreview, setDigestPreview] = useState('');

  const digestCfgQ = useQuery({
    queryKey: ['daily-digest-config'],
    queryFn: () => apiFetch<DailyDigestConfig>('/api/ops/daily-digest/config'),
  });

  useEffect(() => {
    if (!digestCfgQ.data) return;
    setDigestEnabled(Boolean(digestCfgQ.data.enabled));
    setAllowMemberTrigger(digestCfgQ.data.allow_member_trigger ?? true);
    const hh = String(digestCfgQ.data.send_hour ?? 9).padStart(2, '0');
    const mm = String(digestCfgQ.data.send_minute ?? 30).padStart(2, '0');
    setDigestTime(`${hh}:${mm}`);
    setDigestMaxItems(digestCfgQ.data.max_items ?? 5);
    setDigestGroups((digestCfgQ.data.target_groups || []).join(', '));
    setPreferredTags(digestCfgQ.data.preferred_tags || []);
    setExcludedTags(digestCfgQ.data.excluded_tags || []);
    setDigestFocus(digestCfgQ.data.focus_hint || '');
  }, [digestCfgQ.data]);

  const toggleTag = (list: string[], setList: (next: string[]) => void, tag: string) => {
    if (list.includes(tag)) setList(list.filter(t => t !== tag));
    else setList([...list, tag]);
  };

  const addCustomTag = (
    raw: string,
    list: string[],
    setList: (next: string[]) => void,
    clearInput: () => void,
  ) => {
    const clean = raw.trim().slice(0, 24);
    if (!clean) return;
    if (!list.includes(clean)) setList([...list, clean]);
    clearInput();
  };

  const saveDigestCfgM = useMutation({
    mutationFn: () => {
      const [hStr, mStr] = (digestTime || '09:30').split(':');
      return apiFetch<DailyDigestConfig & { ok: boolean }>('/api/ops/daily-digest/config', {
        method: 'PUT',
        body: JSON.stringify({
          enabled: digestEnabled,
          allow_member_trigger: allowMemberTrigger,
          send_hour: Number(hStr ?? 9),
          send_minute: Number(mStr ?? 30),
          max_items: Number(digestMaxItems || 5),
          target_groups: digestGroups,
          preferred_tags: preferredTags,
          excluded_tags: excludedTags,
          focus_hint: digestFocus,
        }),
      });
    },
    onSuccess: () => {
      toast.success('每日热点群推送与偏好标签配置已保存');
      qc.invalidateQueries({ queryKey: ['daily-digest-config'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '保存失败'),
  });

  const sendDigestM = useMutation({
    mutationFn: ({ dryRun }: { dryRun: boolean }) =>
      apiFetch<DailyDigestSendRes>('/api/ops/daily-digest/send', {
        method: 'POST',
        body: JSON.stringify({
          dry_run: dryRun,
          force: !dryRun,
          group_ids: digestGroups.trim() ? digestGroups : undefined,
          preferred_tags: preferredTags,
          excluded_tags: excludedTags,
          max_items: Number(digestMaxItems || 5),
          focus_hint: digestFocus,
        }),
      }),
    onSuccess: (res, vars) => {
      if (res.digest_text) setDigestPreview(res.digest_text);
      if (vars.dryRun) {
        if (res.ok) toast.success('已生成今日精炼热点总结预览');
        else toast.warning(res.reason || '未能生成总结');
      } else if (res.sent_count > 0) {
        toast.success(`已推送精炼热点总结到 ${res.sent_count} 个群`);
        qc.invalidateQueries({ queryKey: ['daily-digest-config'] });
      } else {
        toast.warning(res.reason || '未发送到任何群（请检查群号或权限）');
      }
    },
    onError: err => toast.error(err instanceof Error ? err.message : '生成/发送失败'),
  });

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

      {/* Daily Curated Hot-Topic Group Digest */}
      <SectionCard
        title="每日热点精炼群推送"
        description={
          digestCfgQ.data?.last_daily_digest_date
            ? `由主脑从每日热榜筛选高信息密度内容后独立重写总结（非照搬标题） · 上次群发：${digestCfgQ.data.last_daily_digest_date}`
            : '每日定时从热榜筛选高信息密度动态，由主脑消化后用精炼大白话总结发到群里'
        }
        actions={
          <div className="flex flex-wrap gap-1.5">
            <Button
              size="sm"
              variant="secondary"
              loading={sendDigestM.isPending && sendDigestM.variables?.dryRun === true}
              onClick={() => sendDigestM.mutate({ dryRun: true })}
            >
              <Eye className="h-3.5 w-3.5" />
              预览今日总结
            </Button>
            <Button
              size="sm"
              variant="outline"
              loading={sendDigestM.isPending && sendDigestM.variables?.dryRun === false}
              onClick={() => sendDigestM.mutate({ dryRun: false })}
            >
              <Send className="h-3.5 w-3.5" />
              立即推送到群
            </Button>
            <Button size="sm" loading={saveDigestCfgM.isPending} onClick={() => saveDigestCfgM.mutate()}>
              <Save className="h-3.5 w-3.5" />
              保存配置
            </Button>
          </div>
        }
        isLoading={digestCfgQ.isLoading}
        isError={digestCfgQ.isError}
        error={digestCfgQ.error}
        onRetry={() => digestCfgQ.refetch()}
      >
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <Field label="每日定时推送">
              <label className="data-guardrail flex min-h-[42px] md:min-h-[36px] cursor-pointer items-center gap-2 rounded-lg border border-[var(--border-strong)] px-3 py-1.5 text-xs text-[var(--text-primary)]">
                <input
                  type="checkbox"
                  checked={digestEnabled}
                  onChange={e => setDigestEnabled(e.target.checked)}
                  className="h-4 w-4 accent-[var(--accent)]"
                />
                <span>{digestEnabled ? '自动群发已开启' : '自动群发已暂停'}</span>
              </label>
            </Field>
            <Field
              label="群成员主动获取"
              hint="群里发「今日热点」「热点总结」或 @机器人 问今天有啥热点"
            >
              <label className="data-guardrail flex min-h-[42px] md:min-h-[36px] cursor-pointer items-center gap-2 rounded-lg border border-[var(--border-strong)] px-3 py-1.5 text-xs text-[var(--text-primary)]">
                <input
                  type="checkbox"
                  checked={allowMemberTrigger}
                  onChange={e => setAllowMemberTrigger(e.target.checked)}
                  className="h-4 w-4 accent-[var(--accent)]"
                />
                <span>{allowMemberTrigger ? '允许群友主动召唤' : '仅后台定时推送'}</span>
              </label>
            </Field>
            <Field label="每日推送时间 (北京时间)">
              <Input type="time" value={digestTime} onChange={e => setDigestTime(e.target.value)} />
            </Field>
            <Field label="精选条数 (3–8 条)">
              <Input
                type="number"
                min={3}
                max={8}
                value={digestMaxItems}
                onChange={e => setDigestMaxItems(Number(e.target.value))}
              />
            </Field>
            <Field label="目标群号 (留空=最近活跃群)">
              <Input
                value={digestGroups}
                onChange={e => setDigestGroups(e.target.value)}
                placeholder="如：486135657, 759047760"
              />
            </Field>
          </div>

          {/* Tag-based Preferences */}
          <div className="space-y-3 rounded-xl border border-[var(--border-subtle)] p-3.5">
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-[var(--text-secondary)]">
                  关注标签（优先精选这些领域）
                </span>
                <div className="flex items-center gap-1.5">
                  <Input
                    value={customPrefInput}
                    onChange={e => setCustomPrefInput(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        addCustomTag(customPrefInput, preferredTags, setPreferredTags, () => setCustomPrefInput(''));
                      }
                    }}
                    placeholder="自定义关注标签..."
                    className="!min-h-[30px] !py-1 !text-xs w-36"
                  />
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => addCustomTag(customPrefInput, preferredTags, setPreferredTags, () => setCustomPrefInput(''))}
                  >
                    <Plus className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {Array.from(new Set([...(digestCfgQ.data?.preferred_tag_presets || []), ...preferredTags])).map(tag => {
                  const active = preferredTags.includes(tag);
                  return (
                    <button
                      key={`pref-${tag}`}
                      type="button"
                      onClick={() => toggleTag(preferredTags, setPreferredTags, tag)}
                      className={
                        active
                          ? 'inline-flex items-center gap-1 rounded-full border border-[var(--accent)] bg-[var(--accent)]/15 px-2.5 py-1 text-xs font-medium text-[var(--accent)] transition-colors'
                          : 'inline-flex items-center gap-1 rounded-full border border-[var(--border-strong)] px-2.5 py-1 text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors'
                      }
                    >
                      <span>{active ? `✓ ${tag}` : `+ ${tag}`}</span>
                      {active && !(digestCfgQ.data?.preferred_tag_presets || []).includes(tag) && (
                        <X className="h-3 w-3 opacity-75" />
                      )}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="border-t border-[var(--border-subtle)] pt-3 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-[var(--text-secondary)]">
                  不关注 / 屏蔽标签（自动过滤，不进总结）
                </span>
                <div className="flex items-center gap-1.5">
                  <Input
                    value={customExclInput}
                    onChange={e => setCustomExclInput(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        addCustomTag(customExclInput, excludedTags, setExcludedTags, () => setCustomExclInput(''));
                      }
                    }}
                    placeholder="自定义屏蔽标签..."
                    className="!min-h-[30px] !py-1 !text-xs w-36"
                  />
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => addCustomTag(customExclInput, excludedTags, setExcludedTags, () => setCustomExclInput(''))}
                  >
                    <Plus className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {Array.from(new Set([...(digestCfgQ.data?.excluded_tag_presets || []), ...excludedTags])).map(tag => {
                  const active = excludedTags.includes(tag);
                  return (
                    <button
                      key={`excl-${tag}`}
                      type="button"
                      onClick={() => toggleTag(excludedTags, setExcludedTags, tag)}
                      className={
                        active
                          ? 'inline-flex items-center gap-1 rounded-full border border-[var(--err-fg)]/60 bg-[var(--err-bg)] px-2.5 py-1 text-xs font-medium text-[var(--err-fg)] transition-colors'
                          : 'inline-flex items-center gap-1 rounded-full border border-[var(--border-strong)] px-2.5 py-1 text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors'
                      }
                    >
                      <span>{active ? `✕ ${tag}` : tag}</span>
                      {active && !(digestCfgQ.data?.excluded_tag_presets || []).includes(tag) && (
                        <X className="h-3 w-3 opacity-75" />
                      )}
                    </button>
                  );
                })}
              </div>
            </div>

            <Field label="补充偏好说明（可选）">
              <Input
                value={digestFocus}
                onChange={e => setDigestFocus(e.target.value)}
                placeholder="例如：多留心开发者工具、少报宏观数据..."
              />
            </Field>
          </div>

          {digestPreview && (
            <div className="data-guardrail rounded-xl border border-[var(--border-subtle)] p-3.5 text-xs leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap">
              {digestPreview}
            </div>
          )}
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
