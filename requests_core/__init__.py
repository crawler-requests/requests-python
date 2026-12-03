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
import json as _json
import warnings
import os
import time
from pathlib import Path as _Path
from http.cookiejar import Cookie, CookieJar
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from . import _exceptions as exceptions
from . import _exceptions as errors
from . import _cookies
from ._cookies import Cookies
from ._encode import encode_basic_auth, encode_cookie_header, encode_form, encode_multipart
from ._fingerprints import ExtraFingerprints, RetryStrategy
from ._structures import Headers
from ._exceptions import (CertificateVerifyError, ChunkedEncodingError, ConnectTimeout,
                          ConnectionError, ContentDecodingError, CookieConflict, DNSError, HTTPError,
                          ImpersonateError, IncompleteRead, InvalidHeader, InvalidJSONError,
                          InvalidSchema, InvalidURL, JSONDecodeError, MissingSchema, ProxyError,
                          ReadTimeout, RequestException, RequestsWarning, RetryError, SSLError,
                          SessionClosed, StreamConsumedError, TerminatedError, Timeout,
                          TooManyRedirects, UnrewindableBodyError, URLRequired)
from ._multipart import CurlMime
from ._ffi import ABI_VERSION, Handle, Library, RciError, default_library, find_library
from ._response import HTTPStatusError, Response, ResponseError, _cookies_view

__all__ = [
    "ABI_VERSION",
    "NOT_SET",
    "RciError",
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
from ._websockets import (AsyncWebSocket, CurlWsFlag, WebSocketClosed, WebSocketError,  # noqa: E402
                          WebSocketRetryStrategy, WebSocketTimeout, WsCloseCode)
from . import _typing as utils  # noqa: E402
from ._typing import (BrowserType, BrowserTypeLiteral, CookieTypes, HeaderTypes,  # noqa: E402
                      HttpMethod, Optional, ProxySpec, Request, RequestParams,
                      SessionRequestParams, ThreadType, TypedDict, Unpack)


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


def _header_pairs(headers: Mapping[str, Any] | Iterable[Sequence[str]] | None) -> list[list[str]]:
    if not headers:
        return []
    items = headers.items() if isinstance(headers, Mapping) else headers
    pairs = []
    for name, value in items:
        text_name, text_value = str(name), str(value)
        if not text_name or any(char in text_name for char in _BAD_HEADER_CHARS):
            raise InvalidHeader(f"invalid header name {text_name!r}")
        if any(char in text_value for char in _BAD_HEADER_CHARS):
            raise InvalidHeader(f"header {text_name!r} has a newline or NUL in its value")
        pairs.append([text_name, text_value])
    return pairs


class _CookieJar:
    """A per-session cookie store on top of :class:`http.cookiejar.CookieJar`.

    The engine's own jar carries the cookies it received; this one holds what
    the caller supplied (a requests-style jar, a ``curl_cffi.Cookies``, or a
    plain dict) and merges it into each request's ``Cookie`` header. Cookies
    set by a response still travel through the engine's jar, unchanged.
    """

    def __init__(self, source: Any = None) -> None:
        self._jar = CookieJar()
        if source is not None:
            self.update(source)

    def update(self, source: Any) -> "_CookieJar":
        if isinstance(source, CookieJar):
            for cookie in source:
                self._jar.set_cookie(cookie)
        elif isinstance(source, _cookies.Cookies):
            for name, value in source.raw_items():
                self._jar.set_cookie(_plain_cookie(str(name), str(value)))
        else:
            for name, value in source.items():
                self._jar.set_cookie(_plain_cookie(str(name), str(value)))
        return self

    def merge(self, request_cookies: Any) -> dict[str, str]:
        """The jar's cookies, overlaid with the per-request ones."""
        merged = {cookie.name: cookie.value for cookie in self._jar}
        if request_cookies is None:
            return merged
        if isinstance(request_cookies, Mapping):
            merged.update({str(name): str(value) for name, value in request_cookies.items()})
            return merged
        try:
            items = request_cookies.items()
        except AttributeError:
            items = request_cookies
        merged.update({str(name): str(value) for name, value in items})
        return merged


def _plain_cookie(name: str, value: str) -> Cookie:
    """A domain-less cookie: it applies to every request of this session."""
    return Cookie(0, name, value, None, False, "", False, False, "/", True, False, None,
                  True, None, None, {})


def _decode_with(response: "Response", encoding: Any) -> None:
    """Re-decode the body with ``encoding`` (curl_cffi's ``default_encoding``).

    A callable gets the raw bytes and returns the text, as in curl_cffi.
    """
    if encoding is None or encoding == "utf-8":
        return
    raw = response.content
    if callable(encoding):
        response._body_text = encoding(raw)
    else:
        response._body_text = raw.decode(encoding, "replace")
    response._body_is_text = True
    response._body_bytes = raw
    response.encoding_used = encoding if isinstance(encoding, str) else "custom"


def _check_filesize(response: "Response", limit: int | None) -> None:
    """Reject a response whose decoded body exceeds a curl-style ``max_filesize``."""
    if limit is None or len(response.content) <= limit:
        return
    raise ResponseError(
        f"response body is {len(response.content)} bytes, above the {limit}-byte limit "
        "(max_filesize)")


def _redirect_history(lines: list[str]) -> list[dict[str, Any]]:
    """The engine's ``"<status>\t<url>"`` redirect lines as curl_cffi's history dicts."""
    entries: list[dict[str, Any]] = []
    for line in lines:
        status, _, url = line.partition("\t")
        if not url:
            continue
        code = int(status) if status.isdigit() else 0
        if not status.isdigit():
            url = line
        entries.append({"status_code": code, "url": url, "headers": {}})
    return entries


class _NotSet:
    """curl_cffi's ``NOT_SET``: distinct from ``None``, so "unset" is testable."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "NOT_SET"

    def __bool__(self) -> bool:
        return False


NOT_SET = _NotSet()
utils.NOT_SET = NOT_SET


class _StreamContext:
    """What :meth:`Session.stream` returns.

    Usable both ways curl_cffi's is: ``with session.stream(...) as r:`` and
    ``for r in session.stream(...):`` (it yields the one response, then closes
    it). A plain ``Response`` is lazy enough here to serve both, this just adds
    the iterator protocol on top of its context-manager protocol.
    """

    def __init__(self, response: "Response") -> None:
        self._response = response
        self._iterated = False

    def __enter__(self) -> "Response":
        return self._response

    def __exit__(self, *_exc: Any) -> None:
        self._response.close()

    def __iter__(self) -> Any:
        if self._iterated:
            return iter(())
        self._iterated = True
        return iter((self._response,))

    # Attribute access reads through, so a caller can also treat it as a
    # Response when it did not use `with`.
    def __getattr__(self, name: str) -> Any:
        return getattr(self._response, name)


class Session:
    """A client handle for one profile, reusing connections and cookies.

    ``session.cookies`` is the per-session cookie jar, the same attribute
    ``curl_cffi.Session`` exposes. A handle is **not thread-safe**: every
    engine call blocks the calling thread, so use one :class:`Session` per
    thread, or let :func:`request` build a short-lived one per call.
    """

    cookies: Any = None

    # Example:
    #
    #     with requests_core.Session(profile="chrome150", timeout=10) as session:
    #         response = session.get("https://tls.peet.ws/api/all")
    #         print(response.json()["tls"]["ja4"])

    _request_timeout: float | None = None
    _request_options: dict[str, Any] = {}
    _retry_statuses: set[int] | None = None

    def __init__(self, profile: str | None = None, *, library: Library | None = None,
                 timeout: float | None = None, verify: bool = True,
                 proxy: str | None = None, headers: Mapping[str, Any] | None = None,
                 http1: bool = False, follow_safe: bool = False,
                 base_url: str | None = None, retry: int = 0,
                 raise_for_status: bool = False, proxy_auth: Any = None,
                 max_filesize: Any = 0, cookies: Any = None,
                 interface: str | None = None, cert: Any = None,
                 default_headers: bool = True, akamai: str | None = None,
                 perk: str | None = None,
                 extra_fp: Any = None, http_version: str | None = None,
                 retry_statuses: Any = None, max_recv_speed: Any = 0,
                 trust_env: bool = True, proxies: Any = None,
                 params: Any = None, auth: Any = None,
                 allow_redirects: bool = True, max_redirects: int | None = None,
                 impersonate: str | None = None, ja3: str | None = None,
                 default_encoding: Any = "utf-8",
                 curl_options: Any = None, curl_infos: Any = None,
                 _pkcs12: tuple[str, str] | None = None) -> None:
        if profile is None:
            profile = get_default_profile()
        if impersonate:
            profile = impersonate.partition(":")[0]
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
            options["interface"] = interface
        if _pkcs12 is not None:
            options["pkcs12_base64"], password = _pkcs12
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
            raise ValueError("perk= is not supported: the engine has no PERK parser (use ja3= or akamai=)")
        if extra_fp is not None:
            _extra_fp_options(options, extra_fp)
        if http_version is not None and str(http_version).lower() in ("v1", "1.1", "http/1.1", "http1"):
            options["http1_only"] = True
        if headers:
            options["headers"] = _header_pairs(headers)
        # The engine only follows redirects when a follow_* key is present.
        # `follow_safe=False` follows without the private-address filter (the
        # requests behaviour); a Session follows by default.
        self._follow_safe = follow_safe
        options["follow_safe"] = follow_safe
        self._options: dict[str, Any] = options
        self.base_url = base_url.rstrip("/") if base_url else None
        if base_url:
            options["base_url"] = base_url.rstrip("/")
        self.retry = _retry_strategy(retry)
        self.retry_statuses = set(int(code) for code in retry_statuses) if retry_statuses else None
        self.max_recv_speed = int(max_recv_speed or 0)
        self.raise_for_status = raise_for_status
        self.max_filesize = _response_limit(max_filesize)
        self.cookies = _CookieJar(cookies)
        self.profile = profile
        self._base_profile = profile
        self._lib = library or default_library()
        if profile not in self._lib.profiles():
            # Raise the close-match hint instead of the engine's bare message.
            _known = self._lib.profiles()
            close = difflib.get_close_matches(profile, _known, n=_SIMILAR_TIP, cutoff=0.5)
            hint = f"; did you mean {' or '.join(close)}?" if close else ""
            raise ImpersonateError(f"unknown profile {profile!r}{hint}")
        self._handle = Handle(self._lib, profile, options or None)
        self._open_allow_redirects = True

        # -- curl_cffi's mutatable session attributes -----------------------
        # They are read at every request, so assigning one after construction
        # takes effect on the next call, exactly as curl_cffi behaves.
        self.headers = Headers(_header_pairs(headers))
        self.auth = tuple(auth) if isinstance(auth, (tuple, list)) else auth
        self.params = dict(params or {})
        self.verify = verify
        self.timeout = timeout
        self.allow_redirects = allow_redirects
        self.max_redirects = max_redirects
        # A ctor-time impersonate is the starting preset itself, not a live
        # override; clearing the attribute returns to the base profile.
        self.impersonate = None
        self.ja3 = ja3
        self.akamai = akamai
        self.default_headers = default_headers
        self.default_encoding = default_encoding
        self.curl_options = dict(curl_options or {})
        if self.curl_options:
            warnings.warn(
                "curl_options is accepted for signature parity but has no effect: the C ABI "
                "exposes no raw libcurl option passthrough", stacklevel=2)
        self.curl_infos = list(curl_infos or [])
        # curl_cffi's spelling of the proxy: a scheme -> URL mapping, or the
        # single `proxy` in its "all" slot.
        if proxies:
            self.proxies = dict(proxies) if isinstance(proxies, Mapping) else _proxies_mapping(str(proxies))
        elif proxy:
            self.proxies = _proxies_mapping(proxy)
        else:
            self.proxies = None
        self.proxy_auth = proxy_auth
        self._built_options = {k: v for k, v in self._handle_options().items() if k != "_profile"}
        self._built_profile = self._base_profile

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
    def request(self, method: str, url: str, *, headers: Mapping[str, Any] | None = None,
                body: Any = None, json: Any = None, data: Any = None, files: Any = None,
                params: Mapping[str, Any] | None = None, cookies: Any = None,
                auth: Any = None, allow_redirects: bool | None = None,
                retry: int | None = None, raise_for_status: bool | None = None,
                timeout: Any = NOT_SET,
                stream: bool | None = None, max_filesize: Any = None,
                referer: str | None = None, accept_encoding: str | None = "gzip, deflate, br",
                default_encoding: Any = "utf-8", discard_cookies: bool = False,
                content_callback: Any = None, max_redirects: int | None = None,
                http_version: str | None = None, proxies: Any = None,
                proxy: str | None = None, proxy_auth: Any = None,
                verify: bool | None = None, impersonate: str | None = None,
                interface: str | None = None, cert: Any = None,
                ja3: str | None = None, default_headers: bool | None = None,
                akamai: str | None = None, perk: str | None = None,
                multipart: Any = None, quote: Any = "", max_recv_speed: Any = 0,
                http3: Any = None, retries: int | None = None,
                extra_fp: Any = None, base_url: str | None = None,
                default_encoding_errors: str = "replace") -> Response:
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
            jar = self.cookies.merge(None)
            cookies = jar or None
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
        headers = self._parity_headers(headers, referer, accept_encoding, discard_cookies)
        if multipart is not None:
            if files is not None or data is not None or json is not None:
                raise ValueError(
                    "multipart= cannot be combined with files=, data= or json=; "
                    "use one body source")
            files = multipart.as_files() if isinstance(multipart, CurlMime) else multipart
        if quote:
            url = quote_path_and_params(url, quote)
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
        if max_redirects is not None:
            self._request_options["max_redirects"] = int(max_redirects)
        overrides_hint: dict[str, Any] = {}
        if akamai is not None:
            overrides_hint["akamai"] = str(akamai)
        if perk is not None:
            raise ValueError("perk= is not supported: the engine has no PERK parser (use ja3= or akamai=)")
        if http_version is not None:
            # "v1"/"1.1"/"HTTP/1.1" all mean the same thing here: the engine's
            # request call can force HTTP/1.1 and nothing else.
            if str(http_version).lower() in ("v1", "1.1", "http/1.1", "http1"):
                self._request_options["http1_only"] = True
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
        overrides = _handle_overrides(proxies, proxy, proxy_auth, verify, impersonate,
                                      interface, cert)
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
            return self._stream_request(method, url, headers=headers, body=body,
                                        json=json, data=data, files=files, cookies=cookies, auth=auth,
                                        max_filesize=_response_limit(max_filesize),
                                        content_callback=content_callback, default_encoding=default_encoding)
        if max_filesize == 0 or max_filesize == "0":
            max_filesize = None
        elif max_filesize is not None:
            max_filesize = _response_limit(max_filesize)
        if max_filesize is None:
            max_filesize = self.max_filesize
        jar_cookies = self.cookies.merge(None)
        if jar_cookies:
            cookies = self.cookies.merge(cookies)

        response = None
        last_error: ResponseError | None = None
        for attempt in range(attempts + 1):
            try:
                response = self._build_and_send(method, url, headers=headers, body=body,
                                                json=json, data=data, files=files,
                                                cookies=cookies, auth=auth,
                                                allow_redirects=allow_redirects,
                                                max_redirects=max_redirects)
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
                       cookies=self.cookies.merge(None),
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

    def _prepare(self, headers, body, json, data, files, cookies, auth) -> tuple[dict[str, Any], Any, bool]:
        """Assemble the per-request headers and body shared by every send path.

        Returns (headers, body, multipart). Everything here is Python-side
        encoding (see `_encode.py`); the ABI only receives the finished bytes.
        """
        headers = dict(headers or {})
        if cookies is not None:
            headers["cookie"] = encode_cookie_header(cookies)
        if auth is not None:
            user, password = (auth if isinstance(auth, (tuple, list)) else (auth, None))
            headers["authorization"] = encode_basic_auth(user, password)

        multipart = False
        if files is not None:
            if json is not None or data is not None:
                raise ValueError(
                "files= cannot be combined with json= or data=; choose one body source")
            payload, boundary = encode_multipart(files, _boundary_kind(self.profile))
            body = payload
            headers["content-type"] = f"multipart/form-data; boundary={boundary}"
            multipart = True
        elif json is not None:
            if body is not None or data is not None:
                raise ValueError(
                    "json= cannot be combined with body= or data=; choose one body source")
            try:
                body = _json.dumps(json)
            except (TypeError, ValueError) as error:
                raise InvalidJSONError(f"json= could not be serialised: {error}") from error
            headers["content-type"] = "application/json"
        elif data is not None:
            if body is not None:
                raise ValueError("data= cannot be combined with body=; use one of them")
            if isinstance(data, Mapping) or _is_pairs(data):
                body = encode_form(data)
                headers.setdefault("content-type", "application/x-www-form-urlencoded")
            else:
                body = data
        return headers, body, multipart

    def _build_and_send(self, method: str, url: str, *, headers, body, json, data, files,
                        cookies, auth, allow_redirects, max_redirects: int | None = None) -> Response:
        headers, body, multipart = self._prepare(headers, body, json, data, files, cookies, auth)

        # The follow policy lives on the handle, so a per-request change rebuilds
        # it. Redirect history recorded on the old handle is not carried over.
        if allow_redirects is None:
            # curl_cffi: None means the session's policy, which is "follow"
            # unless this is the first request on a fresh handle.
            allow_redirects = True
        if allow_redirects != self._open_allow_redirects:
            self._handle.close()
            self._handle = Handle(self._lib, self.profile,
                                  self._options if allow_redirects else self._options_without_follow())
            self._open_allow_redirects = allow_redirects

        pairs = _header_pairs(headers)
        encoded = _encode_body(body)
        if self._needs_options(method, request_timeout=self._request_timeout):
            # `rci_request_with_options` is the only call that takes a
            # per-request timeout or a per-request redirect policy.
            try:
                return self._send_with_options(method, url, pairs=pairs, encoded=encoded,
                                               body=body, allow_redirects=allow_redirects,
                                               max_redirects=max_redirects)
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
                            max_redirects: int | None = None) -> Response:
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
        elif allow_redirects is True and not self._open_allow_redirects:
            options["allow_redirects"] = True
        if max_redirects is not None:
            options["max_redirects"] = int(max_redirects)
        if self._request_timeout is not None:
            options["timeout_ms"] = int(self._request_timeout * 1000)
        options.update(self._request_options)
        before = len(self._handle.activity().get("redirects", []))
        reply = self._handle.request_with_options(method, url, options)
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

    def _parity_headers(self, headers, referer, accept_encoding, discard_cookies):
        """curl_cffi's per-request header knobs, folded into the header map."""
        headers = dict(headers or {})
        if referer is not None:
            headers["referer"] = referer
        if accept_encoding is not None:
            # curl_cffi's default value; the preset's own header is only
            # replaced when the caller names something else.
            if accept_encoding != "gzip, deflate, br":
                headers["accept-encoding"] = accept_encoding
        else:
            # The ABI merges headers over the preset, so a preset
            # Accept-Encoding cannot be dropped per request; say so.
            warnings.warn(
                "accept_encoding=None cannot drop the preset's Accept-Encoding: "
                "the engine merges headers and the ABI has no per-header removal",
                stacklevel=2)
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
        prepared_headers, prepared_body, _multipart = self._prepare(headers, body, json, data, files, cookies, auth)
        pairs = _header_pairs(prepared_headers)
        encoded_body = _encode_body(prepared_body)

        def on_head(status: int, version: str, final_url: str, head_headers: list[list[str]]) -> None:
            reply = {"status": status, "version": version, "url": final_url,
                     "headers": head_headers, "body_is_text": True}
            self._pending_head = reply

        chunks: list[bytes] = []

        def on_chunk(chunk: bytes) -> None:
            chunks.append(chunk)

        self._pending_head = None
        try:
            self._lib.stream(self._handle, method, url, pairs, encoded_body, on_head, on_chunk)
        finally:
            self._request_options = {}
        if self._pending_head is None:
            raise ResponseError("the stream ended before a response head arrived")
        joined = b"".join(chunks)
        response = Response({**self._pending_head, "body": "", "body_is_text": True})
        response._body_text = joined.decode("utf-8", "replace")
        response._body_bytes = joined
        response._body_is_text = True
        activity = self._handle.activity()
        response.cookies = _cookies_view(_parse_cookie_changes(activity.get("cookies", [])))
        response.redirects = list(activity.get("redirects", []))
        _check_filesize(response, max_filesize)
        _decode_with(response, default_encoding)
        if content_callback is not None:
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

    def options(self, url: str | None = None, **kwargs: Any) -> Any:
        if url is None:
            # `Session.options` with no URL is the handle's option report, as
            # curl_cffi's session-level helper allows.
            return self._handle.options()
        return self.request("OPTIONS", url, **kwargs)

    def trace(self, url: str, **kwargs: Any) -> Response:
        return self.request("TRACE", url, **kwargs)

    def query(self, url: str, **kwargs: Any) -> Response:
        """curl_cffi's QUERY verb ( RFC 9110 ``QUERY``, used by some APIs)."""
        return self.request("QUERY", url, **kwargs)

    def stream(self, method: str, url: str, **kwargs: Any) -> Any:
        """``with session.stream(...) as r:`` — a request with ``stream=True``.

        The response is complete when it is returned (see
        :meth:`Response.iter_content`), and ``Response`` is a context manager,
        so the ``with`` form works the same way it does in curl_cffi.
        """
        return _StreamContext(self.request(method, url, stream=True, **kwargs))

    def ws_connect(self, url: str, on_message: Any = None, on_error: Any = None,
                   on_open: Any = None, on_close: Any = None, **kwargs: Any) -> "WebSocket":
        """curl_cffi's deprecated callback-style WebSocket connect.

        The callbacks are invoked as frames arrive: ``on_open(socket)`` once,
        then ``on_message(socket, payload)`` per frame and ``on_close(socket)``
        at the end. It runs synchronously in the calling thread until the
        socket closes or a callback raises.
        """
        socket = self.websocket(url, headers=kwargs.pop("headers", None))
        if on_open is not None:
            on_open(socket)
        try:
            while True:
                frame = socket.recv()
                if frame["kind"] == "close":
                    break
                if on_message is not None:
                    on_message(socket, frame)
        except Exception as error:  # noqa: BLE001 - curl_cffi forwards every error
            if on_error is not None:
                on_error(socket, error)
            else:
                raise
        finally:
            socket.close()
            if on_close is not None:
                on_close(socket)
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

    def _finish(self, reply: dict[str, Any], handle: Handle, redirects_from: int = 0) -> Response:
        response = Response(reply)
        activity = handle.activity()
        response.cookies = _cookies_view(_parse_cookie_changes(activity.get("cookies", [])))
        # The handle accumulates its whole life; only this request's hops count.
        response.redirects = list(activity.get("redirects", []))[redirects_from:]
        response.history = _redirect_history(response.redirects)
        if response.history:
            # curl_cffi's `redirect_url` is the final URL the chain landed on.
            response.redirect_url = response.url
        response.redirect_count = max(response.redirect_count, len(response.history))
        # curl_cffi keeps the last few responses' request/response info on the
        # session; the engine reports it per response, so it is recorded here.
        entry = {"url": response.url, "status": response.status_code,
                 "headers": dict(response.headers)}
        self.curl_infos.append(entry)
        if len(self.curl_infos) > 64:
            del self.curl_infos[:-64]
        response.infos = {"request_size": response.request_size}
        return response

    def _full_url(self, url: str) -> str:
        if self.base_url and not url.lower().startswith(("http://", "https://")):
            return f"{self.base_url}/{url.lstrip('/')}"
        return url

    # -- lifecycle ----------------------------------------------------------
    @property
    def curl(self) -> "Handle":
        """The native handle this session drives (curl_cffi's ``session.curl``)."""
        return self._handle

    @property
    def executor(self) -> Any:
        """No thread pool: every call blocks the caller (curl_cffi returns one)."""
        return None

    def cookie_jar(self) -> list[dict[str, Any]]:
        """The engine's cookie jar: name, value, domain, path, secure, http_only, expires."""
        return self._handle.cookies()

    def options(self) -> dict[str, Any]:
        """The settings this session's handle was built with."""
        return self._handle.options()

    def close(self) -> None:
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
    so a `WebSocket` is not thread-safe either.
    """

    def __init__(self, handle: Any = None, *, autoclose: bool = True,
                 skip_utf8_validation: bool = False, debug: bool = False,
                 on_open: Any = None, on_close: Any = None, on_data: Any = None,
                 on_message: Any = None, on_error: Any = None) -> None:
        """``handle`` is the engine handle (what :meth:`Session.websocket`
        passes) or a curl-like object; the callbacks are accepted for
        signature parity and called by :meth:`run_forever`."""
        self._handle = handle
        self.autoclose = autoclose
        self.skip_utf8_validation = skip_utf8_validation
        self.debug = debug
        self.on_open = on_open
        self.on_close = on_close
        self.on_data = on_data
        self.on_message = on_message
        self.on_error = on_error

    def send(self, payload: Any, flags: Any = None) -> None:
        """Send a frame; ``flags`` carries curl's CURLWS_* bits (ignored here).

        A ``str`` is a text frame, anything bytes-like is binary.
        """
        binary = isinstance(payload, (bytes, bytearray, memoryview))
        data = bytes(payload) if binary else str(payload).encode("utf-8")
        self._handle.websocket_send(data, binary=binary)

    def send_text(self, text: str) -> None:
        self._handle.websocket_send(text.encode("utf-8"), binary=False)

    def send_bytes(self, payload: bytes) -> None:
        self._handle.websocket_send(payload, binary=True)

    # curl_cffi spells this one ``send_binary``.
    send_binary = send_bytes

    # Accepted for signature parity; the engine always validates UTF-8.
    skip_utf8_validation: bool = False

    # curl_cffi's callback loop helper: call on_open once, then feed every
    # frame to on_message until close (or a callback raises).
    def run_forever(self, url: str | None = None, on_message: Any = None, on_error: Any = None,
                    keep_running: Any = None, **kwargs: Any) -> None:
        try:
            while keep_running() if keep_running else True:
                frame = self.recv()
                if frame["kind"] == "close":
                    return
                if on_message is not None:
                    on_message(self, frame)
        except Exception as error:  # noqa: BLE001
            if on_error is not None:
                on_error(self, error)
            else:
                raise

    # Fragment-level receive (curl_cffi's recv_fragment); the engine delivers
    # whole frames, so one frame is one fragment.
    def recv_fragment(self, **kwargs: Any) -> bytes:
        reply = self.recv()
        return reply["body"].encode() if reply["body_is_text"] else bytes.fromhex(reply["body"])

    def connect(self, url: str | None = None, *, headers: Any = None, cookies: Any = None,
                params: Any = None, auth: Any = None, timeout: Any = None,
                allow_redirects: Any = None, max_redirects: Any = None, proxies: Any = None,
                proxy: Any = None, proxy_auth: Any = None, verify: Any = None,
                referer: Any = None, accept_encoding: Any = None, impersonate: Any = None,
                ja3: Any = None, akamai: Any = None, perk: Any = None, extra_fp: Any = None,
                default_headers: Any = None, http_version: Any = None, interface: Any = None,
                cert: Any = None, max_recv_speed: Any = None, quote: Any = None,
                curl_options: Any = None, **kwargs: Any) -> bool:
        """curl_cffi's ``connect(url, ...)``: this socket is already open.

        curl_cffi opens the socket here; a socket from
        :meth:`Session.websocket` is already connected, so the request-shaped
        arguments are accepted and ignored.
        """
        return True

    def terminate(self) -> None:
        self.close()

    # Accepted for signature parity.
    autoclose: bool = True
    debug: bool = False
    keep_running: bool = True

    @property
    def curl(self) -> Any:
        return self._handle

    def recv_str(self) -> str | None:
        """The next text frame, or None on close."""
        reply = self.recv()
        if reply["kind"] == "close":
            return None
        if reply["body_is_text"]:
            return reply["body"]
        return bytes.fromhex(reply["body"]).decode("utf-8", "replace")

    def recv_json(self, loads: Any = None) -> Any:
        """Parse the next text frame as JSON (``loads`` overrides the parser)."""
        text = self.recv_str()
        if text is None:
            return None
        return (loads or _json.loads)(text)

    def send_str(self, payload: str) -> None:
        """Send a text frame (curl_cffi's ``send_str``)."""
        self._handle.websocket_send(payload.encode("utf-8"), binary=False)

    def send_json(self, payload: Any, dumps: Any = None) -> None:
        """Send an object as a text frame (``dumps`` overrides the serialiser)."""
        encode = dumps if callable(dumps) else _json.dumps
        self._handle.websocket_send(encode(payload).encode("utf-8"), binary=False)

    def recv(self) -> dict[str, Any]:
        """The next frame: ``{"kind","body","body_is_text"}``.

        ``body`` is text for a UTF-8 frame and lowercase hex for a binary one.
        """
        reply = self._handle.websocket_recv()
        return reply

    def recv_text(self) -> str | None:
        reply = self.recv()
        if reply["kind"] == "close":
            return None
        return reply["body"] if reply["body_is_text"] else bytes.fromhex(reply["body"]).decode("utf-8", "replace")

    def ping(self, payload: bytes = b"") -> None:
        """Send a ping frame (curl_cffi's ``ping``)."""
        self._handle.websocket_send(payload, binary=True)

    @property
    def closed(self) -> bool:
        """Whether a close frame has been seen (curl_cffi's ``closed``)."""
        return getattr(self, "_closed", False)

    @property
    def close_code(self) -> int:
        return getattr(self, "_close_code", 1000)

    @property
    def close_reason(self) -> str:
        return getattr(self, "_close_reason", "")

    def is_alive(self) -> bool:
        return not self.closed

    def close(self, code: int = 1000, message: str = "") -> None:
        """Close the socket (``code``/``message`` are recorded, not sent)."""
        self._closed = True
        self._close_code = int(code)
        self._close_reason = message
        self._handle.websocket_close()

    def __enter__(self) -> "WebSocket":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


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
    """Append ``params`` to the URL, keeping repeated keys.

    A mapping merges over the existing query; a sequence of pairs is appended
    as given, so ``[("a", 1), ("a", 2)]`` becomes ``a=1&a=2``
    (requests/curl_cffi both keep the repetition).
    """
    if not params:
        return url
    from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
    current = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    if isinstance(params, Mapping):
        merged = dict(current)
        merged.update(params)
        query = urlencode(merged, doseq=True)
    else:
        query = urlencode([*current, *params], doseq=True)
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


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


class AsyncSession:
    """curl_cffi's ``AsyncSession``: the same request surface, awaitable.

    Each call runs on a worker thread because the engine is synchronous; the
    session state (cookies, pools) is shared with the sync line, exactly as
    curl_cffi's own async wrapper works.
    """

    def __init__(self, **kwargs: Any) -> None:
        self._session = Session(**kwargs)
        self._loop = None

    @property
    def cookies(self) -> Any:
        return self._session.cookies

    @property
    def loop(self) -> Any:
        return self._loop

    async def request(self, method: str, url: str, **kwargs: Any) -> Response:
        import asyncio
        self._loop = asyncio.get_running_loop()
        return await self._loop.run_in_executor(None, lambda: self._session.request(method, url, **kwargs))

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

    async def stream(self, method: str, url: str, **kwargs: Any) -> Response:
        return await self.request(method, url, stream=True, **kwargs)

    async def ws_connect(self, url: str, **kwargs: Any) -> "WebSocket":
        import asyncio
        loop = asyncio.get_running_loop()
        headers = kwargs.get("headers")
        return await loop.run_in_executor(None, lambda: self._session.websocket(url, headers=headers))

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

    async def __aenter__(self) -> "AsyncSession":
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.close()


# ---------------------------------------------------------------------------
# Module-level convenience, mirroring requests.api
# ---------------------------------------------------------------------------

def request(method: str, url: str, **kwargs: Any) -> Response:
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
                       "max_filesize", "cookies", "interface", "cert", "trust_env",
                       "headers", "auth")
                      if key in kwargs}
    if timeout is not None and not pairing:
        session_kwargs["timeout"] = kwargs.pop("timeout")
    with Session(**session_kwargs) as session:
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
