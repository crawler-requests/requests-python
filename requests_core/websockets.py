"""`requests_core.websockets`: scalar WebSocket names (curl_cffi's submodule)."""
from ._websockets import (AsyncWebSocket, CurlWsFlag, WebSocketClosed, WebSocketError,
                          WebSocketRetryStrategy, WebSocketTimeout, WsCloseCode)

__all__ = ["AsyncWebSocket", "CurlWsFlag", "WebSocketClosed", "WebSocketError",
           "WebSocketRetryStrategy", "WebSocketTimeout", "WsCloseCode"]
