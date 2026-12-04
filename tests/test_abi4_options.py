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
        # curl_cffi serialises JSON with separators=(",", ":").
        assert echo["body"] == '{"k":1}'


def test_per_request_timeout_is_reported(server):
    # Every response now carries the engine's timing.
    with rc.Session() as session:
        assert session.get(f"{server.base}/index.html", timeout=2).elapsed_ms is not None
        assert session.get(f"{server.base}/index.html").elapsed_ms is not None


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
    with pytest.raises(rc.TooManyRedirects, match="too many redirects"):
        rc.get(f"{server.base}/redirect/loop", max_redirects=1)


def test_max_redirects_allows_a_short_chain(server):
    r = rc.get(f"{server.base}/redirect/2", max_redirects=5)
    assert r.status_code == 200 and r.url.endswith("/index.html")


def test_http_version_v1_forces_http_1(server):
    r = rc.get(f"{server.base}/index.html", http_version="v1")
    assert r.version_text == "HTTP/1.1"


def test_request_scoped_options_do_not_leak(server):
    with rc.Session() as session:
        assert session.get(f"{server.base}/index.html", http_version="v1").version_text == "HTTP/1.1"
        assert session.get(f"{server.base}/index.html").version_text in ("HTTP/1.1", "HTTP/2.0")

def test_per_request_proxy_overrides_the_session(server):
    # A proxy that refuses connection proves the override reached the handle.
    with pytest.raises(rc.ConnectionError, match="Connect"):
        rc.get(f"{server.base}/echo", proxies={"http": "http://127.0.0.1:9"})
    assert rc.get(f"{server.base}/echo").status_code == 200


def test_per_request_verify_keeps_the_session_intact(server):
    with rc.Session() as session:
        assert session.get(f"{server.base}/index.html", verify=True).status_code == 200
        # The override used a temporary handle; the session handle still works.
        assert session.get(f"{server.base}/index.html").status_code == 200
        assert session.wire_profile == "chrome150"

def test_per_request_interface(server):
    assert rc.get(f"{server.base}/index.html", interface="lo").status_code == 200

def test_ja3_builds_a_record_and_registers_it():
    from requests_core import ja3_record
    record = ja3_record("771,4865-4866-4867-49195,0-23-65281-10-11-35-16-5-13,29-23-24,0")
    assert record["extends"] == "chrome150"
    assert record["name"].startswith("ja3_")
    assert "TLS_AES_128_GCM_SHA256" in record["tls"]["ciphers"]
    assert record["tls"]["curves"] == "X25519:P-256:P-384"

def test_default_headers_false_drops_the_preset_headers(server):
    echo = rc.get(f"{server.base}/echo", default_headers=False).json()["headers"]
    # The preset's header set is gone; Accept-Encoding still comes from
    # CURLOPT_ACCEPT_ENCODING, which curl_cffi sets independently.
    assert sorted(echo) == ["accept-encoding", "host"]


def test_impersonate_no_flag_drops_the_preset_headers(server):
    echo = rc.get(f"{server.base}/echo", impersonate="chrome150:no").json()["headers"]
    assert sorted(echo) == ["host"]

def test_session_options_report_the_handle_settings(server):
    with rc.Session(timeout=5, verify=False, interface="lo") as session:
        options = session.handle_options()
        assert options["timeout_ms"] == 5000
        assert options["insecure"] is True
        assert options["interface"] == "lo"


def test_akamai_sets_the_http2_shape():
    akamai = "1:65536;2:0;4:6291456;6:262144|15597570|m,s,a,p"
    with rc.Session(akamai=akamai) as session:
        assert session.handle_options()["akamai"] == akamai


def test_perk_reaches_the_handle():
    # curl_cffi's perk = HTTP/3 SETTINGS | pseudo order | QUIC parameters;
    # the engine expands it into the three keys it stands for.
    with rc.Session(perk="1:65536;2:0|m,a,s,p|ff00") as session:
        options = session.handle_options()
        assert options["http3_settings"] == "1:65536;2:0"
        assert options["http3_pseudo_order"] == "masp"
        assert options["quic_transport_parameters"] == "ff00"


def test_a_malformed_perk_names_its_shape():
    with pytest.raises(rc.RciError, match="settings|header_order"):
        rc.Session(perk="1:65536")
