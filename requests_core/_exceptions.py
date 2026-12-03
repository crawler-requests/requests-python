"""The exception surface, named the way curl_cffi names it.

curl_cffi exports ``RequestException``, ``HTTPError``, ``Timeout``,
``ConnectTimeout``, ``ReadTimeout``, ``ConnectionError``, ``SSLError``,
``ProxyError``, ``TooManyRedirects``, ``InvalidURL``, ``MissingSchema``,
``RetryError``, ``SessionClosed``, ``ImpersonateError`` and a few more. A caller
migrating from curl_cffi catches those names, so they are provided here and
raised where the matching condition is known instead of one generic error.
"""


class RciError(RuntimeError):
    """An operation the C ABI reported as ``{"error": "..."}``.

    The package's original error name; the typed errors below subclass it so
    ``except RciError`` still catches everything the engine reported.
    """


class RequestException(RciError):
    """Base class for every error a request can raise."""


class HTTPError(RequestException):
    """A 4xx/5xx response, raised by :meth:`Response.raise_for_status`."""

    def __init__(self, message: str = "", code: int = 0, response=None) -> None:
        super().__init__(message)
        self.code = code
        self.response = response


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


class InvalidProxyURL(RequestException):
    """The proxy URL is malformed."""


class InvalidSchema(RequestException):
    """The URL scheme is not supported."""


class InvalidHeader(RequestException):
    """A header name or value is not acceptable."""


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


class IncompleteRead(RequestException):
    """The connection closed before the body was complete."""


class ChunkedEncodingError(RequestException):
    """The chunked transfer encoding was malformed."""


class StreamConsumedError(RequestException):
    """The body was already read once."""


class UnrewindableBodyError(RequestException):
    """The body cannot be re-sent (a consumed stream)."""


class InvalidJSONError(RequestException):
    """A JSON body could not be built."""


class JSONDecodeError(InvalidJSONError):
    """A response body could not be parsed as JSON."""


class RequestsWarning(Warning):
    """Base class for the warnings this package emits."""


class CurlError(RequestException):
    """A low-level engine error (curl_cffi's ``CurlError`` name)."""


class InterfaceError(CurlError):
    """The outbound interface could not be bound."""


class RequestsDependencyWarning(RequestsWarning):
    """A dependency is missing or has an unexpected version."""


class FileModeWarning(RequestsWarning):
    """A file was opened in text mode where binary was expected."""

# curl_cffi exposes its numeric error table as ``CODE2ERROR`` at module level.
CODE2ERROR: dict[int, type[RequestException]] = {}


class CurlECode:
    """curl_cffi's numeric error-code constants (a placeholder table)."""

    OK = 0
    COULDNT_CONNECT = 7
    OPERATION_TIMEDOUT = 28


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
    "uri scheme is not allowed": (1, InvalidSchema),
    "builder error for uri": (3, InvalidURL),
    "terminated": (42, TerminatedError),
    "websocket": (52, WebSocketError if False else RequestException),
    "http/3 is unavailable": (1, InvalidSchema),
}


def classify(message: str, url: str | None = None) -> tuple[int, type[RequestException]]:
    """Map the engine's error text to curl scale's ``(code, exception class)``.

    The C ABI reports flat strings, so this reads the engine's own vocabulary
    (``Connect``, ``operation timed out``, ``certificate``, ...) and picks the
    curl error code and the same exception class curl_cffi would raise.
    """
    text = (message or "").lower()
    for needle, (code, cls) in _CURL_CODES.items():
        if needle in text:
            return code, cls
    if "connect" in text:
        return (6, DNSError) if _looks_unresolvable(url) else (7, ConnectionError)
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
