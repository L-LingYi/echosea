import React from 'react';
import { interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { SCENES, SceneId } from '../scriptData';
import { THEME } from '../theme';

interface ChapterProgressBarProps {
  activeSceneId: SceneId;
}

export const ChapterProgressBar: React.FC<ChapterProgressBarProps> = ({
  activeSceneId,
}) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const progress = Math.min(1, Math.max(0, frame / Math.max(1, durationInFrames)));
  const activeIdx = SCENES.findIndex((s) => s.id === activeSceneId);

  return (
    <div
      style={{
        position: 'absolute',
        top: 20,
        left: 90,
        right: 90,
        zIndex: 45,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 10,
        padding: '8px 18px',
        borderRadius: 999,
        background: 'rgba(6, 12, 26, 0.72)',
        border: '1px solid rgba(148, 163, 184, 0.16)',
        backdropFilter: 'blur(14px)',
        WebkitBackdropFilter: 'blur(14px)',
        pointerEvents: 'none',
      }}
    >
      {SCENES.map((s, idx) => {
        const isDone = idx < activeIdx;
        const isCurrent = idx === activeIdx;
        const fillWidth = isDone ? 100 : isCurrent ? progress * 100 : 0;
        const dotPulse = isCurrent
          ? interpolate(Math.sin(frame * 0.14), [-1, 1], [0.7, 1.25])
          : 1;

        return (
          <div
            key={s.id}
            style={{
              flex: 1,
              display: 'flex',
              flexDirection: 'column',
              gap: 5,
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                fontFamily: THEME.fontFamily,
                fontSize: 14,
                fontWeight: isCurrent ? 700 : 500,
                color: isCurrent
                  ? THEME.cyan
                  : isDone
                    ? '#CBD5E1'
                    : THEME.textMuted,
              }}
            >
              <span
                style={{
                  width: 6,
                  height: 6,
                  borderRadius: '50%',
                  background: isCurrent
                    ? THEME.cyan
                    : isDone
                      ? THEME.emerald
                      : 'rgba(148, 163, 184, 0.3)',
                  boxShadow: isCurrent ? `0 0 10px ${THEME.cyan}` : 'none',
                  transform: `scale(${dotPulse})`,
                }}
              />
              <span style={{ whiteSpace: 'nowrap' }}>{s.chapterLabel}</span>
            </div>
            <div
              style={{
                height: 3,
                borderRadius: 999,
                background: 'rgba(148, 163, 184, 0.14)',
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  width: `${fillWidth}%`,
                  height: '100%',
                  borderRadius: 999,
                  background: isDone
                    ? THEME.emerald
                    : `linear-gradient(90deg, ${THEME.cyan}, ${THEME.aqua})`,
                }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
};
