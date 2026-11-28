import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import {
  clearCustomWallpaperBlob,
  compressImageToWebP,
  loadCustomWallpaperBlob,
  saveCustomWallpaperBlob,
} from '@/lib/wallpaperDb';

export type ThemeMode = 'light' | 'dark' | 'system';
export type AccentKey = 'ocean' | 'sakura' | 'mint' | 'starlight' | 'peach';
export type WallpaperPresetKey = 'none' | 'ocean-fish' | 'sakura-desk' | 'summer-soda' | 'star-sea' | 'cat-cafe' | 'custom-idb' | 'custom-url';

export interface AccentMeta {
  key: AccentKey;
  label: string;
  lightHex: string;
  darkHex: string;
}

export const ACCENT_PRESETS: AccentMeta[] = [
  { key: 'ocean', label: '回声海蓝', lightHex: '#0284C7', darkHex: '#38BDF8' },
  { key: 'sakura', label: '樱花气泡粉', lightHex: '#DB2777', darkHex: '#F472B6' },
  { key: 'mint', label: '薄荷抹茶绿', lightHex: '#0D9488', darkHex: '#2DD4BF' },
  { key: 'starlight', label: '香芋星雾紫', lightHex: '#7C3AED', darkHex: '#A78BFA' },
  { key: 'peach', label: '蜜桃奶酪橘', lightHex: '#C2410C', darkHex: '#FB923C' },
];

export interface WallpaperPresetMeta {
  key: Exclude<WallpaperPresetKey, 'none' | 'custom-idb' | 'custom-url'>;
  name: string;
  mood: string;
  recommendedAccent: AccentKey;
  recommendedDark?: boolean;
  fullUrl: string;
  thumbUrl: string;
}

export const WALLPAPER_PRESETS: WallpaperPresetMeta[] = [
  {
    key: 'ocean-fish',
    name: '海风小鱼',
    mood: '晴空海面 · 治愈系',
    recommendedAccent: 'ocean',
    fullUrl: '/static/wallpapers/ocean-fish.webp',
    thumbUrl: '/static/wallpapers/thumb-ocean-fish.webp',
  },
  {
    key: 'sakura-desk',
    name: '樱落书桌',
    mood: '柔光樱花 · 轻甜系',
    recommendedAccent: 'sakura',
    fullUrl: '/static/wallpapers/sakura-desk.webp',
    thumbUrl: '/static/wallpapers/thumb-sakura-desk.webp',
  },
  {
    key: 'summer-soda',
    name: '夏日汽水',
    mood: '青空云海 · 清爽系',
    recommendedAccent: 'mint',
    fullUrl: '/static/wallpapers/summer-soda.webp',
    thumbUrl: '/static/wallpapers/thumb-summer-soda.webp',
  },
  {
    key: 'star-sea',
    name: '星海观测',
    mood: '静谧夜空 · 暗色绝配',
    recommendedAccent: 'starlight',
    recommendedDark: true,
    fullUrl: '/static/wallpapers/star-sea.webp',
    thumbUrl: '/static/wallpapers/thumb-star-sea.webp',
  },
  {
    key: 'cat-cafe',
    name: '午后猫咖',
    mood: '暖光角落 · 治愈系',
    recommendedAccent: 'peach',
    fullUrl: '/static/wallpapers/cat-cafe.webp',
    thumbUrl: '/static/wallpapers/thumb-cat-cafe.webp',
  },
];

export const FOCAL_GRID = [
  '0% 0%', '50% 0%', '100% 0%',
  '0% 50%', '50% 50%', '100% 50%',
  '0% 100%', '50% 100%', '100% 100%',
] as const;

export interface AppearanceConfig {
  mode: ThemeMode;
  accent: AccentKey;
  autoFollowWallpaperAccent: boolean;
  wallpaper: WallpaperPresetKey;
  customUrl: string;
  focalPoint: string;
  glassOpacity: number;
  glassBlur: 0 | 8 | 16 | 24;
  scrimOpacity: number;
}

const STORAGE_KEY = 'echosea_appearance_v1';

function getDefaultConfig(): AppearanceConfig {
  const isMobile = typeof window !== 'undefined' && window.innerWidth < 768;
  return {
    mode: 'system',
    accent: 'ocean',
    autoFollowWallpaperAccent: true,
    wallpaper: 'none',
    customUrl: '',
    focalPoint: '50% 50%',
    glassOpacity: 84,
    glassBlur: isMobile ? 8 : 16,
    scrimOpacity: 52,
  };
}

function readStoredConfig(): AppearanceConfig {
  const def = getDefaultConfig();
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return def;
    const parsed = JSON.parse(raw) as Partial<AppearanceConfig>;
    return { ...def, ...parsed };
  } catch {
    return def;
  }
}

interface AppearanceContextValue {
  config: AppearanceConfig;
  resolvedDark: boolean;
  activeWallpaperUrl: string | null;
  updateConfig: (patch: Partial<AppearanceConfig>) => void;
  selectPresetWallpaper: (key: WallpaperPresetKey) => void;
  uploadCustomWallpaper: (file: File) => Promise<{ sizeKb: number }>;
  clearCustomWallpaper: () => Promise<void>;
  resetAppearance: () => Promise<void>;
}

const AppearanceContext = createContext<AppearanceContextValue | null>(null);

export function AppearanceProvider({ children }: { children: React.ReactNode }) {
  const [config, setConfig] = useState<AppearanceConfig>(readStoredConfig);
  const [systemDark, setSystemDark] = useState<boolean>(() =>
    typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(prefers-color-scheme: dark)').matches
      : false,
  );
  const [customBlobUrl, setCustomBlobUrl] = useState<string | null>(null);

  useEffect(() => {
    if (!window.matchMedia) return;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = (e: MediaQueryListEvent) => setSystemDark(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  const resolvedDark = config.mode === 'dark' || (config.mode === 'system' && systemDark);

  // Load IndexedDB blob if selected
  useEffect(() => {
    let revoked = false;
    let currentUrl: string | null = null;
    if (config.wallpaper !== 'custom-idb') {
      setCustomBlobUrl(null);
      return;
    }
    loadCustomWallpaperBlob()
      .then(blob => {
        if (revoked || !blob) return;
        currentUrl = URL.createObjectURL(blob);
        setCustomBlobUrl(currentUrl);
      })
      .catch(() => setCustomBlobUrl(null));
    return () => {
      revoked = true;
      if (currentUrl) URL.revokeObjectURL(currentUrl);
    };
  }, [config.wallpaper]);

  // Apply CSS variables + persist to localStorage
  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle('dark', resolvedDark);
    root.dataset.accent = config.accent;

    const minOpacity = resolvedDark ? 68 : 72;
    const safeOpacity = Math.max(minOpacity, Math.min(100, config.glassOpacity));
    const minScrim = resolvedDark ? 55 : 35;
    const maxScrim = resolvedDark ? 85 : 75;
    const safeScrim = Math.max(minScrim, Math.min(maxScrim, config.scrimOpacity));

    root.style.setProperty('--glass-opacity', String(safeOpacity / 100));
    root.style.setProperty('--glass-blur', `${config.glassBlur}px`);
    root.style.setProperty('--scrim-opacity', String(safeScrim / 100));
    root.style.setProperty('--wp-pos', config.focalPoint || '50% 50%');

    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
    } catch {
      // ignore quota errors
    }
  }, [config, resolvedDark]);

  const activeWallpaperUrl = useMemo(() => {
    if (config.wallpaper === 'none') return null;
    if (config.wallpaper === 'custom-idb') return customBlobUrl;
    if (config.wallpaper === 'custom-url') return config.customUrl.trim() || null;
    const preset = WALLPAPER_PRESETS.find(p => p.key === config.wallpaper);
    return preset ? preset.fullUrl : null;
  }, [config.wallpaper, config.customUrl, customBlobUrl]);

  const updateConfig = useCallback((patch: Partial<AppearanceConfig>) => {
    setConfig(prev => ({ ...prev, ...patch }));
  }, []);

  const selectPresetWallpaper = useCallback((key: WallpaperPresetKey) => {
    setConfig(prev => {
      const next: AppearanceConfig = { ...prev, wallpaper: key };
      if (prev.autoFollowWallpaperAccent && key !== 'none' && key !== 'custom-idb' && key !== 'custom-url') {
        const meta = WALLPAPER_PRESETS.find(p => p.key === key);
        if (meta) {
          next.accent = meta.recommendedAccent;
        }
      }
      return next;
    });
  }, []);

  const uploadCustomWallpaper = useCallback(async (file: File) => {
    const compressed = await compressImageToWebP(file, 1920, 0.82);
    await saveCustomWallpaperBlob(compressed);
    const url = URL.createObjectURL(compressed);
    setCustomBlobUrl(prev => {
      if (prev) URL.revokeObjectURL(prev);
      return url;
    });
    setConfig(prev => ({ ...prev, wallpaper: 'custom-idb' }));
    return { sizeKb: Math.max(1, Math.round(compressed.size / 1024)) };
  }, []);

  const clearCustomWallpaper = useCallback(async () => {
    await clearCustomWallpaperBlob();
    setCustomBlobUrl(prev => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setConfig(prev => (prev.wallpaper === 'custom-idb' ? { ...prev, wallpaper: 'none' } : prev));
  }, []);

  const resetAppearance = useCallback(async () => {
    await clearCustomWallpaperBlob().catch(() => {});
    setCustomBlobUrl(null);
    setConfig(getDefaultConfig());
  }, []);

  return (
    <AppearanceContext.Provider
      value={{
        config,
        resolvedDark,
        activeWallpaperUrl,
        updateConfig,
        selectPresetWallpaper,
        uploadCustomWallpaper,
        clearCustomWallpaper,
        resetAppearance,
      }}
    >
      {children}
    </AppearanceContext.Provider>
  );
}

export function useAppearance() {
  const ctx = useContext(AppearanceContext);
  if (!ctx) throw new Error('useAppearance must be used inside AppearanceProvider');
  return ctx;
}
