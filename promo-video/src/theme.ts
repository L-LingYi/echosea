export const THEME = {
  bgDeep: '#040814',
  bgSurface: '#0B1220',
  bgCard: 'rgba(13, 23, 42, 0.72)',
  bgCardStrong: 'rgba(15, 27, 48, 0.86)',
  cyan: '#38BDF8',
  aqua: '#22D3EE',
  emerald: '#10B981',
  indigo: '#818CF8',
  amber: '#F59E0B',
  rose: '#F43F5E',
  textPrimary: '#F8FAFC',
  textSecondary: '#94A3B8',
  textMuted: '#64748B',
  borderGlass: 'rgba(148, 163, 184, 0.16)',
  borderCyan: 'rgba(56, 189, 248, 0.38)',
  fontFamily:
    '"PingFang SC", "Microsoft YaHei", "Noto Sans SC", "Segoe UI", system-ui, -apple-system, sans-serif',
  monoFamily:
    '"JetBrains Mono", "Cascadia Code", "Fira Code", Consolas, monospace',
};

export const SPRING_SMOOTH = {
  damping: 22,
  stiffness: 120,
  mass: 0.9,
};

export const SPRING_SNAPPY = {
  damping: 18,
  stiffness: 180,
  mass: 0.75,
};

export function hash01(seed: number): number {
  const x = Math.sin(seed * 12.9898 + 78.233) * 43758.5453;
  return x - Math.floor(x);
}
