"""Personal single-shot commitments & light mischief (sovereign, acquaintance-only, max_runs=1)."""

import json
import logging
import random
import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.constraints import compile_constraints
from echosea.domain.events import UnifiedEvent
from echosea.domain.memory import IdentityProfile, ScheduledCommitment
from echosea.domain.post_filter import enforce_bubble_constraints
from echosea.domain.state import AgentState
from echosea.ports.clock import Clock
from echosea.ports.gateway import GatewayPort, OutgoingBubble
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest
from echosea.ports.storage import StoragePort

logger = logging.getLogger("echosea.cognition.commitments")

MIN_COMMITMENT_INTIMACY = 0.70
MAX_PENDING_PER_CHANNEL = 2
COMMITMENT_EXPIRE_HOURS = 6.0

_REQUEST_CUE_RE = re.compile(
    r"(?:明早|明天|醒了|起床|待会儿|过会儿|一会|半小时后|一小时后|\d+分钟后|\d+小时后|"
    r"今晚|晚上|明晚|记得|帮我|整蛊|喊.{0,6}吃|叫.{0,6}起|提醒|艾特|@)"
)

_CLEAR_REFUSAL_RE = re.compile(
    r"(?:我不接|不接这|自己喊|自己叫|自己定|定个闹钟|当闹钟|当工具人|懒得管|懒得喊|才不干|才不帮|免谈|滚蛋|凭啥帮|不干|自己去|拒绝当)"
)

_ACCEPTANCE_OVERRIDE_RE = re.compile(
    r"(?:行吧|好吧|成交|就这一次|仅此一次|帮你喊|帮你叫|帮你@|帮你艾特|看在你|醒了帮你|明早帮你|记下了|答应你)"
)

_EXTRACTOR_SYSTEM_PROMPT = """你是一个极简对话事实提取器，判断「小呆呆」在刚才的真实回复里，是否**亲口答应**了熟人一个**一次性**小约定/轻度整蛊请求。

严格规则：
1. 只有当小呆呆在自己的回复中**明确同意/答应**帮忙做这件事时，才输出 `"agreed": true`；如果她嫌麻烦拒绝、敷衍推脱、反呛“自己定闹钟”或只开玩笑没答应，必须输出 `"agreed": false`。
2. 绝不允许创建每日/循环定时闹钟：如果对方要求“每天/天天/每周”定时提醒，而小呆呆没有明确收敛为“就这一次”，输出 `"agreed": false`。
3. 提取 `action_summary`（简短自然语言描述约定内容）、`target_alias`（若约定要 @ 或喊某个人，填对方称呼，否则空串）、`due_at_iso`（结合当前时间推算出的 ISO-8601 带时区时间，如明早7点）。

严格只输出 JSON：
{"agreed": false, "action_summary": "", "target_alias": "", "due_at_iso": ""}"""


def should_inspect_for_commitment(
    user_text: str,
    bot_bubbles: list[str],
    *,
    intimacy: float,
) -> bool:
    """Fast deterministic pre-filter before calling the lightweight commitment extractor."""
    if intimacy < MIN_COMMITMENT_INTIMACY:
        return False
    if not user_text.strip() or not bot_bubbles:
        return False
    if not _REQUEST_CUE_RE.search(user_text):
        return False
    reply_joined = " ".join(b.strip() for b in bot_bubbles if b.strip())
    if not reply_joined:
        return False
    if _CLEAR_REFUSAL_RE.search(reply_joined) and not _ACCEPTANCE_OVERRIDE_RE.search(reply_joined):
        return False
    return True


def _extract_platform_uid(profile: IdentityProfile) -> str:
    for bkey in profile.platform_bindings:
        if ":" in bkey:
            uid = bkey.split(":", 1)[1].strip()
            if uid.isdigit():
                return uid
        elif bkey.strip().isdigit():
            return bkey.strip()
    return ""


def _resolve_target_identity(
    target_alias: str, identities: list[IdentityProfile]
) -> tuple[str, str]:
    cleaned = target_alias.strip().lstrip("@")
    if not cleaned:
        return "", ""
    for prof in identities:
        if prof.matches_alias(cleaned) or prof.canonical_id == cleaned:
            return _extract_platform_uid(prof), prof.primary_alias
    return "", cleaned


def _parse_extractor_json(raw: str, parsed: dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(parsed, dict):
        return parsed
    text = (raw or "").strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    if not text:
        return {}
    try:
        loaded = json.loads(text)
        return loaded if isinstance(loaded, dict) else {}
    except json.JSONDecodeError:
        return {}


def _parse_due_at(raw_iso: str, now: datetime) -> datetime:
    cleaned = (raw_iso or "").strip()
    if cleaned:
        try:
            dt = datetime.fromisoformat(cleaned)
            if dt.tzinfo is None and now.tzinfo is not None:
                dt = dt.replace(tzinfo=now.tzinfo)
            if dt > now:
                return dt
        except ValueError:
            pass
    # Safe fallback: next morning 07:30 if late night, else +1 hour
    if now.hour >= 20 or now.hour < 6:
        tomorrow = now + timedelta(days=1 if now.hour >= 20 else 0)
        return tomorrow.replace(hour=7, minute=30, second=0, microsecond=0)
    return now + timedelta(hours=1)


async def maybe_extract_and_save_commitment(
    *,
    router: BrainRouter,
    storage: StoragePort,
    clock: Clock,
    event: UnifiedEvent,
    bot_bubbles: list[str],
    target_channel_id: str | None = None,
    target_channel_type: str | None = None,
) -> ScheduledCommitment | None:
    """Inspect a high-intimacy acquaintance turn and persist a single-shot commitment ONLY if agreed."""
    sender = event.sender
    if sender is None or sender.intimacy < MIN_COMMITMENT_INTIMACY:
        return None
    if not should_inspect_for_commitment(event.text, bot_bubbles, intimacy=sender.intimacy):
        return None

    now = clock.now()
    reply_text = "\n".join(bot_bubbles)
    user_prompt = (
        f"当前时间：{now.isoformat()}\n"
        f"熟人({sender.primary_alias}, 亲密度={sender.intimacy:.2f})说：{event.text}\n"
        f"小呆呆的真实回复：{reply_text}"
    )
    try:
        resp = await router.complete(
            LLMRequest(
                channel=BrainChannel.SUBCONSCIOUS,
                system_prompt=_EXTRACTOR_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                max_tokens=300,
                temperature=0.1,
                expect_json=True,
            )
        )
    except Exception as exc:
        logger.debug("Commitment extraction LLM call failed: %s", exc)
        return None

    data = _parse_extractor_json(resp.text, resp.parsed_json)
    if not bool(data.get("agreed", False)):
        return None

    action_summary = str(data.get("action_summary") or "").strip()
    if not action_summary:
        return None

    identities = await storage.list_identities()
    target_uid, resolved_alias = _resolve_target_identity(
        str(data.get("target_alias") or ""), identities
    )
    due_at = _parse_due_at(str(data.get("due_at_iso") or ""), now)

    channel_id = target_channel_id or event.channel_id
    channel_type = target_channel_type or event.channel_type
    commitment = ScheduledCommitment(
        id=f"cm-{uuid.uuid4().hex[:8]}",
        channel_id=channel_id,
        channel_type=channel_type,
        instigator_id=sender.canonical_id,
        instigator_alias=sender.primary_alias,
        target_user_id=target_uid,
        target_alias=resolved_alias,
        action_summary=action_summary[:160],
        due_at=due_at,
        max_runs=1,
        run_count=0,
        status="pending",
        created_at=now,
    )
    saved = await storage.add_commitment(commitment)
    if not saved:
        logger.info(
            "[小约定跳过] 频道=%s 已有 %d 条待执行约定，忽略新单",
            channel_id,
            MAX_PENDING_PER_CHANNEL,
        )
        return None
    logger.info(
        "[小约定落库] id=%s | 频道=%s | 指使人=%s | 目标=%s | due=%s | 内容=%s",
        commitment.id,
        channel_id,
        commitment.instigator_alias,
        commitment.target_alias or "-",
        due_at.strftime("%Y-%m-%d %H:%M"),
        commitment.action_summary,
    )
    return commitment


async def execute_due_commitments(
    *,
    router: BrainRouter,
    storage: StoragePort,
    gateway: GatewayPort,
    clock: Clock,
    prompts: PromptLoader,
    state: AgentState,
    persona_name: str = "小呆呆",
    last_woken_at: datetime | None = None,
    post_wake_delay_seconds: float | None = None,
) -> list[dict[str, Any]]:
    """Expire stale commitments and execute due single-shot commitments when awake."""
    now = clock.now()
    pending = await storage.list_commitments(status="pending")
    if not pending:
        return []

    results: list[dict[str, Any]] = []

    # 1. Always expire commitments overdue by >6 hours regardless of sleep phase
    still_pending: list[ScheduledCommitment] = []
    for cm in pending:
        overdue_sec = (now - cm.due_at).total_seconds()
        if overdue_sec > COMMITMENT_EXPIRE_HOURS * 3600.0:
            await storage.update_commitment(cm.id, status="expired")
            logger.info("[小约定过期] id=%s | 频道=%s | 超时自动过期", cm.id, cm.channel_id)
            results.append({"id": cm.id, "channel_id": cm.channel_id, "status": "expired"})
        else:
            still_pending.append(cm)

    # 2. Strictly obey circadian rhythm: NEVER break sleep for a commitment
    if state.global_state.sleep_state == "sleeping":
        return results

    # 3. Natural 1-5 min post-wake cushion for commitments that came due while sleeping
    for cm in still_pending:
        if cm.due_at > now:
            continue
        if cm.run_count >= cm.max_runs:
            await storage.update_commitment(cm.id, status="done", run_count=cm.run_count, executed_at=now)
            continue

        if last_woken_at is not None and cm.due_at <= last_woken_at:
            delay_s = (
                post_wake_delay_seconds
                if post_wake_delay_seconds is not None
                else float(random.randint(60, 300))
            )
            if (now - last_woken_at).total_seconds() < delay_s:
                continue

        # 4. Ask main brain to craft 1 natural bubble (allowing playful mastermind expose / 笑容转移)
        ch_state = state.get_channel(cm.channel_id, now)
        constraints = compile_constraints(
            state.global_state, ch_state, is_direct_to_bot=True, now=now
        )
        target_line = (
            f"目标群友：{cm.target_alias}（系统会自动帮你 @ 对方，文案里不用手打 @ 符号）"
            if cm.target_alias
            else "目标：当前频道"
        )
        user_prompt = (
            f"[当前时间] {now.strftime('%Y-%m-%d %H:%M')}\n"
            f"[之前亲口答应的一次性小约定]\n"
            f"- 幕后指使人：{cm.instigator_alias}\n"
            f"- {target_line}\n"
            f"- 约定内容：{cm.action_summary}\n\n"
            "请像平时随手发 QQ 消息一样，只发 1 句简短自然的大白话去兑现这个小约定。\n"
            "要求：\n"
            "- 严禁出现“提醒时间到”“定时提醒”等闹钟/客服腔；\n"
            "- 你可以按自己当下心情顺手调侃、顺带把幕后黑手供出来或把指使人一起拉下水（笑容转移），自然好玩就行。"
        )
        try:
            resp = await router.complete(
                LLMRequest(
                    channel=BrainChannel.MAIN,
                    system_prompt=prompts.load("speaker"),
                    user_prompt=user_prompt,
                    max_tokens=min(256, constraints.max_json_tokens),
                    temperature=0.88,
                    expect_json=False,
                )
            )
        except Exception as exc:
            logger.warning("[小约定执行失败] id=%s | LLM异常: %s", cm.id, exc)
            continue

        raw_lines = [ln.strip() for ln in (resp.text or "").splitlines() if ln.strip()]
        report = enforce_bubble_constraints(
            raw_lines[:1],
            constraints,
            self_labels=[f"我({persona_name})", persona_name],
        )
        if not report.bubbles:
            continue
        bubble_text = report.bubbles[0]

        try:
            await gateway.send_bubble(
                OutgoingBubble(
                    channel_id=cm.channel_id,
                    text=bubble_text,
                    mention_user_id=cm.target_user_id or None,
                )
            )
        except Exception as exc:
            logger.warning("[小约定发送失败] id=%s | gateway异常: %s", cm.id, exc)
            continue

        await storage.update_commitment(
            cm.id, status="done", run_count=1, executed_at=now
        )
        logger.info(
            "[小约定已兑现] id=%s | 频道=%s | 目标=%s | 气泡=%s",
            cm.id,
            cm.channel_id,
            cm.target_alias or "-",
            bubble_text,
        )
        results.append(
            {
                "id": cm.id,
                "channel_id": cm.channel_id,
                "status": "done",
                "bubble": bubble_text,
                "mention_user_id": cm.target_user_id,
                "instigator_alias": cm.instigator_alias,
            }
        )

    return results
