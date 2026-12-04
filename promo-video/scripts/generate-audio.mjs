import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import dotenv from 'dotenv';
import { GoogleGenAI } from '@google/genai';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const projectRoot = path.resolve(__dirname, '..');
const repoRoot = path.resolve(projectRoot, '..');

dotenv.config({ path: path.join(projectRoot, '.env') });
dotenv.config({ path: path.join(repoRoot, '.env'), override: false });

const forceRegen = process.argv.includes('--force');
const apiKey = process.env.GEMINI_API_KEY || process.env.GOOGLE_API_KEY;
if (!apiKey) {
  console.error(
    'MISSING_GEMINI_API_KEY: Please set GEMINI_API_KEY (or GOOGLE_API_KEY) in promo-video/.env or your environment.'
  );
  process.exit(2);
}

const scenesMeta = [
  {
    id: 'intro',
    index: 1,
    defaultDurationSec: 8.0,
    narration:
      '大多数聊天机器人只会机械抢答。而 EchoSea 回声海，是一套真正懂社交节奏的二十四小时云端拟人陪伴系统。',
  },
  {
    id: 'gatekeeper',
    index: 2,
    defaultDurationSec: 9.5,
    narration:
      '它能读懂群聊空气。三层归属门卫自动过滤刷屏水词，该静默时静默，该回应时用表情或自然语调恰到好处地接话。',
  },
  {
    id: 'memory',
    index: 3,
    defaultDurationSec: 10.5,
    narration:
      '内置五层半隔离意识海与双层情感核心。私聊隐私绝不带入群聊，凌晨离线反思记住你的喜好与纪念日，带来有边界的温暖。',
  },
  {
    id: 'multimodal',
    index: 4,
    defaultDurationSec: 9.5,
    narration:
      '能看懂图片与动图，会自动收图斗图，更能带着情感标签娓娓道来；需要时自主联网检索，全天候作息陪伴。',
  },
  {
    id: 'console',
    index: 5,
    defaultDurationSec: 10.0,
    narration:
      '更配备全链路云端运维控制台。Token 趋势、六大模型槽位主备自愈、意识海记忆管理，一切尽在掌控。',
  },
  {
    id: 'outro',
    index: 6,
    defaultDurationSec: 7.5,
    narration:
      '一条 Docker Compose 命令即可启航。EchoSea 回声海，让每一次回响，都有温度。',
  },
];

function parseWavDurationSec(buffer) {
  if (buffer.length < 44 || buffer.toString('ascii', 0, 4) !== 'RIFF') {
    throw new Error('Invalid WAV header returned from TTS');
  }
  let offset = 12;
  let sampleRate = 24000;
  let numChannels = 1;
  let bitsPerSample = 16;
  let dataSize = 0;

  while (offset + 8 <= buffer.length) {
    const chunkId = buffer.toString('ascii', offset, offset + 4);
    const chunkSize = buffer.readUInt32LE(offset + 4);
    if (chunkId === 'fmt ') {
      numChannels = buffer.readUInt16LE(offset + 10);
      sampleRate = buffer.readUInt32LE(offset + 12);
      bitsPerSample = buffer.readUInt16LE(offset + 22);
    } else if (chunkId === 'data') {
      dataSize = chunkSize;
      break;
    }
    offset += 8 + chunkSize + (chunkSize % 2);
  }

  const byteRate = sampleRate * numChannels * (bitsPerSample / 8);
  if (byteRate <= 0 || dataSize <= 0) {
    throw new Error('Could not determine WAV duration');
  }
  return dataSize / byteRate;
}

function extFromMime(mimeType) {
  if (!mimeType) return 'mp3';
  if (mimeType.includes('wav')) return 'wav';
  if (mimeType.includes('mpeg') || mimeType.includes('mp3')) return 'mp3';
  if (mimeType.includes('ogg')) return 'ogg';
  if (mimeType.includes('aac') || mimeType.includes('mp4')) return 'm4a';
  return 'mp3';
}

function synthAmbientOceanWav(outPath, durationSec = 82) {
  const sampleRate = 44100;
  const numChannels = 2;
  const bitsPerSample = 16;
  const totalSamples = Math.floor(sampleRate * durationSec);
  const dataBytes = totalSamples * numChannels * (bitsPerSample / 8);
  const buf = Buffer.alloc(44 + dataBytes);

  // RIFF header
  buf.write('RIFF', 0, 'ascii');
  buf.writeUInt32LE(36 + dataBytes, 4);
  buf.write('WAVE', 8, 'ascii');
  buf.write('fmt ', 12, 'ascii');
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20); // PCM
  buf.writeUInt16LE(numChannels, 22);
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * numChannels * (bitsPerSample / 8), 28);
  buf.writeUInt16LE(numChannels * (bitsPerSample / 8), 32);
  buf.writeUInt16LE(bitsPerSample, 34);
  buf.write('data', 36, 'ascii');
  buf.writeUInt32LE(dataBytes, 40);

  // Warm deep-ocean chord progression (Cmaj9 -> Am9 -> Fmaj9 -> G6), 8s each
  const chords = [
    { root: 65.41, notes: [130.81, 164.81, 196.0, 246.94, 293.66] }, // Cmaj9
    { root: 55.0, notes: [110.0, 164.81, 196.0, 246.94, 329.63] },  // Am9
    { root: 87.31, notes: [174.61, 220.0, 261.63, 329.63, 392.0] }, // Fmaj9
    { root: 98.0, notes: [196.0, 246.94, 293.66, 329.63, 440.0] },  // G6
  ];
  const arpNotes = [523.25, 659.25, 783.99, 987.77, 783.99, 659.25, 587.33, 493.88];
  const chordLen = 8.0;
  const stepDur = 60 / 94 / 2; // 94 BPM eighth notes (~0.319s)
  const twoPi = Math.PI * 2;

  for (let i = 0; i < totalSamples; i++) {
    const t = i / sampleRate;
    const chordFloat = t / chordLen;
    const chordIdx = Math.floor(chordFloat) % chords.length;
    const nextIdx = (chordIdx + 1) % chords.length;
    const localT = chordFloat - Math.floor(chordFloat);
    // Smooth 1.2s crossfade at end of each chord
    const fadeStart = 1 - 1.2 / chordLen;
    const blend =
      localT > fadeStart
        ? (localT - fadeStart) / (1 - fadeStart)
        : 0;
    const smoothBlend = blend * blend * (3 - 2 * blend);

    const cA = chords[chordIdx];
    const cB = chords[nextIdx];

    let padL = 0;
    let padR = 0;
    for (let n = 0; n < cA.notes.length; n++) {
      const fA = cA.notes[n];
      const fB = cB.notes[n];
      const detune = (n % 2 === 0 ? 1 : -1) * 0.0025;
      const wA =
        0.75 * Math.sin(twoPi * fA * (1 + detune) * t + n) +
        0.25 * Math.sin(twoPi * fA * 2 * t + n * 0.5);
      const wB =
        0.75 * Math.sin(twoPi * fB * (1 + detune) * t + n) +
        0.25 * Math.sin(twoPi * fB * 2 * t + n * 0.5);
      const wR_A =
        0.75 * Math.sin(twoPi * fA * (1 - detune) * t + n + 0.4) +
        0.25 * Math.sin(twoPi * fA * 2 * t + n * 0.7);
      const wR_B =
        0.75 * Math.sin(twoPi * fB * (1 - detune) * t + n + 0.4) +
        0.25 * Math.sin(twoPi * fB * 2 * t + n * 0.7);
      padL += wA * (1 - smoothBlend) + wB * smoothBlend;
      padR += wR_A * (1 - smoothBlend) + wR_B * smoothBlend;
    }
    padL *= 0.085;
    padR *= 0.085;

    // Gentle sub-bass root pulse at 94 BPM
    const beatPulse = 0.65 + 0.35 * Math.sin(twoPi * (94 / 60) * t);
    const subA = Math.sin(twoPi * cA.root * t);
    const subB = Math.sin(twoPi * cB.root * t);
    const sub = (subA * (1 - smoothBlend) + subB * smoothBlend) * 0.17 * beatPulse;

    // Crystalline soft arpeggio
    const stepIdx = Math.floor(t / stepDur);
    const stepLocal = t - stepIdx * stepDur;
    const arpFreq = arpNotes[stepIdx % arpNotes.length];
    const env = Math.exp(-stepLocal * 6.5) * (1 - Math.exp(-stepLocal * 90));
    const arpTone =
      (Math.sin(twoPi * arpFreq * t) + 0.25 * Math.sin(twoPi * arpFreq * 2 * t)) *
      env *
      0.065;
    const pan = 0.5 + 0.32 * Math.sin(stepIdx * 0.8);
    const arpL = arpTone * (1 - pan);
    const arpR = arpTone * pan;

    // Master envelope (2s fade-in, 3s fade-out)
    let masterEnv = 1.0;
    if (t < 2.0) masterEnv = t / 2.0;
    else if (t > durationSec - 3.0) masterEnv = Math.max(0, (durationSec - t) / 3.0);

    const sampleL = Math.max(-0.92, Math.min(0.92, (padL + sub + arpL) * masterEnv * 0.88));
    const sampleR = Math.max(-0.92, Math.min(0.92, (padR + sub + arpR) * masterEnv * 0.88));

    const offset = 44 + i * 4;
    buf.writeInt16LE(Math.round(sampleL * 32767), offset);
    buf.writeInt16LE(Math.round(sampleR * 32767), offset + 2);
  }

  fs.writeFileSync(outPath, buf);
}

const audioDir = path.join(projectRoot, 'public', 'audio');
fs.mkdirSync(audioDir, { recursive: true });

const client = new GoogleGenAI({
  apiKey,
  httpOptions: { apiVersion: 'v1beta' },
});

const voiceName = process.env.GEMINI_TTS_VOICE || 'Kore';
const manifest = {
  hasAudio: true,
  bgmSource: 'lyria',
  bgmFile: null,
  scenes: {},
};

console.log(`Processing 6 Chinese voiceovers (gemini-3.8-flash-tts, voice: ${voiceName})...`);

for (const scene of scenesMeta) {
  const fileName = `scene-${scene.index}.wav`;
  const outPath = path.join(audioDir, fileName);

  if (!forceRegen && fs.existsSync(outPath) && fs.statSync(outPath).size > 10240) {
    const wavBuf = fs.readFileSync(outPath);
    const wavDurationSec = parseWavDurationSec(wavBuf);
    const sceneDurationSec = Math.max(
      scene.defaultDurationSec,
      Math.ceil((wavDurationSec + 1.1) * 10) / 10
    );
    manifest.scenes[scene.id] = {
      file: `audio/${fileName}`,
      wavDurationSec: Number(wavDurationSec.toFixed(2)),
      durationSec: sceneDurationSec,
    };
    console.log(
      `  [Scene ${scene.index}: ${scene.id}] reused ${fileName} (${wavDurationSec.toFixed(2)}s audio -> ${sceneDurationSec}s scene)`
    );
    continue;
  }

  const interaction = await client.interactions.create({
    model: 'gemini-3.8-flash-tts',
    input: [
      {
        type: 'user_input',
        content: [
          {
            type: 'text',
            text: scene.narration,
            annotations: [
              {
                type: 'speech_metadata',
                style:
                  'warm, calm, modern tech keynote narrator in natural Mandarin Chinese, clear articulation, subtle emotional warmth, cinematic pacing',
              },
            ],
          },
        ],
      },
    ],
    response_format: { type: 'audio' },
    generation_config: {
      speech_config: [{ voice: voiceName }],
    },
  });

  if (!interaction.output_audio?.data) {
    throw new Error(`No audio data returned for scene ${scene.id}`);
  }

  const wavBuf = Buffer.from(interaction.output_audio.data, 'base64');
  fs.writeFileSync(outPath, wavBuf);

  const wavDurationSec = parseWavDurationSec(wavBuf);
  const sceneDurationSec = Math.max(
    scene.defaultDurationSec,
    Math.ceil((wavDurationSec + 1.1) * 10) / 10
  );

  manifest.scenes[scene.id] = {
    file: `audio/${fileName}`,
    wavDurationSec: Number(wavDurationSec.toFixed(2)),
    durationSec: sceneDurationSec,
  };
  console.log(
    `  [Scene ${scene.index}: ${scene.id}] -> ${fileName} (${wavDurationSec.toFixed(2)}s audio -> ${sceneDurationSec}s scene)`
  );
}

console.log('Generating ambient deep-ocean keynote BGM...');
let bgmDone = false;

try {
  const bgmInteraction = await client.interactions.create({
    model: 'lyria-3-clip-preview',
    input:
      'Modern minimalist ambient electronic instrumental background music for a sleek tech product keynote video, deep ocean bioluminescent atmosphere, warm analog synth pads, crystalline soft arpeggios, gentle pulsing sub-bass, emotional and inspiring, 94 BPM, strictly instrumental with no vocals',
  });
  if (bgmInteraction.output_audio?.data) {
    const bgmExt = extFromMime(bgmInteraction.output_audio.mime_type);
    const bgmFileName = `bgm.${bgmExt}`;
    const bgmOutPath = path.join(audioDir, bgmFileName);
    fs.writeFileSync(bgmOutPath, Buffer.from(bgmInteraction.output_audio.data, 'base64'));
    manifest.bgmFile = `audio/${bgmFileName}`;
    manifest.bgmSource = 'lyria-3-clip-preview';
    bgmDone = true;
    console.log(`  [BGM] -> ${bgmFileName} via lyria-3-clip-preview`);
  }
} catch (err) {
  console.warn(`  [BGM] lyria-3-clip-preview unavailable (${err?.status || err?.message}), synthesizing local deep-ocean ambient WAV...`);
}

if (!bgmDone) {
  const bgmFileName = 'bgm.wav';
  const bgmOutPath = path.join(audioDir, bgmFileName);
  synthAmbientOceanWav(bgmOutPath, 82);
  manifest.bgmFile = `audio/${bgmFileName}`;
  manifest.bgmSource = 'procedural-ambient-wav';
  console.log(`  [BGM] -> ${bgmFileName} (82.0s stereo 44.1kHz ambient synth WAV)`);
}

const manifestPath = path.join(projectRoot, 'src', 'audioManifest.json');
fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n', 'utf-8');
console.log(`Updated ${manifestPath}`);
