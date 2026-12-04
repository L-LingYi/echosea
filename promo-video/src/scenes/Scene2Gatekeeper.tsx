import React from 'react';
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import {
  Activity,
  CheckCircle2,
  EyeOff,
  MessageCircle,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { GlassCard } from '../components/GlassCard';
import { SPRING_SMOOTH, SPRING_SNAPPY, THEME } from '../theme';

const GATEKEEPER_TIERS = [
  {
    tier: 'L1 · 身份与别名归属识别',
    desc: '精准解析 @自己、引用回复与群小名，区分直接呼唤与第三人称议论',
    activeFrom: 470,
    color: THEME.cyan,
    status: '精确命中直呼',
    effect: '告别误触发',
  },
  {
    tier: 'L2 · Redis 滑动窗空气感知',
    desc: '实时识别短水词刷屏 (filler_burst) 与多人热聊，自动降噪不插嘴',
    activeFrom: 130,
    color: THEME.amber,
    status: '拦截刷屏水词',
    effect: '零刷屏打扰',
  },
  {
    tier: 'L3 · 动态专注度与表情回应',
    desc: '热窗口改以 set_msg_emoji_like 贴表情回应；认真提问无缝切换热聊窗口',
    activeFrom: 295,
    color: THEME.emerald,
    status: '轻回应贴表情',
    effect: '像真人般收放自如',
  },
];

export const Scene2Gatekeeper: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const headerSpring = spring({ frame, fps, config: SPRING_SMOOTH });

  const msg1Spring = spring({ frame: Math.max(0, frame - 65), fps, config: SPRING_SNAPPY });
  const spamBlocked = spring({ frame: Math.max(0, frame - 145), fps, config: SPRING_SNAPPY });

  const msg2Spring = spring({ frame: Math.max(0, frame - 245), fps, config: SPRING_SNAPPY });
  const emojiSpring = spring({ frame: Math.max(0, frame - 315), fps, config: SPRING_SNAPPY });

  const msg3Spring = spring({ frame: Math.max(0, frame - 440), fps, config: SPRING_SNAPPY });
  const replySpring = spring({ frame: Math.max(0, frame - 540), fps, config: SPRING_SMOOTH });

  const typingVisible = frame >= 490 && frame < 542;

  // Animated signal packet position across the center bridge
  const packetY =
    frame < 240
      ? 370
      : frame < 430
        ? 540
        : 220;
  const packetColor =
    frame < 240 ? THEME.amber : frame < 430 ? THEME.emerald : THEME.cyan;
  const packetProgress = ((frame % 60) / 60);

  return (
    <AbsoluteFill
      style={{
        fontFamily: THEME.fontFamily,
        padding: '84px 90px 116px',
        justifyContent: 'space-between',
      }}
    >
      {/* Top section header */}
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
              color: THEME.cyan,
              fontSize: 19,
              fontWeight: 600,
              letterSpacing: '0.1em',
              marginBottom: 6,
            }}
          >
            <Activity size={19} />
            HOW IT READS THE ROOM · 三层归属门卫 + REDIS 滑窗
          </div>
          <div style={{ fontSize: 48, fontWeight: 800, color: THEME.textPrimary }}>
            融入群聊的第一步，是学会什么时候「闭嘴」
          </div>
        </div>

        <div
          style={{
            padding: '10px 22px',
            borderRadius: 14,
            background: 'rgba(16, 185, 129, 0.14)',
            border: '1px solid rgba(16, 185, 129, 0.38)',
            color: THEME.emerald,
            fontSize: 20,
            fontWeight: 700,
          }}
        >
          方式：滑窗门卫 → 效果：零尴尬抢答
        </div>
      </div>

      {/* Main Split Screen with Signal Bridge */}
      <div
        style={{
          position: 'relative',
          display: 'flex',
          gap: 54,
          flex: 1,
          marginTop: 28,
          alignItems: 'stretch',
        }}
      >
        {/* Animated signal bridge line */}
        <svg
          width="60"
          height="520"
          viewBox="0 0 60 520"
          style={{
            position: 'absolute',
            left: '51%',
            top: 80,
            transform: 'translateX(-50%)',
            zIndex: 5,
            pointerEvents: 'none',
          }}
        >
          <line
            x1="0"
            y1={packetY - 80}
            x2="60"
            y2={packetY - 80}
            stroke={packetColor}
            strokeWidth="2.5"
            strokeDasharray="6 6"
            opacity="0.55"
          />
          <circle
            cx={packetProgress * 60}
            cy={packetY - 80}
            r="6"
            fill={packetColor}
          />
        </svg>

        {/* Left: Live Group Chat Simulation */}
        <GlassCard
          delay={15}
          accentColor={THEME.cyan}
          style={{
            flex: 1.06,
            padding: 30,
            display: 'flex',
            flexDirection: 'column',
            gap: 18,
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              paddingBottom: 14,
              borderBottom: '1px solid rgba(148, 163, 184, 0.14)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <MessageCircle size={22} color={THEME.cyan} />
              <span style={{ fontSize: 24, fontWeight: 700, color: THEME.textPrimary }}>
                深夜摸鱼小分队 (42)
              </span>
            </div>
            <span
              style={{
                fontSize: 17,
                color: THEME.emerald,
                display: 'flex',
                alignItems: 'center',
                gap: 8,
              }}
            >
              <span
                style={{
                  width: 8,
                  height: 8,
                  borderRadius: '50%',
                  background: THEME.emerald,
                  boxShadow: `0 0 10px ${THEME.emerald}`,
                }}
              />
              滑窗节奏监测中
            </span>
          </div>

          {/* Chat Message 1: Spam burst */}
          <div
            style={{
              opacity: msg1Spring,
              transform: `translateX(${interpolate(msg1Spring, [0, 1], [-22, 0])}px)`,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '15px 18px',
              borderRadius: 16,
              background: 'rgba(15, 23, 42, 0.65)',
              border: '1px solid rgba(148, 163, 184, 0.14)',
            }}
          >
            <div>
              <div style={{ fontSize: 16, color: THEME.textMuted, marginBottom: 4 }}>
                阿哲 · 短水词刷屏 (filler_burst)
              </div>
              <div
                style={{
                  fontSize: 22,
                  color: spamBlocked > 0.5 ? THEME.textMuted : THEME.textPrimary,
                }}
              >
                666666 / 我了 / 哈哈哈哈
              </div>
            </div>
            <div
              style={{
                opacity: spamBlocked,
                transform: `scale(${interpolate(spamBlocked, [0, 1], [0.8, 1])})`,
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                padding: '7px 14px',
                borderRadius: 12,
                background: 'rgba(245, 158, 11, 0.14)',
                border: '1px solid rgba(245, 158, 11, 0.42)',
                color: THEME.amber,
                fontSize: 17,
                fontWeight: 600,
              }}
            >
              <EyeOff size={17} />
              静默旁听 · 已拦截
            </div>
          </div>

          {/* Chat Message 2: Active banter */}
          <div
            style={{
              opacity: msg2Spring,
              transform: `translateX(${interpolate(msg2Spring, [0, 1], [-22, 0])}px)`,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '15px 18px',
              borderRadius: 16,
              background: 'rgba(15, 23, 42, 0.72)',
              border: '1px solid rgba(56, 189, 248, 0.2)',
            }}
          >
            <div>
              <div style={{ fontSize: 16, color: THEME.aqua, marginBottom: 4 }}>
                林汐 · 热聊窗口 (active_banter)
              </div>
              <div style={{ fontSize: 22, color: THEME.textPrimary }}>
                刚出炉的冰拿铁，今晚写代码不困了！
              </div>
            </div>
            <div
              style={{
                opacity: emojiSpring,
                transform: `scale(${interpolate(emojiSpring, [0, 1], [0.55, 1])})`,
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                padding: '7px 15px',
                borderRadius: 999,
                background: 'rgba(16, 185, 129, 0.16)',
                border: '1px solid rgba(16, 185, 129, 0.45)',
                color: THEME.emerald,
                fontSize: 17,
                fontWeight: 600,
              }}
            >
              <Sparkles size={17} />
              轻贴表情 ☕
            </div>
          </div>

          {/* Chat Message 3: Direct @EchoSea */}
          <div
            style={{
              opacity: msg3Spring,
              transform: `translateX(${interpolate(msg3Spring, [0, 1], [-22, 0])}px)`,
              padding: '15px 18px',
              borderRadius: 16,
              background: 'rgba(56, 189, 248, 0.1)',
              border: '1px solid rgba(56, 189, 248, 0.36)',
            }}
          >
            <div style={{ fontSize: 16, color: THEME.cyan, marginBottom: 4 }}>
              周周 · 直接呼唤 / 认真提问
            </div>
            <div style={{ fontSize: 22, color: THEME.textPrimary }}>
              <span style={{ color: THEME.cyan, fontWeight: 700 }}>@EchoSea</span>{' '}
              明天降温 10 度，帮我记着出门带外套呀
            </div>
          </div>

          {typingVisible && (
            <div
              style={{
                alignSelf: 'flex-end',
                padding: '10px 20px',
                borderRadius: 16,
                background: 'rgba(34, 211, 238, 0.12)',
                border: '1px solid rgba(34, 211, 238, 0.35)',
                color: THEME.aqua,
                fontSize: 18,
              }}
            >
              模拟首句思考延迟后自然输入...
            </div>
          )}

          {frame >= 540 && (
            <div
              style={{
                alignSelf: 'flex-end',
                maxWidth: '90%',
                opacity: replySpring,
                transform: `translateY(${interpolate(replySpring, [0, 1], [16, 0])}px)`,
                padding: '16px 22px',
                borderRadius: '18px 18px 4px 18px',
                background:
                  'linear-gradient(135deg, rgba(14, 116, 144, 0.74), rgba(16, 185, 129, 0.36))',
                border: '1px solid rgba(34, 211, 238, 0.48)',
              }}
            >
              <div style={{ fontSize: 15, color: '#A5F3FC', marginBottom: 5, fontWeight: 600 }}>
                EchoSea · 精确归属放行
              </div>
              <div style={{ fontSize: 21, color: '#FFFFFF', lineHeight: 1.45 }}>
                记好啦！明早出门前我再戳你，别只穿卫衣就往外跑～
              </div>
            </div>
          )}
        </GlassCard>

        {/* Right: 3-Layer Gatekeeper Pipeline */}
        <div
          style={{
            flex: 0.94,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            gap: 20,
          }}
        >
          {GATEKEEPER_TIERS.map((item, idx) => {
            const cardSpring = spring({
              frame: Math.max(0, frame - (25 + idx * 18)),
              fps,
              config: SPRING_SMOOTH,
            });
            const isLit = frame >= item.activeFrom;
            return (
              <div
                key={item.tier}
                style={{
                  opacity: cardSpring,
                  transform: `translateX(${interpolate(cardSpring, [0, 1], [34, 0])}px) scale(${isLit ? 1.02 : 1})`,
                  padding: '24px 26px',
                  borderRadius: 20,
                  background: isLit
                    ? 'linear-gradient(145deg, rgba(17, 32, 58, 0.94), rgba(10, 20, 38, 0.96))'
                    : 'rgba(13, 23, 42, 0.68)',
                  border: `1px solid ${isLit ? item.color : THEME.borderGlass}`,
                  boxShadow: isLit
                    ? `0 18px 44px rgba(0, 0, 0, 0.5), 0 0 28px ${item.color}2A`
                    : '0 12px 30px rgba(0, 0, 0, 0.35)',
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
                    <ShieldCheck size={22} color={item.color} />
                    <span style={{ fontSize: 24, fontWeight: 700, color: THEME.textPrimary }}>
                      {item.tier}
                    </span>
                  </div>
                  <span
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 6,
                      fontSize: 16,
                      fontWeight: 600,
                      color: isLit ? item.color : THEME.textMuted,
                      padding: '4px 12px',
                      borderRadius: 999,
                      background: isLit ? `${item.color}1E` : 'rgba(148,163,184,0.1)',
                    }}
                  >
                    <CheckCircle2 size={15} />
                    {isLit ? item.status : item.effect}
                  </span>
                </div>
                <div style={{ fontSize: 19, color: THEME.textSecondary, lineHeight: 1.5 }}>
                  {item.desc}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </AbsoluteFill>
  );
};
