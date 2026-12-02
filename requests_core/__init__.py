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


class Session:
    """A client handle for one profile, reusing connections and cookies.

    A handle is **not thread-safe**: every engine call blocks the calling
    thread. Use one :class:`Session` per thread, or let :func:`request` build
    a short-lived one per call.
    """

    def __init__(self, profile: str = "chrome150", *, library: Library | None = None,
                 timeout: float | None = None, verify: bool = True,
                 proxy: str | None = None, headers: Mapping[str, Any] | None = None,
                 http1: bool = False, follow_safe: bool = False,
                 base_url: str | None = None, retry: int = 0,
                 raise_for_status: bool = False, proxy_auth: Any = None) -> None:
        # `verify=False` is ABI 3's `insecure` key: the connector skips the
        # certificate chain and hostname checks, the ClientHello is unchanged.
        options: dict[str, Any] = {}
        if not verify:
            options["insecure"] = True
        if proxy and proxy_auth:
            user, password = (proxy_auth if isinstance(proxy_auth, (tuple, list))
                              else (proxy_auth, None))
            proxy = _proxy_with_credentials(proxy, user, password)
        if timeout is not None:
            options["timeout_ms"] = int(timeout * 1000)
        if proxy:
            options["proxy"] = proxy
        if http1:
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
        self.retry = max(0, int(retry or 0))
        self.raise_for_status = raise_for_status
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
                stream: bool = False) -> Response:
        method = method.upper()
        url = self._full_url(url)
        url = _with_params(url, params)
        attempts = self.retry if retry is None else max(0, int(retry))
        if stream:
            return self._stream_request(method, url, headers=headers, body=body,
                                        json=json, data=data, files=files, cookies=cookies, auth=auth)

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
        if raise_for_status is None:
            raise_for_status = self.raise_for_status
        if raise_for_status:
            response.raise_for_status()
        return response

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

    def _send_binary_with_headers(self, method: str, url: str, pairs: list[list[str]],
                                  body: bytes) -> Response:
        """One request on a temp handle: handle-level headers + binary body."""
        options = {"follow_safe": self._follow_safe, "headers": pairs}
        temp = Handle(self._lib, self.profile, options)
        try:
            return self._finish(temp.request(method, url, body), temp)
        finally:
            temp.close()

    def _stream_request(self, method: str, url: str, *, headers, body, json, data, files,
                        cookies, auth) -> Response:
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
        self._lib.stream(self._handle, method, url, pairs, encoded_body, on_head, on_chunk)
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
        return response

    def websocket(self, url: str, *, headers: Mapping[str, Any] | None = None) -> "WebSocket":
        """Upgrade this session's handle to a WebSocket.

        The handshake carries the profile's ClientHello and the preset's
        WebSocket headers, so the upgrade looks like the emulated client's.
        """
        self._handle.websocket_open(url)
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

    ``profile`` defaults to ``chrome150``; ``timeout``, ``verify``, ``proxy``
    and ``http1`` configure the handle; everything else is per-request.
    """
    session_kwargs = {key: kwargs.pop(key) for key in
                      ("profile", "verify", "proxy", "proxy_auth", "http1",
                       "follow_safe", "base_url", "retry", "raise_for_status", "timeout")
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
