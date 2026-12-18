// Standalone, read-only demo. Only the compiled SPA and fictional examples are served.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";

const channels = {
  "group:1001": {
    channel_name: "周末摄影社",
    mood: 0.26,
    social_battery: 78,
    urge: 32,
    in_active_thread: true,
  },
  "dm:1002": { channel_name: "小满", mood: 0.56, social_battery: 90, urge: 42 },
  "group:1003": { channel_name: "深夜电台", mood: -0.12, social_battery: 37, urge: 18 },
};
const total = {
  prompt_tokens: 106000,
  completion_tokens: 12400,
  total_tokens: 118400,
  cached_tokens: 68900,
  requests: 86,
};
const created_at = new Date().toISOString();
const turns = [
  ["小满", "周六去海边拍日落吧。", "她等这个晴天等了一周。", "speak", "这次带上三脚架呀"],
  ["阿屿", "我带了两卷胶片！", "又可以等他洗照片了。", "react_emoji"],
  ["小满", "路上还要买点喝的。", "他们在商量分工，先听听。", "silent"],
  ["阿屿", "我来带咖啡，你带杯子就行。", "分工定好了，等他们喊我吧。", "silent"],
  ["小满", "上次拍星空，差点忘了关手电。", "还记得那张意外的光绘。", "speak", "那张光轨我还挺喜欢的"],
  ["阿屿", "洗出来了，给你们看！", "终于看到那卷胶片了。", "react_emoji"],
  [
    "小满",
    "回声，猜猜我们这次拍到了什么？",
    "他们上次说想拍海边的月亮，猜一个。",
    "speak",
    "是海上升起来的月亮吗？",
  ],
];
const people = [
  ["小满", "喜欢拍月亮，常在周末约大家去海边。", "风光摄影", "蓝调时刻"],
  ["阿屿", "喜欢胶片和手冲咖啡，负责冲洗大家的照片。", "胶片", "手冲"],
  ["松子", "会在电台分享最近听过的独立音乐。", "电台", "音乐"],
  ["安禾", "正在给旧相机做一本旅行手账。", "手账", "旅行"],
  ["青柠", "喜欢约朋友去山里看日出。", "户外", "日出"],
].map(([primary_alias, profile_summary, ...tags], i) => ({
  primary_alias,
  profile_summary,
  canonical_id: "demo-" + (i + 1),
  nicknames: [],
  platform_bindings: {},
  intimacy: 0.86 - i * 0.12,
  updated_at: created_at,
  interaction_style: "轻松聊天，给对方留出说话的时间。",
  portrait_json: { tags, recent_focus: [{ topic: tags[0], updated_at: created_at }] },
}));
const data = {
  "/api/auth/verify": { ok: true },
  "/api/runtime": {
    status: "ok",
    channels,
    active_channels: channels,
    ws_connected: true,
    uptime_seconds: 182940,
    shadow_mode: false,
    global_energy: 82.6,
    qq_guard_enabled: true,
    proactive_bubble_enabled: true,
    qzone_enabled: false,
    circadian: {
      is_awake: true,
      wake_hour: 8,
      sleep_start_hour: 23,
      sleep_start_minute: 30,
      current_hour: 16,
    },
    token_usage: { total, by_brain: { main: total } },
    tts_chars: 0,
    sticker_count: 0,
  },
  "/api/identities": { items: people },
  "/api/identities/demo-1/memories": {
    items: [
      {
        memory_id: "m1",
        channel_id: "group:1001",
        source_label: "周末摄影社",
        summary: "小满想拍海上升起的月亮。",
        source_excerpt: "下次想去海边等月亮。",
        mood_tags: ["期待"],
        participant_ids: ["demo-1"],
        importance: 0.7,
        created_at,
      },
    ],
  },
  "/api/proposals": {
    items: [
      {
        proposal_id: "p1",
        status: "pending",
        created_at,
        proposed_change: "见到照片就夸好看 → 先说一个自己注意到的细节",
        rationale: "聊到光轨时，大家开始分享拍摄过程。",
        source_excerpt: "那条光轨其实是手电筒！",
      },
    ],
  },
  "/api/memes": { items: [] },
  "/api/world": { world_items: [], lingering_thoughts: [] },
  "/api/stickers": { items: [], count: 0, max_items: 300 },
};

const server = createServer(async (req, res) => {
  const { pathname, searchParams } = new URL(req.url, "http://localhost");
  if (pathname.startsWith("/api/")) {
    if (req.headers.authorization !== "Bearer demo" && searchParams.get("token") !== "demo") {
      res.writeHead(401).end("{}");
      return;
    }
    if (req.method !== "GET" || pathname === "/api/config") {
      res.writeHead(403).end(JSON.stringify({ detail: "本地演示仅供浏览，配置和写入已停用" }));
      return;
    }
    if (pathname === "/api/stream") {
      res.writeHead(200, { "Content-Type": "text/event-stream" });
      turns.forEach(([sender, input_text, monologue, intent, reply], i) => {
        const event = {
          event_id: "evt-" + i,
          kind: "turn",
          channel_id: "group:1001",
          channel_name: "周末摄影社",
          timestamp: new Date(Date.now() - (turns.length - i) * 93000).toISOString(),
          payload: {
            sender,
            input_text,
            monologue,
            intent,
            bubbles: reply ? [reply] : [],
            state_snapshot: { energy: [58, 72, 65, 80, 76, 94, 82.6][i], ...channels["group:1001"] },
          },
        };
        res.write("event: turn\ndata: " + JSON.stringify(event) + "\n\n");
      });
      const keepAlive = setInterval(() => res.write(": keepalive\n\n"), 15000);
      res.on("close", () => clearInterval(keepAlive));
      return;
    }
    res
      .writeHead(200, { "Content-Type": "application/json" })
      .end(JSON.stringify(data[pathname] ?? { items: [] }));
    return;
  }
  const file = pathname === "/" ? "/index.html" : pathname;
  if (file !== "/index.html" && !/^\/assets\/[\w.-]+\.(js|css)$/.test(file)) {
    res.writeHead(404).end();
    return;
  }
  try {
    const content = await readFile(new URL("./dist" + file, import.meta.url));
    const type = file.endsWith(".js")
      ? "text/javascript"
      : file.endsWith(".css")
        ? "text/css"
        : "text/html";
    res.writeHead(200, { "Content-Type": type + "; charset=utf-8" }).end(content);
  } catch {
    res.writeHead(404).end("Run npm run build first.");
  }
});
server.listen(4178, "127.0.0.1", () =>
  console.log("EchoSea demo http://127.0.0.1:4178  UI Token = demo")
);
