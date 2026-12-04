import React from 'react';
import { interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { SubtitleSegment } from '../scriptData';
import { THEME } from '../theme';

interface SubtitleOverlayProps {
  subtitles: SubtitleSegment[];
}

export const SubtitleOverlay: React.FC<SubtitleOverlayProps> = ({
  subtitles,
}) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const ratio = frame / Math.max(1, durationInFrames);

  const active = subtitles.find(
    (s) => ratio >= s.startRatio && ratio <= s.endRatio
  );

  if (!active) {
    return null;
  }

  const segDuration = Math.max(0.05, active.endRatio - active.startRatio);
  const segProgress = (ratio - active.startRatio) / segDuration;
  const opacity = interpolate(
    segProgress,
    [0, 0.08, 0.9, 1],
    [0, 1, 1, 0],
    { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
  );
  const translateY = interpolate(
    segProgress,
    [0, 0.1],
    [10, 0],
    { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
  );

  return (
    <div
      style={{
        position: 'absolute',
        left: 0,
        right: 0,
        bottom: 34,
        display: 'flex',
        justifyContent: 'center',
        pointerEvents: 'none',
        zIndex: 50,
      }}
    >
      <div
        style={{
          padding: '14px 32px',
          borderRadius: 999,
          background: 'rgba(6, 12, 26, 0.82)',
          border: '1px solid rgba(56, 189, 248, 0.28)',
          boxShadow: '0 14px 40px rgba(0, 0, 0, 0.55)',
          backdropFilter: 'blur(16px)',
          WebkitBackdropFilter: 'blur(16px)',
          opacity,
          transform: `translateY(${translateY}px)`,
        }}
      >
        <span
          style={{
            fontFamily: THEME.fontFamily,
            fontSize: 27,
            fontWeight: 500,
            letterSpacing: '0.03em',
            color: THEME.textPrimary,
            textShadow: '0 2px 8px rgba(0,0,0,0.6)',
          }}
        >
          {active.text}
        </span>
      </div>
    </div>
  );
};
