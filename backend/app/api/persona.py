"""Persona Versioning, 3-Layer Config Inheritance, and Group Chat Replay Sandbox API."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin, get_db, get_runtime
from app.core.access_control import get_access_control, save_access_control, update_action_blacklist
from app.core.gatekeeper import GatekeeperService
from app.core.prompt_builder import build_prompt_messages, detect_recent_bot_cliche_streak
from app.core.redis_store import StateStore
from app.core.social_action_service import get_social_autonomy_config, save_social_autonomy_config
from app.models.db import (
    ActionAuditLog,
    ChatMessage,
    EvolutionSuggestion,
    ExpressionExample,
    PendingAdminApproval,
    PersonaVersion,
    SystemConfig,
)
from app.models.schemas import (
    AccessControlUpdateRequest,
    ApprovalResolveRequest,
    ConfigUpsert,
    MessageEnvelope,
    PersonaCreate,
    PersonaVersionPatch,
    SandboxReplayRequest,
    SuggestionReviewRequest,
)

router = APIRouter(prefix="/api/persona", tags=["persona_and_config"])


@router.get("/versions")
async def list_personas(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    await runtime.pipeline.get_active_persona(session)
    stmt = select(PersonaVersion).order_by(PersonaVersion.id.desc())
    rows = list((await session.execute(stmt)).scalars().all())
    return [
        {
            "id": r.id,
            "version_tag": r.version_tag,
            "bot_name": r.bot_name,
            "aliases": r.aliases,
            "system_prompt": r.system_prompt,
            "few_shot_examples": r.few_shot_examples,
            "banned_phrases": r.banned_phrases,
            "is_active": r.is_active,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/versions")
async def create_persona(
    payload: PersonaCreate,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    if payload.activate:
        await session.execute(update(PersonaVersion).values(is_active=False))
    persona = PersonaVersion(
        version_tag=payload.version_tag,
        bot_name=payload.bot_name,
        aliases=payload.aliases,
        system_prompt=payload.system_prompt,
        few_shot_examples=payload.few_shot_examples,
        banned_phrases=payload.banned_phrases,
        is_active=payload.activate,
    )
    session.add(persona)
    await session.flush()
    return {"ok": True, "id": persona.id, "version_tag": persona.version_tag}


@router.post("/versions/{persona_id}/activate")
async def activate_persona(
    persona_id: int,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    target = await session.get(PersonaVersion, persona_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Persona version not found")
    await session.execute(update(PersonaVersion).values(is_active=False))
    target.is_active = True
    return {"ok": True, "active_version": target.version_tag}


@router.patch("/versions/{persona_id}")
async def update_persona_draft(
    persona_id: int,
    payload: PersonaVersionPatch,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    """Edit an inactive persona draft version (active versions are immutable; create a new draft instead)."""
    target = await session.get(PersonaVersion, persona_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Persona version not found")
    if target.is_active:
        raise HTTPException(status_code=409, detail="不能直接修改生效中的人设版本，请新建草稿或先切换其他版本")

    updates = payload.model_dump(exclude_unset=True)
    if "version_tag" in updates and updates["version_tag"]:
        new_tag = str(updates["version_tag"]).strip()
        if new_tag != target.version_tag:
            dup = (
                await session.execute(select(PersonaVersion).where(PersonaVersion.version_tag == new_tag))
            ).scalar_one_or_none()
            if dup is not None:
                raise HTTPException(status_code=409, detail=f"版本标识 {new_tag} 已存在")
            target.version_tag = new_tag
    if "bot_name" in updates and updates["bot_name"] is not None:
        target.bot_name = str(updates["bot_name"]).strip() or target.bot_name
    if "aliases" in updates and updates["aliases"] is not None:
        target.aliases = [str(a).strip() for a in updates["aliases"] if str(a).strip()]
    if "system_prompt" in updates and updates["system_prompt"] is not None:
        target.system_prompt = str(updates["system_prompt"])
    if "few_shot_examples" in updates and updates["few_shot_examples"] is not None:
        target.few_shot_examples = updates["few_shot_examples"]
    if "banned_phrases" in updates and updates["banned_phrases"] is not None:
        target.banned_phrases = [str(p).strip() for p in updates["banned_phrases"] if str(p).strip()]
    await session.flush()
    return {
        "ok": True,
        "id": target.id,
        "version_tag": target.version_tag,
        "bot_name": target.bot_name,
        "aliases": target.aliases,
        "system_prompt": target.system_prompt,
        "few_shot_examples": target.few_shot_examples,
        "banned_phrases": target.banned_phrases,
        "is_active": target.is_active,
        "created_at": target.created_at.isoformat(),
    }


@router.get("/configs")
async def list_configs(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    rows = list((await session.execute(select(SystemConfig).order_by(SystemConfig.scope_type.asc()))).scalars().all())
    return [
        {
            "id": r.id,
            "scope_type": r.scope_type,
            "scope_id": r.scope_id,
            "config_json": r.config_json,
        }
        for r in rows
    ]


@router.put("/configs")
async def upsert_config(
    payload: ConfigUpsert,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(SystemConfig).where(
        SystemConfig.scope_type == payload.scope_type,
        SystemConfig.scope_id == payload.scope_id,
    )
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is None:
        row = SystemConfig(
            scope_type=payload.scope_type,
            scope_id=payload.scope_id,
            config_json=payload.config_json,
        )
        session.add(row)
    else:
        existing.config_json = payload.config_json
    await session.flush()
    return {"ok": True}


@router.delete("/configs/{config_id}")
async def delete_config(
    config_id: int,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    """Delete a group/user override or custom config so it falls back to global/default inheritance."""
    row = await session.get(SystemConfig, config_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Config not found")
    if row.scope_type == "global" and row.scope_id in (
        "backup_target",
        "auto_update",
        "dashboard_latency",
        "access_control",
        "action_blacklist",
        "social_autonomy",
    ):
        raise HTTPException(status_code=400, detail="内部系统保留配置不可在此删除")
    await session.delete(row)
    await session.flush()
    return {"ok": True, "id": config_id}


@router.post("/sandbox/replay")
async def sandbox_replay(
    payload: SandboxReplayRequest,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    """Blind Spot #5: Offline Group Chat Replay Sandbox to tune Gatekeeper thresholds safely."""
    persona = await runtime.pipeline.get_active_persona(session)
    aliases = payload.override_aliases if payload.override_aliases is not None else list(persona.aliases or [])
    threshold = (
        payload.override_soft_entry_threshold
        if payload.override_soft_entry_threshold is not None
        else runtime.gatekeeper.soft_entry_threshold
    )
    sim_store = StateStore(force_memory=True)
    sim_gatekeeper = GatekeeperService(store=sim_store, soft_entry_threshold=threshold)

    results = []
    for idx, msg in enumerate(payload.messages):
        env = MessageEnvelope(
            message_id=f"sim_{idx}",
            scene="group",
            group_id=payload.group_id,
            sender_qq=int(msg.get("sender_qq", 10000 + idx)),
            sender_nickname=str(msg.get("sender_name", f"群友{idx}")),
            raw_text=str(msg.get("text", "")),
            mentioned_qqs=[int(x) for x in msg.get("mentioned_qqs", [])],
            self_qq=int(msg.get("self_qq", runtime.settings.bot_qq or 888888)),
        )
        decision = await sim_gatekeeper.evaluate(
            envelope=env,
            bot_name=persona.bot_name,
            aliases=aliases,
            replied_to_bot=bool(msg.get("replied_to_bot", False)),
        )
        results.append(
            {
                "sender": env.display_name,
                "text": env.raw_text,
                "decision": decision.model_dump(),
            }
        )
    return {"bot_name": persona.bot_name, "aliases": aliases, "threshold": threshold, "results": results}


@router.post("/sandbox/benchmark")
async def sandbox_benchmark(
    payload: dict,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    """Diagnostic Rec #3: Run labeled group-chat benchmark to measure Gatekeeper FP/FN & voice-intent accuracy."""
    from app.core.tts_service import detect_voice_intent

    persona = await runtime.pipeline.get_active_persona(session)
    aliases = payload.get("override_aliases") or list(persona.aliases or [])
    threshold = float(payload.get("override_soft_entry_threshold", runtime.gatekeeper.soft_entry_threshold))
    samples = payload.get("samples") or []

    sim_store = StateStore(force_memory=True)
    sim_gk = GatekeeperService(store=sim_store, soft_entry_threshold=threshold)

    false_positives = 0  # Expected silent, predicted reply (误接)
    false_negatives = 0  # Expected reply, predicted silent (漏接)
    voice_mismatches = 0
    details = []

    for idx, s in enumerate(samples):
        env = MessageEnvelope(
            message_id=f"bench_{idx}",
            scene="group",
            group_id=int(s.get("group_id", 999999)),
            sender_qq=int(s.get("sender_qq", 10000 + idx)),
            sender_nickname=str(s.get("sender_name", f"样本{idx}")),
            raw_text=str(s.get("text", "")),
            mentioned_qqs=[int(x) for x in s.get("mentioned_qqs", [])],
            expanded_reply_text=s.get("expanded_reply_text"),
            self_qq=int(s.get("self_qq", runtime.settings.bot_qq or 888888)),
        )
        decision = await sim_gk.evaluate(
            envelope=env,
            bot_name=persona.bot_name,
            aliases=aliases,
            replied_to_bot=bool(s.get("replied_to_bot", False)),
        )
        predicted_reply = decision.action in ("direct_pass", "soft_entry")
        expected_reply = bool(s.get("expected_reply", False))
        if predicted_reply and not expected_reply:
            false_positives += 1
        elif not predicted_reply and expected_reply:
            false_negatives += 1

        voice_pred = detect_voice_intent(env.raw_text, has_reply_quote=bool(env.expanded_reply_text))
        voice_exp = s.get("expected_voice_intent")
        if voice_exp and voice_pred != voice_exp:
            voice_mismatches += 1

        details.append(
            {
                "text": env.raw_text,
                "expected_reply": expected_reply,
                "predicted_action": decision.action,
                "score": decision.score,
                "voice_intent": voice_pred,
                "ok": (predicted_reply == expected_reply) and (not voice_exp or voice_pred == voice_exp),
            }
        )

    total = len(samples)
    correct = sum(1 for d in details if d["ok"])
    return {
        "total_samples": total,
        "accuracy_pct": round((correct / total) * 100, 2) if total else 100.0,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
        "voice_mismatches": voice_mismatches,
        "details": details,
    }


@router.get("/suggestions")
async def list_evolution_suggestions(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    """List pending Few-Shot candidates, banned phrases, core persona advices, and active 48h correction hints."""
    stmt = select(EvolutionSuggestion).order_by(EvolutionSuggestion.created_at.desc()).limit(limit)
    if status:
        stmt = stmt.where(EvolutionSuggestion.status == status)
    rows = list((await session.execute(stmt)).scalars().all())
    return [
        {
            "id": r.id,
            "suggestion_type": r.suggestion_type,
            "status": r.status,
            "group_id": r.group_id,
            "source_request_id": r.source_request_id,
            "title": r.title,
            "content_json": r.content_json,
            "reason": r.reason,
            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            "created_at": r.created_at.isoformat(),
            "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
        }
        for r in rows
    ]


@router.post("/suggestions/{suggestion_id}/review")
async def review_evolution_suggestion(
    suggestion_id: int,
    payload: SuggestionReviewRequest,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    """Approve or reject a controlled evolution suggestion (never auto-rewrites system_prompt)."""
    sug = await session.get(EvolutionSuggestion, suggestion_id)
    if sug is None:
        raise HTTPException(status_code=404, detail="Suggestion not found")

    now_utc = datetime.now(timezone.utc)
    sug.reviewed_at = now_utc

    if payload.action == "reject":
        sug.status = "expired" if sug.suggestion_type == "correction_hint" else "rejected"
        await session.flush()
        return {"ok": True, "id": sug.id, "status": sug.status}

    persona = await runtime.pipeline.get_active_persona(session)
    content = sug.content_json or {}
    if sug.suggestion_type == "few_shot":
        user_txt = str(content.get("user") or "").strip()
        asst_txt = str(content.get("assistant") or "").strip()
        if user_txt and asst_txt:
            examples = list(persona.few_shot_examples or [])
            if not any(ex.get("user") == user_txt and ex.get("assistant") == asst_txt for ex in examples):
                examples.append({"user": user_txt, "assistant": asst_txt})
                persona.few_shot_examples = examples[-12:]
        sug.status = "approved"
    elif sug.suggestion_type == "banned_phrase":
        phrase = str(content.get("phrase") or "").strip()
        if phrase:
            banned = list(persona.banned_phrases or [])
            if phrase not in banned:
                banned.append(phrase)
                persona.banned_phrases = banned
        sug.status = "approved"
    elif sug.suggestion_type == "persona_advice":
        # Marked approved for admin tracking; core system_prompt is only updated via explicit PersonaVersion creation
        sug.status = "approved"
    else:
        sug.status = "active"

    await session.flush()
    return {"ok": True, "id": sug.id, "status": sug.status, "suggestion_type": sug.suggestion_type}


@router.get("/expressions")
async def list_expression_bank(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    await runtime.expression_service.ensure_seeded(session)
    rows = list((await session.execute(select(ExpressionExample).order_by(ExpressionExample.id.desc()).limit(100))).scalars().all())
    return [
        {
            "id": r.id,
            "situation": r.situation,
            "style_reply": r.style_reply,
            "tone_tag": r.tone_tag,
            "scene": r.scene,
            "source": r.source,
            "is_enabled": r.is_enabled,
        }
        for r in rows
    ]


@router.post("/expressions")
async def add_expression_example(
    body: dict[str, Any],
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    situation = str(body.get("situation") or "").strip()[:240]
    style_reply = str(body.get("style_reply") or "").strip()[:500]
    if not situation or not style_reply:
        raise HTTPException(status_code=400, detail="situation 和 style_reply 均不能为空")
    row = ExpressionExample(
        situation=situation,
        style_reply=style_reply,
        tone_tag=str(body.get("tone_tag") or "micro_tease")[:32],
        scene=str(body.get("scene") or "all")[:16],
        source="manual",
        is_enabled=True,
    )
    session.add(row)
    await session.flush()
    return {"ok": True, "id": row.id}


@router.get("/sandbox/groups")
async def list_sandbox_groups(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    rows = (
        await session.execute(
            select(ChatMessage.group_id, func.count(ChatMessage.id))
            .where(ChatMessage.scene == "group", ChatMessage.group_id.is_not(None), ChatMessage.is_recalled.is_(False))
            .group_by(ChatMessage.group_id)
            .order_by(func.count(ChatMessage.id).desc())
            .limit(20)
        )
    ).all()
    return [{"group_id": int(r[0]), "message_count": int(r[1])} for r in rows if r[0]]


@router.post("/sandbox/ab-replay")
async def sandbox_ab_replay(
    payload: dict[str, Any],
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    """Replay real group-chat slices (or custom messages) under Variant A vs B side-by-side."""
    active = await runtime.pipeline.get_active_persona(session)
    limit = max(3, min(40, int(payload.get("limit", 15))))
    group_id = payload.get("group_id")
    run_llm = bool(payload.get("run_llm", False))

    persona_a = await session.get(PersonaVersion, int(payload["persona_a_id"])) if payload.get("persona_a_id") else active
    persona_b = await session.get(PersonaVersion, int(payload["persona_b_id"])) if payload.get("persona_b_id") else active
    persona_a = persona_a or active
    persona_b = persona_b or active

    if payload.get("prompt_a"):
        persona_a = PersonaVersion(
            version_tag=f"{persona_a.version_tag}_A",
            bot_name=persona_a.bot_name,
            aliases=persona_a.aliases,
            system_prompt=str(payload["prompt_a"]),
            few_shot_examples=persona_a.few_shot_examples,
            banned_phrases=persona_a.banned_phrases,
        )
    if payload.get("prompt_b"):
        persona_b = PersonaVersion(
            version_tag=f"{persona_b.version_tag}_B",
            bot_name=persona_b.bot_name,
            aliases=persona_b.aliases,
            system_prompt=str(payload["prompt_b"]),
            few_shot_examples=persona_b.few_shot_examples,
            banned_phrases=persona_b.banned_phrases,
        )

    thr_a = float(payload.get("threshold_a") if payload.get("threshold_a") is not None else runtime.gatekeeper.soft_entry_threshold)
    thr_b = float(payload.get("threshold_b") if payload.get("threshold_b") is not None else max(0.5, thr_a - 0.08))

    raw_msgs = payload.get("messages")
    slice_msgs: list[dict[str, Any]] = []
    if isinstance(raw_msgs, list) and raw_msgs:
        for idx, m in enumerate(raw_msgs[:limit]):
            slice_msgs.append(
                {
                    "sender_qq": int(m.get("sender_qq", 10000 + idx)),
                    "sender_name": str(m.get("sender_name") or f"群友{idx}"),
                    "text": str(m.get("text") or ""),
                    "mentioned_qqs": [int(x) for x in (m.get("mentioned_qqs") or [])],
                    "replied_to_bot": bool(m.get("replied_to_bot", False)),
                }
            )
        target_gid = int(group_id or 999999)
    else:
        if not group_id:
            top_g = (
                await session.execute(
                    select(ChatMessage.group_id)
                    .where(ChatMessage.scene == "group", ChatMessage.group_id.is_not(None), ChatMessage.is_recalled.is_(False))
                    .order_by(ChatMessage.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            group_id = top_g
        if not group_id:
            return {"group_id": None, "count": 0, "summary": {"diff_count": 0}, "items": []}
        target_gid = int(group_id)
        db_rows = list(
            reversed(
                (
                    await session.execute(
                        select(ChatMessage)
                        .where(
                            ChatMessage.scene == "group",
                            ChatMessage.group_id == target_gid,
                            ChatMessage.is_recalled.is_(False),
                            ChatMessage.gatekeeper_decision != "bot_reply",
                        )
                        .order_by(ChatMessage.id.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
        )
        bot_qq = int(runtime.settings.bot_qq or 888888)
        for m in db_rows:
            slice_msgs.append(
                {
                    "sender_qq": int(m.sender_qq),
                    "sender_name": m.sender_display_name or str(m.sender_qq),
                    "text": m.raw_text or "",
                    "mentioned_qqs": [int(x) for x in (m.mentioned_qqs or [])],
                    "replied_to_bot": bool(m.expanded_reply_text and str(bot_qq) in str(m.expanded_reply_text)),
                }
            )

    gk_a = GatekeeperService(store=StateStore(force_memory=True), soft_entry_threshold=thr_a)
    gk_b = GatekeeperService(store=StateStore(force_memory=True), soft_entry_threshold=thr_b)
    bot_qq_val = int(runtime.settings.bot_qq or 888888)

    items: list[dict[str, Any]] = []
    llm_count = 0
    history_buf: list[dict[str, Any]] = []
    for idx, msg in enumerate(slice_msgs):
        env = MessageEnvelope(
            message_id=f"ab_{idx}",
            scene="group",
            group_id=target_gid,
            sender_qq=int(msg["sender_qq"]),
            sender_nickname=msg["sender_name"],
            raw_text=msg["text"],
            mentioned_qqs=msg["mentioned_qqs"],
            self_qq=bot_qq_val,
        )
        dec_a = await gk_a.evaluate(env, bot_name=persona_a.bot_name, aliases=list(persona_a.aliases or []), replied_to_bot=msg["replied_to_bot"])
        dec_b = await gk_b.evaluate(env, bot_name=persona_b.bot_name, aliases=list(persona_b.aliases or []), replied_to_bot=msg["replied_to_bot"])

        reply_a = None
        reply_b = None
        if run_llm and llm_count < 5 and (dec_a.action != "silent" or dec_b.action != "silent"):
            llm_count += 1
            base_ctx = {
                "l1_working": history_buf[-8:],
                "l1_group_to_dm_bridge": [],
                "l2_ambient_summaries": [],
                "l3_episodes": [],
                "l4_acquaintance": {},
                "l4_group_slang": [],
                "l5_self_state": {"energy_level": 80, "mood": "relaxed", "current_activity": "刷群"},
            }
            for tag_key, per, dec in (("a", persona_a, dec_a), ("b", persona_b, dec_b)):
                if dec.action == "silent":
                    continue
                try:
                    msgs_p = build_prompt_messages(per, base_ctx, env, dec)
                    comp = await runtime.model_hub.chat_complete(
                        session, slot="main_brain", messages=msgs_p, temperature=0.98, frequency_penalty=0.3, max_tokens=180, source="sandbox"
                    )
                    if tag_key == "a":
                        reply_a = comp.content
                    else:
                        reply_b = comp.content
                except Exception as exc:
                    if tag_key == "a":
                        reply_a = f"[调用失败: {type(exc).__name__}]"
                    else:
                        reply_b = f"[调用失败: {type(exc).__name__}]"

        history_buf.append({"sender_qq": env.sender_qq, "sender": env.display_name, "text": env.raw_text, "is_bot": False})
        items.append(
            {
                "sender": env.display_name,
                "text": env.raw_text,
                "variant_a": {"action": dec_a.action, "score": dec_a.score, "reason": dec_a.reason, "reply": reply_a},
                "variant_b": {"action": dec_b.action, "score": dec_b.score, "reason": dec_b.reason, "reply": reply_b},
                "changed": dec_a.action != dec_b.action,
            }
        )

    pass_a = sum(1 for it in items if it["variant_a"]["action"] != "silent")
    pass_b = sum(1 for it in items if it["variant_b"]["action"] != "silent")
    diff_count = sum(1 for it in items if it["changed"])
    return {
        "group_id": target_gid,
        "count": len(items),
        "variant_a": {"persona": persona_a.version_tag, "threshold": thr_a, "reply_count": pass_a},
        "variant_b": {"persona": persona_b.version_tag, "threshold": thr_b, "reply_count": pass_b},
        "summary": {"diff_count": diff_count, "cliche_streak_detected": bool(detect_recent_bot_cliche_streak(history_buf))},
        "items": items,
    }


@router.get("/access-control")
async def get_access_control_endpoint(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    acl = await get_access_control(session)
    autonomy = await get_social_autonomy_config(session)
    return {
        **acl,
        "admin_qq": int(getattr(runtime.settings, "admin_qq", 0) or 0),
        "social_autonomy": autonomy,
        "adapter_capabilities": dict(getattr(runtime.adapter, "capabilities", {})),
        "capabilities_probed": bool(getattr(runtime.adapter, "capabilities_probed", False)),
    }


@router.put("/access-control")
async def put_access_control_endpoint(
    payload: AccessControlUpdateRequest,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    acl = await save_access_control(session, payload.model_dump(exclude={"social_autonomy"}))
    autonomy = (
        await save_social_autonomy_config(session, payload.social_autonomy)
        if payload.social_autonomy is not None
        else await get_social_autonomy_config(session)
    )
    return {
        "ok": True,
        **acl,
        "admin_qq": int(getattr(runtime.settings, "admin_qq", 0) or 0),
        "social_autonomy": autonomy,
    }


@router.post("/action-blacklist/{qq_id}")
async def add_to_action_blacklist(
    qq_id: int,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    if qq_id <= 0:
        raise HTTPException(status_code=400, detail="无效 QQ 号")
    cfg = await update_action_blacklist(session, qq_id, add=True)
    return {"ok": True, "qq_id": qq_id, "action_blacklist": cfg["action_blacklist"]}


@router.delete("/action-blacklist/{qq_id}")
async def remove_from_action_blacklist(
    qq_id: int,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    cfg = await update_action_blacklist(session, qq_id, add=False)
    return {"ok": True, "qq_id": qq_id, "action_blacklist": cfg["action_blacklist"]}


@router.get("/action-audit")
async def list_action_audit_logs(
    action_type: str | None = Query(default=None),
    actor_qq: int | None = Query(default=None),
    group_id: int | None = Query(default=None),
    limit: int = Query(default=60, ge=1, le=200),
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(ActionAuditLog).order_by(ActionAuditLog.id.desc()).limit(limit)
    if action_type:
        stmt = stmt.where(ActionAuditLog.action_type == action_type)
    if actor_qq is not None:
        stmt = stmt.where(ActionAuditLog.actor_qq == actor_qq)
    if group_id is not None:
        stmt = stmt.where(ActionAuditLog.group_id == group_id)
    rows = list((await session.execute(stmt)).scalars().all())
    return [
        {
            "id": r.id,
            "request_id": r.request_id,
            "action_type": r.action_type,
            "actor_qq": r.actor_qq,
            "target_qq": r.target_qq,
            "group_id": r.group_id,
            "decision_source": r.decision_source,
            "status": r.status,
            "summary": r.summary,
            "receipt_json": r.receipt_json,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/approvals")
async def list_pending_approvals(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    await runtime.social_action_service.expire_stale_approvals(session)
    stmt = select(PendingAdminApproval).order_by(PendingAdminApproval.id.desc()).limit(limit)
    if status:
        stmt = stmt.where(PendingAdminApproval.status == status)
    rows = list((await session.execute(stmt)).scalars().all())
    return [
        {
            "id": r.id,
            "approval_code": r.approval_code,
            "event_type": r.event_type,
            "requester_qq": r.requester_qq,
            "requester_name": r.requester_name,
            "group_id": r.group_id,
            "comment": r.comment,
            "status": r.status,
            "expires_at": r.expires_at.isoformat(),
            "created_at": r.created_at.isoformat(),
            "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
        }
        for r in rows
    ]


@router.post("/approvals/{approval_id}/resolve")
async def resolve_pending_approval_endpoint(
    approval_id: int,
    payload: ApprovalResolveRequest,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    row = await session.get(PendingAdminApproval, approval_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Pending approval not found")
    if row.status != "pending":
        raise HTTPException(status_code=409, detail=f"该待办当前状态为 {row.status}，无法重复审批")
    persona = await runtime.pipeline.get_active_persona(session)
    res = await runtime.social_action_service.resolve_pending_approval(
        session,
        approval=row,
        decision=payload.action,
        resolved_by=int(getattr(runtime.settings, "admin_qq", 0) or 0) or None,
        request_id=f"webui_{approval_id}",
        bot_name=persona.bot_name,
    )
    return {"ok": True, **res}
