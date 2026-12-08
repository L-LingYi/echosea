import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatLocalTime(iso: string | null | undefined, withSeconds = false): string {
  if (!iso) return '-';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    ...(withSeconds ? { second: '2-digit' } : {}),
  });
}

export function formatCompactNum(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

export function safeExternalUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  try {
    const u = new URL(raw);
    if (u.protocol === 'http:' || u.protocol === 'https:') return u.toString();
  } catch {
    return null;
  }
  return null;
}

export const SLOT_LABELS: Record<string, string> = {
  main_brain: '主脑对话',
  gatekeeper: '归属门卫',
  reflection: '反思与视觉',
  embedding: '向量检索',
  tts: '语音合成',
  web_search: '联网检索',
  asr: '云端语音识别',
};

export const SLOT_DESCRIPTIONS: Record<string, string> = {
  main_brain: '负责群聊/私聊自然接话、工具调用与人设表达',
  gatekeeper: '判断是否回应、防插嘴与降权软切入决策',
  reflection: '夜间记忆沉淀、图片画面摘要与表情包自动打标',
  embedding: '情景记忆、黑话与表达池语义向量化',
  tts: '豆包语音合成口播输出',
  web_search: '自主联网搜索槽位（支持 DeepSeek 官方搜索 / Tavily / SearXNG，未配时回落免 API）',
  asr: '群友 QQ 语音条自动转文字解码',
};

export const ROLE_LABELS: Record<string, string> = {
  primary: '主路',
  fallback: '备路',
};

export const PROTO_LABELS: Record<string, string> = {
  openai_compatible: 'OpenAI 兼容',
  typesafe_systemone: 'TypeSafe System One',
  doubao_tts: '豆包 TTS',
  deepseek_search: 'DeepSeek 官方搜索',
  tavily: 'Tavily / 搜索',
  whisper_asr: 'ASR 语音识别',
};

export const STAGE_LABELS: Record<string, string> = {
  inbound: '入站接收',
  gatekeeper: '门卫决策',
  main_brain: '主脑生成',
  tts: '语音合成',
  onebot: 'OneBot 投递',
  recall: '撤回拦截',
};

export const STATUS_LABELS: Record<string, string> = {
  ok: '正常',
  accepted: '已受理',
  submitted: '已提交',
  synthesized: '已合成',
  direct_pass: '直接放行',
  soft_entry: '软切入放行',
  silent: '静默旁听',
  blocked_recall: '撤回拦截',
  error: '报错',
  failed: '失败',
  pending: '待审核',
  approved: '已启用',
  rejected: '已拒绝',
  active: '生效中',
  expired: '已过期',
  running: '执行中',
  succeeded: '已成功',
  rolled_back: '已回滚',
  confirmation_required: '待二次确认',
  success: '成功',
};

export const ALERT_TYPE_LABELS: Record<string, string> = {
  webhook: 'Webhook (飞书/钉钉/通用)',
  smtp: 'SMTP 邮件',
  qq_admin: '管理员 QQ 私聊',
};

export const SEVERITY_LABELS: Record<string, string> = {
  info: '提示',
  warning: '警告',
  critical: '严重',
};

export const HEALTH_LABELS: Record<string, string> = {
  healthy: '健康',
  error: '异常',
  unknown: '未检测',
  cooldown: '冷却中',
};
