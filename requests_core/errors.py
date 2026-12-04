"""`requests_core.errors`: curl_cffi's compatibility error names."""
from ._exceptions import CookieConflict, CurlError, SessionClosed
from ._exceptions import RequestException as RequestsError

__all__ = ["CurlError", "RequestsError", "CookieConflict", "SessionClosed"]
