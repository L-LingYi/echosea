"""Lightweight zero-dependency asyncio HTTP health endpoint (/health)."""

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


class HealthServer:
    """Minimal HTTP/1.1 server exposing GET /health without exposing any secrets."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8093,
        snapshot_fn: Callable[[], dict[str, Any]],
    ) -> None:
        self._host = host
        self._port = port
        self._snapshot_fn = snapshot_fn
        self._server: asyncio.AbstractServer | None = None

    @property
    def bound_port(self) -> int:
        if self._server and self._server.sockets:
            return int(self._server.sockets[0].getsockname()[1])
        return self._port

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, self._host, self._port)
        logger.info("Health server listening on http://%s:%d/health", self._host, self.bound_port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw_line = await asyncio.wait_for(reader.readline(), timeout=3.0)
            if not raw_line:
                return
            parts = raw_line.decode("utf-8", errors="ignore").strip().split()
            method = parts[0] if len(parts) >= 1 else ""
            path = parts[1].split("?", 1)[0] if len(parts) >= 2 else ""

            # Drain remaining request headers quickly
            while True:
                hdr = await asyncio.wait_for(reader.readline(), timeout=1.0)
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break

            if method == "GET" and path in {"/health", "/healthz"}:
                payload = json.dumps(self._snapshot_fn(), ensure_ascii=False).encode("utf-8")
                response = (
                    b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: application/json; charset=utf-8\r\n"
                    b"Connection: close\r\n"
                    + f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii")
                    + payload
                )
            else:
                body = b'{"error":"not_found"}'
                response = (
                    b"HTTP/1.1 404 Not Found\r\n"
                    b"Content-Type: application/json; charset=utf-8\r\n"
                    b"Connection: close\r\n"
                    + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
                    + body
                )
            writer.write(response)
            await writer.drain()
        except Exception:
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
