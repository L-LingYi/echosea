"""Semantic-driven personal commitments (once & daily, circadian-safe, idempotent, cancellable)."""

import json
import logging
import random
import uuid
from datetime import datetime, timedelta
from typing import Any

from echosea.cognition.context_formatter import format_time_anchor, is_bot_self_event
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
MIN_FUTURE_LEAD_SECONDS = 300.0  # Must be at least 5 minutes in the future
DAILY_MAX_IGNORED_STREAK = 3

CAPABILITY_BOUNDARY_TEXT = (
    "小呆呆真实拥有的能力：发文字消息、群内真 @ 熟人、发语音、戳一戳、发表情包、联网查消息。\n"
    "小呆呆不具备的能力：生图/画画、发文件、踢人/禁言/改群名/改群头衔等群管权限、操作外部软件或现实世界跑腿。"
)

_EXTRACTOR_SYSTEM_PROMPT = f"""你是一个语义级个人小约定判定器，负责结合【近几轮前情】和【小呆呆本轮真实回复】，判断小呆呆是否刚刚亲口答应了一个**未来时间点**执行、且在能力范围内的小约定。

{CAPABILITY_BOUNDARY_TEXT}

严格判定规则：
1. `is_future_commitment`：只有明确约定在**未来某个时间点**（至少晚于当前时间 5 分钟，如“半小时后”“明早7点”“每天早上8点”“周六晚上”）才去做的事，才为 `true`。如果是**当场即时互动**（如“你@我试试”“现在喊一声”“马上夸我一句”）或小呆呆刚才已经当场做完了，必须填 `false`。
2. `agreed`：只有当小呆呆在【本轮真实回复】里**明确答应/同意**做这件事时才为 `true`；如果她拒绝、嫌麻烦推脱、反呛、开玩笑敷衍或没明确答应，必须填 `false`。
3. `in_capability`：只有约定动作完全属于小呆呆真实能力范围内才为 `true`；若涉及生图、发文件、踢人/改群名等群管权限或现实跑腿，必须填 `false`。
4. `recurrence`：一次性约定填 `"once"`；明确约定每天重复（如“每天早上7点喊他”）且小呆呆明确答应了才填 `"daily"`。
5. `due_at_iso`：严格根据给定的【当前时间锚点（含星期与时区）】与近几轮上下文推算出的首次执行 ISO-8601 带时区时间（例如 `2026-12-17T07:00:00+08:00`）。**如果上下文完全没有明确或可合理推算的未来时间，必须留空串 `""`，严禁瞎编“1小时后”**。
6. `target_alias`：若约定需要 `@` 或喊某位群友，填对方称呼（不带 `@`），否则留空串。

严格只输出 JSON：
{{"agreed": false, "in_capability": true, "is_future_commitment": false, "recurrence": "once", "action_summary": "", "target_alias": "", "due_at_iso": ""}}"""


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


def parse_strict_future_due_at(raw_iso: str, now: datetime) -> datetime | None:
    """Parse ISO-8601 timestamp strictly; reject missing/invalid or <5min future times (NO +1h fallback)."""
    cleaned = (raw_iso or "").strip()
    if not cleaned:
        return None
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None and now.tzinfo is not None:
        dt = dt.replace(tzinfo=now.tzinfo)
    if (dt - now).total_seconds() < MIN_FUTURE_LEAD_SECONDS:
        return None
    return dt


def _next_daily_due(base_due: datetime, now: datetime) -> datetime:
    """Advance a daily commitment's due_at to the next future day at the same local HH:MM."""
    candidate = now.replace(
        hour=base_due.hour,
        minute=base_due.minute,
        second=base_due.second,
        microsecond=0,
    )
    if candidate <= now:
        candidate = candidate + timedelta(days=1)
    return candidate


def _format_recent_turns(
    recent_history: list[UnifiedEvent] | None, *, persona_name: str
) -> str:
    if not recent_history:
        return "（无较早对话）"
    lines: list[str] = []
    for ev in recent_history[-6:]:
        if is_bot_self_event(ev):
            who = f"我({persona_name})"
        elif ev.sender is not None:
            who = ev.sender.primary_alias
        else:
            meta = ev.raw_meta or {}
            who = str(meta.get("display_name") or meta.get("platform_user_id") or "群友")
        lines.append(f"- [{ev.timestamp.strftime('%H:%M')}] {who}: {ev.text}")
    return "\n".join(lines)


async def maybe_extract_and_save_commitment(
    *,
    router: BrainRouter,
    storage: StoragePort,
    clock: Clock,
    event: UnifiedEvent,
    bot_bubbles: list[str],
    commitment_candidate: bool = False,
    recent_history: list[UnifiedEvent] | None = None,
    persona_name: str = "小呆呆",
    target_channel_id: str | None = None,
    target_channel_type: str | None = None,
) -> ScheduledCommitment | None:
    """Pure semantic commitment extraction via BrainChannel.SUBCONSCIOUS (zero regex guesses)."""
    sender = event.sender
    if sender is None or sender.intimacy < MIN_COMMITMENT_INTIMACY:
        return None
    if not commitment_candidate:
        return None
    if not bot_bubbles:
        return None

    now = clock.now()
    reply_text = "\n".join(b.strip() for b in bot_bubbles if b.strip())
    if not reply_text:
        return None

    history_block = _format_recent_turns(recent_history, persona_name=persona_name)
    user_prompt = (
        f"[当前时间锚点]\n{format_time_anchor(now)}\n\n"
        f"[当前频道近几轮前情]\n{history_block}\n\n"
        f"[本轮双方发言]\n"
        f"- 熟人({sender.primary_alias}, 亲密度={sender.intimacy:.2f})说：{event.text}\n"
        f"- 小呆呆的真实回复：{reply_text}"
    )
    try:
        resp = await router.complete(
            LLMRequest(
                channel=BrainChannel.SUBCONSCIOUS,
                system_prompt=_EXTRACTOR_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                max_tokens=360,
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
    if not bool(data.get("in_capability", True)):
        logger.info("[小约定忽略] 超出真实能力边界，不落库")
        return None
    if not bool(data.get("is_future_commitment", False)):
        return None

    action_summary = str(data.get("action_summary") or "").strip()
    if not action_summary:
        return None

    due_at = parse_strict_future_due_at(str(data.get("due_at_iso") or ""), now)
    if due_at is None:
        logger.info("[小约定忽略] 无明确有效未来时间，拒绝兜底落库 | raw_due=%r", data.get("due_at_iso"))
        return None

    recurrence_raw = str(data.get("recurrence") or "once").strip().lower()
    recurrence: str = "daily" if recurrence_raw == "daily" else "once"

    identities = await storage.list_identities()
    target_uid, resolved_alias = _resolve_target_identity(
        str(data.get("target_alias") or ""), identities
    )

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
        recurrence="daily" if recurrence == "daily" else "once",
        max_runs=0 if recurrence == "daily" else 1,
        run_count=0,
        ignored_streak=0,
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
        "[小约定落库] id=%s | 频道=%s | 类型=%s | 指使人=%s | 目标=%s | due=%s | 内容=%s",
        commitment.id,
        channel_id,
        commitment.recurrence,
        commitment.instigator_alias,
        commitment.target_alias or "-",
        due_at.strftime("%Y-%m-%d %H:%M"),
        commitment.action_summary,
    )
    return commitment


async def cancel_commitments_by_ids(
    storage: StoragePort, channel_id: str, commitment_ids: list[str]
) -> list[str]:
    """Cancel matching pending commitments in channel_id when target/instigator calls stop."""
    if not commitment_ids:
        return []
    wanted = {str(cid).strip() for cid in commitment_ids if str(cid).strip()}
    if not wanted:
        return []
    pending = await storage.list_commitments(channel_id=channel_id, status="pending")
    cancelled: list[str] = []
    for cm in pending:
        if cm.id in wanted:
            updated = await storage.update_commitment(cm.id, status="cancelled")
            if updated is not None:
                cancelled.append(cm.id)
                logger.info(
                    "[小约定取消] id=%s | 频道=%s | 当事人叫停即止",
                    cm.id,
                    channel_id,
                )
    return cancelled


async def reset_ignored_streak_on_interaction(
    storage: StoragePort,
    channel_id: str,
    *,
    sender_canonical_id: str = "",
    sender_uid: str = "",
) -> int:
    """Reset ignored_streak=0 on active daily commitments when target or instigator interacts."""
    pending = await storage.list_commitments(channel_id=channel_id, status="pending")
    reset_count = 0
    for cm in pending:
        if cm.recurrence != "daily" or cm.ignored_streak <= 0:
            continue
        matched_instigator = bool(sender_canonical_id and cm.instigator_id == sender_canonical_id)
        matched_target = bool(sender_uid and cm.target_user_id == sender_uid)
        if matched_instigator or matched_target:
            await storage.update_commitment(cm.id, status="pending", ignored_streak=0)
            reset_count += 1
    return reset_count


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
    is_channel_muted: Any | None = None,
) -> list[dict[str, Any]]:
    """Expire stale commitments and idempotently execute due commitments when awake."""
    now = clock.now()
    pending = await storage.list_commitments(status="pending")
    if not pending:
        return []

    results: list[dict[str, Any]] = []

    # 1. Handle overdue (>6h) commitments regardless of sleep state
    still_pending: list[ScheduledCommitment] = []
    for cm in pending:
        overdue_sec = (now - cm.due_at).total_seconds()
        if overdue_sec > COMMITMENT_EXPIRE_HOURS * 3600.0:
            if cm.recurrence == "daily":
                next_due = _next_daily_due(cm.due_at, now)
                await storage.update_commitment(cm.id, status="pending", due_at=next_due)
                logger.info(
                    "[周期小约定顺延] id=%s | 频道=%s | 错过窗口顺延至 %s",
                    cm.id,
                    cm.channel_id,
                    next_due.strftime("%Y-%m-%d %H:%M"),
                )
            else:
                await storage.update_commitment(cm.id, status="expired")
                logger.info("[小约定过期] id=%s | 频道=%s | 超时自动过期", cm.id, cm.channel_id)
                results.append({"id": cm.id, "channel_id": cm.channel_id, "status": "expired"})
        else:
            still_pending.append(cm)

    # 2. Strictly obey circadian rhythm: NEVER break sleep for a commitment
    if state.global_state.sleep_state == "sleeping":
        return results

    # 3. Execute due commitments (with 1-5m natural post-wake cushion)
    for cm in still_pending:
        if cm.due_at > now:
            continue
        if is_channel_muted is not None and is_channel_muted(cm.channel_id, now):
            logger.info(
                "[小约定禁言顺延] id=%s | 频道=%s | 当前处于禁言期，暂跳过发送",
                cm.id,
                cm.channel_id,
            )
            continue

        # Anthropomorphic fade-out for ignored daily commitments
        if cm.recurrence == "daily" and cm.ignored_streak >= DAILY_MAX_IGNORED_STREAK:
            await storage.update_commitment(cm.id, status="expired")
            logger.info(
                "[周期小约定退场] id=%s | 频道=%s | 连续 %d 次无人回应，自然退场",
                cm.id,
                cm.channel_id,
                cm.ignored_streak,
            )
            results.append({"id": cm.id, "channel_id": cm.channel_id, "status": "expired"})
            continue

        if cm.recurrence == "once" and cm.max_runs > 0 and cm.run_count >= cm.max_runs:
            await storage.update_commitment(
                cm.id, status="done", run_count=cm.run_count, executed_at=now
            )
            continue

        if last_woken_at is not None and cm.due_at <= last_woken_at:
            delay_s = (
                post_wake_delay_seconds
                if post_wake_delay_seconds is not None
                else float(random.randint(60, 300))
            )
            if (now - last_woken_at).total_seconds() < delay_s:
                continue

        # 4. Ask main brain to craft 1 natural bubble
        ch_state = state.get_channel(cm.channel_id, now)
        constraints = compile_constraints(
            state.global_state, ch_state, is_direct_to_bot=True, now=now
        )
        target_line = (
            f"目标群友：{cm.target_alias}（系统会自动帮你 @ 对方，文案里不用手打 @ 符号）"
            if cm.target_alias
            else "目标：当前频道"
        )
        freq_hint = "每日小约定" if cm.recurrence == "daily" else "一次性小约定"
        user_prompt = (
            f"[当前时间锚点] {format_time_anchor(now)}\n"
            f"[之前亲口答应的{freq_hint}]\n"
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

        # 5. Idempotent pre-commit BEFORE outbound send (prevents double-send on container restart)
        next_run_count = cm.run_count + 1
        next_due: datetime | None = None
        if cm.recurrence == "daily":
            next_due = _next_daily_due(cm.due_at, now)
            await storage.update_commitment(
                cm.id,
                status="pending",
                run_count=next_run_count,
                executed_at=now,
                due_at=next_due,
                ignored_streak=cm.ignored_streak + 1,
            )
            result_status = "rescheduled"
        else:
            await storage.update_commitment(
                cm.id,
                status="done",
                run_count=next_run_count,
                executed_at=now,
            )
            result_status = "done"

        try:
            await gateway.send_bubble(
                OutgoingBubble(
                    channel_id=cm.channel_id,
                    text=bubble_text,
                    mention_user_id=cm.target_user_id or None,
                )
            )
        except Exception as exc:
            logger.warning("[小约定发送失败] id=%s | gateway异常(状态已幂等推进): %s", cm.id, exc)
            continue

        logger.info(
            "[小约定已兑现] id=%s | 频道=%s | 类型=%s | 目标=%s | 气泡=%s",
            cm.id,
            cm.channel_id,
            cm.recurrence,
            cm.target_alias or "-",
            bubble_text,
        )
        results.append(
            {
                "id": cm.id,
                "channel_id": cm.channel_id,
                "status": result_status,
                "bubble": bubble_text,
                "mention_user_id": cm.target_user_id,
                "instigator_alias": cm.instigator_alias,
                "next_due_at": next_due.isoformat() if next_due else None,
            }
        )

    return results
