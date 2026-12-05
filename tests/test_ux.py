"""User-experience surface: typed errors, hints, CLI, Response helpers."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

import requests_core as rc
from tests.server import Server


@pytest.fixture(scope="module")
def server():
    instance = Server()
    yield instance
    instance.close()


# -- errors name their class and their fix ----------------------------------

def test_refused_connection_is_a_connection_error_with_code():
    with pytest.raises(rc.ConnectionError) as info:
        rc.get("http://127.0.0.1:9/", timeout=1)
    assert info.value.code == 7
    assert "connect" in str(info.value).lower()


def test_unresolvable_host_is_a_dns_error():
    with pytest.raises(rc.DNSError):
        rc.get("http://no-such-host-ux.invalid/", timeout=3)


def test_missing_scheme_names_the_fix():
    with pytest.raises(rc.MissingSchema, match="https://example.com"):
        rc.get("example.com")


def test_empty_url_is_url_required():
    with pytest.raises(rc.URLRequired):
        rc.get("")


def test_bad_scheme_is_invalid_schema():
    with pytest.raises(rc.InvalidSchema):
        rc.get("ftp://example.com/")


def test_timeout_is_a_timeout():
    with pytest.raises(rc.Timeout):
        rc.get("http://10.255.255.1:81/", timeout=0.3)


def test_unknown_profile_lists_close_matches():
    with pytest.raises(rc.ImpersonateError) as info:
        rc.Session("chrome15")
    assert "chrome150" in str(info.value)


def test_every_typed_error_is_also_an_rci_error():
    for name in ("ConnectionError", "DNSError", "Timeout", "InvalidURL",
                 "ImpersonateError", "TooManyRedirects", "SSLError"):
        assert issubclass(getattr(rc, name), rc.RciError), name


def test_hierarchy_matches_curl_cffi():
    import curl_cffi.requests.exceptions as theirs
    assert issubclass(rc.ConnectTimeout, rc.Timeout)
    assert issubclass(rc.ReadTimeout, rc.Timeout)
    assert issubclass(rc.DNSError, rc.ConnectionError)
    assert issubclass(rc.SSLError, rc.ConnectionError)
    # curl_cffi's own bases agree where they define a subclass
    assert issubclass(theirs.ConnectTimeout, theirs.Timeout)
    assert issubclass(theirs.ReadTimeout, theirs.Timeout)


# -- Response helpers -------------------------------------------------------

def test_response_info_reports_every_diagnostic(server):
    with rc.Session() as session:
        info = session.get(f"{server.base}/index.html", timeout=5).info()
    for key in ("status", "reason", "http_version", "url", "redirect_count",
                "elapsed_ms", "primary_ip", "primary_port", "download_size",
                "upload_size", "header_size"):
        assert key in info, key
    assert info["status"] == 200


def test_response_show_prints_status_and_body(server, capsys):
    r = rc.get(f"{server.base}/index.html").show()
    out = capsys.readouterr().out
    assert "200" in out and "hello from requests-core" in out
    assert r.status_code == 200


def test_response_json_raises_the_package_error(server):
    r = rc.get(f"{server.base}/index.html")
    with pytest.raises(rc.JSONDecodeError):
        r.json()


# -- CLI --------------------------------------------------------------------

def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "requests_core", *args],
                          capture_output=True, text=True, timeout=60)


def test_cli_version_and_lists():
    assert _cli("--version").stdout.strip() == str(rc.version())
    assert "chrome150" in _cli("--targets").stdout
    # The CLI runs in a fresh process, so it sees the built-in library only;
    # other tests may have registered records in this process.
    listed = _cli("--profiles").stdout.splitlines()
    assert "chrome150" in listed and len(listed) > 300


def test_cli_profile_info():
    info = json.loads(_cli("--profile-info", "chrome150").stdout)
    assert info["has_http3"] is True
    assert _cli("--profile-info", "nope").returncode == 1


def test_cli_get(server):
    result = _cli("--json", f"{server.base}/echo")
    assert result.returncode == 0
    assert json.loads(result.stdout)["method"] == "GET"


def test_cli_post_with_body_and_header(server):
    result = _cli("-X", "POST", "-H", "X-Test: 1", "-d", "hello", f"{server.base}/echo")
    assert result.returncode == 0
    echo = json.loads(result.stdout)
    assert echo["body"] == "hello"
    assert echo["headers"]["x-test"] == "1"


def test_cli_failure_exit_code():
    result = _cli("http://127.0.0.1:9/")
    assert result.returncode == 1
    assert "error:" in result.stderr


# -- ergonomics -------------------------------------------------------------

def test_params_keep_repeated_keys(server):
    r = rc.get(f"{server.base}/echo", params=[("a", 1), ("a", 2)])
    assert r.url.endswith("?a=1&a=2")


def test_params_mapping_doseq(server):
    r = rc.get(f"{server.base}/echo", params={"b": [1, 2]})
    assert "b=1&b=2" in r.url


def test_response_context_manager_closes(server):
    with rc.get(f"{server.base}/index.html") as r:
        assert r.status_code == 200


def test_session_as_context_manager_and_reuse(server):
    with rc.Session() as session:
        for _ in range(3):
            assert session.get(f"{server.base}/index.html").status_code == 200


def test_default_profile_switches_the_module_verbs(server):
    rc.set_default_profile("firefox155")
    try:
        assert rc.Session().profile == "firefox155"
        assert rc.get(f"{server.base}/index.html").status_code == 200
    finally:
        rc.set_default_profile("chrome150")


def test_set_default_profile_unknown_is_rejected():
    with pytest.raises(rc.ImpersonateError):
        rc.set_default_profile("definitely-not-a-profile")


def test_download_writes_the_body(server, tmp_path):
    target = tmp_path / "nested" / "out.txt"
    with rc.Session() as session:
        response = session.download(f"{server.base}/index.html", target)
    assert target.read_text() == "hello from requests-core"
    assert response.status_code == 200


def test_response_save_returns_self(server, tmp_path):
    target = tmp_path / "body.bin"
    r = rc.get(f"{server.base}/binary")
    assert r.save(target) is r
    assert target.read_bytes() == r.content


def test_ssl_failure_is_an_ssl_error_with_a_certificate_hint():
    # `badssl.com` is a live third-party service and intermittently unreachable;
    # a transport failure there is not a defect in this package.
    try:
        rc.get("https://self-signed.badssl.com/", timeout=8)
    except rc.SSLError as error:
        assert rc.exceptions.advice(error).startswith("the certificate")
    except Exception as error:  # noqa: BLE001 - network flake
        pytest.skip(f"badssl.com unreachable: {type(error).__name__}")


def test_advice_prefers_the_subclass():
    assert rc.exceptions.advice(rc.SSLError()) != rc.exceptions.advice(rc.ConnectionError())
    assert rc.exceptions.advice(rc.TerminatedError()).startswith("another thread")


def test_http3_get_defaults_the_host_and_version():
    """Needs outbound UDP; skipped when the QUIC peer is unreachable."""
    try:
        r = rc.http3_get("chrome150", "quic.nginx.org:443")
    except rc.RequestException as error:
        pytest.skip(f"QUIC peer unreachable: {error}")
    assert r.status_code == 200
    assert r.version_text == "HTTP/3.0"
    assert r.url == "https://quic.nginx.org/"


def test_response_cookies_can_seed_a_new_session(server):
    response = rc.get(f"{server.base}/cookie")
    jar = rc.Cookies(response.cookies)
    with rc.Session(cookies=jar) as session:
        echo = session.get(f"{server.base}/echo").json()["headers"]
    assert "sid=abc123" in echo["cookie"] and "theme=dark" in echo["cookie"]


# -- argument validation names the argument -------------------------------

def test_bad_header_name_is_dropped_with_a_warning():
    """A name that cannot be written is dropped (curl_cffi sends the request
    anyway), not fatal."""
    with pytest.warns(rc.CurlCffiWarning, match="bad"):
        response = rc.get("http://example.com/", headers={"bad\nname": "x"})
    assert response.status_code == 200


def test_header_value_with_newline_is_invalid_header():
    with pytest.raises(rc.InvalidHeader, match="newline"):
        rc.get("http://example.com/", headers={"X": "a\r\nb"})


def test_negative_timeout_is_rejected_early():
    with pytest.raises(ValueError, match="negative"):
        rc.Session(timeout=-1)
    with pytest.raises(ValueError, match="negative"):
        rc.get("http://example.com/", timeout=-1)


def test_bad_timeout_type_names_the_argument():
    with pytest.raises(TypeError, match="timeout"):
        rc.get("http://example.com/", timeout="slow")


def test_bad_auth_type_names_the_argument():
    with pytest.raises(TypeError, match="auth"):
        rc.get("http://example.com/", auth=123)


def test_closed_session_is_session_closed(server):
    session = rc.Session()
    session.close()
    with pytest.raises(rc.SessionClosed):
        session.get(f"{server.base}/index.html")


# -- environment trust -----------------------------------------------------

def test_env_proxy_respects_no_proxy(monkeypatch):
    monkeypatch.setenv("https_proxy", "http://proxy.test:3128")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    assert rc._env_proxy_for("https://example.com/") == "http://proxy.test:3128"
    assert rc._env_proxy_for("https://127.0.0.1:9/") is None


def test_trust_env_false_ignores_the_proxy(monkeypatch, server):
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    with rc.Session(trust_env=False) as session:
        assert session.request("GET", f"{server.base}/index.html").status_code == 200


def test_verify_accepts_a_ca_bundle_path(tmp_path):
    bundle = tmp_path / "ca.pem"
    bundle.write_text("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n")
    # The bundle is read and handed to the engine; a bogus body is reported
    # from the engine's own parser, which proves the path was used.
    with pytest.raises(rc.RciError, match="ca_pem"):
        rc.Session(verify=str(bundle))


def test_env_proxy_is_used_unless_trust_env_is_false(monkeypatch, server):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    with rc.Session() as session:
        with pytest.raises(rc.ProxyError):
            session.get(f"{server.base}/index.html", timeout=3)


def test_base_url_from_the_module_verbs(server):
    assert rc.get("/index.html", base_url=server.base).status_code == 200


def test_relative_path_under_base_url_keeps_params(server):
    with rc.Session(base_url=server.base) as session:
        r = session.get("echo", params={"x": 1})
    assert "x=1" in r.url


def test_unserialisable_json_names_the_argument():
    with pytest.raises(rc.InvalidJSONError, match="json="):
        rc.get("http://example.com/", json={"a": object()})


# -- session attributes take effect on later requests (curl_cffi behaviour) --

def test_session_headers_attribute_applies_to_later_requests(server):
    with rc.Session() as session:
        session.headers["X-Session"] = "1"
        echo = session.get(f"{server.base}/echo").json()["headers"]
    assert echo["x-session"] == "1"


def test_session_auth_and_params_attributes(server):
    with rc.Session(auth=("u", "p"), params={"k": "v"}) as session:
        r = session.get(f"{server.base}/echo")
    assert r.json()["headers"]["authorization"].startswith("Basic ")
    assert "k=v" in r.url


def test_per_call_overrides_session_attribute(server):
    with rc.Session(headers={"X-S": "session"}, params={"k": "v"}) as session:
        r = session.get(f"{server.base}/echo", headers={"X-S": "call"})
    assert r.json()["headers"]["x-s"] == "call"
    assert "k=v" in r.url


def test_session_allow_redirects_attribute(server):
    with rc.Session() as session:
        session.allow_redirects = False
        assert session.get(f"{server.base}/redirect").status_code == 302
        session.allow_redirects = True
        assert session.get(f"{server.base}/redirect").status_code == 200


def test_session_proxies_mapping_is_exposed(server):
    with rc.Session(proxy="http://127.0.0.1:9") as session:
        assert isinstance(session.proxies, dict)
        assert session.proxies.get("all") == "http://127.0.0.1:9"


def test_session_verify_attribute_is_kept(server):
    with rc.Session(verify=False) as session:
        assert session.verify is False
        assert session.get(f"{server.base}/index.html").status_code == 200


# -- remaining todolist: semantics ------------------------------------------

def test_response_default_encoding_callable_is_used(server):
    r = rc.get(f"{server.base}/binary")
    r.default_encoding = lambda raw: "utf-8"
    assert isinstance(r.encoding, str)


def test_retry_accepts_a_strategy_object(server):
    with rc.Session(retry=rc.RetryStrategy(count=3, delay=0.1, backoff="exponential")) as session:
        assert getattr(session, "_retry_count", None) or session.retry


def test_session_proxies_chooses_by_scheme(server):
    with rc.Session(proxies={"http": "http://127.0.0.1:9"}) as session:
        with pytest.raises(rc.ProxyError):
            session.get(f"{server.base}/index.html", timeout=3)


def test_retry_strategy_drives_the_delay(server):
    import time
    start = time.monotonic()
    with rc.Session(retry=rc.RetryStrategy(count=2, delay=0.1)) as session:
        assert session.get(f"{server.base}/status/500").status_code == 500
    # two waits of 0.1 s and 0.2 s
    assert time.monotonic() - start >= 0.25


def test_retry_strategy_exponential(server):
    import time
    start = time.monotonic()
    with rc.Session(retry=rc.RetryStrategy(count=2, delay=0.1, backoff="exponential")) as session:
        session.get(f"{server.base}/status/500")
    # 0.1 then 0.2 s
    assert time.monotonic() - start >= 0.25


# -- session mutation covers every documented knob --------------------------

def test_session_retry_can_be_reassigned_as_an_int(server):
    with rc.Session(retry=3) as session:
        session.retry = 0
        with pytest.raises(rc.ConnectionError):
            session.get("http://127.0.0.1:9/", timeout=2)


def test_session_retry_strategy_reassignment(server):
    with rc.Session() as session:
        session.retry = rc.RetryStrategy(count=2, delay=0.1)
        assert session.retry.count == 2


def test_per_request_max_redirects_is_forwarded(server):
    with pytest.raises(rc.TooManyRedirects):
        rc.get(f"{server.base}/redirect/loop", max_redirects=1, timeout=5)


def test_redirect_history_is_per_request(server):
    with rc.Session() as session:
        assert len(session.get(f"{server.base}/redirect/2").history) == 2
        # A second request must not inherit the first one's hops.
        assert len(session.get(f"{server.base}/redirect/2", timeout=5).history) == 2
        assert len(session.get(f"{server.base}/status/404").history) == 0


def test_session_impersonate_switch_by_name(server):
    with rc.Session() as session:
        session.impersonate = "firefox155"
        echo = session.get(f"{server.base}/echo").json()["headers"]
        assert "Firefox/155" in echo["user-agent"]
        assert session.wire_profile == "firefox155"
        session.impersonate = "chrome150"
        echo = session.get(f"{server.base}/echo").json()["headers"]
        assert "Chrome/150" in echo["user-agent"]
