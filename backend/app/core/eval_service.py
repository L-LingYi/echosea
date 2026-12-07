"""Offline Dialogue Quality Evaluation Harness & LLM Pairwise Judge."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.core.gatekeeper import GatekeeperService
from app.core.prompt_builder import find_banned_phrase_hit
from app.models.schemas import MessageEnvelope

_THIRD_PERSON_DRIFT_RE = re.compile(r"(?:她应该|她会|人家觉得|她其实)")
_MARKDOWN_NOISE_RE = re.compile(r"(\*\*|###|```|^\s*1\.\s)", re.MULTILINE)
_EXCLAMATION_SPAM_RE = re.compile(r"[!！]{3,}")


class DialogueEvalService:
    """Offline evaluation suite for reply quality, gatekeeper precision/recall, and pairwise A/B judging."""

    @staticmethod
    def evaluate_reply_quality(
        reply: str,
        *,
        banned_phrases: list[str] | None = None,
        scene: str = "group",
        expect_first_person: bool = True,
    ) -> dict[str, Any]:
        clean = (reply or "").strip()
        max_len = 120 if scene == "group" else 240
        checks: list[tuple[str, bool]] = [
            ("no_banned_phrases", find_banned_phrase_hit(clean, banned_phrases) is None),
            ("no_markdown_noise", _MARKDOWN_NOISE_RE.search(clean) is None),
            ("natural_length", 2 <= len(clean) <= max_len),
            ("no_exclamation_spam", _EXCLAMATION_SPAM_RE.search(clean) is None),
        ]
        if expect_first_person:
            checks.append(("no_third_person_drift", _THIRD_PERSON_DRIFT_RE.search(clean) is None))

        failures = [name for name, ok in checks if not ok]
        passed_cnt = len(checks) - len(failures)
        return {
            "score": round(passed_cnt / len(checks), 4),
            "passed": len(failures) == 0,
            "failures": failures,
        }

    @staticmethod
    def load_dataset(path: str | Path) -> list[dict[str, Any]]:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []

    @staticmethod
    async def evaluate_gatekeeper_dataset(
        gatekeeper: GatekeeperService,
        cases: list[dict[str, Any]],
        *,
        bot_name: str = "小呆呆",
        aliases: list[str] | None = None,
    ) -> dict[str, Any]:
        alias_list = list(aliases if aliases is not None else ["呆呆", "小呆"])
        tp = fp = tn = fn = 0
        misclassified: list[dict[str, Any]] = []

        for idx, case in enumerate(cases):
            scene = str(case.get("scene") or "group")
            env = MessageEnvelope(
                message_id=str(case.get("id") or f"eval_{idx}"),
                scene=scene,  # type: ignore[arg-type]
                group_id=(int(case.get("group_id") or (4861000 + idx)) if scene == "group" else None),
                sender_qq=int(case.get("sender_qq") or (20000 + idx)),
                sender_nickname=str(case.get("sender_nickname") or "群友"),
                raw_text=str(case.get("raw_text") or ""),
                mentioned_qqs=[int(x) for x in (case.get("mentioned_qqs") or [])],
                reply_to_msg_id=case.get("reply_to_msg_id"),
                self_qq=int(case.get("self_qq") or 2164459727),
            )
            decision = await gatekeeper.evaluate(
                env,
                bot_name=bot_name,
                aliases=alias_list,
                replied_to_bot=bool(case.get("replied_to_bot", False)),
            )
            predicted = decision.action != "silent" and decision.action != "blocked_recall"
            expected = bool(case.get("expected_reply", False))

            if predicted and expected:
                tp += 1
            elif predicted and not expected:
                fp += 1
                misclassified.append({"id": env.message_id, "category": case.get("category"), "expected": expected, "action": decision.action, "reason": decision.reason})
            elif not predicted and not expected:
                tn += 1
            else:
                fn += 1
                misclassified.append({"id": env.message_id, "category": case.get("category"), "expected": expected, "action": decision.action, "reason": decision.reason})

        total = max(1, tp + fp + tn + fn)
        precision = tp / (tp + fp) if (tp + fp) > 0 else (1.0 if fn == 0 else 0.0)
        recall = tp / (tp + fn) if (tp + fn) > 0 else (1.0 if fp == 0 else 0.0)
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        accuracy = (tp + tn) / total
        return {
            "total": len(cases),
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "accuracy": round(accuracy, 4),
            "misclassified": misclassified,
        }

    @staticmethod
    async def judge_pairwise_with_llm(
        model_hub: Any,
        session: Any,
        *,
        context: str,
        reply_a: str,
        reply_b: str,
    ) -> dict[str, Any]:
        if model_hub is None or not hasattr(model_hub, "chat_complete"):
            return {"winner": "tie", "reason": "fallback"}
        prompt = (
            "你是群聊拟人对话评测裁判。请比较以下两条回复哪条更像真实熟人群友（自然口语、不端着、不油腻、不跑偏）。\n"
            '只输出纯 JSON：{"winner":"A|B|tie","reason":"≤30字理由"}\n'
            f"上下文：{context[:400]}\n"
            f"回复 A：{reply_a[:200]}\n"
            f"回复 B：{reply_b[:200]}"
        )
        try:
            res = await model_hub.chat_complete(
                session,
                slot="reflection",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=160,
                source="eval_judge",
                disable_thinking=True,
            )
            raw = (getattr(res, "content", "") or "").strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", raw)
                raw = re.sub(r"\s*```$", "", raw).strip()
            start = raw.find("{")
            end = raw.rfind("}")
            if start != -1 and end > start:
                parsed = json.loads(raw[start : end + 1])
                winner = str(parsed.get("winner") or "").strip()
                if winner in ("A", "B", "tie"):
                    return {"winner": winner, "reason": str(parsed.get("reason") or "")[:80]}
        except Exception:
            pass
        return {"winner": "tie", "reason": "fallback"}
