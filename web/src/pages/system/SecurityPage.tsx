import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useForm } from 'react-hook-form';
import { z } from 'zod';
import { zodResolver } from '@hookform/resolvers/zod';
import QRCode from 'qrcode';
import { Bot, Copy, KeyRound, RefreshCw, ShieldCheck, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch, ApiError } from '@/lib/api';
import { useAuth } from '@/contexts/AuthContext';
import { Badge, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input, NativeSelect } from '@/components/ui/FormControls';

const pwdSchema = z.object({
  old_password: z.string().min(1, '请输入原密码'),
  new_password: z.string().min(8, '新密码长度至少 8 位'),
});

type PwdValues = z.infer<typeof pwdSchema>;

interface AuditConfigResp {
  enabled: boolean;
  has_token: boolean;
  token_prefix: string;
  token_created_at: string | null;
  token_expires_at: string | null;
  token_expired: boolean;
  include_messages: boolean;
  include_private_dm: boolean;
  mask_qq: boolean;
  last_used_at: string | null;
  last_used_ip: string | null;
}

interface RotateTokenResp extends AuditConfigResp {
  ok: boolean;
  token: string;
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('zh-CN', { hour12: false });
}

export function SecurityPage() {
  const { user, logout, refreshUser } = useAuth();
  const qc = useQueryClient();
  const [totpSecret, setTotpSecret] = useState('');
  const [qrDataUrl, setQrDataUrl] = useState('');
  const [totpCode, setTotpCode] = useState('');
  const [pwdErr, setPwdErr] = useState<string | null>(null);
  const [totpErr, setTotpErr] = useState<string | null>(null);
  const [expiresDays, setExpiresDays] = useState<string>('30');
  const [freshToken, setFreshToken] = useState<string>('');

  const pwdForm = useForm<PwdValues>({
    resolver: zodResolver(pwdSchema),
    defaultValues: { old_password: '', new_password: '' },
  });

  const pwdMutation = useMutation({
    mutationFn: (v: PwdValues) =>
      apiFetch('/api/auth/password', {
        method: 'POST',
        body: JSON.stringify(v),
      }),
    onSuccess: async () => {
      toast.success('管理员密码已修改，请使用新密码重新登录');
      pwdForm.reset();
      await logout();
    },
    onError: err => {
      setPwdErr(err instanceof ApiError ? err.detail : '密码修改失败');
    },
  });

  const setupTotpM = useMutation({
    mutationFn: async () => {
      const r = await apiFetch<{ secret: string; provisioning_uri: string }>('/api/auth/totp/setup', {
        method: 'POST',
      });
      const qr = await QRCode.toDataURL(r.provisioning_uri, { width: 180, margin: 1 });
      return { secret: r.secret, qr };
    },
    onSuccess: ({ secret, qr }) => {
      setTotpSecret(secret);
      setQrDataUrl(qr);
      setTotpErr(null);
      toast.success('已生成临时 TOTP 密钥与二维码，请扫码并验证开启');
    },
    onError: err => toast.error(err instanceof Error ? err.message : '生成 TOTP 密钥失败'),
  });

  const enableTotpM = useMutation({
    mutationFn: () =>
      apiFetch('/api/auth/totp/enable', {
        method: 'POST',
        body: JSON.stringify({ code: totpCode.trim() }),
      }),
    onSuccess: async () => {
      setTotpSecret('');
      setQrDataUrl('');
      setTotpCode('');
      setTotpErr(null);
      await refreshUser();
      toast.success('TOTP 二步验证已正式启用');
    },
    onError: err => setTotpErr(err instanceof ApiError ? err.detail : '动态验证码校验失败'),
  });

  const auditCfgQ = useQuery({
    queryKey: ['audit-config'],
    queryFn: () => apiFetch<AuditConfigResp>('/api/audit/config'),
  });

  const updateAuditM = useMutation({
    mutationFn: (patch: Partial<Pick<AuditConfigResp, 'enabled' | 'include_messages' | 'include_private_dm' | 'mask_qq'>>) =>
      apiFetch<AuditConfigResp>('/api/audit/config', {
        method: 'PUT',
        body: JSON.stringify(patch),
      }),
    onSuccess: data => {
      qc.setQueryData(['audit-config'], data);
      toast.success('审查接口配置已更新');
    },
    onError: err => toast.error(err instanceof ApiError ? err.detail : '更新配置失败'),
  });

  const rotateAuditM = useMutation({
    mutationFn: () =>
      apiFetch<RotateTokenResp>('/api/audit/token/rotate', {
        method: 'POST',
        body: JSON.stringify({ expires_days: Number(expiresDays), enable: true }),
      }),
    onSuccess: data => {
      setFreshToken(data.token);
      qc.setQueryData(['audit-config'], data);
      toast.success('已生成新的只读审查密钥并开启接口（仅展示这一次，请及时保存）');
    },
    onError: err => toast.error(err instanceof ApiError ? err.detail : '生成密钥失败'),
  });

  const revokeAuditM = useMutation({
    mutationFn: () =>
      apiFetch<AuditConfigResp>('/api/audit/token/revoke', {
        method: 'POST',
      }),
    onSuccess: data => {
      setFreshToken('');
      qc.setQueryData(['audit-config'], data);
      toast.success('已吊销审查密钥并关闭外部审查接口');
    },
    onError: err => toast.error(err instanceof ApiError ? err.detail : '吊销失败'),
  });

  const auditCfg = auditCfgQ.data;
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  const snapshotUrl = `${origin}/api/audit/snapshot?hours=24`;
  const aiPromptSnippet = freshToken
    ? `请帮我审查 EchoSea（回声海）近 24 小时的运行状态、对话质量与异常问题。\n接口地址：${snapshotUrl}\n鉴权方式：HTTP Header -> Authorization: Bearer ${freshToken}\n请重点排查：1）Gatekeeper 误判与冷场率；2）回复自然度与重复发言；3）TTFT 延迟与报错日志；4）记忆分级/纪念日误标与队列积压，并给出具体优化建议。`
    : '';

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
          账号与安全设置
        </h1>
        <p className="text-xs text-[var(--text-muted)]">
          独立安全管理子页 · 修改管理员密码、配置 TOTP 二步验证或管理外部 AI 只读审查接口
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <SectionCard title="修改管理员密码" guardrail>
          <form
            onSubmit={pwdForm.handleSubmit(v => {
              setPwdErr(null);
              pwdMutation.mutate(v);
            })}
            className="space-y-4"
          >
            <Field label="原登录密码" error={pwdForm.formState.errors.old_password?.message}>
              <Input type="password" autoComplete="current-password" {...pwdForm.register('old_password')} />
            </Field>
            <Field label="新密码（至少 8 位）" error={pwdForm.formState.errors.new_password?.message}>
              <Input type="password" autoComplete="new-password" {...pwdForm.register('new_password')} />
            </Field>
            {pwdErr && (
              <p role="alert" className="text-xs font-medium text-[var(--err-fg)]">
                {pwdErr}
              </p>
            )}
            <Button type="submit" loading={pwdMutation.isPending}>
              <KeyRound className="h-4 w-4" />
              更新管理员密码
            </Button>
          </form>
        </SectionCard>

        <SectionCard
          title="TOTP 二步验证 (2FA)"
          actions={
            <Badge variant={user?.totp_enabled ? 'ok' : 'warn'}>
              {user?.totp_enabled ? '已启用 2FA' : '未启用'}
            </Badge>
          }
          guardrail
        >
          <div className="space-y-4">
            <p className="text-xs text-[var(--text-secondary)]">
              支持 Google Authenticator / 1Password / 微软身份验证器。开启后，登录及第二级在线更新均需验证 6 位动态码。
            </p>
            <Button size="sm" variant="secondary" loading={setupTotpM.isPending} onClick={() => setupTotpM.mutate()}>
              <ShieldCheck className="h-4 w-4" />
              {user?.totp_enabled ? '重新生成并轮换 TOTP 密钥' : '生成 TOTP 绑定二维码'}
            </Button>

            {totpSecret && (
              <div className="space-y-3 rounded-xl border border-[var(--border-subtle)] p-3.5">
                {qrDataUrl && (
                  <img
                    src={qrDataUrl}
                    alt="TOTP 二维码"
                    className="h-40 w-40 rounded-lg border border-[var(--border-subtle)] bg-white p-1.5"
                  />
                )}
                <div className="flex items-center gap-2 text-xs">
                  <span className="text-[var(--text-muted)]">密钥：</span>
                  <code className="font-mono font-semibold text-[var(--text-primary)]">{totpSecret}</code>
                  <Button
                    size="icon"
                    variant="ghost"
                    onClick={() => { navigator.clipboard.writeText(totpSecret); toast.success('已复制密钥'); }}
                    aria-label="复制密钥"
                  >
                    <Copy className="h-3.5 w-3.5" />
                  </Button>
                </div>
                <Field label="输入验证器显示的 6 位验证码完成绑定" error={totpErr || undefined}>
                  <div className="flex gap-2">
                    <Input
                      value={totpCode}
                      onChange={e => setTotpCode(e.target.value)}
                      inputMode="numeric"
                      maxLength={8}
                      placeholder="123456"
                    />
                    <Button loading={enableTotpM.isPending} onClick={() => enableTotpM.mutate()}>
                      确认启用
                    </Button>
                  </div>
                </Field>
              </div>
            )}
          </div>
        </SectionCard>

        <SectionCard
          className="lg:col-span-2"
          title="AI 外部只读审查接口（免 SSH / 免本机代理）"
          actions={
            <Badge variant={auditCfg?.enabled && !auditCfg?.token_expired ? 'ok' : 'warn'}>
              {auditCfg?.enabled ? (auditCfg?.token_expired ? '密钥已过期' : '已开启') : '已关闭（404 隐藏）'}
            </Badge>
          }
          guardrail
        >
          <div className="space-y-4">
            <p className="text-xs text-[var(--text-secondary)]">
              开启后，外部 AI 助手或定时任务可通过 Bearer Token 只读拉取运行状态、脱敏聊天抽样、记忆队列与告警日志（<code>GET /api/audit/snapshot</code>）。接口严格只读、不返回任何 API Key 或密码，关闭时直接返回 404 隐藏入口。
            </p>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <label className="flex items-start gap-2.5 rounded-lg border border-[var(--border-subtle)] p-3 text-xs cursor-pointer">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={Boolean(auditCfg?.enabled)}
                  disabled={!auditCfg?.has_token || updateAuditM.isPending}
                  onChange={e => updateAuditM.mutate({ enabled: e.target.checked })}
                />
                <span>
                  <span className="block font-medium text-[var(--text-primary)]">启用外部审查接口</span>
                  <span className="text-[var(--text-muted)]">关闭后立即返回 404，需先生成只读密钥</span>
                </span>
              </label>

              <label className="flex items-start gap-2.5 rounded-lg border border-[var(--border-subtle)] p-3 text-xs cursor-pointer">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={Boolean(auditCfg?.include_messages)}
                  disabled={updateAuditM.isPending}
                  onChange={e => updateAuditM.mutate({ include_messages: e.target.checked })}
                />
                <span>
                  <span className="block font-medium text-[var(--text-primary)]">包含近期聊天记录抽样</span>
                  <span className="text-[var(--text-muted)]">附带用户消息、Gatekeeper 评分与小呆呆回复，便于定位对话问题</span>
                </span>
              </label>

              <label className="flex items-start gap-2.5 rounded-lg border border-[var(--border-subtle)] p-3 text-xs cursor-pointer">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={Boolean(auditCfg?.mask_qq)}
                  disabled={updateAuditM.isPending}
                  onChange={e => updateAuditM.mutate({ mask_qq: e.target.checked })}
                />
                <span>
                  <span className="block font-medium text-[var(--text-primary)]">QQ 号与群号匿名脱敏（推荐开启）</span>
                  <span className="text-[var(--text-muted)]">将 QQ 号与群号映射为稳定代号（如 u_3f8a / g_91c2），不暴露真实号码</span>
                </span>
              </label>

              <label className="flex items-start gap-2.5 rounded-lg border border-[var(--border-subtle)] p-3 text-xs cursor-pointer">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={Boolean(auditCfg?.include_private_dm)}
                  disabled={updateAuditM.isPending}
                  onChange={e => updateAuditM.mutate({ include_private_dm: e.target.checked })}
                />
                <span>
                  <span className="block font-medium text-[var(--text-primary)]">包含私聊与 L3 隐私记忆</span>
                  <span className="text-[var(--text-muted)]">默认关闭，仅在需要排查私聊体验时临时打开</span>
                </span>
              </label>
            </div>

            <div className="flex flex-wrap items-end gap-3">
              <div className="w-44">
                <Field label="密钥有效期">
                  <NativeSelect value={expiresDays} onChange={e => setExpiresDays(e.target.value)}>
                    <option value="7">7 天</option>
                    <option value="30">30 天</option>
                    <option value="90">90 天</option>
                    <option value="0">永不过期</option>
                  </NativeSelect>
                </Field>
              </div>
              <Button
                size="sm"
                loading={rotateAuditM.isPending}
                onClick={() => rotateAuditM.mutate()}
              >
                <RefreshCw className="h-4 w-4" />
                {auditCfg?.has_token ? '重置只读密钥' : '生成只读密钥并开启'}
              </Button>
              {auditCfg?.has_token && (
                <Button
                  size="sm"
                  variant="secondary"
                  loading={revokeAuditM.isPending}
                  onClick={() => revokeAuditM.mutate()}
                >
                  <Trash2 className="h-4 w-4" />
                  吊销密钥并关闭
                </Button>
              )}
            </div>

            {auditCfg?.has_token && (
              <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-[var(--text-muted)]">
                <span>当前密钥前缀：<code className="font-mono text-[var(--text-primary)]">{auditCfg.token_prefix}…</code></span>
                <span>过期时间：{auditCfg.token_expires_at ? formatDateTime(auditCfg.token_expires_at) : '永不过期'}</span>
                <span>最近调用：{formatDateTime(auditCfg.last_used_at)}{auditCfg.last_used_ip ? ` (${auditCfg.last_used_ip})` : ''}</span>
              </div>
            )}

            {freshToken && (
              <div className="space-y-3 rounded-xl border border-[var(--border-strong)] bg-[var(--surface-2,transparent)] p-3.5 text-xs">
                <div className="font-semibold text-[var(--text-primary)]">
                  新密钥已生成（仅展示这一次，刷新页面后无法再次查看明文）
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <code className="break-all rounded bg-black/5 px-2 py-1 font-mono text-[var(--text-primary)]">
                    {freshToken}
                  </code>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      navigator.clipboard.writeText(freshToken);
                      toast.success('已复制只读审查密钥');
                    }}
                  >
                    <Copy className="h-3.5 w-3.5" />
                    复制密钥
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => {
                      navigator.clipboard.writeText(aiPromptSnippet);
                      toast.success('已复制 AI 审查接入指令，可直接发给 AI 或建定时任务');
                    }}
                  >
                    <Bot className="h-3.5 w-3.5" />
                    一键复制 AI 审查接入指令
                  </Button>
                </div>
                <p className="text-[11.5px] text-[var(--text-muted)]">
                  请务必通过 HTTP 请求头 <code>Authorization: Bearer &lt;密钥&gt;</code> 调用，切勿把密钥拼在 URL 参数里。
                </p>
              </div>
            )}
          </div>
        </SectionCard>
      </div>
    </div>
  );
}
