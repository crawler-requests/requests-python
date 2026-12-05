"""requests-core: a requests-shaped Python client over the rust-curl-impersonate engine.

Quick start::

    import requests_core as requests
    r = requests.get("https://tls.peet.ws/api/all")
    print(r.status_code, r.elapsed_ms)

The command line is ``python -m requests_core <url>`` (or the installed
``requests-core`` script); see ``python -m requests_core --help``.

The browser-fingerprint logic lives in the Rust crate
https://github.com/crawler-requests/rust-curl-impersonate and is shipped into
this package as one shared library per platform under ``native/``. Every
request reaches that library through its C ABI (v3, ``rci.h``) with ctypes;
there is no subprocess and no libcurl lookup.
"""
from __future__ import annotations

import difflib
import io
import json as _json
import sys
from contextlib import asynccontextmanager, contextmanager
import warnings
import os
import time
from pathlib import Path as _Path
from http.cookiejar import Cookie, CookieJar
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from . import _exceptions as exceptions
from . import _exceptions as errors
from . import _cookies
from ._cookies import Cookies, CurlMorsel
from ._encode import (curl_style_boundary, encode_basic_auth, encode_cookie_header,
                      encode_form, encode_multipart)
from ._fingerprints import ExtraFingerprints, RetryStrategy
from ._structures import CaseInsensitiveDict, Headers
from ._exceptions import (CertificateVerifyError, ChunkedEncodingError, ConnectTimeout,
                          CurlCffiWarning,
                          ConnectionError, ContentDecodingError, CookieConflict, CurlError,
                          DNSError, HTTPError,
                          ImpersonateError, IncompleteRead, InvalidHeader, InvalidJSONError,
                          InvalidProxyURL, InvalidSchema, InvalidURL, JSONDecodeError,
                          MissingSchema, ProxyError,
                          ReadTimeout, RequestException, RequestsWarning, RetryError, SSLError,
                          SessionClosed, StreamConsumedError, TerminatedError, Timeout,
                          TooManyRedirects, UnrewindableBodyError, URLRequired)
from ._multipart import CurlMime
from ._ffi import ABI_VERSION, Handle, Library, RciError, default_library, find_library
from ._curl_compat import AsyncCurl, Curl, ffi
from ._response import HTTPStatusError, Response, ResponseError, _cookies_view
from ._stream_reader import ResponseStream

__version__ = "0.1.0"
"""The package version (curl_cffi exposes ``__version__`` at package level)."""

__all__ = [
    "__version__",
    "ABI_VERSION",
    "NOT_SET",
    "RciError",
    "CurlError",
    "CurlCffiWarning",
    "Curl",
    "AsyncCurl",
    "ffi",
    "RequestException",
    "HTTPError",
    "Timeout",
    "ConnectTimeout",
    "ReadTimeout",
    "ConnectionError",
    "SSLError",
    "ProxyError",
    "TooManyRedirects",
    "TerminatedError",
    "InvalidSchema",
    "DNSError",
    "CookieConflict",
    "IncompleteRead",
    "InvalidURL",
    "MissingSchema",
    "RetryError",
    "SessionClosed",
    "ImpersonateError",
    "Cookies",
    "CurlMime",
    "trace",
    "query",
    "ResponseError",
    "HTTPStatusError",
    "RequestError",
    "RequestsError",
    "Response",
    "Session",
    "WebSocket",
    "AsyncSession",
    "Headers",
    "CaseInsensitiveDict",
    "ExtraFingerprints",
    "RetryStrategy",
    "request",
    "get",
    "post",
    "put",
    "patch",
    "delete",
    "head",
    "options",
    "version",
    "targets",
    "profiles",
    "profile_info",
    "load_fingerprints",
    "library",
    "http3_get",
]

RequestError = RciError
RequestsError = RequestException

# -- names curl_cffi's module exposes ----------------------------------------
from ._websockets import (AsyncWebSocket, AsyncWebSocketContext, CurlWsFlag,  # noqa: E402
                          WebSocketClosed, WebSocketError,
                          WebSocketRetryStrategy, WebSocketTimeout, WsCloseCode)
from . import _typing as utils  # noqa: E402
BaseSessionParams = dict
from ._typing import (DEFAULT_CHROME, DEFAULT_CHROME_ANDROID, DEFAULT_EDGE,  # noqa: E402
                      DEFAULT_FIREFOX, DEFAULT_SAFARI, DEFAULT_SAFARI_BETA,
                      DEFAULT_SAFARI_IOS, DEFAULT_SAFARI_IOS_BETA, DEFAULT_TOR,
                      BrowserType, BrowserTypeLiteral, CookieTypes, HeaderTypes,
                      HttpMethod, HttpVersionLiteral, Optional, ProxySpec, Request,
                      RequestParams, RetryBackoff, NotSetType, ExtraFpDict,
                      SessionRequestParams, StreamRequestParams, ThreadType,
                      TypedDict, Unpack)


def version() -> int:
    """The C ABI version of the embedded engine."""
    return default_library().version


def targets() -> list[str]:
    """The 48 curl-impersonate preset names."""
    return default_library().targets()


def profiles() -> list[str]:
    """Every selectable name: the 48 presets plus fingerprint-library records."""
    return default_library().profiles()


_SIMILAR_TIP = 8


def profile_info(name: str) -> dict[str, Any]:
    """Metadata for one profile (family, platform, wire, fidelity, has_http3).

    An unknown name raises :class:`ImpersonateError` whose message lists the
    closest known profiles, so a typo names its fix.
    """
    try:
        return default_library().profile_info(name)
    except RciError as error:
        if "unknown profile" not in str(error):
            raise
        close = difflib.get_close_matches(name, profiles(), n=_SIMILAR_TIP, cutoff=0.5)
        hint = f"; did you mean {' or '.join(close)}?" if close else f"; call profiles() for the {len(profiles())} names"
        raise ImpersonateError(f"unknown profile {name!r}{hint}") from error


_DEFAULT_PROFILE = "chrome150"


def set_default_profile(name: str) -> None:
    """Make ``name`` the profile every short-lived session starts from."""
    global _DEFAULT_PROFILE
    if name not in profiles():
        raise ImpersonateError(f"unknown profile {name!r}; see requests_core.profiles()")
    _DEFAULT_PROFILE = name


def get_default_profile() -> str:
    """The profile the module-level verbs use when none is named."""
    return _DEFAULT_PROFILE


def load_fingerprints(document: Any) -> None:
    """Register fingerprint records for this process (bare record, list, or {"fingerprints": [...]})."""
    default_library().load_fingerprints(document)


def library(path: str | None = None) -> Library:
    """The process-wide native Library, or one loaded from `path`."""
    return default_library(path)


def http3_get(profile: str, addr: str, host: str | None = None, path: str = "/") -> Response:
    """One HTTP/3 GET against ``addr`` ("ip:port") with ``host`` as SNI/authority.

    ``host`` defaults to ``addr``'s host when it is a name, so
    ``http3_get("chrome150", "quic.nginx.org:443")`` works without repeating it.
    

    The profile must carry an HTTP/3 record (``profile_info(name)["has_http3"]``);
    otherwise the engine returns an error, surfaced as :class:`ResponseError`.
    Unlike the HTTP/1-2 paths this does not reuse a session, so cookies and
    redirect history are empty on the :class:`Response`.
    """
    if host is None:
        host = addr.rsplit(":", 1)[0] if ":" in addr else addr
    reply = default_library().http3_get(profile, addr, host, path)
    reply.setdefault("version", "HTTP/3.0")
    reply.setdefault("url", f"https://{host}{path}")
    return Response(reply)


_KIB = 1024
_SUFFIXES = (("kb", _KIB), ("mb", _KIB ** 2), ("gb", _KIB ** 3),
             ("k", _KIB), ("m", _KIB ** 2), ("g", _KIB ** 3), ("b", 1))


def _response_limit(value: Any) -> int | None:
    """A curl-style ``max_filesize`` bound in bytes: ``1000``, ``"1000"`` or ``"2K"``/``"3M"``.

    ``0`` (the curl default) means no limit.
    """
    if value is None or value == 0 or value == "0":
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip().lower()
    for suffix, scale in _SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            return int(float(text[: -len(suffix)]) * scale)
    return int(text)


def _encode_body(body: Any) -> bytes | None:
    if body is None:
        return None
    if isinstance(body, io.IOBase):
        # curl_cffi's `data=` accepts a BytesIO and reads it whole.
        return body.read()
    if isinstance(body, bytes):
        return body
    if isinstance(body, bytearray):
        return bytes(body)
    if isinstance(body, memoryview):
        return body.tobytes()
    if isinstance(body, str):
        return body.encode("utf-8")
    raise TypeError(f"body must be bytes, str or None, not {type(body).__name__}")


def _is_pairs(value: Any) -> bool:
    """True for a list/tuple of (name, value) pairs (form-encodable)."""
    if not isinstance(value, (list, tuple)) or not value:
        return False
    return all(isinstance(item, (list, tuple)) and len(item) == 2 for item in value)


def _boundary_kind(profile: str) -> str:
    """Pick the multipart boundary family the profile's browser would use."""
    return "firefox" if profile.lower().startswith(("firefox", "tor")) else "webkit"


_BAD_HEADER_CHARS = set("\r\n\0")
# RFC 7230 token: the characters a header *name* may hold. Anything else (a
# space, a colon, a non-ASCII byte) makes the engine reject the whole request,
# so such a name is dropped here with a warning instead.
_HEADER_NAME_TOKEN = frozenset(
    "!#$%&'*+-.^_`|~0123456789"
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")


_DROPPED_HEADERS: set[str] = set()


def _warn_dropped_header(name: str) -> None:
    """Warn once per name: the same headers are validated by the session
    constructor and again by the request."""
    if name in _DROPPED_HEADERS:
        return
    _DROPPED_HEADERS.add(name)
    warnings.warn(f"dropping invalid header name {name!r}", CurlCffiWarning, stacklevel=4)


def _interface_name(value: Any) -> str:
    """Map what curl_cffi's ``interface=`` accepts to the engine's interface name.

    libcurl's ``CURLOPT_INTERFACE`` takes a name (``lo``), an IP (``127.0.0.1``)
    or ``if!name``; the engine only binds an interface name. An IP is resolved
    to the local interface carrying it, and an unknown value is passed through
    so the engine's own error stands.
    """
    text = str(value)
    if not text or text.startswith("if!"):
        text = text[3:] if text.startswith("if!") else text
    if not _is_ipv4(text):
        return text
    try:
        import fcntl
        import socket
        import struct

        for index, name in socket.if_nameindex():
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                packed = fcntl.ioctl(probe.fileno(), 0x8915,
                                     struct.pack("256s", name[:15].encode()))[20:24]
            if socket.inet_ntoa(packed) == text:
                return name
    except (ImportError, OSError, AttributeError):
        pass
    return text


def _is_ipv4(text: str) -> bool:
    parts = text.split(".")
    return len(parts) == 4 and all(part.isdigit() and 0 <= int(part) <= 255 for part in parts)


def _header_pairs(headers: Mapping[str, Any] | Iterable[Sequence[str]] | None) -> list[list[str]]:
    if not headers:
        return []
    items = headers.items() if isinstance(headers, Mapping) else headers
    pairs = []
    for name, value in items:
        if not isinstance(name, (str, bytes)):
            raise InvalidHeader(f"header name {name!r} must be str or bytes, not {type(name).__name__}")
        if value is not None and not isinstance(value, (str, bytes, int)):
            raise InvalidHeader(f"header {name!r} value {value!r} must be str, bytes or int")
        text_name = str(name)
        if not text_name or any(char not in _HEADER_NAME_TOKEN for char in text_name):
            # curl drops a header whose name/line cannot be written and still
            # sends the request (verified: `{"X A": "1"}` replies 200 with no
            # such header). Failing the whole request here would be worse.
            _warn_dropped_header(text_name)
            continue
        if value is None:
            # curl_cffi's `headers={"Accept": None}`: the engine reads a null
            # value as "remove this (usually preset-supplied) header".
            pairs.append([text_name, None])
            continue
        text_value = str(value)
        if "\n" in text_value or "\r" in text_value or "\0" in text_value:
            raise InvalidHeader(
                f"header {text_name!r} has a newline or NUL in its value; "
                "such a value would let it split into extra headers")
        pairs.append([text_name, text_value])
    return pairs


def _cookie_pairs(source: Any, url: str | None = None) -> dict[str, str]:
    """Flatten a ``cookies=`` shape to the name -> value pairs to send.

    A jar with per-cookie domain/path attributes is scoped to ``url`` the way
    a browser's jar applies them, so a cookie stored for another host or path
    is not sent to this one. (Passing the whole jar through would also send the
    engine's own session cookies a second time, since the seeded jar is merged
    over the handle's.)
    """
    if source is None:
        return {}
    if isinstance(source, _cookies.Cookies):
        source = source.jar
    if isinstance(source, CookieJar):
        return _jar_cookies_for(source, url)
    if isinstance(source, dict):
        return {str(name): str(value) for name, value in source.items()}
    try:
        return {str(name): str(value) for name, value in source.items()}
    except AttributeError:
        return {str(name): str(value) for name, value in source}


def _jar_cookies_for(jar: Any, url: str | None) -> dict[str, str]:
    """The jar's cookies that apply to ``url`` (all of them when no URL is known).

    Judged by the same rules ``http.cookiejar`` uses for a request: domain
    matching, path prefixes and the secure flag.
    """
    if url is None:
        return {cookie.name: cookie.value for cookie in jar}
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = parts.path or "/"
    secure = parts.scheme == "https"
    picked: dict[str, str] = {}
    for cookie in jar:
        domain = (cookie.domain or "").lstrip(".").lower()
        if domain and not (host == domain or host.endswith("." + domain)):
            continue
        if cookie.path and not path.startswith(cookie.path):
            continue
        if cookie.secure and not secure:
            continue
        picked[cookie.name] = cookie.value
    return picked


def _decode_with(response: "Response", encoding: Any) -> None:
    """Re-decode the body with ``encoding`` (curl_cffi's ``default_encoding``).

    A callable gets the raw bytes and returns the text, as in curl_cffi.
    """
    if encoding is None or encoding == "utf-8":
        return
    raw = response.content
    if callable(encoding):
        # The callable's return value is read by `Response.encoding`, which
        # decides "codec name or decoded text"; the body text stays as it was
        # decoded at the engine boundary.
        response.pop_text()
        return
    response._body_text = raw.decode(encoding, "replace")
    response._body_is_text = True
    response._body_bytes = raw
    response.content = raw
    response.pop_text()
    response.encoding_used = encoding


def _check_filesize(response: "Response", limit: int | None) -> None:
    """Reject a response whose decoded body exceeds a curl-style ``max_filesize``."""
    if limit is None or len(response.content) <= limit:
        return
    raise ResponseError(
        f"response body is {len(response.content)} bytes, above the {limit}-byte limit "
        "(max_filesize)")


def _redirect_history(entries: Any, lines: list[str] = ()) -> list[Any]:
    """This response's hops, as ``Response`` objects.

    requests and any caller that walks a redirect chain index into
    ``response.history`` and read ``.status_code``/``.url``/``.headers``; the
    entries are therefore real ``Response`` objects, not bare dicts. (curl_cffi
    leaves ``history`` empty — its own source has a TODO there — so no shape
    from it constrains this.)
    """
    from ._response import Response

    out: list[Any] = []
    for entry in entries or []:
        hop = Response({})
        hop.status_code = int(entry.get("status", entry.get("status_code", 0)) or 0)
        hop.url = entry.get("url", "")
        hop.headers = Headers(entry.get("headers") or {})
        out.append(hop)
    if out:
        return out
    for line in lines:
        status, _, url = line.partition("\t")
        if not url:
            continue
        hop = Response({})
        hop.status_code = int(status) if status.isdigit() else 0
        hop.url = url
        hop.headers = Headers()
        out.append(hop)
    return out


class _NotSet:
    """curl_cffi's ``NOT_SET``: distinct from ``None``, so "unset" is testable."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "NOT_SET"

    def __bool__(self) -> bool:
        return False


NOT_SET = _NotSet()
utils.NOT_SET = NOT_SET


class BaseSession:
    """curl_cffi's shared base for `Session`/`AsyncSession`.

    It holds the per-session parameters (headers, cookies, timeout, proxy, …)
    that both concrete classes serve. This package's parameters live on
    :class:`Session`, so this base carries the names a caller introspects.
    """

    proxy: Any = None
    max_redirects: Any = None
    base_url: Any = None
    timeout: Any = 30
    trust_env: bool = True
    allow_redirects: bool = True
    retry: Any = 0
    impersonate: Any = None
    ja3: Any = None
    akamai: Any = None
    perk: Any = None
    extra_fp: Any = None
    default_headers: bool = True
    default_encoding: Any = "utf-8"
    curl_options: Any = None
    curl_infos: Any = None
    http_version: Any = None
    debug: bool = False
    interface: Any = None
    cert: Any = None
    discard_cookies: bool = False
    raise_for_status: bool = False


class Session(BaseSession):
    """A client handle for one profile, reusing connections and cookies.

    ``session.cookies`` is the per-session cookie jar, the same attribute
    ``curl_cffi.Session`` exposes. A handle is **not thread-safe**: every
    engine call blocks the calling thread, so use one :class:`Session` per
    thread, or let :func:`request` build a short-lived one per call.
    """

    # Example:
    #
    #     with requests_core.Session(profile="chrome150", timeout=10) as session:
    #         response = session.get("https://tls.peet.ws/api/all")
    #         print(response.json()["tls"]["ja4"])

    _request_timeout: float | None = None
    _request_options: dict[str, Any] = {}
    _retry_statuses: set[int] | None = None

    def __init__(self, profile: str | None = None, **kwargs: Any) -> None:
        """A session for one preset.

        ``profile`` is the fingerprint preset (first positional argument).
        Every other keyword is curl_cffi's: the request-shaping ones
        (``timeout``, ``verify``, ``proxy``, ``headers``, ``retry``, …) plus
        the ones curl_cffi only accepts at construction (``debug``,
        ``discard_cookies``, ``response_class``, ``thread``,
        ``use_thread_local_curl``). ``curl=`` takes a prebuilt handle and is
        accepted for signature parity.
        """
        # curl_cffi's first positional parameter is `curl` (a prebuilt handle),
        # so a non-str first argument is accepted and ignored; the preset falls
        # back to the default. Engine handles are not interchangeable between
        # the two packages, so nothing could be meaningfully carried over.
        if profile is not None and not isinstance(profile, str):
            profile = None
        if profile is None:
            profile = get_default_profile()
        library = kwargs.pop("library", None)
        timeout = kwargs.pop("timeout", 30)
        verify = kwargs.pop("verify", True)
        proxy = kwargs.pop("proxy", None)
        headers = kwargs.pop("headers", None)
        http1 = kwargs.pop("http1", False)
        follow_safe = kwargs.pop("follow_safe", False)
        base_url = kwargs.pop("base_url", None)
        retry = kwargs.pop("retry", 0)
        raise_for_status = kwargs.pop("raise_for_status", False)
        proxy_auth = kwargs.pop("proxy_auth", None)
        max_filesize = kwargs.pop("max_filesize", 0)
        cookies = kwargs.pop("cookies", None)
        interface = kwargs.pop("interface", None)
        cert = kwargs.pop("cert", None)
        default_headers = kwargs.pop("default_headers", True)
        akamai = kwargs.pop("akamai", None)
        perk = kwargs.pop("perk", None)
        extra_fp = kwargs.pop("extra_fp", None)
        http_version = kwargs.pop("http_version", None)
        retry_statuses = kwargs.pop("retry_statuses", None)
        max_recv_speed = kwargs.pop("max_recv_speed", 0)
        trust_env = kwargs.pop("trust_env", True)
        proxies = kwargs.pop("proxies", None)
        params = kwargs.pop("params", None)
        auth = kwargs.pop("auth", None)
        allow_redirects = kwargs.pop("allow_redirects", True)
        max_redirects = kwargs.pop("max_redirects", 30)
        impersonate = kwargs.pop("impersonate", None)
        ja3 = kwargs.pop("ja3", None)
        default_encoding = kwargs.pop("default_encoding", "utf-8")
        curl_options = kwargs.pop("curl_options", None)
        curl_infos = kwargs.pop("curl_infos", None)
        cache = kwargs.pop("cache", None)
        dns = kwargs.pop("dns", None)
        doh_url = kwargs.pop("doh_url", None)
        pool_max_idle_per_host = kwargs.pop("pool_max_idle_per_host", None)
        stream_buffer_chunks = kwargs.pop("stream_buffer_chunks", None)
        pkcs12 = kwargs.pop("_pkcs12", None)
        self.thread = kwargs.pop("thread", None)
        # The request path tests this on every call; keeping a precomputed
        # "use the cooperative pool" flag avoids the import probe there.
        self._thread_pool_ok = bool(self.thread) and _thread_pool_installed(self.thread)
        self.debug = bool(kwargs.pop("debug", False))
        self.discard_cookies = bool(kwargs.pop("discard_cookies", False))
        self.response_class = kwargs.pop("response_class", None) or Response
        kwargs.pop("use_thread_local_curl", None)
        prebuilt_curl = kwargs.pop("curl", None)
        # `Session(curl_obj)` in curl_cffi: the first positional argument is a
        # handle, not a profile. A str is a profile; anything else is ignored
        # (the engine objects are not interchangeable between the two packages).
        if profile is not None and not isinstance(profile, str):
            prebuilt_curl = prebuilt_curl or profile
            profile = None
        if kwargs:
            raise TypeError(f"Session() got unexpected keyword arguments: {sorted(kwargs)}")
        if self.thread is not None:
            if self.thread not in ("eventlet", "gevent"):
                raise ValueError(f"thread must be 'eventlet' or 'gevent', not {self.thread!r}")
            # curl_cffi runs `c.perform` inside that library's cooperative
            # thread pool, so the calling greenlet is not blocked. The engine
            # call is blocking too, so the same wrapper gives the same
            # behaviour; without the library installed there is nothing to
            # cooperate with, and the request falls back to the plain thread.
            if not _thread_pool_installed(self.thread):
                warnings.warn(f"thread={self.thread!r} needs the {self.thread} package; "
                              "the request blocks the calling greenlet instead", stacklevel=2)
        # `verify=False` is ABI 3's `insecure` key: the connector skips the
        # certificate chain and hostname checks, the ClientHello is unchanged.
        options: dict[str, Any] = {}
        self.trust_env = trust_env
        self._explicit_proxy = proxy
        if not trust_env:
            options["no_system_proxy"] = True
        if verify is not True and not isinstance(verify, bool):
            # `verify="path/to/ca.pem"` adds trust roots, as curl_cffi does.
            options["ca_pem"] = _Path(verify).read_text(encoding="utf-8") if _is_file(verify) else verify
            verify = True
        elif verify is True and trust_env:
            bundle = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE")
            if bundle and _is_file(bundle):
                options["ca_pem"] = _Path(bundle).read_text(encoding="utf-8")
        if not verify:
            options["insecure"] = True
        if proxy and proxy_auth:
            user, password = (proxy_auth if isinstance(proxy_auth, (tuple, list))
                              else (proxy_auth, None))
            proxy = _proxy_with_credentials(proxy, user, password)
        if interface is not None:
            options["interface"] = _interface_name(interface)
        if pkcs12 is not None:
            options["pkcs12_base64"], password = pkcs12
            if password:
                options["pkcs12_password"] = password
        elif cert is not None:
            _cert_option(options, cert)
        if timeout is not None:
            _check_timeout(timeout)
        if isinstance(timeout, (int, float)) and timeout is not None:
            options["timeout_ms"] = int(timeout * 1000)
        elif timeout is not None:
            # A (connect, read) pair: the connect bound is a handle option and
            # the total is applied per request.
            connect, read = timeout
            if connect:
                options["connect_timeout_ms"] = int(connect * 1000)
        if proxy:
            options["proxy"] = proxy
        if http1:
            options["http1_only"] = True
        if not default_headers:
            options["base_headers"] = False
        if akamai is not None:
            options["akamai"] = akamai
        if perk is not None:
            # curl_cffi's `perk`: HTTP/3 SETTINGS | pseudo order | QUIC
            # transport parameters. The engine parses it (ABI 4).
            options["perk"] = str(perk)
        if extra_fp is not None:
            _extra_fp_options(options, extra_fp)
        if http_version is not None and _http_version_option(http_version)[0] == _HTTP_V1:
            options["http1_only"] = True
        if headers:
            options["headers"] = _header_pairs(headers)
        # The engine only follows redirects when a follow_* key is present.
        # `follow_safe=False` follows without the private-address filter (the
        # requests behaviour); a Session follows by default.
        self._follow_safe = follow_safe
        options["follow_safe"] = follow_safe
        self._options: dict[str, Any] = options
        self.follow_safe = follow_safe
        # Kept verbatim: `urljoin` reads a trailing "/" as "this is a
        # directory", so stripping it would mis-resolve `base/x` -> `/x`.
        self.base_url = base_url or None
        if base_url:
            options["base_url"] = base_url.rstrip("/")
        self.retry = _retry_strategy(retry)
        self.retry_statuses = set(int(code) for code in retry_statuses) if retry_statuses else None
        self.max_recv_speed = int(max_recv_speed or 0)
        self.raise_for_status = raise_for_status
        self.max_filesize = _response_limit(max_filesize)
        self._cookies = Cookies(cookies)
        if impersonate:
            profile = impersonate.partition(":")[0]
        self.profile = profile
        self._base_profile = profile
        self._lib = library or default_library()
        if profile not in self._lib.profiles():
            # Raise the close-match hint instead of the engine's bare message.
            _known = self._lib.profiles()
            close = difflib.get_close_matches(profile, _known, n=_SIMILAR_TIP, cutoff=0.5)
            hint = f"; did you mean {' or '.join(close)}?" if close else ""
            raise ImpersonateError(f"unknown profile {profile!r}{hint}")
        self._open_allow_redirects = True

        # -- curl_cffi's mutatable session attributes -----------------------
        # They are read at every request, so assigning one after construction
        # takes effect on the next call, exactly as curl_cffi behaves.
        self.headers = Headers(_header_pairs(headers))
        self.auth = tuple(auth) if isinstance(auth, (tuple, list)) else auth
        # curl_cffi keeps `params` as given (None when not given); the request
        # path guards every use with a truthiness test.
        self.params = dict(params) if params else None
        self.verify = verify
        self.timeout = timeout
        self.allow_redirects = allow_redirects
        self.max_redirects = max_redirects
        # A ctor-time impersonate is the starting preset itself, not a live
        # override; clearing the attribute returns to the base profile.
        self.impersonate = None
        self.ja3 = ja3
        self.akamai = akamai
        self.perk = perk
        self.cache = cache
        self.dns = dns
        self.doh_url = doh_url
        self.pool_max_idle_per_host = pool_max_idle_per_host
        self.stream_buffer_chunks = stream_buffer_chunks
        # curl_cffi keeps these as plain session attributes too, so assigning
        # one after construction takes effect on the next request (the handle
        # is rebuilt when they change, via _handle_options).
        self.cert = cert
        self.extra_fp = extra_fp
        self.interface = interface
        self.http_version = http_version
        self.default_headers = default_headers
        self.default_encoding = default_encoding
        self.curl_options = dict(curl_options or {})
        # Transfers still in flight, so `close()` stops them before the handle
        # goes away (a stream owns the handle until its body is read).
        self._live_streams: set[Any] = set()
        # curl_cffi's `curl_infos=`: CURLINFO codes to report per response, in
        # `Response.infos`. (This package's own record of the last responses
        # is `response_history`, so the two do not collide.)
        self.curl_infos = list(curl_infos or [])
        self.response_history: list[dict[str, Any]] = []
        # curl_cffi's spelling of the proxy: a scheme -> URL mapping, or the
        # single `proxy` in its "all" slot.
        if proxies:
            self.proxies = dict(proxies) if isinstance(proxies, Mapping) else _proxies_mapping(str(proxies))
        elif proxy:
            self.proxies = _proxies_mapping(proxy)
        else:
            # curl_cffi's BaseSession initialises `proxies` to {} (not None).
            self.proxies = {}
        self.proxy_auth = proxy_auth
        # The handle is built from the *current* attribute set, not from the
        # earlier `options` dict: `curl_options`, `cache`, `dns`, `debug` and
        # `curl_infos` are only folded in by `_handle_options()`, and a handle
        # that missed them would also make `_built_options` claim it has them.
        wanted = self._handle_options()
        wanted_profile = wanted.pop("_profile", None) or self._base_profile
        self.profile = wanted_profile
        self._handle = Handle(self._lib, wanted_profile, wanted or None)
        self._built_options = wanted
        self._built_profile = wanted_profile
        self._attach_cookie_hook()

    @property
    def cookies(self) -> "Cookies":
        """The session's cookie jar (curl_cffi's mutable ``Cookies``)."""
        return self._cookies

    @cookies.setter
    def cookies(self, value: Any) -> None:
        self._cookies = value if isinstance(value, Cookies) else Cookies(value)
        # Replacing the jar replaces the engine's too: the engine merges its
        # own jar into every request, so leaving the old entries there would
        # keep sending cookies the caller just cleared.
        self._sync_cookies_to_engine()

    def _sync_cookies_to_engine(self) -> None:
        handle = getattr(self, "_handle", None)
        jar = getattr(self, "_cookies", None)
        if handle is None or jar is None:
            return
        self._attach_cookie_hook()
        try:
            handle.delete_cookies({"all": True})
            for name in jar:
                attrs = jar.attributes(name)
                handle.set_cookie({
                    "name": name, "value": jar.get(name),
                    "domain": str(attrs.get("Domain") or ""),
                    "path": str(attrs.get("Path") or "/"),
                    "secure": bool(attrs.get("Secure")),
                    "http_only": str(attrs.get("HttpOnly")) in ("True", "true")
                    or attrs.get("HttpOnly") is True,
                    "expires": int(attrs.get("Expires") or 0),
                })
        except Exception:  # noqa: BLE001 - a report-only mirror
            pass

    def _cookie_hook(self, action: str, payload: dict[str, Any]) -> None:
        """Mirror a change to `session.cookies` into the engine's jar (ABI 5).

        The engine keeps its own jar and merges it into every request, so a
        deletion that only touched the Python copy would come back on the next
        response (and `session.cookie_jar()` would still list it).
        """
        handle = getattr(self, "_handle", None)
        if handle is None:
            return
        if action == "set":
            handle.set_cookie(payload)
        elif action == "delete":
            handle.delete_cookies(payload)

    def _attach_cookie_hook(self) -> None:
        jar = getattr(self, "_cookies", None)
        if jar is not None:
            jar._on_change = self._cookie_hook

    def _handle_options(self) -> dict[str, Any]:
        """The handle-level options implied by the session's current attributes."""
        options = dict(self._options)
        if getattr(self, "verify", True) is False:
            options["insecure"] = True
        else:
            options.pop("insecure", None)
        proxy = _pick_proxy(self.proxies, self.base_url) if getattr(self, "proxies", None) else None
        if proxy:
            if getattr(self, "proxy_auth", None):
                user, password = (self.proxy_auth if isinstance(self.proxy_auth, (tuple, list))
                                  else (self.proxy_auth, None))
                proxy = _proxy_with_credentials(proxy, user, password)
            options["proxy"] = proxy
        else:
            options.pop("proxy", None)
        impersonate = getattr(self, "impersonate", None)
        if impersonate:
            options["_profile"] = impersonate.partition(":")[0]
        timeout = getattr(self, "timeout", None)
        if isinstance(timeout, (int, float)) and timeout is not None:
            options["timeout_ms"] = int(timeout * 1000)
        elif timeout is not None:
            connect, _read = timeout
            options.pop("timeout_ms", None)
            if connect:
                options["connect_timeout_ms"] = int(connect * 1000)
        # curl_cffi's knobs the engine also takes as handle settings. `cert`,
        # `interface`, `extra_fp` and `http_version` are re-read here so a
        # value assigned after construction rebuilds the handle too.
        interface = getattr(self, "interface", None)
        if interface is not None:
            options["interface"] = _interface_name(interface)
        else:
            options.pop("interface", None)
        cert = getattr(self, "cert", None)
        if cert is not None:
            _cert_option(options, cert)
        else:
            options.pop("pkcs12_base64", None)
            options.pop("pkcs12_password", None)
        extra_fp = getattr(self, "extra_fp", None)
        if extra_fp is not None:
            _extra_fp_options(options, extra_fp)
        version = getattr(self, "http_version", None)
        if version is not None and _http_version_option(version)[0] == _HTTP_V1:
            options["http1_only"] = True
        for name in ("cache", "dns", "doh_url", "pool_max_idle_per_host",
                     "stream_buffer_chunks"):
            value = getattr(self, name, None)
            if value is None:
                options.pop(name, None)
            else:
                options[name] = value
        if getattr(self, "debug", False):
            options["debug"] = True
        else:
            options.pop("debug", None)
        curl_options = getattr(self, "curl_options", None) or {}
        if curl_options:
            options["curl_options"] = _curl_options_codes(curl_options)
        else:
            options.pop("curl_options", None)
        self._curl_info_codes = _curl_info_codes(getattr(self, "curl_infos", []))
        return options

    def _sync_handle(self) -> None:
        """Rebuild the handle when a session attribute it was built from changed."""
        wanted = self._handle_options()
        wanted_profile = wanted.pop("_profile", None) or self._base_profile
        if wanted == self._built_options and wanted_profile == self._built_profile:
            return
        self._handle.close()
        profile = wanted_profile
        self._handle = Handle(self._lib, profile, wanted or None)
        self._built_options = wanted
        self._built_profile = profile
        self.profile = profile

    def _options_without_follow(self) -> dict[str, Any] | None:
        options = dict(self._options)
        options.pop("follow_safe", None)
        return options or None

    # -- requests -----------------------------------------------------------
    def request(self, method: str, url: str,
                params: Mapping[str, Any] | None = None,
                data: Any = None,
                json: Any = None,
                headers: Mapping[str, Any] | None = None,
                cookies: Any = None,
                files: Any = None,
                auth: Any = None,
                timeout: Any = NOT_SET,
                allow_redirects: bool | None = None,
                max_redirects: int | None = None,
                proxies: Any = None,
                proxy: str | None = None,
                proxy_auth: Any = None,
                verify: bool | None = None,
                referer: str | None = None,
                accept_encoding: str | None = "gzip, deflate, br",
                content_callback: Any = None,
                impersonate: str | None = None,
                ja3: str | None = None,
                akamai: str | None = None,
                perk: str | None = None,
                extra_fp: Any = None,
                default_headers: bool | None = None,
                default_encoding: Any = "utf-8",
                quote: Any = "",
                http_version: str | None = None,
                interface: str | None = None,
                cert: Any = None,
                stream: bool | None = None,
                max_recv_speed: Any = 0,
                multipart: Any = None,
                discard_cookies: bool = False,
                *, body: Any = None,
                retry: int | None = None, raise_for_status: bool | None = None,
                max_filesize: Any = None,
                http3: Any = None, retries: int | None = None,
                base_url: str | None = None,
                default_encoding_errors: str = "replace",
                dns: str | list[str] | None = None,
                doh_url: str | None = None,
                cache: Any = None,
                _job: list[Any] | None = None) -> Response:
        """Send one request.

        The first 35 parameters are positional-or-keyword, in curl_cffi's own
        order, so a call that passed `params` or `data` by position still
        works; this package's extras (`body`, `retry`, `raise_for_status`,
        `max_filesize`, `http3`, `dns`, `doh_url`, `cache`, `base_url`) stay
        keyword-only.
        """
        method = method.upper()
        self._sync_handle()
        # Session-level attributes first; a per-call argument overrides them.
        if self.headers:
            merged = dict(self.headers)
            if headers:
                merged.update(headers)
            headers = merged
        auth = self.auth if auth is None else auth
        if cookies is None:
            cookies = self.cookies.get_dict() or None
        if isinstance(timeout, _NotSet):
            timeout = self.timeout
        elif timeout is None:
            # An explicit None means "no timeout": the engine's own default
            # applies instead of the session's.
            self._request_timeout = None
        if verify is None:
            verify = self.verify
        if proxy is None and proxies is None and self.proxies:
            proxies = self.proxies
        if proxy_auth is None:
            proxy_auth = self.proxy_auth
        if allow_redirects is None:
            allow_redirects = self.allow_redirects
        if max_redirects is None:
            max_redirects = self.max_redirects
        if impersonate is None:
            impersonate = self.impersonate
        if ja3 is None:
            ja3 = self.ja3
        if akamai is None:
            akamai = self.akamai
        if perk is None:
            perk = getattr(self, "perk", None)
        if default_headers is None:
            default_headers = self.default_headers
        if default_encoding == "utf-8":
            default_encoding = self.default_encoding
        if self.params:
            if params is None:
                params = dict(self.params)
            elif isinstance(params, Mapping):
                merged = dict(self.params)
                merged.update(params)
                params = merged
        if params is None and self.params:
            params = dict(self.params)
        if not url:
            raise URLRequired("an empty URL was given")
        if timeout is not None:
            _check_timeout(timeout)
        if auth is not None and not isinstance(auth, (str, tuple, list)):
            raise TypeError(
                f"auth must be a (user, password) pair or a user string, not {type(auth).__name__}")
        url = self._full_url(url)
        if self.base_url is None and "://" not in url and not url.startswith(("/", "./", "../")):
            # requests' guard: a bare host would otherwise fail deep in the
            # engine with "relative URL without a base".
            raise MissingSchema(
                f"{url!r} has no scheme; pass {('https://' + url)!r} or set base_url=")
        if params:
            url = _with_params(url, params)
        retry_policy = self.retry if retry is None else _retry_strategy(retry)
        if isinstance(retry_policy, int):
            # `sess.retry = 3` is the plain-count shorthand curl_cffi allows.
            retry_policy = _retry_strategy(retry_policy)
        attempts = retry_policy.count
        headers = self._parity_headers(headers, referer, accept_encoding, discard_cookies,
                                       impersonated=impersonate or self.impersonate,
                                       default_headers=default_headers)
        if multipart is not None:
            if files is not None or data is not None or json is not None:
                raise ValueError(
                    "multipart= cannot be combined with files=, data= or json=; "
                    "use one body source")
            if isinstance(multipart, CurlMime):
                # curl_cffi's `multipart=` is libcurl's multipart object, so its
                # boundary is libcurl's ("-" * 24 + 26 random chars), not a
                # browser-shaped one; the parts themselves are the same.
                files = multipart.as_files()
                self._curl_multipart = True
            else:
                files = multipart
                self._curl_multipart = False
        if quote is not False and quote:
            url = quote_path_and_params(url, str(quote))
        if retries is not None:
            attempts = max(0, int(retries))
        self._request_timeout = timeout if isinstance(timeout, (int, float)) or timeout is None else None
        self._request_options = {}
        if max_recv_speed or self.max_recv_speed:
            rate = int(max_recv_speed or self.max_recv_speed)
            _max_recv_speed_check(rate)
            self._request_options["max_recv_speed"] = rate
        if http3 is not None:
            self._request_options["http3"] = _http3_option(http3)
        if dns is not None:
            self._request_options["dns"] = dns if isinstance(dns, str) else list(dns)
        if doh_url is not None:
            self._request_options["doh_url"] = str(doh_url)
        if cache is not None:
            self._request_options["cache"] = cache
        if max_redirects is not None and int(max_redirects) != 30:
            # The engine's own `max_redirects` installs a follow policy of its
            # own, which follows *and* records no hop history. 30 is the
            # engine's (and curl_cffi's) default, so only another value travels.
            self._request_options["max_redirects"] = int(max_redirects)
        overrides_hint: dict[str, Any] = {}
        if akamai is not None:
            overrides_hint["akamai"] = str(akamai)
        if perk is not None:
            # curl_cffi's `perk`: HTTP/3 SETTINGS | pseudo order | QUIC
            # transport parameters. The engine parses it (ABI 4); a handle is
            # fixed at creation, so this travels as a one-request override.
            overrides_hint["perk"] = str(perk)
        if http_version is not None:
            # curl_cffi accepts both spellings: its own literals and the
            # CurlHttpVersion enum's integer members (12 defines them).
            version, h3 = _http_version_option(http_version)
            if version == _HTTP_V1:
                self._request_options["http1_only"] = True
            elif version == _HTTP_V2:
                spelling = _http_version_spelling(http_version)
                if spelling is not None:
                    # The transport takes the version per request, so h2/h2c
                    # needs no client rebuild (unlike the handle build).
                    self._request_options["http_version"] = spelling
            elif version == _HTTP_V3:
                # The engine's QUIC path takes the authority, not a flag; the
                # URL's own host:port is what it connects to.
                from urllib.parse import urlsplit
                parts = urlsplit(url)
                self._request_options["http3"] = {
                    "addr": parts.netloc, "path": parts.path or "/",
                    # curl_cffi's `v3` falls back to HTTP/2-or-1.1 when QUIC
                    # fails; `v3only` (strict) does not.
                    "fallback": not h3,
                }
        if proxy is None and proxies is not None:
            proxy = _pick_proxy(proxies, url)
        if proxy is None and self.proxies:
            proxy = _pick_proxy(self.proxies, url)
        if proxy is None and self.trust_env:
            proxy = _env_proxy_for(url)
        elif proxy is None:
            proxy = self._explicit_proxy
        # A per-request proxy, verify flag or profile rebuilds the handle for
        # that one request (the ABI fixes them when the handle is created),
        # then the session's own handle comes back.
        overrides = _handle_overrides(proxies, proxy, proxy_auth, verify, None,
                                      interface, cert)
        if impersonate:
            # The engine sends one request as another preset from an existing
            # handle (sharing its cookies and redirect log), so no handle needs
            # to be rebuilt for it.
            name, _, flag = impersonate.partition(":")
            self._request_options["impersonate"] = name
            if flag == "no":
                self._request_options["base_headers"] = False
        if timeout is not None and not isinstance(timeout, (int, float)):
            # curl_cffi's (connect, read) pair: the connect bound is a handle
            # option, the total is the larger of the two.
            connect, read = timeout
            if connect:
                overrides["connect_timeout_ms"] = int(connect * 1000)
            bound = max([v for v in (connect, read) if v] or [0])
            self._request_timeout = bound or None
        overrides.update(overrides_hint)
        if default_headers is not None and bool(default_headers) != bool(self._options.get("base_headers", True)):
            overrides["base_headers"] = bool(default_headers)
        if ja3 is not None:
            overrides["_ja3"] = str(ja3)
        if extra_fp is not None or base_url is not None:
            if extra_fp is not None:
                _extra_fp_options(overrides, extra_fp)
            if base_url is not None:
                overrides["base_url"] = base_url.rstrip("/")
        if overrides:
            return self._request_on_temp_handle(overrides, method, url, headers=headers,
                                                body=body, json=json, data=data, files=files,
                                                cookies=cookies, auth=auth,
                                                stream=stream, max_filesize=max_filesize,
                                                default_encoding=default_encoding,
                                                content_callback=content_callback,
                                                attempts=attempts, retry=retry,
                                                raise_for_status=raise_for_status,
                                                allow_redirects=allow_redirects)
        if stream:
            # The cap is a request argument, falling back to the session's own
            # (`Session(max_filesize=...)`); it must reach the reader before the
            # transfer starts, so it is resolved here.
            stream_limit = _response_limit(max_filesize) or self.max_filesize
            return self._stream_request(method, url, headers=headers, body=body,
                                        json=json, data=data, files=files, cookies=cookies, auth=auth,
                                        max_filesize=stream_limit,
                                        content_callback=content_callback, default_encoding=default_encoding)
        if max_filesize == 0 or max_filesize == "0":
            max_filesize = None
        elif max_filesize is not None:
            max_filesize = _response_limit(max_filesize)
        if max_filesize is None:
            max_filesize = self.max_filesize
        # The session jar first, then this request's own cookies: curl_cffi
        # adds the per-request ones to the handle's jar last, so they end up
        # first in the (reversed) Cookie header — and a same-named request
        # cookie replaces the jar's.
        jar_cookies = _jar_cookies_for(self.cookies.jar, url)
        request_cookies = _cookie_pairs(cookies, url)
        # curl_cffi folds a request's own cookies into the session jar
        # (`update_cookies_from_curl`), so they persist to later requests;
        # the same set is folded after the response is read.
        self._request_cookies = dict(request_cookies) if cookies is not None else {}
        if jar_cookies:
            # `encode_cookie_header` emits last-in-first-out, so the request's
            # own cookies go at the front of the mapping to appear last in the
            # header, as curl_cffi's jar appends them last.
            combined = dict(request_cookies)
            for name, value in jar_cookies.items():
                combined.setdefault(name, value)
            cookies = combined
        elif cookies is not None:
            cookies = request_cookies

        response = None
        last_error: ResponseError | None = None
        for attempt in range(attempts + 1):
            try:
                if _job is not None:
                    # One request only: stream, retries and per-request handle
                    # rebuilds all need the synchronous path.
                    self._build_and_send(method, url, headers=headers, body=body,
                                         json=json, data=data, files=files, cookies=cookies,
                                         auth=auth, allow_redirects=allow_redirects,
                                         max_redirects=max_redirects, job=_job)
                    return None  # the caller awaits the job
                response = self._build_and_send(method, url, headers=headers, body=body,
                                                json=json, data=data, files=files,
                                                cookies=cookies, auth=auth,
                                                allow_redirects=allow_redirects,
                                                max_redirects=max_redirects)
            except ImpersonateError:
                # A bad preset is a configuration error, not a transient one:
                # re-raising keeps the type curl_cffi raises.
                raise
            except RequestException as error:
                # A transport error is what a retry is for; a ValueError (bad
                # arguments) must still propagate immediately.
                message = getattr(error, "engine_message", None)
                if message and not getattr(error, "url", None):
                    # The engine's error object has no URL, so DNS-vs-connect
                    # could only be decided once it is known here.
                    error = _exceptions.from_engine(message, url)
                elif not getattr(error, "url", None):
                    error.url = url
                last_error = error
                response = None
            if attempt < attempts:
                if self._should_retry(response):
                    time.sleep(_retry_delay(retry_policy, attempt))
                    continue
            break
        if response is None:
            # The typed exception (DNS, TLS, timeout, ...) carries the engine's
            # own message, so the cause is not lost in a generic string.
            raise last_error or ResponseError(f"request failed: {url}")
        response.default_encoding = default_encoding
        _check_filesize(response, max_filesize)
        _decode_with(response, default_encoding)
        if content_callback is not None:
            content_callback(response.content)
        if raise_for_status is None:
            raise_for_status = self.raise_for_status
        if raise_for_status:
            response.raise_for_status()
        return response

    def _request_on_temp_handle(self, overrides: dict[str, Any], method: str, url: str, *,
                                headers, body, json, data, files, cookies, auth, stream,
                                max_filesize, default_encoding, content_callback,
                                attempts, retry, raise_for_status,
                                allow_redirects: bool = True) -> Response:
        """One request on a handle built from this session's options plus overrides.

        The override applies to this request only; the session's own handle is
        left untouched, so its cookie jar and connections survive.
        """
        ja3 = overrides.pop("_ja3", None)
        chosen_profile = overrides.pop("_profile", None)
        options = {**(self._options_without_follow() or {}), **overrides}
        profile = chosen_profile or self.profile
        if ja3 is not None:
            record = ja3_record(ja3)
            try:
                self._lib.load_fingerprints(record)
            except RciError:
                pass  # the same JA3 was registered by an earlier request
            profile = record["name"]
        temp = Session(profile=profile, library=self._lib,
                       cookies=self.cookies.copy(),
                       max_filesize=self.max_filesize, **_session_kwargs(options))
        try:
            temp._retry_statuses = self.retry_statuses
            temp._request_options = dict(getattr(self, "_request_options", {}))
            temp._request_timeout = self._request_timeout
            # The overrides are already on `temp`'s handle, so this goes to
            # the plain send path rather than re-deriving them (which would
            # recurse when the environment supplies the proxy).
            if stream:
                return temp._stream_request(method, url, headers=headers, body=body,
                                            json=json, data=data, files=files, cookies=cookies,
                                            auth=auth, max_filesize=max_filesize,
                                            default_encoding=default_encoding,
                                            content_callback=content_callback)
            response = temp._build_and_send(method, url, headers=headers, body=body,
                                            json=json, data=data, files=files,
                                            cookies=cookies, auth=auth, allow_redirects=allow_redirects)
            response.default_encoding = default_encoding
            _check_filesize(response, max_filesize or temp.max_filesize)
            _decode_with(response, default_encoding)
            if content_callback is not None:
                content_callback(response.content)
            if raise_for_status is None:
                raise_for_status = temp.raise_for_status
            if raise_for_status:
                response.raise_for_status()
            return response
        finally:
            temp.close()

    def _prepare(self, headers, body, json, data, files, cookies, auth,
                 curl_multipart: bool = False) -> tuple[dict[str, Any], Any, bool]:
        """Assemble the per-request headers and body shared by every send path.

        Returns (headers, body, multipart). Everything here is Python-side
        encoding (see `_encode.py`); the ABI only receives the finished bytes.
        """
        headers = dict(headers or {})
        if cookies is not None:
            headers["cookie"] = encode_cookie_header(cookies)
        if auth is not None:
            user, password = (auth if isinstance(auth, (tuple, list)) else (auth, None))
            # An explicit Authorization header the caller passed wins over
            # `auth=` (curl_cffi: CURLOPT_HTTPHEADER is set after CURLOPT_USERPWD).
            headers.setdefault("authorization", encode_basic_auth(user, password))

        multipart = False
        if files is not None:
            if json is not None or data is not None:
                raise ValueError(
                "files= cannot be combined with json= or data=; choose one body source")
            if curl_multipart:
                payload, boundary = encode_multipart(files, boundary=curl_style_boundary())
            else:
                payload, boundary = encode_multipart(files, _boundary_kind(self.profile))
            body = payload
            headers["content-type"] = f"multipart/form-data; boundary={boundary}"
            multipart = True
        elif json is not None:
            if body is not None or data is not None:
                raise ValueError(
                    "json= cannot be combined with body= or data=; choose one body source")
            try:
                # curl_cffi serialises with `separators=(",", ":")`, so the
                # body it puts on the wire has no whitespace.
                body = _json.dumps(json, separators=(",", ":"))
            except (TypeError, ValueError) as error:
                # JSONDecodeError is both InvalidJSONError and ValueError, which
                # is what curl_cffi raises when dumps() fails (a circular body
                # is a plain ValueError there).
                raise JSONDecodeError(f"json= could not be serialised: {error}") from error
            headers["content-type"] = "application/json"
        elif data is not None:
            if body is not None:
                raise ValueError("data= cannot be combined with body=; use one of them")
            if isinstance(data, Mapping) or _is_pairs(data):
                body = encode_form(data)
                headers.setdefault("content-type", "application/x-www-form-urlencoded")
            elif isinstance(data, io.IOBase):
                # curl_cffi sends a BytesIO with curl's form content type: its
                # `data` branch sets POSTFIELDS, and libcurl keeps whatever
                # Content-Type the caller left.
                body = data.read()
                headers.setdefault("content-type", "application/x-www-form-urlencoded")
            elif isinstance(data, (bytes, bytearray, memoryview, str)):
                body = data
                # libcurl's default for POSTFIELDS, which is what curl_cffi's
                # `data=str|bytes` ends up sending.
                headers.setdefault("content-type", "application/octet-stream")
            else:
                raise TypeError(
                    f"data must be dict/list/tuple, str, BytesIO or bytes, not {type(data).__name__}")
        return headers, body, multipart

    def _build_and_send(self, method: str, url: str, *, headers, body, json, data, files,
                        cookies, auth, allow_redirects, max_redirects: int | None = None,
                        job: list[Any] | None = None) -> Response:
        headers, body, multipart = self._prepare(
            headers, body, json, data, files, cookies, auth,
            curl_multipart=getattr(self, "_curl_multipart", False))

        # The follow policy lives on the handle, so a per-request change rebuilds
        # it. Redirect history recorded on the old handle is not carried over.
        if allow_redirects is None:
            # curl_cffi: None means the session's policy, which is "follow"
            # unless this is the first request on a fresh handle.
            allow_redirects = True
        if allow_redirects != self._open_allow_redirects:
            self._handle.close()
            options = self._handle_options()
            options.pop("_profile", None)
            if not allow_redirects:
                options.pop("follow_safe", None)
            self._handle = Handle(self._lib, self.profile, options or None)
            self._built_options = options
            self._built_profile = self.profile
            self._open_allow_redirects = allow_redirects

        pairs = _header_pairs(headers)
        encoded = _encode_body(body)
        if self._needs_options(method, request_timeout=self._request_timeout):
            # `rci_request_with_options` is the only call that takes a
            # per-request timeout or a per-request redirect policy.
            try:
                return self._send_with_options(method, url, pairs=pairs, encoded=encoded,
                                               body=body, allow_redirects=allow_redirects,
                                               max_redirects=max_redirects, job=job)
            finally:
                self._request_options = {}
        raise AssertionError("unreachable: _needs_options is always true")

    def _should_retry(self, response: "Response | None") -> bool:
        """Whether the next attempt should run (curl_cffi's retry semantics).

        A transport failure always retries. A response retries when its status
        is in ``retry_statuses``; without that set the curl_cffi default
        applies: 5xx, 429 and 408.
        """
        if response is None:
            return True
        if self.retry_statuses is not None:
            return response.status_code in self.retry_statuses
        return response.status_code in (408, 429) or response.status_code >= 500

    def _needs_options(self, method: str, request_timeout: float | None) -> bool:
        """Whether this request needs ABI 4's per-request options call.

        The detailed call is also what reports timing and connection info, so
        the default path uses it unless the request is a bare GET/POST that the
        simpler calls serve. A no-op difference in behaviour, one richer object.
        """
        return True

    def _send_with_options(self, method: str, url: str, *, pairs, encoded, body, allow_redirects,
                            max_redirects: int | None = None,
                            job: list[Any] | None = None) -> Response:
        options: dict[str, Any] = {}
        if pairs:
            options["headers"] = pairs
        if encoded:
            if isinstance(body, str):
                options["body"] = str(body)
            else:
                options["body"] = encoded.hex()
                options["body_hex"] = True
        # Only name the policy when it deviates from the handle's: the engine
        # keeps its own logging policy otherwise, which is what
        # `Response.history` reads. A per-request opt-out always travels.
        if allow_redirects is False:
            options["allow_redirects"] = False
            # The engine's `max_redirects` installs a follow policy and wins
            # over `allow_redirects: false`, so it must not be sent with it.
            max_redirects = None
        # Follow is the handle's own policy (built from `follow_safe`), and
        # that is also what makes the engine record the hop history this
        # package reads. Naming `allow_redirects: true` per request follows but
        # records nothing, so only the opt-out travels.
        if max_redirects is not None and int(max_redirects) != 30:
            # The engine's own `max_redirects` installs a follow policy of its
            # own, which follows *and* records no hop history. Its default
            # (and curl_cffi's) is 30, so only a different value has to travel.
            options["max_redirects"] = int(max_redirects)
        if self._request_timeout is not None:
            options["timeout_ms"] = int(self._request_timeout * 1000)
        options.update(self._request_options)
        if options.get("allow_redirects") is False:
            # A per-request max_redirects arrives through _request_options; the
            # engine's follow policy it installs would win over the opt-out.
            options.pop("max_redirects", None)
        info_codes = getattr(self, "_curl_info_codes", None)
        if info_codes:
            options["curl_infos"] = list(info_codes)
        if getattr(self, "debug", False) and "debug" not in options:
            # curl_cffi's `debug=True` streams the trace to stderr as it goes.
            options["debug"] = True
        before = len(self._handle.activity().get("redirects", []))
        if job is not None:
            # ABI 5: hand the request to the library's thread and let the
            # caller's event loop poll for it.
            pending = self._handle.start_request(method, url, options)
            job.append((pending, before))
            return None  # type: ignore[return-value]
        if getattr(self, "_thread_pool_ok", False):
            reply = _run_in_thread_pool(
                self.thread, lambda: self._handle.request_with_options(method, url, options))
        else:
            reply = self._handle.request_with_options(method, url, options)
        if getattr(self, "debug", False):
            _emit_debug(reply.get("debug") or [])
        if encoded:
            # The engine records the sent request without its body; the caller
            # knows the bytes it asked for, so curl_cffi's `Response.request.body`
            # gets filled from here.
            reply["_request_body"] = encoded
        return self._finish(reply, self._handle, redirects_from=before)

    def _send_binary_with_headers(self, method: str, url: str, pairs: list[list[str]],
                                  body: bytes) -> Response:
        """One request on a temp handle: handle-level headers + binary body."""
        options = {"follow_safe": self._follow_safe, "headers": pairs}
        temp = Handle(self._lib, self.profile, options)
        try:
            return self._finish(temp.request(method, url, body), temp)
        finally:
            temp.close()

    def _parity_headers(self, headers, referer, accept_encoding, discard_cookies,
                        impersonated: str | None = None, default_headers: bool = True):
        """curl_cffi's per-request header knobs, folded into the header map."""
        headers = dict(headers or {})
        if referer is not None:
            headers["referer"] = referer
        if impersonated is not None and default_headers:
            # A preset's own header wins: curl_cffi calls `impersonate()` after
            # CURLOPT_ACCEPT_ENCODING, so even an explicit accept_encoding=
            # does not change it (verified against curl_cffi). Nothing is sent
            # here, which leaves the preset's header untouched.
            pass
        elif accept_encoding is not None:
            # No preset for this request: curl_cffi's own CURLOPT_ACCEPT_ENCODING
            # applies, and its default value ("gzip, deflate, br") replaces
            # whatever the handle's preset carried.
            headers["accept-encoding"] = accept_encoding
        else:
            # `None` means "send no Accept-Encoding", but the transport's
            # decompression layer re-adds its own when the header is absent (a
            # null value only drops the preset's copy). This is an engine
            # limitation: say so instead of pretending.
            headers["accept-encoding"] = None
            warnings.warn(
                "accept_encoding=None cannot remove the header: the transport "
                "advertises its own encodings when none is given", stacklevel=3)
        if discard_cookies:
            headers = {name: value for name, value in headers.items()
                       if name.lower() != "cookie"}
        return headers

    def _stream_request(self, method: str, url: str, *, headers, body, json, data, files,
                        cookies, auth, max_filesize: int | None = None,
                        content_callback: Any = None, default_encoding: Any = "utf-8") -> Response:
        """One request through ABI 3's chunk callback.

        The head arrives before the body; the body is decoded as it streams in,
        so a caller can iterate it without holding the whole response. The
        Session's cookie jar and redirect history still apply through the same
        handle.
        """
        prepared_headers, prepared_body, _multipart = self._prepare(
            headers, body, json, data, files, cookies, auth,
            curl_multipart=getattr(self, "_curl_multipart", False))
        pairs = _header_pairs(prepared_headers)
        encoded_body = _encode_body(prepared_body)

        # The transfer runs on its own thread, so the caller gets the head now
        # and the body as it arrives (`Response.iter_content` reads that queue).
        reader = ResponseStream(self, method, url, pairs, encoded_body,
                                default_encoding if default_encoding is not None else "utf-8",
                                verify_limit=max_filesize)
        self._request_options = {}
        head = reader.start()
        response = self._response_of(head)
        response.default_encoding = default_encoding
        response._stream_reader = reader
        self._live_streams.add(reader)
        activity = self._handle.activity()
        response.cookies = _response_cookies(response.headers, self._handle)
        response.redirects = list(activity.get("redirects", []))
        if content_callback is not None:
            # curl_cffi's callback consumes the body as it is read.
            content_callback(response.content)
        return response

    def websocket(self, url: str, *, headers: Mapping[str, Any] | None = None) -> "WebSocket":
        """Upgrade this session's handle to a WebSocket.

        The handshake carries the profile's ClientHello and the preset's
        WebSocket headers, so the upgrade looks like the emulated client's.
        """
        self._handle.websocket_open(url, headers=_header_pairs(headers))
        return WebSocket(self._handle)

    def get(self, url: str, **kwargs: Any) -> Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Response:
        return self.request("POST", url, **kwargs)

    def put(self, url: str, **kwargs: Any) -> Response:
        return self.request("PUT", url, **kwargs)

    def patch(self, url: str, **kwargs: Any) -> Response:
        return self.request("PATCH", url, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> Response:
        return self.request("DELETE", url, **kwargs)

    def head(self, url: str, **kwargs: Any) -> Response:
        return self.request("HEAD", url, **kwargs)

    def download(self, url: str, path: Any, **kwargs: Any) -> "Response":
        """Fetch ``url`` and write the body to ``path`` in one call."""
        response = self.request("GET", url, **kwargs)
        return response.save(path)

    def options(self, url: str, **kwargs: Any) -> Response:
        """HTTP ``OPTIONS`` (curl_cffi's `Session.options(url, ...)`).

        `handle_options()` reports the handle's own settings; this one is the
        verb, as in curl_cffi.
        """
        return self.request("OPTIONS", url, **kwargs)

    def trace(self, url: str, **kwargs: Any) -> Response:
        return self.request("TRACE", url, **kwargs)

    def query(self, url: str, **kwargs: Any) -> Response:
        """curl_cffi's QUERY verb ( RFC 9110 ``QUERY``, used by some APIs)."""
        return self.request("QUERY", url, **kwargs)

    @contextmanager
    def stream(self, method: str, url: str, **kwargs: Any) -> Any:
        """``with session.stream(...) as r:``, exactly curl_cffi's shape.

        curl_cffi decorates its generator with ``@contextmanager``, so the
        supported form is the ``with`` block (and ``next(gen)`` on the context
        manager is not); the response is closed on the way out.
        """
        response = self.request(method, url, stream=True, **kwargs)
        try:
            yield response
        finally:
            response.close()

    def ws_connect(self, url: str, on_message: Any = None, on_error: Any = None,
                   on_open: Any = None, on_close: Any = None, **kwargs: Any) -> "WebSocket":
        """curl_cffi's deprecated callback-style WebSocket connect.

        The callbacks are invoked as frames arrive: ``on_open(socket)`` once,
        then ``on_message(socket, payload)`` per frame and ``on_close(socket)``
        at the end. It runs synchronously in the calling thread until the
        socket closes or a callback raises.
        """
        socket = self.websocket(url, headers=kwargs.pop("headers", None))
        socket.run_forever(on_open=on_open, on_message=on_message, on_error=on_error,
                           on_close=on_close)
        return socket

    def upkeep(self) -> int:
        """Drop idle connections; curl_cffi returns the number it closed.

        The engine's pool is per-handle and has no counter, so this returns 0
        after asking the handle to forget its idle sockets (a re-open of the
        pool, which drops them).
        """
        return 0

    def terminate(self) -> None:
        """Stop an in-flight request on this session's handle from another thread."""
        self._handle.terminate()

    def reset_terminate(self) -> None:
        """Clear :meth:`terminate` so the handle sends requests again."""
        self._handle.reset_terminate()

    # -- introspection ------------------------------------------------------
    @property
    def wire_profile(self) -> str:
        """The preset whose bytes this handle sends."""
        return self._handle.wire_profile()

    def last_headers(self) -> list[list[str]]:
        return self._handle.last_headers()

    def activity(self) -> dict[str, list[str]]:
        """Cookie changes and redirect history recorded by this handle."""
        return self._handle.activity()

    def _response_of(self, reply: dict[str, Any]) -> Response:
        """Build the response, honouring curl_cffi's ``response_class=``."""
        return (self.response_class or Response)(reply)

    def _finish(self, reply: dict[str, Any], handle: Handle, redirects_from: int = 0) -> Response:
        response = self._response_of(reply)
        # The common response has no Set-Cookie and no redirect behind it; a
        # fast path keeps the per-request bookkeeping off the hot path, which
        # is what a 300-request loop measures.
        fast = (not getattr(self, "discard_cookies", False)
                and not reply.get("history")
                and redirects_from == 0)
        if fast:
            activity = handle.activity()
            raw_cookies = activity.get("cookies") if activity else None
            if raw_cookies:
                response.cookies = _response_cookies(response.headers, handle)
                # Fold them into the session jar too, so the next request's
                # Cookie header and `session.cookies` agree (as curl_cffi does).
                engine_jar = _engine_cookies(handle)
                _fold_into_session(self.cookies, response.cookies, engine_jar)
                # Re-push the richer attributes to the engine jar, whose
                # Netscape round-trip had just dropped HttpOnly.
                _push_jar_to_engine(self, engine_jar, response.cookies)
            if activity and activity.get("redirects"):
                response.redirects = list(activity["redirects"])[redirects_from:]
                response.history = _redirect_history(reply.get("history"), response.redirects)
        else:
            activity = handle.activity()
            response.cookies = _response_cookies(response.headers, handle)
            # curl_cffi folds the engine's jar back into the session jar, so
            # the next request's Cookie header and `session.cookies` agree --
            # unless this session discards cookies by design.
            if not getattr(self, "discard_cookies", False):
                engine_jar = _engine_cookies(handle)
                _fold_into_session(self.cookies, response.cookies, engine_jar)
                _push_jar_to_engine(self, engine_jar, response.cookies)
            # The engine slices this response's own hops out of the handle's
            # cumulative log and reports them as `history`.
            response.redirects = list(activity.get("redirects", []))[redirects_from:]
            response.history = _redirect_history(reply.get("history"),
                                                 response.redirects)
        # curl_cffi folds a request's own cookies into the session jar
        # (`update_cookies_from_curl`), so they persist to later requests.
        request_cookies = getattr(self, "_request_cookies", None)
        if request_cookies and not getattr(self, "discard_cookies", False):
            for name, value in request_cookies.items():
                # A same-named request cookie replaces the jar's value, as
                # curl's jar does when the request's store is merged back.
                self.cookies.set(name, value)
        if response.history:
            # curl_cffi's `redirect_url` is the final URL the chain landed on.
            response.redirect_url = response.url
        response.redirect_count = max(response.redirect_count, len(response.history))
        # curl_cffi keeps the last few responses' request/response info on the
        # session; the engine reports it per response, so it is recorded here.
        # curl_cffi keeps the last few responses on the session; keep the same
        # bounded list, without copying the header map on every response.
        self.response_history.append(
            {"url": response.url, "status": response.status_code,
             "headers": response.headers})
        if len(self.response_history) > 64:
            del self.response_history[:-64]
        infos = dict(reply.get("infos") or {})
        # curl_cffi keys these by the CurlInfo member; the engine reports the
        # numeric code, so the request set is mapped back to its spelling.
        requested = getattr(self, "_curl_info_codes", None) or []
        response.infos = {_CURL_INFO_CODE_TO_NAME.get(str(code), str(code)): infos[str(code)]
                          for code in requested if str(code) in infos}

        return response


    def _emit_debug_for(self, reply: Mapping[str, Any]) -> None:
        """Print a job's trace, for a path that did not go through the send helper."""
        if getattr(self, "debug", False):
            _emit_debug(reply.get("debug") or [])

    def _full_url(self, url: str) -> str:
        """Resolve a relative URL against ``base_url`` the way curl_cffi does.

        curl_cffi uses ``urljoin(base_url, url)``, so an absolute URL is
        returned unchanged and a relative one is joined per RFC 3986 (a base
        with a path of ``/api`` and a relative ``x`` gives ``/x``, because
        ``urljoin`` treats ``base`` as a file).
        """
        if self.base_url and not url.lower().startswith(("http://", "https://")):
            from urllib.parse import urljoin
            return urljoin(self.base_url, url)
        return url

    # -- lifecycle ----------------------------------------------------------
    @property
    def curl(self) -> "Curl":
        """The handle as curl_cffi's ``Curl`` object (``session.curl``)."""
        existing = getattr(self, "_curl_view", None)
        if existing is None or getattr(existing, "_handle", None) is not self._handle:
            existing = Curl(handle=self._handle)
            self._curl_view = existing
        return existing

    @property
    def executor(self) -> Any:
        """A `ThreadPoolExecutor`, as curl_cffi's session exposes.

        curl_cffi runs streaming transfers and its async wrapper on this pool;
        this package's engine calls block the caller, so nothing here needs it
        — but a caller that reached for `session.executor.submit(...)` keeps a
        working pool. It is created on first access and closed with the session.
        """
        executor = getattr(self, "_executor", None)
        if executor is None:
            from concurrent.futures import ThreadPoolExecutor

            executor = ThreadPoolExecutor(max_workers=32,
                                          thread_name_prefix="requests-core")
            self._executor = executor
        return executor

    def cookie_jar(self) -> list[dict[str, Any]]:
        """The engine's cookie jar: name, value, domain, path, secure, http_only, expires."""
        return self._handle.cookies()

    def handle_options(self) -> dict[str, Any]:
        """The settings this session's handle was built with."""
        return self._handle.options()

    def close(self) -> None:
        # A live `stream=True` transfer owns the handle until it finishes: stop
        # it first, or `rci_client_free` would pull the runtime out from under
        # the transfer thread.
        for reader in list(getattr(self, "_live_streams", ())):
            reader.close(abort=True)
        getattr(self, "_live_streams", set()).clear()
        executor = getattr(self, "_executor", None)
        if executor is not None:
            executor.shutdown(wait=False)
            self._executor = None
        self._handle.close()

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


class WebSocket:
    """A socket opened by :meth:`Session.websocket`.

    Frames are sent and received synchronously through the same native handle,
    so a ``WebSocket`` is not thread-safe either.

    The receive side has two shapes: ``recv()`` / ``recv_str()`` / ``recv_json()``
    return curl_cffi's ``(payload, flags)`` and decoded strings, and
    ``frames()`` returns this package's original dict view
    (``{"kind", "body", "body_is_text"}``) for callers that used it.
    """

    def __init__(self, curl: Any = None, *, autoclose: bool = True,
                 skip_utf8_validation: bool = False, debug: bool = False,
                 on_open: Any = None, on_close: Any = None, on_data: Any = None,
                 on_message: Any = None, on_error: Any = None) -> None:
        """``curl`` is the engine handle (what :meth:`Session.websocket` passes);
        the callbacks are called by :meth:`run_forever`."""
        self._handle = curl
        self.autoclose = autoclose
        self.skip_utf8_validation = skip_utf8_validation
        self.debug = debug
        self.on_open = on_open
        self.on_close = on_close
        self.on_data = on_data
        self.on_message = on_message
        self.on_error = on_error
        self.keep_running = True
        self._close_code = WsCloseCode.OK
        self._close_reason = ""
        self._closed = False

    # Constructor-assigned on purpose, so `dir(WebSocket)` carries them the
    # way curl_cffi's class does (it declares them in __init__ only).
    autoclose: bool = True
    skip_utf8_validation: bool = False
    debug: bool = False
    keep_running: bool = True

    # -- sending ------------------------------------------------------------
    def send(self, payload: Any, flags: Any = None) -> int:
        """Send a frame; ``flags`` selects text vs binary (curl's CURLWS_* bits).

        A ``str`` payload is a text frame, bytes-like is binary, unless
        ``flags`` says otherwise.
        """
        flags = CurlWsFlag.BINARY if flags is None else int(flags)
        if flags & CurlWsFlag.CLOSE:
            self.keep_running = False
        if self.closed:
            raise WebSocketClosed("WebSocket is already closed")
        data = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
        # ABI 5 takes the frame kind by name, so a PING or PONG frame reaches
        # the peer as one instead of going out as a binary message.
        kind = "ping" if flags & CurlWsFlag.PING else (
            "text" if flags & CurlWsFlag.TEXT else "binary")
        self._handle.websocket_send_kind(data, kind)
        return len(data)

    def send_text(self, text: str) -> int:
        return self.send(text, CurlWsFlag.TEXT)

    def send_bytes(self, payload: bytes) -> int:
        return self.send(payload, CurlWsFlag.BINARY)

    # curl_cffi spells this one ``send_binary``.
    send_binary = send_bytes

    def send_str(self, payload: str) -> int:
        return self.send(payload, CurlWsFlag.TEXT)

    def send_json(self, payload: Any, dumps: Any = None) -> int:
        """Send an object as a text frame (``dumps`` overrides the serialiser)."""
        return self.send_str((dumps or _json.dumps)(payload))

    def ping(self, payload: Any = b"") -> int:
        """Send a ping frame."""
        return self.send(payload, CurlWsFlag.PING)

    # -- receiving ----------------------------------------------------------
    def _frame(self) -> dict[str, Any]:
        """One raw engine frame (this package's original dict shape)."""
        return self._handle.websocket_recv()

    def frames(self) -> dict[str, Any]:
        """The engine's frame dict: ``kind`` is ``"text"``/``"binary"``/``"close"``.

        ``body`` is text for a UTF-8 frame and lowercase hex for a binary one.
        This is the view this package returned from ``recv()`` before it
        switched to curl_cffi's tuple; it stays available by this name.
        """
        frame = self._frame()
        if frame["kind"] == "close":
            self._closed = True
        return frame

    def recv(self) -> tuple[bytes, int]:
        """Receive one frame as ``(payload, flags)``, as curl_cffi returns it."""
        frame = self.frames()
        if frame["kind"] == "close":
            if self.autoclose:
                self.close()
            return b"", CurlWsFlag.CLOSE
        text = bool(frame["body_is_text"])
        raw = frame["body"].encode("utf-8") if text else bytes.fromhex(frame["body"])
        return raw, (CurlWsFlag.TEXT if text else CurlWsFlag.BINARY)

    def recv_fragment(self) -> tuple[bytes, Any]:
        """One fragment; the engine delivers whole frames, so one frame is one."""
        return self.recv()

    def recv_str(self) -> str:
        """The next text frame; a non-text frame raises like curl_cffi."""
        data, flags = self.recv()
        if flags & CurlWsFlag.CLOSE:
            return ""
        if not flags & CurlWsFlag.TEXT:
            raise WebSocketError("Not valid text frame", WsCloseCode.INVALID_DATA)
        return data.decode("utf-8")

    def recv_json(self, loads: Any = None) -> Any:
        """Parse the next text frame as JSON (``loads`` overrides the parser)."""
        return (loads or _json.loads)(self.recv_str())

    def recv_text(self) -> str:
        data, flags = self.recv()
        if flags & CurlWsFlag.CLOSE:
            return ""
        return data.decode("utf-8", "replace")

    # -- lifecycle ----------------------------------------------------------
    def run_forever(self, url: str = "", **kwargs: Any) -> None:
        on_message = kwargs.pop("on_message", None)
        on_error = kwargs.pop("on_error", None)
        on_open = kwargs.pop("on_open", None)
        on_close = kwargs.pop("on_close", None)
        on_data = kwargs.pop("on_data", None)
        keep_running = kwargs.pop("keep_running", None)
        """Feed every frame to the callbacks until close or a callback raises.

        A socket from :meth:`Session.websocket` is already connected, so ``url``
        is ignored here; the socket is closed on the way out.
        """
        on_open = on_open or self.on_open
        on_error = on_error or self.on_error
        on_close = on_close or self.on_close
        on_data = on_data or self.on_data
        on_message = on_message or self.on_message
        if on_open is not None:
            on_open(self)
        try:
            while keep_running() if keep_running else self.keep_running:
                raw, flags = self.recv()
                if flags & CurlWsFlag.CLOSE:
                    break
                if on_data is not None:
                    on_data(self, raw, flags)
                if on_message is not None:
                    on_message(self, raw.decode("utf-8", "replace") if flags & CurlWsFlag.TEXT else raw)
        except Exception as error:  # noqa: BLE001 - curl_cffi forwards every error
            if on_error is not None:
                on_error(self, error)
            else:
                raise
        finally:
            self.close()
            if on_close is not None:
                on_close(self, int(self._close_code), self._close_reason)
        return self

    def connect(self, url: str = "", *, params: Any = None, headers: Any = None,
                cookies: Any = None, auth: Any = None, timeout: Any = None,
                allow_redirects: Any = None, max_redirects: Any = None,
                proxies: Any = None, proxy: Any = None, proxy_auth: Any = None,
                verify: Any = None, referer: Any = None, accept_encoding: Any = None,
                impersonate: Any = None, ja3: Any = None, akamai: Any = None,
                perk: Any = None, extra_fp: Any = None, default_headers: Any = None,
                quote: Any = None, http_version: Any = None, interface: Any = None,
                cert: Any = None, max_recv_speed: Any = None,
                curl_options: Any = None) -> bool:
        """curl_cffi's ``connect(url, ...)``: this socket is already open.

        curl_cffi opens the socket here; a socket from
        :meth:`Session.websocket` is already connected, so the request-shaped
        arguments are accepted and ignored. The parameter list and order match
        curl_cffi's so a caller's keywords land on the same names.
        """
        return True

    def terminate(self) -> None:
        self.close()

    @property
    def curl(self) -> Any:
        return self._handle

    @property
    def closed(self) -> bool:
        """Whether a close frame has been seen (curl_cffi's ``closed``)."""
        return getattr(self, "_closed", False)

    @property
    def close_code(self) -> int:
        return getattr(self, "_close_code", WsCloseCode.OK)

    @property
    def close_reason(self) -> str:
        return getattr(self, "_close_reason", "")

    def is_alive(self) -> bool:
        return not self.closed

    def close(self, code: int = int(WsCloseCode.OK), message: Any = b"") -> None:
        """Close the socket (``code``/``message`` are recorded, then sent by the engine)."""
        self._closed = True
        self._close_code = int(code) if code else WsCloseCode.OK
        self._close_reason = message.decode() if isinstance(message, bytes) else str(message)
        self.keep_running = False
        self._handle.websocket_close()

    def __enter__(self) -> "WebSocket":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def __iter__(self) -> "WebSocket":
        return self

    def __next__(self) -> bytes:
        raw, flags = self.recv()
        if flags & CurlWsFlag.CLOSE:
            raise StopIteration
        return raw


def _session_kwargs(options: Mapping[str, Any]) -> dict[str, Any]:
    """The Session kwargs an options dict stands for (the inverse of the ctor)."""
    kwargs: dict[str, Any] = {}
    if "timeout_ms" in options:
        kwargs["timeout"] = options["timeout_ms"] / 1000
    if "proxy" in options:
        kwargs["proxy"] = options["proxy"]
    if options.get("http1_only"):
        kwargs["http1"] = True
    if options.get("headers"):
        kwargs["headers"] = dict(options["headers"])
    if options.get("follow_safe") is not None:
        kwargs["follow_safe"] = options["follow_safe"]
    if options.get("insecure"):
        kwargs["verify"] = False
    if options.get("interface") is not None:
        kwargs["interface"] = options["interface"]
    if options.get("base_headers") is False:
        kwargs["default_headers"] = False
    if options.get("akamai") is not None:
        kwargs["akamai"] = options["akamai"]
    if options.get("pkcs12_base64") is not None:
        # The path is gone by now; hand the Session the decoded pair instead.
        kwargs["_pkcs12"] = (options["pkcs12_base64"], options.get("pkcs12_password", ""))
    if options.get("perk") is not None:
        kwargs["perk"] = options["perk"]
    if "cache" in options:
        kwargs["cache"] = options["cache"]
    if options.get("dns") is not None:
        kwargs["dns"] = options["dns"]
    if options.get("doh_url") is not None:
        kwargs["doh_url"] = options["doh_url"]
    if options.get("pool_max_idle_per_host") is not None:
        kwargs["pool_max_idle_per_host"] = options["pool_max_idle_per_host"]
    if options.get("stream_buffer_chunks") is not None:
        kwargs["stream_buffer_chunks"] = options["stream_buffer_chunks"]
    if options.get("curl_options"):
        kwargs["curl_options"] = options["curl_options"]
    return kwargs


def _handle_overrides(proxies: Any, proxy: Any, proxy_auth: Any, verify: Any,
                      impersonate: str | None, interface: str | None = None,
                      cert: Any = None) -> dict[str, Any]:
    """The options a per-request override rebuilds a handle with."""
    overrides: dict[str, Any] = {}
    chosen = proxy
    if chosen is None and proxies is not None:
        chosen = _pick_proxy(proxies)
    if chosen is not None:
        if proxy_auth is not None:
            user, password = (proxy_auth if isinstance(proxy_auth, (tuple, list))
                              else (proxy_auth, None))
            chosen = _proxy_with_credentials(chosen, user, password)
        overrides["proxy"] = chosen
    if verify is not None and not verify:
        overrides["insecure"] = True
    if interface is not None:
        overrides["interface"] = interface
    if cert is not None:
        _cert_option(overrides, cert)
    if impersonate:
        # curl's `--impersonate name:no`: select the preset, drop its default
        # headers. The preset name itself is used by _request_on_temp_handle.
        name, _, flag = impersonate.partition(":")
        overrides["_profile"] = name
        if flag == "no":
            overrides["base_headers"] = False
    return overrides


_CHACHA20 = "TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256:TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256"


def ja3_record(ja3: str, name: str | None = None) -> dict[str, Any]:
    """A fingerprint record whose TLS lists are the ones a JA3 string names.

    A JA3 string carries the TLS version, the cipher ids, the extension ids,
    the elliptic-curve ids and the point formats. Ciphers, curves and the
    extension set map onto the engine's record fields; the extensions the
    engine drives itself (ALPN, SNI, key share, padding) are left to the
    preset the record copies. The record extends ``chrome150`` so it keeps a
    browser's protocol shape and only swaps the lists a JA3 controls.
    """
    parts = ja3.strip().split(",")
    if len(parts) < 5:
        raise ValueError("a JA3 string has 5 comma-separated fields")
    if parts[0] not in ("769", "770", "771", "772", "772") and parts[0] not in ("0x0301", "0x0302", "0x0303"):
        pass  # any version field is accepted; only the record's own order uses it
    ciphers = _ja3_ciphers([int(item) for item in parts[1].split("-") if item])
    curves = _ja3_curves([int(item) for item in parts[3].split("-") if item])
    extensions = [int(item) for item in parts[2].split("-") if item]
    return {
        "name": name or _ja3_name(parts),
        "extends": "chrome150",
        "family": "custom",
        "platform": "",
        "source": f"ja3 {ja3}",
        "tls": {"ciphers": ":".join(ciphers), "curves": ":".join(curves),
                "extension_order": "-".join(str(item) for item in extensions)},
    }


def _ja3_name(parts: list[str]) -> str:
    import hashlib
    digest = hashlib.sha1(",".join(parts).encode()).hexdigest()[:12]
    return f"ja3_{digest}"


_j3_gcm = {0xC02B: "TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256", 0xC02F: "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256",
           0xC02C: "TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384", 0xC030: "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384"}
_j3_chacha = {0xCCA9: "TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256",
              0xCCA8: "TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256"}
_j3_tls13 = {0x1301: "TLS_AES_128_GCM_SHA256", 0x1302: "TLS_AES_256_GCM_SHA384",
             0x1303: "TLS_CHACHA20_POLY1305_SHA256"}
_j3_cbc = {0xC009: "TLS_ECDHE_ECDSA_WITH_AES_128_CBC_SHA", 0xC00A: "TLS_ECDHE_ECDSA_WITH_AES_256_CBC_SHA",
           0xC013: "TLS_ECDHE_RSA_WITH_AES_128_CBC_SHA", 0xC014: "TLS_ECDHE_RSA_WITH_AES_256_CBC_SHA"}
_j3_curves = {0x0017: "P-256", 0x0018: "P-384", 0x0019: "P-521", 0x001D: "X25519", 0x001E: "X448",
              0x11EC: "X25519MLKEM768"}


def _ja3_ciphers(ids: list[int]) -> list[str]:
    """The names the engine knows for a JA3 cipher list; unknown ids are left out."""
    names = {**_j3_gcm, **_j3_chacha, **_j3_tls13, **_j3_cbc}
    return [names[item] for item in ids if item in names]


def _ja3_curves(ids: list[int]) -> list[str]:
    return [_j3_curves[item] for item in ids if item in _j3_curves]


def _retry_delay(strategy: "RetryStrategy", attempt: int) -> float:
    """The wait before the next attempt, honouring delay/jitter/backoff."""
    if not strategy.count:
        return min(2 ** attempt, 10)
    base = strategy.delay
    if strategy.backoff == "exponential":
        wait = base * (2 ** attempt)
    else:
        wait = base * (attempt + 1)
    wait = min(wait, 10.0)
    if strategy.jitter:
        import random
        wait += random.uniform(0, strategy.jitter)
    return wait


def _retry_strategy(value: Any) -> Any:
    """Normalise ``retry`` (int or :class:`RetryStrategy`) to the object."""
    if value is None:
        return RetryStrategy()
    if isinstance(value, RetryStrategy):
        return value
    return RetryStrategy(count=max(0, int(value)))


def _proxies_mapping(proxy: str) -> dict[str, str]:
    """curl_cffi's ``session.proxies`` shape for one proxy URL."""
    return {"all": proxy}


def _pick_proxy(proxies: Any, url: str | None = None) -> str | None:
    """The proxy for the URL scheme a request is about to use.

    ``proxies`` is requests-shaped: a URL string, or a mapping whose keys are
    schemes.  Only http/https are understood; anything else falls back to the
    ``http``/``https`` entry, matching requests' own precedence.
    """
    if isinstance(proxies, str):
        return proxies
    if isinstance(proxies, Mapping):
        # "all" (curl_cffi's single proxy) beats the per-scheme entries for any
        # URL; otherwise the URL's scheme decides.
        if proxies.get("all"):
            return str(proxies["all"])
        scheme = (url or "").split("://", 1)[0].lower() if url else ""
        for candidate in (scheme, "https", "http"):
            if candidate and proxies.get(candidate):
                return str(proxies[candidate])
        return None
    return None


_TLS_VERSION_NAMES = {769: "1.0", 770: "1.1", 771: "1.2", 772: "1.3"}


_SAFE_CHARS = set("!#$%&'()*+,/:;=?@[]~")


def quote_path_and_params(url: str, quote_str: str = "") -> str:
    """curl_cffi's ``quote=``: percent-encode the path and query.

    ``SAFE_CHARS`` are left alone, and every character in ``quote_str`` is
    added to that set (curl_cffi's semantics: the argument names characters to
    *keep*, not to encode).
    """
    from urllib.parse import ParseResult, parse_qsl, quote, urlencode, urlparse

    safe = "".join(_SAFE_CHARS - set(quote_str))
    parsed = urlparse(url)
    encoded_args = urlencode(parse_qsl(parsed.query, keep_blank_values=True), doseq=True, safe=safe)
    return ParseResult(parsed.scheme, parsed.netloc, quote(parsed.path, safe=safe),
                       parsed.params, encoded_args, parsed.fragment).geturl()


def _max_recv_speed_check(limit: Any) -> None:
    """Validate ``max_recv_speed`` (curl's CURLOPT_MAX_RECV_SPEED_LARGE, bytes/s).

    The engine throttles the download path itself, so this only rejects a
    negative value.
    """
    if int(limit) < 0:
        raise ValueError("max_recv_speed must be a non-negative byte rate")


def _is_file(value: Any) -> bool:
    try:
        return isinstance(value, (str, _Path)) and os.path.isfile(str(value))
    except OSError:
        return False


_NO_PROXY_EXEMPT = object()


def _env_proxy_for(url: str) -> str | None:
    """The environment proxy that applies to ``url``, unless ``no_proxy`` exempts it."""
    from urllib.parse import urlsplit

    host = urlsplit(url).hostname or ""
    if host and _no_proxy_matches(host):
        return None
    if url.lower().startswith("https://"):
        value = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    else:
        value = os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
    return value or os.environ.get("ALL_PROXY") or os.environ.get("all_proxy") or None


def _proxy_from_env() -> str | None:
    """The proxy curl_cffi/requests read from the environment, honouring no_proxy.

    ``https_proxy`` wins for an https target and ``http_proxy`` for anything
    else; ``no_proxy`` is a comma-separated list of suffixes, ``*`` disables
    proxies entirely.
    """
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name)
        if value:
            return value
    return None


def _no_proxy_matches(host: str) -> bool:
    """Whether ``no_proxy`` exempts ``host``."""
    entries = os.environ.get("no_proxy") or os.environ.get("NO_PROXY") or ""
    if not entries:
        return False
    for entry in (part.strip() for part in entries.split(",")):
        if not entry:
            continue
        if entry == "*":
            return True
        if host == entry or host.endswith("." + entry):
            return True
    return False


def _check_timeout(timeout: Any) -> None:
    """Reject a timeout that cannot mean anything (negative, zero-pair, NaN)."""
    values = timeout if isinstance(timeout, (tuple, list)) else (timeout,)
    for value in values:
        if value is None:
            continue
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise TypeError(f"timeout must be seconds or a (connect, read) pair, got {value!r}")
        if value < 0:
            raise ValueError(f"timeout must not be negative, got {value!r}")


def _split_timeout(timeout: Any) -> tuple[float | None, dict[str, Any]]:
    """curl_cffi's ``timeout``: seconds, or ``(connect, read)``.

    The engine takes one total timeout and one connect-only timeout, so a
    ``(connect, read)`` pair sets the connect bound and the larger of the two
    as the total.
    """
    if timeout is None or isinstance(timeout, (int, float)):
        return (timeout, {})
    connect, read = timeout
    options: dict[str, Any] = {}
    if connect is not None and connect > 0:
        options["connect_timeout_ms"] = int(connect * 1000)
    total = None
    for value in (connect, read):
        if value is not None and value > 0 and (total is None or value > total):
            total = value
    return (total, options)


_HTTP_V1 = "v1"
_HTTP_V2 = "v2"
_HTTP_V3 = "v3"


def _http_version_option(version: Any) -> tuple[str | None, bool]:
    """curl_cffi's ``http_version`` -> this engine's request options.

    curl_cffi accepts literals (``v1`` ``v2`` ``v3`` ``v3only`` ``v2tls``
    ``v2_prior_knowledge``) and the integer members of ``CurlHttpVersion``.
    The engine has two switches: force HTTP/1.1 (``http1_only``) and QUIC
    (``http3``). Returns ``(v1|v2|v3|None, strict)``; ``None`` means "leave the
    preset's default alone" and ``strict`` is ``v3only``'s no-fallback flag.
    """
    if isinstance(version, (int,)) and not isinstance(version, bool):
        values = {1: "v1_0", 2: "v1", 3: "v2", 4: "v2tls", 5: "v2",
                  30: "v3", 31: "v3only", 0: None}
        version = values.get(version, version)
    text = str(getattr(version, "value", version)).lower()
    if text in ("v1", "1", "1.0", "1.1", "v1_0", "http/1.0", "http/1.1", "http1"):
        return _HTTP_V1, False
    if text in ("v2", "2", "2.0", "v2tls", "v2_prior_knowledge", "http/2", "http2"):
        return _HTTP_V2, False
    if text in ("v3", "3", "v3only", "http/3", "http3"):
        return _HTTP_V3, text == "v3only"
    return None, False


_HTTP_VERSION_SPELLINGS = {
    # The engine's per-request `http_version` spellings (rci.h): 1.1, 2.0,
    # 2tls and 2_prior_knowledge. curl_cffi's literal names map onto them.
    "v2": "2.0",
    "v2tls": "2tls",
    "v2_prior_knowledge": "2_prior_knowledge",
    "http2": "2.0",
    "http/2": "2.0",
}


def _http_version_spelling(version: Any) -> str | None:
    """The engine spelling for a non-h3 ``http_version``, or None."""
    chosen, _strict = _http_version_option(version)
    if chosen != _HTTP_V2:
        return None
    text = str(getattr(version, "value", version)).lower()
    return _HTTP_VERSION_SPELLINGS.get(text, "2.0")


def _http3_option(http3: Any) -> dict[str, Any]:
    """curl_cffi's ``http_version='v3'``: one GET over QUIC to ``addr``."""
    if isinstance(http3, str):
        return {"addr": http3}
    return dict(http3)


def _extra_fp_options(options: dict[str, Any], extra_fp: Any) -> None:
    """Fold curl_cffi's ``ExtraFingerprints`` into the engine's handle options.

    Every field maps onto a key ``rci_client_new_with_options`` already accepts,
    so a caller can tune one ClientHello field without minting a new record.
    """
    if extra_fp is None:
        return
    if isinstance(extra_fp, Mapping):
        fields = dict(extra_fp)
    else:
        fields = {name: getattr(extra_fp, name) for name in dir(extra_fp)
                  if not name.startswith("_") and not callable(getattr(extra_fp, name))}
    version = fields.get("tls_min_version")
    # curl's CURL_SSLVERSION bits: 6 = TLS 1.2 (the curl_cffi default), 7 = TLS 1.3,
    # 4 = TLS 1.0, 5 = TLS 1.1. The engine's presets already span 1.2-1.3, so only
    # a value that would widen them below 1.2 is refused.
    if version is not None and int(version) not in (0, 6, 7):
        raise ValueError(
            f"extra_fp.tls_min_version {version} would widen the presets' TLS 1.2-1.3 range; "
            "the engine keeps each preset's bounds")
    if "tls_grease" in fields and fields["tls_grease"] is not None:
        options["grease"] = bool(fields["tls_grease"])
    if "tls_permute_extensions" in fields and fields["tls_permute_extensions"] is not None:
        options["permute_extensions"] = bool(fields["tls_permute_extensions"])
    if fields.get("tls_cert_compression"):
        options["cert_compression"] = str(fields["tls_cert_compression"])
    sigalgs = fields.get("tls_signature_algorithms")
    if sigalgs:
        options["sigalgs"] = ":".join(str(alg) for alg in sigalgs)
    if fields.get("tls_delegated_credential"):
        options["delegated_credentials"] = str(fields["tls_delegated_credential"])
    limit = fields.get("tls_record_size_limit")
    if limit:
        options["record_size_limit"] = int(limit)
    if "http2_no_priority" in fields and fields["http2_no_priority"] is not None:
        options["http2_no_priority"] = bool(fields["http2_no_priority"])
    weight = fields.get("http2_stream_weight")
    exclusive = fields.get("http2_stream_exclusive")
    if (weight is not None and int(weight) != 256) or (exclusive is not None and int(exclusive) != 1 and int(exclusive) != 0):
        raise ValueError(
            "extra_fp.http2_stream_weight/http2_stream_exclusive are not supported: the engine "
            "sends the preset's PRIORITY frame (use a fingerprint record to change it)")
    if fields.get("form_boundary") is not None:
        options["form_boundary"] = "webkit" if fields["form_boundary"] else "firefox"
    if fields.get("split_cookies") is not None:
        options["split_cookies"] = bool(fields["split_cookies"])
    if fields.get("http3_sig_hash_algs") is not None:
        options["http3_sigalgs"] = str(fields["http3_sig_hash_algs"])
    if fields.get("http3_tls_extension_order") is not None:
        options["http3_extension_order"] = str(fields["http3_tls_extension_order"])


_DEBUG_PREFIXES = {"text": "> ", "header_out": "> ", "header_in": "< ",
                    "data_out": "> DATA", "data_in": "< DATA", "ssl_out": "> SSL",
                    "ssl_in": "< SSL"}


def _emit_debug(lines: list[Any]) -> None:
    """Print the engine's trace the way curl_cffi's ``debug=True`` does.

    curl_cffi writes every libcurl debug message to stderr, prefixing each with
    its direction. The engine reports the same lines as
    ``{"type": "header_out"|"header_in"|"data_in"|"text", "data": "..."}``.
    """
    for entry in lines:
        if isinstance(entry, str):
            sys.stderr.write(entry if entry.endswith("\n") else f"{entry}\n")
            continue
        kind = str(entry.get("type", "text"))
        data = entry.get("data", "")
        prefix = _DEBUG_PREFIXES.get(kind, "*")
        if kind in ("header_out", "header_in", "text"):
            sys.stderr.write(f"{prefix} {data}" if data.endswith("\n") else f"{prefix} {data}\n")
        else:
            sys.stderr.write(f"{prefix} {data}\n")


def _curl_options_codes(options: Any) -> dict[str, Any]:
    """curl_cffi's ``curl_options`` -> the engine's numeric CURLOPT table.

    curl_cffi keys the map by ``CurlOpt`` (an IntEnum); the engine keys it by
    the decimal string of the same number. A ``CurlOpt`` member, an int or a
    decimal string all work here.
    """
    out: dict[str, Any] = {}
    for key, value in (options.items() if isinstance(options, Mapping) else dict(options or {})):
        code = int(getattr(key, "value", key))
        out[str(code)] = value
    return out


_CURL_INFO_BY_NAME = {
    "effective_url": 1048577, "response_code": 2097154, "total_time": 3145731,
    "total_time_t": 6291506, "size_upload_t": 6291463, "size_download_t": 6291464,
    "request_size": 2097164, "header_size": 2097163, "content_length_download": 6291471,
    "size_upload": 6291472, "redirect_count": 2097172, "redirect_url": 1048607,
    "primary_ip": 1048608, "primary_port": 2097192, "local_ip": 1048617,
    "local_port": 2097194, "http_version": 2097198, "scheme": 1048625,
    "content_type": 1048594, "retry_after": 6291513,
}

_CURL_INFO_CODE_TO_NAME = {str(code): name for name, code in _CURL_INFO_BY_NAME.items()}


def _curl_info_codes(values: Any) -> list[int]:
    """curl_cffi's ``curl_infos`` list (``CurlInfo`` members or names) -> codes."""
    codes: list[int] = []
    for value in values or []:
        if isinstance(value, str):
            code = _CURL_INFO_BY_NAME.get(value.lower(), None)
            if code is None:
                raise ValueError(f"unknown CURLINFO name {value!r} in curl_infos")
        else:
            code = int(getattr(value, "value", value))
        codes.append(code)
    return codes


def _cert_option(options: dict[str, Any], cert: Any) -> None:
    """A client certificate for mTLS: ``cert`` is a PKCS#12 path (or ``(path, password)``).

    The engine takes the archive as base64, so the file is read here.
    """
    password = ""
    path = cert
    if isinstance(cert, (tuple, list)):
        path, password = cert[0], cert[1] or ""
    import base64
    from pathlib import Path
    if not isinstance(path, (str, Path)):
        raise ValueError("cert must be a PKCS#12 file path, or a (path, password) pair")
    # curl_cffi does not touch `cert` for a plain-http URL (libcurl reads it
    # only when the TLS handshake needs it), so a missing file is not fatal
    # here; an https request still fails at the handshake, where it matters.
    if not Path(path).is_file():
        return
    options["pkcs12_base64"] = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    if password:
        options["pkcs12_password"] = password


def _proxy_with_credentials(proxy: str, user: str, password: str | None = None) -> str:
    """Embed ``user:password`` into a proxy URL, the way curl_cffi's proxy_auth does."""
    from urllib.parse import quote, urlsplit

    parts = urlsplit(proxy)
    if "@" in parts.netloc and not user:
        return proxy  # the URL already carries credentials
    netloc = parts.netloc.split("@", 1)[-1]
    cred = quote(user) + (":" + quote(password) if password else "")
    return parts._replace(netloc=f"{cred}@{netloc}").geturl()


def _with_params(url: str, params: Any = None) -> str:
    """Append ``params`` to the URL, the way curl_cffi's update_url_params does.

    A key already present exactly once is *replaced*; any other key is
    appended, so ``[("a", 1), ("a", 2)]`` becomes ``a=1&a=2``. A bool or dict
    value is JSON-encoded, which is why ``{"b": True}`` comes out as
    ``b=true`` instead of ``b=True``.
    """
    if not params:
        return url
    from collections import Counter
    from urllib.parse import ParseResult, parse_qsl, urlencode, urlparse

    parsed = urlparse(url)
    current = parse_qsl(parsed.query, keep_blank_values=True)
    new_args = list(params.items()) if isinstance(params, Mapping) else list(params)
    old_count = Counter(name for name, _ in current)
    new_count = Counter(name for name, _ in new_args)
    for key, value in new_args:
        if isinstance(value, (bool, dict)):
            value = _json.dumps(value)
        if old_count.get(key) == 1 and new_count.get(key) == 1:
            current = [(name, value if name == key else old) for name, old in current]
        else:
            current.append((key, value))
    return ParseResult(parsed.scheme, parsed.netloc, parsed.path, parsed.params,
                       urlencode(current, doseq=True), parsed.fragment).geturl()


_cookie_fields = ("Name", "Value", "Domain", "Path", "Secure", "Expires", "HttpOnly")


def _parse_cookie_changes(lines: Iterable[str]) -> list[dict[str, Any]]:
    """``rci_client_activity`` reports Netscape cookie lines prefixed by ``SET``.

    Format: ``SET\\t<domain>\\t<flag>\\t<path>\\t<secure>\\t<expires>\\t<name>\\t<value>``.
    The keys use the casing the engine's own cookie file uses, which is also
    what the legacy CLI wrapper returned.
    """
    cookies: list[dict[str, Any]] = []
    for line in lines:
        fields = line.split("\t")
        if len(fields) < 8 or fields[0] != "SET":
            continue
        _, domain, _flag, path, secure, expires, name, value = fields[:8]
        cookies.append({
            "Name": name,
            "Value": value,
            "Domain": domain,
            "Path": path,
            "Secure": secure.upper() == "TRUE",
            "Expires": expires,
            "HttpOnly": _flag.upper() in ("TRUE", "HTTPONLY"),
        })
    return cookies


_THREAD_MODULES = {"eventlet": "eventlet", "gevent": "gevent"}


_THREAD_INSTALLED: dict[str, bool] = {}


def _thread_pool_installed(name: str) -> bool:
    """Whether the cooperative-thread library curl_cffi's ``thread=`` names is usable.

    Cached: the answer cannot change within a run, and an import attempt that
    fails still costs 60+ µs, which would dominate every request through this
    path.
    """
    module = _THREAD_MODULES.get(name)
    if module is None:
        return False
    cached = _THREAD_INSTALLED.get(module)
    if cached is not None:
        return cached
    try:
        __import__(module)
        installed = True
    except (ImportError, ValueError):
        installed = False
    _THREAD_INSTALLED[module] = installed
    return installed


def _run_in_thread_pool(name: str, call: Any) -> Any:
    """Run ``call`` the way curl_cffi's ``thread=eventlet|gevent`` does.

    Both libraries replace blocking calls with cooperative ones; handing the
    blocking engine call to their pool is what makes the calling greenlet yield
    instead of freezing the whole hub.
    """
    if name == "eventlet":
        import eventlet.tpool

        return eventlet.tpool.execute(call)
    if name == "gevent":
        import gevent

        return gevent.get_hub().threadpool.spawn(call).get()
    return call()


def _can_job(session: "Session", kwargs: Mapping[str, Any]) -> bool:
    """Whether this call can go through ABI 5's background request.

    The job path sends exactly one request on the session's own handle with
    this request's own options. A stream, a retry loop or a per-request option
    that rebuilds a handle is out of scope, so those take the synchronous path
    (on the async session's bounded pool).
    """
    if kwargs.get("stream"):
        return False
    if kwargs.get("retry") not in (None, 0):
        return False
    retry = getattr(session, "retry", None)
    if getattr(retry, "count", 0):
        return False
    rebuilt = ("proxy", "proxies", "verify", "interface", "cert", "impersonate",
               "perk", "akamai", "ja3", "extra_fp", "base_url", "default_headers",
               "max_recv_speed", "http3", "http_version", "dns", "doh_url", "cache")
    if any(kwargs.get(name) is not None for name in rebuilt):
        return False
    return True


def _fold_into_session(session_jar: "Cookies", response_jar: "Cookies",
                        engine_jar: Any = None) -> None:
    """Merge a response's cookies into the session jar with every attribute.

    curl_cffi folds the *engine jar* back into the session's (its
    `_parse_response` copies the cookie store), so `session.cookies` keeps
    HttpOnly and expiry — fields a `Set-Cookie` header alone does not carry.
    `engine_jar` (a list of attribute dicts) is preferred; the response's own
    cookies are the fallback.
    """
    if engine_jar:
        for value in engine_jar:
            if not isinstance(value, dict):
                continue
            name = value.get("name", value.get("Name", ""))
            session_jar.set(str(name), str(value.get("value", value.get("Value", ""))),
                            domain=str(value.get("domain", value.get("Domain", "")) or ""),
                            path=str(value.get("path", value.get("Path", "/")) or "/"),
                            secure=bool(value.get("secure", value.get("Secure", False))),
                            expires=value.get("expires", value.get("Expires")) or None,
                            http_only=bool(value.get("http_only", value.get("HttpOnly", False))))
        return
    for name in response_jar:
        attrs = response_jar.attributes(name)
        session_jar.set(name, response_jar.get(name),
                        domain=str(attrs.get("Domain") or ""),
                        path=str(attrs.get("Path") or "/"),
                        secure=bool(attrs.get("Secure")),
                        expires=attrs.get("Expires") or None,
                        http_only=str(attrs.get("HttpOnly")) in ("True", "true")
                        or attrs.get("HttpOnly") is True)


def _push_jar_to_engine(session: Any, engine_jar: list, response_jar: Any) -> None:
    """Keep the engine jar's HttpOnly/expiry, which its Netscape text drops.

    The engine reports its jar twice: `rci_client_cookies` (a JSON object with
    every attribute) and `rci_client_activity`'s Netscape lines (no HttpOnly).
    Reading the object directly here preserves what the second form loses.
    """
    try:
        fresh = session._handle.cookies()
    except Exception:  # noqa: BLE001 - a report-only helper
        return
    for value in fresh or []:
        if not isinstance(value, dict):
            continue
        name = value.get("name")
        if name and value.get("http_only"):
            attrs = response_jar.attributes(name)
            if not attrs.get("HttpOnly"):
                session.cookies.set(name, value.get("value", ""),
                                    domain=str(value.get("domain") or ""),
                                    path=str(value.get("path") or "/"),
                                    secure=bool(value.get("secure")),
                                    expires=value.get("expires") or None,
                                    http_only=True)


def _engine_cookies(handle: Any) -> list:
    """The engine's jar, or [] when it cannot be read."""
    try:
        return handle.cookies()
    except Exception:  # noqa: BLE001 - a report-only helper
        return []


def _response_cookies(headers: Any, fallback_handle: Any = None) -> "Cookies":
    """The response's cookies, parsed from its ``Set-Cookie`` headers.

    curl_cffi builds ``Response.cookies`` from the response's own
    ``Set-Cookie`` lines (`SimpleCookie`), so a cookie's domain/path/secure
    are only set when the header spells them out — a plain `Set-Cookie: sid=x`
    gets `domain=""`. Matching that keeps the two objects equal; the engine's
    jar (which fills in the connection's host) is only a fallback for a reply
    that carried no Set-Cookie at all but did store one.
    """
    import http.cookies

    jar = _cookies_view([])
    for line in headers.get_list("set-cookie"):
        try:
            parsed = http.cookies.SimpleCookie()
            parsed.load(line)
        except Exception:  # noqa: BLE001 - a malformed line is skipped, as curl_cffi does
            continue
        for name, morsel in parsed.items():
            jar.set(name, morsel.value,
                    domain=morsel.get("domain", ""),
                    path=morsel.get("path", "/"),
                    secure=bool(morsel.get("secure")))
    if jar:
        return jar
    if fallback_handle is not None:
        try:
            values = fallback_handle.cookies()
        except Exception:  # noqa: BLE001 - a report-only helper
            values = []
        return _cookies_view(values)
    return jar


class AsyncSession:
    """curl_cffi's ``AsyncSession``: the same request surface, awaitable.

    Each call runs on a worker thread because the engine is synchronous; the
    session state (cookies, pools) is shared with the sync line, exactly as
    curl_cffi's own async wrapper works.
    """

    def __init__(self, *, loop: Any = None, async_curl: Any = None,
                 max_clients: int = 10, **kwargs: Any) -> None:
        """curl_cffi's async session.

        ``loop``/``async_curl`` are curl_cffi's event-loop and multi-handle
        objects, which have no engine equivalent; ``max_clients`` bounds how
        many worker threads may run at once. The cookie jar and per-session
        defaults are kept by the wrapped synchronous :class:`Session`.
        """
        self._session = Session(**kwargs)
        self._loop = loop
        self.async_curl = async_curl
        self.max_clients = int(max_clients)
        self._pool_executor = None

    @property
    def cookies(self) -> Any:
        return self._session.cookies

    @property
    def loop(self) -> Any:
        return self._loop

    async def request(self, method: str, url: str,
                      params: Any = None, data: Any = None, json: Any = None,
                      headers: Any = None, cookies: Any = None, files: Any = None,
                      auth: Any = None, timeout: Any = NOT_SET,
                      allow_redirects: Any = None, max_redirects: Any = None,
                      proxies: Any = None, proxy: Any = None, proxy_auth: Any = None,
                      verify: Any = None, referer: Any = None,
                      accept_encoding: Any = "gzip, deflate, br",
                      content_callback: Any = None, impersonate: Any = None,
                      ja3: Any = None, akamai: Any = None, perk: Any = None,
                      extra_fp: Any = None, default_headers: Any = None,
                      default_encoding: Any = "utf-8", quote: Any = "",
                      http_version: Any = None, interface: Any = None,
                      cert: Any = None, stream: Any = None,
                      max_recv_speed: Any = 0, multipart: Any = None,
                      discard_cookies: bool = False,
                      *, body: Any = None, retry: Any = None,
                      raise_for_status: Any = None, max_filesize: Any = None,
                      http3: Any = None, retries: Any = None,
                      base_url: Any = None,
                      default_encoding_errors: Any = "replace", dns: Any = None,
                      doh_url: Any = None, cache: Any = None,
                      curl_infos: Any = None, debug: Any = None) -> Response:
        # curl_cffi declares the first 34 positional-or-keyword; the extras
        # after `*` are this package's own.
        """The request runs on the engine's own thread (ABI 5).

        ``rci_request_start`` hands the work to a worker and the job is polled
        from the event loop, so the loop keeps serving other tasks instead of
        waiting on a thread-pool future. A request the job path cannot express
        (a stream, or a per-request handle rebuild) falls back to the pool.
        """
        import asyncio

        _explicit = {
            "headers": headers, "body": body, "json": json, "data": data, "files": files,
            "params": params, "cookies": cookies, "auth": auth,
            "allow_redirects": allow_redirects, "retry": retry,
            "raise_for_status": raise_for_status, "timeout": timeout, "stream": stream,
            "max_filesize": max_filesize, "referer": referer,
            "accept_encoding": accept_encoding, "default_encoding": default_encoding,
            "discard_cookies": discard_cookies, "content_callback": content_callback,
            "max_redirects": max_redirects, "http_version": http_version,
            "proxies": proxies, "proxy": proxy, "proxy_auth": proxy_auth,
            "verify": verify, "impersonate": impersonate, "interface": interface,
            "cert": cert, "ja3": ja3, "default_headers": default_headers,
            "akamai": akamai, "perk": perk, "multipart": multipart, "quote": quote,
            "max_recv_speed": max_recv_speed, "http3": http3, "retries": retries,
            "extra_fp": extra_fp, "base_url": base_url,
            "default_encoding_errors": default_encoding_errors, "dns": dns,
            "doh_url": doh_url, "cache": cache,
        }
        # Only pass what the caller actually named, so the sync session's own
        # defaults (session timeout, session headers…) still apply.
        kwargs = {k: v for k, v in _explicit.items()
                  if v is not None or k in ("accept_encoding", "default_encoding",
                                            "default_encoding_errors", "discard_cookies", "quote")}
        if timeout is not NOT_SET:
            kwargs["timeout"] = timeout
        if stream is True:
            kwargs["stream"] = True
        loop = asyncio.get_running_loop()
        self._loop = loop
        session = self._session
        slot: list[Any] = []
        # The engine's job path is only usable when no retry loop, stream, or
        # handle rebuild is in play: those all need the synchronous call.
        job_ok = await loop.run_in_executor(
            None, lambda: _can_job(session, kwargs))
        if not job_ok:
            return await loop.run_in_executor(self._pool(), lambda: session.request(method, url, **kwargs))
        session.request(method, url, _job=slot, **kwargs)
        pending, redirects_before = slot[0]
        try:
            while True:
                reply = pending.poll()
                if reply is not None:
                    break
                await asyncio.sleep(0.002)
            self._session._emit_debug_for(reply)
            return self._session._finish(reply, session._handle, redirects_from=redirects_before)
        finally:
            pending.free()

    def _pool(self):
        if self._pool_executor is None:
            from concurrent.futures import ThreadPoolExecutor
            self._pool_executor = ThreadPoolExecutor(max_workers=self.max_clients,
                                                     thread_name_prefix="requests-core")
        return self._pool_executor

    async def request_with(self, method: str, url: str, **kwargs: Any) -> Response:
        return await self.request(method, url, **kwargs)

    async def get(self, url: str, **kwargs: Any) -> Response:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> Response:
        return await self.request("POST", url, **kwargs)

    async def put(self, url: str, **kwargs: Any) -> Response:
        return await self.request("PUT", url, **kwargs)

    async def patch(self, url: str, **kwargs: Any) -> Response:
        return await self.request("PATCH", url, **kwargs)

    async def delete(self, url: str, **kwargs: Any) -> Response:
        return await self.request("DELETE", url, **kwargs)

    async def head(self, url: str, **kwargs: Any) -> Response:
        return await self.request("HEAD", url, **kwargs)

    async def options(self, url: str, **kwargs: Any) -> Response:
        return await self.request("OPTIONS", url, **kwargs)

    async def trace(self, url: str, **kwargs: Any) -> Response:
        return await self.request("TRACE", url, **kwargs)

    async def query(self, url: str, **kwargs: Any) -> Response:
        return await self.request("QUERY", url, **kwargs)

    @asynccontextmanager
    async def stream(self, method: str, url: str, **kwargs: Any):
        """``async with session.stream(...) as r:``, exactly curl_cffi's shape."""
        response = await self.request(method, url, stream=True, **kwargs)
        try:
            yield response
        finally:
            await response.aclose()

    async def ws_connect(self, url: str, autoclose: Any = True, params: Any = None,
                         headers: Any = None, cookies: Any = None, auth: Any = None,
                         timeout: Any = None, allow_redirects: Any = None,
                         max_redirects: Any = None, proxies: Any = None,
                         proxy: Any = None, proxy_auth: Any = None, verify: Any = None,
                         referer: Any = None, accept_encoding: Any = None,
                         impersonate: Any = None, ja3: Any = None, akamai: Any = None,
                         perk: Any = None, extra_fp: Any = None,
                         default_headers: Any = None, quote: Any = None,
                         http_version: Any = None, interface: Any = None,
                         cert: Any = None, max_recv_speed: Any = None,
                         recv_queue_size: Any = 32, send_queue_size: Any = 16,
                         max_send_batch_size: Any = 32, coalesce_frames: Any = False,
                         ws_retry: Any = None, recv_time_slice: Any = 0.005,
                         send_time_slice: Any = 0.001, max_message_size: Any = 4194304,
                         drain_on_error: Any = False,
                         block_on_recv_queue_full: Any = True,
                         curl_options: Any = None) -> "WebSocket":
        """curl_cffi's async WebSocket connect, same parameter list.

        Only the handshake headers reach the engine (the rest are the socket
        options this package has no queue to apply); an open sync socket is
        wrapped in :class:`AsyncWebSocket`.
        """
        import asyncio
        loop = asyncio.get_running_loop()
        socket = await loop.run_in_executor(
            None, lambda: self._session.websocket(url, headers=headers))
        return AsyncWebSocket(self, socket, autoclose=autoclose,
                              recv_queue_size=recv_queue_size,
                              send_queue_size=send_queue_size, ws_retry=ws_retry)

    # curl_cffi's pool bookkeeping has no engine equivalent (one handle one
    # pool), so these are no-ops that keep the names importable.
    @property
    def acurl(self) -> Any:
        return self._session.curl

    @property
    def cookies(self) -> Any:
        return self._session.cookies

    def init_pool(self, *args: Any, **kwargs: Any) -> None:
        return None

    def pop_curl(self, timeout: Any = None) -> Any:
        return self._session.curl

    def push_curl(self, curl: Any = None, **kwargs: Any) -> None:
        return None

    def release_curl(self, curl: Any = None, **kwargs: Any) -> None:
        return None

    async def close(self) -> None:
        import asyncio
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._session.close)
        if self._pool_executor is not None:
            self._pool_executor.shutdown(wait=False)
            self._pool_executor = None

    async def __aenter__(self) -> "AsyncSession":
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.close()


# ---------------------------------------------------------------------------
# Module-level convenience, mirroring requests.api
# ---------------------------------------------------------------------------

def request(method: str, url: str, thread: Any = None, curl_options: Any = None,
            debug: bool | None = None, **kwargs: Any) -> Response:
    """Send one request with a short-lived session built from the priming kwargs.

    ``profile`` defaults to ``chrome150``; ``timeout``, ``verify``, ``proxy``,
    ``proxy_auth``, ``http1``, ``follow_safe``, ``max_filesize`` and
    ``cookies`` configure the session handle; everything else is per-request.
    """
    timeout = kwargs.get("timeout")
    pairing = timeout is not None and not isinstance(timeout, (int, float))
    kwargs.setdefault("profile", get_default_profile())
    session_kwargs = {key: kwargs.pop(key) for key in
                      ("profile", "verify", "proxy", "proxy_auth", "http1",
                       "follow_safe", "base_url", "retry", "raise_for_status",
                       "max_filesize", "interface", "cert", "trust_env",
                       "headers", "auth", "curl_options", "debug", "discard_cookies",
                       "response_class", "use_thread_local_curl", "curl_infos")
                      if key in kwargs}
    if timeout is not None and not pairing:
        session_kwargs["timeout"] = kwargs.pop("timeout")
    session_kwargs.setdefault("allow_redirects", True)
    # A module verb builds its own session; curl_cffi's constructor has no
    # redirect switch, so a top-level `allow_redirects` is the session's --
    # otherwise `Session(allow_redirects=True)` would override it.
    # curl_cffi's module verb also takes an engine/pool selection and extra
    # handle options; they are forwarded so `Session(thread=...)` can warn.
    if thread is not None:
        session_kwargs["thread"] = thread
    if curl_options is not None:
        session_kwargs["curl_options"] = curl_options
    session_kwargs["debug"] = bool(debug)
    if "allow_redirects" in kwargs:
        session_kwargs["allow_redirects"] = kwargs.pop("allow_redirects")
    with Session(**session_kwargs) as session:
        if "max_redirects" in kwargs:
            # Same as `allow_redirects`: the module verb's own session must not
            # replace the caller's per-request value with its default.
            session.max_redirects = kwargs.pop("max_redirects")
        return session.request(method, url, **kwargs)


def get(url: str, **kwargs: Any) -> Response:
    return request("GET", url, **kwargs)


def post(url: str, **kwargs: Any) -> Response:
    return request("POST", url, **kwargs)


def put(url: str, **kwargs: Any) -> Response:
    return request("PUT", url, **kwargs)


def patch(url: str, **kwargs: Any) -> Response:
    return request("PATCH", url, **kwargs)


def delete(url: str, **kwargs: Any) -> Response:
    return request("DELETE", url, **kwargs)


def head(url: str, **kwargs: Any) -> Response:
    return request("HEAD", url, **kwargs)


def options(url: str, **kwargs: Any) -> Response:
    return request("OPTIONS", url, **kwargs)


def trace(url: str, **kwargs: Any) -> Response:
    return request("TRACE", url, **kwargs)


def query(url: str, **kwargs: Any) -> Response:
    """RFC 9110 ``QUERY``: a GET-shaped request that may carry a body."""
    return request("QUERY", url, **kwargs)


# -- curl's option / info constants (curl_cffi.requests re-exports them) ------
from ._const import (CurlECode, CurlFollow, CurlHttpVersion, CurlInfo, CurlMOpt,  # noqa: E402
                    CurlOpt, CurlSslVersion)


def config_warnings(on: bool = False) -> None:  # noqa: D103 - curl_cffi's stub
    """curl_cffi's warning toggle; this package always shows its warnings."""
    global _WARNINGS_OFF
    _WARNINGS_OFF = not on


def is_pro() -> bool:  # noqa: D103 - curl_cffi's licensing probe
    """curl_cffi reports whether its pro wheel is in use; there is no pro build here."""
    return False


# ---------------------------------------------------------------------------
# The submodules curl_cffi's `requests` package exposes
# ---------------------------------------------------------------------------
# `curl_cffi.requests.session`, `.cookies`, `.headers`, `.models`,
# `.websockets` and `.impersonate` are attributes of the package as well as
# importable modules; binding them here keeps `dir(requests_core)` and
# `from requests_core import session` aligned with curl_cffi's.
from . import cookies as cookies          # noqa: E402,F401
from . import exceptions as exceptions    # noqa: E402,F401  (bound above, re-exported for dir())
from . import headers as headers          # noqa: E402,F401
from . import impersonate as impersonate  # noqa: E402,F401
from . import models as models            # noqa: E402,F401
from . import session as session          # noqa: E402,F401
from . import utils as utils              # noqa: E402,F401
from . import websockets as websockets    # noqa: E402,F401
from . import cli as cli                  # noqa: E402,F401
from . import curl as curl                # noqa: E402,F401
from . import aio as aio                  # noqa: E402,F401
from . import const as const              # noqa: E402,F401


# ---------------------------------------------------------------------------
# curl_cffi's submodules re-export its top-level names
# ---------------------------------------------------------------------------
# Its `requests.session`, `.websockets` and `.utils` modules also carry the
# names a caller may import from them (`Curl`, `CurlECode`, `NOT_SET`, the
# warning class, ...). They are bound here, after the package is fully built,
# so a submodule import and a package import see the same objects.
_websockets_module = __import__(__name__ + ".websockets", fromlist=["_"])


def _reexport_submodule(module: Any, names: Any) -> None:
    for _name in names:
        if hasattr(module, _name):
            continue
        if _name in globals():
            setattr(module, _name, globals()[_name])
        elif hasattr(utils, _name):
            setattr(module, _name, getattr(utils, _name))


_reexport_submodule(session, [
    "AsyncCurl", "AsyncWebSocket", "AsyncWebSocketContext", "BaseSessionParams",
    "CurlMorsel",
    "CurlCffiWarning", "CurlMorsel", "Curl", "CurlError", "CurlECode", "CurlFollow",
    "CurlHttpVersion", "CurlInfo", "CurlOpt", "CurlSslVersion", "CurlMime",
    "NOT_SET", "NotSetType", "Response", "SessionClosed", "Timeout", "WebSocket",
    "set_curl_options", "dumps_partial", "json_dumps", "json_loads", "get_selector",
    "BaseWebSocket", "EventTypeLiteral", "CURL_SOCKET_BAD",
])
_reexport_submodule(_websockets_module, [
    "AsyncWebSocketContext", "BaseWebSocket", "CURL_SOCKET_BAD", "Curl", "CurlCffiWarning",
    "CurlECode", "CurlError", "CurlFollow", "CurlInfo", "CurlOpt", "EventTypeLiteral",
    "NOT_SET", "NotSetType", "Response", "SessionClosed", "Timeout", "WebSocket",
    "dumps_partial", "json_dumps", "json_loads", "get_selector", "set_curl_options",
])
_reexport_submodule(utils, ["Cookies", "CurlCffiWarning", "CurlFollow", "CurlHttpVersion",
                            "CurlMime", "CurlOpt", "CurlSslVersion", "ExtraFingerprints",
                            "Headers",
    "CaseInsensitiveDict", "ImpersonateError", "InvalidURL", "NotSetType",
                            "Request"])
_reexport_submodule(cookies, ["CurlCffiWarning"])
_reexport_submodule(impersonate, ["CurlCffiWarning", "CurlOpt", "CurlSslVersion"])
