export type SceneId =
  | 'intro'
  | 'gatekeeper'
  | 'memory'
  | 'emotion'
  | 'anti_ai'
  | 'multimodal'
  | 'console'
  | 'outro';

export interface SubtitleSegment {
  /** Relative start time inside the scene (0..1) */
  startRatio: number;
  /** Relative end time inside the scene (0..1) */
  endRatio: number;
  text: string;
}

export interface SceneScript {
  id: SceneId;
  index: number;
  chapterLabel: string;
  title: string;
  subtitle: string;
  defaultDurationSec: number;
  narration: string;
  /** Doubao TTS V3 context_texts emotional direction tag */
  contextText: string;
  /** Doubao TTS speech_rate (-50..100) */
  speechRate: number;
  subtitles: SubtitleSegment[];
}

export const FPS = 60;
export const TRANSITION_FRAMES = 22;

export const SCENES: SceneScript[] = [
  {
    id: 'intro',
    index: 1,
    chapterLabel: '01 破题',
    title: 'EchoSea 回声海',
    subtitle: '24 小时云端拟人陪伴引擎',
    defaultDurationSec: 17.5,
    narration:
      '为什么大多数群聊机器人，总是满屏 AI 味、抢话刷屏、聊完就忘？因为它们只是把对话直接丢给大模型。而 EchoSea 回声海，是一套专为真实社交节奏打造、单核两 G 内存即可 24 小时常驻运行的开源拟人陪伴系统。',
    contextText:
      '用沉稳磁性、略带悬念感与产品揭晓张力的科技发布会旁白语气说出来，前半句微微发问克制，报出 EchoSea 回声海时明亮坚定，停顿自然流畅',
    speechRate: 0,
    subtitles: [
      {
        startRatio: 0.04,
        endRatio: 0.34,
        text: '为什么大多数机器人总是满屏 AI 味、抢话刷屏、聊完就忘？',
      },
      {
        startRatio: 0.35,
        endRatio: 0.62,
        text: '因为它们只是把对话直接丢给大模型。',
      },
      {
        startRatio: 0.63,
        endRatio: 0.96,
        text: '而 EchoSea 回声海，是一套单核 2G、85 MiB 常驻的 24 小时拟人陪伴系统。',
      },
    ],
  },
  {
    id: 'gatekeeper',
    index: 2,
    chapterLabel: '02 空气感知',
    title: '三层归属门卫 · 空气感知',
    subtitle: '读懂群聊节奏，绝不尴尬抢答',
    defaultDurationSec: 19.5,
    narration:
      '要像真人一样融入群聊，第一步是学会闭嘴。EchoSea 通过三层归属门卫与 Redis 滑动时间窗，实时识别刷屏水词、热聊氛围与直接呼唤；在多人水词刷屏时静默拦截，热聊时只用轻巧的表情回应替代刷屏，只有真正需要时才自然切入，彻底告别尴尬抢答。',
    contextText:
      '用清晰干练、带一点洞察感与节奏感的解说语气说，讲到“学会闭嘴”时微微停顿强调，后半段语势流畅有力',
    speechRate: 2,
    subtitles: [
      {
        startRatio: 0.04,
        endRatio: 0.28,
        text: '要像真人一样融入群聊，第一步是学会闭嘴。',
      },
      {
        startRatio: 0.29,
        endRatio: 0.64,
        text: '三层归属门卫 + Redis 滑窗，实时识别刷屏水词、热聊与直接呼唤；',
      },
      {
        startRatio: 0.65,
        endRatio: 0.96,
        text: '刷屏时静默拦截，热聊时轻贴表情回应，真正需要时才自然切入。',
      },
    ],
  },
  {
    id: 'memory',
    index: 3,
    chapterLabel: '03 五层记忆',
    title: '五层半隔离意识海',
    subtitle: 'PostgreSQL 17 + pgvector · 隐私零串台',
    defaultDurationSec: 21.0,
    narration:
      '记忆决定陪伴的深度。EchoSea 基于 PostgreSQL 17 与 pgvector 构建五层意识海：工作记忆承接 30 分钟群转私聊上下文，边缘旁听浓缩群聊脉络，情景档案记住重要纪念日；更关键的是在 SQL 层面严格划分群聊与私聊记忆域，私聊隐私绝不带入群聊，凌晨离线反思自动沉淀熟人画像与群黑话。',
    contextText:
      '用温润深邃、娓娓道来并带有技术厚重感的旁白语气说，在“隐私绝不带入群聊”处语气沉稳笃定，像展现精密工程一样从容',
    speechRate: 0,
    subtitles: [
      {
        startRatio: 0.04,
        endRatio: 0.34,
        text: '基于 PostgreSQL 17 + pgvector，EchoSea 构建了 L1 至 L5 五层意识海：',
      },
      {
        startRatio: 0.35,
        endRatio: 0.66,
        text: '工作记忆承接群转私聊，情景档案记住纪念日，凌晨反思自动提炼黑话与熟人卡；',
      },
      {
        startRatio: 0.67,
        endRatio: 0.96,
        text: '并在 SQL 层严格半隔离群聊与私聊域，确保私聊隐私绝不串台泄漏。',
      },
    ],
  },
  {
    id: 'emotion',
    index: 4,
    chapterLabel: '04 三速情感',
    title: '三速异步情感模拟器',
    subtitle: 'Fast 1.5h / Medium 6h / Slow 14d · 有边界的温暖',
    defaultDurationSec: 19.5,
    narration:
      '为了避免传统 AI 对话中的情感失忆与跨人串台，EchoSea 设计了三速异步 PAD 情感核心：快通道以 1.5 小时半衰期独立追踪每位群友的情绪波动；中通道在后台零 Token 消耗演化全局心境与社交电量；慢通道用 14 天有界指数移动平均沉淀关系信任度，结合隐式认知评估，输出有边界的温暖。',
    contextText:
      '用富有层次感、理性与温度并存的科技纪录片解说语气，在讲到三速通道时节奏分明、抑扬顿挫，结尾“有边界的温暖”柔和舒缓',
    speechRate: 1,
    subtitles: [
      {
        startRatio: 0.04,
        endRatio: 0.34,
        text: '拒绝情感失忆与跨人串台，EchoSea 内置三速异步 PAD 情感核心：',
      },
      {
        startRatio: 0.35,
        endRatio: 0.68,
        text: 'Fast 1.5h 追踪分人情绪，Medium 6h 零 Token 演化社交电量，Slow 14d 沉淀关系信任；',
      },
      {
        startRatio: 0.69,
        endRatio: 0.96,
        text: '配合 <appraisal> 隐式认知评估链与连续负面护栏，带来有边界的温暖。',
      },
    ],
  },
  {
    id: 'anti_ai',
    index: 5,
    chapterLabel: '05 去AI味',
    title: '五重去 AI 味净化管线',
    subtitle: 'HUMA 防套话冷却 + Markdown 剥离 + 拟人拆句',
    defaultDurationSec: 20.5,
    narration:
      '如何彻底消除令人出戏的 AI 味？EchoSea 在生成与投递之间加入多重净化引擎：先由 HUMA 防套话冷却器扫描最近五轮回复，拦截重复起手式、说教反问与二元对比句；再通过文本清洗剥离加粗标题与机械敬语，拆分为多条短气泡按真实打字延迟逐句发出，同时内置防提示词注入安全护栏。',
    contextText:
      '用爽快利落、对比鲜明、带有“看破套路并一刀解决”痛快感的解说语气说，语调生动有穿透力',
    speechRate: 3,
    subtitles: [
      {
        startRatio: 0.04,
        endRatio: 0.34,
        text: '如何彻底告别“作为一个AI、综上所述”等令人出戏的模板腔？',
      },
      {
        startRatio: 0.35,
        endRatio: 0.68,
        text: 'HUMA 防套话冷却器扫描最近 5 轮输出，拦截重复起手式与机械反问；',
      },
      {
        startRatio: 0.69,
        endRatio: 0.96,
        text: '再剥离 Markdown 噪点、按打字节奏拆句发出，并由 SafetyGuard 拦截提示词注入。',
      },
    ],
  },
  {
    id: 'multimodal',
    index: 6,
    chapterLabel: '06 全模态',
    title: '看图斗图 · 情绪语音 · 自主联网',
    subtitle: 'dHash 缓存 · 豆包 TTS 3.0 逐段演绎 · 三级免 API 检索',
    defaultDurationSec: 18.5,
    narration:
      '不止文字聊天。它能用感知哈希去重并抽帧看懂动图，自动从群聊收集热门表情包适时斗图；接入豆包语音合成 3.0，根据语气标签逐段演绎喜怒哀乐；遇到时效问题还能通过标准函数调用自主联网检索，免去额外搜索 API 费用，配合 24 小时作息日程全天候陪伴。',
    contextText:
      '用轻快灵动、充满惊喜感与画面感的语气说出来，节奏明快活泼，像展示好玩的宝藏功能一样自然有感染力',
    speechRate: 2,
    subtitles: [
      {
        startRatio: 0.04,
        endRatio: 0.35,
        text: 'dHash 感知去重 + 3×3 GIF 抽帧看图，自动偷图审核并用 [sticker:tag] 精准斗图；',
      },
      {
        startRatio: 0.36,
        endRatio: 0.68,
        text: '接入豆包 TTS 3.0 情绪语境标签逐段演绎，声音自然带笑意与呼吸感；',
      },
      {
        startRatio: 0.69,
        endRatio: 0.96,
        text: '通过 Function Calling 三级免 API 自主联网检索，配合 24h 作息日程全天在线。',
      },
    ],
  },
  {
    id: 'console',
    index: 7,
    chapterLabel: '07 控制台',
    title: '全链路云端运维控制台',
    subtitle: 'Token 缓存观测 · 6 槽位主备自愈 · 意识海治理',
    defaultDurationSec: 18.0,
    narration:
      '强大的内核同样配备全链路可视化运维控制台。你可以实时观测 Token 消耗、Prompt Cache 命中率与首字延迟；主脑、门卫、反思、视觉、语音与搜索六大能力槽位支持 429 自动熔断与半开自愈；所有 API Key 经 AES-256-GCM 加密存库，意识海记忆也能随时审计与一键连根忘却。',
    contextText:
      '用专业自信、精密稳健、彰显旗舰级工程质感与掌控感的发布会语气说，咬字清晰稳重',
    speechRate: 0,
    subtitles: [
      {
        startRatio: 0.04,
        endRatio: 0.35,
        text: '全链路 WebUI 运维控制台：实时观测 Token 趋势、Prompt Cache 命中率与 TTFT 延迟；',
      },
      {
        startRatio: 0.36,
        endRatio: 0.68,
        text: '六大模型槽位支持 HTTP 429/402 自动熔断冷却与主备半开自愈；',
      },
      {
        startRatio: 0.69,
        endRatio: 0.96,
        text: '密钥采用 AES-256-GCM 加密存库，支持 TOTP 二步验证与记忆一键连根忘却。',
      },
    ],
  },
  {
    id: 'outro',
    index: 8,
    chapterLabel: '08 启航',
    title: 'EchoSea 回声海',
    subtitle: '一条命令启航 · 开源地址见视频简介',
    defaultDurationSec: 15.5,
    narration:
      '核心服务实测常驻仅需 85 兆内存，一条 Docker Compose 命令即可完整部署，原生适配 SnowLuma 网关。项目的完整开源地址与部署文档，我已经贴在视频简介里了，欢迎自取体验。EchoSea 回声海，让每一次回响，都有温度。',
    contextText:
      '用诚挚温暖、收束有力且带有邀约感的语气说，在“已经贴在视频简介里了”处亲切自然，最后两句“EchoSea 回声海，让每一次回响，都有温度”放慢语速、深情收尾',
    speechRate: -2,
    subtitles: [
      {
        startRatio: 0.04,
        endRatio: 0.36,
        text: '核心常驻仅 85 MiB，一条 Docker Compose 命令即可一键云端启航。',
      },
      {
        startRatio: 0.37,
        endRatio: 0.70,
        text: '项目开源地址与详细部署文档已贴在视频简介中，欢迎自取体验！',
      },
      {
        startRatio: 0.71,
        endRatio: 0.97,
        text: 'EchoSea 回声海 · 让每一次回响，都有温度。',
      },
    ],
  },
];
