import React from 'react';
import { Composition } from 'remotion';
import { EchoSeaPromo, getTotalDurationInFrames } from './EchoSeaPromo';
import { FPS } from './scriptData';

export const RemotionRoot: React.FC = () => {
  return (
    <Composition
      id="EchoSeaPromo"
      component={EchoSeaPromo}
      durationInFrames={getTotalDurationInFrames()}
      fps={FPS}
      width={1920}
      height={1080}
    />
  );
};
