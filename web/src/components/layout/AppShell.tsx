import { useState } from 'react';
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import * as TooltipPrimitive from '@radix-ui/react-tooltip';
import {
  ChevronDown,
  ChevronRight,
  LogOut,
  Menu,
  Palette,
  Radio,
  Search,
  Sparkles,
} from 'lucide-react';
import { useAppearance } from '@/contexts/AppearanceContext';
import { useAuth } from '@/contexts/AuthContext';
import { apiFetch } from '@/lib/api';
import { ALL_NAV_ITEMS, NAV_DOMAINS, type NavDomain } from './navConfig';
import { AppearanceDrawer } from './AppearanceDrawer';
import { CommandPalette } from './CommandPalette';
import { SlideOverSheet } from '@/components/ui/Overlays';
import { Button } from '@/components/ui/Button';
import { cn } from '@/lib/utils';

interface GatewayHealthResponse {
  status: string;
  version: string;
  gateway: string;
  commit?: string;
}

export function AppShell() {
  const { activeWallpaperUrl } = useAppearance();
  const { user, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();

  const [appearanceOpen, setAppearanceOpen] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [mobileMoreOpen, setMobileMoreOpen] = useState(false);
  const [expandedDomains, setExpandedDomains] = useState<Record<string, boolean>>({
    monitor: true,
    memory: true,
    config: true,
    system: true,
  });

  const tzOffset = -new Date().getTimezoneOffset();
  const healthQuery = useQuery({
    queryKey: ['healthz'],
    queryFn: () => apiFetch<GatewayHealthResponse>('/healthz'),
    refetchInterval: 30_000,
    retry: 1,
  });

  const gatewayStatusQ = useQuery({
    queryKey: ['dashboard-overview', 7, tzOffset],
    queryFn: () =>
      apiFetch<{ health?: { gateway?: { connected?: boolean; gateway?: string } } }>(
        `/api/dashboard/overview?days=7&tz_offset_minutes=${tzOffset}`,
      ),
    refetchInterval: 30_000,
    retry: 1,
  });

  const currentNav = ALL_NAV_ITEMS.find(it => location.pathname.startsWith(it.path)) || ALL_NAV_ITEMS[0];
  const toggleDomain = (id: string) =>
    setExpandedDomains(prev => ({ ...prev, [id]: !prev[id] }));

  const gatewayConnected = gatewayStatusQ.data?.health?.gateway?.connected;
  const gatewayOnline = gatewayConnected !== undefined ? gatewayConnected : healthQuery.data?.status === 'ok';

  return (
    <TooltipPrimitive.Provider delayDuration={250}>
      {/* Layer 1 & Layer 2: 4-Layer Wallpaper + Tint + Scrim Compositing */}
      {activeWallpaperUrl && (
        <img
          src={activeWallpaperUrl}
          alt=""
          aria-hidden="true"
          className="wallpaper-layer-img"
        />
      )}
      <div aria-hidden="true" className="wallpaper-layer-tint" />
      <div aria-hidden="true" className="wallpaper-layer-scrim" />

      <div className="relative z-10 flex min-h-screen w-full">
        {/* Desktop Sidebar (xl:240px) & Tablet Icon Rail (md:64px) */}
        <aside className="glass-sidebar hidden md:flex md:w-16 xl:w-60 shrink-0 flex-col border-r sticky top-0 h-screen">
          {/* Brand Header */}
          <div className="flex h-[52px] items-center justify-between border-b border-[var(--border-subtle)] px-3 xl:px-4">
            <Link
              to="/monitor/overview"
              className="flex items-center gap-2.5 text-sm font-bold tracking-tight text-[var(--text-primary)] no-underline"
            >
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--accent)] text-white shadow-xs">
                <Sparkles className="h-4 w-4" />
              </span>
              <div className="hidden xl:block leading-tight">
                <div>EchoSea</div>
                <div className="font-mono text-[10px] font-normal text-[var(--text-muted)]">
                  v{healthQuery.data?.version || '2.1.0'}
                </div>
              </div>
            </Link>
          </div>

          {/* Nav Domains */}
          <nav aria-label="主导航" className="flex-1 overflow-y-auto px-2 py-3 space-y-2">
            {NAV_DOMAINS.map((domain: NavDomain) => {
              const DomainIcon = domain.icon;
              const isOpen = expandedDomains[domain.id] ?? true;
              const domainActive = domain.items.some(it => location.pathname.startsWith(it.path));
              return (
                <div key={domain.id}>
                  {/* Desktop expandable group header */}
                  <button
                    type="button"
                    onClick={() => toggleDomain(domain.id)}
                    className="hidden xl:flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    <span className="flex items-center gap-1.5">
                      <DomainIcon className="h-3.5 w-3.5" />
                      {domain.label}
                    </span>
                    {isOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                  </button>

                  {/* Tablet compact domain icon */}
                  <div className="flex xl:hidden justify-center pb-1">
                    <TooltipPrimitive.Root>
                      <TooltipPrimitive.Trigger asChild>
                        <Link
                          to={domain.defaultPath}
                          className={cn(
                            'flex h-10 w-10 items-center justify-center rounded-lg transition-colors',
                            domainActive
                              ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                              : 'text-[var(--text-muted)] hover:bg-black/5 dark:hover:bg-white/5',
                          )}
                        >
                          <DomainIcon className="h-4 w-4" />
                        </Link>
                      </TooltipPrimitive.Trigger>
                      <TooltipPrimitive.Portal>
                        <TooltipPrimitive.Content
                          side="right"
                          className="data-guardrail z-50 rounded-md border border-[var(--border-strong)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] shadow-md"
                        >
                          {domain.label}
                        </TooltipPrimitive.Content>
                      </TooltipPrimitive.Portal>
                    </TooltipPrimitive.Root>
                  </div>

                  {/* Desktop sub-items */}
                  {isOpen && (
                    <div className="hidden xl:block mt-1 space-y-0.5 pl-1">
                      {domain.items.map(item => {
                        const SubIcon = item.icon;
                        const active = location.pathname.startsWith(item.path);
                        return (
                          <Link
                            key={item.path}
                            to={item.path}
                            className={cn(
                              'flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors no-underline',
                              active
                                ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-semibold'
                                : 'text-[var(--text-secondary)] hover:bg-black/5 dark:hover:bg-white/5 hover:text-[var(--text-primary)]',
                            )}
                          >
                            <SubIcon className="h-4 w-4 shrink-0" />
                            <span className="truncate">{item.label}</span>
                          </Link>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </nav>

          {/* Footer user strip */}
          <div className="border-t border-[var(--border-subtle)] p-2.5">
            <div className="hidden xl:flex items-center justify-between gap-2 px-1">
              <div className="min-w-0">
                <div className="truncate text-xs font-semibold text-[var(--text-primary)]">
                  {user?.username || 'admin'}
                </div>
                <div className="text-[10.5px] text-[var(--text-muted)]">
                  {user?.totp_enabled ? '2FA 已保护' : '管理员会话'}
                </div>
              </div>
              <Button size="icon" variant="ghost" onClick={logout} title="退出登录" aria-label="退出登录">
                <LogOut className="h-4 w-4" />
              </Button>
            </div>
            <div className="flex xl:hidden justify-center">
              <Button size="icon" variant="ghost" onClick={logout} title="退出登录" aria-label="退出登录">
                <LogOut className="h-4 w-4" />
              </Button>
            </div>
          </div>
        </aside>

        {/* Main Workspace Column */}
        <div className="flex min-w-0 flex-1 flex-col">
          {/* 52px Topbar */}
          <header className="glass-topbar sticky top-0 z-20 flex h-[52px] items-center justify-between gap-3 border-b px-4 md:px-6">
            <div className="flex min-w-0 items-center gap-2 text-xs md:text-sm">
              <span className="hidden sm:inline text-[var(--text-muted)]">
                {currentNav.domainLabel}
              </span>
              <span className="hidden sm:inline text-[var(--text-muted)]">/</span>
              <span className="truncate font-semibold text-[var(--text-primary)]">
                {currentNav.label}
              </span>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setCmdOpen(true)}
                className="hidden sm:inline-flex items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-black/5 dark:bg-white/5 px-2.5 py-1.5 text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer transition-colors"
              >
                <Search className="h-3.5 w-3.5" />
                <span>快速跳转</span>
                <kbd className="rounded border border-[var(--border-subtle)] px-1 font-mono text-[10px]">
                  ⌘K
                </kbd>
              </button>

              <Link
                to="/monitor/alerts"
                className={cn(
                  'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11.5px] font-medium no-underline transition-colors',
                  gatewayOnline
                    ? 'border-[var(--ok-border)] bg-[var(--ok-bg)] text-[var(--ok-fg)]'
                    : 'border-[var(--warn-border)] bg-[var(--warn-bg)] text-[var(--warn-fg)]',
                )}
                title="查看网关与系统告警"
              >
                <Radio className="h-3 w-3" />
                <span className="hidden sm:inline">
                  {healthQuery.data?.gateway || 'SnowLuma'}
                </span>
                <span>
                  {gatewayConnected === false ? '未连接' : gatewayOnline ? '在线' : '检查中'}
                </span>
              </Link>

              <Button
                size="sm"
                variant="outline"
                onClick={() => setAppearanceOpen(true)}
                aria-label="外观与壁纸设置"
              >
                <Palette className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">外观</span>
              </Button>
            </div>
          </header>

          {/* Tablet horizontal sub-nav strip (between 768px and 1279px) */}
          <div className="hidden md:flex xl:hidden gap-1 overflow-x-auto border-b border-[var(--border-subtle)] px-4 py-1.5 glass-topbar">
            {(NAV_DOMAINS.find(d => d.items.some(it => location.pathname.startsWith(it.path)))?.items || []).map(it => {
              const active = location.pathname.startsWith(it.path);
              return (
                <Link
                  key={it.path}
                  to={it.path}
                  className={cn(
                    'rounded-md px-2.5 py-1 text-xs font-medium whitespace-nowrap no-underline',
                    active
                      ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                      : 'text-[var(--text-secondary)] hover:bg-black/5 dark:hover:bg-white/5',
                  )}
                >
                  {it.label}
                </Link>
              );
            })}
          </div>

          {/* Page Content */}
          <main className="mx-auto w-full max-w-[1440px] flex-1 px-3.5 py-4 pb-24 md:px-6 md:py-5 md:pb-8">
            <Outlet />
          </main>
        </div>
      </div>

      {/* Mobile Bottom 5-Slot Bar (<768px): 概览 / 追踪 / 记忆 / 配置 / 更多 */}
      <nav
        aria-label="移动端快捷导航"
        className="glass-topbar fixed inset-x-0 bottom-0 z-30 grid grid-cols-5 border-t border-[var(--border-subtle)] pb-safe md:hidden"
      >
        {[
          { to: '/monitor/overview', label: '概览', icon: NAV_DOMAINS[0].items[0].icon, match: '/monitor/overview' },
          { to: '/monitor/traces', label: '追踪', icon: NAV_DOMAINS[0].items[1].icon, match: '/monitor/traces' },
          { to: '/memory/sea', label: '记忆', icon: NAV_DOMAINS[1].icon, match: '/memory' },
          { to: '/config/models', label: '配置', icon: NAV_DOMAINS[2].icon, match: '/config' },
        ].map(slot => {
          const Icon = slot.icon;
          const active = location.pathname.startsWith(slot.match);
          return (
            <Link
              key={slot.to}
              to={slot.to}
              className={cn(
                'flex min-h-[52px] flex-col items-center justify-center gap-0.5 text-[11px] font-medium no-underline',
                active ? 'text-[var(--accent)] font-semibold' : 'text-[var(--text-muted)]',
              )}
            >
              <Icon className="h-4 w-4" />
              <span>{slot.label}</span>
            </Link>
          );
        })}
        <button
          type="button"
          onClick={() => setMobileMoreOpen(true)}
          className={cn(
            'flex min-h-[52px] flex-col items-center justify-center gap-0.5 text-[11px] font-medium cursor-pointer',
            location.pathname.startsWith('/system') || location.pathname.startsWith('/monitor/alerts')
              ? 'text-[var(--accent)] font-semibold'
              : 'text-[var(--text-muted)]',
          )}
        >
          <Menu className="h-4 w-4" />
          <span>更多</span>
        </button>
      </nav>

      {/* Mobile "更多" Bottom Sheet */}
      <SlideOverSheet
        open={mobileMoreOpen}
        onOpenChange={setMobileMoreOpen}
        title="全部功能与系统运维"
        description={`当前账号：${user?.username || 'admin'}`}
      >
        <div className="space-y-5">
          {NAV_DOMAINS.map(domain => (
            <div key={domain.id} className="space-y-1.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                {domain.label}
              </div>
              <div className="grid grid-cols-2 gap-2">
                {domain.items.map(item => {
                  const Icon = item.icon;
                  const active = location.pathname.startsWith(item.path);
                  return (
                    <button
                      key={item.path}
                      type="button"
                      onClick={() => {
                        setMobileMoreOpen(false);
                        navigate(item.path);
                      }}
                      className={cn(
                        'flex min-h-[44px] items-center gap-2 rounded-xl border px-3 py-2 text-left text-xs font-medium cursor-pointer',
                        active
                          ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                          : 'border-[var(--border-subtle)] text-[var(--text-primary)]',
                      )}
                    >
                      <Icon className="h-4 w-4 shrink-0" />
                      <span>{item.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
          <div className="flex flex-wrap gap-2 border-t border-[var(--border-subtle)] pt-4">
            <Button
              variant="secondary"
              className="flex-1"
              onClick={() => {
                setMobileMoreOpen(false);
                setAppearanceOpen(true);
              }}
            >
              <Palette className="h-4 w-4" />
              外观与壁纸
            </Button>
            <Button
              variant="danger"
              onClick={async () => {
                setMobileMoreOpen(false);
                await logout();
              }}
            >
              <LogOut className="h-4 w-4" />
              退出登录
            </Button>
          </div>
        </div>
      </SlideOverSheet>

      <AppearanceDrawer open={appearanceOpen} onOpenChange={setAppearanceOpen} />
      <CommandPalette
        open={cmdOpen}
        onOpenChange={setCmdOpen}
        onOpenAppearance={() => setAppearanceOpen(true)}
      />
    </TooltipPrimitive.Provider>
  );
}
