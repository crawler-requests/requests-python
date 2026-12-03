"""The typing aliases curl_cffi's module exports, so `from ... import X` works."""
from __future__ import annotations

from typing import Any, Callable, Iterable, Literal, Mapping, Optional, Sequence, TypedDict, Union, Unpack

from ._cookies import Cookies
from ._structures import CaseInsensitiveDict

HeaderTypes = Union[Mapping[str, Any], Iterable[Sequence[str]], CaseInsensitiveDict, None]
CookieTypes = Union[Cookies, Mapping[str, str], Iterable[Sequence[str], None]] if False else Any  # noqa: E501
ProxySpec = Union[str, Mapping[str, str], None]
Request = Any
RequestParams = dict
SessionRequestParams = dict
ThreadType = Any
BrowserTypeLiteral = Literal[
    "chrome", "chrome_android", "firefox", "safari", "safari_ios", "edge", "tor",
]
BrowserType = BrowserTypeLiteral

HttpMethod = Literal["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD", "TRACE", "PATCH", "QUERY"]


def _not_set():
    """The sentinel's definition lives in the package; re-exported for `utils`."""
    from . import NOT_SET as sentinel
    return sentinel


TYPE_CHECKING = False
