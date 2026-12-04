import React from 'react';
import {
  AbsoluteFill,
  Audio,
  Sequence,
  interpolate,
  staticFile,
  useVideoConfig,
} from 'remotion';
import { TransitionSeries, linearTiming } from '@remotion/transitions';
import { fade } from '@remotion/transitions/fade';
import { slide } from '@remotion/transitions/slide';
import audioManifestRaw from './audioManifest.json';
import { ChapterProgressBar } from './components/ChapterProgressBar';
import { OceanBackdrop } from './components/OceanBackdrop';
import { SubtitleOverlay } from './components/SubtitleOverlay';
import { FPS, SCENES, SceneId, TRANSITION_FRAMES } from './scriptData';
import { Scene1Intro } from './scenes/Scene1Intro';
import { Scene2Gatekeeper } from './scenes/Scene2Gatekeeper';
import { Scene3Memory } from './scenes/Scene3Memory';
import { Scene4Emotion } from './scenes/Scene4Emotion';
import { Scene5AntiAI } from './scenes/Scene5AntiAI';
import { Scene6Multimodal } from './scenes/Scene6Multimodal';
import { Scene7Console } from './scenes/Scene7Console';
import { Scene8Outro } from './scenes/Scene8Outro';

interface SceneAudioEntry {
  file: string;
  audioDurationSec?: number;
  durationSec: number;
}

interface AudioManifest {
  hasAudio: boolean;
  bgmFile: string | null;
  scenes: Partial<Record<SceneId, SceneAudioEntry>>;
}

const audioManifest = audioManifestRaw as AudioManifest;

const SCENE_COMPONENTS: Record<SceneId, React.FC> = {
  intro: Scene1Intro,
  gatekeeper: Scene2Gatekeeper,
  memory: Scene3Memory,
  emotion: Scene4Emotion,
  anti_ai: Scene5AntiAI,
  multimodal: Scene6Multimodal,
  console: Scene7Console,
  outro: Scene8Outro,
};

export function getSceneDurationFrames(sceneId: SceneId, defaultSec: number): number {
  const entry = audioManifest.scenes?.[sceneId];
  const sec = entry?.durationSec ?? defaultSec;
  return Math.round(sec * FPS);
}

export function getTotalDurationInFrames(): number {
  const sumFrames = SCENES.reduce(
    (acc, scene) => acc + getSceneDurationFrames(scene.id, scene.defaultDurationSec),
    0
  );
  const numTransitions = SCENES.length - 1;
  return sumFrames - numTransitions * TRANSITION_FRAMES;
}

export const EchoSeaPromo: React.FC = () => {
  const { durationInFrames } = useVideoConfig();

  return (
    <AbsoluteFill>
      {/* Persistent deep-ocean bioluminescent backdrop */}
      <OceanBackdrop />

      {/* Background music (if generated) */}
      {audioManifest.hasAudio && audioManifest.bgmFile && (
        <Audio
          loop
          src={staticFile(audioManifest.bgmFile)}
          volume={(f) => {
            const fadeIn = interpolate(f, [0, 90], [0, 0.17], {
              extrapolateLeft: 'clamp',
              extrapolateRight: 'clamp',
            });
            const fadeOut = interpolate(
              f,
              [Math.max(91, durationInFrames - 180), durationInFrames],
              [0.17, 0],
              { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
            );
            return Math.min(fadeIn, fadeOut);
          }}
        />
      )}

      {/* Scene sequence with smooth transitions */}
      <TransitionSeries>
        {SCENES.map((scene, idx) => {
          const SceneComponent = SCENE_COMPONENTS[scene.id];
          const sceneFrames = getSceneDurationFrames(
            scene.id,
            scene.defaultDurationSec
          );
          const sceneAudio = audioManifest.scenes?.[scene.id];

          const transitionPresentation =
            idx % 2 === 0
              ? fade()
              : slide({ direction: 'from-right' });

          return (
            <React.Fragment key={scene.id}>
              <TransitionSeries.Sequence durationInFrames={sceneFrames}>
                <AbsoluteFill>
                  <SceneComponent />
                  <ChapterProgressBar activeSceneId={scene.id} />
                  <SubtitleOverlay subtitles={scene.subtitles} />
                  {audioManifest.hasAudio && sceneAudio?.file && (
                    <Sequence from={18}>
                      <Audio src={staticFile(sceneAudio.file)} volume={1} />
                    </Sequence>
                  )}
                </AbsoluteFill>
              </TransitionSeries.Sequence>
              {idx < SCENES.length - 1 && (
                <TransitionSeries.Transition
                  presentation={transitionPresentation as any}
                  timing={linearTiming({ durationInFrames: TRANSITION_FRAMES })}
                />
              )}
            </React.Fragment>
          );
        })}
      </TransitionSeries>
    </AbsoluteFill>
  );
};
