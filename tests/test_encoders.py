"""The request-level encoders curl_cffi implements in Python, tested in isolation."""
from __future__ import annotations

import base64
import json

import pytest

import requests_core as rc
from requests_core._encode import (
    encode_basic_auth,
    encode_cookie_header,
    encode_form,
    encode_multipart,
)
from tests.server import Server


@pytest.fixture(scope="module")
def server():
    instance = Server()
    yield instance
    instance.close()


def test_encode_form_from_mapping():
    assert encode_form({"a": 1, "b": "x y"}) == "a=1&b=x+y"


def test_encode_form_from_pairs():
    assert encode_form([("a", "1"), ("b", "2")]) == "a=1&b=2"


def test_encode_multipart_binary_round_trips():
    body, boundary = encode_multipart({"f": ("a.bin", b"\x00\xff")})
    assert boundary.startswith("----webkitformboundary")
    assert b"\x00\xff" in body
    assert body.endswith(f"--{boundary}--\r\n".encode())


def test_encode_multipart_firefox_boundary():
    _, boundary = encode_multipart({"f": b"x"}, boundary_kind="firefox")
    assert boundary.startswith("------geckoformboundary")


def test_encode_basic_auth():
    assert encode_basic_auth("user", "pass") == "Basic " + base64.b64encode(b"user:pass").decode()


def test_encode_cookie_header_from_mapping():
    # libcurl's jar reads cookies last-in first-out, so the header is reversed.
    assert encode_cookie_header({"a": "1", "b": "2"}) == "b=2; a=1"


def test_form_data_over_the_wire(server):
    r = rc.post(f"{server.base}/echo", data={"a": 1, "b": "x y"})
    assert r.json()["headers"]["content-type"] == "application/x-www-form-urlencoded"
    assert r.json()["body"] == "a=1&b=x+y"


def test_pair_list_is_treated_as_form(server):
    r = rc.post(f"{server.base}/echo", data=[("a", "1"), ("b", "2")])
    assert r.json()["body"] == "a=1&b=2"


def test_raw_string_data_is_not_form_encoded(server):
    r = rc.post(f"{server.base}/echo", data="raw payload")
    assert r.json()["body"] == "raw payload"


def test_auth_header_is_attached(server):
    r = rc.get(f"{server.base}/echo", auth=("user", "pass"))
    assert r.json()["headers"]["authorization"].startswith("Basic ")


def test_cookies_kwarg_builds_cookie_header(server):
    r = rc.get(f"{server.base}/echo", cookies={"sid": "abc", "theme": "dark"})
    # Most recently added first, as libcurl's jar reads them back.
    assert r.json()["headers"]["cookie"] == "theme=dark; sid=abc"


def test_files_kwarg_builds_a_multipart_body(server):
    r = rc.post(f"{server.base}/echo", files={"f": ("a.bin", b"\x00\xffbin")})
    content_type = r.json()["headers"]["content-type"]
    assert content_type.startswith("multipart/form-data; boundary=")
    # The echo server re-encodes the body as JSON text; check the two file
    # markers the disposable handle would otherwise drop.
    body = r.json()["body"]
    assert 'filename="a.bin"' in body and "Content-Type: application/octet-stream" in body


def test_files_conflicts_with_json(server):
    with pytest.raises(ValueError):
        rc.post(f"{server.base}/echo", files={"f": b"x"}, json={"k": 1})


def test_json_and_form_share_the_content_type_slot(server):
    r = rc.post(f"{server.base}/echo", json={"k": [1, 2]})
    assert json.loads(r.json()["body"]) == {"k": [1, 2]}


def test_session_level_features_compose(server):
    with rc.Session() as session:
        r = session.post(f"{server.base}/echo", data={"a": 1}, auth=("u", "p"),
                         headers={"X-Extra": "1"}, cookies={"c": "v"})
        headers = r.json()["headers"]
        assert headers["x-extra"] == "1"
        assert headers["cookie"] == "c=v"
        assert headers["authorization"].startswith("Basic ")


def test_multipart_does_not_leak_into_session_headers(server):
    """The temp-handle multipart path must not change the session's defaults."""
    with rc.Session() as session:
        session.post(f"{server.base}/echo", files={"f": b"x"})
        r = session.get(f"{server.base}/echo")
        assert "content-type" not in r.json()["headers"]
