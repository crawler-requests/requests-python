"""Response object returned by every request entry point."""
from __future__ import annotations

import json as _json
import re
import warnings
from datetime import timedelta as _timedelta
from http.client import responses as _reason_phrases
from typing import Any, Iterator

from ._exceptions import (BinaryBodyError, FileModeWarning, HTTPError, RequestException,
                          RequestsWarning)
from ._structures import CaseInsensitiveDict

class Request:
    """The request a response was sent for (curl_cffi's ``Request``).

    ``url``, ``method`` and ``headers`` describe what went on the wire;
    ``body`` is the request body as bytes, or None when there was none.
    """

    def __init__(self, url: str, headers: Any, method: str,
                 body: bytes | None = None) -> None:
        """The same required arguments curl_cffi's ``Request`` takes."""
        self.url = url
        self.headers = headers if headers is not None else {}
        self.method = method
        self.body = body

    def __repr__(self) -> str:
        return f"<Request [{self.method}]>"


_CHARSET = re.compile("charset=(?P<cs>[^;]+)", re.IGNORECASE)
CHARSET_RE = _CHARSET

# curl_cffi reports curl's CURL_HTTP_VERSION number (HTTP/2 -> 3, HTTP/3 -> 30);
# this package keeps the engine's printable form in `version_text`.
_VERSION_NUMBERS = {"HTTP/1.0": 2, "HTTP/1.1": 2, "HTTP/2": 3, "HTTP/2.0": 3,
                    "HTTP/3": 30, "HTTP/3.0": 30}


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

    def _binary_needs_encoding(self) -> bool:
        """A binary body with no charset and the default utf-8 has no way to decode."""
        if self._body_is_text:
            return False
        encoding = getattr(self, "_resolved_encoding", None)
        return bool(encoding) and encoding.lower().replace("-", "") == "utf8" \
            and not self.charset_encoding

    def __init__(self, reply: dict[str, Any]) -> None:
        if "error" in reply:
            from ._exceptions import from_engine
            raise from_engine(str(reply["error"]), reply.get("url"))
        self.url: str = reply.get("url", "")
        self.status_code: int = int(reply.get("status", 0))
        self._version_text: str = reply.get("version", "")
        self.http_version: int = _VERSION_NUMBERS.get(self._version_text.upper(), 0)
        self.reason: str = reply.get("reason") or _reason_phrases.get(self.status_code, "")
        self.ok: bool = bool(reply.get("ok", self.status_code < 400))
        # Every pair is kept: a header that appears twice (two Set-Cookie
        # lines, or `X-Multi: first` + `X-Multi: second`) must stay two
        # entries, so `get_list` sees both. `get`/`items` join them with a
        # comma, which is curl_cffi's split between the two readings.
        self.headers = CaseInsensitiveDict(reply.get("headers") or [])
        self._body_is_text: bool = bool(reply.get("body_is_text", True))
        self._body_text: str = reply.get("body", "") if self._body_is_text else ""
        self._body_bytes: bytes | None = None if self._body_is_text else bytes.fromhex(reply.get("body", ""))
        # `content` is a plain attribute on curl_cffi's Response (its
        # `_parse_response` assigns `rsp.content = buffer.getvalue()`), and the
        # streaming path assigns it too, so it has to be writable here.
        self.content: bytes = (self._body_text.encode("utf-8")
                               if self._body_bytes is None else self._body_bytes)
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
        # curl_cffi's `cache=` is a session option and the engine flags a hit.
        self.cached: bool = bool(reply.get("cached", False))
        self.request: "Request | None" = _request_of(reply)
        self.history: list[Any] = []
        self.infos: dict[str, Any] = {}
        self.default_encoding: Any = "utf-8"
        self._explicit_encoding: str | None = None
        # requests carries `Response.raw`; curl_cffi leaves it None until a
        # stream is attached, so it starts as None here too.
        self.raw: Any = None
        # A live body source for `stream=True`: chunks arrive as the engine
        # reads them, and `iter_content` yields them without waiting for the
        # whole body. `content` drains it, so both shapes still agree.
        self._stream_reader: Any = None
        # curl_cffi keeps `elapsed` as a plain timedelta attribute, and
        # `request_size`/`response_size` are set from curl's infos.
        self.elapsed: _timedelta = _timedelta(milliseconds=self.elapsed_ms or 0)
        # curl's request_size: the request head plus its body, as the engine's
        # top-level key reports it (the `infos` map only has what a caller asked
        # for by CURLINFO code).
        self.request_size = int(reply.get("request_size") or 0)
        self.response_size = self.download_size + self.header_size

    # -- requests/curl_cffi-compatible surface ------------------------------
    def __getattribute__(self, name: str) -> Any:
        """``content`` on a live ``stream=True`` response drains the transfer.

        curl_cffi keeps ``content`` a plain attribute (its buffered path
        assigns it, and ``_parse_response`` does the same), so this class does
        too. A live transfer cannot fill it eagerly without buffering the whole
        body, so the attribute read is the one place that collects it; after
        that the normal attribute is in place and later reads are plain.
        """
        if name == "content":
            reader = object.__getattribute__(self, "__dict__").get("_stream_reader")
            if reader is not None:
                object.__getattribute__(self, "read_body")()
        return object.__getattribute__(self, name)

    def read_body(self) -> bytes:
        """The whole body, draining a live ``stream=True`` transfer first.

        curl_cffi keeps ``content`` a plain attribute (its buffered path
        assigns it), so this package does too; a live transfer is collected
        here instead, and :attr:`content` is filled from the result.
        """
        if self._stream_reader is None:
            return self.content
        from ._exceptions import StreamConsumedError

        reader = self._stream_reader
        try:
            reader.drain_into(self)
            # A completed transfer is no longer a reader: `content` and
            # `iter_content` now work off the buffered body like any response.
            self._stream_reader = None
        except Exception as error:  # noqa: BLE001 - map the reader's own types
            from ._stream_reader import _BodyTooLarge, _StreamDropped

            if isinstance(error, _BodyTooLarge):
                raise StreamConsumedError(
                    f"response body exceeds the {error.args[0]}-byte max_filesize "
                    "(max_filesize)") from None
            if isinstance(error, _StreamDropped):
                raise StreamConsumedError(
                    "streaming response was closed before the body was read") from None
            raise
        return self.content

    def pop_text(self) -> None:
        """Drop the cached text so a re-decoded body is read fresh."""
        self.__dict__.pop("_text", None)

    @property
    def version_text(self) -> str:
        """The HTTP version as printable text (``"HTTP/2"``), the engine's own spelling."""
        return self._version_text

    @property
    def charset(self) -> str:
        """Alias for :attr:`encoding`."""
        return self.encoding  # type: ignore[return-value]

    @property
    def charset_encoding(self) -> str | None:
        """The encoding the ``Content-Type`` header names, if any."""
        return _parse_charset(self.headers.get("content-type"))

    @property
    def encoding(self) -> str:
        """The encoding used to decode :attr:`text`.

        Priority (curl_cffi's own): an assigned ``resp.encoding``, then the
        ``Content-Type`` charset, then ``default_encoding`` — a string, or a
        callable that receives the body and returns the encoding name. The
        first read is cached, so a later ``resp.encoding = ...`` is refused
        once ``text`` has been produced.
        """
        if not hasattr(self, "_resolved_encoding"):
            self._resolve_encoding()
        return self._resolved_encoding

    def _resolve_encoding(self) -> None:
        """Pick the encoding: charset header, then ``default_encoding``.

        A callable ``default_encoding`` that does not return a string is
        treated as returning the decoded text itself (requests' autodetection
        contract), which :attr:`text` then uses directly.
        """
        value = self.charset_encoding
        if value is None:
            default = self.default_encoding
            if isinstance(default, str):
                value = default
            elif callable(default):
                import codecs

                probe = default(self.content)
                # curl_cffi's contract is "returns an encoding name"; a return
                # value that is not a codec name is taken as the decoded text
                # itself, which is how this package has always accepted
                # ``default_encoding=lambda raw: raw.decode().upper()``.
                if isinstance(probe, str):
                    try:
                        codecs.lookup(probe)
                        value = probe
                    except (LookupError, ValueError):
                        self._auto_text = probe
                else:
                    self._auto_text = probe
        self._resolved_encoding = value or "utf-8"

    @encoding.setter
    def encoding(self, value: str | None) -> None:
        if hasattr(self, "_text"):
            raise ValueError("Cannot set encoding after text has been accessed")
        self._resolved_encoding = value
        # A body the engine already decoded as UTF-8 has to be re-decoded with
        # the new codec, or `text` would keep the engine's rendering.
        if self._body_is_text:
            self._body_is_text = False
            self._body_text = ""

    @property
    def text(self) -> str:
        """The body decoded with :attr:`encoding`.

        The first read is cached (curl_cffi's behaviour), so ``encoding``
        cannot be reassigned afterwards.
        """
        if not hasattr(self, "_text"):
            if not hasattr(self, "_resolved_encoding"):
                # Resolve first, so an assigned encoding counts.
                self._resolve_encoding()
            if hasattr(self, "_auto_text"):
                # A callable `default_encoding` returned the decoded text itself.
                self._text = self._auto_text
                return self._text
            # A text body decoded at the engine boundary is already the text;
            # curling it back through the resolved encoding would defeat a
            # callable `default_encoding` that returns the decoded text.
            if self._stream_reader is not None:
                self._text = self.read_body().decode(self.encoding, errors="replace")
            elif self._body_is_text and self._body_text:
                self._text = self._body_text
            elif not self.content:
                self._text = ""
            elif self._binary_needs_encoding():
                # curl_cffi decodes with the resolved encoding and
                # errors="replace", so a binary body yields U+FFFD rather than
                # raising; matching that keeps a caller's `.text` working.
                self._text = self.content.decode(self.encoding, errors="replace")
            else:
                try:
                    self._text = self.content.decode(self.encoding, errors="replace")
                except (UnicodeDecodeError, LookupError):
                    self._text = self.content.decode("utf-8-sig")
        return self._text


    def iter_content(self, chunk_size: int | None = 65536, decode_unicode: bool = False) -> Iterator[Any]:
        """The body in ``chunk_size`` slices.

        On a ``stream=True`` response this is a live reader: chunks are cut to
        ``chunk_size`` as the engine delivers them, so the first bytes are
        usable before the whole body has arrived (curl_cffi's queue does the
        same). A buffered response is sliced after the fact.
        """
        if chunk_size is None or chunk_size <= 0:
            chunk_size = 65536
        if self._stream_reader is not None:
            yield from self._stream_reader.chunks(chunk_size, decode_unicode, self.encoding)
            return
        body = self.read_body()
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

    def json(self, **kw: Any) -> Any:
        """Parse the body as JSON; a bad body raises :class:`JSONDecodeError`."""
        from ._exceptions import JSONDecodeError

        try:
            return _json.loads(self.text, **kw)
        except _json.JSONDecodeError as error:
            raise JSONDecodeError(str(error), error.doc, error.pos) from error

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
        """Raise curl_cffi's ``HTTPError`` for a 4xx/5xx response."""
        if not self.ok:
            # curl_cffi raises HTTPError itself; raising the base keeps
            # `type(error).__name__` equal for a caller that switches on it.
            raise HTTPError(f"HTTP Error {self.status_code}: {self.reason}",
                            response=self)

    def close(self) -> None:
        """Close the streaming connection, dropping any unread body.

        A buffered response is a no-op; a live ``stream=True`` response stops
        the reader so a partial ``iter_content`` does not leak a thread.
        """
        if self._stream_reader is not None:
            # `abort=True` marks the unread body as dropped. The reader stays
            # attached, so a later `content` reports that instead of returning
            # the (empty) buffer the head left behind.
            self._stream_reader.close(abort=True)

    async def aclose(self) -> None:
        """Async counterpart of :meth:`close`; a no-op for a buffered response."""
        self.close()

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

    # curl_cffi's Response has no `__bool__`, so `if response:` is always
    # truthy; callers test `.ok` instead. Defining one here made an error
    # response falsy, which diverges from the library being replaced.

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


def _request_of(reply: dict[str, Any]) -> "Request | None":
    """curl_cffi's ``Response.request``: what the transport actually sent."""
    sent = reply.get("request")
    if not isinstance(sent, dict):
        return None
    # curl_cffi's Request.headers is a Headers (not a plain dict), so
    # `.get_list()` and the case-insensitive lookup keep working.
    from ._structures import Headers as _Headers

    headers = _Headers()
    for pair in sent.get("headers") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            headers[str(pair[0])] = pair[1]
    # The engine reports the body only by size; the caller's own body is
    # spliced in by `_finish` when it has it.
    body = reply.get("_request_body")
    if body is None and sent.get("body") is not None:
        body = sent["body"].encode() if isinstance(sent["body"], str) else sent["body"]
    return Request(url=str(sent.get("url") or reply.get("url") or ""), headers=headers,
                   method=str(sent.get("method") or ""), body=body)


def _cookies_view(values: list[dict[str, Any]]) -> "Cookies":
    """The response's cookies, as curl_cffi's :class:`Cookies`.

    The engine reports one attribute dict per ``Set-Cookie``; a ``Cookies``
    keeps the domain/path/secure/expiry of each, and still answers
    ``resp.cookies["name"]`` / ``.get(...)`` / ``dict(...)`` as a mapping.
    """
    from ._cookies import Cookies

    jar = Cookies()
    for value in values:
        if not isinstance(value, dict):
            continue
        # The engine's own jar (`rci_client_cookies`) uses lowercase keys; the
        # Netscape `SET` lines this package parses use `Name`/`Value` casing.
        jar.set(str(value.get("name", value.get("Name", ""))),
                str(value.get("value", value.get("Value", ""))),
                domain=str(value.get("domain", value.get("Domain", "")) or ""),
                path=str(value.get("path", value.get("Path", "/")) or "/"),
                secure=bool(value.get("secure", value.get("Secure", False))),
                expires=value.get("expires", value.get("Expires")) or None,
                http_only=bool(value.get("http_only", value.get("HttpOnly", False))))
    return jar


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
