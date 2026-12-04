import React from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame } from 'remotion';
import { hash01, THEME } from '../theme';

const PARTICLES = Array.from({ length: 46 }, (_, i) => ({
  id: i,
  x: hash01(i * 3 + 1) * 1920,
  y: hash01(i * 3 + 2) * 1080,
  size: 2 + hash01(i * 3 + 3) * 4.5,
  speedY: 0.25 + hash01(i * 5 + 1) * 0.7,
  driftAmp: 12 + hash01(i * 5 + 2) * 28,
  phase: hash01(i * 5 + 3) * Math.PI * 2,
  color:
    i % 4 === 0
      ? THEME.emerald
      : i % 3 === 0
        ? THEME.indigo
        : i % 2 === 0
          ? THEME.aqua
          : THEME.cyan,
  opacityBase: 0.22 + hash01(i * 7 + 1) * 0.55,
}));

export const OceanBackdrop: React.FC = () => {
  const frame = useCurrentFrame();

  const orb1X = 320 + Math.sin(frame * 0.008) * 120;
  const orb1Y = 220 + Math.cos(frame * 0.006) * 80;

  const orb2X = 1540 + Math.cos(frame * 0.007) * 130;
  const orb2Y = 760 + Math.sin(frame * 0.009) * 90;

  const orb3X = 960 + Math.sin(frame * 0.005 + 1.5) * 180;
  const orb3Y = 520 + Math.cos(frame * 0.006 + 0.8) * 90;

  const gridShift = (frame * 0.65) % 80;

  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(ellipse at 50% 0%, #0D1B36 0%, ${THEME.bgDeep} 68%, #02050D 100%)`,
        overflow: 'hidden',
      }}
    >
      {/* Volumetric deep-ocean bioluminescent orbs */}
      <div
        style={{
          position: 'absolute',
          left: orb1X - 420,
          top: orb1Y - 420,
          width: 840,
          height: 840,
          borderRadius: '50%',
          background:
            'radial-gradient(circle, rgba(56,189,248,0.18) 0%, rgba(34,211,238,0.06) 45%, transparent 72%)',
          filter: 'blur(36px)',
        }}
      />
      <div
        style={{
          position: 'absolute',
          left: orb2X - 460,
          top: orb2Y - 460,
          width: 920,
          height: 920,
          borderRadius: '50%',
          background:
            'radial-gradient(circle, rgba(16,185,129,0.14) 0%, rgba(56,189,248,0.05) 48%, transparent 74%)',
          filter: 'blur(42px)',
        }}
      />
      <div
        style={{
          position: 'absolute',
          left: orb3X - 500,
          top: orb3Y - 500,
          width: 1000,
          height: 1000,
          borderRadius: '50%',
          background:
            'radial-gradient(circle, rgba(129,140,248,0.11) 0%, rgba(56,189,248,0.03) 50%, transparent 75%)',
          filter: 'blur(48px)',
        }}
      />

      {/* Subtle perspective sonar floor grid */}
      <div
        style={{
          position: 'absolute',
          left: '-15%',
          right: '-15%',
          bottom: -140,
          height: 520,
          transform: 'perspective(900px) rotateX(68deg)',
          backgroundImage: `
            linear-gradient(to right, rgba(56, 189, 248, 0.075) 1px, transparent 1px),
            linear-gradient(to bottom, rgba(56, 189, 248, 0.075) 1px, transparent 1px)
          `,
          backgroundSize: '80px 80px',
          backgroundPosition: `0px ${gridShift}px`,
          maskImage:
            'linear-gradient(to top, rgba(0,0,0,0.65) 0%, rgba(0,0,0,0.15) 60%, transparent 100%)',
          WebkitMaskImage:
            'linear-gradient(to top, rgba(0,0,0,0.65) 0%, rgba(0,0,0,0.15) 60%, transparent 100%)',
        }}
      />

      {/* Rising bioluminescent particles */}
      {PARTICLES.map((p) => {
        const y = ((p.y - frame * p.speedY) % 1140 + 1140) % 1140 - 30;
        const x = p.x + Math.sin(frame * 0.02 + p.phase) * p.driftAmp;
        const pulse = interpolate(
          Math.sin(frame * 0.04 + p.phase),
          [-1, 1],
          [0.45, 1]
        );
        return (
          <div
            key={p.id}
            style={{
              position: 'absolute',
              left: x,
              top: y,
              width: p.size,
              height: p.size,
              borderRadius: '50%',
              backgroundColor: p.color,
              opacity: p.opacityBase * pulse,
              boxShadow: `0 0 ${p.size * 3.5}px ${p.color}`,
            }}
          />
        );
      })}

      {/* Subtle cinematic vignette */}
      <AbsoluteFill
        style={{
          background:
            'radial-gradient(ellipse at center, transparent 58%, rgba(2, 5, 13, 0.72) 100%)',
          pointerEvents: 'none',
        }}
      />
    </AbsoluteFill>
  );
};
