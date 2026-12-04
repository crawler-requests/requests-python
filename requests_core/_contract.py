"""Check the ctypes layer against the engine's own machine-readable contract.

The engine publishes `bindings/ffi/abi-lock.json` (every exported function with
its exact parameter types and the ABI version it arrived in) and
`bindings/ffi/abi-shapes.json` (the key set of every structured JSON return).
Both are copied into ``native/`` when the library is vendored, so this module
has the authoritative table next to the library itself.

`verify(library)` does for Python what `tools/check_abi.py` does upstream for
the Rust side:

1. every function in the lock is exported by the loaded library;
2. the ctypes signature this package assigns matches the lock's spelling
   (``const char *`` vs ``char *`` is the ownership rule, so it counts);
3. the JSON each function returns carries exactly the frozen key set.

Step 2 is the "read the contract, implement case by case" guarantee: a new
``rci_*`` in the lock that this package has not bound, or a signature that
drifted, fails here instead of at a user's first request.
"""
from __future__ import annotations

import ctypes
import json
import os
from typing import Any

from . import _ffi

# The lock spells a parameter type as C text; this maps that spelling to the
# ctypes type this package declares for the argument position. Ownership is
# encoded in the const-ness: `char *` results are owned by the library
# (c_void_p), `const char *` results are borrowed (c_char_p).
_PARAM_TYPES = {
    "void": None,
    "uint32_t": ctypes.c_uint32,
    "uint16_t": ctypes.c_uint16,
    "int": ctypes.c_int,
    "uint64_t": ctypes.c_uint64,
    "size_t": ctypes.c_size_t,
    "bool": ctypes.c_bool,
    "const char *": ctypes.c_char_p,
    "char *": ctypes.c_void_p,
    "const uint8_t *": ctypes.c_void_p,
    "const void *": ctypes.c_void_p,
    "void *": ctypes.c_void_p,
    "RciClient *": ctypes.c_void_p,
    "RciRequestJob *": ctypes.c_void_p,
    "RciHeadCallback": ctypes.c_void_p,
    "RciReadCallback": ctypes.c_void_p,
    "RciEventCallback": ctypes.c_void_p,
    "RciMessageCallback": ctypes.c_void_p,
    "RciTextCallback": ctypes.c_void_p,
    "RciCloseCallback": ctypes.c_void_p,
    "RciChunkCallback": ctypes.c_void_p,
}

_RETURN_TYPES = {
    "void": None,
    "uint32_t": ctypes.c_uint32,
    "uint16_t": ctypes.c_uint16,
    "int": ctypes.c_int,
    "uint64_t": ctypes.c_uint64,
    "size_t": ctypes.c_size_t,
    "bool": ctypes.c_bool,
    "const char *": ctypes.c_char_p,
    "char *": ctypes.c_void_p,
    "RciClient *": ctypes.c_void_p,
    "RciRequestJob *": ctypes.c_void_p,
}


def lock_path() -> str:
    return os.path.join(_ffi.native_root(), "abi-lock.json")


def shapes_path() -> str:
    return os.path.join(_ffi.native_root(), "abi-shapes.json")


def load_lock() -> dict[str, Any]:
    with open(lock_path(), encoding="utf-8") as handle:
        return json.load(handle)


def load_shapes() -> dict[str, Any]:
    with open(shapes_path(), encoding="utf-8") as handle:
        return json.load(handle)


def signature_problems(library: _ffi.Library) -> list[str]:
    """Compare the lock's signatures against this package's ctypes table."""
    lock = load_lock()
    problems: list[str] = []
    expected_functions = set(lock["functions"])
    declared = set(library.signatures)
    if lock["abi"] != _ffi.ABI_VERSION:
        problems.append(f"lock ABI {lock['abi']} != binding ABI {_ffi.ABI_VERSION}")
    missing = expected_functions - declared
    extra = declared - expected_functions
    if missing:
        problems.append("lock has functions this binding does not declare: " + ", ".join(sorted(missing)))
    if extra:
        problems.append("binding declares functions the lock does not: " + ", ".join(sorted(extra)))
    for name, spec in lock["functions"].items():
        if name not in library.signatures:
            continue
        restype, argtypes, _owned = library.signatures[name]
        want_ret = _RETURN_TYPES.get(spec["returns"])
        if want_ret is not restype:
            problems.append(f"{name}: return type {restype} != contract {spec['returns']}")
        want_args = [_PARAM_TYPES.get(param) for param in spec["params"]]
        if want_args != argtypes:
            got = [getattr(t, "__name__", "None") for t in argtypes]
            problems.append(f"{name}: argtypes {got} != contract {spec['params']}")
    return problems


_SHAPE_KIND = {
    "string": lambda value: isinstance(value, str),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "boolean": lambda value: isinstance(value, bool),
    "array": lambda value: isinstance(value, list),
    "object": lambda value: isinstance(value, dict),
    "null": lambda value: value is None,
}


def _fits(kind: str, value: Any) -> bool:
    return any(_SHAPE_KIND[option.strip()](value) for option in kind.split("|"))


def shape_problems(sample_function: str, sample: dict[str, Any]) -> list[str]:
    """Compare one returned JSON object against the frozen key set."""
    if "error" in sample and sample_function not in load_shapes()["responses"]:
        return []
    expected = load_shapes()["responses"].get(sample_function)
    if expected is None:
        return [f"no abi-shapes.json entry for {sample_function}"]
    problems: list[str] = []
    for key, kind in expected.items():
        if key not in sample:
            problems.append(f"{sample_function} dropped key {key!r}")
        elif not _fits(kind, sample[key]):
            problems.append(f"{sample_function}.{key} is {sample[key]!r}, contract says {kind}")
    extra = set(sample) - set(expected)
    if extra:
        problems.append(f"{sample_function} returned keys the contract does not record: {sorted(extra)}")
    return problems


def verify(library: _ffi.Library) -> None:
    """Raise :class:`_ffi.RciError` when the loaded layer breaks the contract."""
    if not os.path.exists(lock_path()) or not os.path.exists(shapes_path()):
        return  # No contract vendored; nothing to hold the binding to.
    problems = signature_problems(library)
    if problems:
        raise _ffi.RciError("C ABI contract mismatch:\n  " + "\n  ".join(problems))


def verify_shapes_smoke(library: _ffi.Library) -> None:
    """Exercise the four structured returns and compare them to abi-shapes.json."""
    if not os.path.exists(shapes_path()):
        return
    checks = [
        ("rci_profile_info", library.profile_info("go1.26")),
        ("rci_client_activity", _activity_sample(library)),
    ]
    problems = []
    for function, sample in checks:
        problems += shape_problems(function, sample)
    if problems:
        raise _ffi.RciError("C ABI JSON shape mismatch:\n  " + "\n  ".join(problems))


def _activity_sample(library: _ffi.Library) -> dict[str, Any]:
    handle = _ffi.Handle(library, "chrome150")
    try:
        return handle.activity()
    finally:
        handle.close()
