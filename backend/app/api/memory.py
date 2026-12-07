"""Memory, QQ Identity Cards, Slang Review, and One-Click Forget API."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin, get_db, get_runtime
from app.core.profile_schema import normalize_profile, relationship_tier
from app.core.report_service import GroupReportService
from app.models.db import AmbientSummary, ChatMessage, GroupExpression, MemoryEpisode, QQIdentity, SelfLifeState
from app.models.schemas import (
    EpisodePrivacyUpdateRequest,
    EpisodeUpdateRequest,
    ExpressionReviewRequest,
    ForgetRequest,
    IdentityUpdate,
)

router = APIRouter(prefix="/api/memory", tags=["memory"])


async def _resolve_bot_qqs(session: AsyncSession, runtime: object | None = None) -> set[int]:
    """Identify the bot's own QQ ID(s) from runtime config/adapter and recorded bot_reply messages."""
    bot_qqs: set[int] = set()
    if runtime is not None:
        for val in (
            getattr(getattr(runtime, "adapter", None), "bot_qq", 0),
            getattr(getattr(runtime, "settings", None), "bot_qq", 0),
        ):
            if val:
                bot_qqs.add(int(val))
    rows = (
        await session.execute(
            select(ChatMessage.sender_qq).where(ChatMessage.gatekeeper_decision == "bot_reply").distinct()
        )
    ).scalars().all()
    for qq in rows:
        if qq:
            bot_qqs.add(int(qq))
    return bot_qqs


@router.get("/identities")
async def list_identities(
    response: Response,
    q: str | None = None,
    group_id: int | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    bot_qqs = await _resolve_bot_qqs(session, runtime)
    has_filter = bool((q and q.strip()) or group_id is not None or offset > 0)
    fetch_limit = 5000 if has_filter else limit
    items = await runtime.identity_service.list_identities(session, limit=fetch_limit, exclude_qqs=bot_qqs)

    q_lower = (q or "").strip().lower()
    gid_key = str(group_id) if group_id is not None else None
    filtered = []
    for i in items:
        if i.qq_id in bot_qqs:
            continue
        cards = i.group_cards or {}
        known = i.known_names or []
        if gid_key is not None and gid_key not in cards:
            continue
        if q_lower:
            haystack = " ".join(
                [
                    str(i.qq_id),
                    str(i.nickname or ""),
                    *[str(x) for x in known],
                    *[str(v) for v in cards.values()],
                ]
            ).lower()
            if q_lower not in haystack:
                continue
        filtered.append(i)

    response.headers["X-Total-Count"] = str(len(filtered))
    sliced = filtered[offset : offset + limit]
    result = []
    for i in sliced:
        tier_key, tier_label = relationship_tier(i.relationship_level)
        result.append(
            {
                "qq_id": i.qq_id,
                "nickname": i.nickname,
                "group_cards": i.group_cards,
                "known_names": i.known_names,
                "relationship_level": i.relationship_level,
                "relationship_tier": tier_key,
                "relationship_tier_label": tier_label,
                "public_profile": normalize_profile(i.public_profile, relationship_level=i.relationship_level),
                "private_profile": normalize_profile(i.private_profile, relationship_level=i.relationship_level),
                "last_seen_at": i.last_seen_at.isoformat(),
            }
        )
    return result


@router.patch("/identities/{qq_id}")
async def update_identity(
    qq_id: int,
    payload: IdentityUpdate,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    identity = await session.get(QQIdentity, qq_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="QQ identity not found")
    if payload.nickname is not None:
        identity.nickname = payload.nickname.strip()[:128]
    if payload.relationship_level is not None:
        identity.relationship_level = max(0, int(payload.relationship_level))
    if payload.public_profile is not None:
        identity.public_profile = normalize_profile(
            payload.public_profile, relationship_level=identity.relationship_level
        )
    if payload.private_profile is not None:
        identity.private_profile = normalize_profile(
            payload.private_profile, relationship_level=identity.relationship_level
        )
    await session.flush()
    tier_key, tier_label = relationship_tier(identity.relationship_level)
    return {
        "ok": True,
        "qq_id": qq_id,
        "relationship_level": identity.relationship_level,
        "relationship_tier": tier_key,
        "relationship_tier_label": tier_label,
        "public_profile": identity.public_profile,
        "private_profile": identity.private_profile,
    }


@router.get("/ambient")
async def list_ambient_summaries(
    group_id: int | None = None,
    limit: int = Query(default=30, ge=1, le=100),
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(AmbientSummary).order_by(AmbientSummary.window_end.desc()).limit(limit)
    if group_id is not None:
        stmt = stmt.where(AmbientSummary.group_id == group_id)
    rows = list((await session.execute(stmt)).scalars().all())
    return [
        {
            "id": r.id,
            "group_id": r.group_id,
            "window_start": r.window_start.isoformat(),
            "window_end": r.window_end.isoformat(),
            "summary_text": r.summary_text,
            "message_count": r.message_count,
            "active_participants": r.active_participants,
        }
        for r in rows
    ]


@router.get("/episodes")
async def list_episodes(
    response: Response,
    scope: str | None = None,
    q: str | None = None,
    group_id: int | None = None,
    include_archived: bool = Query(default=True),
    include_invalidated: bool = Query(default=False),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    filters = []
    if scope:
        filters.append(MemoryEpisode.scope == scope)
    if group_id is not None:
        filters.append(MemoryEpisode.group_id == group_id)
    if not include_archived:
        filters.append(MemoryEpisode.is_archived.is_(False))
    if not include_invalidated:
        filters.append(MemoryEpisode.invalidated_at.is_(None))
    if q and q.strip():
        kw = f"%{q.strip()}%"
        filters.append(or_(MemoryEpisode.title.ilike(kw), MemoryEpisode.content.ilike(kw)))

    count_stmt = select(func.count(MemoryEpisode.id))
    stmt = select(MemoryEpisode).order_by(MemoryEpisode.created_at.desc(), MemoryEpisode.id.desc())
    if filters:
        count_stmt = count_stmt.where(*filters)
        stmt = stmt.where(*filters)

    total = int((await session.execute(count_stmt)).scalar_one() or 0)
    response.headers["X-Total-Count"] = str(total)
    rows = list((await session.execute(stmt.offset(offset).limit(limit))).scalars().all())
    return [
        {
            "id": r.id,
            "scope": r.scope,
            "group_id": r.group_id,
            "qq_id": r.qq_id,
            "title": r.title,
            "content": r.content,
            "privacy_tier": r.privacy_tier or ("L2" if r.scope == "private_dm" else "L0"),
            "privacy_summary": r.privacy_summary or "",
            "importance": r.importance,
            "is_anniversary": r.is_anniversary,
            "recall_count": r.recall_count,
            "last_recalled_at": r.last_recalled_at.isoformat() if r.last_recalled_at else None,
            "is_archived": r.is_archived,
            "invalidated_at": r.invalidated_at.isoformat() if r.invalidated_at else None,
            "superseded_by_id": r.superseded_by_id,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.patch("/episodes/{episode_id}")
async def update_episode(
    episode_id: int,
    payload: EpisodeUpdateRequest,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    ep = await session.get(MemoryEpisode, episode_id)
    if ep is None:
        raise HTTPException(status_code=404, detail="Memory episode not found")
    if payload.title is not None:
        ep.title = payload.title.strip()[:160]
    if payload.content is not None:
        ep.content = payload.content.strip()
    if payload.importance is not None:
        ep.importance = float(payload.importance)
    if payload.is_anniversary is not None:
        ep.is_anniversary = bool(payload.is_anniversary)
    if payload.is_archived is not None:
        ep.is_archived = bool(payload.is_archived)
    if payload.privacy_tier is not None:
        ep.privacy_tier = payload.privacy_tier
    if payload.privacy_summary is not None:
        ep.privacy_summary = payload.privacy_summary.strip()[:300]
    await session.flush()
    return {
        "ok": True,
        "id": ep.id,
        "title": ep.title,
        "content": ep.content,
        "importance": ep.importance,
        "is_anniversary": ep.is_anniversary,
        "is_archived": ep.is_archived,
        "privacy_tier": ep.privacy_tier,
        "privacy_summary": ep.privacy_summary,
    }


@router.patch("/episodes/{episode_id}/privacy")
async def update_episode_privacy(
    episode_id: int,
    payload: EpisodePrivacyUpdateRequest,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    """Update 4-tier contextual privacy tag (`L0` / `L1` / `L2` / `L3`) for an episode."""
    ep = await session.get(MemoryEpisode, episode_id)
    if ep is None:
        raise HTTPException(status_code=404, detail="Memory episode not found")
    ep.privacy_tier = payload.privacy_tier
    if payload.privacy_summary is not None:
        ep.privacy_summary = payload.privacy_summary.strip()[:300]
    elif payload.privacy_tier == "L1" and not (ep.privacy_summary or "").strip():
        ep.privacy_summary = f"关于「{(ep.title or '某个约定')[:24]}」的私下小秘密"
    elif payload.privacy_tier == "L2":
        ep.privacy_summary = ""
    await session.flush()
    return {
        "ok": True,
        "id": ep.id,
        "privacy_tier": ep.privacy_tier,
        "privacy_summary": ep.privacy_summary,
    }


@router.delete("/episodes/{episode_id}")
async def delete_episode(
    episode_id: int,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    ep = await session.get(MemoryEpisode, episode_id)
    if ep is None:
        raise HTTPException(status_code=404, detail="Memory episode not found")
    await session.delete(ep)
    await session.flush()
    return {"ok": True, "id": episode_id}


@router.get("/expressions")
async def list_expressions(
    status: str | None = None,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(GroupExpression).order_by(GroupExpression.created_at.desc()).limit(100)
    if status:
        stmt = stmt.where(GroupExpression.status == status)
    rows = list((await session.execute(stmt)).scalars().all())
    return [
        {
            "id": r.id,
            "group_id": r.group_id,
            "phrase": r.phrase,
            "meaning": r.meaning,
            "status": r.status,
            "usage_count": r.usage_count,
        }
        for r in rows
    ]


@router.patch("/expressions/{expr_id}")
async def review_expression(
    expr_id: int,
    payload: ExpressionReviewRequest,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    expr = await session.get(GroupExpression, expr_id)
    if expr is None:
        raise HTTPException(status_code=404, detail="Expression not found")
    expr.status = payload.status
    if payload.meaning is not None:
        expr.meaning = payload.meaning
    return {"ok": True, "id": expr_id, "status": expr.status}


@router.get("/self-state")
async def get_self_state(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    stmt = select(SelfLifeState).order_by(SelfLifeState.recorded_at.desc()).limit(1)
    row = (await session.execute(stmt)).scalar_one_or_none()
    base_mood = row.mood if row else "relaxed"
    base_energy = row.energy_level if row else 80
    mood_svc = getattr(runtime, "mood_service", None)
    drift = (
        await mood_svc.get_snapshot(baseline_mood=base_mood, baseline_energy=base_energy)
        if mood_svc is not None
        else {"valence": 0.0, "arousal": 0.0, "label": base_mood, "last_reason": ""}
    )
    if row is None:
        return {"energy_level": 80, "mood": "relaxed", "current_activity": "摸鱼看群", "diary_entry": "", "mood_drift": drift}
    return {
        "energy_level": row.energy_level,
        "mood": row.mood,
        "current_activity": row.current_activity,
        "diary_entry": row.diary_entry,
        "mood_drift": drift,
        "recorded_at": row.recorded_at.isoformat(),
    }


@router.post("/forget")
async def one_click_forget(
    payload: ForgetRequest,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    """Blind Spot #4: One-Click Forget cascading across messages, episodes, summaries, and profiles."""
    stats = await runtime.memory_service.forget_user_data(
        session=session,
        qq_id=payload.qq_id,
        start_time=payload.start_time,
        end_time=payload.end_time,
        wipe_profile=payload.wipe_profile,
    )
    if payload.wipe_profile and getattr(runtime, "mood_service", None) is not None:
        try:
            await runtime.mood_service.reset_drift()
        except Exception:
            pass
    return {"ok": True, "qq_id": payload.qq_id, **stats}


@router.get("/graph")
async def consciousness_sea_graph(
    limit_identities: int = Query(default=40, ge=5, le=120),
    limit_episodes: int = Query(default=60, ge=5, le=160),
    include_archived: bool = Query(default=False),
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    """Consciousness Sea (意识海): Multi-layer Memory Knowledge Graph for interactive 3D/2D WebUI visualization.

    Returns nodes & edges connecting:
    - L5 Self Core (EchoSea 自我意识)
    - Group Worlds (群聊域)
    - L4 QQ Identities (熟人卡 + 亲密度 + 公开/私密画像 + 关联记忆计数)
    - L2 Ambient Summaries (边缘旁听摘要)
    - L3 Episodes & Anniversaries (情景记忆，标记 public_group / private_dm 半隔离边界)
    - L4 Group Expressions (群黑话)
    """
    nodes: list[dict] = []
    edges: list[dict] = []
    node_ids: set[str] = set()
    node_by_id: dict[str, dict] = {}

    def _add_node(nid: str, label: str, layer: str, **extra) -> dict:
        if nid not in node_ids:
            node_ids.add(nid)
            item = {"id": nid, "label": label, "layer": layer, **extra}
            nodes.append(item)
            node_by_id[nid] = item
        return node_by_id[nid]

    def _add_edge(src: str, dst: str, relation: str, strength: float = 0.6) -> None:
        if src in node_ids and dst in node_ids and src != dst:
            edges.append({"source": src, "target": dst, "relation": relation, "strength": strength})

    # 1. L5 Self Core Node
    life = (await session.execute(select(SelfLifeState).order_by(SelfLifeState.recorded_at.desc()).limit(1))).scalar_one_or_none()
    _add_node(
        "self_core",
        "EchoSea · 意识核心",
        "L5_self",
        size=28,
        summary=f"精力 {life.energy_level if life else 80} · 心情 {life.mood if life else 'relaxed'} · {life.current_activity if life else '摸鱼看群'}",
        detail={
            "energy_level": life.energy_level if life else 80,
            "mood": life.mood if life else "relaxed",
            "current_activity": life.current_activity if life else "摸鱼看群",
            "diary_entry": life.diary_entry if life else "",
        },
    )

    # 2. L4 QQ Identities & Discovered Group Worlds (exclude bot's own QQ — represented by self_core!)
    bot_qqs = await _resolve_bot_qqs(session, runtime)
    identities = list(
        (await session.execute(select(QQIdentity).order_by(QQIdentity.last_seen_at.desc()).limit(limit_identities + len(bot_qqs))))
        .scalars()
        .all()
    )
    groups_seen: set[int] = set()
    visible_identities = 0
    for ident in identities:
        if ident.qq_id in bot_qqs:
            for gid_str in (ident.group_cards or {}).keys():
                if gid_str.isdigit():
                    gid = int(gid_str)
                    groups_seen.add(gid)
                    gnid = f"group_{gid}"
                    _add_node(gnid, f"群 {gid}", "group", size=20, summary=f"群聊记忆域 {gid}", detail={"group_id": gid})
                    _add_edge("self_core", gnid, "常驻群域", strength=0.85)
            continue
        if visible_identities >= limit_identities:
            continue
        visible_identities += 1
        uid = f"qq_{ident.qq_id}"
        display = ident.nickname or str(ident.qq_id)
        has_private = bool(ident.private_profile)
        tier_key, tier_label = relationship_tier(ident.relationship_level)
        pub_norm = normalize_profile(ident.public_profile, relationship_level=ident.relationship_level)
        priv_norm = normalize_profile(ident.private_profile, relationship_level=ident.relationship_level)
        _add_node(
            uid,
            display,
            "L4_identity",
            size=min(22, 13 + max(0, ident.relationship_level) // 10),
            summary=f"QQ {ident.qq_id} · {tier_label}({ident.relationship_level})",
            detail={
                "qq_id": ident.qq_id,
                "nickname": ident.nickname,
                "group_cards": ident.group_cards or {},
                "known_names": ident.known_names,
                "relationship_level": ident.relationship_level,
                "relationship_tier": tier_key,
                "relationship_tier_label": tier_label,
                "public_profile": pub_norm,
                "private_profile": priv_norm,
                "has_private_isolation": has_private,
                "last_seen_at": ident.last_seen_at.isoformat() if ident.last_seen_at else None,
                "episode_count": 0,
                "private_episode_count": 0,
                "ambient_count": 0,
            },
        )
        _add_edge("self_core", uid, "熟人羁绊" if ident.relationship_level > 0 else "初识", strength=0.75)

        for gid_str, card in (ident.group_cards or {}).items():
            if gid_str.isdigit():
                gid = int(gid_str)
                groups_seen.add(gid)
                gnid = f"group_{gid}"
                _add_node(gnid, f"群 {gid}", "group", size=20, summary=f"群聊记忆域 {gid}", detail={"group_id": gid})
                _add_edge("self_core", gnid, "常驻群域", strength=0.85)
                _add_edge(uid, gnid, f"群名片:{card}" if card else "群成员", strength=0.6)

    # 3. L2 Ambient Rolling Summaries
    ambients = list(
        (await session.execute(select(AmbientSummary).order_by(AmbientSummary.window_end.desc()).limit(24))).scalars().all()
    )
    for amb in ambients:
        gnid = f"group_{amb.group_id}"
        groups_seen.add(amb.group_id)
        _add_node(gnid, f"群 {amb.group_id}", "group", size=20, summary=f"群聊记忆域 {amb.group_id}", detail={"group_id": amb.group_id})
        _add_edge("self_core", gnid, "常驻群域", strength=0.85)
        aid = f"amb_{amb.id}"
        _add_node(
            aid,
            f"边缘旁听 #{amb.id}",
            "L2_ambient",
            size=12,
            summary=amb.summary_text[:90],
            detail={
                "id": amb.id,
                "group_id": amb.group_id,
                "message_count": amb.message_count,
                "summary_text": amb.summary_text,
                "window_end": amb.window_end.isoformat(),
            },
        )
        _add_edge(gnid, aid, "旁听沉淀", strength=0.55)
        for pqq in (amb.active_participants or [])[:6]:
            if int(pqq) not in bot_qqs:
                pid = f"qq_{pqq}"
                if pid in node_by_id:
                    node_by_id[pid]["detail"]["ambient_count"] += 1
                    _add_edge(pid, aid, "参与讨论", strength=0.45)

    # 4. L3 Episodic Memories & Anniversaries (shows public_group vs private_dm semi-isolation!)
    ep_stmt = select(MemoryEpisode)
    if not include_archived:
        ep_stmt = ep_stmt.where(MemoryEpisode.is_archived.is_(False), MemoryEpisode.invalidated_at.is_(None))
    ep_stmt = ep_stmt.order_by(MemoryEpisode.is_anniversary.desc(), MemoryEpisode.importance.desc(), MemoryEpisode.created_at.desc()).limit(limit_episodes)
    episodes = list((await session.execute(ep_stmt)).scalars().all())
    for ep in episodes:
        eid = f"ep_{ep.id}"
        layer = "L3_private_episode" if ep.scope == "private_dm" else "L3_public_episode"
        _add_node(
            eid,
            ep.title or f"情景 #{ep.id}",
            layer,
            size=16 if ep.is_anniversary else 13,
            summary=ep.content[:96],
            detail={
                "id": ep.id,
                "scope": ep.scope,
                "group_id": ep.group_id,
                "qq_id": ep.qq_id,
                "title": ep.title,
                "content": ep.content,
                "privacy_tier": ep.privacy_tier or ("L2" if ep.scope == "private_dm" else "L0"),
                "privacy_summary": ep.privacy_summary or "",
                "importance": ep.importance,
                "is_anniversary": ep.is_anniversary,
                "is_archived": ep.is_archived,
                "recall_count": ep.recall_count,
                "last_recalled_at": ep.last_recalled_at.isoformat() if ep.last_recalled_at else None,
                "created_at": ep.created_at.isoformat(),
            },
        )
        if ep.qq_id and int(ep.qq_id) not in bot_qqs:
            pid = f"qq_{ep.qq_id}"
            if pid in node_by_id:
                node_by_id[pid]["detail"]["episode_count"] += 1
                if ep.scope == "private_dm":
                    node_by_id[pid]["detail"]["private_episode_count"] += 1
                    node_by_id[pid]["detail"]["has_private_isolation"] = True
            _add_edge(pid, eid, "私密记忆(半隔离)" if ep.scope == "private_dm" else "共同经历", strength=0.8)
        if ep.group_id:
            groups_seen.add(ep.group_id)
            gnid = f"group_{ep.group_id}"
            _add_node(gnid, f"群 {ep.group_id}", "group", size=20, summary=f"群聊记忆域 {ep.group_id}", detail={"group_id": ep.group_id})
            _add_edge(gnid, eid, "群内情景", strength=0.65)
        if (not ep.qq_id or int(ep.qq_id) in bot_qqs) and not ep.group_id:
            _add_edge("self_core", eid, "自我回忆", strength=0.6)

    # 5. L4 Approved & Pending Group Slang
    slangs = list((await session.execute(select(GroupExpression).order_by(GroupExpression.usage_count.desc()).limit(30))).scalars().all())
    for sl in slangs:
        sid = f"slang_{sl.id}"
        _add_node(
            sid,
            f"梗·{sl.phrase}",
            "L4_slang",
            size=11,
            summary=f"{sl.meaning} ({sl.status})",
            detail={"id": sl.id, "group_id": sl.group_id, "phrase": sl.phrase, "meaning": sl.meaning, "status": sl.status, "usage_count": sl.usage_count},
        )
        groups_seen.add(sl.group_id)
        gnid = f"group_{sl.group_id}"
        _add_node(gnid, f"群 {sl.group_id}", "group", size=20, summary=f"群聊记忆域 {sl.group_id}", detail={"group_id": sl.group_id})
        _add_edge("self_core", gnid, "常驻群域", strength=0.85)
        _add_edge(gnid, sid, "群黑话", strength=0.5)

    return {
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "identities": visible_identities,
            "episodes": len(episodes),
            "ambient_summaries": len(ambients),
            "slangs": len(slangs),
            "groups": len(groups_seen),
        },
    }


@router.get("/groups/{group_id}/report")
async def get_group_report(
    group_id: int,
    days: int = Query(default=30, ge=1, le=365),
    use_llm: bool = False,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    """Read-only periodic group highlight report (strictly public group data only)."""
    bot_qqs = await _resolve_bot_qqs(session, runtime)
    hub = getattr(runtime, "model_hub", None) if use_llm else None
    tz_name = getattr(getattr(runtime, "settings", None), "app_timezone", "Asia/Shanghai")
    return await GroupReportService().build_group_report(
        session,
        group_id,
        days=days,
        model_hub=hub,
        timezone_name=tz_name,
        bot_qqs=bot_qqs,
    )
