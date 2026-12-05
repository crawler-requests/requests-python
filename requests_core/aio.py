"""``requests_core.aio``: curl_cffi's asyncio helpers and multi-handle constants.

curl_cffi drives libcurl's ``curl_multi`` API from an event loop; this package's
engine is synchronous, so :class:`AsyncCurl` is a bookkeeping object with the
same surface. The ``CURL_*`` constants a caller passes to those methods are
libcurl's own numbers.
"""
from __future__ import annotations

from typing import Any

from ._curl_compat import AsyncCurl, Curl, ffi
from ._const import CurlECode, CurlMOpt
from ._exceptions import CurlCffiWarning, CurlError
from .curl import DEFAULT_CACERT

# ``CURLMSG_*``: the message type curl_multi_info_read reports.
CURLMSG_DONE = 1

# ``CURLPIPE_*``: multi-handle pipelining modes.
CURLPIPE_NOTHING = 0
CURLPIPE_HTTP1 = 1
CURLPIPE_MULTIPLEX = 2

# ``CURL_CSELECT_*``: curl_multi_socket_action readiness bits.
CURL_CSELECT_IN = 1
CURL_CSELECT_OUT = 2
CURL_CSELECT_ERR = 4

# ``CURL_POLL_*``: the socket callback's event kinds.
CURL_POLL_NONE = 0
CURL_POLL_IN = 1
CURL_POLL_OUT = 2
CURL_POLL_INOUT = 3
CURL_POLL_REMOVE = 4

# ``CURL_SOCKET_BAD``: a failed/closed socket descriptor.
CURL_SOCKET_BAD = -1
CURL_SOCKET_TIMEOUT = -1


def socket_function(curl: Any, sockfd: int, what: int, clientp: Any, data: Any) -> int:
    """curl_cffi's C socket callback. The engine has its own runtime and never
    calls it; it returns 0 (keep going) so a caller can install it harmlessly."""
    return 0


def timer_function(curlm: Any, timeout_ms: int, clientp: Any) -> int:
    """curl_cffi's C timer callback; see :func:`socket_function`."""
    return 0

# The selector helper curl_cffi's event loop uses.
from ._websockets import get_selector  # noqa: E402,F401

__all__ = [
    "AsyncCurl", "CURLMSG_DONE", "CURLPIPE_HTTP1", "CURLPIPE_MULTIPLEX",
    "CURLPIPE_NOTHING", "CURL_CSELECT_ERR", "CURL_CSELECT_IN", "CURL_CSELECT_OUT",
    "CURL_POLL_IN", "CURL_POLL_INOUT", "CURL_POLL_NONE", "CURL_POLL_OUT",
    "CURL_POLL_REMOVE", "CURL_SOCKET_BAD", "CURL_SOCKET_TIMEOUT", "get_selector",
    "socket_function", "timer_function",
]
