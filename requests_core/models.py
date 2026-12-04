"""`requests_core.models`: Response, Request and the error classes."""
from ._response import CHARSET_RE, Request, Response
from json import loads
from . import HTTPError, HTTPStatusError, ResponseError, RequestException
from ._cookies import Cookies
from ._curl_compat import Curl
from ._exceptions import CurlCffiWarning
from ._structures import Headers

STREAM_END = object()
"""The marker curl_cffi uses to end a streaming queue."""


def clear_queue(q: object) -> None:
    """Drain a queue-shaped object without raising."""
    try:
        while True:
            q.get_nowait()  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - empty or not a queue
        return


__all__ = ["Response", "Request", "RequestException", "HTTPError", "HTTPStatusError",
           "ResponseError", "STREAM_END", "CHARSET_RE", "clear_queue"]
