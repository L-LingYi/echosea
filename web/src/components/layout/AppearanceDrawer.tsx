import React, { useRef, useState } from 'react';
import { Check, ImagePlus, Monitor, Moon, RotateCcw, Sun, Trash2, Upload } from 'lucide-react';
import * as SwitchPrimitive from '@radix-ui/react-switch';
import * as SliderPrimitive from '@radix-ui/react-slider';
import { toast } from 'sonner';
import {
  ACCENT_PRESETS,
  FOCAL_GRID,
  WALLPAPER_PRESETS,
  useAppearance,
  type ThemeMode,
} from '@/contexts/AppearanceContext';
import { SlideOverSheet } from '@/components/ui/Overlays';
import { Button } from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/FormControls';
import { cn, safeExternalUrl } from '@/lib/utils';

export function AppearanceDrawer({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
}) {
  const {
    config,
    resolvedDark,
    updateConfig,
    selectPresetWallpaper,
    uploadCustomWallpaper,
    clearCustomWallpaper,
    resetAppearance,
  } = useAppearance();
  const [urlDraft, setUrlDraft] = useState(config.customUrl || '');
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const minGlassOpacity = resolvedDark ? 68 : 72;
  const minScrim = resolvedDark ? 55 : 35;
  const maxScrim = resolvedDark ? 85 : 75;

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setUploading(true);
    try {
      const { sizeKb } = await uploadCustomWallpaper(file);
      toast.success(`自定义壁纸已压缩为 WebP (${sizeKb} KB) 并存入浏览器 IndexedDB`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '壁纸处理失败');
    } finally {
      setUploading(false);
    }
  };

  const handleApplyUrl = () => {
    const safe = safeExternalUrl(urlDraft.trim());
    if (!safe) {
      toast.error('请输入有效的 http:// 或 https:// 图片地址');
      return;
    }
    updateConfig({ customUrl: safe, wallpaper: 'custom-url' });
    toast.success('已应用外链壁纸');
  };

  return (
    <SlideOverSheet
      open={open}
      onOpenChange={onOpenChange}
      title="外观与壁纸设置"
      description="所有参数实时预览生效，自定义壁纸纯本地压缩存浏览器，零服务器负载"
    >
      <div className="space-y-6">
        {/* 1. Theme Mode */}
        <section className="space-y-2.5">
          <div className="text-xs font-semibold text-[var(--text-primary)]">显示模式</div>
          <div className="grid grid-cols-3 gap-2">
            {(
              [
                ['light', '浅色', Sun],
                ['dark', '深色', Moon],
                ['system', '跟随系统', Monitor],
              ] as Array<[ThemeMode, string, React.ComponentType<{ className?: string }>]>
            ).map(([key, label, Icon]) => {
              const active = config.mode === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => updateConfig({ mode: key })}
                  className={cn(
                    'flex items-center justify-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-medium transition-colors cursor-pointer min-h-[40px]',
                    active
                      ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                      : 'border-[var(--border-subtle)] text-[var(--text-secondary)] hover:bg-black/5 dark:hover:bg-white/5',
                  )}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {label}
                </button>
              );
            })}
          </div>
        </section>

        {/* 2. Accent Presets */}
        <section className="space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold text-[var(--text-primary)]">主题强调色</span>
            <label className="flex items-center gap-2 text-[11.5px] text-[var(--text-muted)] cursor-pointer">
              <span>切换壁纸自动配色</span>
              <SwitchPrimitive.Root
                checked={config.autoFollowWallpaperAccent}
                onCheckedChange={checked => updateConfig({ autoFollowWallpaperAccent: checked })}
                className="relative h-5 w-9 rounded-full bg-black/15 dark:bg-white/20 data-[state=checked]:bg-[var(--accent)] transition-colors cursor-pointer"
              >
                <SwitchPrimitive.Thumb className="block h-4 w-4 translate-x-0.5 rounded-full bg-white shadow transition-transform data-[state=checked]:translate-x-4" />
              </SwitchPrimitive.Root>
            </label>
          </div>
          <div className="grid grid-cols-5 gap-2">
            {ACCENT_PRESETS.map(preset => {
              const active = config.accent === preset.key;
              const hex = resolvedDark ? preset.darkHex : preset.lightHex;
              return (
                <button
                  key={preset.key}
                  type="button"
                  onClick={() => updateConfig({ accent: preset.key })}
                  className={cn(
                    'flex flex-col items-center gap-1.5 rounded-xl border p-2 text-center transition-all cursor-pointer',
                    active
                      ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                      : 'border-[var(--border-subtle)] hover:border-[var(--border-strong)]',
                  )}
                >
                  <span
                    className="flex h-6 w-6 items-center justify-center rounded-full text-white shadow-xs"
                    style={{ backgroundColor: hex }}
                  >
                    {active && <Check className="h-3.5 w-3.5" />}
                  </span>
                  <span className="text-[11px] leading-tight text-[var(--text-secondary)]">
                    {preset.label}
                  </span>
                </button>
              );
            })}
          </div>
        </section>

        {/* 3. Anime Wallpapers + Pure None */}
        <section className="space-y-2.5">
          <div className="text-xs font-semibold text-[var(--text-primary)]">
            二次元预设壁纸库（按需懒加载 WebP）
          </div>
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
            <button
              type="button"
              onClick={() => selectPresetWallpaper('none')}
              className={cn(
                'flex h-24 flex-col items-center justify-center rounded-xl border p-2 text-center cursor-pointer transition-all',
                config.wallpaper === 'none'
                  ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                  : 'border-[var(--border-subtle)] text-[var(--text-secondary)] hover:border-[var(--border-strong)]',
              )}
            >
              <span className="text-xs font-semibold">纯净无壁纸</span>
              <span className="mt-1 text-[11px] text-[var(--text-muted)]">默认极简背景</span>
            </button>
            {WALLPAPER_PRESETS.map(wp => {
              const active = config.wallpaper === wp.key;
              return (
                <button
                  key={wp.key}
                  type="button"
                  onClick={() => selectPresetWallpaper(wp.key)}
                  className={cn(
                    'group relative h-24 overflow-hidden rounded-xl border text-left cursor-pointer transition-all',
                    active
                      ? 'border-2 border-[var(--accent)] ring-2 ring-[var(--accent-soft)]'
                      : 'border-[var(--border-subtle)] hover:border-[var(--border-strong)]',
                  )}
                >
                  <img
                    src={wp.thumbUrl}
                    alt={wp.name}
                    loading="lazy"
                    className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-105"
                  />
                  <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/80 via-black/45 to-transparent px-2 py-1.5 text-white">
                    <div className="flex items-center justify-between text-[11.5px] font-semibold">
                      <span>{wp.name}</span>
                      {active && <Check className="h-3.5 w-3.5 text-sky-300" />}
                    </div>
                    <div className="text-[10px] text-white/80">{wp.mood}</div>
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        {/* 4. Custom Upload & External URL */}
        <section className="space-y-3 rounded-xl border border-[var(--border-subtle)] p-3.5">
          <div className="text-xs font-semibold text-[var(--text-primary)]">自定义壁纸</div>
          <div className="flex flex-wrap gap-2">
            <input
              ref={fileRef}
              type="file"
              accept="image/*"
              className="hidden"
              onChange={handleFileChange}
            />
            <Button
              size="sm"
              variant="secondary"
              loading={uploading}
              onClick={() => fileRef.current?.click()}
            >
              <Upload className="h-3.5 w-3.5" />
              本地上传（压缩存浏览器）
            </Button>
            {config.wallpaper === 'custom-idb' && (
              <Button size="sm" variant="danger" onClick={clearCustomWallpaper}>
                <Trash2 className="h-3.5 w-3.5" />
                清除本地壁纸
              </Button>
            )}
          </div>
          <Field label="或使用外部图片 URL">
            <div className="flex gap-2">
              <Input
                value={urlDraft}
                onChange={e => setUrlDraft(e.target.value)}
                placeholder="https://example.com/anime-bg.webp"
              />
              <Button size="sm" variant="outline" onClick={handleApplyUrl}>
                <ImagePlus className="h-3.5 w-3.5" />
                应用
              </Button>
            </div>
          </Field>
        </section>

        {/* 5. 9-Grid Focal Point + Glass Sliders */}
        <section className="space-y-4">
          <div className="flex items-center justify-between gap-4">
            <div>
              <div className="text-xs font-semibold text-[var(--text-primary)]">壁纸焦点定位（九宫格）</div>
              <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">防止竖屏手机裁剪主角或主体视线</p>
            </div>
            <div className="grid grid-cols-3 gap-1 rounded-lg border border-[var(--border-subtle)] p-1">
              {FOCAL_GRID.map(pos => {
                const active = config.focalPoint === pos;
                return (
                  <button
                    key={pos}
                    type="button"
                    aria-label={`焦点 ${pos}`}
                    onClick={() => updateConfig({ focalPoint: pos })}
                    className={cn(
                      'h-5 w-5 rounded cursor-pointer transition-colors',
                      active
                        ? 'bg-[var(--accent)]'
                        : 'bg-black/10 dark:bg-white/15 hover:bg-[var(--accent-soft)]',
                    )}
                  />
                );
              })}
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium text-[var(--text-primary)]">玻璃面板不透明度</span>
              <span className="font-mono text-[var(--text-muted)]">
                {Math.max(minGlassOpacity, config.glassOpacity)}%（安全下限 {minGlassOpacity}%）
              </span>
            </div>
            <SliderPrimitive.Root
              min={minGlassOpacity}
              max={100}
              step={1}
              value={[Math.max(minGlassOpacity, config.glassOpacity)]}
              onValueChange={([v]) => updateConfig({ glassOpacity: v })}
              className="relative flex h-5 w-full touch-none items-center select-none"
            >
              <SliderPrimitive.Track className="relative h-1.5 w-full grow rounded-full bg-black/15 dark:bg-white/20">
                <SliderPrimitive.Range className="absolute h-full rounded-full bg-[var(--accent)]" />
              </SliderPrimitive.Track>
              <SliderPrimitive.Thumb className="block h-4 w-4 rounded-full border-2 border-[var(--accent)] bg-white shadow cursor-pointer" />
            </SliderPrimitive.Root>
          </div>

          <div className="space-y-2">
            <div className="text-xs font-medium text-[var(--text-primary)]">毛玻璃模糊强度 (Blur)</div>
            <div className="grid grid-cols-4 gap-2">
              {([0, 8, 16, 24] as const).map(px => (
                <button
                  key={px}
                  type="button"
                  onClick={() => updateConfig({ glassBlur: px })}
                  className={cn(
                    'rounded-lg border py-1.5 font-mono text-xs cursor-pointer transition-colors',
                    config.glassBlur === px
                      ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)] font-semibold'
                      : 'border-[var(--border-subtle)] text-[var(--text-secondary)]',
                  )}
                >
                  {px}px
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium text-[var(--text-primary)]">壁纸背景遮罩强度</span>
              <span className="font-mono text-[var(--text-muted)]">
                {Math.min(maxScrim, Math.max(minScrim, config.scrimOpacity))}%
              </span>
            </div>
            <SliderPrimitive.Root
              min={minScrim}
              max={maxScrim}
              step={1}
              value={[Math.min(maxScrim, Math.max(minScrim, config.scrimOpacity))]}
              onValueChange={([v]) => updateConfig({ scrimOpacity: v })}
              className="relative flex h-5 w-full touch-none items-center select-none"
            >
              <SliderPrimitive.Track className="relative h-1.5 w-full grow rounded-full bg-black/15 dark:bg-white/20">
                <SliderPrimitive.Range className="absolute h-full rounded-full bg-[var(--accent)]" />
              </SliderPrimitive.Track>
              <SliderPrimitive.Thumb className="block h-4 w-4 rounded-full border-2 border-[var(--accent)] bg-white shadow cursor-pointer" />
            </SliderPrimitive.Root>
          </div>
        </section>

        <div className="flex items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-4">
          <Button variant="outline" size="sm" onClick={() => { resetAppearance(); toast.success('已恢复默认外观设置'); }}>
            <RotateCcw className="h-3.5 w-3.5" />
            恢复默认设置
          </Button>
          <Button variant="primary" size="sm" onClick={() => onOpenChange(false)}>
            完成
          </Button>
        </div>
      </div>
    </SlideOverSheet>
  );
}
