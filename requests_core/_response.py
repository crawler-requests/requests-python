"""Response object returned by every request entry point."""
from __future__ import annotations

import json as _json
import re
import warnings
from datetime import timedelta as _timedelta
from http.client import responses as _reason_phrases
from typing import Any, Iterator

from ._exceptions import FileModeWarning, HTTPError, RequestException, RequestsWarning
from ._structures import CaseInsensitiveDict

_CHARSET = re.compile("charset=(?P<cs>[^;]+)", re.IGNORECASE)


def _parse_charset(content_type: str | None) -> str | None:
    """The charset a ``Content-Type`` header names, lowercased, or None."""
    if not content_type:
        return None
    match = _CHARSET.search(content_type)
    if not match:
        return None
    value = match.group("cs").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value or None


def _split_lines(chunks: Iterator[bytes], delimiter: str | None, decode_unicode: bool) -> Iterator[Any]:
    """Group chunks into lines the way requests/curl_cffi do.

    A chunk is split into lines and the last fragment is held back, because it
    may continue in the next chunk. A delimiter of None means any line break.
    """
    pending: Any = None
    for chunk in chunks:
        if pending is not None:
            chunk = pending + chunk
        lines = chunk.split(delimiter) if delimiter else chunk.splitlines()
        pending = None
        if lines:
            # A trailing fragment continues in the next chunk unless the chunk
            # itself ends on a line break.
            ends_line_break = bool(chunk) and (chunk[-1:] == delimiter_window(delimiter, chunk))
            if not ends_line_break and lines[-1]:
                pending = lines.pop()
        yield from lines
    if pending is not None:
        yield pending


def delimiter_window(delimiter: str | None, chunk: Any) -> Any:
    """Whether a chunk ending is itself a line terminator."""
    if delimiter:
        return delimiter
    return b"\n" if isinstance(chunk, bytes) else "\n"


class Response:
    """A single HTTP response.

    The native engine returns the final URL, the status, the HTTP version, the
    header list and the body. A body that is not valid UTF-8 travels back as
    lowercase hex, so ``content`` decodes it while ``text`` exposes the UTF-8
    form.

    The surface mirrors ``curl_cffi.requests.Response`` attribute for
    attribute: ``status_code``, ``reason``, ``ok``, ``headers``, ``cookies``,
    ``elapsed``, ``encoding``/``charset``/``charset_encoding``,
    ``default_encoding``, ``redirect_count``, ``redirect_url``,
    ``http_version``, ``primary_ip``/``primary_port``, ``download_size``,
    ``upload_size``, ``header_size``, ``request_size``, ``response_size`` and
    ``infos``.
    """

    def __init__(self, reply: dict[str, Any]) -> None:
        if "error" in reply:
            from ._exceptions import from_engine
            raise from_engine(str(reply["error"]), reply.get("url"))
        self.url: str = reply.get("url", "")
        self.status_code: int = int(reply.get("status", 0))
        self.http_version: str = reply.get("version", "")
        self.reason: str = reply.get("reason") or _reason_phrases.get(self.status_code, "")
        self.ok: bool = bool(reply.get("ok", self.status_code < 400))
        self.headers = CaseInsensitiveDict()
        for name, value in reply.get("headers", []):
            existing = self.headers.get(name)
            # Multiple Set-Cookie values arrive as separate pairs; join others
            # with a comma the way http.client does.
            if existing is not None and name.lower() != "set-cookie":
                value = f"{existing}, {value}"
            self.headers[name] = value
        self._body_is_text: bool = bool(reply.get("body_is_text", True))
        self._body_text: str = reply.get("body", "") if self._body_is_text else ""
        self._body_bytes: bytes | None = None if self._body_is_text else bytes.fromhex(reply.get("body", ""))
        # Cookies and redirect history are attached by the caller from
        # rci_client_activity, so the CLI-shaped response fields stay present.
        self.cookies: Any = _cookies_view([])
        self.redirects: list[str] = []
        # ABI 4's request info, when the reply carries it.
        self.elapsed_ms: int | None = reply.get("elapsed_ms")
        self.download_size: int = int(reply.get("download_size") or 0)
        self.upload_size: int = int(reply.get("upload_size") or 0)
        self.header_size: int = int(reply.get("header_size") or 0)
        self.primary_ip: str = reply.get("primary_ip") or ""
        self.primary_port: int = int(reply.get("primary_port") or 0)
        self.local_ip: str = reply.get("local_ip") or ""
        self.local_port: int = int(reply.get("local_port") or 0)
        self.redirect_count: int = int(reply.get("redirect_count") or 0)
        self.redirect_url: str = reply.get("redirect_url") or ""
        self.history: list[dict[str, Any]] = []
        self.infos: dict[str, Any] = {}
        self.default_encoding: Any = "utf-8"
        self._explicit_encoding: str | None = None
        self.raw = b""

    # -- requests/curl_cffi-compatible surface ------------------------------
    @property
    def elapsed(self) -> _timedelta:
        """The engine-reported request duration."""
        return _timedelta(milliseconds=self.elapsed_ms or 0)

    @property
    def charset(self) -> str:
        """Alias for :attr:`encoding`."""
        return self.encoding  # type: ignore[return-value]

    @property
    def charset_encoding(self) -> str | None:
        """The encoding the ``Content-Type`` header names, if any."""
        return _parse_charset(self.headers.get("content-type"))

    @property
    def encoding(self) -> str | None:
        """The encoding used to decode :attr:`text`.

        Priority (curl_cffi's own): an assigned ``resp.encoding``, then the
        ``Content-Type`` charset, then ``default_encoding`` — a string, or a
        callable that receives the body (and any value it returns is taken as
        an encoding *name* when it is a string, or as the decoded text when it
        is not).
        """
        if self._explicit_encoding:
            return self._explicit_encoding
        if getattr(self, "_resolved_encoding", None):
            return self._resolved_encoding
        charset = self.charset_encoding
        if charset:
            self._resolved_encoding = charset
            return charset
        default = self.default_encoding
        if isinstance(default, str):
            self._resolved_encoding = default
        elif callable(default):
            probe = default(self.content)
            self._resolved_encoding = probe if isinstance(probe, str) else "utf-8"
        else:
            self._resolved_encoding = "utf-8"
        return self._resolved_encoding

    @encoding.setter
    def encoding(self, value: str | None) -> None:
        self._explicit_encoding = value

    @property
    def text(self) -> str:
        """The body decoded with :attr:`encoding`.

        A binary (non-UTF-8) body raises unless the caller assigned
        ``resp.encoding`` first, which is how requests and curl_cffi behave.
        """
        if self._body_is_text:
            return self._body_text
        # curl_cffi: a binary body is still decodable once an encoding is known
        # (explicitly set, from the header, or from `default_encoding`). Only
        # the truly undecodable case (no charset, no explicit encoding and the
        # default is utf-8) raises, so a caller is told to set one.
        if not self._can_decode_binary():
            raise ValueError("binary body; use Response.content or set resp.encoding")
        raw = self.content
        if not raw:
            return ""
        encoding = self.encoding or "utf-8"
        try:
            return raw.decode(encoding, "replace")
        except LookupError:
            return raw.decode("utf-8", "replace")

    def _can_decode_binary(self) -> bool:
        """Whether the binary body has a usable encoding to decode with."""
        if self._explicit_encoding or self.charset_encoding:
            return True
        default = self.default_encoding
        if isinstance(default, str):
            return default != "utf-8"
        return callable(default)

    @property
    def content(self) -> bytes:
        """The body as bytes, decoding the hex form of a binary body."""
        if self._body_bytes is None:
            self._body_bytes = self._body_text.encode("utf-8")
        return self._body_bytes

    @property
    def request_size(self) -> int:
        return int(self.infos.get("request_size") or 0)

    @property
    def response_size(self) -> int:
        """curl's ``response_size``: body bytes plus header bytes."""
        return self.download_size + self.header_size

    def iter_content(self, chunk_size: int | None = 65536, decode_unicode: bool = False) -> Iterator[Any]:
        """The body in ``chunk_size`` slices.

        The engine has already delivered the whole body (``stream=True`` reads
        it incrementally but the ``Response`` is complete when it returns), so
        this is a slicing iterator over the decoded bytes, not a live socket
        reader. ``decode_unicode=True`` yields text chunks instead.
        """
        if chunk_size is None or chunk_size <= 0:
            chunk_size = 65536
        body = self.content
        for start in range(0, len(body), chunk_size):
            piece = body[start:start + chunk_size]
            yield piece.decode(self.encoding or "utf-8", "replace") if decode_unicode else piece

    def iter_lines(self, chunk_size: int | None = 65536, decode_unicode: bool = False,
                   delimiter: str | None = None) -> Iterator[Any]:
        """Line by line, matching curl_cffi's behaviour.

        A fragment that ends mid-line is carried into the next chunk; a
        ``delimiter`` overrides the default line breaks.
        """
        return _split_lines(self.iter_content(chunk_size, decode_unicode), delimiter, decode_unicode)

    def json(self, **kwargs: Any) -> Any:
        """Parse the body as JSON; a bad body raises :class:`JSONDecodeError`."""
        from ._exceptions import JSONDecodeError

        try:
            return _json.loads(self.text, **kwargs)
        except _json.JSONDecodeError as error:
            raise JSONDecodeError(str(error)) from error

    def markdown(self) -> str:
        """The body as Markdown, when ``markdownify`` and ``readability`` are installed."""
        try:
            import markdownify  # type: ignore[import-not-found]
            from readability import Document  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ImportError(
                "markdown() needs the optional dependencies: pip install markdownify readability-lxml"
            ) from exc
        document = Document(self.content)
        title = document.title()
        summary = document.summary(html_partial=True)
        return markdownify.markdownify(f"<h1>{title}</h1><main>{summary}</main>")

    def raise_for_status(self) -> None:
        """Raise :class:`HTTPStatusError` (a subclass of curl_cffi's ``HTTPError``)."""
        if not self.ok:
            raise HTTPStatusError(f"HTTP Error {self.status_code}: {self.reason}", response=self)

    def close(self) -> None:
        """Close the streaming connection; a no-op for a buffered response."""

    def aclose(self) -> Any:
        """Async counterpart of :meth:`close`; a no-op for a buffered response."""

    async def acontent(self) -> bytes:
        """Async :attr:`content`."""
        return self.content

    async def atext(self) -> str:
        """Async :attr:`text`."""
        return self.text

    async def aiter_content(self, chunk_size: int | None = 65536, decode_unicode: bool = False):
        """Async :meth:`iter_content`."""
        for piece in self.iter_content(chunk_size, decode_unicode):
            yield piece

    async def aiter_lines(self, chunk_size: int | None = 65536, decode_unicode: bool = False,
                          delimiter: str | None = None):
        """Async :meth:`iter_lines`."""
        for line in self.iter_lines(chunk_size, decode_unicode, delimiter):
            yield line

    def __bool__(self) -> bool:
        return self.ok

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def info(self) -> dict[str, Any]:
        """The useful diagnostics as one dict (what ``-v`` prints in the CLI)."""
        return {
            "status": self.status_code,
            "reason": self.reason,
            "http_version": self.http_version,
            "url": self.url,
            "redirect_count": self.redirect_count,
            "elapsed_ms": self.elapsed_ms,
            "primary_ip": self.primary_ip,
            "primary_port": self.primary_port,
            "download_size": self.download_size,
            "upload_size": self.upload_size,
            "header_size": self.header_size,
        }

    def save(self, path: Any) -> "Response":
        """Write the body to ``path`` and return ``self``."""
        from pathlib import Path

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.content)
        return self

    def show(self) -> "Response":
        """Print a short status block to stdout and return ``self``.

        ``resp = requests_core.get(url).show()`` is the interactive one-liner:
        the status line, the timing, the peer address and the body length, then
        the body itself.
        """
        print(f"{self.http_version} {self.status_code} {self.reason}  "
              f"({self.elapsed_ms} ms, {self.primary_ip}:{self.primary_port}, "
              f"{self.download_size} B)")
        print(self.text if self._body_is_text else self.content)
        return self

    def __repr__(self) -> str:
        return f"<Response [{self.status_code}]>"


def _cookies_view(values: list[dict[str, Any]]) -> "_CookieList":
    """The dict-like view for the list ``_parse_cookie_changes`` produces."""
    view = _CookieList()
    view.extend(values)
    return view


class _CookieList(list):
    """A response's cookies: a list of dicts that also answers ``items()``/``get``.

    curl_cffi models them as a :class:`Cookies` (a dict of name -> value with
    attributes); the engine reports attribute dicts, so this keeps both
    readings working without losing the attributes.
    """

    def items(self):
        return [(cookie["Name"], cookie["Value"]) for cookie in self]

    def get(self, name: str, default: Any = None) -> Any:
        for cookie in self:
            if cookie.get("Name") == name:
                return cookie.get("Value")
        return default

    def to_dict(self) -> dict[str, str]:
        return dict(self.items())


class ResponseError(RequestException):
    """The engine reported ``{"error": "..."}`` instead of a response."""


class HTTPStatusError(HTTPError):
    """Raised by :meth:`Response.raise_for_status` for a 4xx/5xx status.

    Subclasses curl_cffi's ``HTTPError`` so either name catches it.
    """

    def __init__(self, *args: Any, response: Response) -> None:
        super().__init__(args[0] if args else "")
        self.response = response
        self.code = response.status_code
