"""Default-disabled QQ Space (Qzone) client gated by QQGuard and shadow_mode."""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from echosea.infra.adapters.qq_guard import QQGuard

logger = logging.getLogger(__name__)


class QzoneClient:
    """Optional Qzone outlet for world_sense & dreamer; disabled by default for safety."""

    def __init__(
        self,
        *,
        rpc_call: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
        guard: QQGuard,
        enabled: bool = False,
        shadow_mode: bool = False,
    ) -> None:
        self._rpc = rpc_call
        self._guard = guard
        self.enabled = enabled
        self.shadow_mode = shadow_mode

    async def post_status(self, content: str) -> bool:
        if not self.enabled or not content.strip():
            return False
        if not await self._guard.acquire("qzone_post", target="self"):
            return False
        if self.shadow_mode:
            logger.info("[SHADOW] qzone_post suppressed: %s", content[:60])
            return False
        try:
            await self._rpc("publish_qzone_post", {"content": content.strip()})
            return True
        except Exception as exc:
            logger.warning("Qzone post_status degraded (%s); disabling qzone", exc)
            self.enabled = False
            return False

    async def like_post(self, post_id: str) -> bool:
        if not self.enabled or not post_id:
            return False
        if not await self._guard.acquire("qzone_like", target=post_id):
            return False
        if self.shadow_mode:
            logger.info("[SHADOW] qzone_like suppressed: %s", post_id)
            return False
        try:
            await self._rpc("like_qzone_post", {"post_id": post_id})
            return True
        except Exception as exc:
            logger.warning("Qzone like_post failed: %s", exc)
            return False

    async def comment_post(self, post_id: str, comment: str) -> bool:
        if not self.enabled or not post_id or not comment.strip():
            return False
        if not await self._guard.acquire("qzone_comment", target=post_id):
            return False
        if self.shadow_mode:
            logger.info("[SHADOW] qzone_comment suppressed: %s -> %s", post_id, comment[:40])
            return False
        try:
            await self._rpc("comment_qzone_post", {"post_id": post_id, "content": comment.strip()})
            return True
        except Exception as exc:
            logger.warning("Qzone comment_post failed: %s", exc)
            return False
