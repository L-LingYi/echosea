import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import dotenv from 'dotenv';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const projectRoot = path.resolve(__dirname, '..');
const repoRoot = path.resolve(projectRoot, '..');

dotenv.config({ path: path.join(projectRoot, '.env') });
dotenv.config({ path: path.join(repoRoot, '.env'), override: false });

const forceRegen = process.argv.includes('--force');
const apiKey = process.env.DOUBAO_API_KEY;
if (!apiKey) {
  console.error(
    'MISSING_DOUBAO_API_KEY: Please set DOUBAO_API_KEY in promo-video/.env or your environment.'
  );
  process.exit(2);
}

const speaker = process.env.DOUBAO_SPEAKER || 'multi_male_ruyayichen_v3_uranus_bigtts';
const endpoint = `https://voice.cn-beijing.volces.com/api/v3/text-to-speech/${encodeURIComponent(speaker)}/streaming`;

const scenesMeta = [
  {
    id: 'intro',
    index: 1,
    defaultDurationSec: 17.5,
    speed: 1.0,
    contextText:
      '沉稳儒雅且富有悬念感的科技发布会旁白，前半句提问略带思考停顿，引出 EchoSea 回声海时明亮坚定',
    narrationTagged:
      '[curious]为什么大多数群聊机器人，总是满屏 AI 味、抢话刷屏、聊完就忘？[thoughtful]因为它们只是把对话直接丢给大模型。[confident]而 EchoSea 回声海，是一套专为真实社交节奏打造、单核两 G 内存即可 24 小时常驻运行的开源拟人陪伴系统。',
  },
  {
    id: 'gatekeeper',
    index: 2,
    defaultDurationSec: 19.5,
    speed: 1.03,
    contextText:
      '干练透彻的技术解析语气，讲到“学会闭嘴”时停顿强调，后半段节奏流畅有力',
    narrationTagged:
      '[serious]要像真人一样融入群聊，第一步是学会闭嘴。[confident]EchoSea 通过三层归属门卫与 Redis 滑动时间窗，实时识别刷屏水词、热聊氛围与直接呼唤；[soft]在多人水词刷屏时静默拦截，热聊时只用轻巧的表情回应替代刷屏，[confident]只有真正需要时才自然切入，彻底告别尴尬抢答。',
  },
  {
    id: 'memory',
    index: 3,
    defaultDurationSec: 21.0,
    speed: 1.0,
    contextText:
      '温润深邃并带有架构厚重感的旁白语气，在隐私隔离处沉稳笃定',
    narrationTagged:
      '[thoughtful]记忆决定陪伴的深度。[confident]EchoSea 基于 PostgreSQL 17 与 pgvector 构建五层意识海：工作记忆承接 30 分钟群转私聊上下文，边缘旁听浓缩群聊脉络，情景档案记住重要纪念日；[serious]更关键的是在 SQL 层面严格划分群聊与私聊记忆域，私聊隐私绝不带入群聊，[reassuring]凌晨离线反思自动沉淀熟人画像与群黑话。',
  },
  {
    id: 'emotion',
    index: 4,
    defaultDurationSec: 19.5,
    speed: 1.0,
    contextText:
      '理性精密与细腻温度并存的纪录片解说语气，三速通道切换清晰，结尾柔和舒缓',
    narrationTagged:
      '[thoughtful]为了避免传统 AI 对话中的情感失忆与跨人串台，[confident]EchoSea 设计了三速异步 PAD 情感核心：快通道以 1.5 小时半衰期独立追踪每位群友的情绪波动；中通道在后台零 Token 消耗演化全局心境与社交电量；[soft]慢通道用 14 天有界指数移动平均沉淀关系信任度，结合隐式认知评估，[reassuring]输出有边界的温暖。',
  },
  {
    id: 'anti_ai',
    index: 5,
    defaultDurationSec: 20.5,
    speed: 1.04,
    contextText:
      '爽快利落、对比鲜明的解说语气，带着打破传统模板腔的痛快感',
    narrationTagged:
      '[curious]如何彻底消除令人出戏的 AI 味？[confident]EchoSea 在生成与投递之间加入多重净化引擎：先由 HUMA 防套话冷却器扫描最近五轮回复，拦截重复起手式、说教反问与二元对比句；[happy]再通过文本清洗剥离加粗标题与机械敬语，拆分为多条短气泡按真实打字延迟逐句发出，[serious]同时内置防提示词注入安全护栏。',
  },
  {
    id: 'multimodal',
    index: 6,
    defaultDurationSec: 18.5,
    speed: 1.03,
    contextText:
      '轻快灵动、充满惊喜感与画面感的语气，展现多模态互动的鲜活感',
    narrationTagged:
      '[happy]不止文字聊天。[chuckles]它能用感知哈希去重并抽帧看懂动图，自动从群聊收集热门表情包适时斗图；[excited]接入豆包语音合成 3.0，根据语气标签逐段演绎喜怒哀乐；[confident]遇到时效问题还能通过标准函数调用自主联网检索，免去额外搜索 API 费用，[reassuring]配合 24 小时作息日程全天候陪伴。',
  },
  {
    id: 'console',
    index: 7,
    defaultDurationSec: 18.0,
    speed: 1.0,
    contextText:
      '专业自信、稳健精密的旗舰产品发布会语气，咬字清晰稳重',
    narrationTagged:
      '[confident]强大的内核同样配备全链路可视化运维控制台。你可以实时观测 Token 消耗、Prompt Cache 命中率与首字延迟；[serious]主脑、门卫、反思、视觉、语音与搜索六大能力槽位支持 429 自动熔断与半开自愈；[confident]所有 API Key 经 AES-256-GCM 加密存库，意识海记忆也能随时审计与一键连根忘却。',
  },
  {
    id: 'outro',
    index: 8,
    defaultDurationSec: 15.5,
    speed: 0.96,
    contextText:
      '诚挚温暖、收束有力并带着邀约感的语气，最后两句放慢语速、深情落幕',
    narrationTagged:
      '[confident]核心服务实测常驻仅需 85 兆内存，一条 Docker Compose 命令即可完整部署，原生适配 SnowLuma 网关。[happy]项目的完整开源地址与部署文档，我已经贴在视频简介里了，欢迎自取体验。[slow][reassuring]EchoSea 回声海，让每一次回响，都有温度。',
  },
];

function findFfprobe() {
  const candidates = [
    path.join(projectRoot, 'node_modules', '@remotion', 'compositor-win32-x64', 'ffprobe.exe'),
    'ffprobe',
  ];
  for (const c of candidates) {
    if (c === 'ffprobe' || fs.existsSync(c)) return c;
  }
  return null;
}

function measureMp3DurationSec(filePath) {
  const ffprobe = findFfprobe();
  if (ffprobe) {
    try {
      const out = execFileSync(
        ffprobe,
        ['-v', 'error', '-show_entries', 'format=duration', '-of', 'default=noprint_wrappers=1:nokey=1', filePath],
        { encoding: 'utf-8' }
      ).trim();
      const val = Number.parseFloat(out);
      if (Number.isFinite(val) && val > 0.5) return val;
    } catch {
      // Fall through
    }
  }
  const buf = fs.readFileSync(filePath);
  return Math.max(1.0, (buf.length * 8) / 160000);
}

function synthAmbientOceanWav(outPath, durationSec = 200) {
  const sampleRate = 44100;
  const numChannels = 2;
  const bitsPerSample = 16;
  const totalSamples = Math.floor(sampleRate * durationSec);
  const dataBytes = totalSamples * numChannels * (bitsPerSample / 8);
  const buf = Buffer.alloc(44 + dataBytes);

  buf.write('RIFF', 0, 'ascii');
  buf.writeUInt32LE(36 + dataBytes, 4);
  buf.write('WAVE', 8, 'ascii');
  buf.write('fmt ', 12, 'ascii');
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(numChannels, 22);
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * numChannels * (bitsPerSample / 8), 28);
  buf.writeUInt16LE(numChannels * (bitsPerSample / 8), 32);
  buf.writeUInt16LE(bitsPerSample, 34);
  buf.write('data', 36, 'ascii');
  buf.writeUInt32LE(dataBytes, 40);

  const chords = [
    { root: 65.41, notes: [130.81, 164.81, 196.0, 246.94, 293.66] },
    { root: 55.0, notes: [110.0, 164.81, 196.0, 246.94, 329.63] },
    { root: 87.31, notes: [174.61, 220.0, 261.63, 329.63, 392.0] },
    { root: 98.0, notes: [196.0, 246.94, 293.66, 329.63, 440.0] },
  ];
  const arpNotes = [523.25, 659.25, 783.99, 987.77, 783.99, 659.25, 587.33, 493.88];
  const chordLen = 8.0;
  const stepDur = 60 / 94 / 2;
  const twoPi = Math.PI * 2;

  for (let i = 0; i < totalSamples; i++) {
    const t = i / sampleRate;
    const chordFloat = t / chordLen;
    const chordIdx = Math.floor(chordFloat) % chords.length;
    const nextIdx = (chordIdx + 1) % chords.length;
    const localT = chordFloat - Math.floor(chordFloat);
    const fadeStart = 1 - 1.2 / chordLen;
    const blend = localT > fadeStart ? (localT - fadeStart) / (1 - fadeStart) : 0;
    const smoothBlend = blend * blend * (3 - 2 * blend);

    const cA = chords[chordIdx];
    const cB = chords[nextIdx];

    let padL = 0;
    let padR = 0;
    for (let n = 0; n < cA.notes.length; n++) {
      const fA = cA.notes[n];
      const fB = cB.notes[n];
      const detune = (n % 2 === 0 ? 1 : -1) * 0.0025;
      const wA = 0.75 * Math.sin(twoPi * fA * (1 + detune) * t + n) + 0.25 * Math.sin(twoPi * fA * 2 * t + n * 0.5);
      const wB = 0.75 * Math.sin(twoPi * fB * (1 + detune) * t + n) + 0.25 * Math.sin(twoPi * fB * 2 * t + n * 0.5);
      const wR_A = 0.75 * Math.sin(twoPi * fA * (1 - detune) * t + n + 0.4) + 0.25 * Math.sin(twoPi * fA * 2 * t + n * 0.7);
      const wR_B = 0.75 * Math.sin(twoPi * fB * (1 - detune) * t + n + 0.4) + 0.25 * Math.sin(twoPi * fB * 2 * t + n * 0.7);
      padL += wA * (1 - smoothBlend) + wB * smoothBlend;
      padR += wR_A * (1 - smoothBlend) + wR_B * smoothBlend;
    }
    padL *= 0.085;
    padR *= 0.085;

    const beatPulse = 0.65 + 0.35 * Math.sin(twoPi * (94 / 60) * t);
    const subA = Math.sin(twoPi * cA.root * t);
    const subB = Math.sin(twoPi * cB.root * t);
    const sub = (subA * (1 - smoothBlend) + subB * smoothBlend) * 0.17 * beatPulse;

    const stepIdx = Math.floor(t / stepDur);
    const stepLocal = t - stepIdx * stepDur;
    const arpFreq = arpNotes[stepIdx % arpNotes.length];
    const env = Math.exp(-stepLocal * 6.5) * (1 - Math.exp(-stepLocal * 90));
    const arpTone = (Math.sin(twoPi * arpFreq * t) + 0.25 * Math.sin(twoPi * arpFreq * 2 * t)) * env * 0.065;
    const pan = 0.5 + 0.32 * Math.sin(stepIdx * 0.8);
    const arpL = arpTone * (1 - pan);
    const arpR = arpTone * pan;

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

async function synthesizeScene(scene, outPath) {
  const res = await fetch(endpoint, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Api-Key': apiKey,
      'X-Request-Id': crypto.randomUUID(),
    },
    body: JSON.stringify({
      text: scene.narrationTagged,
      model_id: 'doubao-seed-tts-3.0',
      output_format: {
        format: 'mp3',
        sample_rate: 44100,
        bit_rate: 160000,
      },
      voice_settings: {
        speed: scene.speed ?? 1.0,
        volume: 1.0,
        pitch: 0,
        instructions: [scene.contextText],
      },
      enable_subtitle: false,
    }),
  });

  const rawText = await res.text();
  if (!res.ok) {
    throw new Error(`Doubao TTS 3.0 HTTP ${res.status}: ${rawText}`);
  }

  const chunks = [];
  for (const rawLine of rawText.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;
    let obj;
    try {
      obj = JSON.parse(line);
    } catch {
      continue;
    }
    if (obj.event === 'error' || obj.error) {
      throw new Error(`Doubao TTS 3.0 error: ${JSON.stringify(obj.error || obj)}`);
    }
    if (obj.audio && typeof obj.audio === 'string') {
      chunks.push(Buffer.from(obj.audio, 'base64'));
    }
  }

  if (chunks.length === 0) {
    throw new Error(`No MP3 audio chunks returned for scene ${scene.id}. Raw: ${rawText.slice(0, 300)}`);
  }

  fs.writeFileSync(outPath, Buffer.concat(chunks));
}

const audioDir = path.join(projectRoot, 'public', 'audio');
fs.mkdirSync(audioDir, { recursive: true });

console.log(`Synthesizing 8 layered Chinese voiceovers with doubao-seed-tts-3.0 (speaker: ${speaker})...`);

const manifest = {
  hasAudio: true,
  provider: 'doubao-seed-tts-3.0',
  speaker,
  bgmSource: 'procedural-ambient-wav',
  bgmFile: 'audio/bgm.wav',
  scenes: {},
};

for (const scene of scenesMeta) {
  const fileName = `doubao-scene-${scene.index}.mp3`;
  const outPath = path.join(audioDir, fileName);

  if (!forceRegen && fs.existsSync(outPath) && fs.statSync(outPath).size > 8192) {
    console.log(`  [Scene ${scene.index}: ${scene.id}] reused ${fileName}`);
  } else {
    await synthesizeScene(scene, outPath);
    console.log(`  [Scene ${scene.index}: ${scene.id}] synthesized ${fileName} (Inline Tags + Instructions)`);
  }

  const audioDur = measureMp3DurationSec(outPath);
  const sceneDurationSec = Math.max(
    scene.defaultDurationSec,
    Math.ceil((audioDur + 1.2) * 10) / 10
  );
  manifest.scenes[scene.id] = {
    file: `audio/${fileName}`,
    audioDurationSec: Number(audioDur.toFixed(2)),
    durationSec: sceneDurationSec,
  };
  console.log(`    -> ${audioDur.toFixed(2)}s voiceover => ${sceneDurationSec}s scene`);
}

const bgmOutPath = path.join(audioDir, 'bgm.wav');
synthAmbientOceanWav(bgmOutPath, 200);
console.log('Generated 200.0s stereo 44.1kHz deep-ocean ambient BGM -> bgm.wav');

const manifestPath = path.join(projectRoot, 'src', 'audioManifest.json');
fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n', 'utf-8');
console.log(`Updated ${manifestPath}`);
