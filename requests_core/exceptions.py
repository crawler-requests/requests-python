"""`requests_core.exceptions`: the error classes (public submodule name).

Exports the same names curl_cffi's `requests.exceptions` does, so a caller
migrating catches exactly the same classes.
"""
from . import _exceptions as _source

__all__ = [n for n in dir(_source) if n[0].isupper() and n not in ("Literal", "Union")]

globals().update({n: getattr(_source, n) for n in __all__})
# The lowercase helpers the package relied on before this module existed.
advice = _source.advice
from_engine = _source.from_engine


def code2error(code: int, msg: str = "") -> type:
    """curl_cffi's ``code2error``: the exception class for a curl error code."""
    mapping = {3: InvalidURL, 6: DNSError, 7: ConnectionError, 28: Timeout,
               35: SSLError, 47: TooManyRedirects, 56: ProxyError, 60: SSLError}
    return mapping.get(int(code), RequestException)
