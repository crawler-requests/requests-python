"""Request-body encoding that lives in Python, not in the C ABI.

curl_cffi's request layer does all of this without the native library's help;
the ABI only needs a body and a content-type. Splitting the code out keeps
`Session.request` readable and lets each encoder be tested on its own.
"""
from __future__ import annotations

import base64
import mimetypes
import os
import secrets
from typing import Any, Mapping, Sequence
from urllib.parse import urlencode

# Boundary prefixes curl-impersonate's presets use, so a form looks like the
# browser's own (see the engine's src/form.rs).
_BOUNDARY_PREFIX = {
    "webkit": "----webkitformboundary",
    "firefox": "------geckoformboundary",
}


def encode_form(data: Mapping[str, Any]) -> str:
    """A ``application/x-www-form-urlencoded`` body from a mapping or pairs."""
    if isinstance(data, Mapping):
        pairs = list(data.items())
    else:
        pairs = list(data)
    return urlencode(pairs)


# libcurl's own multipart boundary: 24 dashes plus 22 random characters, which
# is what `curl -F` (and therefore curl_cffi's `multipart=`) puts on the wire.
# Measured from a real exchange: the first body line is `--` + 46 characters
# (26 of them dashes), so the boundary itself is 24 dashes + 22 characters.
_CURL_BOUNDARY_DASHES = "-" * 24
_CURL_BOUNDARY_ALPHABET = ("abcdefghijklmnopqrstuvwxyz"
                           "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


def curl_style_boundary() -> str:
    """libcurl's multipart boundary, for ``CurlMime`` parts."""
    body = "".join(secrets.choice(_CURL_BOUNDARY_ALPHABET) for _ in range(22))
    return _CURL_BOUNDARY_DASHES + body


def encode_multipart(fields: Any, boundary_kind: str = "webkit",
                     boundary: str | None = None) -> tuple[bytes, str]:
    """Return (body bytes, boundary) for ``multipart/form-data``.

    `fields` accepts a dict, or an iterable of (name, value) pairs where a
    value may be a file-like object, bytes, or a ``(filename, content)`` 2/3
    tuple, which becomes a file part. The boundary shape follows the profile's
    browser so the request is not the only thing that stands out.
    """
    if boundary is None:
        boundary = _BOUNDARY_PREFIX.get(boundary_kind, _BOUNDARY_PREFIX["webkit"]) + secrets.token_hex(16)
    if isinstance(fields, Mapping):
        pairs = list(fields.items())
    else:
        pairs = list(fields)

    out = bytearray()
    for name, value in pairs:
        out += b"--" + boundary.encode() + b"\r\n"
        if _is_file_part(value):
            filename, content, declared_type = _unwrap_file_part(value)
            out += f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode()
            # A part's own type wins; otherwise guess from the file name the
            # way libcurl does, and only fall back to octet-stream after that.
            content_type = declared_type or mimetypes.guess_type(str(filename))[0] or "application/octet-stream"
            out += f"Content-Type: {content_type}\r\n\r\n".encode()
            out += content if isinstance(content, bytes) else content.read()
            out += b"\r\n"
        elif hasattr(value, "read"):  # a bare file-like object
            filename = getattr(value, "name", "upload")
            out += f'Content-Disposition: form-data; name="{name}"; filename="{os.path.basename(filename)}"\r\n'.encode()
            out += b"Content-Type: application/octet-stream\r\n\r\n"
            out += value.read()
            out += b"\r\n"
        else:
            out += f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
            out += _as_bytes(value) + b"\r\n"
    out += b"--" + boundary.encode() + b"--\r\n"
    return bytes(out), boundary


def _is_file_part(value: Any) -> bool:
    return isinstance(value, tuple) and len(value) in (2, 3) and isinstance(value[0], str)


def _unwrap_file_part(value: tuple) -> tuple[str, Any, str | None]:
    """``(filename, content[, content_type])``; the type may be absent."""
    return value[0], value[1], (value[2] if len(value) > 2 else None)


def _as_bytes(value: Any) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    return str(value).encode("utf-8")


def encode_basic_auth(user: str, password: str | None = None) -> str:
    token = f"{user}:{password or ''}".encode("utf-8")
    return "Basic " + base64.b64encode(token).decode("ascii")


def encode_cookie_header(cookies: Any) -> str:
    """The ``Cookie`` header value from a dict or requests-style jar.

    libcurl installs cookies one at a time and its jar reads them back last-in
    first-out, so curl_cffi's header lists the most recently added cookie
    first: ``{"a": 1, "b": 2, "c": 3}`` goes out as ``c=3; b=2; a=1``. Sending
    the map's own order instead would put a different byte sequence on the
    wire, which a fingerprint can see.
    """
    if cookies is None:
        return ""
    if isinstance(cookies, Mapping):
        items = list(cookies.items())
    else:
        try:
            # requests.CookieJar / Cookie objects expose get_dict() or items().
            items = list(cookies.items())
        except AttributeError:
            items = list(cookies)
    return "; ".join(f"{name}={value}" for name, value in reversed(items))
