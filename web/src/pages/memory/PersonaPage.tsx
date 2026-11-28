import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import * as Tabs from '@radix-ui/react-tabs';
import { Bot, Check, Edit3, FlaskConical, GitCompare, Play, Plus, Sparkles, X } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input, NativeSelect, Textarea } from '@/components/ui/FormControls';
import { ConfirmAlertDialog, Dialog } from '@/components/ui/Overlays';
import { STATUS_LABELS } from '@/lib/utils';

interface PersonaVersion {
  id: number;
  version_tag: string;
  bot_name: string;
  aliases: string[];
  system_prompt: string;
  banned_phrases: string[];
  is_active: boolean;
  created_at: string;
}

interface EvolutionSuggestion {
  id: number;
  suggestion_type: string;
  status: string;
  title: string;
  content_json: Record<string, string>;
  reason: string;
}

interface ExpressionRow {
  id: number;
  situation: string;
  style_reply: string;
  tone_tag: string;
  scene: string;
}

interface ReplayResultItem {
  sender: string;
  text: string;
  decision: { action: string; score: number; reason: string };
}

interface AbReplayResponse {
  group_id: number | null;
  count: number;
  variant_a: { persona: string; threshold: number; reply_count: number };
  variant_b: { persona: string; threshold: number; reply_count: number };
  summary: { diff_count: number };
  items: Array<{
    sender: string;
    text: string;
    changed: boolean;
    variant_a: { action: string; score: number; reply?: string | null };
    variant_b: { action: string; score: number; reply?: string | null };
  }>;
}

interface BenchmarkResponse {
  total_samples: number;
  accuracy_pct: number;
  false_positives: number;
  false_negatives: number;
  voice_mismatches: number;
}

export function PersonaPage() {
  const qc = useQueryClient();

  // Production Draft / Edit State
  const [draftModalOpen, setDraftModalOpen] = useState(false);
  const [editingDraft, setEditingDraft] = useState<PersonaVersion | null>(null);
  const [tag, setTag] = useState('');
  const [botName, setBotName] = useState('小呆呆');
  const [aliases, setAliases] = useState('呆呆, 小呆');
  const [prompt, setPrompt] = useState('');
  const [banned, setBanned] = useState('');
  const [activateTarget, setActivateTarget] = useState<PersonaVersion | null>(null);
  const [diffTarget, setDiffTarget] = useState<PersonaVersion | null>(null);

  // Sandbox State (strictly isolated)
  const [simInput, setSimInput] = useState('10001|今晚去吃啥？\n10002|@小呆呆 帮我挑一个\n10003|刚才那个番也太神了');
  const [simThr, setSimThr] = useState('0.78');
  const [simResults, setSimResults] = useState<ReplayResultItem[]>([]);

  const [abGroup, setAbGroup] = useState('');
  const [abThrA, setAbThrA] = useState('0.78');
  const [abThrB, setAbThrB] = useState('0.70');
  const [abRunLlm, setAbRunLlm] = useState(false);
  const [abResult, setAbResult] = useState<AbReplayResponse | null>(null);

  const [benchResult, setBenchResult] = useState<BenchmarkResponse | null>(null);
  const [expSituation, setExpSituation] = useState('');
  const [expReply, setExpReply] = useState('');

  const versionsQ = useQuery({
    queryKey: ['persona-versions'],
    queryFn: () => apiFetch<PersonaVersion[]>('/api/persona/versions'),
  });
  const suggestionsQ = useQuery({
    queryKey: ['persona-suggestions'],
    queryFn: () => apiFetch<EvolutionSuggestion[]>('/api/persona/suggestions'),
  });
  const expressionsQ = useQuery({
    queryKey: ['persona-expressions'],
    queryFn: () => apiFetch<ExpressionRow[]>('/api/persona/expressions'),
  });
  const abGroupsQ = useQuery({
    queryKey: ['sandbox-groups'],
    queryFn: () => apiFetch<Array<{ group_id: number; message_count: number }>>('/api/persona/sandbox/groups'),
  });

  const openNewDraft = () => {
    setEditingDraft(null);
    setTag(`v2.1-draft-${new Date().toISOString().slice(5, 10)}`);
    setBotName('小呆呆');
    setAliases('呆呆, 小呆');
    setPrompt(versionsQ.data?.find(v => v.is_active)?.system_prompt || '');
    setBanned((versionsQ.data?.find(v => v.is_active)?.banned_phrases || []).join(', '));
    setDraftModalOpen(true);
  };

  const openEditDraft = (p: PersonaVersion) => {
    setEditingDraft(p);
    setTag(p.version_tag);
    setBotName(p.bot_name);
    setAliases((p.aliases || []).join(', '));
    setPrompt(p.system_prompt);
    setBanned((p.banned_phrases || []).join(', '));
    setDraftModalOpen(true);
  };

  const saveDraftM = useMutation({
    mutationFn: () => {
      const body = {
        version_tag: tag.trim(),
        bot_name: botName.trim(),
        aliases: aliases.split(/[,，]/).map(x => x.trim()).filter(Boolean),
        system_prompt: prompt.trim(),
        banned_phrases: banned.split(/[,，]/).map(x => x.trim()).filter(Boolean),
      };
      if (editingDraft) {
        return apiFetch(`/api/persona/versions/${editingDraft.id}`, {
          method: 'PATCH',
          body: JSON.stringify(body),
        });
      }
      return apiFetch('/api/persona/versions', {
        method: 'POST',
        body: JSON.stringify({ ...body, activate: false }),
      });
    },
    onSuccess: () => {
      toast.success(editingDraft ? '草稿版本已更新' : '已创建未激活草稿（不影响当前线上）');
      setDraftModalOpen(false);
      qc.invalidateQueries({ queryKey: ['persona-versions'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '保存草稿失败'),
  });

  const activateM = useMutation({
    mutationFn: (id: number) => apiFetch(`/api/persona/versions/${id}/activate`, { method: 'POST' }),
    onSuccess: () => {
      toast.success('已切换生效线上人设');
      setActivateTarget(null);
      qc.invalidateQueries({ queryKey: ['persona-versions'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '切换失败'),
  });

  const replayM = useMutation({
    mutationFn: () => {
      const messages = simInput
        .split('\n')
        .map(l => l.trim())
        .filter(Boolean)
        .map(l => {
          const [qq, ...rest] = l.split('|');
          return { sender_qq: parseInt(qq, 10) || 10001, text: rest.join('|') };
        });
      return apiFetch<{ results: ReplayResultItem[] }>('/api/persona/sandbox/replay', {
        method: 'POST',
        body: JSON.stringify({
          messages,
          override_soft_entry_threshold: parseFloat(simThr) || 0.78,
        }),
      });
    },
    onSuccess: r => setSimResults(r.results || []),
    onError: err => toast.error(err instanceof Error ? err.message : '回放失败'),
  });

  const abM = useMutation({
    mutationFn: () =>
      apiFetch<AbReplayResponse>('/api/persona/sandbox/ab-replay', {
        method: 'POST',
        body: JSON.stringify({
          group_id: abGroup ? parseInt(abGroup, 10) : null,
          limit: 12,
          threshold_a: parseFloat(abThrA) || 0.78,
          threshold_b: parseFloat(abThrB) || 0.7,
          run_llm: abRunLlm,
        }),
      }),
    onSuccess: r => setAbResult(r),
    onError: err => toast.error(err instanceof Error ? err.message : 'A/B 回放失败'),
  });

  const benchM = useMutation({
    mutationFn: () =>
      apiFetch<BenchmarkResponse>('/api/persona/sandbox/benchmark', {
        method: 'POST',
        body: JSON.stringify({
          override_soft_entry_threshold: parseFloat(simThr) || 0.78,
          samples: [
            { text: '@小呆呆 在吗', expected_reply: true, mentioned_qqs: [888888] },
            { text: '你昨天发的那张截图绝了', expected_reply: false },
            { text: '小呆呆你觉得呢', expected_reply: true },
          ],
        }),
      }),
    onSuccess: r => setBenchResult(r),
  });

  const addExprM = useMutation({
    mutationFn: () =>
      apiFetch('/api/persona/expressions', {
        method: 'POST',
        body: JSON.stringify({ situation: expSituation.trim(), style_reply: expReply.trim(), tone_tag: 'micro_tease' }),
      }),
    onSuccess: () => {
      toast.success('已加入动态表达池');
      setExpSituation('');
      setExpReply('');
      qc.invalidateQueries({ queryKey: ['persona-expressions'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '添加失败'),
  });

  const reviewSugM = useMutation({
    mutationFn: ({ id, action }: { id: number; action: 'approve' | 'reject' }) =>
      apiFetch(`/api/persona/suggestions/${id}/review`, { method: 'POST', body: JSON.stringify({ action }) }),
    onSuccess: () => {
      toast.success('已处理演进建议');
      qc.invalidateQueries({ queryKey: ['persona-suggestions'] });
      qc.invalidateQueries({ queryKey: ['persona-versions'] });
    },
  });

  const activePersona = versionsQ.data?.find(v => v.is_active);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
          人设版本与沙盒实验室
        </h1>
        <p className="text-xs text-[var(--text-muted)]">
          将「线上生效人设与草稿管理」同「沙盒实验室」彻底隔离；新建草稿默认不上线，经 Diff 核对与二次确认后再激活
        </p>
      </div>

      <Tabs.Root defaultValue="prod" className="space-y-4">
        <Tabs.List className="glass-panel inline-flex rounded-xl p-1 gap-1">
          <Tabs.Trigger
            value="prod"
            className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] data-[state=active]:bg-[var(--accent)] data-[state=active]:text-white cursor-pointer"
          >
            <Bot className="h-3.5 w-3.5" />
            线上人设与草稿
          </Tabs.Trigger>
          <Tabs.Trigger
            value="sandbox"
            className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] data-[state=active]:bg-[var(--accent)] data-[state=active]:text-white cursor-pointer"
          >
            <FlaskConical className="h-3.5 w-3.5" />
            沙盒实验室（仅试验 · 不影响线上）
          </Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content value="prod" className="space-y-4">
          <SectionCard
            title="人设版本列表"
            actions={
              <Button size="sm" onClick={openNewDraft}>
                <Plus className="h-3.5 w-3.5" />
                新建草稿版本
              </Button>
            }
            guardrail
            isLoading={versionsQ.isLoading}
            isError={versionsQ.isError}
            error={versionsQ.error}
            onRetry={() => versionsQ.refetch()}
          >
            <div className="space-y-3">
              {(versionsQ.data || []).map(p => (
                <div key={p.id} className="rounded-xl border border-[var(--border-subtle)] p-4 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono font-bold text-sm text-[var(--text-primary)]">{p.version_tag}</span>
                      <span className="text-sm font-medium text-[var(--text-secondary)]">· {p.bot_name}</span>
                      {p.is_active ? <Badge variant="ok">线上生效中</Badge> : <Badge variant="neutral">未激活草稿</Badge>}
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {!p.is_active && (
                        <>
                          <Button size="sm" variant="outline" onClick={() => openEditDraft(p)}>
                            <Edit3 className="h-3.5 w-3.5" />
                            编辑草稿
                          </Button>
                          {activePersona && (
                            <Button size="sm" variant="secondary" onClick={() => setDiffTarget(p)}>
                              <GitCompare className="h-3.5 w-3.5" />
                              对比线上
                            </Button>
                          )}
                          <Button size="sm" onClick={() => setActivateTarget(p)}>
                            激活上线
                          </Button>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {(p.aliases || []).map(a => <Badge key={a} variant="info">小名：{a}</Badge>)}
                  </div>
                  <p className="text-xs leading-relaxed text-[var(--text-secondary)] whitespace-pre-wrap">
                    {p.system_prompt}
                  </p>
                </div>
              ))}
            </div>
          </SectionCard>
        </Tabs.Content>

        <Tabs.Content value="sandbox" className="space-y-4">
          <div className="rounded-xl border border-[var(--warn-border)] bg-[var(--warn-bg)] px-4 py-2.5 text-xs font-medium text-[var(--warn-fg)]">
            🧪 当前处于「沙盒实验室」：门卫回放、A/B 阈值对比与基准评测均在内存隔离环境运行，不会向真实 QQ 群发送任何消息。
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* Offline Gatekeeper Replay */}
            <SectionCard title="门卫规则回放与基准测试" guardrail>
              <div className="space-y-3">
                <Field label="模拟对话行（格式：QQ|消息正文）">
                  <Textarea rows={4} value={simInput} onChange={e => setSimInput(e.target.value)} className="font-mono text-xs" />
                </Field>
                <div className="flex flex-wrap items-end gap-2">
                  <div className="w-32">
                    <Field label="试验软切入阈值">
                      <Input type="number" step="0.01" value={simThr} onChange={e => setSimThr(e.target.value)} />
                    </Field>
                  </div>
                  <Button size="sm" loading={replayM.isPending} onClick={() => replayM.mutate()}>
                    <Play className="h-3.5 w-3.5" />
                    跑回放
                  </Button>
                  <Button size="sm" variant="secondary" loading={benchM.isPending} onClick={() => benchM.mutate()}>
                    跑基准评测
                  </Button>
                </div>

                {benchResult && (
                  <div className="rounded-lg border border-[var(--border-subtle)] p-2.5 text-xs font-mono">
                    准确率 {benchResult.accuracy_pct}% · 误接 {benchResult.false_positives} · 漏接 {benchResult.false_negatives}
                  </div>
                )}

                {simResults.length > 0 && (
                  <div className="space-y-2 pt-1">
                    {simResults.map((r, i) => (
                      <div key={i} className="rounded-lg border border-[var(--border-subtle)] p-2.5 text-xs">
                        <div className="flex justify-between gap-2">
                          <strong>{r.sender}: {r.text}</strong>
                          <Badge variant={r.decision.action === 'silent' ? 'warn' : 'ok'}>
                            {STATUS_LABELS[r.decision.action] || r.decision.action} ({r.decision.score})
                          </Badge>
                        </div>
                        <div className="mt-1 text-[11px] text-[var(--text-muted)]">{r.decision.reason}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </SectionCard>

            {/* Real Group A/B Replay */}
            <SectionCard title="真实群聊切片 A/B 对比" guardrail>
              <div className="space-y-3">
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                  <Field label="群切片">
                    <NativeSelect value={abGroup} onChange={e => setAbGroup(e.target.value)}>
                      <option value="">最近活跃群</option>
                      {(abGroupsQ.data || []).map(g => (
                        <option key={g.group_id} value={String(g.group_id)}>
                          群 {g.group_id} ({g.message_count}条)
                        </option>
                      ))}
                    </NativeSelect>
                  </Field>
                  <Field label="阈值 A">
                    <Input type="number" step="0.01" value={abThrA} onChange={e => setAbThrA(e.target.value)} />
                  </Field>
                  <Field label="阈值 B">
                    <Input type="number" step="0.01" value={abThrB} onChange={e => setAbThrB(e.target.value)} />
                  </Field>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <label className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)] cursor-pointer">
                    <input type="checkbox" checked={abRunLlm} onChange={e => setAbRunLlm(e.target.checked)} />
                    同步试生成回复（最多 5 条）
                  </label>
                  <Button size="sm" loading={abM.isPending} onClick={() => abM.mutate()}>
                    运行 A/B 对比
                  </Button>
                </div>
                {abResult && (
                  <div className="space-y-2 text-xs">
                    <div className="text-[var(--text-muted)]">
                      样本 {abResult.count} 条 · A 放行 {abResult.variant_a.reply_count} / B 放行 {abResult.variant_b.reply_count} · 差异 {abResult.summary.diff_count}
                    </div>
                    <div className="max-h-60 space-y-2 overflow-y-auto">
                      {abResult.items.map((it, idx) => (
                        <div key={idx} className="rounded-lg border border-[var(--border-subtle)] p-2.5 space-y-1">
                          <div className="font-medium">{it.sender}: {it.text}</div>
                          <div className="grid grid-cols-2 gap-2">
                            <Badge variant={it.variant_a.action === 'silent' ? 'warn' : 'ok'}>
                              A:{it.variant_a.action} ({it.variant_a.score})
                            </Badge>
                            <Badge variant={it.variant_b.action === 'silent' ? 'warn' : 'ok'}>
                              B:{it.variant_b.action} ({it.variant_b.score})
                            </Badge>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </SectionCard>
          </div>

          {/* Expression Bank & Evolution Suggestions */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <SectionCard
              title="Situation → Style 动态表达池"
              guardrail
              isLoading={expressionsQ.isLoading}
              isError={expressionsQ.isError}
              onRetry={() => expressionsQ.refetch()}
            >
              <div className="space-y-3">
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <Input value={expSituation} onChange={e => setExpSituation(e.target.value)} placeholder="语境（如：群友半夜喊饿）" />
                  <div className="flex gap-2">
                    <Input value={expReply} onChange={e => setExpReply(e.target.value)} placeholder="示例口吻回复" />
                    <Button size="sm" loading={addExprM.isPending} onClick={() => addExprM.mutate()}>添加</Button>
                  </div>
                </div>
                <div className="max-h-56 space-y-2 overflow-y-auto text-xs">
                  {(expressionsQ.data || []).slice(0, 12).map(ex => (
                    <div key={ex.id} className="rounded-lg border border-[var(--border-subtle)] p-2.5">
                      <div className="text-[var(--text-muted)]">语境：{ex.situation}</div>
                      <div className="mt-0.5 font-medium text-[var(--text-primary)]">{ex.style_reply}</div>
                    </div>
                  ))}
                </div>
              </div>
            </SectionCard>

            <SectionCard
              title="自我演进待审建议队列"
              guardrail
              isLoading={suggestionsQ.isLoading}
              isError={suggestionsQ.isError}
              onRetry={() => suggestionsQ.refetch()}
            >
              {!suggestionsQ.data?.length ? (
                <EmptyState icon={<Sparkles className="h-6 w-6" />} title="暂无待审演进建议" />
              ) : (
                <div className="max-h-72 space-y-2.5 overflow-y-auto text-xs">
                  {suggestionsQ.data.map(s => (
                    <div key={s.id} className="rounded-lg border border-[var(--border-subtle)] p-3 space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <Badge variant="accent">{s.suggestion_type}</Badge>
                          <Badge variant={s.status === 'pending' ? 'warn' : 'ok'}>{STATUS_LABELS[s.status] || s.status}</Badge>
                        </div>
                        {(s.status === 'pending' || s.status === 'active') && (
                          <div className="flex gap-1">
                            {s.status === 'pending' && (
                              <Button size="sm" variant="secondary" onClick={() => reviewSugM.mutate({ id: s.id, action: 'approve' })}>
                                <Check className="h-3.5 w-3.5" />
                              </Button>
                            )}
                            <Button size="sm" variant="outline" onClick={() => reviewSugM.mutate({ id: s.id, action: 'reject' })}>
                              <X className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        )}
                      </div>
                      <div className="font-semibold">{s.title}</div>
                      {s.reason && <div className="text-[var(--text-muted)]">{s.reason}</div>}
                    </div>
                  ))}
                </div>
              )}
            </SectionCard>
          </div>
        </Tabs.Content>
      </Tabs.Root>

      {/* Draft Create/Edit Modal */}
      <Dialog
        open={draftModalOpen}
        onOpenChange={setDraftModalOpen}
        title={editingDraft ? `编辑草稿：${editingDraft.version_tag}` : '创建新人设草稿'}
        description="草稿默认不激活上线，请确认无误后再点击「激活上线」"
      >
        <div className="space-y-3.5">
          <div className="grid grid-cols-2 gap-3">
            <Field label="版本标识 (version_tag)">
              <Input value={tag} onChange={e => setTag(e.target.value)} />
            </Field>
            <Field label="角色称呼 (bot_name)">
              <Input value={botName} onChange={e => setBotName(e.target.value)} />
            </Field>
          </div>
          <Field label="唤醒小名 / 别名（逗号分隔）">
            <Input value={aliases} onChange={e => setAliases(e.target.value)} />
          </Field>
          <Field label="System Prompt">
            <Textarea rows={6} value={prompt} onChange={e => setPrompt(e.target.value)} />
          </Field>
          <Field label="禁用词（逗号分隔）">
            <Input value={banned} onChange={e => setBanned(e.target.value)} />
          </Field>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setDraftModalOpen(false)}>取消</Button>
            <Button loading={saveDraftM.isPending} onClick={() => saveDraftM.mutate()}>
              保存草稿
            </Button>
          </div>
        </div>
      </Dialog>

      {/* Side-by-Side Diff Viewer */}
      <Dialog
        open={Boolean(diffTarget && activePersona)}
        onOpenChange={v => { if (!v) setDiffTarget(null); }}
        title={`版本对比：当前线上 (${activePersona?.version_tag}) vs 草稿 (${diffTarget?.version_tag})`}
        maxWidth="max-w-3xl"
      >
        {diffTarget && activePersona && (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 text-xs">
            <div className="data-guardrail rounded-xl border border-[var(--border-subtle)] p-3 space-y-1.5">
              <Badge variant="ok">当前线上：{activePersona.version_tag}</Badge>
              <div className="font-semibold">{activePersona.bot_name}（{(activePersona.aliases || []).join(', ')}）</div>
              <pre className="whitespace-pre-wrap text-[var(--text-secondary)] font-sans">{activePersona.system_prompt}</pre>
            </div>
            <div className="data-guardrail rounded-xl border border-[var(--accent)] p-3 space-y-1.5">
              <Badge variant="accent">草稿版本：{diffTarget.version_tag}</Badge>
              <div className="font-semibold">{diffTarget.bot_name}（{(diffTarget.aliases || []).join(', ')}）</div>
              <pre className="whitespace-pre-wrap text-[var(--text-secondary)] font-sans">{diffTarget.system_prompt}</pre>
            </div>
          </div>
        )}
      </Dialog>

      <ConfirmAlertDialog
        open={Boolean(activateTarget)}
        onOpenChange={v => { if (!v) setActivateTarget(null); }}
        title="确认将此人设版本激活上线？"
        danger={false}
        description={`激活「${activateTarget?.version_tag || ''} (${activateTarget?.bot_name || ''})」后，所有群聊与私聊回复将立即切换为新提示词。`}
        confirmLabel="确认激活上线"
        isPending={activateM.isPending}
        onConfirm={() => { if (activateTarget) activateM.mutate(activateTarget.id); }}
      />
    </div>
  );
}
