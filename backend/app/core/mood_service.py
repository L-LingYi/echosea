"""Dual-Layer PAD Continuous Emotional State Machine (Global Slow Mood + Per-User Fast Emotion).

Grounded in:
- Sentipolis (arXiv:2601.18027): Continuous PAD (Pleasure/Valence, Arousal, Dominance) + dual-speed dynamics
  to prevent emotional amnesia across encounters.
- Appraisal-Based Chain-of-Emotion (Croissant et al., PLOS ONE 2024): Causal appraisal deltas updating state.
- Chain-of-Affect (arXiv:2512.12283) & Bounded Warmth (arXiv:2606.18259): Negative-streak boundary guard
  to prevent defensive numbing or sycophantic over-compliance.
"""
from __future__ import annotations

import math
import time
from typing import Any

WARM_PRAISE_CUES = (
    "可爱", "机灵", "聪明", "喜欢你", "棒", "厉害", "谢谢", "贴贴", "乖",
    "好看", "真好", "漂亮", "笑死", "牛逼", "好强", "不错", "哈哈", "好玩",
)
TEASE_ROAST_CUES = (
    "笨蛋", "傻瓜", "人工智障", "呆瓜", "废柴", "太菜", "闭嘴", "走开",
    "讨厌", "嫌弃", "干不过", "睡上觉了", "人机", "死机", "没心", "没感情",
)
COAX_CUES = (
    "哄", "别气", "不气", "给你顺毛", "赔礼", "请喝奶茶", "我错了",
    "原谅", "摸摸头", "别闹啦", "开玩笑", "逗你",
)
DISTRESS_CUES = (
    "难过", "崩溃", "委屈", "好累", "累死", "焦虑", "失眠", "哭了",
    "压力好大", "压力大", "心态崩", "烦死了", "好烦", "撑不住", "被骂了", "分手", "失业",
)


def _clamp(val: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(val)))


class MoodDriftService:
    """Tracks dual-speed PAD emotional state in Redis with exponential decay:
    1. Global slow-drifting Mood (`mood:drift:global`, half-life ~6h): ambient baseline across chats.
    2. Per-user fast-changing Emotion (`mood:user:{qq_id}`, half-life ~1.5h): relational continuity
       with causal context (`last_cause`, `last_thought`) and `negative_streak` boundary tracking.
    """

    KEY = "mood:drift:global"
    USER_KEY_PREFIX = "mood:user:"

    def __init__(
        self,
        store: Any,
        half_life_seconds: float = 5400.0,
        global_half_life_seconds: float = 21600.0,
    ) -> None:
        self.store = store
        self.half_life_seconds = max(300.0, float(half_life_seconds))
        self.global_half_life_seconds = max(self.half_life_seconds, float(global_half_life_seconds))

    def _decay(self, val: float, dt_seconds: float, half_life: float | None = None) -> float:
        if dt_seconds <= 0:
            return val
        hl = self.half_life_seconds if half_life is None else max(300.0, float(half_life))
        factor = math.exp(-dt_seconds * math.log(2.0) / hl)
        return val * factor

    def _user_key(self, user_qq: int) -> str:
        return f"{self.USER_KEY_PREFIX}{int(user_qq)}"

    async def _read_decayed_bucket(
        self,
        key: str,
        now: float,
        half_life: float,
    ) -> dict[str, Any]:
        raw = await self.store.get_json(key)
        if not isinstance(raw, dict):
            return {
                "valence": 0.0,
                "arousal": 0.0,
                "dominance": 0.0,
                "last_reason": "",
                "last_cause": "",
                "last_thought": "",
                "negative_streak": 0,
                "is_distress_care": False,
                "has_state": False,
            }
        dt = max(0.0, now - float(raw.get("updated_at", now)))
        val = _clamp(self._decay(float(raw.get("valence", 0.0)), dt, half_life))
        aro = _clamp(self._decay(float(raw.get("arousal", 0.0)), dt, half_life))
        dom = _clamp(self._decay(float(raw.get("dominance", 0.0)), dt, half_life))
        if abs(val) < 0.02:
            val = 0.0
        if abs(aro) < 0.02:
            aro = 0.0
        if abs(dom) < 0.02:
            dom = 0.0

        # Negative streak relaxes after > 2 hours of quiet
        neg_streak = int(raw.get("negative_streak") or 0)
        if dt > 7200.0:
            neg_streak = 0

        # Distress-care flag relaxes after > 1 hour of quiet
        is_distress_care = bool(raw.get("is_distress_care", False)) and dt <= 3600.0

        return {
            "valence": round(val, 4),
            "arousal": round(aro, 4),
            "dominance": round(dom, 4),
            "last_reason": str(raw.get("last_reason") or ""),
            "last_cause": str(raw.get("last_cause") or ""),
            "last_thought": str(raw.get("last_thought") or ""),
            "negative_streak": neg_streak,
            "is_distress_care": is_distress_care,
            "has_state": True,
        }

    def _derive_label_and_hint(
        self,
        *,
        val: float,
        aro: float,
        dom: float,
        baseline_mood: str,
        last_cause: str,
        last_thought: str,
        negative_streak: int,
        is_distress_care: bool,
    ) -> tuple[str, str, str]:
        label = baseline_mood
        hint = ""
        stance = "neutral"

        if is_distress_care:
            label = "warm_concern"
            stance = "empathetic_listen"
            hint = (
                "对方似乎有点低落或疲惫，先真正听懂ta在意什么、轻声承接或顺着追问一句，"
                "不要堆砌客服式安慰套话，也别急着讲大道理。"
            )
        elif negative_streak >= 3 and val <= -0.25:
            label = "cool_boundary"
            stance = "guarded_boundary"
            hint = (
                "对方连续几次扎心或恶意挤兑，心里有点冷下来了；保持礼貌边界、回复简短淡定，"
                "不卑微讨好也不失控互喷，等对方态度缓和再恢复热情。"
            )
        elif val >= 0.25:
            label = "sweet" if aro < 0.4 else "happy_excited"
            stance = "warm_playful"
            hint = "刚刚被顺着聊或者夸到了，心情偏甜雀跃，可以比平时多一分轻快和黏人小俏皮。"
        elif val <= -0.18:
            if dom >= -0.1:
                label = "tsundere_pout"
                stance = "tsundere_pout"
                hint = "刚才有点被扎心/挤兑，带着一点点小记仇和傲娇端着架子；若对方来哄或顺毛再慢慢软下来。"
            else:
                label = "mild_hurt"
                stance = "soft_retreat"
                hint = "刚才有点被戳到小委屈，语气稍微收一点、没那么闹腾，但依然真诚不阴阳。"
        elif aro >= 0.35:
            label = "playful"
            stance = "energetic"
            hint = "现在聊得正上头很活跃，接话反应更快一点。"

        cause_parts: list[str] = []
        if last_cause:
            cause_parts.append(f"上次互动留下的心绪：{last_cause}")
        if last_thought:
            cause_parts.append(f"内心余温：{last_thought}")
        if cause_parts:
            suffix = "（" + "；".join(cause_parts) + "）"
            hint = f"{hint}{suffix}" if hint else f"带着刚才互动的余温自然接话{suffix}。"

        return label, hint, stance

    async def get_snapshot(
        self,
        baseline_mood: str = "relaxed",
        baseline_energy: int = 80,
        now_ts: float | None = None,
        user_qq: int | None = None,
    ) -> dict[str, Any]:
        now = time.time() if now_ts is None else float(now_ts)
        global_state = await self._read_decayed_bucket(self.KEY, now, self.global_half_life_seconds)

        if user_qq is not None:
            user_state = await self._read_decayed_bucket(self._user_key(user_qq), now, self.half_life_seconds)
            if user_state["has_state"]:
                # Blend: 65% per-user relational emotion + 35% global slow mood
                val = _clamp(0.65 * user_state["valence"] + 0.35 * global_state["valence"])
                aro = _clamp(0.65 * user_state["arousal"] + 0.35 * global_state["arousal"])
                dom = _clamp(0.65 * user_state["dominance"] + 0.35 * global_state["dominance"])
                last_reason = user_state["last_reason"] or global_state["last_reason"]
                last_cause = user_state["last_cause"] or global_state["last_cause"]
                last_thought = user_state["last_thought"] or global_state["last_thought"]
                neg_streak = user_state["negative_streak"]
                is_distress_care = user_state["is_distress_care"]
            else:
                val = global_state["valence"]
                aro = global_state["arousal"]
                dom = global_state["dominance"]
                last_reason = global_state["last_reason"]
                last_cause = global_state["last_cause"]
                last_thought = global_state["last_thought"]
                neg_streak = 0
                is_distress_care = False
        else:
            user_state = None
            val = global_state["valence"]
            aro = global_state["arousal"]
            dom = global_state["dominance"]
            last_reason = global_state["last_reason"]
            last_cause = global_state["last_cause"]
            last_thought = global_state["last_thought"]
            neg_streak = global_state["negative_streak"]
            is_distress_care = global_state["is_distress_care"]

        label, hint, stance = self._derive_label_and_hint(
            val=val,
            aro=aro,
            dom=dom,
            baseline_mood=baseline_mood,
            last_cause=last_cause,
            last_thought=last_thought,
            negative_streak=neg_streak,
            is_distress_care=is_distress_care,
        )

        return {
            "valence": round(val, 3),
            "arousal": round(aro, 3),
            "dominance": round(dom, 3),
            "label": label,
            "relational_stance": stance,
            "energy": baseline_energy,
            "last_reason": last_reason,
            "last_cause": last_cause,
            "last_thought": last_thought,
            "negative_streak": neg_streak,
            "prompt_hint": hint,
            "user_qq": user_qq,
        }

    async def observe_interaction(
        self,
        text: str,
        addressed_to_bot: bool = False,
        has_sticker_laugh: bool = False,
        now_ts: float | None = None,
        user_qq: int | None = None,
        baseline_mood: str = "relaxed",
        baseline_energy: int = 80,
    ) -> dict[str, Any]:
        """Fast pre-LLM heuristic observation (also acts as fallback when appraisal is skipped)."""
        now = time.time() if now_ts is None else float(now_ts)
        target_key = self._user_key(user_qq) if user_qq is not None else self.KEY
        target_hl = self.half_life_seconds if user_qq is not None else self.global_half_life_seconds
        cur = await self._read_decayed_bucket(target_key, now, target_hl)

        val = float(cur["valence"])
        aro = float(cur["arousal"])
        dom = float(cur["dominance"])
        reason = cur["last_reason"]
        cause = cur["last_cause"]
        thought = cur["last_thought"]
        neg_streak = int(cur["negative_streak"])
        is_distress_care = False

        clean = (text or "").strip()
        dp = 0.0
        da = 0.0
        dd = 0.0

        if addressed_to_bot or has_sticker_laugh:
            if any(c in clean for c in DISTRESS_CUES):
                dp, da, dd = -0.08, -0.06, 0.05
                reason = "对方在倾诉低落或疲惫，切换认真倾听模式"
                cause = clean[:40]
                is_distress_care = True
                neg_streak = 0
            elif val < -0.05 and any(c in clean for c in COAX_CUES):
                dp, da, dd = 0.38, -0.05, 0.10
                reason = "被顺毛哄好了，嘴硬心软"
                cause = "对方来顺毛哄我了"
                neg_streak = 0
            elif any(c in clean for c in TEASE_ROAST_CUES):
                dp, da, dd = -0.25, 0.18, 0.06
                reason = "被调侃小记仇，等对方哄"
                cause = f"被吐槽「{clean[:24]}」"
                neg_streak += 1
            elif has_sticker_laugh or any(c in clean for c in WARM_PRAISE_CUES):
                dp, da, dd = 0.26, 0.14, 0.08
                reason = "互动开心，心情变甜"
                cause = "聊得挺开心"
                neg_streak = 0

        val = _clamp(val + dp)
        aro = _clamp(aro + da)
        dom = _clamp(dom + dd)

        ttl = 43200 if user_qq is not None else 86400
        await self.store.set_json(
            target_key,
            {
                "valence": round(val, 4),
                "arousal": round(aro, 4),
                "dominance": round(dom, 4),
                "updated_at": now,
                "last_reason": reason,
                "last_cause": cause,
                "last_thought": thought,
                "negative_streak": neg_streak,
                "is_distress_care": is_distress_care,
            },
            ttl_seconds=ttl,
        )

        # Gently bleed 25% of per-user emotional shift into global slow mood
        if user_qq is not None and (dp != 0.0 or da != 0.0 or dd != 0.0):
            g_cur = await self._read_decayed_bucket(self.KEY, now, self.global_half_life_seconds)
            await self.store.set_json(
                self.KEY,
                {
                    "valence": round(_clamp(g_cur["valence"] + dp * 0.25), 4),
                    "arousal": round(_clamp(g_cur["arousal"] + da * 0.25), 4),
                    "dominance": round(_clamp(g_cur["dominance"] + dd * 0.25), 4),
                    "updated_at": now,
                    "last_reason": reason or g_cur["last_reason"],
                    "last_cause": g_cur["last_cause"],
                    "last_thought": g_cur["last_thought"],
                    "negative_streak": g_cur["negative_streak"],
                    "is_distress_care": False,
                },
                ttl_seconds=86400,
            )

        return await self.get_snapshot(
            baseline_mood=baseline_mood,
            baseline_energy=baseline_energy,
            now_ts=now,
            user_qq=user_qq,
        )

    async def apply_appraisal(
        self,
        appraisal: dict[str, Any],
        *,
        user_qq: int | None = None,
        now_ts: float | None = None,
        baseline_mood: str = "relaxed",
        baseline_energy: int = 80,
    ) -> dict[str, Any]:
        """Apply single-pass LLM cognitive appraisal deltas (dp/da/dd + cause + inner thought) to PAD state."""
        if not isinstance(appraisal, dict):
            return await self.get_snapshot(
                baseline_mood=baseline_mood,
                baseline_energy=baseline_energy,
                now_ts=now_ts,
                user_qq=user_qq,
            )

        now = time.time() if now_ts is None else float(now_ts)
        # Bound per-turn deltas to prevent single-turn mood whiplash
        dp = _clamp(float(appraisal.get("dp", 0.0)), -0.45, 0.45)
        da = _clamp(float(appraisal.get("da", 0.0)), -0.40, 0.40)
        dd = _clamp(float(appraisal.get("dd", 0.0)), -0.35, 0.35)
        cause = str(appraisal.get("cause") or "").strip()[:80]
        thought = str(appraisal.get("thought") or "").strip()[:80]
        tone = str(appraisal.get("tone") or "").strip().lower()

        target_key = self._user_key(user_qq) if user_qq is not None else self.KEY
        target_hl = self.half_life_seconds if user_qq is not None else self.global_half_life_seconds
        cur = await self._read_decayed_bucket(target_key, now, target_hl)

        val = _clamp(cur["valence"] + dp)
        aro = _clamp(cur["arousal"] + da)
        dom = _clamp(cur["dominance"] + dd)

        neg_streak = int(cur["negative_streak"])
        if dp <= -0.15 and tone not in ("care", "empathy", "concern", "warm_concern"):
            neg_streak += 1
        elif dp >= 0.08 or tone in ("warm", "coaxed", "happy", "care", "empathy"):
            neg_streak = 0

        is_distress_care = tone in ("care", "empathy", "concern", "warm_concern")

        await self.store.set_json(
            target_key,
            {
                "valence": round(val, 4),
                "arousal": round(aro, 4),
                "dominance": round(dom, 4),
                "updated_at": now,
                "last_reason": cause or cur["last_reason"],
                "last_cause": cause or cur["last_cause"],
                "last_thought": thought or cur["last_thought"],
                "negative_streak": neg_streak,
                "is_distress_care": is_distress_care,
            },
            ttl_seconds=43200 if user_qq is not None else 86400,
        )

        # Bleed 25% into global slow mood
        if user_qq is not None:
            g_cur = await self._read_decayed_bucket(self.KEY, now, self.global_half_life_seconds)
            await self.store.set_json(
                self.KEY,
                {
                    "valence": round(_clamp(g_cur["valence"] + dp * 0.25), 4),
                    "arousal": round(_clamp(g_cur["arousal"] + da * 0.25), 4),
                    "dominance": round(_clamp(g_cur["dominance"] + dd * 0.25), 4),
                    "updated_at": now,
                    "last_reason": cause or g_cur["last_reason"],
                    "last_cause": g_cur["last_cause"],
                    "last_thought": g_cur["last_thought"],
                    "negative_streak": g_cur["negative_streak"],
                    "is_distress_care": False,
                },
                ttl_seconds=86400,
            )

        return await self.get_snapshot(
            baseline_mood=baseline_mood,
            baseline_energy=baseline_energy,
            now_ts=now,
            user_qq=user_qq,
        )
