"""Offline tests for requests_core against a local server.

The native engine is the real one embedded under requests_core/native/; only
the destination is local. Browser-fingerprint checks against a public echo
service are skipped unless REQUESTS_CORE_LIVE=1.
"""
from __future__ import annotations

import json
import os
import threading

import pytest

import requests_core as rc
from requests_core._ffi import _BUILTIN_SIGNATURES, find_library, parse_header
from tests.server import Server, BINARY

LIVE = os.environ.get("REQUESTS_CORE_LIVE") == "1"
CHROME150_JA4 = "t13d1516h2_8daaf6152771_d8a2da3f94cd"
CHROME150_H2 = "1:65536;2:0;4:6291456;6:262144|15597570|0|m,s,a,p"


@pytest.fixture(scope="module")
def server():
    instance = Server()
    yield instance
    instance.close()


def test_embedded_library_is_found_and_is_the_binding_abi():
    path, header = find_library()
    assert os.path.isfile(path)
    assert header and os.path.basename(header) == "rci.h"
    assert rc.version() == rc.ABI_VERSION


def test_native_is_loaded_in_process_by_the_os_dynamic_loader():
    """No subprocess and no external binary: ctypes opens the .so/.dylib/.dll.

    On Linux the proof is that the library appears in /proc/self/maps after a
    load; on macOS/Windows the loader type is the equivalent in-process open.
    """
    import ctypes
    import platform

    library = rc.library()
    assert isinstance(library.dll, ctypes.CDLL)
    expected = {"Linux": ".so", "Darwin": ".dylib", "Windows": ".dll"}[platform.system()]
    assert library.path.endswith(expected)

    if platform.system() == "Linux":
        with open("/proc/self/maps") as maps:
            assert any(os.path.basename(library.path) in line for line in maps), \
                "library not mapped into this process"


def test_package_spawns_no_external_binary():
    """Guard against a regression back to `subprocess` + a CLI binary.

    Checked with the AST, so a docstring that merely mentions "subprocess"
    does not count; only a real import or a call to an exec-ish function does.
    """
    import ast
    import pathlib

    package = pathlib.Path(rc.__file__).parent
    banned_modules = {"subprocess"}
    banned_calls = {("os", "system"), ("os", "popen"), ("os", "execv"), ("os", "execve"),
                    ("os", "spawnv"), ("os", "spawnve")}
    offenders = []
    for source in package.rglob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import) and any(alias.name in banned_modules for alias in node.names):
                offenders.append(f"{source.name}: import {node.names[0].name}")
            if isinstance(node, ast.ImportFrom) and node.module in banned_modules:
                offenders.append(f"{source.name}: from {node.module}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and isinstance(node.func.value, ast.Name) \
                    and (node.func.value.id, node.func.attr) in banned_calls:
                offenders.append(f"{source.name}: {node.func.value.id}.{node.func.attr}()")
    assert not offenders, offenders


def test_signatures_parse_from_header_match_the_fallback_table():
    _, header = find_library()
    parsed = parse_header(open(header, encoding="utf-8").read())
    assert set(parsed) == set(_BUILTIN_SIGNATURES)
    for name, expected in _BUILTIN_SIGNATURES.items():
        assert parsed[name] == expected, name


def test_manifest_matches_vendored_files_and_runtime_abi():
    """The version bookkeeping is part of the contract, not a side note."""
    import hashlib
    import json

    from requests_core import _ffi

    manifest = json.loads(open(_ffi.manifest_path(), encoding="utf-8").read())
    # A vendored release carries its `v*` tag; `scripts/embed_native.py
    # --from-dir` (a local cargo build) records `local-build` instead, and
    # still has to match the bytes and the ABI.
    assert manifest["tag"].startswith("v") or manifest["tag"] == "local-build"
    native = _ffi.native_root()
    recorded = set()
    for entry in manifest["files"]:
        path = os.path.join(native, entry["path"])
        assert os.path.isfile(path), entry["path"]
        digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
        assert digest == entry["sha256"], entry["path"]
        recorded.add(entry["path"])
    # every header/library on disk is recorded, so a new platform cannot slip in
    for platform_dir in os.listdir(native):
        platform_path = os.path.join(native, platform_dir)
        if not os.path.isdir(platform_path):
            continue
        for name in os.listdir(platform_path):
            if name.endswith((".so", ".dylib", ".dll", "rci.h")):
                assert os.path.join(platform_dir, name) in recorded
    assert rc.version() >= manifest["abi_version"]


def test_targets_and_profiles():
    targets = rc.targets()
    profiles = rc.profiles()
    assert len(targets) == 48
    assert set(targets) <= set(profiles)


def test_profile_info_and_errors():
    info = rc.profile_info("chrome150")
    assert info["family"] == "chrome"
    assert info["has_http3"] is True
    assert info["fidelity"] is None
    with pytest.raises(rc.RciError):
        rc.profile_info("nope")


def test_load_fingerprints_registers_a_profile():
    rc.load_fingerprints({"name": "py_test_record", "family": "test", "platform": "linux",
                          "extends": "chrome150", "source": "test"})
    assert rc.profile_info("py_test_record")["wire"] == "chrome150"
    with pytest.raises(rc.RciError):
        rc.load_fingerprints([{"name": ""}])


def test_get_text_and_headers(server):
    r = rc.get(f"{server.base}/index.html")
    assert r.status_code == 200
    assert r.text == "hello from requests-core"
    assert r.headers["content-type"].startswith("text/plain")
    assert r.ok and bool(r)


def test_binary_body_decodes(server):
    # curl_cffi decodes a binary body with errors="replace": the undecodable
    # bytes become U+FFFD, so `.text` works and `.content` stays exact.
    r = rc.get(f"{server.base}/binary")
    assert r.content == BINARY
    assert "\ufffd" in r.text


def test_json_body_object(server):
    r = rc.get(f"{server.base}/echo")
    assert r.json()["method"] == "GET"


def test_redirects_are_followed_by_default(server):
    r = rc.get(f"{server.base}/redirect")
    assert r.status_code == 200
    assert r.url.endswith("/index.html")


def test_allow_redirects_false_stops_at_302(server):
    r = rc.get(f"{server.base}/redirect", allow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/index.html"


def test_session_headers_and_string_body(server):
    with rc.Session() as session:
        r = session.request("POST", f"{server.base}/echo", headers={"X-Test": "abc"}, body="hello")
        assert r.json()["headers"]["x-test"] == "abc"
        assert r.json()["body"] == "hello"


def test_binary_body_without_headers(server):
    with rc.Session() as session:
        r = session.post(f"{server.base}/echo", body=b"\x00\x01\xff")
        assert r.status_code == 200


def test_binary_body_with_headers_is_accepted(server):
    # ABI 4's request options carry a hex body beside per-request headers.
    with rc.Session() as session:
        r = session.post(f"{server.base}/echo", headers={"X-Test": "1"}, body=b"\xff")
        assert r.status_code == 200


def test_json_kwarg_sets_content_type(server):
    with rc.Session() as session:
        r = session.post(f"{server.base}/echo", json={"k": 1})
        assert r.json()["headers"]["content-type"] == "application/json"
        assert json.loads(r.json()["body"]) == {"k": 1}


def test_params_are_appended_to_the_url(server):
    r = rc.get(f"{server.base}/echo?x=1", params={"y": 2})
    assert "x=1" in r.url and "y=2" in r.url


def test_session_cookies_are_carried_between_requests(server):
    with rc.Session() as session:
        session.get(f"{server.base}/cookie")
        r = session.get(f"{server.base}/echo")
        assert "sid=abc123" in r.json()["headers"]["cookie"]
        assert r.cookies and r.cookies.get("sid") == "abc123"


def test_raise_for_status(server):
    r = rc.get(f"{server.base}/status/404")
    assert r.status_code == 404
    with pytest.raises(rc.HTTPError):
        r.raise_for_status()


def test_verify_false_is_accepted():
    with rc.Session(verify=False) as session:
        assert session.wire_profile == "chrome150"


def test_unknown_profile_raises():
    with pytest.raises(rc.RciError):
        rc.Session("no-such-profile")


def test_handles_are_per_thread(server):
    results = {}

    def worker(index):
        with rc.Session() as session:
            results[index] = session.get(f"{server.base}/index.html").status_code

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == {index: 200 for index in range(5)}


@pytest.mark.skipif(not LIVE, reason="set REQUESTS_CORE_LIVE=1 for the public fingerprint check")
def test_chrome150_fingerprint_live():
    r = rc.get("https://tls.peet.ws/api/all")
    echo = r.json()
    assert r.status_code == 200
    assert echo["tls"]["ja4"] == CHROME150_JA4
    assert echo["http2"]["akamai_fingerprint"] == CHROME150_H2
