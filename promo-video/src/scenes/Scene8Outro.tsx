import React from 'react';
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { ArrowDown, CheckCircle2, Github, Terminal } from 'lucide-react';
import { EchoSeaLogo } from '../components/EchoSeaLogo';
import { GlassCard } from '../components/GlassCard';
import { SPRING_SMOOTH, SPRING_SNAPPY, THEME } from '../theme';

const COMMAND = 'docker compose up -d --build';

export const Scene8Outro: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const typedChars = Math.min(
    COMMAND.length,
    Math.floor(Math.max(0, frame - 18) / 1.8)
  );

  // Phase 1 (0..255): Terminal quick deploy card
  const terminalOpacity = interpolate(frame, [215, 260], [1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const terminalScale = interpolate(frame, [215, 260], [1, 0.92], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  // Phase 2 (245+): Grand Finale + Video Description CTA
  const finaleSpring = spring({
    frame: Math.max(0, frame - 240),
    fps,
    config: SPRING_SMOOTH,
  });

  const ctaSpring = spring({
    frame: Math.max(0, frame - 315),
    fps,
    config: SPRING_SNAPPY,
  });

  const bounceY = Math.sin(frame * 0.14) * 5;

  const services = [
    { name: 'echosea-core', detail: '85 MiB RAM · Ready', delay: 80 },
    { name: 'postgres-17 + pgvector', detail: 'Consciousness Sea Online', delay: 105 },
    { name: 'redis-7 + snowluma', detail: 'OneBot v11 Gatekeeper Active', delay: 130 },
  ];

  return (
    <AbsoluteFill
      style={{
        fontFamily: THEME.fontFamily,
        alignItems: 'center',
        justifyContent: 'center',
      }}
    >
      {/* Phase 1: Quick Deploy Terminal */}
      {frame < 270 && (
        <div
          style={{
            position: 'absolute',
            opacity: terminalOpacity,
            transform: `scale(${terminalScale})`,
            width: 980,
          }}
        >
          <GlassCard delay={6} accentColor={THEME.emerald} style={{ padding: 36 }}>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                paddingBottom: 18,
                borderBottom: '1px solid rgba(148, 163, 184, 0.16)',
                marginBottom: 24,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <Terminal size={22} color={THEME.emerald} />
                <span style={{ fontSize: 22, fontWeight: 700, color: THEME.textPrimary }}>
                  单核 2G 云端容器 · 一条命令启航
                </span>
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                {['#EF4444', '#F59E0B', '#10B981'].map((c) => (
                  <span
                    key={c}
                    style={{ width: 12, height: 12, borderRadius: '50%', background: c }}
                  />
                ))}
              </div>
            </div>

            <div
              style={{
                fontFamily: THEME.monoFamily,
                fontSize: 30,
                color: THEME.cyan,
                marginBottom: 24,
              }}
            >
              <span style={{ color: THEME.emerald }}>$ </span>
              {COMMAND.slice(0, typedChars)}
              <span style={{ opacity: frame % 24 < 12 ? 1 : 0, color: '#FFFFFF' }}>
                _
              </span>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              {services.map((svc) => {
                const s = spring({
                  frame: Math.max(0, frame - svc.delay),
                  fps,
                  config: SPRING_SNAPPY,
                });
                return (
                  <div
                    key={svc.name}
                    style={{
                      opacity: s,
                      transform: `translateX(${interpolate(s, [0, 1], [-18, 0])}px)`,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '12px 18px',
                      borderRadius: 12,
                      background: 'rgba(16, 185, 129, 0.1)',
                      border: '1px solid rgba(16, 185, 129, 0.25)',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                      <CheckCircle2 size={20} color={THEME.emerald} />
                      <span
                        style={{
                          fontFamily: THEME.monoFamily,
                          fontSize: 21,
                          color: THEME.textPrimary,
                          fontWeight: 600,
                        }}
                      >
                        {svc.name}
                      </span>
                    </div>
                    <span style={{ fontSize: 18, color: '#6EE7B7' }}>{svc.detail}</span>
                  </div>
                );
              })}
            </div>
          </GlassCard>
        </div>
      )}

      {/* Phase 2: Grand Brand Finale + Description CTA */}
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          gap: 20,
          opacity: finaleSpring,
          transform: `scale(${interpolate(finaleSpring, [0, 1], [0.9, 1])})`,
        }}
      >
        <EchoSeaLogo size={142} delay={242} />

        <div
          style={{
            fontSize: 84,
            fontWeight: 800,
            letterSpacing: '0.06em',
            background:
              'linear-gradient(125deg, #FFFFFF 15%, #7DD3FC 55%, #22D3EE 80%, #10B981 100%)',
            WebkitBackgroundClip: 'text',
            WebkitTextFillColor: 'transparent',
          }}
        >
          EchoSea · 回声海
        </div>

        <div
          style={{
            fontSize: 36,
            fontWeight: 600,
            color: '#E2E8F0',
            letterSpacing: '0.12em',
          }}
        >
          让每一次回响，都有温度
        </div>

        {/* Video Description Open-Source CTA Pill */}
        <div
          style={{
            opacity: ctaSpring,
            transform: `translateY(${interpolate(ctaSpring, [0, 1], [24, 0])}px)`,
            display: 'flex',
            alignItems: 'center',
            gap: 16,
            marginTop: 10,
            padding: '16px 34px',
            borderRadius: 999,
            background:
              'linear-gradient(135deg, rgba(14, 116, 144, 0.55), rgba(16, 185, 129, 0.35))',
            border: '1.5px solid rgba(56, 189, 248, 0.6)',
            boxShadow: '0 16px 40px rgba(56, 189, 248, 0.25)',
          }}
        >
          <Github size={26} color="#FFFFFF" />
          <span style={{ fontSize: 25, fontWeight: 700, color: '#FFFFFF' }}>
            项目开源地址与完整部署文档已贴在视频简介中 · 欢迎 Star 体验
          </span>
          <div style={{ transform: `translateY(${bounceY}px)`, display: 'flex' }}>
            <ArrowDown size={26} color={THEME.aqua} />
          </div>
        </div>

        <div style={{ display: 'flex', gap: 16, marginTop: 8 }}>
          {['MIT Open Source', 'v2.3.9', '85 MiB RAM · SnowLuma OneBot v11'].map(
            (tag) => (
              <span
                key={tag}
                style={{
                  padding: '8px 20px',
                  borderRadius: 999,
                  background: 'rgba(15, 27, 48, 0.78)',
                  border: '1px solid rgba(56, 189, 248, 0.3)',
                  color: THEME.cyan,
                  fontSize: 18,
                  fontWeight: 600,
                }}
              >
                {tag}
              </span>
            )
          )}
        </div>
      </div>
    </AbsoluteFill>
  );
};
