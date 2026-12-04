import React from 'react';
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { Globe, Image as ImageIcon, Mic, Sparkles, SunMoon } from 'lucide-react';
import { GlassCard } from '../components/GlassCard';
import { SPRING_SMOOTH, THEME } from '../theme';

const EQ_BARS = Array.from({ length: 28 }, (_, i) => i);

export const Scene6Multimodal: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const headerSpring = spring({ frame, fps, config: SPRING_SMOOTH });
  const gifHighlightIndex = Math.floor(frame / 16) % 9;
  const clockRotation = (frame * 0.9) % 360;
  const searchPulse = interpolate(Math.sin(frame * 0.09), [-1, 1], [0.6, 1]);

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
              color: THEME.aqua,
              fontSize: 19,
              fontWeight: 600,
              letterSpacing: '0.1em',
              marginBottom: 6,
            }}
          >
            <Sparkles size={19} />
            MULTIMODAL &amp; AUTONOMOUS · 看图斗图 · 情绪语音 · 自主联网
          </div>
          <div style={{ fontSize: 48, fontWeight: 800, color: THEME.textPrimary }}>
            全模态沉浸互动，随时联网知晓世界
          </div>
        </div>
      </div>

      {/* 3-Card Bento Grid */}
      <div
        style={{
          display: 'flex',
          gap: 28,
          flex: 1,
          marginTop: 28,
          alignItems: 'stretch',
        }}
      >
        {/* Card 1: Vision & Sticker Gallery */}
        <GlassCard
          delay={16}
          accentColor={THEME.cyan}
          style={{
            flex: 1,
            padding: 26,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
          }}
        >
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 14 }}>
              <div
                style={{
                  width: 44,
                  height: 44,
                  borderRadius: 14,
                  background: 'rgba(56, 189, 248, 0.16)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <ImageIcon size={24} color={THEME.cyan} />
              </div>
              <div>
                <div style={{ fontSize: 24, fontWeight: 700, color: THEME.textPrimary }}>
                  原生看图 &amp; 自动偷图斗图
                </div>
                <div style={{ fontSize: 16, color: THEME.textSecondary }}>
                  dHash 感知去重 · 3×3 GIF 抽帧
                </div>
              </div>
            </div>

            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(3, 1fr)',
                gap: 10,
                marginTop: 18,
                padding: 15,
                borderRadius: 18,
                background: 'rgba(6, 12, 26, 0.72)',
                border: '1px solid rgba(56, 189, 248, 0.2)',
              }}
            >
              {Array.from({ length: 9 }, (_, idx) => {
                const active = idx === gifHighlightIndex;
                return (
                  <div
                    key={idx}
                    style={{
                      height: 64,
                      borderRadius: 10,
                      background: active
                        ? 'linear-gradient(135deg, rgba(56,189,248,0.45), rgba(16,185,129,0.35))'
                        : 'rgba(30, 41, 59, 0.75)',
                      border: active
                        ? `1.5px solid ${THEME.cyan}`
                        : '1px solid rgba(148, 163, 184, 0.12)',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      fontSize: 15,
                      fontWeight: 600,
                      color: active ? '#FFFFFF' : THEME.textMuted,
                    }}
                  >
                    F{idx + 1}
                  </div>
                );
              })}
            </div>
          </div>

          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '12px 16px',
              borderRadius: 14,
              background: 'rgba(56, 189, 248, 0.12)',
              border: '1px solid rgba(56, 189, 248, 0.3)',
            }}
          >
            <span style={{ fontSize: 17, color: '#BAE6FD', fontWeight: 600 }}>
              WebUI 审核入库 · 冷却防刷屏
            </span>
            <span style={{ fontFamily: THEME.monoFamily, fontSize: 15, color: THEME.cyan }}>
              [sticker:偷笑]
            </span>
          </div>
        </GlassCard>

        {/* Card 2: Doubao TTS 3.0 Expressive Voice */}
        <GlassCard
          delay={34}
          accentColor={THEME.emerald}
          style={{
            flex: 1,
            padding: 26,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
          }}
        >
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 14 }}>
              <div
                style={{
                  width: 44,
                  height: 44,
                  borderRadius: 14,
                  background: 'rgba(16, 185, 129, 0.16)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <Mic size={24} color={THEME.emerald} />
              </div>
              <div>
                <div style={{ fontSize: 24, fontWeight: 700, color: THEME.textPrimary }}>
                  豆包 TTS 3.0 情感演绎
                </div>
                <div style={{ fontSize: 16, color: THEME.textSecondary }}>
                  context_texts 情绪逐段注入
                </div>
              </div>
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 9, marginTop: 18 }}>
              {['[轻快偷笑]', '[装委屈]', '[温柔安慰]', '[气鼓鼓]'].map((tag, idx) => {
                const active = idx === Math.floor(frame / 45) % 4;
                return (
                  <span
                    key={tag}
                    style={{
                      padding: '7px 13px',
                      borderRadius: 999,
                      background: active ? 'rgba(16, 185, 129, 0.25)' : 'rgba(15, 23, 42, 0.72)',
                      border: active ? `1px solid ${THEME.emerald}` : '1px solid rgba(148, 163, 184, 0.16)',
                      color: active ? '#6EE7B7' : THEME.textSecondary,
                      fontSize: 16,
                      fontWeight: 600,
                    }}
                  >
                    {tag}
                  </span>
                );
              })}
            </div>

            <div
              style={{
                height: 150,
                marginTop: 20,
                padding: '0 14px',
                borderRadius: 18,
                background: 'rgba(6, 12, 26, 0.72)',
                border: '1px solid rgba(16, 185, 129, 0.22)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 5,
              }}
            >
              {EQ_BARS.map((i) => {
                const h =
                  22 +
                  Math.abs(Math.sin(frame * 0.16 + i * 0.45)) * 78 +
                  Math.abs(Math.cos(frame * 0.11 + i * 0.2)) * 22;
                return (
                  <div
                    key={i}
                    style={{
                      flex: 1,
                      height: h,
                      borderRadius: 999,
                      background: 'linear-gradient(180deg, #34D399 0%, #22D3EE 100%)',
                    }}
                  />
                );
              })}
            </div>
          </div>

          <div
            style={{
              padding: '12px 16px',
              borderRadius: 14,
              background: 'rgba(16, 185, 129, 0.12)',
              border: '1px solid rgba(16, 185, 129, 0.3)',
              fontSize: 17,
              color: '#A7F3D0',
              fontWeight: 600,
            }}
          >
            声音复刻 2.0 · 多段智能切分 · 时长保护
          </div>
        </GlassCard>

        {/* Card 3: Autonomous Web Search & 24h Schedule */}
        <GlassCard
          delay={52}
          accentColor={THEME.indigo}
          style={{
            flex: 1,
            padding: 26,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
          }}
        >
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 14 }}>
              <div
                style={{
                  width: 44,
                  height: 44,
                  borderRadius: 14,
                  background: 'rgba(129, 140, 248, 0.18)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <Globe size={24} color={THEME.indigo} />
              </div>
              <div>
                <div style={{ fontSize: 24, fontWeight: 700, color: THEME.textPrimary }}>
                  自主联网 &amp; 24h 作息日程
                </div>
                <div style={{ fontSize: 16, color: THEME.textSecondary }}>
                  三级免 API 检索 · SearXNG 聚合
                </div>
              </div>
            </div>

            <div
              style={{
                marginTop: 18,
                padding: 18,
                borderRadius: 18,
                background: 'rgba(6, 12, 26, 0.72)',
                border: '1px solid rgba(129, 140, 248, 0.22)',
                display: 'flex',
                flexDirection: 'column',
                gap: 12,
              }}
            >
              <div
                style={{
                  fontFamily: THEME.monoFamily,
                  fontSize: 15,
                  color: '#A5B4FC',
                  opacity: searchPulse,
                }}
              >
                &gt; web_search(&quot;最新热梗与天气&quot;)
              </div>
              <div style={{ fontSize: 17, color: THEME.textSecondary, lineHeight: 1.45 }}>
                先发轻量过渡语不卡聊，独立会话完成检索后自然转述；慢通道自动提炼今日简报。
              </div>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 12,
                  marginTop: 6,
                  paddingTop: 12,
                  borderTop: '1px solid rgba(148, 163, 184, 0.12)',
                }}
              >
                <div
                  style={{
                    width: 42,
                    height: 42,
                    borderRadius: '50%',
                    border: `2px dashed ${THEME.indigo}`,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    transform: `rotate(${clockRotation}deg)`,
                    flexShrink: 0,
                  }}
                >
                  <SunMoon size={20} color={THEME.indigo} />
                </div>
                <div style={{ fontSize: 17, color: THEME.textPrimary }}>
                  深夜自动降噪少插嘴，绝不强演睡觉
                </div>
              </div>
            </div>
          </div>

          <div
            style={{
              padding: '12px 16px',
              borderRadius: 14,
              background: 'rgba(129, 140, 248, 0.12)',
              border: '1px solid rgba(129, 140, 248, 0.3)',
              fontSize: 17,
              color: '#C7D2FE',
              fontWeight: 600,
            }}
          >
            QQ 卡片轻解析 · SSRF 防护 · 10 分钟缓存
          </div>
        </GlassCard>
      </div>
    </AbsoluteFill>
  );
};
