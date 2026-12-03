"""The exception surface, named the way curl_cffi names it.

curl_cffi exports ``RequestException``, ``HTTPError``, ``Timeout``,
``ConnectTimeout``, ``ReadTimeout``, ``ConnectionError``, ``SSLError``,
``ProxyError``, ``TooManyRedirects``, ``InvalidURL``, ``MissingSchema``,
``RetryError``, ``SessionClosed``, ``ImpersonateError`` and a few more. A caller
migrating from curl_cffi catches those names, so they are provided here and
raised where the matching condition is known instead of one generic error.
"""


class RequestException(RuntimeError):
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
