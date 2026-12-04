"""ctypes binding for the embedded rust-curl-impersonate C ABI (v4).

The native library ships under ``requests_core/native/<platform>/`` and the
ctypes signatures are read from ``rci.h`` next to it, never typed by hand.
This layer only wraps the ABI functions; the public, requests-shaped API
lives in :mod:`requests_core`.

ABI 5 adds ``rci_request_start``/``rci_request_poll``/``rci_request_job_free``
(a request on the library's own thread, so an asyncio event loop is never
blocked). ABI 3 adds ``rci_request_stream`` (a per-chunk callback instead of one JSON
document), ``rci_websocket_open``/``rci_websocket_send`` and
``rci_websocket_recv``/``rci_websocket_close``. ABI 3 keeps every ABI 2
signature, so a library built for either version loads.

Ownership rules the C ABI forces on ctypes:

- every ``char *`` the library returns is owned by it and must be released
  with ``rci_string_free``. Those results are declared ``c_void_p`` here,
  never ``c_char_p``: ctypes copies a ``c_char_p`` result and drops the
  original pointer, so freeing it would release an address the library never
  handed out;
- ``rci_last_error`` returns a ``const char *`` the caller must *not*
  release, so it stays ``c_char_p``;
- the client handle is an opaque ``RciClient *`` and is not thread-safe.
"""
from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import sys
import warnings
from typing import Any, Callable, Iterator, Sequence

ABI_VERSION = 5

# One response buffer chunk handed to the streaming callback. 64 KiB matches
# the engine's own read size, so a large body makes one ctypes call per 64 KiB
# rather than one per network read.
STREAM_CHUNK = 64 * 1024

_PLATFORM_TRIPLES = {
    ("Linux", "x86_64"): "x86_64-unknown-linux-gnu",
    ("Linux", "aarch64"): "aarch64-unknown-linux-gnu",
    ("Darwin", "x86_64"): "x86_64-apple-darwin",
    ("Darwin", "arm64"): "aarch64-apple-darwin",
    ("Windows", "AMD64"): "x86_64-pc-windows-msvc",
    ("Windows", "ARM64"): "aarch64-pc-windows-msvc",
}


from ._exceptions import RciError as _RciError


RciError = _RciError


def manifest_path() -> str:
    return os.path.join(native_root(), "MANIFEST.json")


def _manifest_abi_version() -> int | None:
    """The ABI version recorded in the vendored manifest, or None."""
    try:
        with open(manifest_path(), encoding="utf-8") as handle:
            return int(json.load(handle)["abi_version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def recorded_or_default(recorded: int | None, default: int) -> int:
    return recorded if recorded is not None else default


def _library_name() -> str:
    """The shared-object file name for this OS's own dynamic loader.

    Linux loads ELF ``.so`` through glibc's ``dlopen``, macOS loads ``.dylib``
    through ``dyld``, Windows loads ``.dll`` through ``LoadLibrary``. The
    vendored archive ships one of each; only the matching one is used.
    """
    if sys.platform == "darwin":
        return "librust_curl_impersonate_ffi.dylib"
    if os.name == "nt":
        return "rust_curl_impersonate_ffi.dll"
    return "librust_curl_impersonate_ffi.so"


def load_shared_library(path: str) -> ctypes.CDLL:
    """Open a shared object into this process (never spawn a binary).

    ``ctypes.CDLL`` is the standard bind to the interpreter's own dynamic
    linker: it calls CPython's ``_ctypes`` extension, which calls the platform
    loader (``dlopen`` on Linux, ``dyld`` on macOS, ``LoadLibrary`` on
    Windows). On Windows the library's directory is registered first so the
    DLL's neighbours resolve the same way the OS expects.
    """
    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        os.add_dll_directory(os.path.dirname(os.path.abspath(path)))
    return ctypes.CDLL(path)


def platform_triple() -> str | None:
    """The vendored directory name for this interpreter, or None."""
    triple = _PLATFORM_TRIPLES.get((platform.system(), platform.machine()))
    if triple:
        return triple
    # A musl interpreter on x86_64 still loads the gnu build; accept it as a
    # fallback only when the exact one is absent (handled in candidate_dirs).
    return None


def native_root() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "native")


def candidate_dirs() -> list[str]:
    """Search order: explicit override, then this host's vendored library."""
    directories: list[str] = []
    for variable in ("REQUESTS_CORE_NATIVE", "RCI_LIB"):
        override = os.environ.get(variable)
        if override:
            directories.append(os.path.dirname(os.path.abspath(override)) if os.path.isfile(override) else override)
    root = native_root()
    triple = platform_triple()
    libc = platform.libc_ver()[0] if platform.system() == "Linux" else ""
    if triple:
        exact = os.path.join(root, triple)
        # A musl interpreter needs the musl build; a glibc build on a musl host
        # is the one direction that still loads.
        fallback = os.path.join(root, triple.replace("gnu", "musl")) if "linux-gnu" in triple else None
        if libc == "musl" and fallback:
            directories.extend([fallback, exact])
        else:
            directories.append(exact)
            if fallback:
                directories.append(fallback)
    return directories


def find_library(path: str | None = None) -> tuple[str, str | None]:
    """Return (library path, rci.h path or None).

    `path` wins, then $REQUESTS_CORE_NATIVE / $RCI_LIB, then the vendored
    directory for this interpreter.
    """
    name = _library_name()
    explicit = path
    if explicit:
        if os.path.isdir(explicit):
            explicit = os.path.join(explicit, name)
        if not os.path.exists(explicit):
            raise RciError(f"no shared library at {explicit}")
        return explicit, _header_next_to(explicit)
    for directory in candidate_dirs():
        candidate = os.path.join(directory, name)
        if os.path.exists(candidate):
            return candidate, _header_next_to(candidate)
    raise RciError(
        f"{name} not found; set REQUESTS_CORE_NATIVE or pass path=. "
        f"Tried: {', '.join(candidate_dirs()) or '(no vendored platform for this interpreter)'}"
    )


def _header_next_to(library: str) -> str | None:
    root = os.path.dirname(os.path.abspath(library))
    for candidate in (os.path.join(root, "rci.h"),
                      os.path.join(root, "include", "rci.h"),
                      os.path.join(root, "..", "include", "rci.h"),
                      os.path.join(root, "..", "rci.h")):
        if os.path.exists(candidate):
            return os.path.normpath(candidate)
    return None


# ---------------------------------------------------------------------------
# Signature parsing: read rci.h so the declarations cannot drift.
# ---------------------------------------------------------------------------

_CTYPES = {
    "void": None,
    "uint32_t": ctypes.c_uint32,
    "uint16_t": ctypes.c_uint16,
    "int": ctypes.c_int,
    "uint64_t": ctypes.c_uint64,
    "size_t": ctypes.c_size_t,
    "bool": ctypes.c_bool,
}

# A C function pointer. ABI 3's streaming call takes one; ctypes passes a C
# callback when the argument type is nullary.
_FUNCTION_POINTER = ctypes.c_void_p

# The chunk callback returns an int: 0 keeps reading, 1 aborts. Returning
# `None` here would leave the Rust side reading a garbage return value off the
# stack. The head callback returns void.
_STREAM_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t)
_HEAD_CALLBACK = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint16, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p)

_PROTOTYPE = re.compile(
    r"^\s*"
    r"(?P<ret>(?:const\s+)?\w+(?:\s+\w+)*\s*\*?)"
    r"(?:\s+|\s*)"
    r"(?P<name>rci_[a-z0-9_]+)"
    r"\s*\((?P<params>[^;{}]*)\)\s*;",
    re.MULTILINE,
)
_PARAM_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\s*$")


def _split_params(params: str) -> list[str]:
    params = params.strip()
    if not params or params == "void":
        return []
    return [part.strip() for part in params.split(",")]


def _parameter_spelling(part: str) -> str:
    spelling = " ".join(part.split())
    match = _PARAM_NAME.search(spelling)
    if match is None:
        raise ValueError(f"cannot read parameter {part!r}")
    return spelling[: match.start()].strip()


def _argument_type(spelling: str) -> Any:
    spelling = " ".join(spelling.split())
    if spelling in _CTYPES:
        return _CTYPES[spelling]
    # Every callback typedef the header declares: a C function pointer, which
    # ctypes passes as an opaque handle (the Python callable is wrapped by the
    # caller).
    if spelling.startswith("Rci") and spelling.endswith("Callback"):
        return _FUNCTION_POINTER
    if spelling.startswith("const ") and spelling.endswith(" *"):
        if spelling[len("const "): -2].strip() == "char":
            return ctypes.c_char_p
        return ctypes.c_void_p
    if spelling.endswith(" *"):
        return ctypes.c_void_p
    raise ValueError(f"unsupported C parameter type {spelling!r}")


def _result_type(spelling: str) -> Any:
    spelling = " ".join(spelling.split())
    if spelling in _CTYPES:
        return _CTYPES[spelling]
    if spelling.startswith("const ") and spelling.endswith(" *"):
        return ctypes.c_char_p
    if spelling.endswith(" *"):
        return ctypes.c_void_p
    raise ValueError(f"unsupported C return type {spelling!r}")


def parse_header(text: str) -> dict[str, tuple[Any, list[Any], bool]]:
    """Return {name: (restype, argtypes, returns_owned_string)} from rci.h."""
    functions: dict[str, tuple[Any, list[Any], bool]] = {}
    for match in _PROTOTYPE.finditer(text):
        name = match.group("name")
        ret = " ".join(match.group("ret").split())
        argtypes = [_argument_type(_parameter_spelling(part)) for part in _split_params(match.group("params"))]
        owned = ret == "char *" or ret.startswith("char ")
        functions[name] = (_result_type(ret), argtypes, owned)
    return functions


_BUILTIN_SIGNATURES = {
    "rci_version": (ctypes.c_uint32, [], False),
    "rci_targets": (ctypes.c_void_p, [], True),
    "rci_profiles": (ctypes.c_void_p, [], True),
    "rci_profile_info": (ctypes.c_void_p, [ctypes.c_char_p], True),
    "rci_client_new": (ctypes.c_void_p, [ctypes.c_char_p], False),
    "rci_client_new_with_options": (ctypes.c_void_p, [ctypes.c_char_p, ctypes.c_char_p], False),
    "rci_client_free": (None, [ctypes.c_void_p], False),
    "rci_client_profile": (ctypes.c_void_p, [ctypes.c_void_p], True),
    "rci_request": (ctypes.c_void_p,
                    [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t], True),
    "rci_request_with": (ctypes.c_void_p,
                         [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], True),
    "rci_get": (ctypes.c_void_p, [ctypes.c_char_p, ctypes.c_char_p], True),
    "rci_http3_get": (ctypes.c_void_p,
                      [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], True),
    "rci_client_last_headers": (ctypes.c_void_p, [ctypes.c_void_p], True),
    "rci_client_activity": (ctypes.c_void_p, [ctypes.c_void_p], True),
    "rci_load_fingerprints": (ctypes.c_void_p, [ctypes.c_char_p], True),
    "rci_last_error": (ctypes.c_char_p, [], False),
    "rci_string_free": (None, [ctypes.c_void_p], False),
    # ABI 4: per-request options and the cookie jar.
    "rci_request_with_options": (ctypes.c_void_p,
                                 [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], True),
    "rci_client_cookies": (ctypes.c_void_p, [ctypes.c_void_p], True),
    "rci_client_options": (ctypes.c_void_p, [ctypes.c_void_p], True),
    "rci_client_terminate": (ctypes.c_void_p, [ctypes.c_void_p], True),
    "rci_client_reset_terminate": (ctypes.c_void_p, [ctypes.c_void_p], True),
    # ABI 5: a request that runs off the calling thread.
    "rci_request_start": (ctypes.c_void_p,
                          [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], False),
    "rci_request_upload": (ctypes.c_void_p,
                           [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                            ctypes.c_void_p, ctypes.c_void_p], True),
    "rci_request_poll": (ctypes.c_void_p, [ctypes.c_void_p], True),
    "rci_request_job_free": (None, [ctypes.c_void_p], False),
    # ABI 3: streaming and WebSocket.
    "rci_request_stream": (ctypes.c_void_p,
                           [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                            ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p], True),
    "rci_websocket_open": (ctypes.c_void_p,
                           [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p], True),
    "rci_websocket_send": (ctypes.c_void_p,
                           [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int], True),
    # ABI 5 (data plane): cookie writes and the WebSocket event loop.
    "rci_client_set_cookie": (ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_char_p], True),
    "rci_client_delete_cookies": (ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_char_p], True),
    "rci_websocket_send_kind": (ctypes.c_void_p,
                                [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                 ctypes.c_char_p], True),
    "rci_websocket_close_with": (ctypes.c_void_p,
                                 [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_char_p], True),
    "rci_websocket_open_with_options": (ctypes.c_void_p,
                                        [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p,
                                         ctypes.c_char_p], True),
    "rci_websocket_open_with_callbacks": (ctypes.c_void_p,
                                          [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p,
                                           ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p], True),
    "rci_websocket_run": (ctypes.c_void_p, [ctypes.c_void_p], True),
    "rci_http3_stream": (ctypes.c_void_p,
                         [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                          ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p], True),
    "rci_websocket_recv": (ctypes.c_void_p, [ctypes.c_void_p], True),
    "rci_websocket_close": (ctypes.c_void_p, [ctypes.c_void_p], True),
}


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------

class Library:
    """The loaded shared library, with all 20 signatures applied."""

    def __init__(self, path: str | None = None, loader: Any = None) -> None:
        library_path, header = find_library(path)
        self.path = library_path
        self.header = header
        self.dll = (loader or load_shared_library)(library_path)
        if header:
            with open(header, encoding="utf-8") as handle:
                self.signatures = parse_header(handle.read())
        else:
            self.signatures = dict(_BUILTIN_SIGNATURES)
        self._bind()
        self.check_abi()
        self.check_contract()

    def check_contract(self) -> None:
        """Hold the ctypes layer to the engine's own abi-lock.json.

        Imported lazily so ``_contract`` can itself import ``_ffi`` without a
        cycle. A load with no vendored contract is a no-op.
        """
        from . import _contract

        _contract.verify(self)

    def _bind(self) -> None:
        missing = []
        for name, (restype, argtypes, _owned) in self.signatures.items():
            try:
                function = getattr(self.dll, name)
            except AttributeError:
                missing.append(name)
                continue
            function.restype = restype
            function.argtypes = argtypes
        if missing:
            raise RciError(f"library at {self.path} does not export: {', '.join(sorted(missing))}")

    def check_abi(self) -> None:
        """Refuse a library older than this binding, and warn on a newer one.

        The upstream contract (docs/embedding.md §9) is that ABI 3 keeps ABI 2's
        signatures and only adds functions, so a newer library is accepted. The
        manifest records the ABI of the release that was vendored; a library
        below it means the vendored files and MANIFEST.json disagree.
        """
        version = int(self.dll.rci_version())
        if version < ABI_VERSION:
            raise RciError(f"library at {self.path} has ABI {version}, this binding needs {ABI_VERSION} or newer")
        recorded = _manifest_abi_version()
        if recorded is not None and version < recorded:
            raise RciError(
                f"library at {self.path} reports ABI {version}, but the vendored "
                f"manifest is ABI {recorded}; rerun scripts/embed_native.py"
            )
        if version > recorded_or_default(recorded, ABI_VERSION):
            warnings.warn(
                f"library at {self.path} has ABI {version}, newer than the binding's "
                f"{ABI_VERSION}; the extra functions are unused, the existing ones "
                "keep their signatures",
                stacklevel=2,
            )

    # -- string ownership ---------------------------------------------------
    def _take(self, pointer: Any) -> Any:
        if not pointer:
            raise RciError("library returned a null string")
        try:
            return json.loads(ctypes.string_at(pointer).decode("utf-8"))
        finally:
            self.dll.rci_string_free(pointer)

    def _take_text(self, pointer: Any) -> str:
        if not pointer:
            raise RciError("library returned a null string")
        try:
            return ctypes.string_at(pointer).decode("utf-8")
        finally:
            self.dll.rci_string_free(pointer)

    def last_error(self) -> str:
        text = self.dll.rci_last_error()
        return text.decode("utf-8") if text else "unknown error"

    # -- library-wide queries ----------------------------------------------
    @property
    def version(self) -> int:
        return int(self.dll.rci_version())

    def targets(self) -> list[str]:
        """The 48 curl-impersonate preset names."""
        return self._take(self.dll.rci_targets())

    def profiles(self) -> list[str]:
        """Every selectable name: presets plus fingerprint-library records."""
        return self._take(self.dll.rci_profiles())

    def profile_info(self, name: str) -> dict[str, Any]:
        reply = self._take(self.dll.rci_profile_info(name.encode()))
        if "error" in reply:
            raise RciError(reply["error"])
        return reply

    def get(self, profile: str, url: str, *, follow_redirects: bool = True) -> dict[str, Any]:
        # Redirects are followed by installing the engine's `follow_safe`
        # policy (false = follow without the private-address filter). Without
        # any follow_* key the engine never follows, and the ABI's own
        # `follow_redirects` key does not install one; that is why the policy
        # is driven from here.
        options = {"follow_safe": False} if follow_redirects else None
        handle = Handle(self, profile, options)
        try:
            return handle.request("GET", url)
        finally:
            handle.close()

    def http3_get(self, profile: str, addr: str, host: str, path: str) -> dict[str, Any]:
        return self._take(self.dll.rci_http3_get(profile.encode(), addr.encode(), host.encode(), path.encode()))

    def stream(self, handle: "Handle", method: str, url: str, headers: Sequence[Sequence[str]] | None,
               body: bytes | None, on_head: Callable[[int, str, str, list[list[str]]], None],
               on_chunk: Callable[[bytes], bool] | Callable[[bytes], None]) -> None:
        """Write ABI 3's incremental response into two Python callables.

        ``on_head`` runs once with status, version, final URL and headers;
        ``on_chunk`` runs per 64 KiB of body. Both run inside the blocking
        ``rci_request_stream`` call, on this thread. ``on_chunk`` returning
        True asks the engine to abort the transfer (it reports ``aborted``).
        """
        headers_json = json.dumps(list(headers)) if headers else None

        def _head(_userdata: int, status: int, version: bytes | None, url: bytes | None, head_headers: bytes | None) -> None:
            on_head(int(status), (version or b"").decode("utf-8", "replace"),
                    (url or b"").decode("utf-8", "replace"),
                    json.loads((head_headers or b"[]").decode("utf-8")))

        def _chunk(_userdata: int, pointer: int, length: int) -> int:
            if not length:
                return 0
            # A Python exception cannot unwind out of a ctypes callback: it
            # would be printed and ignored, leaving the transfer running. The
            # callback therefore reports "stop" as a return code.
            if on_chunk(ctypes.string_at(pointer, length)):
                return 1
            return 0

        head_callback = _HEAD_CALLBACK(_head)
        chunk_callback = _STREAM_CALLBACK(_chunk)
        self._check_stream_error(self.dll.rci_request_stream(
            handle._handle, method.encode(), url.encode(),
            headers_json.encode() if headers_json is not None else None,
            # `body` is `const char *` in rci.h: bytes with an implicit NUL
            # is what c_char_p takes; a body with an embedded NUL is not
            # representable on this call, so it is refused rather than cut.
            (body if body else None),
            ctypes.cast(head_callback, ctypes.c_void_p),
            ctypes.cast(chunk_callback, ctypes.c_void_p),
            None,
        ))

    def _check_stream_error(self, pointer: Any) -> None:
        if not pointer:
            raise RciError(self.last_error())
        try:
            reply = json.loads(ctypes.string_at(pointer).decode("utf-8"))
        finally:
            self.dll.rci_string_free(pointer)
        if "error" in reply:
            raise RciError(reply["error"])

    def load_fingerprints(self, document: Any) -> None:
        text = json.dumps(document) if isinstance(document, (dict, list)) else str(document)
        reply = self._take(self.dll.rci_load_fingerprints(text.encode()))
        if "error" in reply:
            raise RciError(reply["error"])


# ---------------------------------------------------------------------------
# Client handle
# ---------------------------------------------------------------------------

class Handle:
    """One ``RciClient *``. Not thread-safe: use one handle per thread."""

    def __init__(self, library: Library, profile: str, options: dict[str, Any] | None = None) -> None:
        self._lib = library
        payload = json.dumps(options) if options else None
        pointer = library.dll.rci_client_new_with_options(profile.encode(), payload.encode() if payload else None)
        if not pointer:
            raise RciError(library.last_error())
        self._handle: int | None = pointer
        self.profile = profile

    def request(self, method: str, url: str, body: bytes | None = None) -> dict[str, Any]:
        self._check()
        buffer = ctypes.create_string_buffer(body, len(body)) if body else None
        pointer = self._lib.dll.rci_request(
            self._handle, method.encode(), url.encode(),
            ctypes.cast(buffer, ctypes.c_void_p) if buffer else None,
            len(body) if body else 0,
        )
        return self._lib._take(pointer)

    def request_with(self, method: str, url: str, headers: Sequence[Sequence[str]] | None,
                     body: str | None = None) -> dict[str, Any]:
        self._check()
        headers_json = json.dumps(list(headers)) if headers else None
        pointer = self._lib.dll.rci_request_with(
            self._handle, method.encode(), url.encode(),
            headers_json.encode() if headers_json is not None else None,
            body.encode() if body is not None else None,
        )
        return self._lib._take(pointer)

    def request_with_options(self, method: str, url: str, options: dict[str, Any] | None = None) -> dict[str, Any]:
        """One request with per-request options (ABI 4).

        ``options`` uses the engine's keys: ``headers``/``body``/``body_hex``/
        ``params``/``json``/``form``/``auth``/``timeout_ms``/
        ``allow_redirects``/``accept_encoding``/``http3``.
        """
        # `_check` and the `.encode()` calls are on the hot path of every
        # request: read the handle once, and skip the check when it is set
        # (a closed handle is the exception, not the rule).
        handle = self._handle
        if not handle:
            self._check()
        payload = json.dumps(options).encode() if options is not None else None
        reply = self._lib._take(self._lib.dll.rci_request_with_options(
            handle, method.encode(), url.encode(), payload))
        return reply

    # -- ABI 5: a request off the calling thread ---------------------------
    def start_request(self, method: str, url: str, options: dict[str, Any] | None = None) -> "RequestJob":
        """Start a request on the library's own thread and return a pollable job.

        The event loop of a Python ``asyncio`` caller can poll
        :meth:`RequestJob.poll` without blocking, which is what the synchronous
        calls cannot offer.
        """
        self._check()
        payload = json.dumps(options) if options is not None else None
        pointer = self._lib.dll.rci_request_start(
            self._handle, method.encode(), url.encode(),
            payload.encode() if payload is not None else None)
        if not pointer:
            raise RciError(self._lib.last_error())
        return RequestJob(self._lib, pointer)

    def terminate(self) -> None:
        """Stop a request that is in flight on another thread (ABI 4).

        The blocked call on this handle returns with ``{"error":"terminated"}``;
        later calls keep returning it until :meth:`reset_terminate`.
        """
        self._check()
        self._lib._take(self._lib.dll.rci_client_terminate(self._handle))

    def reset_terminate(self) -> None:
        """Clear :meth:`terminate`, so the handle can send requests again."""
        self._check()
        self._lib._take(self._lib.dll.rci_client_reset_terminate(self._handle))

    def options(self) -> dict[str, Any]:
        """The settings this handle was built with (ABI 4's ``rci_client_options``)."""
        self._check()
        reply = self._lib._take(self._lib.dll.rci_client_options(self._handle))
        return reply.get("options", {})

    def cookies(self) -> list[dict[str, Any]]:
        """The cookie jar of this handle (ABI 4's ``rci_client_cookies``)."""
        self._check()
        reply = self._lib._take(self._lib.dll.rci_client_cookies(self._handle))
        return reply.get("cookies", [])

    def set_cookie(self, cookie: dict[str, Any]) -> None:
        """Add or replace one cookie in the engine jar (ABI 5)."""
        self._check()
        payload = json.dumps(cookie)
        reply = self._lib._take(self._lib.dll.rci_client_set_cookie(
            self._handle, payload.encode()))
        if "error" in reply:
            raise RciError(reply["error"])

    def delete_cookies(self, selector: dict[str, Any]) -> int:
        """Remove cookies from the engine jar (ABI 5); returns the count."""
        self._check()
        payload = json.dumps(selector)
        reply = self._lib._take(self._lib.dll.rci_client_delete_cookies(
            self._handle, payload.encode()))
        if "error" in reply:
            raise RciError(reply["error"])
        return int(reply.get("removed", 0))

    def last_headers(self) -> list[list[str]]:
        self._check()
        return self._lib._take(self._lib.dll.rci_client_last_headers(self._handle))

    def activity(self) -> dict[str, list[str]]:
        self._check()
        return self._lib._take(self._lib.dll.rci_client_activity(self._handle))

    def wire_profile(self) -> str:
        self._check()
        return self._lib._take_text(self._lib.dll.rci_client_profile(self._handle))

    # -- ABI 3: WebSocket ---------------------------------------------------
    def websocket_open(self, url: str, headers: Sequence[Sequence[str]] | None = None) -> None:
        self._check()
        headers_json = json.dumps(list(headers)) if headers else None
        reply = self._lib._take(self._lib.dll.rci_websocket_open(
            self._handle, url.encode(), headers_json.encode() if headers_json is not None else None))
        if "error" in reply:
            raise RciError(reply["error"])

    def websocket_send(self, payload: bytes, binary: bool = True) -> None:
        self._check()
        # `length` bytes, not a NUL-terminated string: the engine reads exactly
        # `length` bytes, so an embedded NUL travels unchanged.
        buffer = ctypes.create_string_buffer(payload, len(payload)) if payload else None
        reply = self._lib._take(self._lib.dll.rci_websocket_send(
            self._handle, ctypes.cast(buffer, ctypes.c_void_p) if buffer else None, len(payload), binary))
        if "error" in reply:
            raise RciError(reply["error"])

    def websocket_send_kind(self, payload: bytes, kind: str = "text") -> None:
        """Send a frame of any kind: text, binary, ping or pong (ABI 5)."""
        self._check()
        buffer = ctypes.create_string_buffer(payload, len(payload)) if payload else None
        kind_json = json.dumps({"kind": kind})
        reply = self._lib._take(self._lib.dll.rci_websocket_send_kind(
            self._handle, ctypes.cast(buffer, ctypes.c_void_p) if buffer else None,
            len(payload), kind_json.encode()))
        if "error" in reply:
            raise RciError(reply["error"])

    def websocket_close_with(self, code: int = 1000, reason: str = "") -> None:
        """Close with an RFC 6455 code and reason (ABI 5); code 0 means 1000."""
        if not self._handle:
            return
        reply = self._lib._take(self._lib.dll.rci_websocket_close_with(
            self._handle, int(code or 1000), reason.encode() if reason else None))
        if "error" in reply:
            raise RciError(reply["error"])

    def websocket_recv(self) -> dict[str, Any]:
        self._check()
        reply = self._lib._take(self._lib.dll.rci_websocket_recv(self._handle))
        if "error" in reply:
            raise RciError(reply["error"])
        return reply

    def websocket_close(self) -> None:
        if not self._handle:
            return
        self._lib.dll.rci_websocket_close(self._handle)

    def _check(self) -> None:
        if not self._handle:
            from ._exceptions import SessionClosed

            raise SessionClosed("the session is closed; create a new Session()")

    def close(self) -> None:
        if self._handle:
            self._lib.dll.rci_client_free(self._handle)
            self._handle = None

    def __enter__(self) -> "Handle":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


class RequestJob:
    """One request running on the library's thread (ABI 5).

    :meth:`poll` returns None while it runs and the response JSON once it
    finished; :meth:`free` releases the job (a still-running request finishes
    in the background and its result is dropped).
    """

    def __init__(self, library: "Library", pointer: int) -> None:
        self._lib = library
        self._pointer: int | None = pointer

    def poll(self) -> dict[str, Any] | None:
        """The finished response, or None while the request still runs."""
        if self._pointer is None:
            raise RciError("the request job is freed")
        reply = self._lib.dll.rci_request_poll(self._pointer)
        if not reply:
            return None
        return self._lib._take(reply)

    def free(self) -> None:
        if self._pointer is not None:
            self._lib.dll.rci_request_job_free(self._pointer)
            self._pointer = None

    def __enter__(self) -> "RequestJob":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.free()


# ---------------------------------------------------------------------------
# Process-wide default library
# ---------------------------------------------------------------------------

_DEFAULT: Library | None = None


def default_library(path: str | None = None) -> Library:
    """The process-wide Library, loaded on first use (or from `path`)."""
    global _DEFAULT
    if path is not None:
        return Library(path)
    if _DEFAULT is None:
        _DEFAULT = Library()
    return _DEFAULT


def version() -> int:
    return default_library().version
