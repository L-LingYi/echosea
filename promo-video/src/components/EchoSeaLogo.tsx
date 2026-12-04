import React from 'react';
import { interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { SPRING_SMOOTH, THEME } from '../theme';

interface EchoSeaLogoProps {
  size?: number;
  delay?: number;
}

export const EchoSeaLogo: React.FC<EchoSeaLogoProps> = ({
  size = 132,
  delay = 0,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const scaleIn = spring({
    frame: Math.max(0, frame - delay),
    fps,
    config: SPRING_SMOOTH,
  });

  const wavePhase = ((frame - delay) % 120) / 120;
  const ring1Scale = interpolate(wavePhase, [0, 1], [0.85, 1.55]);
  const ring1Opacity = interpolate(wavePhase, [0, 0.25, 1], [0, 0.55, 0]);

  const wavePhase2 = (((frame - delay + 60) % 120) / 120);
  const ring2Scale = interpolate(wavePhase2, [0, 1], [0.85, 1.55]);
  const ring2Opacity = interpolate(wavePhase2, [0, 0.25, 1], [0, 0.45, 0]);

  const glowPulse = interpolate(Math.sin(frame * 0.06), [-1, 1], [0.75, 1.15]);

  return (
    <div
      style={{
        position: 'relative',
        width: size,
        height: size,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        transform: `scale(${scaleIn})`,
      }}
    >
      {/* Sonar rings */}
      <div
        style={{
          position: 'absolute',
          inset: -12,
          borderRadius: '34%',
          border: `2px solid ${THEME.cyan}`,
          transform: `scale(${ring1Scale})`,
          opacity: ring1Opacity,
        }}
      />
      <div
        style={{
          position: 'absolute',
          inset: -12,
          borderRadius: '34%',
          border: `1.5px solid ${THEME.aqua}`,
          transform: `scale(${ring2Scale})`,
          opacity: ring2Opacity,
        }}
      />

      {/* Main badge */}
      <div
        style={{
          width: size,
          height: size,
          borderRadius: size * 0.28,
          background:
            'linear-gradient(145deg, rgba(16, 42, 78, 0.95) 0%, rgba(8, 19, 40, 0.98) 100%)',
          border: '1.5px solid rgba(56, 189, 248, 0.48)',
          boxShadow: `0 0 ${40 * glowPulse}px rgba(56, 189, 248, 0.35), inset 0 1px 1px rgba(255, 255, 255, 0.22)`,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        <svg
          width={size * 0.62}
          height={size * 0.62}
          viewBox="0 0 64 64"
          fill="none"
        >
          <defs>
            <linearGradient id="echoStarGrad" x1="8" y1="8" x2="56" y2="56" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#7DD3FC" />
              <stop offset="50%" stopColor="#22D3EE" />
              <stop offset="100%" stopColor="#10B981" />
            </linearGradient>
          </defs>
          {/* Outer ripple */}
          <circle
            cx="32"
            cy="32"
            r="24"
            stroke="url(#echoStarGrad)"
            strokeOpacity="0.28"
            strokeWidth="1.5"
            strokeDasharray="4 4"
          />
          {/* Four-point EchoSea star */}
          <path
            d="M32 10C33.8 23.2 40.8 30.2 54 32C40.8 33.8 33.8 40.8 32 54C30.2 40.8 23.2 33.8 10 32C23.2 30.2 30.2 23.2 32 10Z"
            fill="url(#echoStarGrad)"
          />
          {/* Accent spark */}
          <circle cx="48" cy="16" r="3" fill="#7DD3FC" />
          <circle cx="16" cy="48" r="2" fill="#10B981" />
        </svg>
      </div>
    </div>
  );
};
