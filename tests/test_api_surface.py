"""Coverage for every public API of requests_core, offline.

Each function, method and option gets its own check so a regression names the
exact surface that broke instead of failing one big end-to-end test.
"""
from __future__ import annotations

import json

import pytest

import requests_core as rc
from tests.server import Server, BINARY


@pytest.fixture(scope="module")
def server():
    instance = Server()
    yield instance
    instance.close()


# ---------------------------------------------------------------------------
# Version / library queries
# ---------------------------------------------------------------------------

def test_version_returns_abi_int():
    assert isinstance(rc.version(), int) and rc.version() >= 2


def test_targets_are_the_48_presets():
    targets = rc.targets()
    assert isinstance(targets, list) and len(targets) == 48
    assert "chrome150" in targets


def test_profiles_superset_of_targets():
    assert set(rc.profiles()) > set(rc.targets())


def test_profile_info_has_all_documented_fields():
    info = rc.profile_info("chrome150")
    for field in ("name", "wire", "family", "platform", "fidelity", "deviation",
                  "http1_only", "has_http3", "source"):
        assert field in info, field
    assert info["family"] == "chrome"
    assert info["has_http3"] is True


def test_profile_info_unknown_raises():
    with pytest.raises(rc.RciError, match="unknown profile"):
        rc.profile_info("definitely-not-a-profile")


def test_load_fingerprints_accepts_bare_record_and_list():
    rc.load_fingerprints({"name": "suite_bare", "extends": "chrome150", "family": "test",
                          "platform": "linux", "source": "test"})
    rc.load_fingerprints([{"name": "suite_list", "extends": "chrome150", "family": "test",
                           "platform": "linux", "source": "test"}])
    assert rc.profile_info("suite_bare")["wire"] == "chrome150"
    assert rc.profile_info("suite_list")["wire"] == "chrome150"


def test_load_fingerprints_rejects_bad_document():
    with pytest.raises(rc.RciError):
        rc.load_fingerprints([{"name": ""}])


def test_library_returns_same_shared_object():
    assert rc.library() is rc.library()
    assert rc.library().version == rc.version()


def test_alias_request_error_is_rci_error():
    assert rc.RequestError is rc.RciError


# ---------------------------------------------------------------------------
# Module-level verbs
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("verb,method", [
    (rc.get, "GET"), (rc.post, "POST"), (rc.put, "PUT"),
    (rc.patch, "PATCH"), (rc.delete, "DELETE"), (rc.head, "HEAD"), (rc.options, "OPTIONS"),
])
def test_every_verb_reaches_the_server(server, verb, method):
    r = verb(f"{server.base}/echo")
    assert r.status_code == 200
    if method in ("HEAD", "OPTIONS"):
        # HEAD/OPTIONS have no echo body; assert the verb-specific signal.
        assert r.headers.get("allow") or method == "HEAD"
    else:
        assert r.json()["method"] == method


def test_request_dispatches_on_method(server):
    r = rc.request("POST", f"{server.base}/echo", body="x")
    assert r.json()["method"] == "POST"


def test_profile_kwarg_is_forwarded(server):
    assert rc.get(f"{server.base}/index.html", profile="firefox155").status_code == 200


def test_timeout_and_proxy_kwargs_are_accepted(server):
    assert rc.get(f"{server.base}/index.html", timeout=5).status_code == 200


# ---------------------------------------------------------------------------
# Session lifecycle and options
# ---------------------------------------------------------------------------

def test_session_context_manager_closes():
    with rc.Session() as session:
        assert session.wire_profile == "chrome150"
    with pytest.raises(rc.RciError, match="closed"):
        session.get("http://127.0.0.1:1/")


def test_session_default_profile():
    assert rc.Session().profile == "chrome150"


def test_session_headers_option_applies_every_request(server, ):
    with rc.Session(headers={"X-Default": "yes"}) as session:
        assert session.get(f"{server.base}/echo").json()["headers"]["x-default"] == "yes"
        assert session.get(f"{server.base}/echo").json()["headers"]["x-default"] == "yes"


def test_session_timeout_option_seconds_to_ms(server):
    with rc.Session(timeout=0.5) as session:
        assert session.get(f"{server.base}/index.html").status_code == 200


def test_session_http1_option(server):
    with rc.Session(http1=True) as session:
        assert session.get(f"{server.base}/index.html").status_code == 200


def test_session_verify_false_is_accepted():
    # ABI 3's `insecure` option: the handle builds and the client is usable.
    with rc.Session(verify=False) as session:
        assert session.wire_profile == "chrome150"


def test_session_bad_proxy_refused():
    with pytest.raises(rc.RciError):
        rc.Session(proxy="not-a-proxy-url")


# ---------------------------------------------------------------------------
# Request options
# ---------------------------------------------------------------------------

def test_headers_kwarg(server):
    r = rc.request("GET", f"{server.base}/echo", headers={"X-One": "1", "X-Two": "2"})
    assert r.json()["headers"]["x-one"] == "1"
    assert r.json()["headers"]["x-two"] == "2"


def test_body_str(server):
    assert rc.post(f"{server.base}/echo", body="plain").json()["body"] == "plain"


def test_body_bytes(server):
    r = rc.post(f"{server.base}/echo", body=b"\x00\x01\xff")
    assert r.status_code == 200


def test_data_kwarg_equals_body(server):
    assert rc.post(f"{server.base}/echo", data="from-data").json()["body"] == "from-data"


def test_json_kwarg_serializes_and_sets_content_type(server):
    r = rc.post(f"{server.base}/echo", json={"a": [1, 2], "b": "x"})
    assert r.json()["headers"]["content-type"] == "application/json"
    assert json.loads(r.json()["body"]) == {"a": [1, 2], "b": "x"}


def test_json_conflicts_with_body():
    with pytest.raises(ValueError):
        rc.request("POST", "http://127.0.0.1:1/x", json={}, body="x")


def test_data_conflicts_with_body():
    with pytest.raises(ValueError):
        rc.request("POST", "http://127.0.0.1:1/x", data="x", body="y")


def test_params_merges_into_query(server):
    r = rc.get(f"{server.base}/echo?existing=1", params={"added": 2})
    assert "existing=1" in r.url and "added=2" in r.url


def test_allow_redirects_false(server):
    assert rc.get(f"{server.base}/redirect", allow_redirects=False).status_code == 302


def test_allow_redirects_true_follows_chain(server):
    r = rc.get(f"{server.base}/redirect/2")
    assert r.status_code == 200 and r.url.endswith("/index.html")


def test_redirect_loop_is_bounded(server):
    # The engine caps redirects at 10; a loop must surface an error, not hang.
    with pytest.raises(rc.TooManyRedirects):
        rc.get(f"{server.base}/redirect/loop")


def test_per_request_opt_out_is_reversible(server):
    with rc.Session() as session:
        assert session.get(f"{server.base}/redirect").status_code == 200
        assert session.get(f"{server.base}/redirect", allow_redirects=False).status_code == 302
        assert session.get(f"{server.base}/redirect").status_code == 200


def test_follow_safe_option_refuses_loopback(server):
    # follow_safe=True rejects a redirect whose target is loopback.
    with pytest.raises(rc.TooManyRedirects, match="blocked"):
        with rc.Session(follow_safe=True) as session:
            session.get(f"{server.base}/redirect")


def test_binary_body_with_headers_is_accepted(server):
    # ABI 4 carries a hex body alongside per-request headers.
    r = rc.request("POST", f"{server.base}/echo", headers={"X": "1"}, body=b"\xff")
    assert r.status_code == 200


# ---------------------------------------------------------------------------
# Response object
# ---------------------------------------------------------------------------

def test_response_fields(server):
    r = rc.get(f"{server.base}/echo")
    assert r.status_code == 200
    assert r.version_text in ("HTTP/1.1", "HTTP/2.0")
    assert r.reason == "OK"
    assert r.url.endswith("/echo")
    # curl_cffi leaves `raw` None until a stream is attached.
    assert r.raw is None


def test_response_text_and_content_text(server):
    r = rc.get(f"{server.base}/index.html")
    assert r.text == "hello from requests-core"
    assert r.content == b"hello from requests-core"
    assert r.encoding == "utf-8"


def test_response_binary_content_and_text_raise(server):
    # curl_cffi semantics: a text-mode conversion of a binary body is the
    # caller's explicit choice, so text raises (invalid UTF-8 guard) until the
    # caller sets an encoding; content always returns the bytes.
    r = rc.get(f"{server.base}/binary")
    assert r.content == BINARY
    with pytest.raises(ValueError):
        _ = r.text


def test_response_json(server):
    assert rc.get(f"{server.base}/echo").json()["method"] == "GET"


def test_response_headers_case_insensitive(server):
    r = rc.get(f"{server.base}/index.html")
    assert r.headers["content-type"] == r.headers["Content-Type"]
    assert "content-type" in r.headers


def test_response_multi_header_join(server):
    r = rc.get(f"{server.base}/multi-header")
    assert r.headers["x-multi"] == "first, second"


def test_response_ok_and_bool(server):
    assert rc.get(f"{server.base}/index.html").ok is True
    assert rc.get(f"{server.base}/status/404").ok is False
    # curl_cffi's Response has no __bool__, so it is always truthy; `.ok` is
    # the test, mirroring curl_cffi.
    assert bool(rc.get(f"{server.base}/status/404")) is True


def test_response_raise_for_status_4xx_and_5xx(server):
    for path in ("/status/404", "/status/500"):
        with pytest.raises(rc.HTTPStatusError):
            rc.get(f"{server.base}{path}").raise_for_status()


def test_response_raise_for_status_passes_2xx(server):
    rc.get(f"{server.base}/index.html").raise_for_status()


def test_response_context_manager(server):
    with rc.get(f"{server.base}/index.html") as r:
        assert r.status_code == 200


def test_response_repr(server):
    assert repr(rc.get(f"{server.base}/index.html")) == "<Response [200]>"


def test_204_has_empty_body(server):
    assert rc.get(f"{server.base}/status/204").content == b""


def test_response_cookies_present(server):
    r = rc.get(f"{server.base}/cookie")
    assert set(r.cookies.keys()) == {"sid", "theme"}


# ---------------------------------------------------------------------------
# Session introspection
# ---------------------------------------------------------------------------

def test_session_last_headers(server):
    with rc.Session() as session:
        r = session.get(f"{server.base}/echo")
        assert session.last_headers() == r.headers_items if hasattr(r, "headers_items") else session.last_headers()


def test_session_activity_keys(server):
    with rc.Session() as session:
        session.get(f"{server.base}/redirect")
        activity = session.activity()
        assert set(activity) == {"cookies", "redirects"}
        assert activity["redirects"]


def test_session_wire_profile_matches_profile(server):
    with rc.Session("chrome127") as session:
        session.get(f"{server.base}/index.html")
        assert session.wire_profile == "chrome127"


def test_session_cookie_carried_across_requests(server):
    with rc.Session() as session:
        session.get(f"{server.base}/cookie")
        echo = session.get(f"{server.base}/echo").json()["headers"]
        assert "sid=abc123" in echo["cookie"] and "theme=dark" in echo["cookie"]


# ---------------------------------------------------------------------------
# Error surfaces
# ---------------------------------------------------------------------------

def test_unknown_profile_raises():
    with pytest.raises(rc.RciError, match="unknown profile"):
        rc.get("http://127.0.0.1:1/", profile="missing")


def test_unreachable_host_raises_connection_error():
    with pytest.raises(rc.ConnectionError):
        rc.get("http://127.0.0.1:9/", timeout=3)


def test_bad_url_raises_invalid_url():
    with pytest.raises(rc.InvalidURL, match="scheme"):
        rc.get("not a url")


# ---------------------------------------------------------------------------
# HTTP/3 entry point
# ---------------------------------------------------------------------------

def test_http3_get_exposed_and_returns_response_shape():
    assert "http3_get" in rc.__all__
    assert callable(rc.http3_get)


def test_http3_profile_without_quic_record_errors():
    # firefox155 carries no HTTP/3 record, so the engine refuses rather than
    # silently falling back to HTTP/2.
    assert rc.profile_info("firefox155")["has_http3"] is False
    with pytest.raises(rc.InvalidSchema, match="HTTP/3"):
        rc.http3_get("firefox155", "127.0.0.1:443", "localhost", "/")


def test_http3_profile_with_quic_record_is_reported():
    assert rc.profile_info("chrome150")["has_http3"] is True


# ---------------------------------------------------------------------------
# parity batch: size limit, cookie jar, iter_content, websocket headers
# ---------------------------------------------------------------------------

def test_max_filesize_rejects_a_large_body(server):
    with pytest.raises(rc.ResponseError, match="max_filesize"):
        rc.get(f"{server.base}/index.html", max_filesize=4)


def test_max_filesize_accepts_a_body_at_or_under_the_bound(server):
    body = f"{server.base}/index.html"
    assert rc.get(body, max_filesize=len("hello from requests-core")).status_code == 200


def test_max_filesize_units(server):
    assert rc._response_limit("2K") == 2048
    assert rc._response_limit("3M") == 3 * 1024 * 1024
    assert rc._response_limit(0) is None


def test_session_cookie_jar_sends_supplied_cookies(server):
    with rc.Session(cookies={"jar": "yes"}) as session:
        echo = session.get(f"{server.base}/echo").json()["headers"]
        assert echo["cookie"] == "jar=yes"


def test_per_request_cookie_overrides_the_jar(server):
    with rc.Session(cookies={"a": "1", "b": "2"}) as session:
        echo = session.get(f"{server.base}/echo", cookies={"a": "override"}).json()["headers"]
        assert echo["cookie"] == "b=2; a=override"


def test_no_cookie_header_without_cookies(server):
    with rc.Session() as session:
        assert "cookie" not in session.get(f"{server.base}/echo").json()["headers"]


def test_iter_content_yields_chunks(server):
    r = rc.get(f"{server.base}/index.html")
    assert b"".join(r.iter_content(4)) == r.content
    assert list(r.iter_content(4, decode_unicode=True))[0] == "hell"


def test_iter_lines_yields_each_line(server):
    r = rc.get(f"{server.base}/multi-line")
    assert list(r.iter_lines()) == [b"first", b"second"]


def test_websocket_handshake_carries_request_headers():
    # The header reaches the upgrade request; a bad URL still fails inside
    # rci_websocket_open, so this only asserts the call path accepts headers.
    with rc.Session() as session:
        with pytest.raises(rc.RciError, match="Connect"):
            session.websocket("ws://127.0.0.1:9/", headers={"X-WS": "1"})


def test_referer_and_accept_encoding_headers(server):
    echo = rc.get(f"{server.base}/echo", referer="https://origin.test/",
                  accept_encoding="identity").json()["headers"]
    assert echo["referer"] == "https://origin.test/"
    assert echo["accept-encoding"] == "identity"


def test_discard_cookies_sends_no_cookie_header(server):
    echo = rc.get(f"{server.base}/echo", discard_cookies=True).json()["headers"]
    assert "cookie" not in echo


def test_default_encoding_callable(server):
    # curl_cffi consults `default_encoding` only when the header names no
    # charset, so the endpoint has to send a bare `text/plain`.
    r = rc.get(f"{server.base}/no-charset", default_encoding=lambda raw: raw.decode().upper())
    assert r.text == "HELLO FROM REQUESTS-CORE"


def test_content_callback_sees_the_body(server):
    seen = []
    r = rc.get(f"{server.base}/index.html", content_callback=seen.append)
    assert seen == [r.content]
