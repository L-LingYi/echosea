import React from 'react';
import { AlertCircle, RefreshCw } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from './Button';

export function Card({
  className,
  guardrail = false,
  ...props
}: React.HTMLAttributes<HTMLDivElement> & { guardrail?: boolean }) {
  return (
    <div
      className={cn(
        'glass-panel rounded-xl shadow-xs transition-colors',
        guardrail && 'data-guardrail',
        className,
      )}
      {...props}
    />
  );
}

export function Badge({
  children,
  variant = 'neutral',
  className,
  ...props
}: React.HTMLAttributes<HTMLSpanElement> & {
  variant?: 'ok' | 'warn' | 'err' | 'info' | 'accent' | 'neutral';
}) {
  const styles: Record<string, string> = {
    ok: 'bg-[var(--ok-bg)] text-[var(--ok-fg)] border-[var(--ok-border)]',
    warn: 'bg-[var(--warn-bg)] text-[var(--warn-fg)] border-[var(--warn-border)]',
    err: 'bg-[var(--err-bg)] text-[var(--err-fg)] border-[var(--err-border)]',
    info: 'bg-[var(--info-bg)] text-[var(--info-fg)] border-[var(--info-border)]',
    accent: 'bg-[var(--accent-soft)] text-[var(--accent)] border-[var(--border-subtle)]',
    neutral: 'bg-black/5 dark:bg-white/8 text-[var(--text-secondary)] border-[var(--border-subtle)]',
  };
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11.5px] font-medium leading-tight whitespace-nowrap',
        styles[variant],
        className,
      )}
      {...props}
    >
      {children}
    </span>
  );
}

export function SectionCard({
  title,
  description,
  actions,
  isLoading,
  isError,
  error,
  onRetry,
  guardrail = false,
  className,
  children,
}: {
  title: React.ReactNode;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  isLoading?: boolean;
  isError?: boolean;
  error?: unknown;
  onRetry?: () => void;
  guardrail?: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  const errMsg = error instanceof Error ? error.message : '数据加载失败，请稍后重试';
  return (
    <Card guardrail={guardrail} className={cn('p-4 md:p-5', className)}>
      <div className="mb-3.5 flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold tracking-tight text-[var(--text-primary)] md:text-[15px]">
            {title}
          </h2>
          {description && (
            <p className="mt-0.5 text-xs text-[var(--text-muted)]">{description}</p>
          )}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>

      {isLoading ? (
        <div className="space-y-2.5 py-2" aria-busy="true">
          <div className="h-4 w-3/4 animate-pulse rounded bg-black/10 dark:bg-white/10" />
          <div className="h-4 w-1/2 animate-pulse rounded bg-black/10 dark:bg-white/10" />
          <div className="h-16 w-full animate-pulse rounded-lg bg-black/5 dark:bg-white/5" />
        </div>
      ) : isError ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--err-border)] bg-[var(--err-bg)] px-3.5 py-3 text-xs text-[var(--err-fg)]">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{errMsg}</span>
          </div>
          {onRetry && (
            <Button size="sm" variant="outline" onClick={onRetry}>
              <RefreshCw className="h-3.5 w-3.5" />
              重试加载
            </Button>
          )}
        </div>
      ) : (
        children
      )}
    </Card>
  );
}

export function EmptyState({
  icon,
  title,
  hint,
  action,
}: {
  icon?: React.ReactNode;
  title: string;
  hint?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-[var(--border-strong)] px-4 py-9 text-center">
      {icon && <div className="mb-2 text-[var(--text-muted)]">{icon}</div>}
      <div className="text-sm font-medium text-[var(--text-secondary)]">{title}</div>
      {hint && <p className="mt-1 max-w-md text-xs text-[var(--text-muted)]">{hint}</p>}
      {action && <div className="mt-3">{action}</div>}
    </div>
  );
}
