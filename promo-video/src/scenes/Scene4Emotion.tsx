import React from 'react';
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { BatteryCharging, HeartPulse, ShieldAlert, Sparkles } from 'lucide-react';
import { GlassCard } from '../components/GlassCard';
import { SPRING_SMOOTH, SPRING_SNAPPY, THEME } from '../theme';

function buildCurvePath(
  width: number,
  height: number,
  fn: (t: number) => number,
  steps = 72
): string {
  const pts: string[] = [];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    const x = t * width;
    const y = height * (1 - fn(t));
    pts.push(`${i === 0 ? 'M' : 'L'} ${x.toFixed(1)} ${y.toFixed(1)}`);
  }
  return pts.join(' ');
}

export const Scene4Emotion: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const headerSpring = spring({ frame, fps, config: SPRING_SMOOTH });
  const drawProgress = interpolate(frame, [25, 190], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const chartW = 760;
  const chartH = 310;

  // Fast Layer (1.5h half-life): spiky impulse & exponential decay
  const fastPath = buildCurvePath(chartW, chartH, (t) => {
    const impulse1 = t > 0.14 ? Math.exp(-(t - 0.14) * 7.5) * 0.62 : 0;
    const impulse2 = t > 0.56 ? Math.exp(-(t - 0.56) * 8.0) * 0.45 : 0;
    return Math.min(0.95, 0.22 + impulse1 + impulse2);
  });

  // Medium Layer (6h half-life): smooth circadian ambient drift
  const mediumPath = buildCurvePath(chartW, chartH, (t) => {
    return 0.46 + Math.sin(t * Math.PI * 2.2 - 0.6) * 0.18;
  });

  // Slow Layer (14d EMA trust): steady upward bounded climb
  const slowPath = buildCurvePath(chartW, chartH, (t) => {
    return 0.28 + 0.52 * (1 - Math.exp(-t * 2.8));
  });

  const pathLen = 1100;
  const dashOffset = pathLen * (1 - drawProgress);

  const batteryLevel = Math.round(
    76 + Math.sin(frame * 0.04) * 9
  );

  const channels = [
    {
      name: 'Fast · 分人情绪机 (半衰期 1.5h)',
      desc: '按 QQ 号独立隔离 PAD 坐标，彻底避免跨人情绪串台',
      color: THEME.cyan,
      delay: 45,
    },
    {
      name: 'Medium · 全局心境与社交电量 (半衰期 6h)',
      desc: '后台 simulate_tick() 零 LLM Token 消耗演化（< 1ms）',
      color: THEME.emerald,
      delay: 95,
    },
    {
      name: 'Slow · 有界 EMA 关系信任 (半衰期 14d)',
      desc: '温和累加信任与期待值，拒绝脆弱的指数爆炸漂移',
      color: THEME.indigo,
      delay: 145,
    },
  ];

  const appraisalSpring = spring({
    frame: Math.max(0, frame - 215),
    fps,
    config: SPRING_SNAPPY,
  });

  return (
    <AbsoluteFill
      style={{
        fontFamily: THEME.fontFamily,
        padding: '84px 90px 116px',
        justifyContent: 'space-between',
      }}
    >
      {/* Header */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          opacity: headerSpring,
          transform: `translateY(${interpolate(headerSpring, [0, 1], [-18, 0])}px)`,
        }}
      >
        <div>
          <div
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 10,
              color: THEME.emerald,
              fontSize: 19,
              fontWeight: 600,
              letterSpacing: '0.1em',
              marginBottom: 6,
            }}
          >
            <HeartPulse size={19} />
            AFFECTIVE CORE · 三速异步 PAD 情感模拟器
          </div>
          <div style={{ fontSize: 48, fontWeight: 800, color: THEME.textPrimary }}>
            告别情感失忆与跨人串台 · 有边界的温暖
          </div>
        </div>

        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            padding: '10px 22px',
            borderRadius: 14,
            background: 'rgba(16, 185, 129, 0.14)',
            border: '1px solid rgba(16, 185, 129, 0.36)',
            color: '#6EE7B7',
            fontSize: 20,
            fontWeight: 600,
          }}
        >
          <BatteryCharging size={20} color={THEME.emerald} />
          社交电量 {batteryLevel}% · 0 Token 后台演化
        </div>
      </div>

      {/* Main Layout */}
      <div
        style={{
          display: 'flex',
          gap: 38,
          flex: 1,
          marginTop: 26,
          alignItems: 'stretch',
        }}
      >
        {/* Left: Live SVG Three-Speed Curve Chart */}
        <GlassCard
          delay={12}
          accentColor={THEME.cyan}
          style={{
            flex: 1.08,
            padding: 30,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <span style={{ fontSize: 24, fontWeight: 700, color: THEME.textPrimary }}>
              三速连续情感动力学曲线
            </span>
            <span style={{ fontSize: 16, color: THEME.textSecondary, fontFamily: THEME.monoFamily }}>
              P (愉悦) · A (唤醒) · D (掌控)
            </span>
          </div>

          <div
            style={{
              padding: '20px 18px',
              borderRadius: 18,
              background: 'rgba(6, 12, 26, 0.78)',
              border: '1px solid rgba(148, 163, 184, 0.14)',
            }}
          >
            <svg width="100%" viewBox={`0 0 ${chartW} ${chartH}`} style={{ overflow: 'visible' }}>
              {/* Grid lines */}
              {[0.2, 0.4, 0.6, 0.8].map((r) => (
                <line
                  key={r}
                  x1="0"
                  y1={chartH * r}
                  x2={chartW}
                  y2={chartH * r}
                  stroke="rgba(148, 163, 184, 0.12)"
                  strokeDasharray="4 6"
                />
              ))}

              {/* Slow 14d trust curve */}
              <path
                d={slowPath}
                fill="none"
                stroke={THEME.indigo}
                strokeWidth="4"
                strokeLinecap="round"
                strokeDasharray={pathLen}
                strokeDashoffset={dashOffset}
              />

              {/* Medium 6h ambient drift */}
              <path
                d={mediumPath}
                fill="none"
                stroke={THEME.emerald}
                strokeWidth="3.5"
                strokeLinecap="round"
                strokeDasharray={pathLen}
                strokeDashoffset={dashOffset}
              />

              {/* Fast 1.5h user impulse */}
              <path
                d={fastPath}
                fill="none"
                stroke={THEME.cyan}
                strokeWidth="4.5"
                strokeLinecap="round"
                strokeDasharray={pathLen}
                strokeDashoffset={dashOffset}
                style={{ filter: 'drop-shadow(0 0 8px rgba(56,189,248,0.65))' }}
              />
            </svg>
          </div>

          {/* Legend */}
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 16 }}>
            {[
              { label: 'Fast 1.5h 分人情绪', color: THEME.cyan },
              { label: 'Medium 6h 全局心境', color: THEME.emerald },
              { label: 'Slow 14d EMA 信任度', color: THEME.indigo },
            ].map((l) => (
              <div
                key={l.label}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 10,
                  fontSize: 18,
                  color: THEME.textPrimary,
                  fontWeight: 600,
                }}
              >
                <span
                  style={{
                    width: 14,
                    height: 5,
                    borderRadius: 999,
                    background: l.color,
                    boxShadow: `0 0 8px ${l.color}`,
                  }}
                />
                {l.label}
              </div>
            ))}
          </div>
        </GlassCard>

        {/* Right: 3 Channel Cards + <appraisal> Guard */}
        <div
          style={{
            flex: 0.92,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
            gap: 16,
          }}
        >
          {channels.map((ch) => {
            const s = spring({
              frame: Math.max(0, frame - ch.delay),
              fps,
              config: SPRING_SNAPPY,
            });
            return (
              <div
                key={ch.name}
                style={{
                  opacity: s,
                  transform: `translateX(${interpolate(s, [0, 1], [30, 0])}px)`,
                  padding: '18px 24px',
                  borderRadius: 18,
                  background: 'rgba(13, 23, 42, 0.82)',
                  border: `1px solid ${ch.color}48`,
                  boxShadow: `0 12px 28px rgba(0,0,0,0.38)`,
                }}
              >
                <div style={{ fontSize: 21, fontWeight: 700, color: ch.color, marginBottom: 6 }}>
                  {ch.name}
                </div>
                <div style={{ fontSize: 17, color: THEME.textSecondary, lineHeight: 1.45 }}>
                  {ch.desc}
                </div>
              </div>
            );
          })}

          {/* <appraisal> + negative_streak guard */}
          <div
            style={{
              opacity: appraisalSpring,
              transform: `translateY(${interpolate(appraisalSpring, [0, 1], [18, 0])}px)`,
              padding: '20px 24px',
              borderRadius: 20,
              background:
                'linear-gradient(135deg, rgba(129, 140, 248, 0.14), rgba(16, 185, 129, 0.1))',
              border: '1px solid rgba(129, 140, 248, 0.4)',
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                marginBottom: 10,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <Sparkles size={20} color={THEME.indigo} />
                <span style={{ fontSize: 20, fontWeight: 700, color: THEME.textPrimary }}>
                  &lt;appraisal&gt; 隐式认知评估 + 边界护栏
                </span>
              </div>
              <span
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 6,
                  fontSize: 15,
                  color: '#6EE7B7',
                  fontWeight: 600,
                }}
              >
                <ShieldAlert size={15} />
                Bounded Warmth
              </span>
            </div>
            <div
              style={{
                fontFamily: THEME.monoFamily,
                fontSize: 15,
                color: '#C7D2FE',
                padding: '10px 14px',
                borderRadius: 10,
                background: 'rgba(6, 12, 26, 0.72)',
              }}
            >
              dp:+0.14 | da:-0.05 | dt:+0.08 | 连续负面(negative_streak)自动温和共情
            </div>
          </div>
        </div>
      </div>
    </AbsoluteFill>
  );
};
