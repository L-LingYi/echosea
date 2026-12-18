"""Lightweight Starlette + uvicorn Console API, SSE thought stream, health endpoint, and SPA host."""

import asyncio
import hmac
import json
import logging
import socket
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from echosea.app.config_store import ConfigValidationError
from echosea.app.runtime import EchoSeaRuntime

logger = logging.getLogger("echosea.console_api")


def _extract_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (request.query_params.get("token") or "").strip()


def _check_auth(request: Request, expected_token: str) -> JSONResponse | None:
    if not expected_token:
        return JSONResponse({"error": "ui_token_not_configured"}, status_code=503)
    provided = _extract_token(request)
    if not provided or not hmac.compare_digest(provided, expected_token):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return None


def _format_sse(event_id: str, event_name: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"id: {event_id}\nevent: {event_name}\ndata: {payload}\n\n"


def create_console_app(
    runtime: EchoSeaRuntime,
    *,
    ui_token: str,
    static_dir: Path | None = None,
    sse_keepalive_seconds: float = 15.0,
) -> Starlette:
    """Build the Starlette ASGI app serving /health, /api/*, SSE /api/stream, and optional SPA."""

    def _guard(request: Request) -> JSONResponse | None:
        return _check_auth(request, ui_token)

    async def _read_json(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
            return body if isinstance(body, dict) else {}
        except Exception:
            return {}

    # --- Unauthenticated Health Endpoints ---
    async def health(_request: Request) -> JSONResponse:
        return JSONResponse(runtime.health_snapshot())

    # --- Auth Verification ---
    async def auth_verify(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        return JSONResponse({"ok": True})

    # --- Real-Time SSE Stream ---
    async def event_stream(request: Request) -> Response:
        if (err := _guard(request)) is not None:
            return err
        last_id = request.headers.get("last-event-id") or request.query_params.get("last_event_id")
        replay_only = request.query_params.get("replay_only", "").lower() in {"1", "true", "yes"}

        async def _gen() -> AsyncIterator[str]:
            # Subscribe before yielding history. New turns may arrive while the client
            # is still downloading the replay, especially on a slow connection.
            queue = None if replay_only else runtime.event_bus.register_queue()
            try:
                for ev in runtime.event_bus.history(since_event_id=last_id):
                    yield _format_sse(ev.event_id, ev.kind, ev.model_dump(mode="json"))
                if queue is None:
                    return
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(queue.get(), timeout=sse_keepalive_seconds)
                        yield _format_sse(ev.event_id, ev.kind, ev.model_dump(mode="json"))
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            except asyncio.CancelledError:
                return
            finally:
                if queue is not None:
                    runtime.event_bus.unregister_queue(queue)

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # --- Runtime Controls ---
    async def get_runtime(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        return JSONResponse(runtime.runtime_status())

    async def patch_runtime(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        body = await _read_json(request)
        updated = runtime.update_runtime_controls(
            shadow_mode=body["shadow_mode"] if "shadow_mode" in body else None,
            qq_guard_enabled=body["qq_guard_enabled"] if "qq_guard_enabled" in body else None,
            qzone_enabled=body["qzone_enabled"] if "qzone_enabled" in body else None,
            proactive_bubble_enabled=body["proactive_bubble_enabled"]
            if "proactive_bubble_enabled" in body
            else None,
        )
        return JSONResponse(updated)

    # --- Config Center (models.yaml only; never touches .env secrets) ---
    async def get_config(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        return JSONResponse(runtime.get_editable_config())

    async def patch_config(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        body = await _read_json(request)
        try:
            updated = runtime.apply_editable_config(body)
        except ConfigValidationError as exc:
            return JSONResponse(
                {"error": "invalid_config", "detail": str(exc)},
                status_code=422,
            )
        except OSError as exc:
            logger.error("Failed to persist models.yaml: %s", exc)
            return JSONResponse(
                {"error": "config_write_failed", "detail": "配置文件写入失败，请检查容器挂载权限"},
                status_code=500,
            )
        return JSONResponse(updated)

    async def probe_provider(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        provider_id = str(request.path_params.get("provider_id", "")).strip()
        result = await runtime.probe_provider_models(provider_id)
        status_code = 200 if result.get("ok") else 400
        return JSONResponse(result, status_code=status_code)

    async def test_search(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        body = await _read_json(request)
        query = str(body.get("query", "")).strip()
        strategy = str(body.get("strategy", "")).strip() or None
        if not query:
            return JSONResponse(
                {"ok": False, "error": "empty_query", "detail": "请输入要测试的关键词"},
                status_code=400,
            )
        result = await runtime.test_web_search(query, strategy=strategy)
        return JSONResponse(result, status_code=200)

    async def trigger_surf(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        body = await _read_json(request)
        channel_id = str(body["channel_id"]).strip() if body.get("channel_id") else None
        items = await runtime.trigger_surf(channel_id=channel_id)
        return JSONResponse(
            {
                "count": len(items),
                "items": [item.model_dump(mode="json") for item in items],
            }
        )

    async def trigger_dream(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        body = await _read_json(request)
        channel_id = str(body.get("channel_id") or "").strip() or None
        result = await runtime.trigger_dream_now(channel_id=channel_id)
        status_code = 503 if result.get("error") == "dreamer_unavailable" else 200
        return JSONResponse(result, status_code=status_code)

    # --- Identities & Cross-Channel Memories ---
    async def list_identities(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        profiles = await runtime.storage.list_identities()
        return JSONResponse({"items": [p.model_dump(mode="json") for p in profiles]})

    async def patch_identity(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        canonical_id = request.path_params["canonical_id"]
        profile = await runtime.storage.get_identity(canonical_id)
        if profile is None:
            return JSONResponse({"error": "identity_not_found"}, status_code=404)
        body = await _read_json(request)
        if "primary_alias" in body and str(body["primary_alias"]).strip():
            profile.primary_alias = str(body["primary_alias"]).strip()
        if "nicknames" in body and isinstance(body["nicknames"], list):
            profile.nicknames = [str(n).strip() for n in body["nicknames"] if str(n).strip()]
        other_fields_edited = any(
            k in body for k in ("primary_alias", "nicknames", "interaction_style", "profile_summary")
        )
        if "intimacy" in body and body["intimacy"] is not None:
            try:
                val = max(0.0, min(1.0, float(body["intimacy"])))
            except (TypeError, ValueError):
                return JSONResponse({"error": "invalid_intimacy"}, status_code=400)
            if (
                val <= 0.001
                and profile.intimacy >= 0.5
                and other_fields_edited
                and not bool(body.get("confirm_zero_intimacy", False))
            ):
                logger.warning(
                    "[档案更新保护] 疑似误触归零好感度，已保留原值 | canonical_id=%s | old=%.2f",
                    canonical_id,
                    profile.intimacy,
                )
            else:
                profile.intimacy = val
        if "interaction_style" in body:
            profile.interaction_style = str(body["interaction_style"]).strip()
        if "profile_summary" in body:
            profile.profile_summary = str(body["profile_summary"]).strip()
        profile.updated_at = runtime.clock.now()
        await runtime.storage.upsert_identity(profile)
        await runtime.refresh_identity_alias_in_history(profile)
        return JSONResponse(profile.model_dump(mode="json"))

    async def list_identity_memories(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        canonical_id = request.path_params["canonical_id"]
        profile = await runtime.storage.get_identity(canonical_id)
        if profile is None:
            return JSONResponse({"error": "identity_not_found"}, status_code=404)
        episodes = await runtime.storage.list_episodes_for_identity(
            canonical_id,
            limit=50,
            profile=profile,
            exclude_aliases=runtime.bot_self_aliases() if hasattr(runtime, 'bot_self_aliases') else None,
        )
        return JSONResponse({"items": [ep.model_dump(mode="json") for ep in episodes]})

    async def delete_memory(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        memory_id = request.path_params["memory_id"]
        deleted = await runtime.storage.delete_episodic_memory(memory_id)
        if not deleted:
            return JSONResponse({"error": "memory_not_found"}, status_code=404)
        return JSONResponse({"deleted": True, "memory_id": memory_id})

    # --- Sticker Library ---
    async def list_stickers(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        repo = runtime.sticker_repo
        if repo is None:
            return JSONResponse({"count": 0, "max_items": 0, "items": []})
        query = request.query_params.get("q", "")
        tag = request.query_params.get("tag", "")
        items = repo.list_stickers(query=query, tag=tag)
        return JSONResponse(
            {
                "count": repo.count(),
                "max_items": repo.max_items,
                "items": [s.model_dump(mode="json") for s in items],
            }
        )

    async def get_sticker_image(request: Request) -> Response:
        if (err := _guard(request)) is not None:
            return err
        repo = runtime.sticker_repo
        if repo is None:
            return JSONResponse({"error": "sticker_repo_unavailable"}, status_code=404)
        sticker_id = request.path_params["sticker_id"]
        entry = repo.get_by_id(sticker_id)
        if entry is None:
            return JSONResponse({"error": "sticker_not_found"}, status_code=404)
        try:
            resolved = Path(entry.local_path).resolve()
            root = repo.storage_dir.resolve()
            resolved.relative_to(root)
        except ValueError:
            return JSONResponse({"error": "invalid_sticker_path"}, status_code=403)
        if not resolved.is_file():
            return JSONResponse({"error": "sticker_file_missing"}, status_code=404)
        return FileResponse(resolved)

    async def patch_sticker(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        repo = runtime.sticker_repo
        if repo is None:
            return JSONResponse({"error": "sticker_repo_unavailable"}, status_code=404)
        sticker_id = request.path_params["sticker_id"]
        body = await _read_json(request)
        tags = (
            [str(t) for t in body["emotion_tags"]]
            if "emotion_tags" in body and isinstance(body["emotion_tags"], list)
            else None
        )
        updated = repo.update_sticker(
            sticker_id,
            vibe_note=str(body["vibe_note"]) if "vibe_note" in body else None,
            emotion_tags=tags,
            pinned=bool(body["pinned"]) if "pinned" in body else None,
        )
        if updated is None:
            return JSONResponse({"error": "sticker_not_found"}, status_code=404)
        return JSONResponse(updated.model_dump(mode="json"))

    async def delete_sticker(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        repo = runtime.sticker_repo
        if repo is None:
            return JSONResponse({"error": "sticker_repo_unavailable"}, status_code=404)
        sticker_id = request.path_params["sticker_id"]
        deleted = repo.delete_sticker(sticker_id)
        if not deleted:
            return JSONResponse({"error": "sticker_not_found"}, status_code=404)
        return JSONResponse({"deleted": True, "sticker_id": sticker_id})

    # --- Evolution Proposals, Memes & World Sense ---
    async def list_proposals(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        status_filter = request.query_params.get("status", "").strip().lower()
        status_arg = None if status_filter in {"", "all"} else status_filter
        items = await runtime.storage.list_proposals(status=status_arg)
        return JSONResponse({"items": [p.model_dump(mode="json") for p in items]})

    async def decide_proposal(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        proposal_id = request.path_params["proposal_id"]
        body = await _read_json(request)
        decision = str(body.get("decision", "")).strip().lower()
        if decision not in {"approve", "reject"}:
            return JSONResponse({"error": "invalid_decision"}, status_code=400)
        new_status = "approved" if decision == "approve" else "rejected"
        edited_change = (
            str(body["edited_change"])
            if "edited_change" in body and body["edited_change"] is not None
            else None
        )
        updated = await runtime.storage.update_proposal(
            proposal_id,
            status=new_status,
            proposed_change=edited_change,
        )
        if updated is None:
            return JSONResponse({"error": "proposal_not_found"}, status_code=404)
        if hasattr(runtime, "sync_dynamic_anchors"):
            await runtime.sync_dynamic_anchors()
        return JSONResponse(updated.model_dump(mode="json"))

    async def list_memes(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        try:
            min_v = float(request.query_params.get("min_vitality", "0"))
        except ValueError:
            min_v = 0.0
        items = await runtime.storage.list_all_memes(min_vitality=min_v)
        return JSONResponse({"items": [m.model_dump(mode="json") for m in items]})

    async def delete_meme(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        meme_id = request.path_params["meme_id"]
        deleted = await runtime.storage.delete_meme(meme_id)
        if not deleted:
            return JSONResponse({"error": "meme_not_found"}, status_code=404)
        return JSONResponse({"deleted": True, "meme_id": meme_id})

    async def get_world(request: Request) -> JSONResponse:
        if (err := _guard(request)) is not None:
            return err
        now = runtime.clock.now()
        world_items, thoughts = await asyncio.gather(
            runtime.storage.list_valid_world_context(now, limit=20),
            runtime.storage.list_all_active_thoughts(now, limit=30),
        )
        return JSONResponse(
            {
                "world_items": [w.model_dump(mode="json") for w in world_items],
                "lingering_thoughts": [t.model_dump(mode="json") for t in thoughts],
            }
        )

    routes: list[Any] = [
        Route("/health", health, methods=["GET"]),
        Route("/healthz", health, methods=["GET"]),
        Route("/api/auth/verify", auth_verify, methods=["GET"]),
        Route("/api/stream", event_stream, methods=["GET"]),
        Route("/api/runtime", get_runtime, methods=["GET"]),
        Route("/api/runtime", patch_runtime, methods=["PATCH"]),
        Route("/api/config", get_config, methods=["GET"]),
        Route("/api/config", patch_config, methods=["PATCH"]),
        Route("/api/config/providers/{provider_id}/probe", probe_provider, methods=["POST"]),
        Route("/api/config/search/test", test_search, methods=["POST"]),
        Route("/api/runtime/surf", trigger_surf, methods=["POST"]),
        Route("/api/runtime/dream", trigger_dream, methods=["POST"]),
        Route("/api/identities", list_identities, methods=["GET"]),
        Route("/api/identities/{canonical_id}", patch_identity, methods=["PATCH"]),
        Route("/api/identities/{canonical_id}/memories", list_identity_memories, methods=["GET"]),
        Route("/api/memories/{memory_id}", delete_memory, methods=["DELETE"]),
        Route("/api/stickers", list_stickers, methods=["GET"]),
        Route("/api/stickers/{sticker_id}/image", get_sticker_image, methods=["GET"]),
        Route("/api/stickers/{sticker_id}", patch_sticker, methods=["PATCH"]),
        Route("/api/stickers/{sticker_id}", delete_sticker, methods=["DELETE"]),
        Route("/api/proposals", list_proposals, methods=["GET"]),
        Route("/api/proposals/{proposal_id}/decide", decide_proposal, methods=["POST"]),
        Route("/api/memes", list_memes, methods=["GET"]),
        Route("/api/memes/{meme_id}", delete_meme, methods=["DELETE"]),
        Route("/api/world", get_world, methods=["GET"]),
    ]

    # Optional built SPA hosting (web/dist/) for zero-extra-container deployment
    if static_dir is not None and (static_dir / "index.html").is_file():
        index_html = static_dir / "index.html"
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            routes.append(Mount("/assets", app=StaticFiles(directory=str(assets_dir)), name="assets"))

        async def spa_fallback(request: Request) -> Response:
            rel = request.path_params.get("path", "").lstrip("/")
            if rel.startswith("api/") or rel == "api":
                return JSONResponse({"error": "not_found"}, status_code=404)
            candidate = (static_dir / rel).resolve() if rel else index_html.resolve()
            try:
                candidate.relative_to(static_dir.resolve())
                if candidate.is_file():
                    return FileResponse(candidate)
            except ValueError:
                pass
            return FileResponse(index_html)

        routes.append(Route("/", spa_fallback, methods=["GET"]))
        routes.append(Route("/{path:path}", spa_fallback, methods=["GET"]))

    return Starlette(routes=routes)


class ConsoleServer:
    """Async uvicorn server hosting the Console API, SSE stream, /health, and optional SPA."""

    def __init__(
        self,
        *,
        runtime: EchoSeaRuntime,
        host: str = "127.0.0.1",
        port: int = 8093,
        ui_token: str = "",
        static_dir: Path | None = None,
        sse_keepalive_seconds: float = 15.0,
    ) -> None:
        self._host = host
        self._port = port
        self.app = create_console_app(
            runtime,
            ui_token=ui_token,
            static_dir=static_dir,
            sse_keepalive_seconds=sse_keepalive_seconds,
        )
        self._socket: socket.socket | None = None
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task[None] | None = None

    @property
    def bound_port(self) -> int:
        if self._socket is not None:
            return int(self._socket.getsockname()[1])
        return self._port

    async def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self._host, self._port))
        sock.listen(64)
        sock.setblocking(False)
        self._socket = sock

        config = uvicorn.Config(
            app=self.app,
            host=self._host,
            port=self.bound_port,
            log_level="warning",
            access_log=False,
        )
        self._server = uvicorn.Server(config)
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._task = asyncio.create_task(self._server.serve(sockets=[sock]))

        for _ in range(50):
            if self._server.started:
                break
            await asyncio.sleep(0.02)
        logger.info("Console server listening on http://%s:%d (/health & /api)", self._host, self.bound_port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=3.0)
            except asyncio.TimeoutError:
                self._task.cancel()
                await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None
        self._server = None
