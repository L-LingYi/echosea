"""Three-Speed Asynchronous Affective & Relational State Simulator.

Architecture:
1. Fast Layer (`mood:user:{qq_id}`, half-life ~1.5h): Per-user PAD emotion, causal context
   (`last_cause`, `last_thought`), distress-care flag, and `negative_streak` boundary guard.
2. Medium Layer (`mood:drift:global`, half-life ~6h): Global ambient PAD mood, simulated
   `social_battery` (0.0-1.0), and circadian life-rhythm baseline updated autonomously by
   background `simulate_tick()` (0 LLM tokens, <1 ms).
3. Slow Layer (`mood:trust:{qq_id}`, half-life ~14d): Per-user relational `trust` updated via
   bounded EMA (no fragile multiplication, no unbounded drift) plus expiring `pending_expectation`.

Grounded in:
- Sentipolis (arXiv:2601.18027): Continuous PAD + multi-speed dynamics to prevent emotional amnesia.
- Appraisal-Based Chain-of-Emotion (Croissant et al., PLOS ONE 2024): Causal appraisal deltas.
- Chain-of-Affect (arXiv:2512.12283) & Bounded Warmth (arXiv:2606.18259): Negative-streak boundary guard.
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

# Circadian mood baseline nudges for pure-math background simulation ticks
_CIRCADIAN_TARGETS: dict[str, tuple[float, float]] = {
    "happy": (0.14, 0.10),
    "excited": (0.16, 0.24),
    "relaxed": (0.05, -0.04),
    "sleepy": (0.0, -0.22),
}


def _clamp(val: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(val)))


class MoodDriftService:
    """Three-speed asynchronous affective & relational state simulator backed by Redis/memory.

    Hot-path `get_snapshot()` is strictly read-only and millisecond-fast; background
    `simulate_tick()` evolves circadian mood and `social_battery` with zero LLM calls;
    post-turn `apply_appraisal()` updates fast PAD emotion and slow EMA relational trust.
    """

    KEY = "mood:drift:global"
    USER_KEY_PREFIX = "mood:user:"
    TRUST_KEY_PREFIX = "mood:trust:"

    def __init__(
        self,
        store: Any,
        half_life_seconds: float = 5400.0,
        global_half_life_seconds: float = 21600.0,
        trust_half_life_seconds: float = 1209600.0,  # 14 days
        trust_ema_alpha: float = 0.15,
        battery_recovery_half_life_seconds: float = 7200.0,  # 2 hours
        expectation_ttl_seconds: float = 172800.0,  # 48 hours
    ) -> None:
        self.store = store
        self.half_life_seconds = max(300.0, float(half_life_seconds))
        self.global_half_life_seconds = max(self.half_life_seconds, float(global_half_life_seconds))
        self.trust_half_life_seconds = max(86400.0, float(trust_half_life_seconds))
        self.trust_ema_alpha = _clamp(trust_ema_alpha, 0.02, 0.5)
        self.battery_recovery_half_life_seconds = max(600.0, float(battery_recovery_half_life_seconds))
        self.expectation_ttl_seconds = max(3600.0, float(expectation_ttl_seconds))

    def _decay(self, val: float, dt_seconds: float, half_life: float | None = None) -> float:
        if dt_seconds <= 0:
            return val
        hl = self.half_life_seconds if half_life is None else max(300.0, float(half_life))
        factor = math.exp(-dt_seconds * math.log(2.0) / hl)
        return val * factor

    def _approach_target(self, current: float, target: float, dt_seconds: float, half_life: float) -> float:
        if dt_seconds <= 0:
            return current
        factor = math.exp(-dt_seconds * math.log(2.0) / max(60.0, float(half_life)))
        return target + (current - target) * factor

    def _user_key(self, user_qq: int) -> str:
        return f"{self.USER_KEY_PREFIX}{int(user_qq)}"

    def _trust_key(self, user_qq: int) -> str:
        return f"{self.TRUST_KEY_PREFIX}{int(user_qq)}"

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
                "social_battery": 0.85,
                "baseline_mood": "",
                "baseline_energy": None,
                "ambient_activity": "",
                "has_state": False,
            }
        dt = max(0.0, now - float(raw.get("updated_at", now)))
        raw_val = float(raw.get("valence", 0.0))
        val_hl = half_life * 1.25 if raw_val < 0.0 else half_life
        val = _clamp(self._decay(raw_val, dt, val_hl))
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

        # Social battery smoothly recharges toward circadian target over quiet time
        raw_energy = raw.get("baseline_energy")
        battery_target = _clamp((float(raw_energy) / 100.0) if raw_energy is not None else 0.85, 0.25, 1.0)
        raw_battery = raw.get("social_battery")
        cur_battery = float(raw_battery) if raw_battery is not None else battery_target
        social_battery = _clamp(
            self._approach_target(cur_battery, battery_target, dt, self.battery_recovery_half_life_seconds),
            0.05,
            1.0,
        )

        return {
            "valence": round(val, 4),
            "arousal": round(aro, 4),
            "dominance": round(dom, 4),
            "last_reason": str(raw.get("last_reason") or ""),
            "last_cause": str(raw.get("last_cause") or ""),
            "last_thought": str(raw.get("last_thought") or ""),
            "negative_streak": neg_streak,
            "is_distress_care": is_distress_care,
            "social_battery": round(social_battery, 3),
            "baseline_mood": str(raw.get("baseline_mood") or ""),
            "baseline_energy": int(raw_energy) if raw_energy is not None else None,
            "ambient_activity": str(raw.get("ambient_activity") or ""),
            "has_state": True,
        }

    async def _read_trust_bucket(self, user_qq: int, now: float) -> dict[str, Any]:
        raw = await self.store.get_json(self._trust_key(user_qq))
        if not isinstance(raw, dict):
            return {
                "trust": 0.0,
                "pending_expectation": "",
                "expectation_at": 0.0,
                "interactions": 0,
            }
        dt = max(0.0, now - float(raw.get("updated_at", now)))
        trust = _clamp(self._decay(float(raw.get("trust", 0.0)), dt, self.trust_half_life_seconds))
        if abs(trust) < 0.01:
            trust = 0.0

        pending_exp = str(raw.get("pending_expectation") or "").strip()[:60]
        exp_at = float(raw.get("expectation_at") or 0.0)
        if pending_exp and exp_at > 0 and (now - exp_at) > self.expectation_ttl_seconds:
            pending_exp = ""
            exp_at = 0.0

        return {
            "trust": round(trust, 4),
            "pending_expectation": pending_exp,
            "expectation_at": exp_at,
            "interactions": int(raw.get("interactions") or 0),
        }

    async def _update_trust_bucket(
        self,
        user_qq: int,
        now: float,
        *,
        signal: float | None = None,
        expectation: str | None = None,
        clear_expectation: bool = False,
    ) -> dict[str, Any]:
        cur = await self._read_trust_bucket(user_qq, now)
        trust = float(cur["trust"])
        if signal is not None:
            bounded_signal = _clamp(signal, -1.0, 1.0)
            # Bounded EMA: M_{t+1} = M_t + alpha * (E - M_t)
            trust = _clamp(trust + self.trust_ema_alpha * (bounded_signal - trust), -1.0, 1.0)

        pending_exp = cur["pending_expectation"]
        exp_at = cur["expectation_at"]
        if clear_expectation:
            pending_exp = ""
            exp_at = 0.0
        elif expectation:
            pending_exp = str(expectation).strip()[:60]
            exp_at = now

        payload = {
            "trust": round(trust, 4),
            "pending_expectation": pending_exp,
            "expectation_at": exp_at,
            "interactions": int(cur["interactions"]) + (1 if signal is not None else 0),
            "updated_at": now,
        }
        await self.store.set_json(self._trust_key(user_qq), payload, ttl_seconds=2592000)  # 30 days
        return payload

    @staticmethod
    def _trust_tier(trust: float) -> str:
        if trust >= 0.45:
            return "high_trust"
        if trust >= 0.18:
            return "warm_trust"
        if trust <= -0.35:
            return "guarded_trust"
        if trust <= -0.15:
            return "cautious_trust"
        return "neutral"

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
        trust: float = 0.0,
        social_battery: float = 0.85,
        pending_expectation: str = "",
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

        # Translate slow relational trust & social battery into concise natural cues (never raw floats)
        extra_notes: list[str] = []
        trust_tier = self._trust_tier(trust)
        if trust_tier == "high_trust" and stance not in ("guarded_boundary", "tsundere_pout"):
            extra_notes.append("平时相处很放心，说话可以更松弛直球一点")
        elif trust_tier == "guarded_trust" and stance != "guarded_boundary":
            extra_notes.append("之前被扎心过几次，潜意识里还留着一点分寸和防备")

        if social_battery <= 0.35 and not is_distress_care:
            extra_notes.append("刚聊得有点久稍微有点懒洋洋，句子自然简短些，不必硬撑热闹")

        if pending_expectation:
            extra_notes.append(f"心里还隐约惦记着一个小约定：{pending_expectation}")

        if extra_notes:
            note_str = "；".join(extra_notes) + "。"
            hint = f"{hint} {note_str}".strip() if hint else note_str

        cause_parts: list[str] = []
        if last_cause:
            cause_parts.append(f"上次互动留下的心绪：{last_cause}")
        if last_thought:
            cause_parts.append(f"内心余温：{last_thought}")
        if cause_parts:
            suffix = "（" + "；".join(cause_parts) + "）"
            hint = f"{hint}{suffix}" if hint else f"带着刚才互动的余温自然接话{suffix}。"

        return label, hint, stance

    async def simulate_tick(
        self,
        *,
        baseline_mood: str = "relaxed",
        baseline_energy: int = 80,
        activity: str = "",
        local_hour: int | None = None,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Pure-math background simulation tick (0 LLM tokens, <1 ms).

        Gently nudges global ambient mood and recharges social_battery toward the current
        circadian life-schedule target so hot-path `get_snapshot()` always reads fresh state.
        """
        now = time.time() if now_ts is None else float(now_ts)
        g_cur = await self._read_decayed_bucket(self.KEY, now, self.global_half_life_seconds)

        target_v, target_a = _CIRCADIAN_TARGETS.get(baseline_mood, (0.04, 0.0))
        # Subtle 12% pull toward circadian baseline so strong real events still dominate
        new_val = _clamp(g_cur["valence"] + 0.12 * (target_v - g_cur["valence"]))
        new_aro = _clamp(g_cur["arousal"] + 0.12 * (target_a - g_cur["arousal"]))
        new_dom = g_cur["dominance"]

        battery_target = _clamp(float(baseline_energy) / 100.0, 0.25, 1.0)
        new_battery = _clamp(g_cur["social_battery"] + 0.18 * (battery_target - g_cur["social_battery"]), 0.05, 1.0)

        await self.store.set_json(
            self.KEY,
            {
                "valence": round(new_val, 4),
                "arousal": round(new_aro, 4),
                "dominance": round(new_dom, 4),
                "updated_at": now,
                "last_reason": g_cur["last_reason"],
                "last_cause": g_cur["last_cause"],
                "last_thought": g_cur["last_thought"],
                "negative_streak": g_cur["negative_streak"],
                "is_distress_care": False,
                "social_battery": round(new_battery, 3),
                "baseline_mood": baseline_mood,
                "baseline_energy": int(baseline_energy),
                "ambient_activity": str(activity or g_cur["ambient_activity"])[:60],
                "local_hour": local_hour,
            },
            ttl_seconds=86400,
        )
        return await self.get_snapshot(
            baseline_mood=baseline_mood,
            baseline_energy=baseline_energy,
            now_ts=now,
        )

    async def get_snapshot(
        self,
        baseline_mood: str = "relaxed",
        baseline_energy: int = 80,
        now_ts: float | None = None,
        user_qq: int | None = None,
    ) -> dict[str, Any]:
        """Fast read-only state extraction for the hot reply path (0 writes, 0 LLM calls)."""
        now = time.time() if now_ts is None else float(now_ts)
        global_state = await self._read_decayed_bucket(self.KEY, now, self.global_half_life_seconds)

        eff_baseline_mood = baseline_mood
        if baseline_mood == "relaxed" and global_state["baseline_mood"]:
            eff_baseline_mood = global_state["baseline_mood"]
        eff_energy = (
            global_state["baseline_energy"]
            if (baseline_energy == 80 and global_state["baseline_energy"] is not None)
            else baseline_energy
        )
        social_battery = float(global_state["social_battery"])

        trust_val = 0.0
        pending_exp = ""
        if user_qq is not None:
            user_state = await self._read_decayed_bucket(self._user_key(user_qq), now, self.half_life_seconds)
            trust_state = await self._read_trust_bucket(user_qq, now)
            trust_val = float(trust_state["trust"])
            pending_exp = str(trust_state["pending_expectation"])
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
            baseline_mood=eff_baseline_mood,
            last_cause=last_cause,
            last_thought=last_thought,
            negative_streak=neg_streak,
            is_distress_care=is_distress_care,
            trust=trust_val,
            social_battery=social_battery,
            pending_expectation=pending_exp,
        )

        return {
            "valence": round(val, 3),
            "arousal": round(aro, 3),
            "dominance": round(dom, 3),
            "label": label,
            "relational_stance": stance,
            "energy": eff_energy,
            "social_battery": round(social_battery, 3),
            "trust": round(trust_val, 3),
            "trust_tier": self._trust_tier(trust_val),
            "pending_expectation": pending_exp,
            "ambient_activity": global_state["ambient_activity"],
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
        trust_signal: float | None = None

        if addressed_to_bot or has_sticker_laugh:
            if any(c in clean for c in DISTRESS_CUES):
                dp, da, dd = -0.08, -0.06, 0.05
                reason = "对方在倾诉低落或疲惫，切换认真倾听模式"
                cause = clean[:40]
                is_distress_care = True
                neg_streak = 0
                trust_signal = 0.35
            elif val < -0.05 and any(c in clean for c in COAX_CUES):
                trust_now = float((await self._read_trust_bucket(user_qq, now))["trust"]) if user_qq is not None else 0.0
                dp = 0.45 if trust_now >= 0.45 else 0.38
                da, dd = -0.05, 0.10
                reason = "被顺毛哄好了，嘴硬心软"
                cause = "对方来顺毛哄我了"
                neg_streak = 0
                trust_signal = 0.55
            elif any(c in clean for c in TEASE_ROAST_CUES):
                trust_now = float((await self._read_trust_bucket(user_qq, now))["trust"]) if user_qq is not None else 0.0
                dp = -0.18 if trust_now >= 0.45 else -0.28
                da, dd = 0.18, 0.06
                reason = "被调侃小记仇，等对方哄"
                cause = f"被吐槽「{clean[:24]}」"
                neg_streak += 1
                trust_signal = -0.35 if (neg_streak >= 2 and trust_now >= 0.45) else (-0.45 if neg_streak >= 2 else -0.20)
            elif has_sticker_laugh or any(c in clean for c in WARM_PRAISE_CUES):
                dp, da, dd = 0.26, 0.14, 0.08
                reason = "互动开心，心情变甜"
                cause = "聊得挺开心"
                neg_streak = 0
                trust_signal = 0.50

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
                "social_battery": cur["social_battery"],
                "baseline_mood": cur["baseline_mood"],
                "baseline_energy": cur["baseline_energy"],
                "ambient_activity": cur["ambient_activity"],
            },
            ttl_seconds=ttl,
        )

        # Gently bleed 25% of per-user emotional shift into global slow mood & drain social_battery slightly
        g_cur = await self._read_decayed_bucket(self.KEY, now, self.global_half_life_seconds)
        battery_drain = 0.025 if addressed_to_bot else 0.0
        if (user_qq is not None and (dp != 0.0 or da != 0.0 or dd != 0.0)) or battery_drain > 0.0:
            new_battery = _clamp(g_cur["social_battery"] - battery_drain, 0.05, 1.0)
            await self.store.set_json(
                self.KEY,
                {
                    # Cross-user hostility shield: positive vibes bleed 25%, negative irritation bleeds only 8%
                    "valence": round(_clamp(g_cur["valence"] + (dp * (0.08 if dp < 0.0 else 0.25) if user_qq is not None else 0.0)), 4),
                    "arousal": round(_clamp(g_cur["arousal"] + (da * (0.10 if dp < 0.0 else 0.25) if user_qq is not None else 0.0)), 4),
                    "dominance": round(_clamp(g_cur["dominance"] + (dd * 0.20 if user_qq is not None else 0.0)), 4),
                    "updated_at": now,
                    "last_reason": reason or g_cur["last_reason"],
                    "last_cause": g_cur["last_cause"],
                    "last_thought": g_cur["last_thought"],
                    "negative_streak": g_cur["negative_streak"],
                    "is_distress_care": False,
                    "social_battery": round(new_battery, 3),
                    "baseline_mood": g_cur["baseline_mood"] or baseline_mood,
                    "baseline_energy": g_cur["baseline_energy"] if g_cur["baseline_energy"] is not None else baseline_energy,
                    "ambient_activity": g_cur["ambient_activity"],
                },
                ttl_seconds=86400,
            )

        if user_qq is not None and trust_signal is not None:
            await self._update_trust_bucket(user_qq, now, signal=trust_signal)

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
        """Apply single-pass LLM cognitive appraisal deltas (dp/da/dd + optional dt/expect + cause/thought)."""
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
        raw_dt = appraisal.get("dt", appraisal.get("trust", None))
        expect = str(appraisal.get("expect") or "").strip()[:60]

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
                "social_battery": cur["social_battery"],
                "baseline_mood": cur["baseline_mood"],
                "baseline_energy": cur["baseline_energy"],
                "ambient_activity": cur["ambient_activity"],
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
                    "social_battery": g_cur["social_battery"],
                    "baseline_mood": g_cur["baseline_mood"] or baseline_mood,
                    "baseline_energy": g_cur["baseline_energy"] if g_cur["baseline_energy"] is not None else baseline_energy,
                    "ambient_activity": g_cur["ambient_activity"],
                },
                ttl_seconds=86400,
            )

            # Update slow EMA relational trust & optional pending expectation
            trust_signal: float | None = None
            if raw_dt is not None:
                try:
                    dt_val = float(raw_dt)
                    if abs(dt_val) > 1e-6:
                        trust_signal = _clamp(dt_val * 2.5, -1.0, 1.0)
                except (TypeError, ValueError):
                    pass
            elif abs(dp) >= 0.12 and not is_distress_care:
                trust_signal = _clamp(dp * 1.8, -0.85, 0.85)
            elif is_distress_care:
                trust_signal = 0.35

            clear_exp = expect.lower() in ("none", "done", "clear", "已兑现", "无")
            await self._update_trust_bucket(
                user_qq,
                now,
                signal=trust_signal,
                expectation=(None if clear_exp else (expect or None)),
                clear_expectation=clear_exp,
            )

        return await self.get_snapshot(
            baseline_mood=baseline_mood,
            baseline_energy=baseline_energy,
            now_ts=now,
            user_qq=user_qq,
        )

    async def apply_memory_resonance(
        self,
        recalled_episodes: list[dict[str, Any]],
        *,
        user_qq: int | None = None,
        snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Memory-evoked affective resonance: high-salience emotional memories subtly color current feeling."""
        snap = dict(snapshot or {})
        if not recalled_episodes:
            return snap
        best = None
        best_strength = 0.0
        for ep in recalled_episodes:
            sal = float(ep.get("emotional_salience") or 0.0)
            val = float(ep.get("emotion_valence") or 0.0)
            strength = sal * abs(val)
            if sal >= 0.65 and abs(val) >= 0.35 and strength > best_strength:
                best_strength = strength
                best = (val, sal, str(ep.get("title") or "").strip())
        if best is None:
            return snap
        ep_val, ep_sal, ep_title = best
        delta_p = _clamp(ep_val * ep_sal * 0.10, -0.08, 0.08)
        new_val = round(_clamp(float(snap.get("valence", 0.0)) + delta_p), 4)
        snap["valence"] = new_val
        cue = (
            f"想起和「{ep_title[:16]}」有关的温暖回忆，心里泛起一点甜意"
            if ep_val > 0
            else f"隐约想起「{ep_title[:16]}」那段有点酸涩的旧事，语气自然柔和一些"
        )
        snap["memory_resonance_hint"] = cue
        if snap.get("prompt_hint"):
            snap["prompt_hint"] = f"{snap['prompt_hint']}；{cue}"
        return snap
