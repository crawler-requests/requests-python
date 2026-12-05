"""The exception surface, named the way curl_cffi names it.

curl_cffi exports ``RequestException``, ``HTTPError``, ``Timeout``,
``ConnectTimeout``, ``ReadTimeout``, ``ConnectionError``, ``SSLError``,
``ProxyError``, ``TooManyRedirects``, ``InvalidURL``, ``MissingSchema``,
``RetryError``, ``SessionClosed``, ``ImpersonateError`` and a few more. A caller
migrating from curl_cffi catches those names, so they are provided here and
raised where the matching condition is known instead of one generic error.
"""
from typing import Any


class CurlError(OSError):
    """curl_cffi's ``CurlError``: the base every request error descends from.

    It subclasses ``OSError`` in curl_cffi as well, so a caller that catches
    ``OSError`` around an HTTP call keeps working here.
    """

    def __init__(self, message: str = "", code: Any = 0, *args: Any, **kwargs: Any) -> None:
        super().__init__(message, *args, **kwargs)
        self.code = code


class RciError(CurlError):
    """An operation the C ABI reported as ``{"error": "..."}``.

    The package's original error name; the typed errors below subclass it so
    ``except RciError`` still catches everything the engine reported. It is
    also a :class:`CurlError`, which is how curl_cffi's errors are rooted.
    """


class RequestException(RciError):
    """Base class for every error a request can raise."""


class HTTPError(RequestException):
    """A 4xx/5xx response, raised by :meth:`Response.raise_for_status`."""

    def __init__(self, message: str = "", code: int = 0, response=None) -> None:
        super().__init__(message)
        self.code = code
        self.response = response


class BinaryBodyError(ValueError):
    """A binary body was read as text without an encoding to decode it."""


class Timeout(RequestException):
    """The request timed out."""


class ConnectTimeout(Timeout):
    """Connection establishment timed out."""


class ReadTimeout(Timeout):
    """The transfer started but timed out while reading."""


class ConnectionError(RequestException):
    """The connection could not be established or was reset."""


class SSLError(ConnectionError):
    """The TLS handshake failed (a certificate or cipher problem)."""


class CertificateVerifyError(SSLError):
    """The server certificate could not be verified."""


class ProxyError(ConnectionError):
    """The proxy refused the connection."""


class DNSError(ConnectionError):
    """The host name could not be resolved."""


class TooManyRedirects(RequestException):
    """The redirect chain exceeded the limit."""


class InvalidURL(RequestException):
    """The URL is not valid."""


class MissingSchema(InvalidURL):
    """The URL has no scheme (``http://`` or ``https://``)."""


class URLRequired(InvalidURL):
    """No URL was given."""


class InvalidProxyURL(InvalidURL):
    """The proxy URL is malformed (an InvalidURL, as in curl_cffi)."""


class InvalidSchema(RequestException):
    """The URL scheme is not supported."""


class InvalidHeader(RequestException):
    """A header name or value is not acceptable.

    curl_cffi surfaces this as a bare ``AttributeError`` from ``.encode()``; the
    message here names the offending header instead. (It cannot also subclass
    ``AttributeError``: ``RequestException`` is an ``OSError`` and the two
    layouts conflict.)
    """


class RetryError(RequestException):
    """Every retry attempt failed."""


class TerminatedError(RequestException):
    """A request on this handle was stopped by :meth:`Session.terminate`."""


class SessionClosed(RequestException):
    """The session (or its handle) has been closed."""


class ImpersonateError(RequestException):
    """The requested fingerprint could not be applied."""


class CookieConflict(RequestException):
    """The cookie jar holds more than one cookie with that name."""


class ContentDecodingError(RequestException):
    """A body could not be decoded."""


class IncompleteRead(HTTPError):
    """The connection closed before the body was complete (an HTTPError, as in curl_cffi)."""


class ChunkedEncodingError(RequestException):
    """The chunked transfer encoding was malformed."""


class StreamConsumedError(RequestException):
    """The body was already read once."""


class UnrewindableBodyError(RequestException):
    """The body cannot be re-sent (a consumed stream)."""


class InvalidJSONError(RequestException):
    """A JSON body could not be built.

    ``JSONDecodeError`` below also subclasses ``ValueError`` (curl_cffi raises
    a ValueError for a body that cannot be serialised); the serialisation
    failure itself raises ``InvalidJSONError`` with a named message.
    """


class JSONDecodeError(InvalidJSONError, ValueError):
    """A response body could not be parsed as JSON (a ValueError, as curl_cffi's).

    Carries ``pos``/``lineno``/``colno`` like stdlib's and orjson's decoder
    errors, so code that reads the position keeps working.
    """

    def __init__(self, message: str = "", doc: str = "", pos: int = 0) -> None:
        super().__init__(message)
        self.msg = message
        self.doc = doc
        self.pos = pos
        self.lineno = doc.count("\n", 0, pos) + 1
        self.colno = pos - doc.rfind("\n", 0, pos)


class RequestsWarning(Warning):
    """Base class for the warnings this package emits."""


class CurlCffiWarning(RequestsWarning):
    """curl_cffi's warning class (subclasses its ``RequestsWarning``)."""


class EngineError(RequestException):
    """A low-level engine error (`CurlError` is curl_cffi's *base* class, so
    the "engine reported something" name lives here instead)."""


class InterfaceError(EngineError):
    """The outbound interface could not be bound."""


class RequestsDependencyWarning(RequestsWarning):
    """A dependency is missing or has an unexpected version."""


class FileModeWarning(RequestsWarning):
    """A file was opened in text mode where binary was expected."""

# curl_cffi exposes its numeric error table as ``CODE2ERROR`` at module level.
CODE2ERROR: dict[int, type[RequestException]] = {}


from ._const import CurlECode  # noqa: E402  (libcurl's numeric error ids)


_CURL_CODES = {
    "couldn't resolve host": (6, DNSError),
    "dns resolution": (6, DNSError),
    "connection refused": (7, ConnectionError),
    "timed out": (28, Timeout),
    "timeout": (28, Timeout),
    "certificate": (60, SSLError),
    "tls": (35, SSLError),
    "ssl": (35, SSLError),
    "proxy": (56, ProxyError),
    "too many redirects": (47, TooManyRedirects),
    "redirect": (47, TooManyRedirects),
    "relative url without a base": (3, InvalidURL),
    "unsupported scheme": (1, InvalidSchema),
    "uri scheme is not allowed": (1, InvalidSchema),
    "builder error for uri": (3, InvalidURL),
    "terminated": (42, TerminatedError),
    "websocket": (52, WebSocketError if False else RequestException),
    "http/3 is unavailable": (1, InvalidSchema),
}


def _tls_handshake_failed(url: str | None) -> bool:
    """Whether an https URL fails at the handshake rather than the connection.

    The engine reports both as ``client error (Connect)``. A second attempt
    with certificate verification off tells them apart: success there means
    the first failure was the certificate, a failure again means the socket
    never opened.
    """
    if not url or not url.lower().startswith("https"):
        return False
    try:
        import requests_core as _rc

        _rc.Session(verify=False, timeout=5, trust_env=False).request("GET", url)
        return True
    except Exception:
        return False


def classify(message: str, url: str | None = None) -> tuple[int, type[RequestException]]:
    """Map the engine's error text to curl scale's ``(code, exception class)``.

    The C ABI reports flat strings, so this reads the engine's own vocabulary
    (``Connect``, ``operation timed out``, ``certificate``, ...) and picks the
    curl error code and the same exception class curl_cffi would raise.
    """
    text = (message or "").lower()
    # A bad preset name is curl_cffi's ImpersonateError, not a transport error.
    if "unknown profile" in text or "impersonat" in text:
        return 0, ImpersonateError
    for needle, (code, cls) in _CURL_CODES.items():
        if needle in text:
            return code, cls
    if "connect" in text:
        if _looks_unresolvable(url):
            return (6, DNSError)
        if _tls_handshake_failed(url):
            return (60, SSLError)
        return (7, ConnectionError)
    return 1, RequestException


def _looks_unresolvable(url: str | None) -> bool:
    """Whether ``url``'s host fails to resolve locally.

    The engine reports a refused TCP connection and a failed DNS lookup with
    the same text, so the host is resolved here (a short timeout) only when
    the message says ``Connect``. A resolution failure is the answer; any
    answer at all means the fault was the connection.
    """
    import socket
    from urllib.parse import urlsplit

    if not url:
        return False
    host = urlsplit(url).hostname or ""
    if not host or host == "localhost" or host.replace(".", "").isdigit():
        return False
    try:
        socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True
    return False


_ADVICE = {
    ConnectionError: "check the host and port, or the proxy in use",
    DNSError: "check the host name (or your DNS / proxy resolution)",
    Timeout: "raise timeout= or use timeout=(connect, read)",
    SSLError: "the certificate is not trusted; pass verify=False only to debug",
    TooManyRedirects: "raise max_redirects= or inspect the redirect chain",
    MissingSchema: "pass a full URL such as https://example.com",
    InvalidSchema: "only http:// and https:// are supported",
    ImpersonateError: "pick a name from requests_core.profiles()",
    TerminatedError: "another thread called Session.terminate()",
}


def advice(error: BaseException) -> str:
    """A one-line "what to do" for an error, or "" when none applies.

    The most specific class wins, so an ``SSLError`` gets the certificate hint
    rather than its parent ``ConnectionError``'s.
    """
    candidates = [cls for cls in _ADVICE if isinstance(error, cls)]
    if not candidates:
        return ""
    cls = max(candidates, key=lambda c: len(c.__mro__))
    return _ADVICE[cls]


def from_engine(message: str, url: str | None = None) -> RequestException:
    """Build the typed exception an engine message stands for."""
    code, cls = classify(message, url)
    if cls is DNSError:
        text = f"Failed to resolve the host in {url or 'the URL'}: {message}"
    elif cls is ConnectionError:
        text = f"Failed to connect to {url or 'the host'}: {message}"
    elif cls is Timeout:
        text = f"Request timed out: {message}"
    elif cls is SSLError:
        text = f"TLS failed: {message}"
    elif cls is TooManyRedirects:
        text = f"Too many redirects: {message}"
    else:
        text = message
    error = cls(text)
    error.code = code
    error.engine_message = message
    if url is not None:
        error.url = url
    return error
