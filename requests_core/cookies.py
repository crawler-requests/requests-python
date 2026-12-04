"""`requests_core.cookies`: the Cookies container (curl_cffi's submodule name)."""
from http.cookiejar import Cookie, CookieJar

from ._cookies import Cookies, CookieTypes, CurlMorsel, _CUT_PORT as cut_port_re, _IPV4 as IPV4_RE
from ._exceptions import CookieConflict
from ._exceptions import RequestException as RequestsError

__all__ = ["Cookies", "CookieTypes", "Cookie", "CookieJar", "CurlMorsel", "CookieConflict",
           "RequestsError", "IPV4_RE", "cut_port_re"]
