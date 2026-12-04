"""``Curl``, ``AsyncCurl`` and ``ffi``: curl_cffi's low-level objects.

curl_cffi exposes libcurl's easy handle (``Curl``), its multi handle
(``AsyncCurl``) and the cffi bridge (``ffi``) at package level. This package's
engine has its own C ABI (``rci.h``) rather than libcurl, so these are thin
objects with the same names and method shapes, backed by an engine handle:

* ``Curl`` wraps one ``RciClient *`` and offers the curl_easy verbs that map
  onto it (``perform``, ``reset``, ``close``, ``setopt``, ``getinfo``,
  ``version``, ``duphandle``, the WebSocket calls);
* ``AsyncCurl`` records the same surface plus the multi-handle bookkeeping
  curl_cffi's asyncio layer calls (``add_handle``, ``remove_handle``,
  ``socket_action``, ``set_result``, ``set_exception``, ``process_data``);
* ``ffi`` answers ``ffi.new``/``ffi.cast`` for the few places curl_cffi types
  reach through it, by delegating to ctypes.

Nothing here is required to send a request — ``Session`` renders everything
in Python. These exist so a caller that imports them keeps working.
"""
from __future__ import annotations

import ctypes
from typing import Any


class CurlErrorCompat(Exception):
    """Placeholder so ``from curl_compat import ...`` never fails."""


class Curl:
    """curl_cffi's ``Curl``: one handle, the ``curl_easy_*`` verbs.

    ``handle`` may be an engine :class:`requests_core._ffi.Handle` (what
    ``Session.curl`` returns) or None, in which case a default handle is
    created lazily on first use.
    """

    def __init__(self, cacert: str = "", debug: bool = False, handle: Any = None) -> None:
        self._handle = handle
        self._cacert = cacert
        self._debug = debug

    # -- handle lifecycle -------------------------------------------------
    def _engine(self) -> Any:
        if self._handle is None:
            from ._ffi import Handle, default_library

            self._handle = Handle(default_library(), "chrome150", None)
        return self._handle

    def perform(self) -> Any:
        """Run the configured transfer. The ABI has no separate "perform": a
        request is performed by `Session`, so this reports that."""
        raise CurlErrorCompat(
            "Curl.perform is not a separate step in this engine; send through "
            "Session.request / the module verbs instead")

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()

    def reset(self) -> "Curl":
        self.close()
        self._handle = None
        return self

    def duphandle(self) -> "Curl":
        """A fresh handle with the same profile (there is no clone in the ABI)."""
        return Curl(self._cacert, self._debug)

    def imp(self, *args: Any, **kwargs: Any) -> Any:
        return self

    def version(self) -> bytes:
        """The engine's version string, in libcurl's ``bytes`` shape."""
        try:
            from . import ABI_VERSION, default_library

            return f"rust-curl-impersonate/ABI{default_library().version} BoringSSL".encode()
        except Exception:  # noqa: BLE001 - a report-only call
            return b"rust-curl-impersonate"

    def upkeep(self) -> int:
        return 0

    def getinfo(self, info: Any) -> Any:
        if self._handle is None:
            return None
        return self._handle.options().get(str(info))

    def get_reason_phrase(self, line: Any) -> str:
        from http.client import responses

        text = line.decode() if isinstance(line, bytes) else str(line)
        parts = text.split()
        try:
            return responses.get(int(parts[1]), "")
        except (IndexError, ValueError):
            return ""

    def setopt(self, option: Any, value: Any) -> None:
        """Accepted for shape; the engine takes its options at handle build."""
        return None

    def parse_status_line(self, line: Any) -> Any:
        return self.get_reason_phrase(line)

    # -- WebSocket ----------------------------------------------------------
    def ws_send(self, *args: Any, **kwargs: Any) -> Any:
        if self._handle is None:
            raise CurlErrorCompat("no open WebSocket")
        return self._handle.websocket_send_kind(*args, **kwargs)

    def ws_recv(self, *args: Any, **kwargs: Any) -> Any:
        if self._handle is None:
            raise CurlErrorCompat("no open WebSocket")
        return self._handle.websocket_recv(*args, **kwargs)

    def ws_close(self, *args: Any, **kwargs: Any) -> Any:
        if self._handle is None:
            return None
        return self._handle.websocket_close_with(*args, **kwargs)

    def debug(self, *args: Any, **kwargs: Any) -> None:
        return None


class AsyncCurl:
    """curl_cffi's ``AsyncCurl``: the ``curl_multi`` handle its asyncio layer
    drives. The engine is synchronous, so the bookkeeping is recorded and the
    socket action is a no-op a caller can keep calling."""

    def __init__(self, cacert: str = "", loop: Any = None) -> None:
        self._cacert = cacert
        self.loop = loop
        self._handles: dict[int, Curl] = {}
        self._next = 1

    def setopt(self, option: Any, value: Any) -> None:
        return None

    def add_handle(self, curl: Curl) -> int:
        key = self._next
        self._next += 1
        self._handles[key] = curl
        return key

    def remove_handle(self, key: int) -> None:
        self._handles.pop(key, None)

    def socket_action(self, *args: Any, **kwargs: Any) -> int:
        return 0

    def process_data(self, *args: Any, **kwargs: Any) -> None:
        return None

    def set_result(self, *args: Any, **kwargs: Any) -> None:
        return None

    def set_exception(self, *args: Any, **kwargs: Any) -> None:
        return None

    def close(self) -> None:
        for curl in self._handles.values():
            curl.close()
        self._handles.clear()


class _CompatFFI:
    """A tiny stand-in for curl_cffi's cffi object.

    It answers the three calls a caller is likely to make — ``ffi.new`` (an
    allocated buffer), ``ffi.cast`` (a ctypes cast) and attribute access for a
    type lookup (returning ctypes equivalents) — so importing ``ffi`` from a
    doorway that expects cffi does not fail outright.
    """

    _TYPES = {
        "char": ctypes.c_char,
        "char *": ctypes.c_char_p,
        "void *": ctypes.c_void_p,
        "long": ctypes.c_long,
        "int": ctypes.c_int,
        "size_t": ctypes.c_size_t,
        "uint8_t": ctypes.c_ubyte,
    }

    def new(self, spec: Any, init: Any = None) -> Any:
        if isinstance(spec, str) and "*" in spec:
            return ctypes.c_void_p(init)
        count = int(init) if init is not None else 1
        return (ctypes.c_char * count)()

    def cast(self, spec: Any, value: Any) -> Any:
        return ctypes.cast(value, ctypes.c_void_p)

    def typeof(self, value: Any) -> str:
        return "void *"

    def __getattr__(self, name: str) -> Any:
        return self._TYPES.get(name, ctypes.c_void_p)

    def __repr__(self) -> str:
        return "<requests_core compat ffi>"


ffi = _CompatFFI()

__all__ = ["Curl", "AsyncCurl", "ffi"]
