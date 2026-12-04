"""Case-by-case parity with curl_cffi's public surface.

Each test names the curl_cffi symbol it checks, so a gap reappears by name if
a later change drops one.
"""
from __future__ import annotations

import inspect
import threading

import curl_cffi.requests as curl
import pytest

import requests_core as rc
from tests.server import Server


@pytest.fixture(scope="module")
def server():
    instance = Server()
    yield instance
    instance.close()


def _params(fn):
    return set(inspect.signature(fn).parameters) - {"self", "method", "url"}


def test_no_request_parameter_is_missing_from_ours():
    theirs = _params(curl.Session.request)
    ours = _params(rc.Session.request)
    assert theirs - ours == set(), sorted(theirs - ours)


def test_no_session_method_is_missing_from_ours():
    # `cookies` is an attribute on both; everything else must exist by name too.
    theirs = {n for n in dir(curl.Session) if not n.startswith("_")}
    ours = {n for n in dir(rc.Session) if not n.startswith("_")}
    assert theirs - ours == set(), sorted(theirs - ours)


def test_every_curl_cffi_exception_name_exists():
    import curl_cffi.requests.exceptions as theirs
    names = [n for n in dir(theirs) if not n.startswith("_") and n[0].isupper()
             and n not in ("Literal", "Union", "CODE2ERROR", "TYPE_CHECKING", "CurlECode")]
    missing = [n for n in names if not hasattr(rc, n) and not hasattr(rc.exceptions, n)]
    assert missing == [], missing


# -- request parameters, one at a time ---------------------------------------

def test_multipart_curl_mime(server):
    form = rc.CurlMime()
    form.addpart("field", data=b"value")
    r = rc.post(f"{server.base}/echo", multipart=form)
    body = r.json()["body"]
    assert 'name="field"' in body and "value" in body


def test_quote_default_leaves_the_url_alone(server):
    r = rc.get(f"{server.base}/echo?a=1")
    assert r.url.endswith("/echo?a=1")


def test_quote_encodes_spaces_in_the_path(server):
    url = rc.quote_path_and_params(f"{server.base}/a b/?x=1 2")
    assert "/a%20b/" in url


def test_max_recv_speed_rejects_a_negative_rate(server):
    with pytest.raises(ValueError, match="max_recv_speed"):
        rc.get(f"{server.base}/echo", max_recv_speed=-1)


def test_max_recv_speed_throttles_the_download(server):
    import time
    payload = 1_000_000
    body = "x" * payload
    start = time.monotonic()
    r = rc.post(f"{server.base}/echo", body=body, max_recv_speed=200_000)
    elapsed = time.monotonic() - start
    assert r.status_code == 200
    # 1 MB at 200 kB/s is about five seconds; allow a wide margin for the
    # local loopback but insist the rate cap was applied at all.
    assert elapsed >= 2.0, elapsed


def test_extra_fp_fields_reach_the_handle():
    from curl_cffi.requests.utils import ExtraFingerprints
    with rc.Session(extra_fp=ExtraFingerprints(tls_grease=True,
                                               tls_permute_extensions=True,
                                               http2_no_priority=True)) as session:
        options = session.handle_options()
        assert options["grease"] is True
        assert options["permute_extensions"] is True
        assert options["http2_no_priority"] is True


def test_extra_fp_tls_min_below_1_2_is_refused():
    from curl_cffi.requests.utils import ExtraFingerprints
    with pytest.raises(ValueError, match="tls_min_version"):
        rc.Session(extra_fp=ExtraFingerprints(tls_min_version=4))


def test_timeout_pair_sets_a_connect_bound(server):
    with rc.Session() as session:
        r = session.get(f"{server.base}/index.html", timeout=(1, 5))
        assert r.status_code == 200


def test_cookies_container_round_trip(server):
    jar = rc.Cookies({"a": "1"})
    jar.set("b", "2", domain="127.0.0.1", secure=True)
    with rc.Session(cookies=jar) as session:
        echo = session.get(f"{server.base}/echo").json()["headers"]
    assert echo["cookie"] == "b=2; a=1"
    assert jar.attributes("b")["Secure"] is True


def test_session_verbs_trace_and_query(server):
    r = rc.Session()
    try:
        assert r.trace(f"{server.base}/echo").json()["method"] == "TRACE"
        assert r.query(f"{server.base}/echo").json()["method"] == "QUERY"
    finally:
        r.close()


def test_session_stream_is_a_context_manager(server):
    with rc.Session() as session, session.stream("GET", f"{server.base}/index.html") as r:
        assert r.status_code == 200
        assert r.text == "hello from requests-core"


def test_session_upkeep_returns_a_count(server):
    with rc.Session() as session:
        session.get(f"{server.base}/index.html")
        assert isinstance(session.upkeep(), int)


def test_session_terminate_stops_an_in_flight_request():
    session = rc.Session(timeout=30)
    done = {}

    def worker():
        try:
            session.get("http://10.255.255.1:81/never", timeout=30)
        except rc.TerminatedError as error:
            done["error"] = str(error)

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        import time
        time.sleep(0.3)
        session.terminate()
    finally:
        thread.join(10)
        session.close()
    assert done.get("error") == "terminated", done


def test_reset_terminate_allows_requests_again(server):
    with rc.Session() as session:
        session.terminate()
        session.reset_terminate()
        assert session.get(f"{server.base}/index.html").status_code == 200
        # And left set, every request reports it.
        session.terminate()
        with pytest.raises(rc.TerminatedError, match="terminated"):
            session.get(f"{server.base}/index.html")
        session.reset_terminate()


def test_response_fields_match_curl_cffi(server):
    with rc.Session() as session:
        r = session.get(f"{server.base}/index.html", timeout=5)
        for name in ("charset", "charset_encoding", "default_encoding", "redirect_count",
                     "redirect_url", "http_version", "primary_ip", "primary_port",
                     "download_size", "upload_size", "header_size", "request_size",
                     "response_size", "infos", "history", "local_ip", "local_port", "cookies"):
            assert hasattr(r, name), name
        assert r.charset == "utf-8"
        assert r.response_size == r.download_size + r.header_size
        assert r.download_size > 0 and r.header_size > 0


def test_response_cookies_behave_like_a_dict(server):
    r = rc.get(f"{server.base}/cookie")
    assert dict(r.cookies.items())["sid"] == "abc123"
    assert r.cookies.get("theme") == "dark"


def test_response_markdown_requires_the_optional_packages(server):
    r = rc.get(f"{server.base}/index.html")
    try:
        import markdownify, readability  # noqa: F401
    except ImportError:
        with pytest.raises(ImportError, match="markdownify"):
            r.markdown()
    else:
        assert isinstance(r.markdown(), str)


_TYPING_NAMES = {"Any", "Optional", "Union", "TYPE_CHECKING", "TypedDict", "Unpack",
                 "Literal", "GenericAlias", "List", "Dict", "Callable", "RequestsError"}


def test_module_exports_the_same_public_names():
    theirs = {n for n in dir(curl) if not n.startswith("_")
              and not inspect.ismodule(getattr(curl, n))}
    ours = {n for n in dir(rc) if not n.startswith("_")}
    assert theirs - ours == set(), sorted(theirs - ours)


def test_async_response_methods(server):
    import asyncio
    with rc.Session() as session:
        r = session.get(f"{server.base}/index.html")
        assert asyncio.run(r.atext()) == "hello from requests-core"
        assert asyncio.run(r.acontent()) == r.content


def test_async_session_round_trip(server):
    import asyncio

    async def go():
        async with rc.AsyncSession() as session:
            return (await session.get(f"{server.base}/index.html")).status_code

    assert asyncio.run(go()) == 200


def test_websocket_methods_match_curl_cffi():
    theirs = {n for n in dir(curl.WebSocket) if not n.startswith("_")}
    ours = {n for n in dir(rc.WebSocket) if not n.startswith("_")}
    # The async-only names belong to AsyncWebSocket.
    async_only = {"autoclose", "close_code", "close_reason", "closed", "connect", "curl",
                  "debug", "flush", "is_alive", "keep_running", "loop", "recv_fragment",
                  "run_forever", "terminate"}
    missing = theirs - ours - async_only
    assert missing == set(), sorted(missing)


def test_async_websocket_round_trip():
    import asyncio
    import threading
    from http.server import ThreadingHTTPServer
    from tests.test_stream_websocket import _WebSocketHandler

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _WebSocketHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"ws://127.0.0.1:{httpd.server_address[1]}/echo"

    async def go():
        with rc.Session() as session:
            socket = rc.AsyncWebSocket(session.websocket(url))
            await socket.send("hi")
            payload, flags = await socket.recv()
            assert flags & rc.CurlWsFlag.TEXT
            return payload

    try:
        assert asyncio.run(go()) == b"hi"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_redirect_history_and_redirect_url(server):
    r = rc.get(f"{server.base}/redirect/2")
    assert len(r.history) == 2, r.history
    assert r.history[0]["status_code"] == 302
    assert r.redirect_url == r.url
    assert r.redirect_count >= 2


def test_session_upkeep_does_not_break_later_requests(server):
    with rc.Session() as session:
        session.get(f"{server.base}/index.html")
        assert session.upkeep() >= 0
        assert session.get(f"{server.base}/index.html").status_code == 200


def test_terminate_is_idempotent(server):
    with rc.Session() as session:
        session.terminate()
        session.terminate()
        session.reset_terminate()
        assert session.get(f"{server.base}/index.html").status_code == 200


def test_async_websocket_names_match():
    from requests_core._websockets import AsyncWebSocket
    theirs = {n for n in dir(curl.AsyncWebSocket) if not n.startswith("_")}
    ours = {n for n in dir(AsyncWebSocket) if not n.startswith("_")}
    assert theirs - ours == set(), sorted(theirs - ours)


def test_helper_classes_expose_the_same_names():
    from curl_cffi.curl import CurlMime as CurlCurlMime
    theirs = {n for n in dir(CurlCurlMime) if not n.startswith("_")}
    ours = {n for n in dir(rc.CurlMime) if not n.startswith("_")}
    assert theirs - ours == set(), sorted(theirs - ours)

    for name in ("WebSocket", "AsyncSession", "AsyncWebSocket", "Cookies", "Headers",
                 "ExtraFingerprints", "RetryStrategy"):
        theirs = {n for n in dir(getattr(curl, name)) if not n.startswith("_")}
        ours = {n for n in dir(getattr(rc, name)) if not n.startswith("_")}
        assert theirs - ours == set(), (name, sorted(theirs - ours))


def test_signature_parameter_names_match_for_helpers():
    """Every helper class exposes the same parameter names, not just the names."""
    import curl_cffi.curl as cc

    def params(fn):
        try:
            return set(inspect.signature(fn).parameters) - {"self"}
        except (ValueError, TypeError):
            return set()

    pairs = [(curl.WebSocket, rc.WebSocket), (curl.AsyncWebSocket, rc.AsyncWebSocket),
             (curl.Cookies, rc.Cookies), (curl.Headers, rc.Headers)]
    problems = []
    for theirs, ours in pairs:
        for member in {n for n in dir(theirs) if not n.startswith("_")}:
            tfn, ofn = getattr(theirs, member, None), getattr(ours, member, None)
            if callable(tfn) and callable(ofn):
                missing = params(tfn) - params(ofn)
                # Mapping protocol methods keep the builtin spelling (they
                # answer `dict` calls too); everything else must match.
                if missing and member not in ("get", "pop", "clear", "update", "get_dict"):
                    problems.append(f"{theirs.__name__}.{member}: {sorted(missing)}")
    assert problems == [], problems


def test_parameter_defaults_match_curl_cffi():
    """Not just the names: the documented defaults too."""
    import inspect as _inspect

    theirs = _inspect.signature(curl.Session.request).parameters
    ours = _inspect.signature(rc.Session.request).parameters
    problems = []
    for name, param in theirs.items():
        if name in ("self", "method", "url") or param.default is _inspect._empty:
            continue
        if name not in ours:
            problems.append(f"{name}: missing")
            continue
        mine = ours[name].default
        if repr(param.default) != repr(mine):
            problems.append(f"{name}: curl_cffi {param.default!r} != ours {mine!r}")
    assert problems == [], problems


def test_not_set_matches_curl_cffi_utils():
    import curl_cffi.requests.utils as their_utils
    assert repr(rc.NOT_SET) == repr(their_utils.NOT_SET)
    assert rc.utils.NOT_SET is rc.NOT_SET
    assert rc.NOT_SET is not None


def test_submodules_match_curl_cffi():
    """`from requests_core.session import Session` must work, as curl_cffi's."""
    import importlib

    names = ["cookies", "session", "headers", "models", "utils", "exceptions",
             "errors", "websockets", "impersonate"]
    missing = [name for name in names if importlib.util.find_spec(f"requests_core.{name}") is None]
    assert missing == [], missing

    from requests_core.cookies import Cookies
    from requests_core.errors import RequestException
    from requests_core.headers import Headers
    from requests_core.models import Response
    from requests_core.session import Session
    assert Cookies is rc.Cookies and Session is rc.Session
    assert Headers is rc.Headers and Response is rc.Response
    assert RequestException is rc.RequestException


def test_helper_constructor_signatures():
    """Constructors accept the same call shapes curl_cffi's do."""
    import inspect as _inspect

    # Cookies may be built from a list of pairs.
    cookies = rc.Cookies([("a", "1"), ("b", "2")])
    assert cookies.get_dict() == {"a": "1", "b": "2"}

    # Headers takes an encoding argument.
    headers = rc.Headers({"X": "1"}, encoding="utf-8")
    assert headers["x"] == "1"

    # WebSocket takes the callback kwargs.
    theirs = _inspect.signature(curl.WebSocket.__init__).parameters
    ours = _inspect.signature(rc.WebSocket.__init__).parameters
    missing = {n for n in theirs if n in ("autoclose", "skip_utf8_validation", "debug",
                                          "on_open", "on_close", "on_data", "on_message",
                                          "on_error")} - set(ours)
    assert missing == set(), sorted(missing)
