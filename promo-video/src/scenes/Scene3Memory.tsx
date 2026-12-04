import React from 'react';
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { Brain, Database, Lock, MoonStar } from 'lucide-react';
import { GlassCard } from '../components/GlassCard';
import { SPRING_SMOOTH, SPRING_SNAPPY, THEME } from '../theme';

const MEMORY_LAYERS = [
  {
    code: 'L5',
    name: '自我状态与情感基线',
    detail: '全局心境 + 24h 作息日程动态驱动',
    color: THEME.indigo,
  },
  {
    code: 'L4',
    name: '熟人档案卡与群黑话',
    detail: '待审入库机制 + 一键连根彻底忘却',
    color: THEME.cyan,
  },
  {
    code: 'L3',
    name: '情景记忆与纪念日',
    detail: 'pgvector 向量检索 + EASM 情感注意力加权',
    color: THEME.aqua,
  },
  {
    code: 'L2',
    name: '边缘旁听摘要',
    detail: '被门卫拦截的闲聊静默沉淀为背景脉络',
    color: THEME.emerald,
  },
  {
    code: 'L1',
    name: '工作记忆窗口',
    detail: '近期对话流 + 30 分钟群转私聊无缝承接',
    color: '#60A5FA',
  },
];

export const Scene3Memory: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const headerSpring = spring({ frame, fps, config: SPRING_SMOOTH });
  const shieldPulse = interpolate(Math.sin(frame * 0.08), [-1, 1], [0.92, 1.06]);
  const reflectionWave = ((frame % 140) / 140);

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
              color: THEME.indigo,
              fontSize: 19,
              fontWeight: 600,
              letterSpacing: '0.1em',
              marginBottom: 6,
            }}
          >
            <Brain size={19} />
            MEMORY ARCHITECTURE · POSTGRESQL 17 + PGVECTOR
          </div>
          <div style={{ fontSize: 48, fontWeight: 800, color: THEME.textPrimary }}>
            五层意识海记忆构成与 SQL 级严格半隔离
          </div>
        </div>

        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            padding: '10px 22px',
            borderRadius: 14,
            background: 'rgba(129, 140, 248, 0.14)',
            border: '1px solid rgba(129, 140, 248, 0.36)',
            color: '#C7D2FE',
            fontSize: 20,
            fontWeight: 600,
          }}
        >
          <Database size={18} color={THEME.indigo} />
          向量 + 关系双引擎存储
        </div>
      </div>

      {/* Main Content */}
      <div
        style={{
          display: 'flex',
          gap: 42,
          flex: 1,
          marginTop: 26,
          alignItems: 'center',
        }}
      >
        {/* Left: 5-Layer Memory Stack */}
        <div
          style={{
            flex: 1.08,
            position: 'relative',
            display: 'flex',
            flexDirection: 'column',
            gap: 13,
            paddingLeft: 14,
          }}
        >
          {/* Animated flowing data beam */}
          <div
            style={{
              position: 'absolute',
              left: 42,
              top: 22,
              bottom: 22,
              width: 3,
              background:
                'linear-gradient(180deg, #818CF8 0%, #38BDF8 50%, #10B981 100%)',
              boxShadow: '0 0 18px rgba(56, 189, 248, 0.65)',
            }}
          />

          {MEMORY_LAYERS.map((layer, idx) => {
            const lSpring = spring({
              frame: Math.max(0, frame - (20 + idx * 14)),
              fps,
              config: SPRING_SNAPPY,
            });
            const floatY = Math.sin(frame * 0.04 + idx * 0.9) * 2.5;
            return (
              <div
                key={layer.code}
                style={{
                  position: 'relative',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 20,
                  padding: '16px 24px',
                  borderRadius: 18,
                  background:
                    'linear-gradient(135deg, rgba(16, 28, 52, 0.9), rgba(9, 17, 34, 0.94))',
                  border: `1px solid ${layer.color}48`,
                  boxShadow: `0 12px 30px rgba(0,0,0,0.42), 0 0 22px ${layer.color}14`,
                  opacity: lSpring,
                  transform: `translateX(${interpolate(lSpring, [0, 1], [-32, 0])}px) translateY(${floatY}px)`,
                }}
              >
                <div
                  style={{
                    width: 52,
                    height: 52,
                    borderRadius: 14,
                    background: `${layer.color}22`,
                    border: `1.5px solid ${layer.color}`,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    fontSize: 21,
                    fontWeight: 800,
                    color: layer.color,
                    flexShrink: 0,
                  }}
                >
                  {layer.code}
                </div>
                <div>
                  <div
                    style={{
                      fontSize: 23,
                      fontWeight: 700,
                      color: THEME.textPrimary,
                      marginBottom: 3,
                    }}
                  >
                    {layer.name}
                  </div>
                  <div style={{ fontSize: 17, color: THEME.textSecondary }}>
                    {layer.detail}
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Right: SQL Isolation Firewall + Midnight Reflection */}
        <div
          style={{
            flex: 0.92,
            display: 'flex',
            flexDirection: 'column',
            gap: 22,
          }}
        >
          {/* SQL Semi-isolation Firewall */}
          <GlassCard delay={60} accentColor={THEME.emerald} style={{ padding: 26 }}>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                marginBottom: 16,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <Lock size={22} color={THEME.emerald} />
                <span style={{ fontSize: 24, fontWeight: 700, color: THEME.textPrimary }}>
                  SQL 级半隔离隐私防火墙
                </span>
              </div>
              <span
                style={{
                  fontSize: 15,
                  fontWeight: 700,
                  color: THEME.emerald,
                  padding: '4px 12px',
                  borderRadius: 999,
                  background: 'rgba(16, 185, 129, 0.16)',
                }}
              >
                零串台保证
              </span>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
              <div
                style={{
                  flex: 1,
                  padding: '16px 14px',
                  borderRadius: 16,
                  background: 'rgba(56, 189, 248, 0.1)',
                  border: '1px solid rgba(56, 189, 248, 0.3)',
                  textAlign: 'center',
                }}
              >
                <div style={{ fontSize: 20, fontWeight: 700, color: THEME.cyan }}>
                  群聊记忆域
                </div>
                <div style={{ fontSize: 15, color: THEME.textSecondary, marginTop: 5 }}>
                  公开梗 · 群黑话 · 群互动
                </div>
              </div>

              <div
                style={{
                  padding: '10px 14px',
                  borderRadius: 14,
                  background: 'rgba(16, 185, 129, 0.18)',
                  border: '1px solid rgba(16, 185, 129, 0.55)',
                  color: '#6EE7B7',
                  fontSize: 16,
                  fontWeight: 700,
                  textAlign: 'center',
                  transform: `scale(${shieldPulse})`,
                }}
              >
                单向隔离
                <br />
                私聊绝不入群
              </div>

              <div
                style={{
                  flex: 1,
                  padding: '16px 14px',
                  borderRadius: 16,
                  background: 'rgba(129, 140, 248, 0.12)',
                  border: '1px solid rgba(129, 140, 248, 0.34)',
                  textAlign: 'center',
                }}
              >
                <div style={{ fontSize: 20, fontWeight: 700, color: THEME.indigo }}>
                  私聊隐私域
                </div>
                <div style={{ fontSize: 15, color: THEME.textSecondary, marginTop: 5 }}>
                  心事 · 纪念日 · 个人偏好
                </div>
              </div>
            </div>

            <div
              style={{
                marginTop: 16,
                padding: '10px 16px',
                borderRadius: 12,
                background: 'rgba(6, 12, 26, 0.78)',
                border: '1px solid rgba(148, 163, 184, 0.14)',
                fontFamily: THEME.monoFamily,
                fontSize: 15,
                color: '#7DD3FC',
              }}
            >
              SELECT * FROM memories WHERE scope=&apos;group&apos; AND group_id=$1
            </div>
          </GlassCard>

          {/* Midnight Offline Reflection Engine */}
          <GlassCard delay={110} accentColor={THEME.indigo} style={{ padding: 26 }}>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                marginBottom: 14,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <MoonStar size={22} color={THEME.indigo} />
                <span style={{ fontSize: 24, fontWeight: 700, color: THEME.textPrimary }}>
                  凌晨离线反思沉淀引擎
                </span>
              </div>
              <span style={{ fontSize: 16, color: '#A5B4FC', fontFamily: THEME.monoFamily }}>
                03:00 AM Cron
              </span>
            </div>

            <div style={{ fontSize: 18, color: THEME.textSecondary, lineHeight: 1.55, marginBottom: 14 }}>
              每日夜间离线扫描 L1/L2 对话流，自动提炼公开熟人画像、新群黑话与纪念日写入 L3/L4，越聊越懂你。
            </div>

            {/* Animated scan bar */}
            <div
              style={{
                position: 'relative',
                height: 8,
                borderRadius: 999,
                background: 'rgba(148, 163, 184, 0.16)',
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  position: 'absolute',
                  left: `${reflectionWave * 100 - 25}%`,
                  width: '32%',
                  height: '100%',
                  borderRadius: 999,
                  background: 'linear-gradient(90deg, transparent, #818CF8, #38BDF8, transparent)',
                }}
              />
            </div>
          </GlassCard>
        </div>
      </div>
    </AbsoluteFill>
  );
};
