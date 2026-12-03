"""`requests_core.exceptions`: the error classes (public submodule name).

Exports the same names curl_cffi's `requests.exceptions` does, so a caller
migrating catches exactly the same classes.
"""
from . import _exceptions as _source

__all__ = [n for n in dir(_source) if n[0].isupper() and n not in ("Literal", "Union")]

globals().update({n: getattr(_source, n) for n in __all__})
