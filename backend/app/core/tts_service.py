"""Doubao (Volcengine) TTS Voice Pipeline (v1.1):
- Separates `synthesis_status` (synthesized / fallback_text) from `onebot_status` (pending / accepted / failed).
- Correlates with unified `request_id` and OneBot `onebot_echo` receipt.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import resolve_timezone
from app.models.db import ModelProvider, TTSDelivery
from app.security import decrypt_secret

logger = logging.getLogger(__name__)

DOUBAO_TTS_PRESET_VOICES: list[dict[str, str]] = [
    {
        "id": "multi_female_tuanzi_v3_uranus_bigtts",
        "label": "团子 3.0（通用/陪伴 · 推荐）",
        "resource_id": "doubao-seed-tts-3.0",
        "base_url": "https://voice.cn-beijing.volces.com/api/v3/text-to-speech",
        "meta": "doubao-seed-tts-3.0 · 女声",
    },
    {
        "id": "multi_female_wenrouxiaoya_v3_uranus_bigtts",
        "label": "温柔小雅 3.0（通用/温和）",
        "resource_id": "doubao-seed-tts-3.0",
        "base_url": "https://voice.cn-beijing.volces.com/api/v3/text-to-speech",
        "meta": "doubao-seed-tts-3.0 · 女声",
    },
    {
        "id": "multi_female_zhixingnv_v3_uranus_bigtts",
        "label": "知性女声 3.0（通用/叙事）",
        "resource_id": "doubao-seed-tts-3.0",
        "base_url": "https://voice.cn-beijing.volces.com/api/v3/text-to-speech",
        "meta": "doubao-seed-tts-3.0 · 女声",
    },
    {
        "id": "multi_female_liuchangnv_v3_uranus_bigtts",
        "label": "流畅女声 3.0（视频配音）",
        "resource_id": "doubao-seed-tts-3.0",
        "base_url": "https://voice.cn-beijing.volces.com/api/v3/text-to-speech",
        "meta": "doubao-seed-tts-3.0 · 女声",
    },
    {
        "id": "multi_male_ruyayichen_v3_uranus_bigtts",
        "label": "儒雅逸辰 3.0（视频配音）",
        "resource_id": "doubao-seed-tts-3.0",
        "base_url": "https://voice.cn-beijing.volces.com/api/v3/text-to-speech",
        "meta": "doubao-seed-tts-3.0 · 男声",
    },
    {
        "id": "multi_male_shenyeboke_v3_uranus_bigtts",
        "label": "深夜播客 3.0（有声/夜聊）",
        "resource_id": "doubao-seed-tts-3.0",
        "base_url": "https://voice.cn-beijing.volces.com/api/v3/text-to-speech",
        "meta": "doubao-seed-tts-3.0 · 男声",
    },
    {
        "id": "multi_male_yangguangqingnian_v3_uranus_bigtts",
        "label": "阳光青年 3.0（通用/青年）",
        "resource_id": "doubao-seed-tts-3.0",
        "base_url": "https://voice.cn-beijing.volces.com/api/v3/text-to-speech",
        "meta": "doubao-seed-tts-3.0 · 男声",
    },
    {
        "id": "zh_female_vv_uranus_bigtts",
        "label": "Vivi 2.0（openspeech V3 接口）",
        "resource_id": "seed-tts-2.0",
        "base_url": "https://openspeech.bytedance.com/api/v3/tts/unidirectional",
        "meta": "seed-tts-2.0 · 女声",
    },
    {
        "id": "BV700_V2_streaming",
        "label": "灿灿 V2（经典 V1 接口兼容音色）",
        "resource_id": "volcano_tts",
        "base_url": "https://openspeech.bytedance.com/api/v1/tts",
        "meta": "volcano_tts · V1",
    },
]


def build_doubao_tts3_url(base_url: str, voice_id: str) -> str:
    """Resolve Doubao TTS 3.0 streaming endpoint URL with {voice_id} path segment."""
    clean_base = (base_url or "https://voice.cn-beijing.volces.com/api/v3/text-to-speech").strip().rstrip("/")
    enc_voice = quote((voice_id or "").strip(), safe="")
    if "{voice_id}" in clean_base:
        return clean_base.replace("{voice_id}", enc_voice)
    if clean_base.endswith("/streaming"):
        return clean_base
    if "/api/v3/text-to-speech" in clean_base:
        return f"{clean_base}/{enc_voice}/streaming"
    return f"{clean_base}/api/v3/text-to-speech/{enc_voice}/streaming"


def resolve_doubao_v3_resource_id(model_name: str, extra: dict[str, Any] | None) -> str:
    """Resolve Volcengine V3 X-Api-Resource-Id, defaulting to seed-tts-3.0 (or seed-icl-2.0 for S_ clones)."""
    cfg = extra or {}
    explicit = str(cfg.get("resource_id") or cfg.get("cluster") or "").strip()
    if explicit:
        return explicit
    if str(model_name or "").strip().startswith("S_"):
        return "seed-icl-2.0"
    return "seed-tts-3.0"

EMOTION_SPEED_MAP = {
    "excited": 1.15,
    "happy": 1.08,
    "happy_excited": 1.12,
    "playful": 1.06,
    "sweet": 1.02,
    "tsundere_pout": 1.04,
    "relaxed": 1.0,
    "neutral": 1.0,
    "sleepy": 0.88,
    "sad": 0.9,
    "angry": 1.12,
}

EMOTION_CONTEXT_MAP = {
    "excited": "用兴奋激动、语调上扬且有感染力的语气说，重音清晰、自然流畅，不要播音腔",
    "happy": "用轻快开心、嘴角带笑意的语气自然说出来，像熟人聊天一样松弛灵动",
    "happy_excited": "用非常开心雀跃、眉飞色舞带笑意的语气说，语气明快有活力",
    "playful": "用俏皮调侃、轻松活络带点小坏笑的语气说，语调有起伏、像朋友打趣",
    "sweet": "用温柔亲切、自然带笑的语气说，声音柔软有温度，不要机械念稿",
    "tsundere_pout": "用一点小傲娇、嘴硬心软带点嗔怪的语气说，尾音微扬自然娇俏",
    "relaxed": "用轻松随和、像平时跟熟人聊天的语气自然说，呼吸停顿真实松弛",
    "sleepy": "用慵懒轻柔、语速舒缓带一点鼻音和呼吸感的语气慢悠悠地说",
    "sad": "用低落委屈、轻声慢语带一点克制叹息感的语气说，句间微停、柔和真挚",
    "angry": "用有点气鼓鼓、带点炸毛吐槽感的语气说，语势干脆利落但不生硬",
    "neutral": "",
}

_V1_EMOTION_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("兴奋", "激动", "热血", "燃", "惊喜", "惊叹", "豪迈", "激昂", "铿锵", "慷慨", "磅礴", "豪放", "昂扬", "抑扬顿挫"), "excited"),
    (("开心", "高兴", "偷笑", "轻快", "俏皮", "调侃", "笑", "欢快", "打趣", "得意", "撒娇", "害羞", "雀跃", "活泼", "顽皮", "坏笑", "炫耀"), "happy"),
    (("委屈", "难过", "伤心", "失落", "叹气", "叹息", "心疼", "低落", "哭", "哽咽", "惆怅", "遗憾", "悲伤", "苍凉"), "sad"),
    (("生气", "气鼓鼓", "愤怒", "无语", "吐槽", "嫌弃", "傲娇", "怒", "炸毛", "嘴硬", "嗔怪"), "angry"),
    (("困", "慵懒", "迷糊", "犯困", "慢悠悠", "放缓", "放慢", "慢"), "sleepy"),
    (("温柔", "轻柔", "柔和", "轻声", "低语", "耳语", "呢喃", "娓娓", "深情", "抒情", "治愈", "温暖", "轻松", "平静", "随和", "安慰", "软", "乖", "柔", "沉静", "神秘", "悄悄", "感慨", "认真", "诚恳"), "relaxed"),
]

_STYLE_SPEED_GROUPS: list[tuple[tuple[str, ...], float]] = [
    (("放缓", "放慢", "慢一点", "慢悠悠", "低语", "耳语", "呢喃", "委屈", "难过", "伤心", "失落", "叹气", "叹息", "心疼", "低落", "哭", "哽咽", "惆怅", "遗憾", "悲伤", "苍凉", "困", "慵懒", "迷糊", "犯困"), 0.90),
    (("轻柔", "温柔", "柔和", "轻声", "娓娓", "深情", "抒情", "治愈", "温暖", "安慰", "柔", "软", "乖", "沉静", "神秘", "悄悄", "感慨", "认真", "诚恳"), 0.93),
    (("兴奋", "激动", "热血", "燃", "惊喜", "惊叹", "雀跃"), 1.10),
    (("豪迈", "激昂", "铿锵", "慷慨", "磅礴", "豪放", "昂扬", "抑扬顿挫"), 1.03),
    (("开心", "高兴", "偷笑", "轻快", "俏皮", "调侃", "欢快", "打趣", "得意", "撒娇", "害羞", "活泼", "顽皮", "坏笑", "炫耀", "笑"), 1.06),
    (("生气", "气鼓鼓", "愤怒", "无语", "吐槽", "嫌弃", "傲娇", "怒", "炸毛", "嘴硬", "急", "嗔怪"), 1.07),
]

TTS_EMOTION_TAG_RE = re.compile(r"\[([^\[\]]{1,48})\]")
INLINE_PAREN_CUE_RE = re.compile(r"[（(]([^）)]{1,24})[）)]")

_INLINE_VOICE_CUE_RULES: list[tuple[tuple[str, ...], str]] = [
    (("轻笑", "偷笑", "笑出声", "憋笑", "坏笑", "噗", "笑"), "句中自然带出一点轻笑的气息与笑意"),
    (("叹气", "叹息", "轻叹", "呼气"), "句间带一点轻轻的叹息感与呼吸停顿"),
    (("小声", "压低声音", "耳语", "悄悄", "凑近", "嘀咕"), "声音压低放轻，像凑近耳边小声说话"),
    (("委屈", "撇嘴", "吸鼻子", "哽咽", "哭腔"), "尾音略微发软带一点委屈撒娇的鼻音"),
    (("打哈欠", "犯困", "迷糊", "慵懒"), "带一点慵懒松弛的呼吸感和慢半拍节奏"),
    (("深吸一口气", "顿了顿", "停顿"), "起句前先有自然吸气停顿，节奏张弛有度"),
    (("傲娇", "哼", "白眼", "翻白眼", "嗔怪"), "语气带一点小傲娇和嘴硬心软的尾音微扬"),
    (("害羞", "脸红", "支吾"), "语速微颤略带害羞停顿，声音柔和"),
]


def extract_inline_voice_cues(text: str) -> list[str]:
    """Extract micro-expression voice cues from parenthetical stage directions before cleaning strips them."""
    if not text:
        return []
    cues: list[str] = []
    for m in INLINE_PAREN_CUE_RE.finditer(text):
        inner = m.group(1).strip()
        if not inner:
            continue
        for kws, cue_desc in _INLINE_VOICE_CUE_RULES:
            if any(k in inner for k in kws):
                if cue_desc not in cues:
                    cues.append(cue_desc)
                break
    return cues[:2]


def normalize_prosody_punctuation(text: str) -> str:
    """Preserve natural breath pauses: turn bare newlines into commas and normalize ellipses for Doubao V3."""
    if not text:
        return ""
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    lines = [ln for ln in lines if ln]
    if len(lines) > 1:
        joined_parts: list[str] = []
        for idx, ln in enumerate(lines):
            if idx < len(lines) - 1 and not ln.endswith(("。", "！", "？", "!", "?", "；", ";", "，", ",", "…", "—", "：", ":")):
                joined_parts.append(ln + "，")
            else:
                joined_parts.append(ln)
        out = "".join(joined_parts)
    else:
        out = lines[0] if lines else ""
    out = re.sub(r"\.{3,}|。{3,}", "……", out)
    return out

URL_RE = re.compile(r"https?://\S+")
PAREN_ACTION_RE = re.compile(r"[（(][^）)]{1,24}[）)]|\[[^\]]{1,24}\]")
MD_RE = re.compile(r"[*_`#~>]+")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")
CLAUSE_SPLIT_RE = re.compile(r"(?<=[，,、：:—…\s])")

FORCE_TEXT_KEYWORDS = (
    "别发语音",
    "不要发语音",
    "不用发语音",
    "别用语音",
    "不要用语音",
    "用文字",
    "打字说",
    "发文字",
    "文字回复",
    "不方便听",
    "听不了语音",
)
READ_QUOTE_KEYWORDS = (
    "用语音",
    "发语音",
    "语音",
    "读一下",
    "读一遍",
    "读一读",
    "念一下",
    "念一遍",
    "念一念",
    "朗读",
    "朗诵",
    "念出来",
    "读出来",
    "配音",
)
ANSWER_VOICE_KEYWORDS = (
    "用语音",
    "发语音",
    "发条语音",
    "发个语音",
    "来条语音",
    "来个语音",
    "来段语音",
    "整段语音",
    "说段语音",
    "语音说",
    "语音回复",
    "语音回",
    "语音回答",
    "语音读",
    "语音念",
    "语音背",
    "语音讲",
    "语音唱",
    "换语音",
    "切语音",
    "转语音",
    "开麦",
    "用声音",
    "听听你的声音",
    "想听你声音",
    "想听你的声音",
    "听你声音",
    "听声音",
    "声音听听",
    "朗读",
    "朗诵",
    "配音",
    "念出来",
    "读出来",
    "背给我听",
    "念给我听",
    "读给我听",
    "讲给我听",
    "说给我听",
    "说来听听",
    "讲来听听",
)

_VOICE_NOISE_COMPOUNDS_RE = re.compile(
    r"怀念|想念|思念|观念|概念|纪念|信念|悬念|留念|念头|念叨|念书|念旧|一念|执念|杂念|悼念|默念|心念|残念|碎碎念"
    r"|阅读|解读|读懂|读取|读书|读研|读博|读大学|读高中|读初中|读小学|读心|读条|读档|已读|未读|必读|导读|精读|泛读|速读|误读|复读机|复读|默读|拜读"
)
_PAST_NARRATIVE_RE = re.compile(
    r"(?:我|刚|刚才|刚刚|已经|之前|昨天|今天|以前|书里|网上|文章里).{0,4}(?:念|读)(?:了|完|过|到)|(?:念|读)了(?:一?[遍下段首句]|半天|很久)"
)
_READ_QUOTE_IMPERATIVE_RE = re.compile(
    r"(?:给我|帮我|替我|来|再|快|赶紧|用.{0,10})?(?:念|读)(?:一下|一遍|一念|一读|一段|一句|几句|两句|这个|这首|这段|这句|这几句|出来|给我听|听听|念|读|啊|呀|吧|嘛|咯)"
    r"|用语言(?:说|讲|念|读|回|唱)"
    r"|^(?:念|读)[啊呀吧嘛咯呢]?$"
)
_VOICE_REQUEST_RE = re.compile(
    r"(?:发|来|整|录)(?:一?[条段个句声])?语音"
    r"|用语言(?:说|讲|念|读|回|唱|自我介绍|介绍|背|聊)"
    r"|(?:用(?:中文|英文|英语|日语|日文|韩语|粤语|方言))(?:背诵|背一下|背|朗诵|朗读|念|读)"
    r"|(?:想听|听听|听)(?:你|一下你|听你).{0,6}(?:说|讲|念|读|背|唱|叫|喊|哄|夸|骂|吐槽|声音|嗓音|声线)"
)
_RECITE_IMPERATIVE_RE = re.compile(
    r"(?:给我|帮我|替我|来|再|快|赶紧|用.{0,10})?(?:念|读)(?:一下|一遍|一念|一读|一段|一首|一句|几句|两句|这个|这首|这段|这句|这几句|个|首|段|出来|给我听|听听|念|读|啊|呀|吧|嘛|咯)"
    r"|(?:给我|帮我|替我|快|赶紧)(?:念|读)(?![书研博懂取条档心旧叨头])"
    r"|(?:^|[，,。！!？?\s])(?:念|读)[啊呀吧嘛咯呢](?:$|[，,。！!？?\s])"
)

_QUOTE_STYLE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"用([^，,。！!？?]{1,14}?)(?:的)?(?:语气|口吻|声线|感觉)"), ""),
    (re.compile(r"(?:带点|带着|带)([^，,。！!？?]{1,12}?)(?:的)?(?:语气|感觉|地|的)?(?:念|读|朗读|朗诵)"), ""),
    (re.compile(r"(粤语|广东话|四川话|东北话|上海话|台湾腔|港普|闽南语|河南话|陕西话|山东话|方言)"), ""),
    (re.compile(r"(有感情|深情|温柔|轻柔|轻声|悄悄|小声|耳语|委屈|难过|伤心|悲伤|开心|轻快|俏皮|调侃|偷笑|傲娇|生气|气鼓鼓|慵懒|犯困|慢悠悠|放慢|豪迈|激昂|铿锵|热血|燃|搞笑|搞怪|阴阳怪气|冷酷|御姐|撒娇|害羞)"), ""),
]

_DIALECT_OR_LANG_GROUP = r"粤语|广东话|四川话|东北话|上海话|台湾腔|港普|闽南语|河南话|陕西话|山东话|方言|日语|日文|英语|英文|韩语"
_DIALECT_EXPLICIT_RE = re.compile(
    rf"(?:用|拿)({_DIALECT_OR_LANG_GROUP})(?:来|再)?(?:说|讲|念|读|复述|配音|翻|翻译)(?:一下|一遍|一句|个)?(?:\s*[，,：:、\s]\s*|[「“\"'])?(.+)"
)
_DIALECT_SHORTHAND_RE = re.compile(
    r"^(?:(?:小呆呆|呆呆|小呆|再|来个|换)\s*[,，：:\s]*)?"
    r"(粤语|广东话|四川话|东北话|上海话|台湾腔|港普|闽南语|河南话|陕西话|山东话)(?:说|讲|版)?\s*[，,：:、]\s*(.+)$"
)
_DIALECT_NEG_PREFIX_RE = re.compile(
    rf"(?:别|不要|不用|不会|没|干嘛|为啥|为什么|怎么|是不是|能不能|会不会|刚|刚才|之前|已经).{{0,6}}(?:用|拿)?(?:{_DIALECT_OR_LANG_GROUP})"
)
_DIALECT_META_TAIL_RE = re.compile(
    r"^(?:吗|呢|呀|吧|话|话吗|什么|啥|过|了|太难|好难|听不懂|怎么学|是什么|啥意思|好听|不好听|真难)"
)


def extract_dialect_recite_request(text: str) -> tuple[str, str] | None:
    """Detect explicit dialect/language line-recite requests like '用粤语说，我来跟你玩' or '粤语，我来跟你玩'."""
    raw = (text or "").strip()
    if not raw:
        return None
    cleaned = re.sub(r"^@\S+\s*", "", raw).strip()
    if not cleaned or _DIALECT_NEG_PREFIX_RE.search(cleaned):
        return None
    for pat in (_DIALECT_EXPLICIT_RE, _DIALECT_SHORTHAND_RE):
        m = pat.search(cleaned)
        if not m:
            continue
        dialect = (m.group(1) or "").strip()
        phrase = (m.group(2) or "").strip().strip("「」“”\"' ")
        if not dialect or len(phrase) < 2:
            continue
        if _DIALECT_META_TAIL_RE.search(phrase):
            continue
        if phrase.endswith(("吗", "吗？", "吗?")) and not any(q in cleaned for q in ("，", ",", "：", ":", "「", "“", '"')):
            continue
        return dialect, phrase
    return None


def extract_quote_voice_style(instruction: str) -> str | None:
    """Extract user-requested vocal emotion/style cue from a read_quote instruction (e.g. '有感情的朗读一下')."""
    raw = (instruction or "").strip()
    if not raw:
        return None
    for pat, _ in _QUOTE_STYLE_PATTERNS:
        m = pat.search(raw)
        if not m:
            continue
        cue = (m.group(1) or "").strip(" 地点的语气口吻感觉")
        if not cue or cue in ("语音", "语言", "声音", "中文", "英文", "这个", "这段"):
            continue
        if cue == "有感情":
            return "饱含感情、抑扬顿挫、自然有呼吸感"
        return cue[:24]
    return None


def detect_voice_intent(text: str, has_reply_quote: bool = False) -> str:
    """Classify user's explicit voice instruction into: force_text | read_quote | answer_voice | default."""
    t = text.strip()
    if any(k in t for k in FORCE_TEXT_KEYWORDS):
        return "force_text"
    scrubbed = _PAST_NARRATIVE_RE.sub("", _VOICE_NOISE_COMPOUNDS_RE.sub("", t))
    if has_reply_quote and (any(k in t for k in READ_QUOTE_KEYWORDS) or _READ_QUOTE_IMPERATIVE_RE.search(scrubbed)):
        return "read_quote"
    if (
        any(k in t for k in ANSWER_VOICE_KEYWORDS)
        or _VOICE_REQUEST_RE.search(t)
        or _RECITE_IMPERATIVE_RE.search(scrubbed)
        or extract_dialect_recite_request(t) is not None
    ):
        return "answer_voice"
    return "default"


def _is_non_emotion_bracket_tag(inner: str) -> bool:
    low = inner.strip().lower()
    return not low or low.startswith(("sticker:", "表情:", "cq:", "分享卡片", "链接预览", "发送表情包"))


def resolve_v1_emotion(tag_or_mood: str | None, fallback: str = "neutral") -> str:
    """Map a Chinese style tag or mood label into a canonical Doubao V1 emotion keyword."""
    raw = (tag_or_mood or "").strip()
    low = raw.lower()
    if low in ("excited", "happy", "relaxed", "neutral", "sleepy", "sad", "angry"):
        return low
    if low in ("happy_excited", "playful", "sweet"):
        return "happy"
    if low == "tsundere_pout":
        return "angry"
    for kws, mapped in _V1_EMOTION_KEYWORDS:
        if any(k in raw for k in kws):
            return mapped
    fb = (fallback or "neutral").strip().lower()
    return fb if fb in ("excited", "happy", "relaxed", "neutral", "sleepy", "sad", "angry") else "neutral"


def resolve_style_speed(style_tag: str | None, emotion: str = "neutral") -> float:
    """Resolve fine-grained speech speed from a Chinese style tag or canonical mood."""
    raw = (style_tag or "").strip()
    if raw:
        low = raw.lower()
        if low in EMOTION_SPEED_MAP:
            return EMOTION_SPEED_MAP[low]
        for kws, speed in _STYLE_SPEED_GROUPS:
            if any(k in raw for k in kws):
                return speed
        return 1.0
    return EMOTION_SPEED_MAP.get((emotion or "neutral").strip().lower(), 1.0)


def resolve_v3_context_text(style_tag: str | None, emotion: str = "neutral") -> str:
    """Build a natural-language Chinese context_texts instruction for Doubao V3 / Seed-ICL 2.0."""
    tag = (style_tag or "").strip()
    if tag and tag.lower() not in EMOTION_CONTEXT_MAP:
        if len(tag) >= 10 or any(k in tag for k in ("语气", "口吻", "声线", "风格")):
            if any(k in tag for k in ("自然", "呼吸", "停顿", "播音")):
                return tag
            return f"{tag}，注意自然呼吸与停顿，不要播音腔"
        v1 = resolve_v1_emotion(tag, fallback="neutral")
        if any(k in tag for k in ("粤语", "广东话", "四川话", "东北话", "上海话", "台湾腔", "港普", "闽南语", "河南话", "陕西话", "山东话", "方言")):
            return f"用自然地道的「{tag}」口音演绎说出来，语调鲜活自然、带真实气口，不要播音腔"
        if any(k in tag for k in ("豪迈", "激昂", "铿锵", "慷慨", "磅礴", "豪放", "昂扬", "抑扬顿挫")):
            return f"用「{tag}」的语气演绎，抑扬顿挫、重音饱满、句间气口自然停顿"
        if v1 in ("sleepy", "relaxed") or any(k in tag for k in ("轻柔", "温柔", "放缓", "放慢", "轻声", "低语", "耳语", "呢喃")):
            return f"用「{tag}」的语气说出来，语速舒缓、气息轻柔、尾音放软，不要播音腔"
        if v1 == "sad":
            return f"用「{tag}」的语气说出来，轻声略慢带一点呼吸停顿、柔和克制"
        if v1 == "angry":
            return f"用「{tag}」的语气说出来，语势干脆带点吐槽感，像熟人斗嘴"
        if v1 in ("happy", "excited"):
            return f"用「{tag}」的语气自然说出来，语调灵动带笑意、像熟人自然聊天"
        return f"用「{tag}」的语气自然说出来，语调自然有呼吸感，不要播音腔"
    key = (tag or emotion or "neutral").strip().lower()
    return EMOTION_CONTEXT_MAP.get(key, "")


def build_v3_context_text(
    tags: list[str],
    emotion: str = "neutral",
    intent: str = "answer_voice",
    segment_index: int = 0,
    segment_count: int = 1,
    scene: str = "",
    inline_cues: list[str] | None = None,
) -> str:
    """Build a cohesive V3 context_texts instruction across 1..N tags, scene tone, inline cues, and continuation."""
    dedup_tags: list[str] = []
    for t in tags:
        clean_t = (t or "").strip()
        if clean_t and (not dedup_tags or dedup_tags[-1] != clean_t):
            dedup_tags.append(clean_t)

    if len(dedup_tags) >= 2:
        base = (
            f"整段自然连贯演绎，情绪随句意明显转折推进：{' → '.join(dedup_tags)}；"
            "前半段与后半段在语调高低、气口停顿和笑意力道上做出清晰反差，像真人发语音聊天不要播音腔"
        )
    elif len(dedup_tags) == 1:
        base = resolve_v3_context_text(dedup_tags[0], emotion=emotion)
    else:
        if intent == "read_quote" and (emotion or "neutral").strip().lower() == "neutral":
            base = "用自然饱满、有呼吸感与抑扬顿挫的语气朗读，注意句间停顿和轻重音变化，不要机械念稿"
        else:
            base = resolve_v3_context_text(None, emotion=emotion)

    if not base:
        if scene == "private":
            base = "像平时跟亲近的熟人发私聊语音一样，声音贴耳亲切、松弛自然，带真实呼吸气口和轻微尾音起伏，不要播音腔"
        elif scene == "group":
            base = "像熟人群友按住手机随口发语音聊天一样，语气鲜活松弛、带真实气口与停顿起伏，不要机械念稿"
        else:
            base = "像真人随口发语音聊天一样松弛自然，注意呼吸停顿和轻重音起伏，不要播音腔"
    elif scene == "private" and intent != "read_quote" and "私聊" not in base and "贴耳" not in base:
        base = f"{base}，私聊近场语感更柔和亲切"

    extra_cues = [c.strip() for c in (inline_cues or []) if c and c.strip()]
    if extra_cues:
        base = f"{base}；{'，'.join(extra_cues[:2])}"

    if segment_count > 1 and segment_index > 0 and base:
        base = f"{base}；紧接上一段情绪与语流自然续说，保持一致的声线张力与节奏连贯，不要生硬重新起调"
    return base

def strip_tts_emotion_tags(text: str) -> str:
    """Remove inline [emotion/style] tags while keeping normal text clean for display or fallback."""
    def _repl(m: re.Match[str]) -> str:
        inner = m.group(1)
        return m.group(0) if _is_non_emotion_bracket_tag(inner) else ""
    out = TTS_EMOTION_TAG_RE.sub(_repl, text or "")
    return re.sub(r"\s+", " ", out).strip()


def parse_tts_emotion_segments(text: str, default_emotion: str = "neutral") -> list[tuple[str | None, str]]:
    """Parse inline '[语气标签]文本' segments BEFORE cleaning strips brackets.
    Returns list of (style_tag_or_None, segment_text).
    """
    raw = (text or "").strip()
    if not raw:
        return []
    matches = [m for m in TTS_EMOTION_TAG_RE.finditer(raw) if not _is_non_emotion_bracket_tag(m.group(1))]
    if not matches:
        return [(None, raw)]

    segments: list[tuple[str | None, str]] = []
    first_start = matches[0].start()
    if first_start > 0:
        prefix = raw[:first_start].strip()
        if prefix:
            segments.append((None, prefix))
    for idx, m in enumerate(matches):
        tag = m.group(1).strip()
        seg_start = m.end()
        seg_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
        seg_text = raw[seg_start:seg_end].strip()
        if seg_text:
            segments.append((tag, seg_text))
    return segments or [(None, raw)]


def clean_text_for_tts(text: str) -> str:
    """Strip emotion tags, Markdown, links, and parenthetical stage directions while preserving breath pauses."""
    cleaned = normalize_prosody_punctuation(text)
    cleaned = strip_tts_emotion_tags(cleaned)
    cleaned = URL_RE.sub("", cleaned)
    cleaned = PAREN_ACTION_RE.sub("", cleaned)
    cleaned = MD_RE.sub("", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned).strip()
    if not any(ch.isalnum() for ch in cleaned):
        return ""
    return cleaned

from app.core.tts_audio import (  # noqa: F401
    _MP3_BITRATES_V1_L3,
    _MP3_BITRATES_V2_L3,
    _MP3_SAMPLE_RATES,
    _parse_mp3_frames,
    estimate_mp3_duration_seconds,
    split_mp3_audio_by_silence,
)


def max_chars_for_tts(max_duration_seconds: float, speed: float, chars_per_sec: float = 4.2) -> int:
    """Compute a safe character budget whose real spoken duration stays comfortably below max_duration_seconds."""
    safe_speed = max(0.1, float(speed))
    cps = max(2.0, float(chars_per_sec))
    limit = max(1, int(max_duration_seconds * cps * safe_speed))
    while limit > 1 and round(max(1.0, limit / (cps * safe_speed)), 2) > max_duration_seconds:
        limit -= 1
    return limit


def _pack_pieces(pieces: list[str], max_chars: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if not piece:
            continue
        if len(piece) > max_chars:
            if current.strip():
                chunks.append(current.strip())
                current = ""
            for i in range(0, len(piece), max_chars):
                sub = piece[i : i + max_chars].strip()
                if sub:
                    chunks.append(sub)
            continue
        candidate = f"{current}{piece}"
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current.strip():
                chunks.append(current.strip())
            current = piece.lstrip()
    if current.strip():
        chunks.append(current.strip())
    return chunks


def split_text_for_tts(text: str, max_chars: int) -> list[str]:
    """Split text into sentence-aligned chunks, each within max_chars."""
    stripped = text.strip()
    if not stripped:
        return []
    safe_max = max(1, int(max_chars))
    if len(stripped) <= safe_max:
        return [stripped]

    sentences = [s for s in SENTENCE_SPLIT_RE.split(stripped) if s]
    expanded_pieces: list[str] = []
    for sent in sentences:
        if len(sent) <= safe_max:
            expanded_pieces.append(sent)
        else:
            clauses = [c for c in CLAUSE_SPLIT_RE.split(sent) if c]
            expanded_pieces.extend(clauses)
    return _pack_pieces(expanded_pieces, safe_max)


class DoubaoTTSService:
    """Synthesizes speech via Doubao TTS slot in Model Control Center with automatic text fallback."""

    def __init__(
        self,
        master_key: str,
        max_duration_seconds: float = 45.0,
        max_segments: int = 3,
        max_concurrency: int = 1,
        synthesizer: Callable[[str, dict[str, Any], float], Awaitable[tuple[bytes, float]]] | None = None,
        daily_char_limit: int = 5000,
        timezone_name: str = "Asia/Shanghai",
    ) -> None:
        self.master_key = master_key
        self.max_duration_seconds = max_duration_seconds
        self.max_segments = max(1, int(max_segments))
        self.max_concurrency = max(1, min(10, int(max_concurrency)))
        self._synth_sem_limit: int = self.max_concurrency
        self._synth_sem: asyncio.Semaphore = asyncio.Semaphore(self._synth_sem_limit)
        self._synthesizer = synthesizer
        self.daily_char_limit = int(daily_char_limit)
        self.timezone_name = timezone_name
        self._http_client: httpx.AsyncClient | None = None

    def _resolve_concurrency(self, provider: ModelProvider | None) -> tuple[asyncio.Semaphore, int]:
        raw = (provider.extra_config or {}).get("max_concurrency") if provider is not None else None
        limit = self.max_concurrency
        if raw is not None:
            try:
                limit = int(raw)
            except (ValueError, TypeError):
                limit = self.max_concurrency
        eff = max(1, min(10, limit))
        if eff != self._synth_sem_limit:
            self._synth_sem_limit = eff
            self._synth_sem = asyncio.Semaphore(eff)
        return self._synth_sem, eff

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(
                timeout=20.0,
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=60.0),
            )
        return self._http_client

    async def aclose(self) -> None:
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()
        self._http_client = None

    async def get_today_synthesized_chars(self, session: AsyncSession) -> int:
        tz = resolve_timezone(self.timezone_name)
        now_local = datetime.now(timezone.utc).astimezone(tz)
        start_utc = now_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        total = (
            await session.execute(
                select(func.coalesce(func.sum(func.length(TTSDelivery.cleaned_text)), 0)).where(
                    TTSDelivery.created_at >= start_utc,
                    TTSDelivery.synthesis_status == "synthesized",
                )
            )
        ).scalar_one()
        return int(total or 0)

    async def synthesize_and_record(
        self,
        session: AsyncSession,
        scene: str,
        target_id: int,
        text: str,
        intent: str = "answer_voice",
        emotion: str = "neutral",
        request_id: str | None = None,
        style_tag: str | None = None,
        context_text_override: str | None = None,
        speed_override: float | None = None,
        bypass_est_limit: bool = False,
        return_raw_on_too_long: bool = False,
    ) -> dict[str, Any]:
        resolved_tag = (style_tag or "").strip() or None
        if resolved_tag is None:
            parsed = parse_tts_emotion_segments(text, default_emotion=emotion)
            if parsed and parsed[0][0]:
                resolved_tag = parsed[0][0]
        v1_emotion = resolve_v1_emotion(resolved_tag or emotion, fallback=emotion)
        context_text = (
            context_text_override
            if context_text_override is not None
            else build_v3_context_text(
                [resolved_tag] if resolved_tag else [],
                emotion=emotion,
                intent=intent,
                scene=scene,
                inline_cues=extract_inline_voice_cues(text),
            )
        )
        display_fallback = strip_tts_emotion_tags(text) or text
        cleaned = clean_text_for_tts(text)
        speed = (
            float(speed_override)
            if speed_override is not None
            else resolve_style_speed(resolved_tag, emotion=emotion)
        )
        est_duration = round(max(1.0, len(cleaned) / (4.2 * speed)), 2)
        recorded_emotion = (resolved_tag or emotion or "neutral")[:32]

        delivery = TTSDelivery(
            request_id=request_id,
            scene=scene,
            target_id=target_id,
            intent=intent,
            cleaned_text=cleaned,
            emotion=recorded_emotion,
            speed_ratio=speed,
            duration_seconds=est_duration,
            synthesis_status="pending",
            onebot_status="pending",
            status="pending",
        )
        session.add(delivery)
        await session.flush()

        if not cleaned or (not bypass_est_limit and est_duration > self.max_duration_seconds):
            delivery.synthesis_status = "fallback_text"
            delivery.onebot_status = "skipped"
            delivery.status = "fallback_text"
            delivery.fallback_reason = (
                "empty_cleaned_text" if not cleaned else f"exceeded_max_duration_{self.max_duration_seconds}s"
            )
            await session.flush()
            return {"ok": False, "delivery_id": delivery.id, "fallback_text": display_fallback, "reason": delivery.fallback_reason}

        if self.daily_char_limit > 0:
            today_chars = await self.get_today_synthesized_chars(session)
            if today_chars + len(cleaned) > self.daily_char_limit:
                delivery.synthesis_status = "blocked_limit"
                delivery.onebot_status = "skipped"
                delivery.status = "fallback_text"
                delivery.fallback_reason = "tts_daily_char_limit_exceeded"
                await session.flush()
                return {
                    "ok": False,
                    "delivery_id": delivery.id,
                    "fallback_text": display_fallback,
                    "reason": delivery.fallback_reason,
                    "today_chars": today_chars,
                    "limit": self.daily_char_limit,
                }

        stmt = (
            select(ModelProvider)
            .where(ModelProvider.slot == "tts", ModelProvider.is_enabled.is_(True))
            .order_by(ModelProvider.role.desc())
        )
        provider = (await session.execute(stmt)).scalars().first()
        if provider is None and self._synthesizer is None:
            delivery.synthesis_status = "fallback_text"
            delivery.onebot_status = "skipped"
            delivery.status = "fallback_text"
            delivery.fallback_reason = "tts_provider_not_configured"
            await session.flush()
            return {"ok": False, "delivery_id": delivery.id, "fallback_text": display_fallback, "reason": delivery.fallback_reason}

        sem, _ = self._resolve_concurrency(provider)
        t0 = time.perf_counter()
        try:
            async with sem:
                t0 = time.perf_counter()
                if self._synthesizer is not None:
                    audio_bytes, actual_duration = await self._synthesizer(cleaned, {"emotion": v1_emotion, "style_tag": resolved_tag, "context_text": context_text}, speed)
                else:
                    assert provider is not None
                    token = decrypt_secret(provider.api_key_enc, self.master_key)
                    audio_bytes, actual_duration = await self._call_doubao_api(provider, token, cleaned, v1_emotion, speed, context_text=context_text, http_client=self._get_http_client())
            if provider is not None:
                provider.last_health_status = "healthy"
                provider.last_health_ms = int((time.perf_counter() - t0) * 1000)
                provider.last_checked_at = datetime.now(timezone.utc)

            hard_limit = max(self.max_duration_seconds, 58.0) if self._synthesizer is None else self.max_duration_seconds
            if actual_duration > hard_limit:
                if return_raw_on_too_long:
                    return {
                        "ok": False,
                        "delivery_id": delivery.id,
                        "audio_bytes": audio_bytes,
                        "duration_seconds": actual_duration,
                        "cleaned_text": cleaned,
                        "style_tag": resolved_tag,
                        "context_text": context_text,
                        "emotion": recorded_emotion,
                        "speed": speed,
                        "fallback_text": display_fallback,
                        "reason": f"audio_too_long_{actual_duration:.1f}s",
                    }
                delivery.synthesis_status = "fallback_text"
                delivery.onebot_status = "skipped"
                delivery.status = "fallback_text"
                delivery.fallback_reason = f"audio_too_long_{actual_duration:.1f}s"
                await session.flush()
                return {"ok": False, "delivery_id": delivery.id, "fallback_text": display_fallback, "reason": delivery.fallback_reason}

            delivery.duration_seconds = actual_duration
            delivery.synthesis_status = "synthesized"
            delivery.onebot_status = "pending"
            delivery.status = "synthesized"
            await session.flush()
            return {
                "ok": True,
                "delivery_id": delivery.id,
                "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
                "duration_seconds": actual_duration,
                "cleaned_text": cleaned,
                "synthesis_status": "synthesized",
                "style_tag": resolved_tag,
                "context_text": context_text,
            }
        except Exception as exc:
            if provider is not None:
                provider.last_health_status = "error"
                provider.last_health_ms = int((time.perf_counter() - t0) * 1000)
                provider.last_checked_at = datetime.now(timezone.utc)
            logger.warning("Doubao TTS failed, falling back to text: %s (%s)", type(exc).__name__, str(exc)[:120])
            delivery.synthesis_status = "failed"
            delivery.onebot_status = "skipped"
            delivery.status = "fallback_text"
            delivery.fallback_reason = str(exc)
            await session.flush()
            return {"ok": False, "delivery_id": delivery.id, "fallback_text": display_fallback, "reason": str(exc)}

    async def synthesize_segments_and_record(
        self,
        session: AsyncSession,
        scene: str,
        target_id: int,
        text: str,
        intent: str = "answer_voice",
        emotion: str = "neutral",
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Synthesize text into 1..max_segments emotion-aware, sentence-aligned voice chunks with atomic fallback."""
        display_fallback = strip_tts_emotion_tags(text) or text
        cleaned = clean_text_for_tts(text)
        if not cleaned:
            res = await self.synthesize_and_record(
                session=session,
                scene=scene,
                target_id=target_id,
                text=text,
                intent=intent,
                emotion=emotion,
                request_id=request_id,
            )
            return {**res, "segments": [], "segment_count": 0}

        tagged_parts = parse_tts_emotion_segments(text, default_emotion=emotion)
        clean_parts: list[tuple[str | None, str]] = []
        last_seen_tag: str | None = None
        for seg_tag, seg_raw in tagged_parts:
            seg_clean = clean_text_for_tts(seg_raw)
            if not seg_clean:
                continue
            eff_tag = seg_tag or last_seen_tag
            if seg_tag:
                last_seen_tag = seg_tag
            clean_parts.append((eff_tag, seg_clean))

        all_tags: list[str] = []
        for p_tag, _ in clean_parts:
            if p_tag and (not all_tags or all_tags[-1] != p_tag):
                all_tags.append(p_tag)

        total_part_chars = sum(len(p_txt) for _, p_txt in clean_parts) or 1
        whole_speed = round(
            sum(resolve_style_speed(p_tag, emotion=emotion) * len(p_txt) for p_tag, p_txt in clean_parts) / total_part_chars,
            3,
        ) if clean_parts else resolve_style_speed(None, emotion=emotion)
        whole_max_chars = max_chars_for_tts(self.max_duration_seconds, whole_speed)

        forced_split_max: int | None = None
        # Whole-passage-first: submit up to 300 chars in ONE cohesive Doubao V3 call for best prosody;
        # if actual MP3 exceeds QQ limit, losslessly split at quiet inter-sentence pauses instead of re-synthesizing.
        whole_inline_cues = extract_inline_voice_cues(text)
        whole_passage_budget = max(whole_max_chars, 300) if self._synthesizer is None else whole_max_chars
        if len(cleaned) <= whole_passage_budget:
            whole_context = build_v3_context_text(
                all_tags,
                emotion=emotion,
                intent=intent,
                segment_index=0,
                segment_count=1,
                scene=scene,
                inline_cues=whole_inline_cues,
            )
            tag_label = "→".join(all_tags)[:32] if all_tags else None
            res = await self.synthesize_and_record(
                session=session,
                scene=scene,
                target_id=target_id,
                text=cleaned,
                intent=intent,
                emotion=emotion,
                request_id=request_id,
                style_tag=tag_label,
                context_text_override=whole_context,
                speed_override=whole_speed,
                bypass_est_limit=(self._synthesizer is None),
                return_raw_on_too_long=True,
            )
            reason_str = str(res.get("reason") or "")
            if res.get("ok"):
                return {**res, "segments": [res], "segment_count": 1, "style_tags": all_tags}
            if reason_str.startswith("audio_too_long_") and res.get("audio_bytes"):
                audio_chunks = split_mp3_audio_by_silence(
                    res["audio_bytes"],
                    max_chunk_seconds=min(48.0, float(self.max_duration_seconds) + 3.0),
                )
                if audio_chunks and len(audio_chunks) <= max(self.max_segments, 4):
                    first_row = await session.get(TTSDelivery, res["delivery_id"])
                    seg_outputs: list[dict[str, Any]] = []
                    total_dur = 0.0
                    for idx, (chunk_bytes, chunk_dur) in enumerate(audio_chunks):
                        total_dur += chunk_dur
                        if idx == 0 and first_row is not None:
                            first_row.duration_seconds = chunk_dur
                            first_row.synthesis_status = "synthesized"
                            first_row.onebot_status = "pending"
                            first_row.status = "synthesized"
                            first_row.fallback_reason = None
                            row_id = first_row.id
                        else:
                            row = TTSDelivery(
                                request_id=request_id,
                                scene=scene,
                                target_id=target_id,
                                intent=intent,
                                cleaned_text=f"({idx + 1}/{len(audio_chunks)})",
                                emotion=str(res.get("emotion") or emotion)[:32],
                                speed_ratio=float(res.get("speed") or whole_speed),
                                duration_seconds=chunk_dur,
                                synthesis_status="synthesized",
                                onebot_status="pending",
                                status="synthesized",
                            )
                            session.add(row)
                            await session.flush()
                            row_id = row.id
                        seg_outputs.append({
                            "ok": True,
                            "delivery_id": row_id,
                            "audio_b64": base64.b64encode(chunk_bytes).decode("ascii"),
                            "duration_seconds": chunk_dur,
                            "cleaned_text": cleaned if idx == 0 else "",
                            "synthesis_status": "synthesized",
                            "style_tag": tag_label,
                            "context_text": whole_context,
                        })
                    await session.flush()
                    logger.info(
                        "TTS whole passage (%ss, %d chars) losslessly split into %d MP3 segments at silence boundaries",
                        res.get("duration_seconds"), len(cleaned), len(seg_outputs),
                    )
                    return {
                        "ok": True,
                        "delivery_id": seg_outputs[0]["delivery_id"],
                        "segments": seg_outputs,
                        "segment_count": len(seg_outputs),
                        "duration_seconds": round(total_dur, 2),
                        "cleaned_text": cleaned,
                        "synthesis_status": "synthesized",
                        "style_tag": tag_label,
                        "style_tags": all_tags,
                        "split_mode": "audio_silence",
                    }
                first_row = await session.get(TTSDelivery, res["delivery_id"])
                if first_row is not None:
                    first_row.synthesis_status = "fallback_text"
                    first_row.onebot_status = "skipped"
                    first_row.status = "fallback_text"
                    first_row.fallback_reason = reason_str
                    await session.flush()
            if not reason_str.startswith("audio_too_long_") or len(cleaned) < 40:
                res.pop("audio_bytes", None)
                res["fallback_text"] = display_fallback
                return {**res, "segments": [], "segment_count": 1, "style_tags": all_tags}
            logger.info("TTS whole passage hit %s for %d chars; falling back to text-split segments", reason_str, len(cleaned))
            forced_split_max = max(30, len(cleaned) // 2 + 8)

        # Over-limit path: split into sentence-aligned pieces using the slowest tag speed, then pack into fewest chunks
        split_speed = (
            min(resolve_style_speed(p_tag, emotion=emotion) for p_tag, _ in clean_parts)
            if clean_parts
            else whole_speed
        )
        split_max_chars = max_chars_for_tts(self.max_duration_seconds, min(whole_speed, split_speed))
        if forced_split_max is not None:
            split_max_chars = min(split_max_chars, forced_split_max)

        piece_items: list[tuple[str | None, str]] = []
        for p_tag, p_txt in clean_parts:
            for sent in SENTENCE_SPLIT_RE.split(p_txt):
                sent_s = sent.strip()
                if not sent_s:
                    continue
                if len(sent_s) <= split_max_chars:
                    piece_items.append((p_tag, sent_s))
                else:
                    for sub in split_text_for_tts(sent_s, split_max_chars):
                        piece_items.append((p_tag, sub))

        packed_chunks: list[tuple[str, list[str]]] = []
        cur_text = ""
        cur_tags: list[str] = []
        for p_tag, piece in piece_items:
            sep = " " if (cur_text and not cur_text.endswith(("。", "！", "？", "!", "?", "；", ";", "，", ","))) else ""
            candidate = f"{cur_text}{sep}{piece}" if cur_text else piece
            if len(candidate) <= split_max_chars:
                cur_text = candidate
                if p_tag and (not cur_tags or cur_tags[-1] != p_tag):
                    cur_tags.append(p_tag)
            else:
                if cur_text:
                    packed_chunks.append((cur_text, cur_tags))
                cur_text = piece
                cur_tags = [p_tag] if p_tag else []
        if cur_text:
            packed_chunks.append((cur_text, cur_tags))

        # Inherit previous chunk's trailing tag if a later chunk had no inline tag
        prev_tail_tag: str | None = None
        for idx, (c_txt, c_tags) in enumerate(packed_chunks):
            if not c_tags and prev_tail_tag:
                packed_chunks[idx] = (c_txt, [prev_tail_tag])
            elif c_tags:
                prev_tail_tag = c_tags[-1]

        chunks = [c_txt for c_txt, _ in packed_chunks]
        speed = whole_speed

        if len(chunks) > self.max_segments:
            est_total = round(max(1.0, len(cleaned) / (4.2 * speed)), 2)
            reason = f"exceeded_max_segments_{self.max_segments}({len(chunks)}_segments)"
            delivery = TTSDelivery(
                request_id=request_id,
                scene=scene,
                target_id=target_id,
                intent=intent,
                cleaned_text=cleaned,
                emotion=emotion,
                speed_ratio=speed,
                duration_seconds=est_total,
                synthesis_status="fallback_text",
                onebot_status="skipped",
                status="fallback_text",
                fallback_reason=reason,
            )
            session.add(delivery)
            await session.flush()
            logger.warning("TTS fallback before synthesis: %s (chars=%d)", reason, len(cleaned))
            return {
                "ok": False,
                "delivery_id": delivery.id,
                "fallback_text": display_fallback,
                "reason": reason,
                "segments": [],
                "segment_count": len(chunks),
            }

        if self.daily_char_limit > 0:
            today_chars = await self.get_today_synthesized_chars(session)
            total_batch_chars = sum(len(c) for c in chunks)
            if today_chars + total_batch_chars > self.daily_char_limit:
                est_total = round(max(1.0, len(cleaned) / (4.2 * speed)), 2)
                delivery = TTSDelivery(
                    request_id=request_id,
                    scene=scene,
                    target_id=target_id,
                    intent=intent,
                    cleaned_text=cleaned,
                    emotion=emotion,
                    speed_ratio=speed,
                    duration_seconds=est_total,
                    synthesis_status="blocked_limit",
                    onebot_status="skipped",
                    status="fallback_text",
                    fallback_reason="tts_daily_char_limit_exceeded",
                )
                session.add(delivery)
                await session.flush()
                logger.warning(
                    "TTS blocked by daily char limit: today=%d batch=%d limit=%d",
                    today_chars,
                    total_batch_chars,
                    self.daily_char_limit,
                )
                return {
                    "ok": False,
                    "delivery_id": delivery.id,
                    "fallback_text": display_fallback,
                    "reason": "tts_daily_char_limit_exceeded",
                    "today_chars": today_chars,
                    "limit": self.daily_char_limit,
                    "segments": [],
                    "segment_count": len(chunks),
                }

        segments: list[dict[str, Any]] = []
        total_segs = len(packed_chunks)
        is_monkeypatched = (
            getattr(self.synthesize_and_record, "__func__", None) is not DoubaoTTSService.synthesize_and_record
        )
        provider: ModelProvider | None = None
        sem = self._synth_sem
        eff_concurrency = self.max_concurrency
        if total_segs > 1 and not is_monkeypatched:
            stmt = (
                select(ModelProvider)
                .where(ModelProvider.slot == "tts", ModelProvider.is_enabled.is_(True))
                .order_by(ModelProvider.role.desc())
            )
            provider = (await session.execute(stmt)).scalars().first()
            sem, eff_concurrency = self._resolve_concurrency(provider)

        if total_segs > 1 and not is_monkeypatched and eff_concurrency > 1:
            if provider is None and self._synthesizer is None:
                delivery = TTSDelivery(
                    request_id=request_id,
                    scene=scene,
                    target_id=target_id,
                    intent=intent,
                    cleaned_text=cleaned,
                    emotion=emotion,
                    speed_ratio=speed,
                    duration_seconds=round(max(1.0, len(cleaned) / (4.2 * speed)), 2),
                    synthesis_status="fallback_text",
                    onebot_status="skipped",
                    status="fallback_text",
                    fallback_reason="tts_provider_not_configured",
                )
                session.add(delivery)
                await session.flush()
                return {
                    "ok": False,
                    "delivery_id": delivery.id,
                    "fallback_text": display_fallback,
                    "reason": "tts_provider_not_configured",
                    "segments": [],
                    "segment_count": len(chunks),
                }

            token = decrypt_secret(provider.api_key_enc, self.master_key) if (self._synthesizer is None and provider is not None) else ""

            async def _synth_one(idx: int, chunk: str, chunk_tags: list[str]) -> dict[str, Any]:
                seg_context = build_v3_context_text(
                    chunk_tags,
                    emotion=emotion,
                    intent=intent,
                    segment_index=idx,
                    segment_count=total_segs,
                    scene=scene,
                    inline_cues=extract_inline_voice_cues(chunk) or whole_inline_cues,
                )
                seg_speed = resolve_style_speed(chunk_tags[0] if chunk_tags else None, emotion=emotion)
                seg_label = "→".join(chunk_tags)[:32] if chunk_tags else None
                seg_cleaned = clean_text_for_tts(chunk)
                v1_emo = resolve_v1_emotion((chunk_tags[0] if chunk_tags else None) or emotion, fallback=emotion)
                rec_emo = (seg_label or emotion or "neutral")[:32]
                est_dur = round(max(1.0, len(seg_cleaned) / (4.2 * seg_speed)), 2)
                if not seg_cleaned or est_dur > self.max_duration_seconds:
                    return {
                        "ok": False,
                        "cleaned_text": seg_cleaned,
                        "emotion": rec_emo,
                        "speed": seg_speed,
                        "duration": est_dur,
                        "style_tag": seg_label,
                        "reason": "empty_cleaned_text" if not seg_cleaned else f"exceeded_max_duration_{self.max_duration_seconds}s",
                    }
                t0 = time.perf_counter()
                async with sem:
                    try:
                        if self._synthesizer is not None:
                            audio_bytes, actual_dur = await self._synthesizer(
                                seg_cleaned,
                                {"emotion": v1_emo, "style_tag": seg_label, "context_text": seg_context},
                                seg_speed,
                            )
                        else:
                            assert provider is not None
                            audio_bytes, actual_dur = await self._call_doubao_api(
                                provider, token, seg_cleaned, v1_emo, seg_speed, context_text=seg_context, http_client=self._get_http_client()
                            )
                        elapsed_ms = int((time.perf_counter() - t0) * 1000)
                        hard_limit = max(self.max_duration_seconds, 58.0) if self._synthesizer is None else self.max_duration_seconds
                        if actual_dur > hard_limit:
                            return {
                                "ok": False,
                                "cleaned_text": seg_cleaned,
                                "emotion": rec_emo,
                                "speed": seg_speed,
                                "duration": actual_dur,
                                "style_tag": seg_label,
                                "reason": f"audio_too_long_{actual_dur:.1f}s",
                            }
                        return {
                            "ok": True,
                            "cleaned_text": seg_cleaned,
                            "emotion": rec_emo,
                            "speed": seg_speed,
                            "duration": actual_dur,
                            "style_tag": seg_label,
                            "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
                            "elapsed_ms": elapsed_ms,
                        }
                    except Exception as exc:
                        return {
                            "ok": False,
                            "synthesis_status": "failed",
                            "cleaned_text": seg_cleaned,
                            "emotion": rec_emo,
                            "speed": seg_speed,
                            "duration": est_dur,
                            "style_tag": seg_label,
                            "reason": f"tts_error:{type(exc).__name__}:{exc}",
                        }

            raw_results = await asyncio.gather(
                *(_synth_one(idx, chunk, chunk_tags) for idx, (chunk, chunk_tags) in enumerate(packed_chunks))
            )
            all_ok = all(r.get("ok") for r in raw_results)
            if provider is not None:
                if all_ok:
                    provider.last_health_status = "healthy"
                    provider.last_health_ms = max(int(r.get("elapsed_ms", 0)) for r in raw_results)
                    provider.last_checked_at = datetime.now(timezone.utc)
                else:
                    provider.last_health_status = "error"
                    provider.last_checked_at = datetime.now(timezone.utc)

            first_fail_delivery_id: int | None = None
            first_fail_reason = "segment_synthesis_failed"
            for r in raw_results:
                is_ok = bool(r.get("ok"))
                row = TTSDelivery(
                    request_id=request_id,
                    scene=scene,
                    target_id=target_id,
                    intent=intent,
                    cleaned_text=r["cleaned_text"],
                    emotion=r["emotion"],
                    speed_ratio=r["speed"],
                    duration_seconds=r["duration"],
                    synthesis_status="synthesized" if is_ok else str(r.get("synthesis_status") or "fallback_text"),
                    onebot_status="pending" if (is_ok and all_ok) else "skipped",
                    status="synthesized" if (is_ok and all_ok) else "fallback_text",
                    fallback_reason=None if is_ok else str(r.get("reason") or "segment_synthesis_failed")[:255],
                )
                session.add(row)
                await session.flush()
                if is_ok and all_ok:
                    segments.append(
                        {
                            "ok": True,
                            "delivery_id": row.id,
                            "audio_b64": r["audio_b64"],
                            "duration_seconds": r["duration"],
                            "cleaned_text": r["cleaned_text"],
                            "synthesis_status": "synthesized",
                            "style_tag": r["style_tag"],
                        }
                    )
                elif not is_ok and first_fail_delivery_id is None:
                    first_fail_delivery_id = row.id
                    first_fail_reason = str(r.get("reason") or "segment_synthesis_failed")

            if not all_ok:
                return {
                    "ok": False,
                    "delivery_id": first_fail_delivery_id,
                    "fallback_text": display_fallback,
                    "reason": first_fail_reason,
                    "segments": [],
                    "segment_count": len(chunks),
                }
        else:
            for idx, (chunk, chunk_tags) in enumerate(packed_chunks):
                seg_context = build_v3_context_text(
                    chunk_tags,
                    emotion=emotion,
                    intent=intent,
                    segment_index=idx,
                    segment_count=total_segs,
                    scene=scene,
                    inline_cues=extract_inline_voice_cues(chunk) or whole_inline_cues,
                )
                seg_speed = resolve_style_speed(chunk_tags[0] if chunk_tags else None, emotion=emotion)
                seg_label = "→".join(chunk_tags)[:32] if chunk_tags else None
                seg_res = await self.synthesize_and_record(
                    session=session,
                    scene=scene,
                    target_id=target_id,
                    text=chunk,
                    intent=intent,
                    emotion=emotion,
                    request_id=request_id,
                    style_tag=seg_label,
                    context_text_override=seg_context,
                    speed_override=seg_speed,
                )
                if not seg_res.get("ok"):
                    for prev in segments:
                        prev_row = await session.get(TTSDelivery, prev["delivery_id"])
                        if prev_row is not None:
                            prev_row.onebot_status = "skipped"
                            prev_row.status = "fallback_text"
                    await session.flush()
                    return {
                        "ok": False,
                        "delivery_id": seg_res["delivery_id"],
                        "fallback_text": display_fallback,
                        "reason": seg_res.get("reason", "segment_synthesis_failed"),
                        "segments": [],
                        "segment_count": len(chunks),
                    }
                segments.append(seg_res)

        return {
            "ok": True,
            "delivery_id": segments[0]["delivery_id"],
            "delivery_ids": [s["delivery_id"] for s in segments],
            "audio_b64": segments[0]["audio_b64"],
            "duration_seconds": round(sum(float(s["duration_seconds"]) for s in segments), 2),
            "cleaned_text": cleaned,
            "synthesis_status": "synthesized",
            "segments": segments,
            "segment_count": len(segments),
            "style_tags": all_tags,
        }

    async def mark_onebot_receipt(
        self,
        session: AsyncSession,
        delivery_id: int,
        onebot_echo: str | None,
        onebot_status: str,
    ) -> None:
        """Record OneBot acceptance status separately from TTS synthesis status."""
        row = await session.get(TTSDelivery, delivery_id)
        if row is not None:
            row.onebot_echo = onebot_echo
            row.onebot_status = onebot_status
            row.status = "failed" if onebot_status == "failed" else "sent"
            await session.flush()

    @staticmethod
    async def _call_doubao_api(
        provider: ModelProvider,
        api_key: str,
        cleaned_text: str,
        emotion: str,
        speed: float,
        context_text: str = "",
        http_client: httpx.AsyncClient | None = None,
    ) -> tuple[bytes, float]:
        extra = provider.extra_config or {}
        is_tts3 = (
            "/api/v3/text-to-speech" in provider.base_url
            or "volces.com" in provider.base_url.lower()
            or str(extra.get("resource_id") or extra.get("model_id") or "").strip() == "doubao-seed-tts-3.0"
        )
        if is_tts3:
            speaker = (provider.model_name or str(extra.get("voice_type") or "")).strip()
            url = build_doubao_tts3_url(provider.base_url, speaker)
            headers = {
                "Content-Type": "application/json",
                "X-Api-Key": api_key,
                "X-Request-Id": str(uuid.uuid4()),
            }
            base_speed = float(extra["speed_ratio"]) if extra.get("speed_ratio") is not None else 1.0
            eff_speed = base_speed if extra.get("lock_speed_ratio") else max(0.5, min(2.0, round(base_speed * float(speed), 3)))
            ctx_hint = (context_text or "").strip() or str(extra.get("default_context_text") or "").strip()
            model_id = str(extra.get("model_id") or "doubao-seed-tts-3.0").strip() or "doubao-seed-tts-3.0"
            payload: dict[str, Any] = {
                "text": cleaned_text,
                "model_id": model_id,
                "output_format": {
                    "format": str(extra.get("format") or "mp3"),
                    "sample_rate": int(extra.get("sample_rate") or 24000),
                    "bit_rate": int(extra.get("bit_rate") or 160000),
                },
                "voice_settings": {
                    "speed": max(0.5, min(2.0, eff_speed)),
                    "volume": float(extra.get("volume", 1.0)),
                    "pitch": int(extra.get("pitch", extra.get("pitch_rate", 0))),
                    "instructions": [ctx_hint] if ctx_hint else [],
                },
                "enable_subtitle": False,
            }
            audio = bytearray()
            from contextlib import nullcontext
            client_ctx = nullcontext(http_client) if http_client is not None else httpx.AsyncClient(timeout=provider.timeout_seconds)
            async with client_ctx as client:
                async with client.stream("POST", url, headers=headers, json=payload) as response:
                    response.raise_for_status()
                    async for raw_line in response.aiter_lines():
                        line = raw_line.strip().removeprefix("data:").strip()
                        if line == "[DONE]":
                            break
                        if not line or line.startswith(("event:", ":")):
                            continue
                        chunk = json.loads(line)
                        if chunk.get("event") == "error" or chunk.get("error"):
                            raise RuntimeError(f"Doubao TTS 3.0 error: {chunk.get('error') or chunk}")
                        if chunk.get("audio"):
                            audio.extend(base64.b64decode(chunk["audio"], validate=True))
            if not audio:
                raise RuntimeError("Doubao TTS 3.0 returned no audio")
            raw_audio = bytes(audio)
            measured_dur = estimate_mp3_duration_seconds(raw_audio)
            return raw_audio, (measured_dur or round(max(1.0, len(cleaned_text) / (4.2 * eff_speed)), 2))

        if "/api/v3/tts/" in provider.base_url:
            speaker = (provider.model_name or str(extra.get("voice_type") or "")).strip()
            resource_id = resolve_doubao_v3_resource_id(speaker, extra)
            if str(extra.get("auth_mode") or "").lower() == "app_key" and extra.get("appid"):
                headers = {
                    "X-Api-App-Key": str(extra["appid"]),
                    "X-Api-Access-Key": api_key,
                    "X-Api-Resource-Id": resource_id,
                    "X-Api-Request-Id": str(uuid.uuid4()),
                }
            else:
                headers = {
                    "X-Api-Key": api_key,
                    "X-Api-Resource-Id": resource_id,
                    "X-Api-Request-Id": str(uuid.uuid4()),
                }
            base_speed = float(extra["speed_ratio"]) if extra.get("speed_ratio") is not None else 1.0
            eff_speed = base_speed if extra.get("lock_speed_ratio") else max(0.75, min(1.25, base_speed * float(speed)))
            audio_params: dict[str, Any] = {
                "format": str(extra.get("format") or "mp3"),
                "sample_rate": int(extra.get("sample_rate") or 24000),
                "loudness_rate": int(extra.get("loudness_rate", 0)),
                "speech_rate": max(-50, min(100, round((eff_speed - 1.0) * 100))),
            }
            if extra.get("pitch_rate") is not None:
                audio_params["pitch_rate"] = max(-12, min(12, int(extra["pitch_rate"])))
            req_params: dict[str, Any] = {
                "text": cleaned_text,
                "speaker": speaker,
                "audio_params": audio_params,
            }
            additions_obj: dict[str, Any] = {}
            if isinstance(extra.get("additions"), dict):
                additions_obj.update(extra["additions"])
            is_clone_v2 = resource_id == "seed-icl-2.0" or (
                speaker.startswith("S_") and resource_id not in ("seed-tts-3.0", "seed-tts-2.0", "seed-tts-1.0")
            )
            if is_clone_v2 and extra.get("enable_clone_v2_model_type", True):
                additions_obj.setdefault("model_type", 4)
            ctx_hint = (context_text or "").strip() or str(extra.get("default_context_text") or "").strip()
            if ctx_hint:
                additions_obj["context_texts"] = [ctx_hint]
            if additions_obj:
                req_params["additions"] = json.dumps(additions_obj, ensure_ascii=False)
            payload = {
                "user": {"uid": "companion_bot"},
                "req_params": req_params,
            }
            audio = bytearray()
            from contextlib import nullcontext
            client_ctx = nullcontext(http_client) if http_client is not None else httpx.AsyncClient(timeout=provider.timeout_seconds)
            async with client_ctx as client:
                async with client.stream("POST", provider.base_url, headers=headers, json=payload) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        line = line.strip().removeprefix("data:").strip()
                        if line == "[DONE]":
                            break
                        if not line or line.startswith(("event:", ":")):
                            continue
                        chunk = json.loads(line)
                        if chunk.get("code", 0) not in (0, 20000000):
                            raise RuntimeError(f"Volcengine V3 TTS returned code {chunk['code']}")
                        if chunk.get("data"):
                            audio.extend(base64.b64decode(chunk["data"], validate=True))
            if not audio:
                raise RuntimeError("Volcengine V3 TTS returned no audio")
            raw_audio = bytes(audio)
            measured_dur = estimate_mp3_duration_seconds(raw_audio)
            return raw_audio, (measured_dur or round(max(1.0, len(cleaned_text) / (4.2 * eff_speed)), 2))

        payload = {
            "app": {
                "appid": extra.get("appid", ""),
                "token": api_key,
                "cluster": extra.get("cluster", "volcano_tts"),
            },
            "user": {"uid": "companion_bot"},
            "audio": {
                "voice_type": provider.model_name or extra.get("voice_type", "BV700_V2_streaming"),
                "encoding": "mp3",
                "speed_ratio": speed,
                "emotion": emotion,
            },
            "request": {
                "reqid": uuid.uuid4().hex,
                "text": cleaned_text,
                "operation": "query",
            },
        }
        headers = {"Authorization": f"Bearer;{api_key}", "Content-Type": "application/json"}
        from contextlib import nullcontext
        v1_ctx = nullcontext(http_client) if http_client is not None else httpx.AsyncClient(timeout=provider.timeout_seconds)
        async with v1_ctx as client:
            resp = await client.post(provider.base_url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            audio_b64 = data.get("data", "")
            if not audio_b64:
                raise RuntimeError(f"Doubao TTS returned no audio data: {data.get('message', 'unknown')}")
            audio_bytes = base64.b64decode(audio_b64)
            duration = float(data.get("addition", {}).get("duration", 0)) / 1000.0
            if duration <= 0:
                duration = round(max(1.0, len(cleaned_text) / (4.2 * speed)), 2)
            return audio_bytes, duration
