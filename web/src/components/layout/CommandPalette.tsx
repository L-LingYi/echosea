import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { CornerDownLeft, Palette, Search } from 'lucide-react';
import { ALL_NAV_ITEMS } from './navConfig';
import { cn } from '@/lib/utils';

export function CommandPalette({
  open,
  onOpenChange,
  onOpenAppearance,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onOpenAppearance: () => void;
}) {
  const [query, setQuery] = useState('');
  const [selectedIdx, setSelectedIdx] = useState(0);
  const navigate = useNavigate();

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        onOpenChange(!open);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onOpenChange]);

  const actions = useMemo(() => {
    const base = [
      ...ALL_NAV_ITEMS.map(item => ({
        id: item.path,
        title: item.label,
        group: item.domainLabel,
        keywords: item.keywords,
        icon: item.icon,
        run: () => navigate(item.path),
      })),
      {
        id: '__appearance__',
        title: '打开外观与壁纸设置',
        group: '快捷操作',
        keywords: ['theme', 'wallpaper', 'dark', '外观', '主题', '壁纸'],
        icon: Palette,
        run: () => onOpenAppearance(),
      },
    ];
    const q = query.trim().toLowerCase();
    if (!q) return base;
    return base.filter(
      a =>
        a.title.toLowerCase().includes(q) ||
        a.group.toLowerCase().includes(q) ||
        a.keywords.some(k => k.toLowerCase().includes(q)),
    );
  }, [query, navigate, onOpenAppearance]);

  useEffect(() => {
    setSelectedIdx(0);
  }, [query, open]);

  const runSelected = (idx: number) => {
    const item = actions[idx];
    if (!item) return;
    onOpenChange(false);
    setQuery('');
    item.run();
  };

  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs" />
        <DialogPrimitive.Content
          aria-label="全局命令跳转"
          className="data-guardrail fixed left-1/2 top-[15%] z-50 w-[92vw] max-w-lg -translate-x-1/2 overflow-hidden rounded-2xl border border-[var(--border-strong)] shadow-2xl"
        >
          <div className="flex items-center gap-2 border-b border-[var(--border-subtle)] px-4 py-3">
            <Search className="h-4 w-4 text-[var(--text-muted)] shrink-0" />
            <input
              autoFocus
              value={query}
              onChange={e => setQuery(e.target.value)}
              onKeyDown={e => {
                if (e.key === 'ArrowDown') {
                  e.preventDefault();
                  setSelectedIdx(i => Math.min(actions.length - 1, i + 1));
                } else if (e.key === 'ArrowUp') {
                  e.preventDefault();
                  setSelectedIdx(i => Math.max(0, i - 1));
                } else if (e.key === 'Enter') {
                  e.preventDefault();
                  runSelected(selectedIdx);
                }
              }}
              placeholder="跳转页面或功能（如：追踪、模型、壁纸、更新）..."
              className="w-full bg-transparent text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
            />
            <kbd className="hidden sm:inline-block rounded border border-[var(--border-subtle)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)]">
              ESC
            </kbd>
          </div>
          <div className="max-h-80 overflow-y-auto p-2">
            {actions.length === 0 ? (
              <div className="py-8 text-center text-xs text-[var(--text-muted)]">
                未找到匹配的模块或操作
              </div>
            ) : (
              actions.map((item, idx) => {
                const Icon = item.icon;
                const active = idx === selectedIdx;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onMouseEnter={() => setSelectedIdx(idx)}
                    onClick={() => runSelected(idx)}
                    className={cn(
                      'flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-xs transition-colors cursor-pointer',
                      active
                        ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                        : 'text-[var(--text-primary)] hover:bg-black/5 dark:hover:bg-white/5',
                    )}
                  >
                    <div className="flex items-center gap-2.5">
                      <Icon className="h-4 w-4 shrink-0" />
                      <span className="font-medium">{item.title}</span>
                      <span className="text-[11px] text-[var(--text-muted)]">{item.group}</span>
                    </div>
                    {active && <CornerDownLeft className="h-3.5 w-3.5 opacity-75" />}
                  </button>
                );
              })
            )}
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
