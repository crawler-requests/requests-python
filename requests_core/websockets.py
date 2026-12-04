"""`requests_core.websockets`: scalar WebSocket names (curl_cffi's submodule)."""
from ._websockets import (AsyncWebSocket, AsyncWebSocketContext, BaseWebSocket,
                          CURL_SOCKET_BAD, CurlWsFlag, EventTypeLiteral, dumps_partial,
                          get_selector, json_dumps, json_loads, WebSocketClosed,
                          WebSocketError, WebSocketRetryStrategy, WebSocketTimeout,
                          WsCloseCode)

__all__ = ["AsyncWebSocket", "AsyncWebSocketContext", "BaseWebSocket", "CURL_SOCKET_BAD",
           "CurlWsFlag", "EventTypeLiteral", "dumps_partial", "get_selector",
           "json_dumps", "json_loads", "WebSocketClosed", "WebSocketError",
           "WebSocketRetryStrategy", "WebSocketTimeout", "WsCloseCode"]
