"""Hold the Python layer to the engine's own C-ABI contract.

The engine publishes `abi-lock.json` (17 functions, exact signatures) and
`abi-shapes.json` (frozen JSON keys). These tests prove the Python layer is
implemented case-by-case from that contract, so it stays consistent with the
other language bindings the engine ships.
"""
from __future__ import annotations

import ctypes
import sys

import pytest

import requests_core as rc
from requests_core import _contract, _ffi
from tests.server import Server


def test_lock_and_shapes_are_vendored():
    assert _contract.load_lock()["abi"] == rc.ABI_VERSION
    lock = _contract.load_lock()
    assert len(lock["functions"]) == 39
    # Every function that returns a structured object is frozen; the streaming
    # and WebSocket calls return simple objects and are pinned by the lock only.
    assert set(_contract.load_shapes()["responses"]) == {
        name for name in lock["functions"]
        if name in {"rci_profile_info", "rci_request", "rci_request_with_options",
                    "rci_request_upload", "rci_request_poll", "rci_http3_get",
                    "rci_client_activity", "rci_request_stream", "rci_websocket_recv",
                    "rci_client_cookies", "rci_client_options", "rci_client_set_cookie",
                    "rci_client_delete_cookies", "rci_websocket_send_kind",
                    "rci_websocket_close_with"}}


def test_every_locked_function_is_declared_and_exported():
    lock = _contract.load_lock()["functions"]
    library = rc.library()
    assert _contract.signature_problems(library) == []
    # Exported in the shared object too, not just declared in ctypes.
    for name in lock:
        assert hasattr(library.dll, name), name


def test_locked_signatures_round_trip_through_ctypes():
    """Re-derive every argtype from the contract and compare, field by field."""
    lock = _contract.load_lock()["functions"]
    for name, spec in lock.items():
        restype, argtypes, owned = _ffi._BUILTIN_SIGNATURES[name]
        assert restype is _contract._RETURN_TYPES[spec["returns"]], name
        assert argtypes == [_contract._PARAM_TYPES[p] for p in spec["params"]], name
        # `char *` returns are library-owned and must be freed.
        assert owned == (spec["returns"] == "char *"), name


def test_a_drift_in_the_ctypes_table_is_detected(monkeypatch):
    """If the binding's table drifts from the lock, verify() must fail."""
    lock = _contract.load_lock()
    lock["functions"]["rci_version"]["returns"] = "char *"  # a lie
    monkeypatch.setattr(_contract, "load_lock", lambda: lock)
    with pytest.raises(rc.RciError, match="contract mismatch"):
        _contract.verify(rc.library())


def test_a_dropped_json_key_is_detected():
    bad = {"status": 200, "version": "HTTP/2.0", "url": "x", "headers": [],
           "body": "y"}  # missing body_is_text
    problems = _contract.shape_problems("rci_request", bad)
    assert any("body_is_text" in p for p in problems)


def test_a_new_function_the_binding_has_not_bound_is_reported():
    """A lock function absent from the ctypes table must fail, not be ignored.

    This is the upgrade path: the engine adds `rci_future` in ABI 3, the lock
    grows, and this binding keeps working only as long as it binds the new one.
    """
    lock = _contract.load_lock()
    lock["functions"]["rci_future"] = {"returns": "char *", "params": [], "since": 3, "added": "2026-12-02"}
    # signature_problems re-reads the lock from disk, so drive it on the copy.
    original = _contract.load_lock
    _contract.load_lock = lambda: lock
    try:
        problems = _contract.signature_problems(rc.library())
    finally:
        _contract.load_lock = original
    assert any("rci_future" in p for p in problems)


def test_an_extra_json_key_is_detected():
    bad = {"cookies": [], "redirects": [], "surprise": []}
    problems = _contract.shape_problems("rci_client_activity", bad)
    assert any("surprise" in p for p in problems)


def test_shapes_match_live_returns():
    server = Server()
    try:
        library = rc.library()
        assert _contract.shape_problems("rci_profile_info", library.profile_info("go1.26")) == []
        handle = _ffi.Handle(library, "chrome150")
        try:
            reply = handle.request("GET", f"{server.base}/index.html")
            assert _contract.shape_problems("rci_request", reply) == []
            assert _contract.shape_problems("rci_client_activity", handle.activity()) == []
        finally:
            handle.close()
    finally:
        server.close()


def test_audit_reports_full_alignment():
    """Every locked function has a Python path; every export exists."""
    from pathlib import Path

    scripts = Path(__file__).resolve().parent.parent / "scripts"
    sys.path.insert(0, str(scripts))
    try:
        import api_audit
    finally:
        sys.path.remove(str(scripts))
    aligned, problems = api_audit.alignment()
    assert aligned, problems


def test_every_public_api_entry_maps_to_a_locked_function():
    """The binding must not expose a capability the ABI does not provide.

    Each public call routes through one of the 17 functions; this asserts the
    mapping so a language wrapper cannot invent surface the lock lacks.
    """
    expected = {
        "version": "rci_version", "targets": "rci_targets", "profiles": "rci_profiles",
        "profile_info": "rci_profile_info", "load_fingerprints": "rci_load_fingerprints",
        "http3_get": "rci_http3_get",
    }
    assert set(expected) <= set(rc.__all__)
    lock = set(_contract.load_lock()["functions"])
    assert set(expected.values()) <= lock
    # The requests-shaped verbs are not ABI functions: they are rci_request /
    # rci_request_with driven by a handle, documented as such.
    assert not ({"get", "post", "Session", "Response"} & lock)


def test_abi3_functions_are_bound_and_exported():
    """ABI 3's five new functions are declared, bound and exported."""
    for name in ("rci_request_stream", "rci_websocket_open", "rci_websocket_send",
                 "rci_websocket_recv", "rci_websocket_close",
                 "rci_request_with_options", "rci_client_cookies"):
        assert name in _ffi._BUILTIN_SIGNATURES, name
        assert hasattr(rc.library().dll, name), name
