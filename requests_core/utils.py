"""``requests_core.utils``: the helpers curl_cffi keeps in its ``utils`` module.

Everything here is a pure function over strings/objects — the same utilities
curl_cffi's own request layer uses (URL quoting, parameter merging, header
line editing, version normalisation). They are exported here because a caller
may import them from ``curl_cffi.requests.utils``.
"""
from __future__ import annotations

import asyncio
import queue
from typing import Any, Optional, Union
from urllib.parse import ParseResult, parse_qsl, quote, urlencode, urljoin, urlparse

from . import NOT_SET
from ._exceptions import CurlCffiWarning, ImpersonateError, InvalidURL
from ._fingerprints import ExtraFingerprints
from ._multipart import CurlMime
from ._response import Request
from ._structures import Headers
from ._cookies import Cookies
from ._const import (CurlFollow, CurlHttpVersion, CurlOpt, CurlSslVersion)  # noqa: F401
from ._typing import ExtraFpDict, HttpMethod, HttpVersionLiteral, NotSetType  # noqa: F401

# The characters curl_cffi leaves un-quoted when it rewrites a URL.
SAFE_CHARS = set("!#$%&'()*+,/:;=?@[]~")
UNRESERVED_SET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz" + "0123456789-._~"
)
CURL_WRITEFUNC_ERROR = 0xFFFFFFFF

# curl's TLS tables, as curl_cffi names them for the ja3/akamai/extra_fp
# helpers. The engine takes the same names, so these are informational.
TLS_VERSION_MAP = {0x0301: "TLSv1.0", 0x0302: "TLSv1.1", 0x0303: "TLSv1.2", 0x0304: "TLSv1.3"}
TLS_CIPHER_NAME_MAP: dict[int, str] = {}
TLS_EC_CURVES_MAP: dict[int, str] = {23: "P-256", 24: "P-384", 25: "P-521",
                                     29: "X25519", 4588: "X25519MLKEM768"}


def is_absolute_url(url: str) -> bool:
    """Whether ``url`` has both a scheme and a host (curl_cffi's helper)."""
    parsed = urlparse(url)
    return bool(parsed.scheme and parsed.hostname)


def quote_path_and_params(url: str, quote_str: str = "") -> str:
    """Percent-encode the path and query, keeping ``SAFE_CHARS`` minus
    ``quote_str`` (curl_cffi's ``quote=`` semantics: the argument names
    characters to keep, not to encode)."""
    safe = "".join(SAFE_CHARS - set(quote_str))
    parsed = urlparse(url)
    encoded = urlencode(parse_qsl(parsed.query, keep_blank_values=True), doseq=True, safe=safe)
    return ParseResult(parsed.scheme, parsed.netloc, quote(parsed.path, safe=safe),
                       parsed.params, encoded, parsed.fragment).geturl()


def unquote_unreserved(uri: str) -> str:
    """Un-escape percent sequences that encode an unreserved character."""
    from ._exceptions import InvalidURL

    parts = uri.split("%")
    for i in range(1, len(parts)):
        head = parts[i][:2]
        if len(head) == 2 and head.isalnum():
            try:
                char = chr(int(head, 16))
            except ValueError as error:
                raise InvalidURL(f"Invalid percent-escape sequence: '{head}'") from error
            parts[i] = char + parts[i][2:] if char in UNRESERVED_SET else f"%{parts[i]}"
        else:
            parts[i] = f"%{parts[i]}"
    return "".join(parts)


def requote_uri(uri: str) -> str:
    """Re-quote a URI so it is fully and consistently percent-encoded."""
    safe_with_percent = "!#$%&'()*+,/:;=?@[]~|"
    safe_without_percent = "!#$&'()*+,/:;=?@[]~|"
    try:
        return quote(unquote_unreserved(uri), safe=safe_with_percent)
    except Exception:  # noqa: BLE001 - a malformed % is re-quoted instead
        return quote(uri, safe=safe_without_percent)


def update_url_params(url: str, params: Union[dict, list, tuple]) -> str:
    """Merge ``params`` into the URL query, curl_cffi's rule: a key present
    exactly once is replaced, anything else is appended; a bool/dict value is
    JSON-encoded."""
    import json
    from collections import Counter

    parsed = urlparse(url)
    current = parse_qsl(parsed.query, keep_blank_values=True)
    new_args = list(params.items()) if isinstance(params, dict) else list(params)
    old_count = Counter(name for name, _ in current)
    new_count = Counter(name for name, _ in new_args)
    for key, value in new_args:
        if isinstance(value, (bool, dict)):
            value = json.dumps(value)
        if old_count.get(key) == 1 and new_count.get(key) == 1:
            current = [(name, value if name == key else old) for name, old in current]
        else:
            current.append((key, value))
    return ParseResult(parsed.scheme, parsed.netloc, parsed.path, parsed.params,
                       urlencode(current, doseq=True), parsed.fragment).geturl()


def normalize_http_version(version: Union[Any, HttpVersionLiteral]) -> Any:
    """Map curl_cffi's literals onto the engine's spellings (``1.1``, ``2.0``,
    ``2tls``, ``2_prior_knowledge``); an already-numeric value passes through."""
    if isinstance(version, str):
        text = version.lower()
        return {"v1": "1.1", "v2": "2.0", "v2tls": "2tls",
                "v2_prior_knowledge": "2_prior_knowledge"}.get(text, version)
    return version


def normalize_browser_type(item: Any) -> str:
    """Expand curl_cffi's short preset aliases (``chrome`` → the newest
    Chrome the engine ships)."""
    from . import get_default_profile
    from ._typing import (DEFAULT_CHROME, DEFAULT_CHROME_ANDROID, DEFAULT_EDGE,
                          DEFAULT_FIREFOX, DEFAULT_SAFARI, DEFAULT_SAFARI_BETA,
                          DEFAULT_SAFARI_IOS, DEFAULT_SAFARI_IOS_BETA, DEFAULT_TOR)

    aliases = {
        "chrome": DEFAULT_CHROME, "edge": DEFAULT_EDGE, "firefox": DEFAULT_FIREFOX,
        "safari": DEFAULT_SAFARI, "safari_ios": DEFAULT_SAFARI_IOS,
        "safari_beta": DEFAULT_SAFARI_BETA, "safari_ios_beta": DEFAULT_SAFARI_IOS_BETA,
        "chrome_android": DEFAULT_CHROME_ANDROID, "tor": DEFAULT_TOR,
    }
    text = str(getattr(item, "value", item))
    return aliases.get(text, text or get_default_profile())


def update_header_line(header_lines: list[str], key: str, value: str,
                       replace: bool = False) -> None:
    """Set ``key: value`` in a list of header lines (replace the existing one
    in place when asked, otherwise leave it and append only when absent)."""
    found = False
    for index, line in enumerate(header_lines):
        if line.lower().startswith(key.lower() + ":"):
            found = True
            if replace:
                header_lines[index] = f"{key}: {value}"
            break
    if not found:
        header_lines.append(f"{key}: {value}")


def peek_queue(q: "queue.Queue", default: Any = None) -> Any:
    """The first item without removing it."""
    try:
        return q.queue[0]
    except IndexError:
        return default


def peek_aio_queue(q: "asyncio.Queue", default: Any = None) -> Any:
    """The first item of an asyncio queue without removing it."""
    try:
        return q._queue[0]  # type: ignore[attr-defined]
    except IndexError:
        return default


# The set_* helpers take a handle in curl_cffi; here they record the
# fingerprint strings on the object they are given when it has the attribute.
def set_ja3_options(curl: Any, ja3: str, permute: bool = False) -> None:
    setattr(curl, "ja3", ja3)
    if permute:
        setattr(curl, "permute_extensions", True)


def set_akamai_options(curl: Any, akamai: str) -> None:
    setattr(curl, "akamai", akamai)


set_perk_options = set_akamai_options


def set_extra_fp(curl: Any, extra_fp: Any) -> None:
    setattr(curl, "extra_fp", extra_fp)


def set_curl_options(curl_options: Any = None, **kwargs: Any) -> dict[str, Any]:
    """curl_cffi's request-preparation helper. This package renders every
    option in Python, so the function returns the merged option mapping rather
    than configuring a handle."""
    merged = dict(curl_options or {})
    merged.update(kwargs)
    return merged


def config_warnings(on: bool = False) -> None:
    """curl_cffi's warning toggle. This package always shows its warnings."""
    return None


def is_pro() -> bool:
    """curl_cffi reports whether its pro wheel is in use; there is no pro build."""
    return False


def code2error(code: int, msg: str = "") -> Any:
    """curl_cffi's ``code2error``: the exception class for a curl error code."""
    from ._exceptions import (ConnectionError as ConnErr, DNSError, InvalidURL,
                              ProxyError, SSLError, Timeout, TooManyRedirects,
                              RequestException)

    return {3: InvalidURL, 6: DNSError, 7: ConnErr, 28: Timeout, 35: SSLError,
            47: TooManyRedirects, 56: ProxyError, 60: SSLError}.get(
                int(code), RequestException)


def toggle_extension(curl: Any, extension_id: int, enable: bool) -> None:
    setattr(curl, f"extension_{extension_id}", bool(enable))


def toggle_extensions_by_ids(curl: Any, extension_ids: Any, enable: bool = True) -> None:
    for extension_id in extension_ids or ():
        toggle_extension(curl, int(extension_id), enable)


__all__ = [
    "code2error", "config_warnings", "is_pro", "NOT_SET", "CURL_WRITEFUNC_ERROR", "SAFE_CHARS", "TLS_CIPHER_NAME_MAP",
    "TLS_EC_CURVES_MAP", "TLS_VERSION_MAP", "UNRESERVED_SET", "is_absolute_url",
    "normalize_browser_type", "normalize_http_version", "peek_aio_queue",
    "peek_queue", "quote_path_and_params", "requote_uri", "set_akamai_options",
    "set_curl_options", "set_extra_fp", "set_ja3_options", "set_perk_options",
    "toggle_extension", "toggle_extensions_by_ids", "unquote_unreserved",
    "update_header_line", "update_url_params",
]
