import type React from 'react';
import {
  Activity,
  Archive,
  Bell,
  BellRing,
  Bot,
  Cpu,
  LayoutDashboard,
  MessageSquareCode,
  Orbit,
  PlugZap,
  RefreshCw,
  Route,
  Rss,
  ShieldCheck,
  Smile,
  SlidersHorizontal,
} from 'lucide-react';

export interface NavSubItem {
  path: string;
  label: string;
  shortLabel: string;
  icon: React.ComponentType<{ className?: string }>;
  keywords: string[];
}

export interface NavDomain {
  id: 'monitor' | 'memory' | 'config' | 'system';
  label: string;
  defaultPath: string;
  icon: React.ComponentType<{ className?: string }>;
  items: NavSubItem[];
}

export const NAV_DOMAINS: NavDomain[] = [
  {
    id: 'monitor',
    label: '运行观测',
    defaultPath: '/monitor/overview',
    icon: Activity,
    items: [
      { path: '/monitor/overview', label: '仪表盘', shortLabel: '概览', icon: LayoutDashboard, keywords: ['overview', 'kpi', 'ttft', 'token', '健康'] },
      { path: '/monitor/traces', label: '请求追踪', shortLabel: '追踪', icon: Route, keywords: ['traces', 'waterfall', '瀑布', 'request_id', '排障'] },
      { path: '/monitor/alerts', label: '告警事件', shortLabel: '告警', icon: Bell, keywords: ['alerts', 'events', '异常', '告警记录'] },
    ],
  },
  {
    id: 'memory',
    label: '记忆与表达',
    defaultPath: '/memory/sea',
    icon: Orbit,
    items: [
      { path: '/memory/sea', label: '意识海与熟人', shortLabel: '意识海', icon: Orbit, keywords: ['sea', '3d', 'qq', '熟人卡', '画像'] },
      { path: '/memory/episodes', label: '情景与黑话', shortLabel: '情景', icon: MessageSquareCode, keywords: ['episodes', 'slang', 'ambient', '黑话', '旁听'] },
      { path: '/memory/stickers', label: '表情包图库', shortLabel: '表情', icon: Smile, keywords: ['stickers', '图库', '预设', '打标'] },
      { path: '/memory/persona', label: '人设与实验室', shortLabel: '人设', icon: Bot, keywords: ['persona', 'sandbox', 'ab', '沙盒', '基准'] },
    ],
  },
  {
    id: 'config',
    label: '能力配置',
    defaultPath: '/config/models',
    icon: SlidersHorizontal,
    items: [
      { path: '/config/models', label: '模型路由', shortLabel: '模型', icon: Cpu, keywords: ['models', 'providers', '槽位', 'main_brain', 'gatekeeper'] },
      { path: '/config/runtime', label: '群聊策略', shortLabel: '策略', icon: SlidersHorizontal, keywords: ['runtime', 'soft_entry', '阈值', '群配置'] },
      { path: '/config/perception', label: '热点与作息', shortLabel: '感知', icon: Rss, keywords: ['perception', 'rss', 'briefing', '作息', '简报'] },
      { path: '/config/alert-channels', label: '告警通道', shortLabel: '通道', icon: BellRing, keywords: ['channels', 'webhook', 'smtp', 'qq_admin'] },
    ],
  },
  {
    id: 'system',
    label: '系统运维',
    defaultPath: '/system/updates',
    icon: ShieldCheck,
    items: [
      { path: '/system/updates', label: '在线更新', shortLabel: '更新', icon: RefreshCw, keywords: ['update', 'diff', 'git', '回滚', '版本'] },
      { path: '/system/backups', label: '备份与恢复', shortLabel: '备份', icon: Archive, keywords: ['backup', 'restore', 'dry-run', 'aliyun', 'webdav'] },
      { path: '/system/plugins', label: '插件与诊断', shortLabel: '插件', icon: PlugZap, keywords: ['plugins', 'reflection', 'diagnostics', '诊断包'] },
      { path: '/system/security', label: '账号与安全', shortLabel: '安全', icon: ShieldCheck, keywords: ['security', 'password', 'totp', '2fa'] },
    ],
  },
];

export const ALL_NAV_ITEMS: Array<NavSubItem & { domainLabel: string }> = NAV_DOMAINS.flatMap(d =>
  d.items.map(it => ({ ...it, domainLabel: d.label })),
);
