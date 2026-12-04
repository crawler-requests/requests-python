#!/usr/bin/env python3
"""Count and align the C ABI against the Python public surface.

    python3 scripts/api_audit.py            # table + alignment verdict
    python3 scripts/api_audit.py --json     # machine-readable

The native count is read from the vendored ``abi-lock.json`` (the engine's own
contract). The Python count is ``requests_core.__all__`` plus the methods of
``Session`` and ``Response``. The alignment verdict is what
``tests/test_contract.py`` enforces: every public entry point routes through a
locked native function, and no ABI function is left unbound.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests_core as rc  # noqa: E402
from requests_core import _contract, _ffi  # noqa: E402

# Public Python entry points that route to each native function. The verbs and
# Session are not native functions: they drive rci_request / rci_request_with.
# ABI functions used internally, not as a public verb of their own:
# - rci_client_new: every handle here goes through new_with_options (for
#   redirect policy and options); new() is exercised in tests only.
# - rci_get: Library.get (one-shot), superseded by Session for the public verbs.
# - rci_last_error / rci_string_free: handle-construction errors and the
#   ownership release for every `char *` this layer reads.
INTERNAL = {
    "rci_client_new": "Library.get / tests (new_with_options is the public path)",
    # curl_cffi 0.15 has no streaming-upload argument (`data=` stops at
    # BytesIO, which is read whole), so there is no Python call for this yet.
    "rci_request_upload": "no curl_cffi surface; a file object is read whole, like data=BytesIO",
    # ABI 5 data plane: callbacks the engine can drive.
    "rci_websocket_open_with_callbacks": "the engine-side event loop; Python's run_forever drives the sync socket",
    "rci_websocket_run": "run_forever is a Python loop; a callback exception cannot cross into Rust",
    "rci_websocket_open_with_options": "handshake headers already travel through rci_websocket_open",
    "rci_http3_stream": "a streaming GET over QUIC; http3_get already answers one exchange",
    "rci_get": "Library.get (one-shot helper)",
    "rci_last_error": "Handle construction error path",
    "rci_string_free": "every `char *` read; ownership release",
}

ROUTES = {
    "version": ["rci_version"],
    "targets": ["rci_targets"],
    "profiles": ["rci_profiles"],
    "profile_info": ["rci_profile_info"],
    "load_fingerprints": ["rci_load_fingerprints"],
    "http3_get": ["rci_http3_get"],
    "library": ["(loader, no native call)"],
    "request/get/post/put/patch/delete/head/options": ["rci_client_new_with_options", "rci_request", "rci_request_with", "rci_client_free"],
    "Session": ["rci_client_new_with_options", "rci_request", "rci_request_with",
                 "rci_client_last_headers", "rci_client_activity", "rci_client_profile", "rci_client_free",
                 "rci_request_stream", "rci_websocket_open", "rci_websocket_send",
                 "rci_websocket_recv", "rci_websocket_close",
                 "rci_request_with_options", "rci_client_cookies", "rci_client_options",
                 "rci_client_terminate", "rci_client_reset_terminate",
                 "rci_request_start", "rci_request_poll", "rci_request_job_free",
                 "rci_client_set_cookie", "rci_client_delete_cookies",
                 "rci_websocket_send_kind", "rci_websocket_close_with"],
    "Response": ["(pure Python, decodes a response JSON)"],
}


def native_functions() -> list[str]:
    return sorted(_contract.load_lock()["functions"])


def session_methods() -> list[str]:
    return sorted(m for m in dir(rc.Session) if not m.startswith("_"))


def response_surface() -> list[str]:
    from requests_core._response import Response
    return sorted(m for m in dir(Response) if not m.startswith("_"))


def alignment() -> tuple[bool, list[str]]:
    problems = _contract.signature_problems(rc.library())
    native = set(native_functions())
    used_by_route = set().union(*ROUTES.values()) & native
    unmapped = native - used_by_route - set(INTERNAL)
    if unmapped:
        problems.append("native functions with no Python path: " + ", ".join(sorted(unmapped)))
    # Every name in __all__ must actually exist (a stale export is a bug).
    missing_exports = [name for name in rc.__all__ if not hasattr(rc, name)]
    if missing_exports:
        problems.append("__all__ names that do not exist: " + ", ".join(missing_exports))
    unexported = [name for name in ("get", "post") if name not in rc.__all__]
    if unexported:
        problems.append("missing verbs: " + ", ".join(unexported))
    return (not problems), problems


def report() -> dict:
    native = native_functions()
    ok, problems = alignment()
    return {
        "native_abi_version": _contract.load_lock()["abi"],
        "native_function_count": len(native),
        "native_functions": native,
        "python_public_count": len(rc.__all__),
        "python_public": list(rc.__all__),
        "session_methods": session_methods(),
        "response_methods": response_surface(),
        "routes": ROUTES,
        "aligned": ok,
        "alignment_problems": problems,
    }


def main(argv: list[str]) -> int:
    data = report()
    if "--json" in argv:
        print(json.dumps(data, indent=2))
        return 0 if data["aligned"] else 1
    print(f"native C ABI v{data['native_abi_version']}: {data['native_function_count']} functions")
    for name in data["native_functions"]:
        route = next((k for k, v in ROUTES.items() if name in v), INTERNAL.get(name, "(UNMAPPED!)"))
        print(f"  {name:28} <- {route}")
    print(f"\nPython public (__all__): {data['python_public_count']}")
    print(f"  {', '.join(data['python_public'])}")
    print(f"Python Session methods ({len(data['session_methods'])}): {', '.join(data['session_methods'])}")
    print(f"Python Response methods ({len(data['response_methods'])}): {', '.join(data['response_methods'])}")
    verdict = "ALIGNED" if data["aligned"] else "MISALIGNED"
    print(f"\nverdict: {verdict}")
    for problem in data["alignment_problems"]:
        print("  -", problem)
    return 0 if data["aligned"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
