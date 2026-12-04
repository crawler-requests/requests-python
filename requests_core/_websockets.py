"""WebSocket error, close-code and frame-flag names, matching curl_cffi's module.

``WebSocket`` itself lives in the package (it drives the native handle); this
module holds what curl_cffi's ``requests.websockets`` module exports: the two
exception names, ``WsCloseCode``, ``CurlWsFlag`` and ``WebSocketRetryStrategy``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

from ._exceptions import RequestException, Timeout


class WebSocketError(RequestException):
    """Any WebSocket failure."""


class WebSocketClosed(WebSocketError):
    """The socket was closed while a call expected it open."""


class WebSocketTimeout(WebSocketError, Timeout):
    """A receive waited longer than the timeout."""


class WsCloseCode(IntEnum):
    """RFC 6455 close codes (curl_cffi's ``WsCloseCode``)."""

    OK = 1000
    GOING_AWAY = 1001
    PROTOCOL_ERROR = 1002
    UNSUPPORTED_DATA = 1003
    UNKNOWN = 1005
    ABNORMAL_CLOSURE = 1006
    INVALID_DATA = 1007
    POLICY_VIOLATION = 1008
    MESSAGE_TOO_BIG = 1009
    MANDATORY_EXTENSION = 1010
    INTERNAL_ERROR = 1011
    SERVICE_RESTART = 1012
    TRY_AGAIN_LATER = 1013
    BAD_GATEWAY = 1014
    TLS_HANDSHAKE = 1015
    UNAUTHORIZED = 3000
    FORBIDDEN = 3003
    TIMEOUT = 3008

    # The old spellings this package used before switching to curl_cffi's
    # names; kept as aliases so an existing caller still resolves.
    INVALID_PAYLOAD = 1007
    INTERNAL_SERVER_ERROR = 1011


class CurlWsFlag(IntEnum):
    """curl's CURLWS_* frame flags (the same bit positions libcurl uses)."""

    TEXT = 1 << 0
    BINARY = 1 << 1
    CONT = 1 << 2
    CLOSE = 1 << 3
    PING = 1 << 4
    OFFSET = 1 << 5
    PONG = 1 << 4  # a pong is a ping flag in libcurl's frame API


@dataclass
class WebSocketRetryStrategy:
    """curl_cffi's receive-retry policy.

    ``retry`` enables it, ``delay`` is the base of the exponential backoff with
    ±10% jitter, ``count`` caps the attempts, and ``codes`` names the curl
    error codes worth retrying (``RECV_ERROR`` by default).
    """

    retry: bool = False
    delay: float = 0.3
    count: int = 3
    codes: set[Any] = field(default_factory=lambda: {8})  # CurlECode.RECV_ERROR


class AsyncWebSocket:
    """curl_cffi's callback-free async socket wrapper.

    The engine has no async socket, so every call runs on a worker thread; the
    surface matches what curl_cffi's ``AsyncWebSocket`` exposes for the common
    calls.
    """

    def __init__(self, session: Any = None, curl: Any = None, *,
                 autoclose: bool = True, debug: bool = False,
                 recv_queue_size: int = 32, send_queue_size: int = 16,
                 max_send_batch_size: int = 32, coalesce_frames: bool = False,
                 ws_retry: Any = None, recv_time_slice: float = 0.005,
                 send_time_slice: float = 0.001, max_message_size: int = 4194304,
                 drain_on_error: bool = False, block_on_recv_queue_full: bool = True) -> None:
        """curl_cffi's ``AsyncWebSocket(session, curl, ...)``.

        The engine has no async socket: ``curl`` here is the already-open sync
        socket (this package's :class:`WebSocket`), and every call runs on a
        worker thread. The queue and timing knobs are accepted and recorded so
        a caller can inspect them, but there is no queue to size.
        """
        # `AsyncWebSocket(socket)` is this package's original one-argument
        # form; curl_cffi passes `(session, curl)`. A lone argument whose
        # second is absent is the socket itself.
        self._socket = curl if curl is not None else session
        self.session = session if curl is not None else None
        self.ws_retry = ws_retry
        self.autoclose = autoclose
        self.debug = debug
        self.recv_queue_size = recv_queue_size
        self.send_queue_size = send_queue_size
        self.max_send_batch_size = max_send_batch_size
        self.coalesce_frames = coalesce_frames
        self.ws_retry = ws_retry
        self.recv_time_slice = recv_time_slice
        self.send_time_slice = send_time_slice
        self.max_message_size = max_message_size
        self.drain_on_error = drain_on_error
        self.block_on_recv_queue_full = block_on_recv_queue_full

    # Class-level defaults, so `dir(AsyncWebSocket)` carries the same names
    # curl_cffi's class does before an instance exists.
    autoclose: bool = True
    debug: bool = False
    drain_on_error: bool = False
    send_queue_size: int = 16
    recv_queue_size: int = 32
    ws_retry: object = None
    session: object = None

    async def _off(self, fn, *args) -> Any:
        import asyncio

        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, fn, *args)

    async def recv(self, timeout: Any = None) -> Any:
        return await self._off(self._socket.recv)

    async def recv_fragment(self, timeout: Any = None) -> Any:
        return await self._off(self._socket.recv_fragment)

    async def recv_json(self, loads: Any = None, timeout: Any = None) -> object:
        return await self._off(self._socket.recv_json, loads)

    async def recv_str(self, timeout: Any = None) -> Any:
        return await self._off(self._socket.recv_str)

    def __getattr__(self, name):
        return getattr(self._socket, name)

    # -- the rest of curl_cffi's AsyncWebSocket surface ---------------------
    async def send_str(self, payload: str, timeout: Any = None) -> Any:
        return await self._off(self._socket.send_str, payload)

    async def send_bytes(self, payload: bytes, timeout: Any = None) -> Any:
        return await self._off(self._socket.send_bytes, payload)

    send_binary = send_bytes

    async def send_json(self, payload: Any, dumps: Any = None, timeout: Any = None) -> Any:
        return await self._off(self._socket.send_json, payload, dumps)

    async def ping(self, payload: Any = b"", timeout: Any = None) -> Any:
        return await self._off(self._socket.ping, payload)

    async def send(self, payload: Any, flags: Any = None, timeout: Any = None) -> Any:
        return await self._off(self._socket.send, payload, flags)

    @property
    def closed(self) -> bool:
        return self._socket.closed

    @property
    def close_code(self) -> int:
        return self._socket.close_code

    @property
    def close_reason(self) -> str:
        return self._socket.close_reason

    def is_alive(self) -> bool:
        return self._socket.is_alive()

    @property
    def curl(self) -> object:
        return self._socket

    def terminate(self) -> None:
        self._socket.close()



    @property
    def loop(self):
        import asyncio

        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            return None



    async def flush(self, timeout: Any = None) -> None:
        return None

    async def close(self, code: int = 1000, message: str = "", timeout: Any = None) -> None:
        await self._off(self._socket.close, code, message)


# -- names curl_cffi's requests.websockets module also exposes ----------------
from typing import Literal  # noqa: E402

CURL_SOCKET_BAD = -1
EventTypeLiteral = Literal["open", "close", "data", "message", "error"]


class BaseWebSocket:
    """curl_cffi's shared socket base: the close/state attributes both concrete
    sockets carry. It is a plain mixin here (the engine has one socket kind)."""

    autoclose: bool = True
    debug: bool = False

    @property
    def closed(self) -> bool:
        return getattr(self, "_closed", False)

    @property
    def close_code(self) -> Any:
        return getattr(self, "_close_code", None)

    @property
    def close_reason(self) -> Any:
        return getattr(self, "_close_reason", None)

    @property
    def curl(self) -> Any:
        return getattr(self, "_handle", None)

    def terminate(self) -> None:
        close = getattr(self, "close", None)
        if callable(close):
            close()


class AsyncWebSocketContext:
    """curl_cffi's awaitable wrapper for ``AsyncSession.ws_connect``."""

    def __init__(self, coro: Any) -> None:
        self._coro = coro

    def __await__(self) -> Any:
        return self._coro.__await__()

    async def __aenter__(self) -> Any:
        return await self._coro

    async def __aexit__(self, *_exc: Any) -> None:
        socket = await self._coro
        close = getattr(socket, "close", None)
        if callable(close):
            result = close()
            import asyncio

            if asyncio.iscoroutine(result):
                await result


def get_selector() -> Any:
    """curl_cffi's default-selector helper; the engine has its own runtime."""
    import selectors

    return selectors.DefaultSelector()

from json import dumps as json_dumps  # noqa: E402
from json import loads as json_loads  # noqa: E402
from functools import partial as _partial  # noqa: E402

dumps_partial = _partial(json_dumps, separators=(",", ":"))

