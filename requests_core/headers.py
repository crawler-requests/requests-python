"""`requests_core.headers`: case-insensitive Headers (curl_cffi's submodule name)."""
from __future__ import annotations

from typing import Any, AnyStr, Optional, Union

from ._structures import CaseInsensitiveDict, _normalize_key, _normalize_value, _to_str

Headers = CaseInsensitiveDict
HeaderTypes = Union[
    "CaseInsensitiveDict",
    "dict",
    list,
    tuple,
    None,
]
"""The shapes ``headers=`` accepts (kept for curl_cffi's name)."""
SENSITIVE_HEADERS = {"authorization", "proxy-authorization"}


def to_str(value: Any, encoding: str = "utf-8") -> str:
    """Decode a header key/value to text."""
    import ctypes  # noqa: F401 - keep the module light but explicit

    return _to_str(value, encoding)


def normalize_header_key(value: Any, lower: bool, encoding: Optional[str] = None) -> bytes:
    """Coerce a header key to bytes, lower-casing it when asked."""
    return _normalize_key(value, lower, encoding)


def normalize_header_value(value: Any, encoding: Optional[str] = None) -> Optional[bytes]:
    """Coerce a header value to bytes (None stays None)."""
    return _normalize_value(value, encoding)


def obfuscate_sensitive_headers(items: Any) -> Any:
    """Yield the (key, value) pairs with auth values replaced by ``[secure]``."""
    from ._structures import obfuscate_sensitive_headers as _obfuscate

    return _obfuscate(items)


__all__ = ["Headers", "HeaderTypes", "SENSITIVE_HEADERS", "to_str", "normalize_header_key",
           "normalize_header_value", "obfuscate_sensitive_headers"]
