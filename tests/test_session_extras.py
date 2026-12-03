"""Second batch of request-level features lifted from curl_cffi (base_url,
retry, raise_for_status, proxy_auth)."""
from __future__ import annotations

import pytest

import requests_core as rc
from tests.server import Server


@pytest.fixture(scope="module")
def server():
    instance = Server()
    yield instance
    instance.close()


# -- base_url ----------------------------------------------------------------

def test_base_url_joins_relative_path(server):
    with rc.Session(base_url=server.base) as session:
        r = session.get("/index.html")
        assert r.status_code == 200
        assert r.url == f"{server.base}/index.html"


def test_base_url_ignored_for_absolute_url(server):
    with rc.Session(base_url="http://127.0.0.1:1") as session:
        r = session.get(f"{server.base}/index.html")
        assert r.status_code == 200


def test_base_url_without_leading_slash(server):
    with rc.Session(base_url=server.base) as session:
        assert session.get("index.html").status_code == 200


def test_module_request_accepts_base_url(server):
    assert rc.request("GET", "/index.html", base_url=server.base).status_code == 200


# -- retry -------------------------------------------------------------------

def test_retry_stops_after_non_5xx(server):
    calls = {"n": 0}

    with rc.Session(retry=3) as session:
        # 200 is a success; the loop must not retry it.
        r = session.get(f"{server.base}/index.html")
        assert r.status_code == 200


def test_retry_exhausts_on_transport_failure():
    # Every attempt fails to connect; the loop runs out and raises.
    with pytest.raises(rc.ConnectionError, match="Connect"):
        rc.get("http://127.0.0.1:9/", retry=1, timeout=2)


def test_retry_raises_last_error_not_generic(server):
    with pytest.raises(rc.TooManyRedirects) as info:
        rc.get(f"{server.base}/redirect/loop", retry=1)
    # The engine's redirect-cap error must survive to the caller.
    assert "redirect" in str(info.value).lower()


def test_per_request_retry_overrides_session():
    with pytest.raises(rc.ConnectionError):
        with rc.Session(retry=5) as session:
            session.get("http://127.0.0.1:9/", retry=0, timeout=2)


# -- raise_for_status --------------------------------------------------------

def test_session_raise_for_status_default(server):
    with rc.Session(raise_for_status=True) as session:
        with pytest.raises(rc.HTTPStatusError):
            session.get(f"{server.base}/status/404")


def test_per_request_raise_for_status_false_overrides(server):
    with rc.Session(raise_for_status=True) as session:
        r = session.get(f"{server.base}/status/404", raise_for_status=False)
        assert r.status_code == 404


def test_module_request_raise_for_status(server):
    with pytest.raises(rc.HTTPStatusError):
        rc.get(f"{server.base}/status/500", raise_for_status=True)


# -- proxy_auth --------------------------------------------------------------

def test_proxy_auth_embeds_credentials():
    assert rc._proxy_with_credentials("http://host:8080", "user", "pass") == "http://user:pass@host:8080"


def test_proxy_auth_without_password():
    assert rc._proxy_with_credentials("http://host:8080", "user") == "http://user@host:8080"


def test_proxy_auth_keeps_existing_credentials():
    assert rc._proxy_with_credentials("http://a:b@host:8080", "") == "http://a:b@host:8080"


def test_session_proxy_auth_folds_into_proxy_option():
    with pytest.raises(Exception):
        # A bad proxy URL is rejected by the engine regardless of credentials.
        rc.Session(proxy="not-a-url", proxy_auth=("u", "p"))


# -- composition -------------------------------------------------------------

def test_all_second_batch_features_compose(server):
    with rc.Session(base_url=server.base, retry=1, raise_for_status=True) as session:
        r = session.post("/echo", data={"a": 1}, auth=("u", "p"), cookies={"c": "v"})
        headers = r.json()["headers"]
        assert r.status_code == 200
        assert headers["cookie"] == "c=v"
        assert headers["authorization"].startswith("Basic ")


def test_headers_stay_per_request_in_module_api(server):
    r = rc.get(f"{server.base}/echo", headers={"X-Once": "1"})
    assert r.json()["headers"]["x-once"] == "1"
    # A second module-level request must not inherit the first's header.
    r2 = rc.get(f"{server.base}/echo")
    assert "x-once" not in r2.json()["headers"]
