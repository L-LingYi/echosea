import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import * as SwitchPrimitive from '@radix-ui/react-switch';
import { CheckCircle2, Clock, GitCompare, RefreshCw, ShieldAlert } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch, ApiError } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/FormControls';
import { ConfirmAlertDialog, Dialog } from '@/components/ui/Overlays';
import { STATUS_LABELS, cn, formatLocalTime } from '@/lib/utils';

interface ConfirmationCtx {
  job_uid?: string;
  target_ref: string;
  from_commit?: string;
  to_commit: string;
  requires_confirmation: boolean;
  protected_files: string[];
  reasons: string[];
  safe_notes?: string[];
  diff: string;
  diff_sha256: string;
}

interface UpdateJob {
  job_uid: string;
  triggered_by: string;
  mode: string;
  target_ref: string;
  from_version: string;
  from_commit: string;
  to_commit: string;
  status: string;
  rolled_back: boolean;
  log_summary: string;
  confirmation: ConfirmationCtx | null;
  created_at: string;
  finished_at: string | null;
}

interface UpdateStatusResponse {
  mode: string;
  current_version: string;
  current_commit: string;
  github_repo: string;
  git_branch: string;
  updater_configured: boolean;
  totp_enabled: boolean;
  auto_update: {
    auto_update_enabled: boolean;
    auto_update_hour: number;
    auto_update_minute: number;
    last_auto_update_message?: string;
  };
  jobs: UpdateJob[];
}

interface CheckResult {
  update_available: boolean;
  latest_version: string;
  target_ref?: string;
  release_notes?: string;
  message?: string;
  error?: string;
  updater_configured?: boolean;
}

const ACTIVE_STORAGE_KEY = 'echosea_active_update_job_v2';

export function UpdatesPage() {
  const qc = useQueryClient();
  const [checkInfo, setCheckInfo] = useState<CheckResult | null>(null);
  const [inspection, setInspection] = useState<ConfirmationCtx | null>(null);
  const [tier1ConfirmOpen, setTier1ConfirmOpen] = useState(false);
  const [diffModalCtx, setDiffModalCtx] = useState<ConfirmationCtx | null>(null);
  const [confirmSecret, setConfirmSecret] = useState('');
  const [confirmErr, setConfirmErr] = useState<string | null>(null);
  const [pollingJobUid, setPollingJobUid] = useState<string | null>(() => {
    try {
      return sessionStorage.getItem(ACTIVE_STORAGE_KEY);
    } catch {
      return null;
    }
  });
  const [offlinePolling, setOfflinePolling] = useState(false);

  const statusQ = useQuery({
    queryKey: ['update-status'],
    queryFn: async () => {
      const res = await apiFetch<UpdateStatusResponse>('/api/system/update/status');
      setOfflinePolling(false);
      return res;
    },
    refetchInterval: pollingJobUid ? 3000 : false,
    retry: (_failCount, err) => {
      if (pollingJobUid && !(err instanceof ApiError && err.status === 401)) {
        setOfflinePolling(true);
        return true;
      }
      return false;
    },
  });

  const [autoEnabled, setAutoEnabled] = useState(false);
  const [autoHour, setAutoHour] = useState('4');
  useEffect(() => {
    const ac = statusQ.data?.auto_update;
    if (ac) {
      setAutoEnabled(Boolean(ac.auto_update_enabled));
      setAutoHour(String(ac.auto_update_hour ?? 4));
    }
  }, [statusQ.data]);

  // Rebuild polling state from server jobs + detect completion
  useEffect(() => {
    const jobs = statusQ.data?.jobs || [];
    const running = jobs.find(j => j.status === 'running' || j.status === 'pending');
    if (running) {
      if (pollingJobUid !== running.job_uid) {
        setPollingJobUid(running.job_uid);
        try { sessionStorage.setItem(ACTIVE_STORAGE_KEY, running.job_uid); } catch {}
      }
      return;
    }
    if (pollingJobUid) {
      const finished = jobs.find(j => j.job_uid === pollingJobUid);
      if (finished) {
        setPollingJobUid(null);
        setOfflinePolling(false);
        try { sessionStorage.removeItem(ACTIVE_STORAGE_KEY); } catch {}
        if (finished.status === 'succeeded') {
          toast.success(`更新任务 ${finished.job_uid} 已成功切换，正在刷新新版本...`);
          setTimeout(() => window.location.reload(), 1500);
        } else {
          toast.error(`更新结束：${STATUS_LABELS[finished.status] || finished.status}（${finished.log_summary}）`, {
            duration: 8000,
          });
        }
      }
    }
  }, [statusQ.data, pollingJobUid]);

  const checkM = useMutation({
    mutationFn: async () => {
      const res = await apiFetch<CheckResult>('/api/system/update/check');
      setCheckInfo(res);
      setInspection(null);
      if (res.update_available && res.updater_configured && res.target_ref && !res.error) {
        const insp = await apiFetch<ConfirmationCtx>('/api/system/update/inspect', {
          method: 'POST',
          body: JSON.stringify({ target_ref: res.target_ref }),
        });
        setInspection({ ...insp, target_ref: res.target_ref });
      }
      return res;
    },
    onError: err => toast.error(err instanceof Error ? err.message : '检查更新失败'),
  });

  const triggerTier1M = useMutation({
    mutationFn: (target_ref: string) =>
      apiFetch<UpdateJob>('/api/system/update/trigger', {
        method: 'POST',
        body: JSON.stringify({ target_ref }),
      }),
    onSuccess: job => {
      setTier1ConfirmOpen(false);
      setCheckInfo(null);
      setInspection(null);
      setPollingJobUid(job.job_uid);
      try { sessionStorage.setItem(ACTIVE_STORAGE_KEY, job.job_uid); } catch {}
      toast.success(`更新任务 ${job.job_uid} 已提交宿主机执行`);
      qc.invalidateQueries({ queryKey: ['update-status'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '触发更新失败'),
  });

  const triggerTier2M = useMutation({
    mutationFn: async () => {
      if (!diffModalCtx) throw new Error('缺少变更上下文');
      const tok = await apiFetch<{ confirm_token: string }>('/api/system/update/confirm-token', {
        method: 'POST',
        body: JSON.stringify({
          target_ref: diffModalCtx.target_ref,
          to_commit: diffModalCtx.to_commit,
          diff_sha256: diffModalCtx.diff_sha256,
          ...(statusQ.data?.totp_enabled
            ? { totp_code: confirmSecret.trim() }
            : { password: confirmSecret }),
        }),
      });
      return apiFetch<UpdateJob>('/api/system/update/trigger', {
        method: 'POST',
        body: JSON.stringify({
          target_ref: diffModalCtx.target_ref,
          confirm_token: tok.confirm_token,
        }),
      });
    },
    onSuccess: job => {
      setDiffModalCtx(null);
      setConfirmSecret('');
      setConfirmErr(null);
      setCheckInfo(null);
      setInspection(null);
      setPollingJobUid(job.job_uid);
      try { sessionStorage.setItem(ACTIVE_STORAGE_KEY, job.job_uid); } catch {}
      toast.success(`二次验证通过，任务 ${job.job_uid} 已提交后台重启`);
      qc.invalidateQueries({ queryKey: ['update-status'] });
    },
    onError: err => setConfirmErr(err instanceof Error ? err.message : '验证失败'),
  });

  const autoSaveM = useMutation({
    mutationFn: () =>
      apiFetch('/api/system/update/auto-config', {
        method: 'PUT',
        body: JSON.stringify({
          auto_update_enabled: autoEnabled,
          auto_update_hour: parseInt(autoHour, 10) || 4,
          auto_update_minute: 0,
        }),
      }),
    onSuccess: () => {
      toast.success('无人值守自动更新策略已保存');
      qc.invalidateQueries({ queryKey: ['update-status'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '保存失败'),
  });

  const s = statusQ.data;
  const latestJob = s?.jobs?.[0];

  // State machine current phase index
  const machineStep = pollingJobUid
    ? 3
    : diffModalCtx || inspection?.requires_confirmation
      ? 2
      : checkInfo?.update_available
        ? 1
        : latestJob?.status === 'succeeded'
          ? 4
          : 0;

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
          在线更新与版本状态机
        </h1>
        <p className="text-xs text-[var(--text-muted)]">
          特权分离宿主机更新代理 · 刷新页面自动从服务端重建进度，容器重启断网期间自动续轮询
        </p>
      </div>

      {/* State Machine Stepper */}
      <SectionCard
        title="当前版本与更新流水线"
        isLoading={statusQ.isLoading}
        isError={statusQ.isError && !pollingJobUid}
        error={statusQ.error}
        onRetry={() => statusQ.refetch()}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="outline" loading={checkM.isPending} onClick={() => checkM.mutate()}>
              <RefreshCw className="h-3.5 w-3.5" />
              检查可用更新
            </Button>
            {checkInfo?.update_available && inspection && (
              <Button
                size="sm"
                onClick={() => {
                  if (inspection.requires_confirmation) {
                    setConfirmErr(null);
                    setDiffModalCtx(inspection);
                  } else {
                    setTier1ConfirmOpen(true);
                  }
                }}
              >
                {inspection.requires_confirmation ? '审查 Diff 并安装' : '立即安装更新'}
              </Button>
            )}
          </div>
        }
      >
        {s && (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <Badge variant="info">当前版本 v{s.current_version}</Badge>
              <Badge variant="neutral">Commit {s.current_commit.slice(0, 10)}</Badge>
              <Badge variant="accent">
                {s.mode === 'github_public' ? `GitHub (${s.github_repo})` : '受控本地源'}
              </Badge>
              <Badge variant={s.updater_configured ? 'ok' : 'warn'}>
                {s.updater_configured ? '宿主机更新代理就绪' : '未配置宿主机更新代理'}
              </Badge>
            </div>

            {/* 5-Stage Visual State Machine */}
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-5 text-xs">
              {[
                '1. 检查更新',
                '2. 变更分级预检',
                '3. 二次验证确认',
                '4. 宿主机构建重启',
                '5. 完成 / 回滚结果',
              ].map((lbl, idx) => (
                <div
                  key={lbl}
                  className={cn(
                    'rounded-lg border px-2.5 py-2 text-center font-medium transition-colors',
                    idx === machineStep
                      ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                      : idx < machineStep
                        ? 'border-[var(--ok-border)] bg-[var(--ok-bg)] text-[var(--ok-fg)]'
                        : 'border-[var(--border-subtle)] text-[var(--text-muted)]',
                  )}
                >
                  {lbl}
                </div>
              ))}
            </div>

            {pollingJobUid && (
              <div className="rounded-xl border border-[var(--info-border)] bg-[var(--info-bg)] px-3.5 py-2.5 text-xs text-[var(--info-fg)]">
                ⏳ 更新任务 <code className="font-semibold">{pollingJobUid}</code>{' '}
                {offlinePolling
                  ? '正在重启切换 Core 容器（当前短暂断连属正常现象，正在自动续轮询）...'
                  : '正在宿主机后台执行，关闭或刷新页面均不会中断更新...'}
              </div>
            )}

            {checkInfo && (
              <div className="data-guardrail rounded-xl border border-[var(--border-subtle)] p-3 text-xs space-y-2">
                <div className="font-semibold text-[var(--text-primary)]">
                  {checkInfo.error
                    ? `检查失败：${checkInfo.error}`
                    : checkInfo.update_available
                      ? `发现可用新版本：${checkInfo.latest_version}`
                      : checkInfo.message || '当前已是最新版本'}
                </div>
                {checkInfo.release_notes && (
                  <p className="text-[var(--text-secondary)] whitespace-pre-wrap">{checkInfo.release_notes}</p>
                )}
                {inspection && checkInfo.update_available && (
                  <div className="flex flex-wrap items-center gap-2">
                    {inspection.requires_confirmation ? (
                      <>
                        <Badge variant="warn">第二级：含受保护配置变更，需审查 Diff 并二次验证</Badge>
                        {inspection.protected_files.map(f => (
                          <Badge key={f} variant="accent">{f}</Badge>
                        ))}
                      </>
                    ) : (
                      <Badge variant="ok">第一级：纯业务安全变更，可直接安装</Badge>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </SectionCard>

      {/* Auto Update Policy */}
      <SectionCard title="Tier-3 无人值守自动更新策略" description="仅允许在低峰时段自动安装同一小版本内的第一级安全补丁；第二级或跨版本仅发送告警通知">
        <div className="flex flex-wrap items-end gap-4">
          <label className="flex items-center gap-2.5 text-xs font-medium text-[var(--text-primary)] cursor-pointer pb-2">
            <SwitchPrimitive.Root
              checked={autoEnabled}
              onCheckedChange={setAutoEnabled}
              className="relative h-5 w-9 rounded-full bg-black/15 dark:bg-white/20 data-[state=checked]:bg-[var(--accent)] cursor-pointer"
            >
              <SwitchPrimitive.Thumb className="block h-4 w-4 translate-x-0.5 rounded-full bg-white shadow transition-transform data-[state=checked]:translate-x-4" />
            </SwitchPrimitive.Root>
            <span>开启每日凌晨自动补丁更新</span>
          </label>
          <div className="w-36">
            <Field label="每日检查时段 (小时 0-23)">
              <Input type="number" min={0} max={23} value={autoHour} onChange={e => setAutoHour(e.target.value)} />
            </Field>
          </div>
          <Button size="sm" loading={autoSaveM.isPending} onClick={() => autoSaveM.mutate()}>
            <Clock className="h-3.5 w-3.5" />
            保存自动策略
          </Button>
        </div>
        {s?.auto_update?.last_auto_update_message && (
          <p className="mt-2.5 text-xs text-[var(--text-muted)]">
            最近检查结果：{s.auto_update.last_auto_update_message}
          </p>
        )}
      </SectionCard>

      {/* Jobs History */}
      <SectionCard title="在线更新任务审计记录" guardrail>
        {!s?.jobs?.length ? (
          <EmptyState icon={<CheckCircle2 className="h-6 w-6" />} title="暂无在线更新历史记录" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--border-strong)] font-mono text-[11px] text-[var(--text-muted)]">
                  <th className="py-2 pr-3">任务 ID</th>
                  <th className="py-2 pr-3">目标提交</th>
                  <th className="py-2 pr-3">状态</th>
                  <th className="py-2 pr-3">摘要 / 操作</th>
                  <th className="py-2">时间</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {s.jobs.map(j => {
                  const v = j.status === 'succeeded' ? 'ok' : j.status === 'running' || j.status === 'pending' ? 'info' : j.status === 'confirmation_required' ? 'warn' : 'err';
                  return (
                    <tr key={j.job_uid}>
                      <td className="py-2.5 pr-3 font-mono">{j.job_uid}</td>
                      <td className="py-2.5 pr-3 font-mono text-[11px]">
                        {(j.from_commit || j.from_version || '-').slice(0, 8)} → {(j.to_commit || j.target_ref).slice(0, 8)}
                      </td>
                      <td className="py-2.5 pr-3">
                        <Badge variant={v}>{STATUS_LABELS[j.status] || j.status}</Badge>
                      </td>
                      <td className="py-2.5 pr-3 space-y-1">
                        <div>{j.log_summary}</div>
                        {j.confirmation && (
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => { setConfirmErr(null); setDiffModalCtx(j.confirmation); }}
                          >
                            <GitCompare className="h-3.5 w-3.5" />
                            查看 Diff 并确认
                          </Button>
                        )}
                      </td>
                      <td className="py-2.5 font-mono text-[11px] text-[var(--text-muted)]">
                        {formatLocalTime(j.created_at)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>

      {/* Tier-1 AlertDialog */}
      <ConfirmAlertDialog
        open={tier1ConfirmOpen}
        onOpenChange={setTier1ConfirmOpen}
        title="确认立即安装更新？"
        danger={false}
        description="本次更新属于第一级安全变更，宿主机更新代理将在更新前自动备份 PostgreSQL 并在失败时自动回滚。Core 容器将会短暂重启。"
        confirmLabel="开始更新"
        isPending={triggerTier1M.isPending}
        onConfirm={() => {
          if (inspection?.target_ref) triggerTier1M.mutate(inspection.target_ref);
        }}
      />

      {/* Tier-2 Diff + TOTP Modal (Layer 4 Guardrail >= 92%) */}
      <Dialog
        open={Boolean(diffModalCtx)}
        onOpenChange={v => { if (!v) setDiffModalCtx(null); }}
        title="第二级变更审查与二次确认"
        description={
          diffModalCtx
            ? `目标提交 ${diffModalCtx.to_commit?.slice(0, 12) || ''}：${(diffModalCtx.reasons || []).join('；')}`
            : undefined
        }
        maxWidth="max-w-3xl"
      >
        {diffModalCtx && (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-1.5">
              {(diffModalCtx.protected_files || []).map(f => (
                <Badge key={f} variant="warn">{f}</Badge>
              ))}
            </div>
            <pre className="data-guardrail max-h-72 overflow-auto rounded-xl border border-[var(--border-strong)] p-3 font-mono text-[11.5px] leading-relaxed">
              {(diffModalCtx.diff || '（无详细文本 Diff）').split('\n').map((line, i) => (
                <div
                  key={i}
                  className={
                    line.startsWith('+') && !line.startsWith('+++')
                      ? 'text-[var(--ok-fg)]'
                      : line.startsWith('-') && !line.startsWith('---')
                        ? 'text-[var(--err-fg)]'
                        : line.startsWith('@@') || line.startsWith('diff --git')
                          ? 'text-[var(--info-fg)] font-semibold'
                          : 'text-[var(--text-secondary)]'
                  }
                >
                  {line || ' '}
                </div>
              ))}
            </pre>

            <Field
              label={
                s?.totp_enabled
                  ? '输入 6 位 TOTP 动态验证码（签发一次性确认令牌）'
                  : '当前未启用 TOTP，请输入管理员登录密码确认'
              }
              error={confirmErr || undefined}
            >
              <Input
                type={s?.totp_enabled ? 'text' : 'password'}
                inputMode={s?.totp_enabled ? 'numeric' : undefined}
                value={confirmSecret}
                onChange={e => setConfirmSecret(e.target.value)}
                placeholder={s?.totp_enabled ? '6 位动态码' : '管理员密码'}
              />
            </Field>

            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setDiffModalCtx(null)}>取消</Button>
              <Button variant="danger" loading={triggerTier2M.isPending} onClick={() => triggerTier2M.mutate()}>
                <ShieldAlert className="h-4 w-4" />
                核对无误，签发令牌并执行更新
              </Button>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
