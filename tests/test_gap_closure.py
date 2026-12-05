"""curl_cffi-parity behaviours added in this pass, each named after its gap.

The baseline is curl_cffi 0.15.0 (`TODOLIST.md` lists the checklist this file
guards): constructor keywords only curl_cffi takes, container shapes, the
``stream()`` context manager, ``http_version`` spellings, and the WebSocket
frame tuple.
"""
from __future__ import annotations

import importlib.util
import inspect
import warnings

import curl_cffi.requests as curl
import pytest

import requests_core as rc
from tests.server import Server


@pytest.fixture(scope="module")
def server():
    instance = Server()
    yield instance
    instance.close()


# -- constructor keywords curl_cffi accepts ----------------------------------

@pytest.mark.parametrize("kwargs", [
    {"debug": True},
    {"discard_cookies": True},
    {"response_class": None},
    {"use_thread_local_curl": True},
    {"curl": None},
])
def test_session_accepts_curl_cffi_only_keywords(kwargs):
    with rc.Session(**kwargs) as session:
        assert session.wire_profile


def test_session_first_positional_may_be_a_curl_handle():
    # curl_cffi's first parameter is `curl`; a handle object falls back to the
    # default preset rather than being read as a preset name.
    with rc.Session(object()) as session:
        assert session.profile == rc.get_default_profile()


def test_module_request_signature_matches_curl_cffi():
    theirs = inspect.signature(curl.request).parameters
    ours = inspect.signature(rc.request).parameters
    assert list(theirs) == list(ours)


def test_curl_constants_are_libcurl_numbers():
    assert rc.CurlOpt.URL == 10002 and rc.CurlOpt.NOSIGNAL == 99
    assert rc.CurlInfo.RESPONSE_CODE == 2097154
    assert rc.CurlECode.OPERATION_TIMEDOUT == 28
    assert rc.CurlFollow.SAFE == 4
    assert rc.CurlHttpVersion.V3ONLY == 31
    assert rc.CurlSslVersion.TLSv1_2 == 6


def test_browser_type_enum_members_match_curl_cffi():
    theirs = {n for n in dir(curl.BrowserType) if not n.startswith("_")}
    ours = {n for n in dir(rc.BrowserType) if not n.startswith("_")}
    assert theirs - ours == set(), sorted(theirs - ours)


def test_no_class_member_is_missing_anywhere():
    """The whole public surface, class by class, against the installed curl_cffi."""
    classes = ["Session", "AsyncSession", "WebSocket", "AsyncWebSocket", "Cookies",
               "Headers", "Response", "RetryStrategy", "ExtraFingerprints",
               "CurlWsFlag", "WsCloseCode", "WebSocketRetryStrategy", "BrowserType",
               "CurlMime"]
    problems = []
    for name in classes:
        theirs = getattr(curl, name, None) or __import__("curl_cffi.curl", fromlist=[name]).CurlMime
        ours = getattr(rc, name, None)
        if theirs is None:
            continue
        missing = {n for n in dir(theirs) if not n.startswith("_")} - {
            n for n in dir(ours) if not n.startswith("_")}
        if missing:
            problems.append(f"{name}: {sorted(missing)}")
    assert problems == [], problems


def test_top_level_names_match_curl_cffi():
    theirs = {n for n in dir(curl) if not n.startswith("_")}
    ours = {n for n in dir(rc) if not n.startswith("_")}
    assert theirs - ours == set(), sorted(theirs - ours)


def test_submodules_are_attributes_of_the_package():
    for name in ("session", "cookies", "headers", "models", "websockets",
                 "impersonate", "utils", "exceptions"):
        assert hasattr(rc, name), name


def test_websocket_callback_assigned_on_the_socket_is_called(ws_server):
    seen = []
    with rc.Session() as session:
        socket = session.websocket(ws_server)
        socket.on_message = lambda ws, message: seen.append(message)

        def opener(ws):
            ws.send("hello")

        socket.run_forever(on_open=opener)
    assert seen == ["hello"]


def test_session_thread_gevent_runs_the_request_through_its_pool(server):
    """curl_cffi hands `c.perform` to the library's cooperative pool."""
    if importlib.util.find_spec("gevent") is None:
        pytest.skip("gevent is not installed")
    with rc.Session(thread="gevent") as session:
        assert session.get(f"{server.base}/index.html").status_code == 200


def test_session_thread_without_the_library_warns(server):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with rc.Session(thread="eventlet") as session:
            if importlib.util.find_spec("eventlet") is None:
                assert any("eventlet" in str(item.message) for item in caught)


def test_session_thread_rejects_an_unknown_pool():
    with pytest.raises(ValueError, match="eventlet"):
        rc.Session(thread="trio")


def test_session_response_class_is_used(server):
    class Mine(rc.Response):
        sentinel = "mine"

    with rc.Session(response_class=Mine) as session:
        response = session.get(f"{server.base}/index.html")
        assert type(response).__name__ == "Mine"
        assert response.sentinel == "mine"


def test_session_discard_cookies_keeps_the_jar_empty(server):
    with rc.Session(discard_cookies=True) as session:
        session.get(f"{server.base}/cookie")
        assert session.cookies.get_dict() == {}


def test_session_default_timeout_is_curl_cffi_30():
    assert rc.Session().timeout == 30
    assert rc.Session().max_redirects == 30


def test_async_session_pool_keywords():
    params = inspect.signature(rc.AsyncSession.__init__).parameters
    for name in ("loop", "async_curl", "max_clients"):
        assert name in params


# -- containers -------------------------------------------------------------

def test_cookies_built_from_a_cookiejar():
    import http.cookiejar as cj

    jar = cj.CookieJar()
    jar.set_cookie(cj.Cookie(0, "x", "1", None, False, "example.com", True, False, "/",
                             True, False, None, True, None, None, {}, False))
    cookies = rc.Cookies(jar)
    assert cookies.get_dict(domain="example.com") == {"x": "1"}
    assert cookies.jar is jar


def test_cookies_secure_prefix_rules():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cookies = rc.Cookies()
        cookies.set("__Secure-a", "1")
        cookies.set("__Host-b", "2", domain="example.com", path="/x")
    assert cookies.attributes("__Secure-a")["Secure"] is True
    host = cookies.attributes("__Host-b")
    assert host["Secure"] is True and host["Domain"] == "" and host["Path"] == "/"
    assert caught, "the prefix rules warn, as curl_cffi does"


def test_cookies_delete_and_clear_by_scope():
    cookies = rc.Cookies({"a": "1", "b": "2"})
    cookies.delete("a")
    assert cookies.get_dict() == {"b": "2"}
    cookies.clear()
    assert cookies.get_dict() == {}


def test_session_cookie_jar_accumulates_responses(server):
    with rc.Session() as session:
        session.get(f"{server.base}/cookie")
        assert session.cookies.get_dict() == {"sid": "abc123", "theme": "dark"}
        echo = session.get(f"{server.base}/echo").json()["headers"]
        assert "sid=abc123" in echo["cookie"]


def test_headers_from_a_colon_delimited_list():
    headers = rc.Headers(["X-A: 1", "X-B: 2"])
    assert dict(headers.items()) == {"x-a": "1", "x-b": "2"}


def test_headers_keep_repeated_names():
    headers = rc.Headers([("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")])
    assert headers.get_list("set-cookie") == ["a=1", "b=2"]
    # `multi_items` keeps the original case, as curl_cffi's repr needs it.
    assert headers.multi_items() == [("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")]


def test_headers_raw_is_bytes_pairs():
    headers = rc.Headers({"X-A": "1"})
    assert headers.raw == [(b"X-A", b"1")]


def test_headers_copy_from_headers_and_from_headers_object():
    headers = rc.Headers({"X-A": "1"}, encoding="utf-8")
    clone = rc.Headers(headers)
    assert clone.encoding == "utf-8" and dict(clone.items()) == dict(headers.items())


# -- request-level semantics ------------------------------------------------

def test_stream_is_a_context_manager(server):
    with rc.Session() as session:
        context = session.stream("GET", f"{server.base}/index.html")
        assert hasattr(context, "__enter__"), type(context)
        with context as response:
            assert response.text == "hello from requests-core"


def test_async_stream_is_an_async_context_manager(server):
    import asyncio

    async def go():
        async with rc.AsyncSession().stream("GET", f"{server.base}/index.html") as response:
            return response.text

    assert asyncio.run(go()) == "hello from requests-core"


def test_extra_fp_accepts_a_dict():
    with rc.Session(extra_fp={"tls_grease": True, "http2_no_priority": True}) as session:
        options = session.handle_options()
        assert options["grease"] is True and options["http2_no_priority"] is True


@pytest.mark.parametrize("spelling", ["v1", "v1.0", "http/1.1", 2])
def test_http_version_forces_http1(server, spelling):
    response = rc.get(f"{server.base}/index.html", http_version=spelling)
    assert response.version_text == "HTTP/1.1"


def test_http_version_v2_uses_the_per_request_version_switch(server):
    """The transport takes the version per request, so v2 needs no rebuild."""
    from requests_core import _http_version_spelling

    assert _http_version_spelling("v2") == "2.0"
    assert _http_version_spelling("v2tls") == "2tls"
    assert _http_version_spelling("v2_prior_knowledge") == "2_prior_knowledge"
    # The loopback server is HTTP/1.1-only, so asking for h2 prior knowledge
    # there is a transport failure, not a silent downgrade.
    with pytest.raises(rc.RequestException):
        rc.get(f"{server.base}/index.html", http_version="v2_prior_knowledge", timeout=2)


def test_http_version_v2tls_refuses_a_cleartext_url(server):
    with pytest.raises(rc.SSLError, match="only applies to https"):
        rc.get(f"{server.base}/index.html", http_version="v2tls")


def test_http_version_v3_takes_the_quic_path(server):
    # `v3only` names the strict QUIC call; the loopback server has no UDP
    # listener, so the failure is the engine's connection error, not HTTP/1.1.
    with pytest.raises((rc.ConnectionError, rc.Timeout, rc.RequestException)):
        rc.get(f"{server.base}/index.html", http_version="v3only", timeout=1)


def test_quote_false_leaves_the_url_alone(server):
    # curl_cffi: `quote=False` keeps the URL as given, no percent-encoding.
    with rc.Session() as session:
        from requests_core import Session
        urls: list[str] = []
        original = Session._build_and_send

        def spy(self, method, url, **kwargs):
            urls.append(url)
            return original(self, method, url, **kwargs)

        Session._build_and_send = spy
        try:
            session.get(f"{server.base}/a b", quote=False)
        finally:
            Session._build_and_send = original
    assert urls == [f"{server.base}/a b"], urls


def test_quote_names_characters_to_encode(server):
    assert "/a%20b/" in rc.quote_path_and_params(f"{server.base}/a b/", " ")


def test_retry_strategy_rejects_bad_values():
    for kwargs in ({"count": -1}, {"delay": -1}, {"jitter": -1}, {"backoff": "quadratic"}):
        with pytest.raises(ValueError):
            rc.RetryStrategy(**kwargs)


def test_retry_strategy_backoff_is_literal_shaped():
    assert rc.RetryStrategy(count=2, backoff="exponential").backoff == "exponential"


# -- Response ---------------------------------------------------------------

def test_response_encoding_is_locked_after_text(server):
    response = rc.get(f"{server.base}/index.html")
    assert response.text == "hello from requests-core"
    with pytest.raises(ValueError, match="after text"):
        response.encoding = "latin-1"


def test_response_encoding_is_settable_before_text(server):
    response = rc.get(f"{server.base}/index.html")
    response.encoding = "latin-1"
    assert response.encoding == "latin-1"


def test_response_binary_text_uses_replacement_characters(server):
    """curl_cffi decodes a binary body with errors="replace" (U+FFFD), it does
    not raise; `.content` stays the exact bytes."""
    from tests.server import BINARY

    response = rc.get(f"{server.base}/binary")
    assert response.content == BINARY
    assert "\ufffd" in response.text
    assert response.text.startswith("\x00\x01\x02")


def test_response_cookies_are_a_cookies_mapping(server):
    response = rc.get(f"{server.base}/cookie")
    assert isinstance(response.cookies, rc.Cookies)
    assert response.cookies.get("sid") == "abc123"
    # curl_cffi parses Response.cookies from Set-Cookie alone, so a plain
    # `Set-Cookie: sid=...` has an empty domain.
    assert response.cookies.attributes("sid")["Domain"] == ""


def test_response_content_and_elapsed_are_plain_attributes(server):
    import datetime

    response = rc.get(f"{server.base}/index.html")
    assert "content" in vars(response) and "elapsed" in vars(response)
    assert isinstance(response.elapsed, datetime.timedelta)
    assert response.request_size >= 0 and response.response_size >= response.download_size


def test_response_http_version_is_curl_numbers(server):
    response = rc.get(f"{server.base}/index.html")
    assert response.http_version == 2      # CURL_HTTP_VERSION_1_1
    assert response.version_text == "HTTP/1.1"


def _no_charset_server():
    """A server whose responses carry no charset, so `default_encoding` decides."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"hello from requests-core"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def test_response_default_encoding_callable_may_return_text():
    httpd = _no_charset_server()
    try:
        response = rc.get(f"http://127.0.0.1:{httpd.server_address[1]}/",
                          default_encoding=lambda raw: raw.decode().upper())
        assert response.text == "HELLO FROM REQUESTS-CORE"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_response_default_encoding_callable_may_return_a_codec():
    httpd = _no_charset_server()
    try:
        response = rc.get(f"http://127.0.0.1:{httpd.server_address[1]}/",
                          default_encoding=lambda raw: "utf-8")
        assert response.text == "hello from requests-core"
    finally:
        httpd.shutdown()
        httpd.server_close()


# -- WebSocket surface ------------------------------------------------------

def test_ws_close_code_is_an_int_enum():
    from enum import IntEnum

    assert issubclass(rc.WsCloseCode, IntEnum)
    assert rc.WsCloseCode.UNKNOWN == 1005
    assert rc.WsCloseCode.INTERNAL_ERROR == 1011
    assert rc.WsCloseCode.UNAUTHORIZED == 3000
    assert rc.WsCloseCode.TIMEOUT == 3008


def test_curl_ws_flags_match_libcurl_bits():
    assert rc.CurlWsFlag.TEXT == 1 and rc.CurlWsFlag.BINARY == 2
    assert rc.CurlWsFlag.CONT == 4 and rc.CurlWsFlag.CLOSE == 8
    assert rc.CurlWsFlag.PING == 16 and rc.CurlWsFlag.OFFSET == 32


def test_websocket_retry_strategy_fields():
    strategy = rc.WebSocketRetryStrategy()
    assert (strategy.retry, strategy.delay, strategy.count) == (False, 0.3, 3)
    assert strategy.codes


def test_websocket_constructor_first_parameter_is_curl():
    params = inspect.signature(rc.WebSocket.__init__).parameters
    assert list(params)[:2] == ["self", "curl"]
    theirs = inspect.signature(curl.WebSocket.__init__).parameters
    assert set(params) == set(theirs)


def test_websocket_recv_returns_a_payload_and_flags_tuple(ws_server):
    with rc.Session() as session:
        with session.websocket(ws_server) as socket:
            socket.send_text("hello")
            payload, flags = socket.recv()
            assert payload == b"hello" and flags & rc.CurlWsFlag.TEXT
            socket.close()


def test_websocket_frames_keep_the_original_dict_view(ws_server):
    with rc.Session() as session:
        with session.websocket(ws_server) as socket:
            socket.send_text("hello")
            assert socket.frames()["kind"] == "text"


@pytest.fixture(scope="module")
def ws_server():
    import threading
    from http.server import ThreadingHTTPServer

    from tests.test_stream_websocket import _WebSocketHandler

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _WebSocketHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"ws://127.0.0.1:{httpd.server_address[1]}/echo"
    httpd.shutdown()
    httpd.server_close()


# -- engine knobs the ABI already exposed ----------------------------------

def test_perk_is_expanded_into_the_http3_keys():
    with rc.Session(perk="1:65536;2:0|m,a,s,p|ff00") as session:
        options = session.handle_options()
    assert options["http3_settings"] == "1:65536;2:0"
    assert options["http3_pseudo_order"] == "masp"
    assert options["quic_transport_parameters"] == "ff00"


def test_curl_options_reach_the_wire(server):
    # curl_cffi keys them by CurlOpt; the engine by its number.
    with rc.Session(curl_options={rc.CurlOpt.USERAGENT: "ua-from-opt"}) as session:
        echo = session.get(f"{server.base}/echo").json()["headers"]
    assert echo["user-agent"] == "ua-from-opt"


def test_curl_options_by_name_and_plain_int(server):
    response = rc.get(f"{server.base}/echo", curl_options={10016: "https://ref.example/"})
    assert response.json()["headers"]["referer"] == "https://ref.example/"


def test_debug_writes_the_trace_to_stderr(server, capsys):
    with capsys.disabled():
        pass
    import contextlib
    import io

    captured = io.StringIO()
    with contextlib.redirect_stderr(captured):
        with rc.Session(debug=True) as session:
            session.get(f"{server.base}/index.html")
    assert "GET /index.html" in captured.getvalue()


def test_curl_infos_populate_response_infos(server):
    response = rc.get(f"{server.base}/index.html",
                      curl_infos=[rc.CurlInfo.RESPONSE_CODE, "primary_ip"])
    assert response.infos["response_code"] == 200
    assert response.infos["primary_ip"] == "127.0.0.1"


def test_an_unknown_curl_info_name_is_named():
    with pytest.raises(ValueError, match="CURLINFO"):
        rc.Session(curl_infos=["no-such-info"])


def test_cache_marks_a_repeated_get_as_cached(server):
    with rc.Session(cache=0) as session:
        first = session.get(f"{server.base}/index.html")
        second = session.get(f"{server.base}/index.html")
    assert first.cached is False and second.cached is True
    assert second.content == first.content


def test_dns_and_doh_options_are_forwarded():
    with rc.Session(dns="1.1.1.1", doh_url="https://1.1.1.1/dns-query") as session:
        options = session.handle_options()
    assert options["dns"] == "1.1.1.1"
    assert options["doh_url"] == "https://1.1.1.1/dns-query"


def test_per_request_dns_does_not_need_a_new_handle(server):
    # The engine derives its own client for a per-request DNS server, so the
    # session's handle (and its cookie jar) survive.
    with rc.Session() as session:
        session.get(f"{server.base}/cookie")
        response = session.get(f"{server.base}/echo", dns="1.1.1.1")
        assert response.status_code == 200


def test_per_request_impersonate_keeps_the_handle(server):
    with rc.Session() as session:
        before = session.wire_profile
        echo = session.get(f"{server.base}/echo", impersonate="firefox155").json()
        assert "Firefox/155" in echo["headers"]["user-agent"]
        assert session.wire_profile == before


def test_history_comes_from_the_engine(server):
    response = rc.get(f"{server.base}/redirect/2")
    assert [hop.status_code for hop in response.history] == [302, 302]
    assert all(isinstance(hop, rc.Response) for hop in response.history)
    assert all(hop.headers == rc.Headers() for hop in response.history)


def test_a_cookiejar_is_scoped_to_the_target(server):
    import http.cookiejar as cj

    jar = cj.CookieJar()
    jar.set_cookie(cj.Cookie(0, "foreign", "1", None, False, "evil.example", True,
                             False, "/", False, False, None, True, None, None, {}, False))
    jar.set_cookie(cj.Cookie(0, "local", "2", None, False, "127.0.0.1", True,
                             False, "/", False, False, None, True, None, None, {}, False))
    with rc.Session() as session:
        echo = session.get(f"{server.base}/echo", cookies=jar).json()["headers"]
    assert echo["cookie"] == "local=2"


def test_response_request_size_is_curl_s_own(server):
    response = rc.get(f"{server.base}/index.html")
    assert response.request_size > 0
    assert response.response_size == response.download_size + response.header_size


# -- ABI 5: a request off the calling thread --------------------------------

def test_an_async_session_does_not_block_the_event_loop(server):
    import asyncio

    async def go():
        ticks = 0

        async def ticker():
            nonlocal ticks
            for _ in range(50):
                await asyncio.sleep(0)
                ticks += 1

        session = rc.AsyncSession()
        task = asyncio.create_task(ticker())
        await session.get(f"{server.base}/index.html")
        await task
        await session.close()
        return ticks

    assert asyncio.run(go()) == 50


def test_a_job_can_be_polled_without_blocking():
    import time

    from requests_core import _ffi

    library = rc.default_library()
    handle = _ffi.Handle(library, "chrome150")
    try:
        job = handle.start_request("GET", "http://127.0.0.1:1/nope")
        polls = 0
        for _ in range(2000):
            reply = job.poll()
            polls += 1
            if reply is not None:
                break
            time.sleep(0.001)
        assert reply is not None and "error" in reply
        assert polls > 0
        job.free()
    finally:
        handle.close()


def test_a_freed_job_is_not_pollable():
    from requests_core import _ffi

    library = rc.default_library()
    handle = _ffi.Handle(library, "chrome150")
    try:
        job = handle.start_request("GET", "http://127.0.0.1:1/nope")
        job.free()
        with pytest.raises(rc.RciError, match="freed"):
            job.poll()
    finally:
        handle.close()


def test_a_module_verb_treats_cookies_as_per_request(server):
    """curl_cffi's `cookies=` is a request argument, not a session one."""
    import http.cookiejar as cj

    jar = cj.CookieJar()
    jar.set_cookie(cj.Cookie(0, "foreign", "1", None, False, "evil.example", True,
                             False, "/", False, False, None, True, None, None, {}, False))
    jar.set_cookie(cj.Cookie(0, "local", "2", None, False, "127.0.0.1", True,
                             False, "/", False, False, None, True, None, None, {}, False))
    echo = rc.get(f"{server.base}/echo", cookies=jar).json()["headers"]
    assert echo["cookie"] == "local=2"


# -- stream=True is a live reader, not a post-hoc slicer --------------------

def test_a_stream_yields_its_first_bytes_before_the_body_ends(server):
    """The head is ready at once and the body arrives chunk by chunk."""
    with rc.Session() as session:
        response = session.get(f"{server.base}/index.html", stream=True)
        assert response.status_code == 200 and response.headers["content-type"]
        assert response._stream_reader is not None
        first = next(response.iter_content(4))
        assert first == b"hell"
        rest = b"".join(response.iter_content())
        assert first + rest == b"hello from requests-core"


def test_a_stream_with_a_big_body_does_not_need_it_whole(server):
    payload = b"x" * (300 * 1024)
    with rc.Session() as session:
        response = session.post(f"{server.base}/echo", stream=True, body=payload)
        seen = 0
        for piece in response.iter_content(64 * 1024):
            seen += len(piece)
            if seen >= 3 * 64 * 1024:
                break
        response.close()
        # Stopping early drops the rest instead of handing back a cut body.
        with pytest.raises(rc.StreamConsumedError):
            _ = response.content


def test_content_on_a_stream_drains_it_once(server):
    with rc.Session() as session:
        response = session.get(f"{server.base}/index.html", stream=True)
        assert response.content == b"hello from requests-core"
        # A drained stream is an ordinary buffered response now.
        assert response._stream_reader is None
        assert b"".join(response.iter_content()) == b"hello from requests-core"


def test_closing_a_session_stops_an_unread_stream(server):
    """An unread stream owns the handle; close() must stop it before freeing."""
    session = rc.Session()
    response = session.get(f"{server.base}/index.html", stream=True)
    assert response.status_code == 200
    session.close()  # never touches the body


def test_stream_max_filesize_stops_at_the_cap(server):
    payload = b"y" * (8 * 1024)
    with rc.Session() as session:
        response = session.post(f"{server.base}/echo", stream=True, body=payload,
                                max_filesize="1K")
        # The body is drained on the first `content` read; the cap must have
        # aborted the transfer by then, whichever chunk boundary it met.
        with pytest.raises(rc.StreamConsumedError, match="max_filesize"):
            _ = response.content
        assert response.status_code == 200


def test_stream_is_true_only_for_the_request_that_asked(server):
    with rc.Session() as session:
        streamed = session.get(f"{server.base}/index.html", stream=True)
        assert streamed._stream_reader is not None
        buffered = session.get(f"{server.base}/index.html")
        assert buffered._stream_reader is None
        assert buffered.content == streamed.content


def test_http_version_v3_falls_back_when_quic_fails(server):
    """curl's CURL_HTTP_VERSION_V3: a failed QUIC attempt is not an error."""
    response = rc.get(f"{server.base}/index.html", http_version="v3")
    assert response.status_code == 200
    # The loopback server has no UDP listener, so this is the fallback path.
    assert response.version_text in ("HTTP/1.1", "HTTP/2.0")


def test_http_version_v3only_stays_strict(server):
    with pytest.raises((rc.ConnectionError, rc.Timeout, rc.RequestException)):
        rc.get(f"{server.base}/index.html", http_version="v3only", timeout=2)


def test_response_request_is_a_request_model(server):
    response = rc.get(f"{server.base}/echo")
    assert isinstance(response.request, rc.Request)
    assert response.request.method == "GET"
    assert response.request.url.endswith("/echo")
    # curl_cffi's Request.headers is a Headers (which is a mapping).
    assert isinstance(response.request.headers, rc.Headers)
    # An engine reply that carries no sent request leaves it None.
    assert rc.Response({"status": 200}).request is None


def test_the_request_model_matches_curl_cffi_s_names():
    import inspect as _inspect

    theirs = _inspect.signature(curl.Request.__init__).parameters
    ours = _inspect.signature(rc.Request.__init__).parameters
    assert list(theirs) == list(ours)
    sample = rc.Request("https://x/", {}, "GET")
    assert {n for n in dir(sample) if not n.startswith("_")} >= {
        "url", "headers", "method", "body"}


@pytest.mark.parametrize("name", ["cert", "extra_fp", "interface", "http_version"])
def test_session_exposes_curl_cffi_s_constructor_attributes(name):
    with rc.Session() as session:
        assert hasattr(session, name)
        assert getattr(session, name) is None


def test_a_session_http_version_takes_effect_after_assignment(server):
    with rc.Session() as session:
        session.http_version = "v1"
        assert session.get(f"{server.base}/index.html").version_text == "HTTP/1.1"


def test_async_websocket_constructor_matches_curl_cffi():
    from requests_core._websockets import AsyncWebSocket

    theirs = inspect.signature(curl.AsyncWebSocket.__init__).parameters
    ours = inspect.signature(AsyncWebSocket.__init__).parameters
    assert list(theirs) == list(ours)
    # curl_cffi's two-argument form and this package's one-argument form both work.
    theirs_style = AsyncWebSocket(None, object())
    one_arg = AsyncWebSocket(object())
    assert theirs_style._socket is not None and one_arg._socket is not None


def test_a_session_max_filesize_applies_to_a_stream(server):
    """The cap is a request argument falling back to the session's own."""
    with rc.Session(max_filesize="1K") as session:
        response = session.post(f"{server.base}/echo", stream=True, body=b"z" * (8 * 1024))
        with pytest.raises(rc.StreamConsumedError, match="max_filesize"):
            _ = response.content
    # A larger request-level cap overrides the session's.
    with rc.Session(max_filesize="1K") as session:
        response = session.post(f"{server.base}/echo", stream=True,
                                body=b"z" * (8 * 1024), max_filesize="10K")
        assert len(response.content) > 0


def test_curl_mime_multipart_uses_libcurl_s_boundary(server):
    """curl_cffi's `multipart=` is libcurl's object; its boundary is libcurl's."""
    import re

    form = rc.CurlMime()
    form.addpart("field", data=b"value")
    body = rc.post(f"{server.base}/echo", multipart=form).json()["body"]
    first = body.split("\r\n", 1)[0]
    # `--` + 24 dashes + 22 random characters (measured from curl_cffi).
    assert len(first) == 48 and first.startswith("-" * 26), first
    assert len(first) - len(first.lstrip("-")) == 26
    assert not re.search(r"webkitformboundary|geckoformboundary", body)


def test_a_files_form_keeps_the_browser_boundary(server):
    """`files=` is this package's own extension; it keeps the preset's shape."""
    body = rc.post(f"{server.base}/echo",
                   files={"f": ("a.txt", b"hi", "text/plain")}).json()["body"]
    assert "webkitformboundary" in body


@pytest.mark.parametrize("data,expected", [
    ({"a": "1"}, "application/x-www-form-urlencoded"),
    ("raw", "application/octet-stream"),
    (b"raw", "application/octet-stream"),
])
def test_data_shapes_keep_curl_s_content_type(server, data, expected):
    echo = rc.post(f"{server.base}/echo", data=data).json()
    assert echo["headers"]["content-type"] == expected


def test_data_bytesio_is_read_and_keeps_curl_s_form_type(server):
    import io

    echo = rc.post(f"{server.base}/echo", data=io.BytesIO(b"raw")).json()
    assert echo["body"] == "raw"
    assert echo["headers"]["content-type"] == "application/x-www-form-urlencoded"


def test_a_none_header_value_removes_the_preset_header(server):
    """curl_cffi's `headers={"Accept": None}` drops that header."""
    echo = rc.get(f"{server.base}/echo", impersonate="chrome146",
                  headers={"accept": None}).json()["headers"]
    assert "accept" not in echo
    # A non-None value still replaces; a normal head is in the map.
    echo = rc.get(f"{server.base}/echo", impersonate="chrome146",
                  headers={"accept": "text/x"}).json()["headers"]
    assert echo["accept"] == "text/x"


def test_iter_lines_then_content_does_not_hang(server):
    """`iter_lines` drains the transfer; a later `content` must not block."""
    with rc.Session() as session:
        response = session.get(f"{server.base}/multi-line", stream=True)
        assert list(response.iter_lines()) == [b"first", b"second"]
        # The body was already handed out; `content` shows it, not an empty
        # buffer, and returns at once (no queue wait).
        assert response.content == b"first\nsecond\n"
        assert response._stream_reader is None


def test_a_partial_iter_then_content_collects_the_rest(server):
    with rc.Session() as session:
        response = session.get(f"{server.base}/index.html", stream=True)
        first = b"".join(response.iter_content(4))
        assert first == b"hello from requests-core"
        assert response.content == first


def test_json_body_is_compact(server):
    """curl_cffi serialises with separators=(",", ":")."""
    body = rc.post(f"{server.base}/echo", json={"a": [1, 2], "b": {"x": 1}}).json()["body"]
    assert body == '{"a":[1,2],"b":{"x":1}}'


def test_params_true_is_json_encoded(server):
    response = rc.get(f"{server.base}/echo", params={"b": True, "l": [1, 2]})
    assert response.url.endswith("?b=true&l=1&l=2")


@pytest.mark.parametrize("base_path,relative,expected", [
    ("/api?token=1", "x", "/x"),
    ("/api/", "x", "/api/x"),
    ("/api", "/x", "/x"),
    ("/", "x", "/x"),
])
def test_base_url_uses_urljoin(server, base_path, relative, expected):
    with rc.Session(base_url=f"{server.base}{base_path}") as session:
        assert session.get(relative).url.endswith(expected)


def test_repeated_response_headers_keep_both_readings(server):
    """`get` joins repeated names; `get_list` and `raw` keep them apart."""
    headers = rc.get(f"{server.base}/multi-header").headers
    assert headers.get("x-multi") == "first, second"
    assert headers.get_list("x-multi") == ["first", "second"]
    assert headers.raw.count((b"x-multi", b"first")) == 1
    # Two Set-Cookie lines stay two lines.
    assert len(rc.get(f"{server.base}/cookie").headers.get_list("set-cookie")) == 2


def test_setting_a_repeated_header_replaces_all_entries():
    headers = rc.Headers([("A", "1"), ("A", "2")])
    headers["A"] = "9"
    assert dict(headers.items()) == {"a": "9"}
    assert headers.raw == [(b"A", b"9")]


def test_a_single_null_header_value_reads_as_none():
    assert rc.Headers({"A": None}).get("A") is None
    # Mixed null and real values join the way curl_cffi spells it.
    assert rc.Headers([("A", "1"), ("A", None)]).get("A") == "1, None"


def test_headers_repr_matches_curl_cffi():
    assert repr(rc.Headers({"A": "1"})) == "Headers({'A': '1'})"
    assert repr(rc.Headers([("A", "1"), ("A", "2")])) == "Headers([('A', '1'), ('A', '2')])"
    # Sensitive values are hidden.
    assert repr(rc.Headers({"Authorization": "secret"})) == "Headers({'Authorization': '[secure]'})"


def test_the_default_accept_encoding_replaces_the_preset_s(server):
    """curl_cffi's default is "gzip, deflate, br"; Chrome's preset also says
    zstd, so the default has to be sent rather than left to the preset."""
    echo = rc.get(f"{server.base}/echo").json()["headers"]
    assert echo["accept-encoding"] == "gzip, deflate, br"
    echo = rc.get(f"{server.base}/echo", accept_encoding="gzip").json()["headers"]
    assert echo["accept-encoding"] == "gzip"


def test_cookies_are_listed_in_libcurl_s_order(server):
    """libcurl's jar is last-in first-out, so the header is reversed."""
    echo = rc.get(f"{server.base}/echo", cookies={"a": "1", "b": "2", "c": "3"}).json()
    assert echo["headers"]["cookie"] == "c=3; b=2; a=1"


def test_accept_encoding_follows_the_preset_rules(server):
    """curl_cffi: preset's own value when impersonate= (without dh=False);
    the function default otherwise."""
    echo = rc.get(f"{server.base}/echo").json()["headers"]
    assert echo["accept-encoding"] == "gzip, deflate, br"
    echo = rc.get(f"{server.base}/echo", impersonate="chrome146").json()["headers"]
    assert echo["accept-encoding"] == "gzip, deflate, br, zstd"
    echo = rc.get(f"{server.base}/echo", impersonate="chrome146", default_headers=False).json()["headers"]
    assert echo["accept-encoding"] == "gzip, deflate, br"


def test_a_local_file_part_gets_a_guessed_content_type(tmp_path, server):
    target = tmp_path / "note.txt"
    target.write_bytes(b"hello")
    form = rc.CurlMime()
    form.addpart("f", local_path=str(target))
    body = rc.post(f"{server.base}/echo", multipart=form).json()["body"]
    assert "Content-Type: text/plain" in body
    assert 'filename="note.txt"' in body


@pytest.mark.parametrize("kwargs,body", [
    ({"json": {"a": 1}}, b'{"a":1}'),
    ({"data": {"a": "1"}}, b"a=1"),
    ({"body": "raw"}, b"raw"),
])
def test_response_request_body_is_the_sent_bytes(server, kwargs, body):
    assert rc.post(f"{server.base}/echo", **kwargs).request.body == body


def test_response_request_body_is_none_without_a_body(server):
    assert rc.get(f"{server.base}/echo").request.body is None


def test_cookie_attributes_survive_into_the_session_jar(server):
    """HttpOnly, Secure and expiry must not be dropped when folding a
    response's cookies into the session jar."""
    with rc.Session() as session:
        session.get(f"{server.base}/cookie-attrs")
    sid = session.cookies.attributes("sid")
    theme = session.cookies.attributes("theme")
    assert sid["HttpOnly"] is True
    assert theme["Secure"] is True
    assert theme["Expires"]


def test_request_takes_curl_cffi_s_positional_parameters(server):
    """curl_cffi's first 34 parameters are positional-or-keyword."""
    import inspect

    theirs = inspect.signature(curl.Session.request).parameters
    ours = inspect.signature(rc.Session.request).parameters
    theirs_list = [n for n in theirs if n != "self"]
    assert [n for n in ours if n != "self"][:len(theirs_list)] == theirs_list
    for name in theirs_list:
        assert ours[name].kind is theirs[name].kind, name
    # A positional `params` call works, as it does in curl_cffi.
    with rc.Session() as session:
        assert session.request("GET", f"{server.base}/index.html", {"a": "1"}).url.endswith("a=1")


def test_async_request_takes_curl_cffi_s_positional_parameters(server):
    import asyncio
    import inspect as _inspect

    theirs = _inspect.signature(curl.AsyncSession.request).parameters
    ours = _inspect.signature(rc.AsyncSession.request).parameters
    for name in [n for n in theirs if n != "self"]:
        assert name in ours and ours[name].kind is theirs[name].kind, name

    async def go():
        async with rc.AsyncSession() as session:
            response = await session.request("GET", f"{server.base}/index.html", {"a": "1"})
            assert response.url.endswith("a=1")

    asyncio.run(go())


def test_session_options_is_the_http_verb(server):
    """curl_cffi's `Session.options` sends OPTIONS; the handle report is
    `handle_options()`."""
    import inspect

    theirs = inspect.signature(curl.Session.options).parameters
    ours = inspect.signature(rc.Session.options).parameters
    assert list(ours) == list(theirs)
    assert rc.options(f"{server.base}/echo").status_code == 200
    with rc.Session() as session:
        assert session.options(f"{server.base}/echo").status_code == 200
        assert isinstance(session.handle_options(), dict)


def test_async_ws_connect_signature_matches_curl_cffi():
    import inspect

    theirs = inspect.signature(curl.AsyncSession.ws_connect).parameters
    ours = inspect.signature(rc.AsyncSession.ws_connect).parameters
    assert list(ours) == list(theirs)


def test_session_cookie_deletion_reaches_the_engine_jar(server):
    """A deletion on `session.cookies` must also shrink the engine's jar."""
    with rc.Session() as session:
        session.get(f"{server.base}/cookie")
        assert {c["name"] for c in session.cookie_jar()} == {"sid", "theme"}
        session.cookies.delete("sid")
        assert {c["name"] for c in session.cookie_jar()} == {"theme"}
        echo = session.get(f"{server.base}/echo").json()["headers"]
        assert "sid" not in (echo.get("cookie") or "")


def test_session_cookie_set_reaches_the_engine_jar(server):
    with rc.Session() as session:
        session.cookies.set("added", "1", domain="127.0.0.1", path="/")
        names = {c["name"] for c in session.cookie_jar()}
        assert "added" in names


def test_replacing_session_cookies_replaces_the_engine_jar_too(server):
    with rc.Session() as session:
        session.get(f"{server.base}/cookie")          # jar now has sid + theme
        session.cookies = {"fresh": "1"}
        assert {c["name"] for c in session.cookie_jar()} == {"fresh"}
        echo = session.get(f"{server.base}/echo").json()["headers"]
        assert "sid" not in (echo.get("cookie") or "")


def test_low_level_objects_curl_cffi_exports():
    """`Curl`, `AsyncCurl`, `ffi` and `CurlError` exist at package level."""
    assert rc.CurlError is not None
    assert issubclass(rc.CurlError, OSError)
    assert issubclass(rc.RequestException, rc.CurlError)
    assert isinstance(rc.ffi, object) and hasattr(rc.ffi, "new")
    assert rc.AsyncCurl is not None
    with rc.Session() as session:
        assert isinstance(session.curl, rc.Curl)


def test_every_exception_descends_from_oserror(server):
    from requests_core import _exceptions

    for name in dir(_exceptions):
        value = getattr(_exceptions, name)
        if isinstance(value, type) and issubclass(value, _exceptions.RequestException):
            assert issubclass(value, OSError), name


def test_every_curl_cffi_symbol_exists_at_every_level():
    """The whole public surface, module by module: curl_cffi exports a name ->
    this package has it (typing/stdlib re-exports excluded)."""
    import importlib
    import typing

    noise = set(dir(typing)) | {
        "annotations", "os", "sys", "time", "queue", "re", "json", "asyncio",
        "threading", "io", "struct", "warnings", "dataclasses", "enum", "functools",
        "random", "select", "urlparse", "partial", "final", "abstractmethod",
        "BytesIO", "ThreadPoolExecutor", "timedelta", "suppress", "contextmanager",
        "asynccontextmanager", "dataclass", "Future", "IntEnum", "Enum", "R",
        "dumps", "uniform", "field", "loads", "argparse", "SimpleCookie", "Path",
        "Any", "Callable", "WeakKeyDictionary", "WeakMethod", "OrderedDict",
    }
    pairs = [
        ("curl_cffi", "requests_core"), ("curl_cffi.requests", "requests_core"),
        ("curl_cffi.curl", "requests_core.curl"), ("curl_cffi.const", "requests_core._const"),
        ("curl_cffi.requests.session", "requests_core.session"),
        ("curl_cffi.requests.cookies", "requests_core.cookies"),
        ("curl_cffi.requests.headers", "requests_core.headers"),
        ("curl_cffi.requests.models", "requests_core.models"),
        ("curl_cffi.requests.utils", "requests_core.utils"),
        ("curl_cffi.requests.exceptions", "requests_core.exceptions"),
        ("curl_cffi.requests.errors", "requests_core.errors"),
        ("curl_cffi.requests.websockets", "requests_core.websockets"),
        ("curl_cffi.requests.impersonate", "requests_core.impersonate"),
        ("curl_cffi.cli", "requests_core.cli"), ("curl_cffi.utils", "requests_core.utils"),
        ("curl_cffi.aio", "requests_core.aio"),
    ]
    problems = []
    for theirs_name, ours_name in pairs:
        theirs = importlib.import_module(theirs_name)
        ours = importlib.import_module(ours_name)
        for name in {n for n in dir(theirs) if not n.startswith("_") and n not in noise}:
            if inspect.ismodule(getattr(theirs, name, None)):
                continue
            if not hasattr(ours, name):
                problems.append(f"{theirs_name}.{name}")
    assert problems == [], problems


def test_every_curl_cffi_method_and_parameter_exists():
    """No method is missing and no parameter curl_cffi declares is absent."""
    problems = []
    for cls_name in ("Session", "AsyncSession", "WebSocket", "AsyncWebSocket",
                     "Cookies", "Headers", "Response"):
        theirs = getattr(curl, cls_name)
        ours = getattr(rc, cls_name)
        for method in (m for m in dir(theirs) if not m.startswith("_")):
            if not hasattr(ours, method):
                problems.append(f"{cls_name}.{method} missing")
                continue
            their_fn, our_fn = getattr(theirs, method), getattr(ours, method)
            if not (callable(their_fn) and callable(our_fn)):
                continue
            try:
                lost = [n for n in inspect.signature(their_fn).parameters
                        if n not in inspect.signature(our_fn).parameters]
            except (ValueError, TypeError):
                continue
            if lost:
                problems.append(f"{cls_name}.{method} lost {lost}")
    assert problems == [], problems


def test_curl_object_is_usable_as_curl_cffi_s(server):
    """`Curl` can be built, passed as `Session(curl=...)`, and introspected."""
    curl_obj = rc.Curl()
    assert isinstance(curl_obj.version(), bytes)
    curl_obj.setopt(rc.CurlOpt.URL, "http://example.com/")
    assert isinstance(curl_obj.duphandle(), rc.Curl)
    with rc.Session(curl=curl_obj) as session:
        assert session.get(f"{server.base}/index.html").status_code == 200


def test_async_curl_bookkeeping_round_trips():
    async_curl = rc.AsyncCurl()
    handle_key = async_curl.add_handle(rc.Curl())
    assert isinstance(handle_key, int)
    async_curl.remove_handle(handle_key)
    async_curl.close()


def test_ffi_compat_object_allocates_and_casts():
    buffer = rc.ffi.new("char[]", 8)
    assert rc.ffi.cast("void *", buffer) is not None
    assert rc.ffi.typeof(buffer) == "void *"


def test_cli_helpers_match_curl_cffi(server):
    assert rc.cli.process_url(":8080") == "http://localhost:8080"
    assert rc.cli.process_url("example.com") == "https://example.com"
    parsed = rc.cli.parse_request_items(["Header:X-A=1", "Query:q=2"])
    assert parsed.headers == {"X-A": "1"} and parsed.query_params == [("q", "2")]
    assert rc.cli.SUPPORTED_METHODS >= {"GET", "POST", "PUT", "PATCH", "DELETE"}
    assert len(rc.cli.parse_http_file("GET https://x/\nX-A: 1\n")) == 1


# -- where this package goes beyond curl_cffi --------------------------------

def test_response_is_picklable(server):
    """curl_cffi's Response cannot be pickled (its curl handle is cffi data);
    this one round-trips with every field intact."""
    import pickle

    original = rc.get(f"{server.base}/cookie")
    restored = pickle.loads(pickle.dumps(original))
    assert restored.status_code == original.status_code
    assert restored.text == original.text
    assert restored.content == original.content
    assert restored.headers.get("content-type") == original.headers.get("content-type")
    assert dict(restored.cookies.items()) == dict(original.cookies.items())
    assert restored.request.method == original.request.method


def test_response_is_deepcopyable(server):
    import copy

    original = rc.get(f"{server.base}/index.html")
    clone = copy.deepcopy(original)
    assert clone.status_code == 200 and clone.text == original.text


def test_cookies_round_trip_through_pickle():
    import pickle

    jar = rc.Cookies({"a": "1"})
    jar.set("b", "2", domain="example.com", path="/x", secure=True)
    restored = pickle.loads(pickle.dumps(jar))
    assert restored.get_dict() == {"a": "1", "b": "2"}
    assert restored.attributes("b")["Secure"] is True
    assert restored.attributes("b")["Domain"] == "example.com"


def test_stream_honours_chunk_size(server):
    """curl_cffi warns that chunk_size is ignored and yields one slice; the
    engine's chunk callback lets this package cut exactly."""
    with rc.Session() as session:
        response = session.get(f"{server.base}/index.html", stream=True)
        sizes = [len(piece) for piece in response.iter_content(4)]
    assert sizes == [4] * 6, sizes


def test_concurrent_async_requests_skip_the_thread_pool(server):
    """ABI 5's job path runs each request on the engine's own thread."""
    import asyncio

    async def go():
        async with rc.AsyncSession(max_clients=8) as session:
            responses = await asyncio.gather(
                *[session.get(f"{server.base}/index.html") for _ in range(40)])
            return sum(r.status_code == 200 for r in responses)

    assert asyncio.run(go()) == 40


def test_an_explicit_authorization_header_beats_auth(server):
    """curl_cffi sets CURLOPT_HTTPHEADER after CURLOPT_USERPWD, so a header
    the caller passed wins over `auth=`."""
    echo = rc.get(f"{server.base}/echo", auth=("u", "p"),
                  headers={"Authorization": "Bearer x"}).json()["headers"]
    assert echo["authorization"] == "Bearer x"
    echo = rc.get(f"{server.base}/echo", auth=("u", "p")).json()["headers"]
    assert echo["authorization"] == "Basic dTpw"


def test_per_request_cookies_join_the_session_jar(server):
    """curl_cffi merges a request's own cookies into the session jar, so they
    persist; a same-named request cookie replaces the jar's value."""
    with rc.Session() as session:
        session.get(f"{server.base}/cookie")
        echo = session.get(f"{server.base}/echo", cookies={"a": "1"}).json()["headers"]
        assert dict(pair.split("=") for pair in echo["cookie"].split("; ")) == {
            "theme": "dark", "sid": "abc123", "a": "1"}
        echo = session.get(f"{server.base}/echo", cookies={"sid": "NEW"}).json()["headers"]
        names = dict(pair.split("=") for pair in echo["cookie"].split("; "))
        assert names["sid"] == "NEW" and names["a"] == "1"
        assert session.cookies.get("sid") == "NEW"


def test_json_decode_error_carries_position(server):
    """curl_cffi raises a decoder error with pos/lineno/colno; so does this."""
    with pytest.raises(rc.JSONDecodeError) as caught:
        rc.get(f"{server.base}/index.html").json()
    error = caught.value
    assert isinstance(error, ValueError)
    assert error.pos >= 0 and error.lineno >= 1 and error.colno >= 1


def test_raw_is_none_until_streamed(server):
    """curl_cffi's Response.raw is None on a buffered response."""
    assert rc.get(f"{server.base}/index.html").raw is None


def test_assigning_encoding_re_decodes_text(server):
    """The engine decodes UTF-8 already; setting `encoding` re-decodes the bytes."""
    response = rc.get(f"{server.base}/index.html")
    response.encoding = "utf-16"
    # Bytes reinterpreted as UTF-16 give different characters than the
    # engine's UTF-8 rendering — proof the body was re-decoded.
    assert response.text != "hello from requests-core"
    assert response.content == b"hello from requests-core"


def test_an_unknown_request_level_preset_is_impersonate_error(server):
    """curl_cffi raises ImpersonateError, not a generic RequestException."""
    with pytest.raises(rc.ImpersonateError, match="chrome99999"):
        rc.get(f"{server.base}/index.html", impersonate="chrome99999")


def test_a_non_string_header_is_refused(server):
    """curl_cffi raises AttributeError from .encode(); the message here names
    the header, and the value must be str/bytes/int."""
    with pytest.raises(rc.InvalidHeader, match="must be str or bytes"):
        rc.get(f"{server.base}/index.html", headers={1: "x"})
    with pytest.raises(rc.InvalidHeader, match="must be str, bytes or int"):
        rc.get(f"{server.base}/index.html", headers={"X": [1, 2]})
    # None still means "remove this header", and int is encoded.
    assert rc.get(f"{server.base}/echo", headers={"X": 1}).json()["headers"]["x"] == "1"


def test_json_serialisation_failure_is_a_value_error(server):
    """curl_cffi raises a plain ValueError when json.dumps fails (a circular
    body); ours carries the same ValueError ancestry and a named message."""
    body: dict = {}
    body["self"] = body
    with pytest.raises(ValueError, match="could not be serialised"):
        rc.post(f"{server.base}/echo", json=body)


def test_data_rejects_an_unsupported_type(server):
    with pytest.raises(TypeError, match="data must be dict/list/tuple"):
        rc.post(f"{server.base}/echo", data=123)


# -- every way a curl_cffi user writes the same thing -------------------------

def test_session_default_attribute_shapes_match_curl_cffi():
    """`params` is None and `proxies` is {} by default, as curl_cffi's are."""
    with rc.Session() as session:
        assert session.params is None
        assert session.proxies == {}
        assert session.headers == rc.Headers()
        assert type(session.retry).__name__ == "RetryStrategy"
        assert session.max_redirects == 30 and session.timeout == 30
        assert session.curl_infos == [] and session.curl_options == {}


@pytest.mark.parametrize("how", ["ctor", "assign", "setitem", "update", "jar"])
def test_every_way_to_seed_cookies(server, how):
    """curl_cffi accepts a dict, a CookieJar, assignment and item writes; each
    must reach the request."""
    import http.cookiejar as cj

    with rc.Session() as session:
        if how == "ctor":
            session.cookies.update({"a": "1"})
        elif how == "assign":
            session.cookies = {"a": "1"}
        elif how == "setitem":
            session.cookies["a"] = "1"
        elif how == "update":
            session.cookies.update({"a": "1"})
        else:
            jar = cj.CookieJar()
            jar.set_cookie(cj.Cookie(0, "a", "1", None, False, "", False, False, "/",
                                     True, False, None, True, None, None, {}, False))
            session.cookies = jar
        echo = session.get(f"{server.base}/echo").json()["headers"]
        assert echo["cookie"] == "a=1"


@pytest.mark.parametrize("headers", [
    {"X-H": "1"},
    rc.Headers({"X-H": "1"}),
    [("X-H", "1")],
])
def test_every_way_to_pass_headers(server, headers):
    with rc.Session() as session:
        echo = session.get(f"{server.base}/echo", headers=headers).json()["headers"]
    assert echo["x-h"] == "1"


def test_every_way_to_send_a_stream(server):
    """`with session.stream(...)`, `get(stream=True)` and `request(stream=True)`
    all work, as in curl_cffi."""
    with rc.Session() as session:
        with session.stream("GET", f"{server.base}/index.html") as response:
            assert response.status_code == 200
        response = session.get(f"{server.base}/index.html", stream=True)
        assert response.status_code == 200
        assert session.request("GET", f"{server.base}/index.html", stream=True).status_code == 200


@pytest.mark.parametrize("form", ["string", "enum", "session_level"])
def test_every_way_to_name_a_preset(server, form):
    with rc.Session() as session:
        if form == "string":
            echo = rc.get(f"{server.base}/echo", impersonate="chrome146").json()["headers"]
        elif form == "enum":
            echo = rc.get(f"{server.base}/echo", impersonate=rc.BrowserType.chrome146).json()["headers"]
        else:
            session.impersonate = "chrome146"
            echo = session.get(f"{server.base}/echo").json()["headers"]
    assert "Chrome/146" in echo["user-agent"]


def test_every_request_keyword_passes_through_the_verbs(server):
    """All 34 curl_cffi request keywords reach `session.get()` (no TypeError)."""
    import inspect

    theirs = [p for p in inspect.signature(curl.Session.request).parameters
              if p not in ("self", "method", "url")]
    with rc.Session() as session:
        for name in theirs:
            try:
                session.get(f"{server.base}/index.html", **{name: None})
            except TypeError as error:
                assert name not in str(error), f"{name} rejected: {error}"
            except Exception:  # noqa: BLE001 - a bad value may raise; only TypeError counts
                pass


# -- the httpie-style CLI (curl_cffi's curl-cffi <verb>) ----------------------

def _run_cli(argv, monkeypatch):
    import io
    import sys
    import contextlib

    from requests_core import cli

    monkeypatch.setattr(sys, "argv", ["requests-core", *argv])
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            cli.main()
        except SystemExit:
            pass
    return out.getvalue(), err.getvalue()


def test_cli_verbs_and_items(server, monkeypatch):
    import json

    out, _ = _run_cli(["get", f"{server.base}/index.html"], monkeypatch)
    assert out.strip() == "hello from requests-core"
    echo = json.loads(_run_cli(["post", f"{server.base}/echo", "a=1"], monkeypatch)[0])
    assert echo["body"] == '{"a":"1"}'
    echo = json.loads(_run_cli(["post", f"{server.base}/echo", "--form", "a=1"], monkeypatch)[0])
    assert echo["headers"]["content-type"] == "application/x-www-form-urlencoded"
    echo = json.loads(_run_cli(["get", f"{server.base}/echo", "X-Test:yes"], monkeypatch)[0])
    assert echo["headers"]["x-test"] == "yes"
    echo = json.loads(_run_cli(["get", f"{server.base}/echo", "q==5"], monkeypatch)[0])
    assert echo["path"] == "/echo?q=5"
    echo = json.loads(_run_cli(["get", f"{server.base}/echo", "+c=9"], monkeypatch)[0])
    assert echo["headers"]["cookie"] == "c=9"


def test_cli_doctor_and_run(server, monkeypatch, tmp_path):
    out, _ = _run_cli(["doctor"], monkeypatch)
    assert "ABI" in out
    file = tmp_path / "req.http"
    file.write_text(f"GET {server.base}/index.html\n")
    out, _ = _run_cli(["run", str(file)], monkeypatch)
    assert "hello from requests-core" in out


def test_cli_process_url_and_parsing():
    from requests_core import cli

    assert cli.process_url(":8080") == "http://localhost:8080"
    assert cli.process_url("example.com") == "https://example.com"
    parsed = cli.parse_request_items(["Header:X-A=1", "Query:q=2"])
    assert parsed.headers == {"X-A": "1"} and parsed.query_params == [("q", "2")]


def test_session_executor_is_a_thread_pool(server):
    with rc.Session() as session:
        assert type(session.executor).__name__ == "ThreadPoolExecutor"
        assert session.executor.submit(lambda: 7).result() == 7


def test_exception_inheritance_matches_curl_cffi():
    """The two that matter: `except HTTPError` must catch IncompleteRead, and
    `except InvalidURL` must catch InvalidProxyURL."""
    assert issubclass(rc.IncompleteRead, rc.HTTPError)
    assert issubclass(rc.InvalidProxyURL, rc.InvalidURL)
    # Every request error still descends from OSError through CurlError.
    for name in dir(rc.exceptions):
        value = getattr(rc.exceptions, name)
        if isinstance(value, type) and issubclass(value, rc.RequestException):
            assert issubclass(value, OSError), name


def test_const_submodule_and_aio_module_match():
    """`requests_core.const` and `requests_core.aio` exist with curl_cffi's names."""
    import requests_core.aio as aio
    import requests_core.const as const

    for enum_name in ("CurlOpt", "CurlInfo", "CurlMOpt", "CurlFollow",
                      "CurlHttpVersion", "CurlSslVersion", "CurlECode",
                      "CurlWsFlag", "CurlIpResolve"):
        theirs = getattr(__import__("curl_cffi.const", fromlist=[enum_name]), enum_name)
        ours = getattr(const, enum_name)
        assert {n: m.value for n, m in theirs.__members__.items()} == \
               {n: m.value for n, m in ours.__members__.items()}, enum_name
    assert aio.CURL_POLL_INOUT == 3 and aio.CURL_CSELECT_ERR == 4
    assert aio.CURL_SOCKET_BAD == -1 and aio.CURL_SOCKET_TIMEOUT == -1
    assert aio.socket_function(None, 0, 0, None, None) == 0


def test_an_invalid_header_name_is_dropped_not_fatal(server):
    """curl_cffi sends the request anyway (200) with the bad header omitted;
    failing the whole call would be worse."""
    with pytest.warns(rc.CurlCffiWarning, match="X A"):
        response = rc.get(f"{server.base}/echo", headers={"X A": "1", "X-Good": "1"})
    assert response.status_code == 200
    echoed = response.json()["headers"]
    assert "x a" not in echoed
    assert echoed["x-good"] == "1"


def test_a_header_value_with_a_newline_is_refused(server):
    """Splitting a value into extra headers is injection; curl_cffi accepts it,
    this refuses it."""
    with pytest.raises(rc.InvalidHeader, match="newline"):
        rc.get(f"{server.base}/echo", headers={"X": "a\r\nY: b"})


def test_response_cookies_come_from_set_cookie_alone(server):
    """curl_cffi parses Response.cookies from Set-Cookie, so a plain
    `Set-Cookie: sid=...` has an empty domain even though the session jar's
    copy records the host."""
    with rc.Session() as session:
        response = session.get(f"{server.base}/cookie")
    assert all(cookie.domain == "" for cookie in response.cookies.jar)
    assert session.cookies.get("sid") == "abc123"


def test_a_requests_own_cookie_persists_in_the_session_jar(server):
    """curl_cffi's `update_cookies_from_curl` merges the request's cookies
    back into the session, so the next request sends them."""
    with rc.Session() as session:
        session.get(f"{server.base}/echo", cookies={"z": "9"})
        assert session.cookies.get("z") == "9"
        echoed = session.get(f"{server.base}/echo").json()["headers"]
        assert echoed["cookie"] == "z=9"


def test_interface_accepts_an_ip_like_curl_opt_interface(server):
    """libcurl's CURLOPT_INTERFACE takes an IP; the engine binds a name, so
    `127.0.0.1` is resolved to `lo` first."""
    for value in ("127.0.0.1", "lo"):
        with rc.Session(interface=value) as session:
            assert session.get(f"{server.base}/index.html").status_code == 200


def test_a_missing_cert_is_ignored_for_plain_http(server):
    """curl_cffi reads `cert` only when TLS needs it; a plain-http request with
    a bogus path still succeeds."""
    assert rc.get(f"{server.base}/index.html", cert=("/nope", "/nope2")).status_code == 200


def test_headers_iterate_lowercased_but_keep_case_in_raw():
    """curl_cffi's Headers iterate lowercased; `.raw`/`.multi_items()` keep the
    original spelling."""
    headers = rc.Headers({"X-Custom": "1", "ACCEPT": "text/html"})
    assert list(headers) == ["x-custom", "accept"]
    assert list(headers.items()) == [("x-custom", "1"), ("accept", "text/html")]
    assert headers.raw == [(b"X-Custom", b"1"), (b"ACCEPT", b"text/html")]
    assert headers.multi_items() == [("X-Custom", "1"), ("ACCEPT", "text/html")]


def test_response_request_headers_is_a_headers(server):
    """curl_cffi's Request.headers is a Headers, not a dict."""
    request = rc.get(f"{server.base}/echo", headers={"X-T": "1"}).request
    assert isinstance(request.headers, rc.Headers)
    assert request.headers.get("x-t") == "1"


def test_raise_for_status_raises_curls_http_error(server):
    """curl_cffi raises HTTPError itself; the class name must match."""
    with pytest.raises(rc.HTTPError) as caught:
        rc.get(f"{server.base}/status/404").raise_for_status()
    assert type(caught.value).__name__ == "HTTPError"
    assert caught.value.response.status_code == 404


def test_binary_body_text_uses_replacement_characters(server):
    """curl_cffi decodes with errors="replace" instead of raising."""
    from tests.server import BINARY

    response = rc.get(f"{server.base}/binary")
    assert response.content == BINARY
    assert "�" in response.text
