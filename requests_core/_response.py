"""Response object returned by every request entry point."""
from __future__ import annotations

import json as _json
from datetime import timedelta as _timedelta
from http.client import responses as _reason_phrases
from typing import Any

from ._structures import CaseInsensitiveDict


class Response:
    """A single HTTP response.

    The native engine returns the final URL, the status, the HTTP version, the
    header list and the body. A body that is not valid UTF-8 travels back as
    lowercase hex, so ``content`` decodes it while ``text`` exposes the UTF-8
    form.
    """

    def __init__(self, reply: dict[str, Any]) -> None:
        if "error" in reply:
            raise ResponseError(str(reply["error"]))
        self.url: str = reply.get("url", "")
        self.status_code: int = int(reply.get("status", 0))
        self.http_version: str = reply.get("version", "")
        self.reason: str = _reason_phrases.get(self.status_code, "")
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
        self.cookies: list[dict[str, Any]] = []
        self.redirects: list[str] = []
        # ABI 4's request info, when the reply carries it.
        self.elapsed_ms: int | None = reply.get("elapsed_ms")
        self.download_size: int | None = reply.get("download_size")
        self.primary_ip: str | None = reply.get("primary_ip")
        self.primary_port: int | None = reply.get("primary_port")
        self.raw = b""

    @property
    def elapsed(self) -> "timedelta":
        """The engine-reported request duration."""
        return _timedelta(milliseconds=self.elapsed_ms or 0)

    # -- requests-compatible surface ---------------------------------------
    @property
    def text(self) -> str:
        """The body decoded as UTF-8; binary bodies raise. Use ``content``."""
        if not self._body_is_text:
            raise ValueError("binary body; use Response.content")
        return self._body_text

    @property
    def content(self) -> bytes:
        """The body as bytes, decoding the hex form of a binary body."""
        if self._body_bytes is None:
            self._body_bytes = self._body_text.encode("utf-8")
        return self._body_bytes

    @property
    def encoding(self) -> str | None:
        used = getattr(self, "encoding_used", None)
        if used:
            return used
        return "utf-8" if self._body_is_text else None

    def iter_content(self, chunk_size: int = 65536, decode_unicode: bool = False) -> Any:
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
            yield piece.decode("utf-8", "replace") if decode_unicode else piece

    def iter_lines(self, chunk_size: int = 65536, decode_unicode: bool = False, delimiter: str | None = None) -> Any:
        """The body split into lines, ``delimiter`` defaulting to the line breaks.

        Like requests, a trailing empty line is not yielded.
        """
        text = self.content.decode("utf-8", "replace") if decode_unicode or delimiter == "\n" else None
        if text is None:
            raw = self.content
            for line in raw.splitlines():
                yield line
            return
        pieces = text.split(delimiter) if delimiter else text.splitlines()
        for piece in pieces:
            if piece == "":
                continue
            yield piece

    def json(self, **kwargs: Any) -> Any:
        return _json.loads(self.text, **kwargs)

    def raise_for_status(self) -> None:
        if 400 <= self.status_code < 600:
            raise HTTPStatusError((self.status_code, self.reason), response=self)

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    def __bool__(self) -> bool:
        return self.ok

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None

    def __repr__(self) -> str:
        return f"<Response [{self.status_code}]>"


class ResponseError(RuntimeError):
    """The engine reported ``{"error": "..."}`` instead of a response."""


class HTTPStatusError(RuntimeError):
    """Raised by :meth:`Response.raise_for_status` for a 4xx/5xx status."""

    def __init__(self, *args: Any, response: Response) -> None:
        super().__init__(*args)
        self.response = response
