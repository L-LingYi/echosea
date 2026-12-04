import React from 'react';
import { interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { THEME } from '../theme';

interface KineticTextProps {
  text: string;
  delay?: number;
  fontSize?: number;
  fontWeight?: number;
  color?: string;
  variant?: 'clean' | 'metallic' | 'glitch';
  letterSpacing?: string;
  style?: React.CSSProperties;
}

export const KineticText: React.FC<KineticTextProps> = ({
  text,
  delay = 0,
  fontSize = 92,
  fontWeight = 800,
  color = THEME.textPrimary,
  variant = 'clean',
  letterSpacing = '0.03em',
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const localFrame = Math.max(0, frame - delay);
  const progress = spring({
    frame: localFrame,
    fps,
    config: { damping: 19, stiffness: 165, mass: 0.75 },
  });

  const translateY = interpolate(progress, [0, 1], [115, 0]);
  const opacity = interpolate(progress, [0, 0.25, 1], [0, 1, 1]);

  // Specular metallic sweep position
  const glintPos = interpolate((localFrame % 150) / 150, [0, 1], [-30, 130]);

  // Subtle chromatic RGB glitch burst on entry
  const glitchIntensity =
    variant === 'glitch'
      ? interpolate(localFrame, [0, 6, 18, 28], [0, 1, 0.35, 0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        }) + (localFrame > 35 && localFrame % 42 < 3 ? 0.55 : 0)
      : 0;

  const baseStyle: React.CSSProperties = {
    fontFamily: THEME.fontFamily,
    fontSize,
    fontWeight,
    letterSpacing,
    lineHeight: 1.12,
    display: 'inline-block',
    transform: `translateY(${translateY}%)`,
    opacity,
    whiteSpace: 'nowrap',
    ...style,
  };

  if (variant === 'metallic') {
    return (
      <div style={{ overflow: 'hidden', display: 'inline-block', padding: '4px 8px' }}>
        <span
          style={{
            ...baseStyle,
            background: `linear-gradient(115deg, #FFFFFF 0%, #7DD3FC ${Math.max(10, glintPos - 22)}%, #FFFFFF ${glintPos}%, #22D3EE ${Math.min(95, glintPos + 22)}%, #10B981 100%)`,
            WebkitBackgroundClip: 'text',
            WebkitTextFillColor: 'transparent',
            filter: 'drop-shadow(0 12px 34px rgba(56, 189, 248, 0.35))',
          }}
        >
          {text}
        </span>
      </div>
    );
  }

  return (
    <div style={{ overflow: 'hidden', display: 'inline-block', padding: '4px 10px', position: 'relative' }}>
      {glitchIntensity > 0.05 && (
        <>
          <span
            style={{
              ...baseStyle,
              position: 'absolute',
              left: 10 - glitchIntensity * 7,
              top: 4,
              color: '#F43F5E',
              opacity: glitchIntensity * 0.75,
              pointerEvents: 'none',
            }}
          >
            {text}
          </span>
          <span
            style={{
              ...baseStyle,
              position: 'absolute',
              left: 10 + glitchIntensity * 7,
              top: 4,
              color: '#22D3EE',
              opacity: glitchIntensity * 0.75,
              pointerEvents: 'none',
            }}
          >
            {text}
          </span>
        </>
      )}
      <span style={{ ...baseStyle, color, position: 'relative' }}>{text}</span>
    </div>
  );
};
