"""``requests_core.curl``: curl_cffi's low-level ``curl`` module names.

curl_cffi's ``curl_cffi.curl`` is the cffi binding over libcurl. This package's
engine has its own ABI, so this module supplies the same *names* a caller may
import — the debug-message type constants, the read/write callback return codes,
the handle class and the cffi callback stubs — with the same numeric values.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ._const import CurlECode, CurlHttpVersion, CurlInfo, CurlOpt
from ._websockets import CurlWsFlag
from ._curl_compat import Curl, ffi
from ._exceptions import CurlCffiWarning
from ._exceptions import CurlError as _CurlErrorName  # noqa: F401 - re-exported below
from ._multipart import CurlMime

# ``curl_cffi.curl`` re-exports the base error class under this name.
CurlError = _CurlErrorName

# CURLINFO debug-message types (CURLINFO_*): what a DEBUGFUNCTION receives.
CURLINFO_TEXT = 0
CURLINFO_HEADER_IN = 1
CURLINFO_HEADER_OUT = 2
CURLINFO_DATA_IN = 3
CURLINFO_DATA_OUT = 4
CURLINFO_SSL_DATA_IN = 5
CURLINFO_SSL_DATA_OUT = 6

# Callback return codes.
CURL_READFUNC_ABORT = 0x10000000
CURL_READFUNC_PAUSE = 0x10000001
CURL_WRITEFUNC_PAUSE = 0x10000001
CURL_WRITEFUNC_ERROR = 0xFFFFFFFF

DEFAULT_CACERT = "/etc/ssl/certs/ca-certificates.crt"

STATUS_LINE_RE = "HTTP/"
REASON_PHRASE_RE = None


def slist_to_list(slist: Any) -> list[str]:
    """Turn a curl string list into Python strings."""
    if slist is None:
        return []
    if isinstance(slist, (list, tuple)):
        return [str(item) for item in slist]
    return [str(slist)]


def ensure_int(value: Any) -> int:
    """Coerce a numeric string/bytes to int (curl sets many options that way)."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, bytes):
        value = value.decode()
    return int(value)


def bytes_to_hex(data: bytes, uppercase: bool = False) -> str:
    """A space-separated hex rendering of bytes."""
    fmt = "{:02X}" if uppercase else "{:02x}"
    return " ".join(fmt.format(byte) for byte in data)


# The cffi callback stubs: a caller may pass them to setopt, and this package
# records them on `Curl` without invoking libcurl.
def debug_function(*args: Any, **kwargs: Any) -> int:
    return 0


def debug_function_default(type_: int, data: bytes) -> None:
    return None


def read_callback(*args: Any, **kwargs: Any) -> int:
    return 0


def read_buffer_callback(*args: Any, **kwargs: Any) -> int:
    return 0


def write_callback(*args: Any, **kwargs: Any) -> int:
    return 0


def buffer_callback(*args: Any, **kwargs: Any) -> int:
    return 0


def _path(value: Any) -> Path:
    return Path(str(value))


Path = _path  # curl_cffi re-exports a Path helper; keep the name importable

__all__ = ["Curl", "ffi", "CurlError", "CurlMime", "CurlCffiWarning", "CurlECode", "CurlInfo",
           "CurlOpt", "CurlWsFlag", "CurlHttpVersion", "CURLINFO_TEXT",
           "CURLINFO_HEADER_IN", "CURLINFO_HEADER_OUT", "CURLINFO_DATA_IN",
           "CURLINFO_DATA_OUT", "CURLINFO_SSL_DATA_IN", "CURLINFO_SSL_DATA_OUT",
           "CURL_READFUNC_ABORT", "CURL_READFUNC_PAUSE", "CURL_WRITEFUNC_PAUSE",
           "CURL_WRITEFUNC_ERROR", "DEFAULT_CACERT", "STATUS_LINE_RE",
           "REASON_PHRASE_RE", "bytes_to_hex", "debug_function",
           "debug_function_default", "ensure_int", "read_buffer_callback",
           "read_callback", "slist_to_list", "write_callback", "buffer_callback"]
