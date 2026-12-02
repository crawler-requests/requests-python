"""requests-core: a requests-shaped Python client over the rust-curl-impersonate engine.

The browser-fingerprint logic lives in the Rust crate
https://github.com/crawler-requests/rust-curl-impersonate and is shipped into
this package as one shared library per platform under ``native/``. Every
request reaches that library through its C ABI (v3, ``rci.h``) with ctypes;
there is no subprocess and no libcurl lookup.
"""
from __future__ import annotations

import json as _json
import time
from http.cookiejar import Cookie, CookieJar
from typing import Any, Iterable, Mapping, Sequence

from ._encode import encode_basic_auth, encode_cookie_header, encode_form, encode_multipart
from ._ffi import ABI_VERSION, Handle, Library, RciError, default_library, find_library
from ._response import HTTPStatusError, Response, ResponseError

__all__ = [
    "ABI_VERSION",
    "RciError",
    "ResponseError",
    "HTTPStatusError",
    "RequestError",
    "Response",
    "Session",
    "WebSocket",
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


def version() -> int:
    """The C ABI version of the embedded engine."""
    return default_library().version


def targets() -> list[str]:
    """The 48 curl-impersonate preset names."""
    return default_library().targets()


def profiles() -> list[str]:
    """Every selectable name: the 48 presets plus fingerprint-library records."""
    return default_library().profiles()


def profile_info(name: str) -> dict[str, Any]:
    """Metadata for one profile (family, platform, wire, fidelity, has_http3)."""
    return default_library().profile_info(name)


def load_fingerprints(document: Any) -> None:
    """Register fingerprint records for this process (bare record, list, or {"fingerprints": [...]})."""
    default_library().load_fingerprints(document)


def library(path: str | None = None) -> Library:
    """The process-wide native Library, or one loaded from `path`."""
    return default_library(path)


def http3_get(profile: str, addr: str, host: str, path: str = "/") -> Response:
    """One HTTP/3 GET against ``addr`` ("ip:port") with ``host`` as SNI/authority.

    The profile must carry an HTTP/3 record (``profile_info(name)["has_http3"]``);
    otherwise the engine returns an error, surfaced as :class:`ResponseError`.
    Unlike the HTTP/1-2 paths this does not reuse a session, so cookies and
    redirect history are empty on the :class:`Response`.
    """
    return Response(default_library().http3_get(profile, addr, host, path))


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


def _header_pairs(headers: Mapping[str, Any] | Iterable[Sequence[str]] | None) -> list[list[str]]:
    if not headers:
        return []
    if isinstance(headers, Mapping):
        return [[str(name), str(value)] for name, value in headers.items()]
    return [[str(name), str(value)] for name, value in headers]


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
        elif isinstance(source, Mapping):
            for name, value in source.items():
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


class Session:
    """A client handle for one profile, reusing connections and cookies.

    A handle is **not thread-safe**: every engine call blocks the calling
    thread. Use one :class:`Session` per thread, or let :func:`request` build
    a short-lived one per call.
    """

    _request_timeout: float | None = None
    _request_options: dict[str, Any] = {}

    def __init__(self, profile: str = "chrome150", *, library: Library | None = None,
                 timeout: float | None = None, verify: bool = True,
                 proxy: str | None = None, headers: Mapping[str, Any] | None = None,
                 http1: bool = False, follow_safe: bool = False,
                 base_url: str | None = None, retry: int = 0,
                 raise_for_status: bool = False, proxy_auth: Any = None,
                 max_filesize: Any = 0, cookies: Any = None,
                 interface: str | None = None, cert: Any = None,
                 default_headers: bool = True, akamai: str | None = None,
                 perk: str | None = None,
                 _pkcs12: tuple[str, str] | None = None) -> None:
        # `verify=False` is ABI 3's `insecure` key: the connector skips the
        # certificate chain and hostname checks, the ClientHello is unchanged.
        options: dict[str, Any] = {}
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
            options["timeout_ms"] = int(timeout * 1000)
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
        if headers:
            options["headers"] = _header_pairs(headers)
        # The engine only follows redirects when a follow_* key is present.
        # `follow_safe=False` follows without the private-address filter (the
        # requests behaviour); a Session follows by default.
        self._follow_safe = follow_safe
        options["follow_safe"] = follow_safe
        self._options: dict[str, Any] = options
        self.base_url = base_url.rstrip("/") if base_url else None
        self.retry = max(0, int(retry or 0))
        self.raise_for_status = raise_for_status
        self.max_filesize = _response_limit(max_filesize)
        self.cookies = _CookieJar(cookies)
        self.profile = profile
        self._lib = library or default_library()
        self._handle = Handle(self._lib, profile, options or None)
        self._open_allow_redirects = True

    def _options_without_follow(self) -> dict[str, Any] | None:
        options = dict(self._options)
        options.pop("follow_safe", None)
        return options or None

    # -- requests -----------------------------------------------------------
    def request(self, method: str, url: str, *, headers: Mapping[str, Any] | None = None,
                body: Any = None, json: Any = None, data: Any = None, files: Any = None,
                params: Mapping[str, Any] | None = None, cookies: Any = None,
                auth: Any = None, allow_redirects: bool = True,
                retry: int | None = None, raise_for_status: bool | None = None,
                timeout: float | None = None,
                stream: bool = False, max_filesize: Any = None,
                referer: str | None = None, accept_encoding: str | None = None,
                default_encoding: Any = "utf-8", discard_cookies: bool = False,
                content_callback: Any = None, max_redirects: int | None = None,
                http_version: str | None = None, proxies: Any = None,
                proxy: str | None = None, proxy_auth: Any = None,
                verify: bool | None = None, impersonate: str | None = None,
                interface: str | None = None, cert: Any = None,
                ja3: str | None = None, default_headers: bool | None = None,
                akamai: str | None = None, perk: str | None = None) -> Response:
        method = method.upper()
        url = self._full_url(url)
        url = _with_params(url, params)
        attempts = self.retry if retry is None else max(0, int(retry))
        headers = self._parity_headers(headers, referer, accept_encoding, discard_cookies)
        self._request_timeout = timeout
        self._request_options = {}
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
        # A per-request proxy, verify flag or profile rebuilds the handle for
        # that one request (the ABI fixes them when the handle is created),
        # then the session's own handle comes back.
        overrides = _handle_overrides(proxies, proxy, proxy_auth, verify, impersonate,
                                      interface, cert)
        overrides.update(overrides_hint)
        if default_headers is not None:
            overrides["base_headers"] = bool(default_headers)
        if ja3 is not None:
            overrides["_ja3"] = str(ja3)
        if overrides:
            return self._request_on_temp_handle(overrides, method, url, headers=headers,
                                                body=body, json=json, data=data, files=files,
                                                cookies=cookies, auth=auth,
                                                stream=stream, max_filesize=max_filesize,
                                                default_encoding=default_encoding,
                                                content_callback=content_callback,
                                                attempts=attempts, retry=retry,
                                                raise_for_status=raise_for_status)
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
                                                allow_redirects=allow_redirects)
            except ResponseError as error:
                # A transport error is what a retry is for; a ValueError (bad
                # arguments) must still propagate immediately.
                last_error = error
                response = None
            if attempt < attempts:
                # Retry on a transport failure or a 5xx; a 4xx is the caller's
                # request, not a server blip.
                if response is None or response.status_code >= 500:
                    time.sleep(min(2 ** attempt, 10))
                    continue
            break
        if response is None:
            # Surface the engine's own message so the cause (blocked redirect,
            # bad URL, refused connection) is not lost in a generic string.
            raise last_error or ResponseError("request failed")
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
                                attempts, retry, raise_for_status) -> Response:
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
            return temp.request(method, url, headers=headers, body=body, json=json,
                                data=data, files=files, cookies=cookies, auth=auth,
                                retry=retry if retry is not None else attempts,
                                raise_for_status=raise_for_status,
                                timeout=self._request_timeout,
                                stream=stream, max_filesize=max_filesize,
                                default_encoding=default_encoding,
                                content_callback=content_callback)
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
                raise ValueError("files= cannot be combined with json= or data=")
            payload, boundary = encode_multipart(files, _boundary_kind(self.profile))
            body = payload
            headers["content-type"] = f"multipart/form-data; boundary={boundary}"
            multipart = True
        elif json is not None:
            if body is not None or data is not None:
                raise ValueError("json= cannot be combined with body= or data=")
            body = _json.dumps(json)
            headers["content-type"] = "application/json"
        elif data is not None:
            if body is not None:
                raise ValueError("data= cannot be combined with body=")
            if isinstance(data, Mapping) or _is_pairs(data):
                body = encode_form(data)
                headers.setdefault("content-type", "application/x-www-form-urlencoded")
            else:
                body = data
        return headers, body, multipart

    def _build_and_send(self, method: str, url: str, *, headers, body, json, data, files,
                        cookies, auth, allow_redirects) -> Response:
        headers, body, multipart = self._prepare(headers, body, json, data, files, cookies, auth)

        # The follow policy lives on the handle, so a per-request change rebuilds
        # it. Redirect history recorded on the old handle is not carried over.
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
                                               body=body, allow_redirects=allow_redirects)
            finally:
                self._request_options = {}
        if pairs and encoded and multipart:
            # A binary multipart body cannot travel on `rci_request_with`
            # (string body only). Send it on a throwaway handle whose default
            # headers carry the content-type, so the session's own defaults are
            # untouched; the session cookie jar still applies via the engine.
            return self._send_binary_with_headers(method, url, pairs, encoded)
        if pairs:
            if isinstance(body, (bytes, bytearray, memoryview)) and body:
                raise ValueError("per-request headers with a binary body is not in the C ABI; "
                                 "send the bytes without headers, or use a string body")
            reply = self._handle.request_with(method, url, pairs, None if body is None else str(body))
        else:
            reply = self._handle.request(method, url, encoded)
        return self._finish(reply, self._handle)

    def _needs_options(self, method: str, request_timeout: float | None) -> bool:
        """Whether this request needs ABI 4's per-request options call."""
        return request_timeout is not None or bool(self._request_options)

    def _send_with_options(self, method: str, url: str, *, pairs, encoded, body, allow_redirects) -> Response:
        options: dict[str, Any] = {}
        if pairs:
            options["headers"] = pairs
        if encoded:
            if isinstance(body, str):
                options["body"] = str(body)
            else:
                options["body"] = encoded.hex()
                options["body_hex"] = True
        options["allow_redirects"] = allow_redirects
        if self._request_timeout is not None:
            options["timeout_ms"] = int(self._request_timeout * 1000)
        options.update(self._request_options)
        reply = self._handle.request_with_options(method, url, options)
        return self._finish(reply, self._handle)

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
            headers["accept-encoding"] = accept_encoding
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
        response.cookies = _parse_cookie_changes(activity.get("cookies", []))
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

    def options(self, url: str, **kwargs: Any) -> Response:
        return self.request("OPTIONS", url, **kwargs)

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

    def _finish(self, reply: dict[str, Any], handle: Handle) -> Response:
        response = Response(reply)
        activity = handle.activity()
        response.cookies = _parse_cookie_changes(activity.get("cookies", []))
        response.redirects = list(activity.get("redirects", []))
        return response

    def _full_url(self, url: str) -> str:
        if self.base_url and not url.lower().startswith(("http://", "https://")):
            return f"{self.base_url}/{url.lstrip('/')}"
        return url

    # -- lifecycle ----------------------------------------------------------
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

    def __init__(self, handle: Handle) -> None:
        self._handle = handle

    def send(self, payload: str | bytes) -> None:
        binary = isinstance(payload, (bytes, bytearray, memoryview))
        data = bytes(payload) if binary else str(payload).encode("utf-8")
        self._handle.websocket_send(data, binary=binary)

    def send_text(self, text: str) -> None:
        self._handle.websocket_send(text.encode("utf-8"), binary=False)

    def send_bytes(self, payload: bytes) -> None:
        self._handle.websocket_send(payload, binary=True)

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

    def close(self) -> None:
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


def _pick_proxy(proxies: Any) -> str | None:
    """The proxy for the URL scheme a request is about to use.

    ``proxies`` is requests-shaped: a URL string, or a mapping whose keys are
    schemes.  Only http/https are understood; anything else falls back to the
    ``http``/``https`` entry, matching requests' own precedence.
    """
    if isinstance(proxies, str):
        return proxies
    if isinstance(proxies, Mapping):
        for scheme in ("https", "http"):
            if scheme in proxies and proxies[scheme]:
                return str(proxies[scheme])
        return None
    return None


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


def _with_params(url: str, params: Mapping[str, Any] | None) -> str:
    if not params:
        return url
    from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
    query = dict(parse_qsl(urlsplit(url).query))
    query.update(params)
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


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


# ---------------------------------------------------------------------------
# Module-level convenience, mirroring requests.api
# ---------------------------------------------------------------------------

def request(method: str, url: str, **kwargs: Any) -> Response:
    """Send one request with a short-lived session built from the priming kwargs.

    ``profile`` defaults to ``chrome150``; ``timeout``, ``verify``, ``proxy``,
    ``proxy_auth``, ``http1``, ``follow_safe``, ``max_filesize`` and
    ``cookies`` configure the session handle; everything else is per-request.
    """
    session_kwargs = {key: kwargs.pop(key) for key in
                      ("profile", "verify", "proxy", "proxy_auth", "http1",
                       "follow_safe", "base_url", "retry", "raise_for_status", "timeout",
                       "max_filesize", "cookies", "interface", "cert")
                      if key in kwargs}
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
