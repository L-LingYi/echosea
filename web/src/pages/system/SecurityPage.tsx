import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useForm } from 'react-hook-form';
import { z } from 'zod';
import { zodResolver } from '@hookform/resolvers/zod';
import QRCode from 'qrcode';
import { Copy, KeyRound, ShieldCheck } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch, ApiError } from '@/lib/api';
import { useAuth } from '@/contexts/AuthContext';
import { Badge, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/FormControls';

const pwdSchema = z.object({
  old_password: z.string().min(1, '请输入原密码'),
  new_password: z.string().min(8, '新密码长度至少 8 位'),
});

type PwdValues = z.infer<typeof pwdSchema>;

export function SecurityPage() {
  const { user, logout, refreshUser } = useAuth();
  const [totpSecret, setTotpSecret] = useState('');
  const [qrDataUrl, setQrDataUrl] = useState('');
  const [totpCode, setTotpCode] = useState('');
  const [pwdErr, setPwdErr] = useState<string | null>(null);
  const [totpErr, setTotpErr] = useState<string | null>(null);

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

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
          账号与安全设置
        </h1>
        <p className="text-xs text-[var(--text-muted)]">
          独立安全管理子页 · 修改管理员密码或配置 TOTP 二步验证用于高危变更（如 Tier-2 在线更新）确认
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
      </div>
    </div>
  );
}
