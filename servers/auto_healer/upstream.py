"""Supervised connection to the upstream stdio MCP server.

The connection lives in one long-running *supervisor task* (started in the proxy lifespan),
because anyio task groups and cancel scopes inside `stdio_client` / `ClientSession` must be
entered and exited by the same task. Request handlers never touch the transport directly:
they read `Upstream.session` and, when the upstream has died, call `Upstream.restart()`,
which signals the supervisor and waits for the new session.

Liveness: the supervisor pumps upstream messages through its own memory stream, so it sees
EOF (the upstream process exited) the moment it happens and marks the connection `dead`.
That lets the proxy tell the two failure cases apart:

* died while idle -> nothing was sent yet; restart first, then forward the call normally.
* died mid-call   -> the call may have partially run; restart, but do not replay it.

Upstream `notifications/*/list_changed` are surfaced through `on_list_changed`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import anyio
import mcp_types as types
from anyio.streams.memory import MemoryObjectSendStream
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.session import IncomingMessage
from mcp.shared._stream_protocols import ReadStream
from mcp.shared.message import SessionMessage

from shared.log import get_logger

log = get_logger("auto_healer.upstream")

ListChangedKind = str  # "tools" | "resources" | "prompts"
_LIST_CHANGED: dict[type, ListChangedKind] = {
    types.ToolListChangedNotification: "tools",
    types.ResourceListChangedNotification: "resources",
    types.PromptListChangedNotification: "prompts",
}


class UpstreamUnavailable(RuntimeError):
    """The upstream server is not connected and could not be (re)started."""


class Upstream:
    """Owns the upstream process + `ClientSession` and restarts them on request."""

    def __init__(
        self,
        params: StdioServerParameters,
        client_info: types.Implementation,
        on_list_changed: Callable[[ListChangedKind], Awaitable[None]] | None = None,
        restart_timeout_s: float = 30.0,
    ) -> None:
        self.params = params
        self.client_info = client_info
        self.on_list_changed = on_list_changed
        self.restart_timeout_s = restart_timeout_s
        self.session: ClientSession | None = None
        self.init: types.InitializeResult | None = None
        self.dead = True
        self.generation = 0  # increments on every successful connect
        self.restarts = 0
        self.last_error: str | None = None
        self._attempt_done = anyio.Event()  # set (and replaced) whenever a connect attempt ends
        self._restart_requested = anyio.Event()

    # ------------------------------------------------------------------ supervisor task
    async def run(
        self, *, task_status: anyio.abc.TaskStatus[None] = anyio.TASK_STATUS_IGNORED
    ) -> None:
        """Connect, then reconnect each time a restart is requested. Runs until cancelled.

        The first connect failure is raised (so the proxy fails fast with a clear error);
        later failures are logged and retried on the next restart request.
        """
        started = False
        while True:
            try:
                await self._connect_and_hold(task_status if not started else None)
                started = True
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                if not started:
                    raise
                log.error("upstream restart failed: %s", self.last_error)
                self._finish_attempt()
                await self._restart_requested.wait()
            finally:
                self.session = None
                self.dead = True
                self._restart_requested = anyio.Event()

    async def _connect_and_hold(self, task_status: anyio.abc.TaskStatus[None] | None) -> None:
        async with stdio_client(self.params) as (read, write):
            send, recv = anyio.create_memory_object_stream[SessionMessage | Exception](16)
            async with anyio.create_task_group() as tg:
                tg.start_soon(self._pump, read, send)
                async with ClientSession(
                    recv, write, client_info=self.client_info, message_handler=self._on_message
                ) as session:
                    self.init = await session.initialize()
                    self.session = session
                    self.dead = False
                    self.generation += 1
                    self._finish_attempt()
                    if task_status is not None:
                        task_status.started()
                    else:
                        log.warning("upstream restarted (generation %d)", self.generation)
                    await self._restart_requested.wait()
                tg.cancel_scope.cancel()

    def _finish_attempt(self) -> None:
        done, self._attempt_done = self._attempt_done, anyio.Event()
        done.set()

    async def _pump(
        self,
        read: ReadStream[SessionMessage | Exception],
        send: MemoryObjectSendStream[SessionMessage | Exception],
    ) -> None:
        try:
            async with send:
                async for message in read:
                    await send.send(message)
        except (anyio.BrokenResourceError, anyio.ClosedResourceError):
            pass
        finally:
            if not self.dead:
                log.warning("upstream closed its stdout (process exited?)")
            self.dead = True

    async def _on_message(self, message: IncomingMessage) -> None:
        kind = _LIST_CHANGED.get(type(message))
        if kind and self.on_list_changed is not None:
            await self.on_list_changed(kind)

    # ------------------------------------------------------------------ handler API
    def require_session(self) -> ClientSession:
        """The live session, or raise UpstreamUnavailable."""
        if self.session is None or self.dead:
            raise UpstreamUnavailable(self.last_error or "upstream is not connected")
        return self.session

    async def restart(self) -> ClientSession:
        """Restart the upstream process and wait for the new session (bounded by a timeout)."""
        attempt = self._attempt_done
        self.restarts += 1
        self._restart_requested.set()
        try:
            with anyio.fail_after(self.restart_timeout_s):
                await attempt.wait()
        except TimeoutError as exc:
            raise UpstreamUnavailable(
                f"upstream did not restart within {self.restart_timeout_s:.0f}s"
            ) from exc
        return self.require_session()
