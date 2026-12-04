import React from 'react';
import {
  AbsoluteFill,
  Img,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { Cpu, Database, LayoutDashboard } from 'lucide-react';
import { SPRING_SMOOTH, THEME } from '../theme';

const CONSOLE_SLIDES = [
  {
    src: 'screenshots/overview.png',
    badge: '运行观测概览',
    caption: '实时聚合 Token 消耗、Prompt Cache 命中率、TTFT 延迟与门卫分层决策分布',
    icon: LayoutDashboard,
    color: THEME.cyan,
  },
  {
    src: 'screenshots/models.png',
    badge: '模型总控中心',
    caption: '6 大能力槽位分流路由 · HTTP 429/402 自动熔断冷却与半开自愈 · AES-256-GCM 加密存库',
    icon: Cpu,
    color: THEME.emerald,
  },
  {
    src: 'screenshots/memory-sea.png',
    badge: '意识海与记忆管理',
    caption: 'L5 情绪基线与 L4 熟人画像透明可视 · 群聊 / 私聊半隔离与一键连根忘却清理',
    icon: Database,
    color: THEME.indigo,
  },
];

export const Scene7Console: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const headerSpring = spring({ frame, fps, config: SPRING_SMOOTH });
  const stageSpring = spring({
    frame: Math.max(0, frame - 14),
    fps,
    config: SPRING_SMOOTH,
  });

  const segmentLen = Math.max(1, durationInFrames / 3);
  const currentIdx = Math.min(2, Math.floor(frame / segmentLen));
  const localFrame = frame - currentIdx * segmentLen;

  const rotateY = interpolate(frame, [0, durationInFrames], [-5.5, 5.5]);
  const rotateX = interpolate(frame, [0, durationInFrames], [4, 1.5]);
  const kenBurnsScale = interpolate(localFrame, [0, segmentLen], [1.0, 1.055], {
    extrapolateRight: 'clamp',
  });
  const sweepPos = interpolate((frame % 180) / 180, [0, 1], [-40, 140]);

  const activeSlide = CONSOLE_SLIDES[currentIdx];
  const ActiveIcon = activeSlide.icon;

  return (
    <AbsoluteFill
      style={{
        fontFamily: THEME.fontFamily,
        padding: '76px 90px 110px',
        justifyContent: 'space-between',
        alignItems: 'center',
      }}
    >
      {/* Top header + Slide Pills */}
      <div
        style={{
          width: '100%',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          opacity: headerSpring,
          transform: `translateY(${interpolate(headerSpring, [0, 1], [-14, 0])}px)`,
        }}
      >
        <div>
          <div
            style={{
              fontSize: 18,
              fontWeight: 600,
              letterSpacing: '0.1em',
              color: activeSlide.color,
              marginBottom: 4,
            }}
          >
            FULL-LINK WEBUI CONSOLE · 全链路云端运维控制台
          </div>
          <div style={{ fontSize: 42, fontWeight: 800, color: THEME.textPrimary }}>
            {activeSlide.badge}
          </div>
        </div>

        <div style={{ display: 'flex', gap: 12 }}>
          {CONSOLE_SLIDES.map((s, idx) => {
            const isActive = idx === currentIdx;
            const Icon = s.icon;
            return (
              <div
                key={s.badge}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 10,
                  padding: '9px 18px',
                  borderRadius: 14,
                  background: isActive ? `${s.color}22` : 'rgba(13, 23, 42, 0.65)',
                  border: `1px solid ${isActive ? s.color : THEME.borderGlass}`,
                  color: isActive ? THEME.textPrimary : THEME.textSecondary,
                  fontSize: 17,
                  fontWeight: isActive ? 700 : 500,
                }}
              >
                <Icon size={17} color={isActive ? s.color : THEME.textMuted} />
                {s.badge}
              </div>
            );
          })}
        </div>
      </div>

      {/* 3D Perspective Display Frame */}
      <div
        style={{
          width: 1240,
          height: 645,
          perspective: 1500,
          opacity: stageSpring,
          transform: `scale(${interpolate(stageSpring, [0, 1], [0.92, 1])})`,
        }}
      >
        <div
          style={{
            position: 'relative',
            width: '100%',
            height: '100%',
            borderRadius: 24,
            padding: 10,
            background:
              'linear-gradient(145deg, rgba(56, 189, 248, 0.32), rgba(15, 23, 42, 0.9), rgba(16, 185, 129, 0.24))',
            boxShadow: `0 40px 100px rgba(0, 0, 0, 0.78), 0 0 60px ${activeSlide.color}26`,
            transform: `rotateX(${rotateX}deg) rotateY(${rotateY}deg)`,
            overflow: 'hidden',
          }}
        >
          <div
            style={{
              position: 'relative',
              width: '100%',
              height: '100%',
              borderRadius: 16,
              overflow: 'hidden',
              background: '#080F1E',
            }}
          >
            {CONSOLE_SLIDES.map((slide, idx) => {
              const isCurrent = idx === currentIdx;
              const slideOpacity = isCurrent
                ? interpolate(localFrame, [0, 18], [0, 1], { extrapolateRight: 'clamp' })
                : 0;
              return (
                <Img
                  key={slide.src}
                  src={staticFile(slide.src)}
                  style={{
                    position: 'absolute',
                    inset: 0,
                    width: '100%',
                    height: '100%',
                    objectFit: 'cover',
                    objectPosition: 'top center',
                    opacity: slideOpacity,
                    transform: isCurrent ? `scale(${kenBurnsScale})` : 'scale(1)',
                  }}
                />
              );
            })}

            {/* Specular diagonal sweep */}
            <div
              style={{
                position: 'absolute',
                inset: 0,
                background: `linear-gradient(115deg, transparent ${sweepPos - 18}%, rgba(255,255,255,0.09) ${sweepPos}%, transparent ${sweepPos + 18}%)`,
                pointerEvents: 'none',
              }}
            />
          </div>
        </div>
      </div>

      {/* Bottom caption pill */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 12,
          padding: '9px 24px',
          borderRadius: 999,
          background: 'rgba(13, 23, 42, 0.84)',
          border: `1px solid ${activeSlide.color}44`,
          marginBottom: 8,
        }}
      >
        <ActiveIcon size={19} color={activeSlide.color} />
        <span style={{ fontSize: 19, color: '#E2E8F0', fontWeight: 500 }}>
          {activeSlide.caption}
        </span>
      </div>
    </AbsoluteFill>
  );
};
