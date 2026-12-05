"""``requests_core.const``: curl_cffi's option/info/error constant enums.

The same names and the same libcurl numbers, so a caller that switches on
``CurlOpt``/``CurlInfo``/``CurlECode`` reads identical values.
"""
from ._const import (CurlECode, CurlFollow, CurlHttpVersion, CurlInfo, CurlIpResolve,
                     CurlMOpt, CurlOpt, CurlSslVersion, CurlWsFlag)

__all__ = ["CurlECode", "CurlFollow", "CurlHttpVersion", "CurlInfo", "CurlIpResolve",
           "CurlMOpt", "CurlOpt", "CurlSslVersion", "CurlWsFlag"]
