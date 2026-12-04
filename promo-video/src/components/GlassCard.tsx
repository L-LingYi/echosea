import React from 'react';
import { interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { SPRING_SMOOTH, THEME } from '../theme';

interface GlassCardProps {
  children: React.ReactNode;
  delay?: number;
  style?: React.CSSProperties;
  accentColor?: string;
  slideY?: number;
}

export const GlassCard: React.FC<GlassCardProps> = ({
  children,
  delay = 0,
  style,
  accentColor = THEME.cyan,
  slideY = 28,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const progress = spring({
    frame: Math.max(0, frame - delay),
    fps,
    config: SPRING_SMOOTH,
  });

  const translateY = interpolate(progress, [0, 1], [slideY, 0]);
  const opacity = interpolate(progress, [0, 0.4, 1], [0, 0.85, 1]);

  return (
    <div
      style={{
        position: 'relative',
        borderRadius: 24,
        background:
          'linear-gradient(165deg, rgba(19, 32, 58, 0.78) 0%, rgba(9, 16, 32, 0.86) 100%)',
        border: `1px solid ${THEME.borderGlass}`,
        boxShadow: `0 24px 60px rgba(2, 6, 20, 0.65), 0 0 36px ${accentColor}16, inset 0 1px 0 rgba(255, 255, 255, 0.14)`,
        backdropFilter: 'blur(20px)',
        WebkitBackdropFilter: 'blur(20px)',
        transform: `translateY(${translateY}px)`,
        opacity,
        overflow: 'hidden',
        ...style,
      }}
    >
      {/* Top specular highlight */}
      <div
        style={{
          position: 'absolute',
          top: 0,
          left: '10%',
          right: '10%',
          height: 1,
          background: `linear-gradient(90deg, transparent, ${accentColor}88, transparent)`,
          pointerEvents: 'none',
        }}
      />
      {children}
    </div>
  );
};
