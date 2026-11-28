import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import * as SwitchPrimitive from '@radix-ui/react-switch';
import { Archive, CheckCircle2, CloudUpload, ExternalLink, FileUp, Zap } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input, NativeSelect } from '@/components/ui/FormControls';
import { ConfirmAlertDialog } from '@/components/ui/Overlays';
import { STATUS_LABELS, formatLocalTime } from '@/lib/utils';

interface BackupConfig {
  provider: 'aliyun_openapi' | 'aliyun_webdav' | 'local_only';
  remote_path: string;
  retention_count: number;
  auto_enabled: boolean;
  schedule_interval_hours: number;
  last_auto_backup_at: string | null;
  aliyun_client_id: string;
  aliyun_client_secret_masked: string;
  aliyun_refresh_token_masked: string;
  aliyun_authorized: boolean;
  aliyun_drive_type: string;
  webdav_url: string;
  webdav_username: string;
  webdav_password_masked: string;
}

interface BackupRecord {
  id: number;
  filename: string;
  remote_target: string;
  size_bytes: number;
  status: string;
  error_message: string | null;
  created_at: string;
}

interface RestoreResult {
  ok: boolean;
  dry_run: boolean;
  exported_at?: string;
  counts: Record<string, number>;
  restored?: Record<string, number>;
}

export function BackupsPage() {
  const qc = useQueryClient();
  const cfgQ = useQuery({
    queryKey: ['backup-config'],
    queryFn: () => apiFetch<BackupConfig>('/api/ops/backup-config'),
  });
  const historyQ = useQuery({
    queryKey: ['backup-history'],
    queryFn: () => apiFetch<BackupRecord[]>('/api/ops/backups'),
  });

  const [provider, setProvider] = useState<'aliyun_openapi' | 'aliyun_webdav' | 'local_only'>('aliyun_openapi');
  const [remotePath, setRemotePath] = useState('/EchoSea/backups');
  const [driveType, setDriveType] = useState('backup');
  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  const [refreshToken, setRefreshToken] = useState('');
  const [oauthCode, setOauthCode] = useState('');
  const [webdavUrl, setWebdavUrl] = useState('');
  const [webdavUser, setWebdavUser] = useState('');
  const [webdavPass, setWebdavPass] = useState('');
  const [autoEnabled, setAutoEnabled] = useState(false);
  const [intervalHours, setIntervalHours] = useState('24');
  const [retentionCount, setRetentionCount] = useState('14');

  // 2-step restore wizard state
  const [restoreFile, setRestoreFile] = useState<File | null>(null);
  const [dryRunResult, setDryRunResult] = useState<RestoreResult | null>(null);
  const [restoreConfirmOpen, setRestoreConfirmOpen] = useState(false);

  useEffect(() => {
    const c = cfgQ.data;
    if (!c) return;
    setProvider(c.provider);
    setRemotePath(c.remote_path || '/EchoSea/backups');
    setDriveType(c.aliyun_drive_type || 'backup');
    setClientId(c.aliyun_client_id || '');
    setWebdavUrl(c.webdav_url || '');
    setWebdavUser(c.webdav_username || '');
    setAutoEnabled(Boolean(c.auto_enabled));
    setIntervalHours(String(c.schedule_interval_hours || 24));
    setRetentionCount(String(c.retention_count || 14));
  }, [cfgQ.data]);

  const saveCfgM = useMutation({
    mutationFn: () =>
      apiFetch('/api/ops/backup-config', {
        method: 'PUT',
        body: JSON.stringify({
          provider,
          remote_path: remotePath.trim() || '/EchoSea/backups',
          aliyun_drive_type: driveType,
          aliyun_client_id: clientId.trim(),
          aliyun_client_secret: clientSecret.trim() || undefined,
          aliyun_refresh_token: refreshToken.trim() || undefined,
          webdav_url: webdavUrl.trim(),
          webdav_username: webdavUser.trim(),
          webdav_password: webdavPass.trim() || undefined,
          auto_enabled: autoEnabled,
          schedule_interval_hours: parseInt(intervalHours, 10) || 24,
          retention_count: parseInt(retentionCount, 10) || 14,
        }),
      }),
    onSuccess: () => {
      setClientSecret('');
      setRefreshToken('');
      setWebdavPass('');
      toast.success('异地备份配置已加密保存');
      qc.invalidateQueries({ queryKey: ['backup-config'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '保存失败'),
  });

  const testConnM = useMutation({
    mutationFn: () => apiFetch<{ ok: boolean; message?: string; error?: string }>('/api/ops/backup-config/test', { method: 'POST' }),
    onSuccess: r => {
      if (r.ok) toast.success(r.message || '连接测试通过');
      else toast.error(r.error || '连接失败');
    },
    onError: err => toast.error(err instanceof Error ? err.message : '测试异常'),
  });

  const triggerM = useMutation({
    mutationFn: () => apiFetch<BackupRecord & { ok: boolean }>('/api/ops/backups/trigger', { method: 'POST', body: '{}' }),
    onSuccess: r => {
      if (r.ok) toast.success(`备份成功：${r.filename}`);
      else toast.error(`备份失败：${r.error_message || '请检查配置'}`);
      qc.invalidateQueries({ queryKey: ['backup-history'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '触发失败'),
  });

  const oauthUrlM = useMutation({
    mutationFn: () => apiFetch<{ ok: boolean; authorize_url?: string; error?: string }>('/api/ops/backup-config/oauth-url', { method: 'POST', body: '{}' }),
    onSuccess: r => {
      if (r.ok && r.authorize_url) window.open(r.authorize_url, '_blank', 'noopener');
      else toast.error(r.error || '请先保存 Client ID');
    },
  });

  const exchangeCodeM = useMutation({
    mutationFn: () =>
      apiFetch<{ ok: boolean; error?: string }>('/api/ops/backup-config/exchange-code', {
        method: 'POST',
        body: JSON.stringify({ code: oauthCode.trim() }),
      }),
    onSuccess: r => {
      if (r.ok) {
        setOauthCode('');
        toast.success('阿里云盘授权成功');
        qc.invalidateQueries({ queryKey: ['backup-config'] });
      } else {
        toast.error(r.error || '换取 Token 失败');
      }
    },
  });

  const restoreM = useMutation({
    mutationFn: async (dryRun: boolean) => {
      if (!restoreFile) throw new Error('请先选择快照文件');
      const fd = new FormData();
      fd.append('file', restoreFile);
      return apiFetch<RestoreResult>(`/api/ops/backups/restore?dry_run=${dryRun ? 'true' : 'false'}`, {
        method: 'POST',
        body: fd,
      });
    },
    onSuccess: (res, dryRun) => {
      if (dryRun) {
        setDryRunResult(res);
        toast.success('Dry-Run 预检通过，可点击第二步「确认执行恢复」');
      } else {
        setRestoreConfirmOpen(false);
        setDryRunResult(null);
        setRestoreFile(null);
        toast.success(`快照恢复完成：合入熟人卡 ${res.restored?.identities || 0}、情景 ${res.restored?.episodes || 0}`);
      }
    },
    onError: err => toast.error(err instanceof Error ? err.message : '恢复失败'),
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
            异地备份与快照恢复
          </h1>
          <p className="text-xs text-[var(--text-muted)]">
            支持阿里云盘 OpenAPI、WebDAV / AList 与本地压缩快照；恢复流程强制先 Dry-Run 预检后再写入
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" loading={testConnM.isPending} onClick={() => testConnM.mutate()}>
            <Zap className="h-3.5 w-3.5" />
            测试远端连接
          </Button>
          <Button size="sm" loading={triggerM.isPending} onClick={() => triggerM.mutate()}>
            <CloudUpload className="h-3.5 w-3.5" />
            立即打包备份
          </Button>
        </div>
      </div>

      {/* Config */}
      <SectionCard
        title="备份目标与自动策略"
        isLoading={cfgQ.isLoading}
        isError={cfgQ.isError}
        error={cfgQ.error}
        onRetry={() => cfgQ.refetch()}
        actions={
          cfgQ.data && (
            <Badge variant={cfgQ.data.aliyun_authorized || cfgQ.data.provider !== 'aliyun_openapi' ? 'ok' : 'warn'}>
              {cfgQ.data.provider === 'aliyun_openapi'
                ? cfgQ.data.aliyun_authorized
                  ? `已授权 (${cfgQ.data.aliyun_refresh_token_masked})`
                  : '未授权 OpenAPI'
                : cfgQ.data.provider === 'aliyun_webdav'
                  ? 'WebDAV 模式'
                  : '仅本地快照'}
            </Badge>
          )
        }
      >
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Field label="备份模式">
              <NativeSelect value={provider} onChange={e => setProvider(e.target.value as BackupConfig['provider'])}>
                <option value="aliyun_openapi">阿里云盘 OpenAPI</option>
                <option value="aliyun_webdav">阿里云盘 WebDAV / AList</option>
                <option value="local_only">仅本地磁盘快照</option>
              </NativeSelect>
            </Field>
            <Field label="远端目录路径">
              <Input value={remotePath} onChange={e => setRemotePath(e.target.value)} placeholder="/EchoSea/backups" />
            </Field>
            <Field label="自动间隔 (小时)">
              <Input type="number" min={1} max={168} value={intervalHours} onChange={e => setIntervalHours(e.target.value)} />
            </Field>
            <Field label="本地保留份数">
              <Input type="number" min={1} max={90} value={retentionCount} onChange={e => setRetentionCount(e.target.value)} />
            </Field>
          </div>

          {provider === 'aliyun_openapi' && (
            <div className="rounded-xl border border-[var(--border-subtle)] p-3.5 space-y-3">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Field label="盘空间">
                  <NativeSelect value={driveType} onChange={e => setDriveType(e.target.value)}>
                    <option value="backup">备份盘 (backup)</option>
                    <option value="resource">资源库 (resource)</option>
                  </NativeSelect>
                </Field>
                <Field label="Client ID">
                  <Input value={clientId} onChange={e => setClientId(e.target.value)} />
                </Field>
                <Field label="Client Secret (留空保留)">
                  <Input type="password" value={clientSecret} onChange={e => setClientSecret(e.target.value)} />
                </Field>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Field label="Refresh Token (直接填入或留空保留)">
                  <Input type="password" value={refreshToken} onChange={e => setRefreshToken(e.target.value)} />
                </Field>
                <Field label="OAuth 回调 code 换取">
                  <div className="flex gap-2">
                    <Input value={oauthCode} onChange={e => setOauthCode(e.target.value)} placeholder="粘贴回调 code" />
                    <Button size="sm" variant="secondary" onClick={() => oauthUrlM.mutate()}>
                      <ExternalLink className="h-3.5 w-3.5" />
                      授权链接
                    </Button>
                    <Button size="sm" variant="outline" loading={exchangeCodeM.isPending} onClick={() => exchangeCodeM.mutate()}>
                      换取
                    </Button>
                  </div>
                </Field>
              </div>
            </div>
          )}

          {provider === 'aliyun_webdav' && (
            <div className="grid grid-cols-1 gap-3 rounded-xl border border-[var(--border-subtle)] p-3.5 sm:grid-cols-3">
              <Field label="WebDAV 地址">
                <Input value={webdavUrl} onChange={e => setWebdavUrl(e.target.value)} placeholder="http://127.0.0.1:5244/dav" />
              </Field>
              <Field label="用户名">
                <Input value={webdavUser} onChange={e => setWebdavUser(e.target.value)} />
              </Field>
              <Field label="密码 (留空保留)">
                <Input type="password" value={webdavPass} onChange={e => setWebdavPass(e.target.value)} />
              </Field>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="flex items-center gap-2 text-xs font-medium text-[var(--text-primary)] cursor-pointer">
              <SwitchPrimitive.Root
                checked={autoEnabled}
                onCheckedChange={setAutoEnabled}
                className="relative h-5 w-9 rounded-full bg-black/15 dark:bg-white/20 data-[state=checked]:bg-[var(--accent)] cursor-pointer"
              >
                <SwitchPrimitive.Thumb className="block h-4 w-4 translate-x-0.5 rounded-full bg-white shadow transition-transform data-[state=checked]:translate-x-4" />
              </SwitchPrimitive.Root>
              <span>开启后台定时自动备份</span>
              {cfgQ.data?.last_auto_backup_at && (
                <span className="text-[var(--text-muted)] font-normal">
                  · 上次执行 {formatLocalTime(cfgQ.data.last_auto_backup_at)}
                </span>
              )}
            </label>
            <Button loading={saveCfgM.isPending} onClick={() => saveCfgM.mutate()}>
              加密保存备份配置
            </Button>
          </div>
        </div>
      </SectionCard>

      {/* 2-Step Restore Wizard */}
      <SectionCard
        title="两步安全恢复向导"
        description="必须先执行 Step 1 Dry-Run 预检确认快照条目数量，才会解锁 Step 2 合并写入"
        guardrail
      >
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <input
              type="file"
              accept=".gz,.json"
              onChange={e => {
                setRestoreFile(e.target.files?.[0] || null);
                setDryRunResult(null);
              }}
              className="text-xs text-[var(--text-secondary)] file:mr-3 file:rounded-lg file:border-0 file:bg-[var(--accent-soft)] file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-[var(--accent)] cursor-pointer"
            />
            <Button
              size="sm"
              variant="secondary"
              disabled={!restoreFile}
              loading={restoreM.isPending && restoreM.variables === true}
              onClick={() => restoreM.mutate(true)}
            >
              <FileUp className="h-3.5 w-3.5" />
              Step 1: 执行 Dry-Run 预检
            </Button>
            <Button
              size="sm"
              variant="danger"
              disabled={!dryRunResult?.ok}
              onClick={() => setRestoreConfirmOpen(true)}
            >
              Step 2: 确认执行合并恢复
            </Button>
          </div>

          {dryRunResult && (
            <div className="rounded-xl border border-[var(--ok-border)] bg-[var(--ok-bg)] p-3 text-xs text-[var(--ok-fg)]">
              <div className="font-semibold flex items-center gap-1.5">
                <CheckCircle2 className="h-4 w-4" />
                预检通过（导出时间：{dryRunResult.exported_at || '未知'}）
              </div>
              <div className="mt-1.5 flex flex-wrap gap-2 font-mono">
                <span>熟人卡 {dryRunResult.counts?.identities || 0}</span>
                <span>情景 {dryRunResult.counts?.episodes || 0}</span>
                <span>黑话 {dryRunResult.counts?.expressions || 0}</span>
                <span>表情包 {dryRunResult.counts?.stickers || 0}</span>
                <span>人设 {dryRunResult.counts?.personas || 0}</span>
              </div>
            </div>
          )}
        </div>
      </SectionCard>

      {/* History */}
      <SectionCard
        title="备份审计记录"
        guardrail
        isLoading={historyQ.isLoading}
        isError={historyQ.isError}
        error={historyQ.error}
        onRetry={() => historyQ.refetch()}
      >
        {!historyQ.data?.length ? (
          <EmptyState icon={<Archive className="h-6 w-6" />} title="暂无备份记录" />
        ) : (
          <div className="divide-y divide-[var(--border-subtle)] text-xs">
            {historyQ.data.map(b => (
              <div key={b.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                <div>
                  <div className="font-mono font-semibold text-[var(--text-primary)]">{b.filename}</div>
                  <div className="text-[11px] text-[var(--text-muted)]">
                    {b.remote_target} · {Math.max(1, Math.round(b.size_bytes / 1024))} KB
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <Badge variant={b.status === 'success' ? 'ok' : 'err'}>
                    {STATUS_LABELS[b.status] || b.status}
                  </Badge>
                  <span className="font-mono text-[11px] text-[var(--text-muted)]">
                    {formatLocalTime(b.created_at)}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </SectionCard>

      <ConfirmAlertDialog
        open={restoreConfirmOpen}
        onOpenChange={setRestoreConfirmOpen}
        title="确认将快照合入生产数据库？"
        description={
          dryRunResult
            ? `预检确认包含 ${dryRunResult.counts?.identities || 0} 条熟人卡与 ${dryRunResult.counts?.episodes || 0} 条情景记忆，此操作将覆盖或合入当前数据库。`
            : ''
        }
        confirmLabel="确认合并恢复"
        isPending={restoreM.isPending && restoreM.variables === false}
        onConfirm={() => restoreM.mutate(false)}
      />
    </div>
  );
}
