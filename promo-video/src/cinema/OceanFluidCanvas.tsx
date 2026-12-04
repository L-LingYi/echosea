import React, { useLayoutEffect, useRef } from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame } from 'remotion';
import { hash01 } from '../theme';

interface OceanFluidCanvasProps {
  /** 0 = crimson/amber tension, 1 = bioluminescent cyan/emerald ocean */
  oceanBlend: number;
  /** Optional shockwave progress (0..1) expanding from center */
  shockwave?: number;
}

interface StarParticle {
  x: number;
  y: number;
  z: number;
  speedZ: number;
  size: number;
  phase: number;
  hueOffset: number;
}

const PARTICLES: StarParticle[] = Array.from({ length: 90 }, (_, i) => ({
  x: (hash01(i * 4 + 1) - 0.5) * 2600,
  y: (hash01(i * 4 + 2) - 0.5) * 1600,
  z: 200 + hash01(i * 4 + 3) * 1400,
  speedZ: 2.2 + hash01(i * 4 + 4) * 3.8,
  size: 1.8 + hash01(i * 7 + 1) * 3.4,
  phase: hash01(i * 7 + 2) * Math.PI * 2,
  hueOffset: hash01(i * 7 + 3),
}));

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

export const OceanFluidCanvas: React.FC<OceanFluidCanvasProps> = ({
  oceanBlend,
  shockwave = 0,
}) => {
  const frame = useCurrentFrame();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useLayoutEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const W = 1920;
    const H = 1080;
    const cx = W / 2;
    const cy = H / 2;
    const b = Math.max(0, Math.min(1, oceanBlend));

    // 1. Deep cinematic background gradient
    const bgGrad = ctx.createRadialGradient(
      cx + Math.sin(frame * 0.01) * 140,
      H * 0.18,
      60,
      cx,
      cy,
      1280
    );
    const topR = Math.round(lerp(42, 10, b));
    const topG = Math.round(lerp(12, 34, b));
    const topB = Math.round(lerp(28, 72, b));
    bgGrad.addColorStop(0, `rgb(${topR}, ${topG}, ${topB})`);
    bgGrad.addColorStop(0.55, `rgb(${Math.round(lerp(12, 4, b))}, ${Math.round(lerp(8, 12, b))}, ${Math.round(lerp(20, 28, b))})`);
    bgGrad.addColorStop(1, '#02040B');
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, W, H);

    // 2. Volumetric god-ray light shafts from above
    ctx.save();
    for (let r = 0; r < 5; r++) {
      const angle = -0.35 + r * 0.18 + Math.sin(frame * 0.008 + r) * 0.05;
      const rayX = cx + (r - 2) * 280 + Math.cos(frame * 0.006 + r) * 70;
      const rayGrad = ctx.createLinearGradient(rayX, 0, rayX + Math.sin(angle) * 900, H);
      const rc = b > 0.5 ? '56, 189, 248' : '244, 63, 94';
      rayGrad.addColorStop(0, `rgba(${rc}, ${0.075 + 0.03 * Math.sin(frame * 0.02 + r)})`);
      rayGrad.addColorStop(0.65, `rgba(${rc}, 0.018)`);
      rayGrad.addColorStop(1, 'rgba(0,0,0,0)');

      ctx.beginPath();
      ctx.moveTo(rayX - 60, -40);
      ctx.lineTo(rayX + 60, -40);
      ctx.lineTo(rayX + 260 + Math.sin(angle) * 520, H + 40);
      ctx.lineTo(rayX - 180 + Math.sin(angle) * 520, H + 40);
      ctx.closePath();
      ctx.fillStyle = rayGrad;
      ctx.fill();
    }
    ctx.restore();

    // 3. Dual-layer liquid sine-wave ocean caustics at bottom
    const waveConfigs = [
      { baseY: 860, amp: 34, freq: 0.0042, speed: 0.032, alpha: 0.18, color: b > 0.5 ? '34, 211, 238' : '245, 158, 11' },
      { baseY: 920, amp: 26, freq: 0.006, speed: -0.024, alpha: 0.14, color: b > 0.5 ? '16, 185, 129' : '244, 63, 94' },
    ];
    for (const w of waveConfigs) {
      ctx.beginPath();
      ctx.moveTo(0, H);
      for (let x = 0; x <= W; x += 24) {
        const y =
          w.baseY +
          Math.sin(x * w.freq + frame * w.speed) * w.amp +
          Math.cos(x * w.freq * 1.7 - frame * w.speed * 0.7) * (w.amp * 0.45);
        ctx.lineTo(x, y);
      }
      ctx.lineTo(W, H);
      ctx.closePath();
      const wg = ctx.createLinearGradient(0, w.baseY - 40, 0, H);
      wg.addColorStop(0, `rgba(${w.color}, ${w.alpha})`);
      wg.addColorStop(1, 'rgba(2, 6, 16, 0)');
      ctx.fillStyle = wg;
      ctx.fill();

      // Bright crest stroke
      ctx.beginPath();
      for (let x = 0; x <= W; x += 24) {
        const y =
          w.baseY +
          Math.sin(x * w.freq + frame * w.speed) * w.amp +
          Math.cos(x * w.freq * 1.7 - frame * w.speed * 0.7) * (w.amp * 0.45);
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = `rgba(${w.color}, ${w.alpha * 1.8})`;
      ctx.lineWidth = 1.6;
      ctx.stroke();
    }

    // 4. 3D Perspective-Projected Particle Constellation + Neural Connections
    const focal = 720;
    const projected: { sx: number; sy: number; r: number; alpha: number; color: string }[] = [];

    for (const p of PARTICLES) {
      const z = ((p.z - frame * p.speedZ) % 1400 + 1400) % 1400 + 180;
      const scale = focal / z;
      const sx = cx + (p.x + Math.sin(frame * 0.015 + p.phase) * 55) * scale;
      const sy = cy + (p.y + Math.cos(frame * 0.012 + p.phase) * 40) * scale;

      if (sx < -60 || sx > W + 60 || sy < -60 || sy > H + 60) continue;

      const depthAlpha = Math.min(1, Math.max(0.1, (1600 - z) / 1300));
      const pulse = 0.65 + 0.35 * Math.sin(frame * 0.06 + p.phase);
      const r = Math.max(1.2, p.size * scale);

      const color =
        b > 0.5
          ? p.hueOffset > 0.65
            ? '16, 185, 129'
            : p.hueOffset > 0.3
              ? '56, 189, 248'
              : '129, 140, 248'
          : p.hueOffset > 0.5
            ? '244, 63, 94'
            : '245, 158, 11';

      projected.push({ sx, sy, r, alpha: depthAlpha * pulse * 0.85, color });
    }

    // Draw connecting neural lines between nearby particles
    ctx.lineWidth = 1;
    for (let i = 0; i < projected.length; i++) {
      const a = projected[i];
      for (let j = i + 1; j < projected.length; j++) {
        const p2 = projected[j];
        const dx = a.sx - p2.sx;
        const dy = a.sy - p2.sy;
        const distSq = dx * dx + dy * dy;
        if (distSq < 25600) {
          const dist = Math.sqrt(distSq);
          const lineAlpha = (1 - dist / 160) * 0.22 * Math.min(a.alpha, p2.alpha);
          ctx.strokeStyle = `rgba(${a.color}, ${lineAlpha})`;
          ctx.beginPath();
          ctx.moveTo(a.sx, a.sy);
          ctx.lineTo(p2.sx, p2.sy);
          ctx.stroke();
        }
      }
    }

    // Draw glowing particles
    for (const pt of projected) {
      const g = ctx.createRadialGradient(pt.sx, pt.sy, 0, pt.sx, pt.sy, pt.r * 4.2);
      g.addColorStop(0, `rgba(255, 255, 255, ${pt.alpha})`);
      g.addColorStop(0.3, `rgba(${pt.color}, ${pt.alpha * 0.85})`);
      g.addColorStop(1, `rgba(${pt.color}, 0)`);
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(pt.sx, pt.sy, pt.r * 4.2, 0, Math.PI * 2);
      ctx.fill();
    }

    // 5. Optional Bioluminescent Shockwave Ring
    if (shockwave > 0.001 && shockwave < 1) {
      const radius = interpolate(shockwave, [0, 1], [20, 1450]);
      const swAlpha = interpolate(shockwave, [0, 0.2, 1], [0, 0.95, 0]);
      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(34, 211, 238, ${swAlpha})`;
      ctx.lineWidth = lerp(24, 3, shockwave);
      ctx.shadowColor = '#22D3EE';
      ctx.shadowBlur = 45;
      ctx.stroke();

      // Inner secondary shock ring
      ctx.beginPath();
      ctx.arc(cx, cy, radius * 0.78, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(16, 185, 129, ${swAlpha * 0.65})`;
      ctx.lineWidth = lerp(10, 1.5, shockwave);
      ctx.stroke();
      ctx.restore();
    }

    // 6. Subtle Cinema Vignette
    const vig = ctx.createRadialGradient(cx, cy, 420, cx, cy, 1180);
    vig.addColorStop(0, 'rgba(0,0,0,0)');
    vig.addColorStop(1, 'rgba(2, 4, 11, 0.74)');
    ctx.fillStyle = vig;
    ctx.fillRect(0, 0, W, H);
  }, [frame, oceanBlend, shockwave]);

  return (
    <AbsoluteFill>
      <canvas
        ref={canvasRef}
        width={1920}
        height={1080}
        style={{ width: 1920, height: 1080, display: 'block' }}
      />
    </AbsoluteFill>
  );
};
