import React from 'react';
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { ArrowRight, CheckCircle2, Shield, Sparkles, Wand2, XOctagon } from 'lucide-react';
import { GlassCard } from '../components/GlassCard';
import { SPRING_SMOOTH, SPRING_SNAPPY, THEME } from '../theme';

const PIPELINE_STEPS = [
  {
    title: 'HUMA 5 轮防套话冷却',
    detail: '拦截重复起手式、说教反问与二元对比句',
    delay: 140,
    color: THEME.amber,
  },
  {
    title: 'sanitize_anti_ai_flavor',
    detail: '剥离加粗标题/括号动作，清除「作为一个AI」等禁词',
    delay: 225,
    color: THEME.cyan,
  },
  {
    title: '自然拆句 + 首句拟人延迟',
    detail: '长段拆为多条短气泡，按人类打字节奏依次发出',
    delay: 310,
    color: THEME.emerald,
  },
];

export const Scene5AntiAI: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const headerSpring = spring({ frame, fps, config: SPRING_SMOOTH });

  // Laser scan sweeps down the left robotic-AI box from f=80 to f=230
  const scanProgress = interpolate(frame, [75, 225], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const scanOpacity = interpolate(frame, [70, 95, 215, 245], [0, 1, 1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const bubble1Spring = spring({
    frame: Math.max(0, frame - 325),
    fps,
    config: SPRING_SNAPPY,
  });
  const bubble2Spring = spring({
    frame: Math.max(0, frame - 390),
    fps,
    config: SPRING_SNAPPY,
  });
  const guardSpring = spring({
    frame: Math.max(0, frame - 460),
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
              color: THEME.amber,
              fontSize: 19,
              fontWeight: 600,
              letterSpacing: '0.1em',
              marginBottom: 6,
            }}
          >
            <Wand2 size={19} />
            ANTI-AI-FLAVOR ENGINE · 多重去 AI 味净化引擎
          </div>
          <div style={{ fontSize: 48, fontWeight: 800, color: THEME.textPrimary }}>
            如何把「满屏机械模板腔」彻底变成真人群友？
          </div>
        </div>
      </div>

      {/* 3-Column Transformation Stage */}
      <div
        style={{
          display: 'flex',
          gap: 28,
          flex: 1,
          marginTop: 28,
          alignItems: 'stretch',
        }}
      >
        {/* Left: Robotic AI Cliché Sample + Laser Scan */}
        <GlassCard
          delay={15}
          accentColor={THEME.rose}
          style={{
            flex: 1,
            padding: 28,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
          }}
        >
          <div>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 10,
                marginBottom: 18,
              }}
            >
              <XOctagon size={22} color={THEME.rose} />
              <span style={{ fontSize: 23, fontWeight: 700, color: '#FDA4AF' }}>
                传统大模型直接输出（出戏重灾区）
              </span>
            </div>

            <div
              style={{
                position: 'relative',
                padding: 22,
                borderRadius: 18,
                background: 'rgba(24, 14, 28, 0.84)',
                border: '1px solid rgba(244, 63, 94, 0.3)',
                fontSize: 20,
                lineHeight: 1.75,
                color: scanProgress > 0.65 ? '#94A3B8' : '#F1F5F9',
                overflow: 'hidden',
              }}
            >
              <div style={{ textDecoration: scanProgress > 0.25 ? 'line-through' : 'none', color: scanProgress > 0.25 ? THEME.rose : '#F1F5F9' }}>
                作为一个人工智能，我非常理解你的感受：
              </div>
              <div style={{ textDecoration: scanProgress > 0.5 ? 'line-through' : 'none', color: scanProgress > 0.5 ? THEME.rose : '#CBD5E1' }}>
                **1. 建议放平心态**（歪头温柔地看着你）
              </div>
              <div style={{ textDecoration: scanProgress > 0.72 ? 'line-through' : 'none', color: scanProgress > 0.72 ? THEME.rose : '#CBD5E1' }}>
                2. 综上所述，希望这能帮到你！如果你还有其他问题……
              </div>

              {/* Laser beam */}
              <div
                style={{
                  position: 'absolute',
                  left: 0,
                  right: 0,
                  top: `${scanProgress * 92}%`,
                  height: 4,
                  background: `linear-gradient(90deg, transparent, ${THEME.cyan}, #FFFFFF, ${THEME.cyan}, transparent)`,
                  boxShadow: `0 0 20px ${THEME.cyan}`,
                  opacity: scanOpacity,
                }}
              />
            </div>
          </div>

          <div
            style={{
              padding: '12px 16px',
              borderRadius: 14,
              background: 'rgba(244, 63, 94, 0.12)',
              border: '1px solid rgba(244, 63, 94, 0.28)',
              fontSize: 17,
              color: '#FDA4AF',
            }}
          >
            检测到：AI 自称敬语 · Markdown 噪点 · 三段式说教
          </div>
        </GlassCard>

        {/* Middle: 3-Step Cleaning Pipeline */}
        <div
          style={{
            flex: 0.92,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            gap: 18,
          }}
        >
          {PIPELINE_STEPS.map((step) => {
            const s = spring({
              frame: Math.max(0, frame - step.delay),
              fps,
              config: SPRING_SNAPPY,
            });
            const isLit = frame >= step.delay;
            return (
              <div
                key={step.title}
                style={{
                  opacity: Math.max(0.35, s),
                  transform: `scale(${isLit ? 1.02 : 0.98})`,
                  padding: '20px 22px',
                  borderRadius: 18,
                  background: isLit
                    ? 'rgba(15, 27, 48, 0.92)'
                    : 'rgba(13, 23, 42, 0.55)',
                  border: `1px solid ${isLit ? step.color : THEME.borderGlass}`,
                  boxShadow: isLit ? `0 0 24px ${step.color}26` : 'none',
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginBottom: 6,
                  }}
                >
                  <span style={{ fontSize: 20, fontWeight: 700, color: step.color }}>
                    {step.title}
                  </span>
                  <ArrowRight size={18} color={step.color} />
                </div>
                <div style={{ fontSize: 17, color: THEME.textSecondary, lineHeight: 1.45 }}>
                  {step.detail}
                </div>
              </div>
            );
          })}
        </div>

        {/* Right: Natural Human Chat Output + SafetyGuard */}
        <GlassCard
          delay={45}
          accentColor={THEME.emerald}
          style={{
            flex: 1,
            padding: 28,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
          }}
        >
          <div>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 10,
                marginBottom: 22,
              }}
            >
              <CheckCircle2 size={22} color={THEME.emerald} />
              <span style={{ fontSize: 23, fontWeight: 700, color: '#6EE7B7' }}>
                EchoSea 净化后真实群友投递
              </span>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <div
                style={{
                  opacity: bubble1Spring,
                  transform: `translateY(${interpolate(bubble1Spring, [0, 1], [18, 0])}px)`,
                  alignSelf: 'flex-start',
                  padding: '16px 22px',
                  borderRadius: '18px 18px 18px 4px',
                  background: 'rgba(14, 116, 144, 0.45)',
                  border: '1px solid rgba(56, 189, 248, 0.45)',
                  fontSize: 22,
                  color: '#FFFFFF',
                }}
              >
                别硬撑了，先去倒杯水歇十分钟
              </div>

              <div
                style={{
                  opacity: bubble2Spring,
                  transform: `translateY(${interpolate(bubble2Spring, [0, 1], [18, 0])}px)`,
                  alignSelf: 'flex-start',
                  padding: '16px 22px',
                  borderRadius: '18px 18px 18px 4px',
                  background: 'rgba(16, 185, 129, 0.25)',
                  border: '1px solid rgba(16, 185, 129, 0.45)',
                  fontSize: 22,
                  color: '#FFFFFF',
                }}
              >
                今天已经很不容易啦，剩下的明天再说
              </div>
            </div>
          </div>

          <div
            style={{
              opacity: guardSpring,
              transform: `translateY(${interpolate(guardSpring, [0, 1], [14, 0])}px)`,
              display: 'flex',
              alignItems: 'center',
              gap: 12,
              padding: '14px 18px',
              borderRadius: 16,
              background: 'rgba(56, 189, 248, 0.12)',
              border: '1px solid rgba(56, 189, 248, 0.35)',
            }}
          >
            <Shield size={22} color={THEME.cyan} />
            <div>
              <div style={{ fontSize: 17, fontWeight: 700, color: THEME.cyan }}>
                SafetyGuard 注入与防封号护栏
              </div>
              <div style={{ fontSize: 15, color: THEME.textSecondary }}>
                XML 不可信标签沙盒隔离 · 严防套话与违规复读
              </div>
            </div>
          </div>
        </GlassCard>
      </div>
    </AbsoluteFill>
  );
};
