"""Lightweight Continuous 2D Mood State Machine (Valence + Arousal in Redis with exponential decay)."""
from __future__ import annotations

import math
import time
from typing import Any

WARM_PRAISE_CUES = ("可爱", "机灵", "聪明", "喜欢你", "棒", "厉害", "谢谢", "贴贴", "乖", "好看", "真好", "漂亮", "笑死", "牛逼", "好强", "不错", "哈哈", "好玩")
TEASE_ROAST_CUES = ("笨蛋", "傻瓜", "人工智障", "呆瓜", "废柴", "太菜", "闭嘴", "走开", "讨厌", "嫌弃", "干不过", "睡上觉了", "人机", "死机")
COAX_CUES = ("哄", "别气", "不气", "给你顺毛", "赔礼", "请喝奶茶", "我错了", "原谅", "摸摸头", "别闹啦", "开玩笑", "逗你")


class MoodDriftService:
    """Tracks short-term emotional drift (valence/arousal in [-1, 1]) decaying exponentially back to baseline."""

    KEY = "mood:drift:global"

    def __init__(self, store: Any, half_life_seconds: float = 5400.0) -> None:
        self.store = store
        self.half_life_seconds = max(300.0, float(half_life_seconds))

    def _decay(self, val: float, dt_seconds: float) -> float:
        if dt_seconds <= 0:
            return val
        factor = math.exp(-dt_seconds * math.log(2.0) / self.half_life_seconds)
        return val * factor

    async def get_snapshot(
        self,
        baseline_mood: str = "relaxed",
        baseline_energy: int = 80,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        now = time.time() if now_ts is None else float(now_ts)
        raw = await self.store.get_json(self.KEY)
        if not isinstance(raw, dict):
            return {
                "valence": 0.0,
                "arousal": 0.0,
                "label": baseline_mood,
                "energy": baseline_energy,
                "last_reason": "",
                "prompt_hint": "",
            }
        dt = max(0.0, now - float(raw.get("updated_at", now)))
        val = max(-1.0, min(1.0, self._decay(float(raw.get("valence", 0.0)), dt)))
        aro = max(-1.0, min(1.0, self._decay(float(raw.get("arousal", 0.0)), dt)))
        if abs(val) < 0.02:
            val = 0.0
        if abs(aro) < 0.02:
            aro = 0.0

        label = baseline_mood
        hint = ""
        if val >= 0.25:
            label = "sweet" if aro < 0.4 else "happy_excited"
            hint = "刚刚被顺着聊或者夸到了，心情偏甜雀跃，可以比平时多一分轻快和黏人小俏皮。"
        elif val <= -0.18:
            label = "tsundere_pout"
            hint = "刚才有点被群友扎心/挤兑，带着一点点小记仇和傲娇端着架子；若对方来哄或顺毛再慢慢软下来。"
        elif aro >= 0.35:
            label = "playful"
            hint = "现在聊得正上头很活跃，接话反应更快一点。"

        return {
            "valence": round(val, 3),
            "arousal": round(aro, 3),
            "label": label,
            "energy": baseline_energy,
            "last_reason": str(raw.get("last_reason") or ""),
            "prompt_hint": hint,
        }

    async def observe_interaction(
        self,
        text: str,
        addressed_to_bot: bool = False,
        has_sticker_laugh: bool = False,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        now = time.time() if now_ts is None else float(now_ts)
        cur = await self.get_snapshot(now_ts=now)
        val = float(cur["valence"])
        aro = float(cur["arousal"])
        reason = cur.get("last_reason") or ""

        clean = (text or "").strip()
        if addressed_to_bot or has_sticker_laugh:
            if val < -0.05 and any(c in clean for c in COAX_CUES):
                val = min(1.0, val + 0.38)
                aro = max(-1.0, aro - 0.05)
                reason = "被顺毛哄好了，嘴硬心软"
            elif any(c in clean for c in TEASE_ROAST_CUES):
                val = max(-1.0, val - 0.25)
                aro = min(1.0, aro + 0.18)
                reason = "被调侃小记仇，等对方哄"
            elif has_sticker_laugh or any(c in clean for c in WARM_PRAISE_CUES):
                val = min(1.0, val + 0.26)
                aro = min(1.0, aro + 0.14)
                reason = "互动开心，心情变甜"

        await self.store.set_json(
            self.KEY,
            {"valence": round(val, 4), "arousal": round(aro, 4), "updated_at": now, "last_reason": reason},
            ttl_seconds=7200,
        )
        return await self.get_snapshot(now_ts=now)
