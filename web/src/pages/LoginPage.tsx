import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useForm } from 'react-hook-form';
import { z } from 'zod';
import { zodResolver } from '@hookform/resolvers/zod';
import { Lock, ShieldAlert, Sparkles } from 'lucide-react';
import { apiFetch, ApiError } from '@/lib/api';
import { useAuth } from '@/contexts/AuthContext';
import { useAppearance } from '@/contexts/AppearanceContext';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Primitives';
import { Field, Input } from '@/components/ui/FormControls';

const loginSchema = z.object({
  username: z.string().min(1, '请输入管理员账号'),
  password: z.string().min(1, '请输入登录密码'),
  totp_code: z.string().optional(),
});

type LoginFormValues = z.infer<typeof loginSchema>;

export function LoginPage() {
  const { refreshUser } = useAuth();
  const { activeWallpaperUrl } = useAppearance();
  const navigate = useNavigate();
  const [serverError, setServerError] = useState<string | null>(null);
  const [needsTotp, setNeedsTotp] = useState(false);

  const form = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { username: 'admin', password: '', totp_code: '' },
  });

  const onSubmit = async (values: LoginFormValues) => {
    setServerError(null);
    try {
      await apiFetch('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({
          username: values.username.trim(),
          password: values.password,
          totp_code: values.totp_code?.trim() || undefined,
        }),
      });
      await refreshUser();
      navigate('/monitor/overview', { replace: true });
    } catch (err) {
      const msg = err instanceof ApiError ? err.detail : '登录失败，请检查网络与服务状态';
      if (msg.toLowerCase().includes('totp') || msg.includes('2FA')) {
        setNeedsTotp(true);
      }
      setServerError(msg);
    }
  };

  return (
    <div className="relative flex min-h-screen items-center justify-center px-4 py-10">
      {activeWallpaperUrl && (
        <img src={activeWallpaperUrl} alt="" aria-hidden="true" className="wallpaper-layer-img" />
      )}
      <div aria-hidden="true" className="wallpaper-layer-tint" />
      <div aria-hidden="true" className="wallpaper-layer-scrim" />

      <Card guardrail className="relative z-10 w-full max-w-md p-6 md:p-7 shadow-xl">
        <div className="mb-6 flex items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--accent)] text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </span>
          <div>
            <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
              EchoSea（回声海）控制台
            </h1>
            <p className="text-xs text-[var(--text-muted)]">
              同源 HttpOnly 会话保护 · 请登录以管理云端陪伴系统
            </p>
          </div>
        </div>

        <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-4">
          <Field label="管理员用户名" error={form.formState.errors.username?.message}>
            <Input
              autoComplete="username"
              {...form.register('username')}
              placeholder="admin"
            />
          </Field>

          <Field label="登录密码" error={form.formState.errors.password?.message}>
            <Input
              type="password"
              autoComplete="current-password"
              {...form.register('password')}
              placeholder="••••••••"
            />
          </Field>

          {needsTotp && (
            <Field label="二步验证动态码 (TOTP)" hint="请打开身份验证器 App 输入 6 位数字">
              <Input
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={8}
                {...form.register('totp_code')}
                placeholder="6 位数字验证码"
              />
            </Field>
          )}

          {!needsTotp && (
            <button
              type="button"
              onClick={() => setNeedsTotp(true)}
              className="text-xs text-[var(--accent)] hover:underline cursor-pointer"
            >
              已开启 TOTP 二步验证？点击展开动态码输入框
            </button>
          )}

          {serverError && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-[var(--err-border)] bg-[var(--err-bg)] px-3 py-2.5 text-xs text-[var(--err-fg)]"
            >
              <ShieldAlert className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{serverError}</span>
            </div>
          )}

          <Button type="submit" loading={form.formState.isSubmitting} className="w-full">
            <Lock className="h-4 w-4" />
            安全登录
          </Button>
        </form>
      </Card>
    </div>
  );
}
