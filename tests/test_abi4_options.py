"""ABI 4: per-request options and the engine's cookie jar."""
from __future__ import annotations

import pytest

import requests_core as rc
from tests.server import Server


@pytest.fixture(scope="module")
def server():
    instance = Server()
    yield instance
    instance.close()


def test_per_request_timeout_uses_the_options_call(server):
    # Only rci_request_with_options takes a per-request timeout, and it also
    # reports timing and the peer address.
    with rc.Session() as session:
        r = session.get(f"{server.base}/index.html", timeout=3)
        assert r.status_code == 200
        assert r.elapsed_ms is not None
        assert r.primary_ip == "127.0.0.1"
        assert r.download_size == len("hello from requests-core")


def test_per_request_timeout_with_a_body_and_headers(server):
    with rc.Session() as session:
        r = session.post(f"{server.base}/echo", json={"k": 1}, headers={"X-A": "1"}, timeout=5)
        echo = r.json()
        assert echo["headers"]["x-a"] == "1"
        assert echo["headers"]["content-type"] == "application/json"
        assert echo["body"] == '{"k": 1}'


def test_per_request_timeout_does_not_persist(server):
    with rc.Session() as session:
        assert session.get(f"{server.base}/index.html", timeout=2).elapsed_ms is not None
        assert session.get(f"{server.base}/index.html").elapsed_ms is None


def test_engine_cookie_jar_lists_attributes(server):
    with rc.Session() as session:
        session.get(f"{server.base}/cookie")
        jar = session.cookie_jar()
        names = {cookie["name"] for cookie in jar}
        assert names == {"sid", "theme"}
        sid = next(cookie for cookie in jar if cookie["name"] == "sid")
        assert sid["value"] == "abc123"
        assert sid["path"] == "/"
        assert sid["expires"] == 0          # a session cookie


def test_a_bad_options_json_is_reported_in_the_reply(server):
    # An unknown key is an error object, which Response turns into a raise.
    with rc.Session() as session:
        reply = session._handle.request_with_options("GET", f"{server.base}/index.html",
                                                     {"not_a_key": True})
        assert "unknown field" in reply["error"]


def test_session_interface_option_builds():
    # 'lo' is always present; the option must not break construction.
    with rc.Session(interface="lo") as session:
        assert session.wire_profile == "chrome150"


def test_session_cert_rejects_a_bad_pkcs12(tmp_path):
    archive = tmp_path / "bad.p12"
    archive.write_bytes(b"junk")
    with pytest.raises(rc.RciError, match="certificate"):
        rc.Session(cert=str(archive))

def test_max_redirects_caps_a_loop(server):
    with pytest.raises(rc.ResponseError, match="too many redirects"):
        rc.get(f"{server.base}/redirect/loop", max_redirects=1)


def test_max_redirects_allows_a_short_chain(server):
    r = rc.get(f"{server.base}/redirect/2", max_redirects=5)
    assert r.status_code == 200 and r.url.endswith("/index.html")


def test_http_version_v1_forces_http_1(server):
    r = rc.get(f"{server.base}/index.html", http_version="v1")
    assert r.http_version == "HTTP/1.1"


def test_request_scoped_options_do_not_leak(server):
    with rc.Session() as session:
        assert session.get(f"{server.base}/index.html", http_version="v1").elapsed_ms is not None
        assert session.get(f"{server.base}/index.html").elapsed_ms is None
