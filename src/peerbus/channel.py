"""The Claude Code channel: pushes ``notifications/claude/channel`` into the session.

Claude Code only delivers channel pushes on a handshake-era connection: on 2026-07-28 it logs "no unsolicited notification
path" and drops them. It opens with an enveloped ``server/discover`` and falls back to
``initialize`` on METHOD_NOT_FOUND, so ``ChannelMCPServer`` answers that probe with
-32601, as Claude Code's TypeScript channel plugins do. Check the mcp-logs for "Channel
notifications registered" and ``protocolEra: legacy``.
"""

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any, Final, Literal, Protocol, cast

import anyio
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.mcpserver import MCPServer
from mcp.server.stdio import stdio_server
from mcp.shared.message import SessionMessage
from mcp.types import (
    METHOD_NOT_FOUND,
    DiscoverResult,
    ErrorData,
    InitializeResult,
    JSONRPCError,
    JSONRPCRequest,
    Notification,
    ServerNotification,
)
from mcp.types.version import MODERN_PROTOCOL_VERSIONS

logger = logging.getLogger(__name__)

CHANNEL_CAPABILITY: Final = "claude/channel"
CHANNEL_METHOD: Final = "notifications/claude/channel"

type OnSent = Callable[[], None]


class PushSession(Protocol):
    """The part of the MCP session a push needs (a ServerSession, or a test's)."""

    async def send_notification(self, notification: ServerNotification) -> None:
        """Write one notification to the client."""
        ...


class ChannelNotification(
    Notification[dict[str, Any], Literal["notifications/claude/channel"]]
):
    """Claude Code renders this vendor notification as a ``<channel>`` turn."""

    method: Literal["notifications/claude/channel"] = CHANNEL_METHOD


class Channel:
    """Holds pushes until Claude Code is ready, then writes them in order."""

    _session: PushSession | None
    _pending: deque[tuple[str, dict[str, str], OnSent | None]]
    _lock: asyncio.Lock
    _flusher: asyncio.Task[None] | None

    def __init__(self) -> None:
        """Nothing attached yet."""
        self._session = None
        self._pending = deque()
        self._lock = asyncio.Lock()
        self._flusher = None

    @property
    def attached(self) -> bool:
        """Whether a Claude Code session receives pushes."""
        return self._session is not None

    async def middleware(
        self, ctx: ServerRequestContext[Any, Any], call_next: CallNext
    ) -> HandlerResult:
        """Advertise the channel and attach once the client is ready.

        Handshake era: advertise on ``initialize``, attach on
        ``notifications/initialized``. 2026-07-28 has no handshake: advertise on
        ``server/discover`` and attach on the first request after it.
        """
        result = await call_next(ctx)
        if ctx.method in ("initialize", "server/discover"):
            return _advertise(result)
        if ctx.method == "notifications/initialized" or (
            self._session is None and ctx.protocol_version in MODERN_PROTOCOL_VERSIONS
        ):
            self.attach(ctx.session)
        return result

    def attach(self, session: PushSession) -> None:
        """Start pushing on ``session``; what was held goes out first, in order."""
        self._session = session
        self._flusher = asyncio.get_running_loop().create_task(self._flush())
        logger.info("Channel attached")

    async def push(
        self, content: str, meta: dict[str, str], on_sent: OnSent | None = None
    ) -> None:
        """Push one turn; ``on_sent`` runs once it is written (never if it isn't)."""
        self._pending.append((content, meta, on_sent))
        if self._session is not None:
            await self._flush()

    async def _flush(self) -> None:
        async with self._lock:
            while self._pending and self._session is not None:
                content, meta, on_sent = self._pending[0]
                if not await self._write(self._session, content, meta):
                    return
                self._pending.popleft()
                if on_sent is not None:
                    on_sent()

    async def _write(
        self, session: PushSession, content: str, meta: dict[str, str]
    ) -> bool:
        notification = ChannelNotification(
            method=CHANNEL_METHOD, params={"content": content, "meta": meta}
        )
        try:
            # The typed union has no vendor notifications; the session only needs a
            # model with method and params.
            await session.send_notification(cast("ServerNotification", notification))
        except Exception:
            # Not written, so the position doesn't move: it is replayed on reconnect.
            logger.warning("Could not push to Claude Code", exc_info=True)
            return False
        return True


def _advertise(result: HandlerResult) -> HandlerResult:
    if isinstance(result, InitializeResult | DiscoverResult):
        caps = result.capabilities
        experimental = {**(caps.experimental or {}), CHANNEL_CAPABILITY: {}}
        return result.model_copy(
            update={
                "capabilities": caps.model_copy(update={"experimental": experimental})
            }
        )
    if isinstance(result, dict):
        caps_dict = result.setdefault("capabilities", {})
        caps_dict.setdefault("experimental", {})[CHANNEL_CAPABILITY] = {}
    return result


class ChannelMCPServer(MCPServer):
    """An MCPServer that serves stdio in the handshake era, with a background service.

    ``background`` runs next to the server for its whole life (the bridge stream,
    the batches) and is cancelled when stdin closes.
    """

    background: Callable[[], Awaitable[None]] | None = None

    async def run_stdio_async(self) -> None:
        """Run over stdio, declining the modern opening probe."""
        async with stdio_server() as (read_stream, write_stream):
            send, receive = anyio.create_memory_object_stream[
                SessionMessage | Exception
            ](0)

            async def pump() -> None:
                opened = False
                async with send:
                    async for item in read_stream:
                        request = _request_of(item)
                        if request is not None and not opened:
                            opened = request.method != "server/discover"
                            if not opened:
                                await write_stream.send(_method_not_found(request))
                                continue
                        await send.send(item)

            async with anyio.create_task_group() as tg:
                tg.start_soon(pump)
                if self.background is not None:
                    tg.start_soon(_guarded, self.background)
                lowlevel = self._lowlevel_server
                await lowlevel.run(
                    receive, write_stream, lowlevel.create_initialization_options()
                )
                tg.cancel_scope.cancel()


async def _guarded(background: Callable[[], Awaitable[None]]) -> None:
    # The MCP server must outlive a crashed service: tools then say what broke.
    try:
        await background()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("channel service crashed")


def _request_of(item: SessionMessage | Exception) -> JSONRPCRequest | None:
    if isinstance(item, SessionMessage) and isinstance(item.message, JSONRPCRequest):
        return item.message
    return None


def _method_not_found(request: JSONRPCRequest) -> SessionMessage:
    error = ErrorData(code=METHOD_NOT_FOUND, message="Method not found")
    return SessionMessage(JSONRPCError(jsonrpc="2.0", id=request.id, error=error))
