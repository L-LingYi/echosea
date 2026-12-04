import React from 'react';
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { Cpu, Radio, Sparkles, XCircle } from 'lucide-react';
import { EchoSeaLogo } from '../components/EchoSeaLogo';
import { SPRING_SMOOTH, SPRING_SNAPPY, THEME } from '../theme';

const PAIN_BUBBLES = [
  { text: '「作为一个AI，我非常理解你的感受…」', tag: '满屏 AI 味', x: -390, y: -145, delay: 18 },
  { text: '「6666」「哈哈哈哈」疯狂刷屏抢话', tag: '毫无分寸', x: 370, y: -110, delay: 44 },
  { text: '刚聊过的事，下一小时彻底失忆', tag: '聊完就忘', x: -20, y: 155, delay: 72 },
];

const STAT_PILLS = [
  { icon: Cpu, label: '单核 2G 稳定运行', color: THEME.cyan },
  { icon: Sparkles, label: '核心常驻仅 85 MiB', color: THEME.emerald },
  { icon: Radio, label: '24/7 云端拟人陪伴', color: THEME.indigo },
];

export const Scene1Intro: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  // Phase 1 (0..310): Pain points appear and shatter away around f=260..325
  const painGroupOpacity = interpolate(frame, [255, 315], [1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const painGroupScale = interpolate(frame, [255, 315], [1, 1.12], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const painFilterBlur = interpolate(frame, [265, 315], [0, 12], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  // Phase 2 (295+): EchoSea hero reveal
  const heroStart = 295;
  const brandSpring = spring({
    frame: Math.max(0, frame - (heroStart + 25)),
    fps,
    config: SPRING_SMOOTH,
  });
  const subtitleSpring = spring({
    frame: Math.max(0, frame - (heroStart + 65)),
    fps,
    config: SPRING_SMOOTH,
  });

  const ringExpand = interpolate(frame, [heroStart + 10, heroStart + 160], [0.4, 1.4], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const ringOpacity = interpolate(
    frame,
    [heroStart + 10, heroStart + 55, heroStart + 350],
    [0, 0.36, 0.16],
    { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
  );

  return (
    <AbsoluteFill
      style={{
        fontFamily: THEME.fontFamily,
        alignItems: 'center',
        justifyContent: 'center',
      }}
    >
      {/* Phase 1: Pain-point cliché cards that shatter away */}
      {frame < 330 && (
        <div
          style={{
            position: 'absolute',
            inset: 0,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            opacity: painGroupOpacity,
            transform: `scale(${painGroupScale})`,
            filter: `blur(${painFilterBlur}px)`,
          }}
        >
          <div
            style={{
              position: 'absolute',
              top: 155,
              fontSize: 44,
              fontWeight: 700,
              color: THEME.textPrimary,
              letterSpacing: '0.04em',
              opacity: interpolate(frame, [8, 35], [0, 1], {
                extrapolateLeft: 'clamp',
                extrapolateRight: 'clamp',
              }),
            }}
          >
            为什么传统聊天机器人总让人觉得{' '}
            <span style={{ color: THEME.rose }}>「像个假人」</span>？
          </div>

          {PAIN_BUBBLES.map((b, idx) => {
            const pSpring = spring({
              frame: Math.max(0, frame - b.delay),
              fps,
              config: SPRING_SNAPPY,
            });
            const shatterSpread = interpolate(frame, [255, 315], [1, 1.45], {
              extrapolateLeft: 'clamp',
              extrapolateRight: 'clamp',
            });
            const floatY = Math.sin(frame * 0.05 + idx * 1.6) * 6;
            return (
              <div
                key={b.tag}
                style={{
                  position: 'absolute',
                  transform: `translate(${b.x * shatterSpread}px, ${b.y * shatterSpread + floatY}px) scale(${interpolate(pSpring, [0, 1], [0.82, 1])})`,
                  opacity: pSpring,
                  padding: '20px 28px',
                  borderRadius: 20,
                  background: 'rgba(28, 16, 32, 0.78)',
                  border: '1px solid rgba(244, 63, 94, 0.38)',
                  boxShadow: '0 18px 40px rgba(0,0,0,0.5), 0 0 24px rgba(244,63,94,0.14)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 14,
                }}
              >
                <XCircle size={24} color={THEME.rose} />
                <div>
                  <div style={{ fontSize: 15, fontWeight: 700, color: '#FDA4AF', marginBottom: 4 }}>
                    {b.tag}
                  </div>
                  <div style={{ fontSize: 22, color: '#F1F5F9', fontWeight: 500 }}>
                    {b.text}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Phase 2: EchoSea Hero Assembly */}
      {frame >= heroStart - 10 && (
        <>
          {[380, 580, 800].map((diameter, idx) => (
            <div
              key={diameter}
              style={{
                position: 'absolute',
                width: diameter,
                height: diameter,
                borderRadius: '50%',
                border: `1px solid rgba(56, 189, 248, ${0.26 - idx * 0.06})`,
                transform: `scale(${ringExpand + idx * 0.06})`,
                opacity: ringOpacity,
                pointerEvents: 'none',
              }}
            />
          ))}

          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: 24,
              marginTop: 10,
            }}
          >
            <EchoSeaLogo size={146} delay={heroStart} />

            <div
              style={{
                opacity: brandSpring,
                transform: `scale(${interpolate(brandSpring, [0, 1], [0.92, 1])})`,
                padding: '7px 22px',
                borderRadius: 999,
                background: 'rgba(56, 189, 248, 0.14)',
                border: '1px solid rgba(56, 189, 248, 0.38)',
                color: THEME.cyan,
                fontSize: 20,
                fontWeight: 600,
                letterSpacing: '0.08em',
              }}
            >
              ECHOSEA v2.3.9 · 独立拟人陪伴系统
            </div>

            <div
              style={{
                opacity: brandSpring,
                transform: `scale(${interpolate(brandSpring, [0, 1], [0.88, 1])})`,
                fontSize: 104,
                fontWeight: 800,
                letterSpacing: `${interpolate(brandSpring, [0, 1], [0.22, 0.04])}em`,
                lineHeight: 1.08,
                background:
                  'linear-gradient(125deg, #FFFFFF 15%, #7DD3FC 55%, #22D3EE 80%, #10B981 100%)',
                WebkitBackgroundClip: 'text',
                WebkitTextFillColor: 'transparent',
                filter: 'drop-shadow(0 14px 36px rgba(56, 189, 248, 0.28))',
              }}
            >
              EchoSea 回声海
            </div>

            <div
              style={{
                opacity: subtitleSpring,
                transform: `translateY(${interpolate(subtitleSpring, [0, 1], [20, 0])}px)`,
                fontSize: 34,
                fontWeight: 500,
                color: '#CBD5E1',
                letterSpacing: '0.07em',
              }}
            >
              为真实社交节奏而生 · 从底层重构「有温度的陪伴」
            </div>

            <div style={{ display: 'flex', gap: 22, marginTop: 14 }}>
              {STAT_PILLS.map((pill, idx) => {
                const pSpring = spring({
                  frame: Math.max(0, frame - (heroStart + 95 + idx * 14)),
                  fps,
                  config: SPRING_SNAPPY,
                });
                const Icon = pill.icon;
                return (
                  <div
                    key={pill.label}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 12,
                      padding: '14px 26px',
                      borderRadius: 18,
                      background: 'rgba(13, 23, 42, 0.82)',
                      border: `1px solid ${pill.color}48`,
                      boxShadow: `0 12px 32px rgba(0, 0, 0, 0.45), 0 0 22px ${pill.color}1C`,
                      opacity: pSpring,
                      transform: `translateY(${interpolate(pSpring, [0, 1], [22, 0])}px)`,
                    }}
                  >
                    <Icon size={22} color={pill.color} />
                    <span style={{ fontSize: 22, fontWeight: 600, color: THEME.textPrimary }}>
                      {pill.label}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        </>
      )}
    </AbsoluteFill>
  );
};
