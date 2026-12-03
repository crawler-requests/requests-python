"""WebSocket error and close-code names, matching curl_cffi's module."""
from __future__ import annotations

from ._exceptions import RequestException


class WebSocketError(RequestException):
    """Any WebSocket failure."""


class WebSocketClosed(WebSocketError):
    """The socket was closed while a call expected it open."""


class WebSocketTimeout(WebSocketError):
    """A receive waited longer than the timeout."""


class WsCloseCode:
    """RFC 6455 close codes (curl_cffi's ``WsCloseCode``)."""

    OK = 1000
    GOING_AWAY = 1001
    PROTOCOL_ERROR = 1002
    UNSUPPORTED_DATA = 1003
    ABNORMAL_CLOSURE = 1006
    INVALID_PAYLOAD = 1007
    POLICY_VIOLATION = 1008
    MESSAGE_TOO_BIG = 1009
    MANDATORY_EXTENSION = 1010
    INTERNAL_SERVER_ERROR = 1011
    SERVICE_RESTART = 1012
    TRY_AGAIN_LATER = 1013
    BAD_GATEWAY = 1014
    TLS_HANDSHAKE = 1015


class CurlWsFlag:
    """curl's CURLWS_* frame flags."""

    TEXT = 0x01
    BINARY = 0x02
    PONG = 0x04


class WebSocketRetryStrategy:
    """Retry knobs for a dropped connection (mirrors curl_cffi's dataclass)."""

    def __init__(self, max_retries: int = 0, delay: float = 0, backoff: float = 0,
                 jitter: float = 0) -> None:
        self.max_retries = max_retries
        self.delay = delay
        self.backoff = backoff
        self.jitter = jitter


class AsyncWebSocket:
    """curl_cffi's callback-free async socket wrapper.

    The engine has no async socket, so ``recv`` runs on a thread; the surface
    matches what curl_cffi's ``AsyncWebSocket`` exposes for the common calls.
    """

    def __init__(self, socket: object) -> None:
        self._socket = socket

    async def recv(self, timeout: Any = None) -> str | bytes:
        import asyncio
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._socket.recv_str)

    async def recv_json(self, loads: Any = None, timeout: Any = None) -> object:
        import asyncio
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._socket.recv_json)

    def __getattr__(self, name):
        return getattr(self._socket, name)

    # -- the rest of curl_cffi's AsyncWebSocket surface ---------------------
    # `recv_str` and the send flavours are sync on the wrapped socket, so an
    # async caller awaits an off-thread call rather than a separate protocol.
    async def recv_str(self, timeout: Any = None) -> str | None:
        import asyncio
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._socket.recv_str)

    async def send_str(self, payload: str, timeout: Any = None) -> None:
        import asyncio
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._socket.send_str, payload)

    async def send_bytes(self, payload: bytes, timeout: Any = None) -> None:
        import asyncio
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._socket.send_bytes, payload)

    send_binary = send_bytes

    async def send_json(self, payload, dumps: Any = None, timeout: Any = None) -> None:
        import asyncio
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._socket.send_json, payload)

    async def ping(self, payload: bytes = b"", timeout: Any = None) -> None:
        import asyncio
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._socket.ping, payload)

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

    # Accepted for signature parity; the engine has no queue or debug log.
    autoclose: bool = True
    debug: bool = False
    drain_on_error: bool = False
    send_queue_size: int = 0
    ws_retry: object = None

    @property
    def loop(self):
        import asyncio
        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            return None

    @property
    def session(self):
        return None

    async def flush(self, timeout: Any = None) -> None:
        return None

    async def send(self, payload: str | bytes, flags: Any = None, timeout: Any = None) -> None:
        import asyncio
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._socket.send, payload)

    async def close(self, code: int = 1000, message: str = "", timeout: Any = None) -> None:
        import asyncio
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._socket.close)
