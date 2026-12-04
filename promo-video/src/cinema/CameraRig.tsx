import React from 'react';
import { AbsoluteFill, useCurrentFrame } from 'remotion';

interface CameraRigProps {
  x?: number;
  y?: number;
  scale?: number;
  rotateX?: number;
  rotateY?: number;
  rotateZ?: number;
  blur?: number;
  breathing?: number;
  children: React.ReactNode;
}

export const CameraRig: React.FC<CameraRigProps> = ({
  x = 0,
  y = 0,
  scale = 1,
  rotateX = 0,
  rotateY = 0,
  rotateZ = 0,
  blur = 0,
  breathing = 1,
  children,
}) => {
  const frame = useCurrentFrame();
  const driftX = Math.sin(frame * 0.022) * 5 * breathing;
  const driftY = Math.cos(frame * 0.018) * 4 * breathing;
  const driftRot = Math.sin(frame * 0.015) * 0.35 * breathing;

  return (
    <AbsoluteFill
      style={{
        perspective: 1400,
        overflow: 'hidden',
      }}
    >
      <AbsoluteFill
        style={{
          transformStyle: 'preserve-3d',
          transform: `translate3d(${(x + driftX).toFixed(2)}px, ${(y + driftY).toFixed(2)}px, 0) scale(${scale.toFixed(4)}) rotateX(${rotateX.toFixed(2)}deg) rotateY(${rotateY.toFixed(2)}deg) rotateZ(${(rotateZ + driftRot).toFixed(2)}deg)`,
          filter: blur > 0.2 ? `blur(${blur.toFixed(1)}px)` : undefined,
        }}
      >
        {children}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
