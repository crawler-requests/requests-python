"""`requests_core.errors`: alias of `exceptions` (curl_cffi has both)."""
from . import exceptions as _source

__all__ = [name for name in dir(_source) if name[0].isupper()]

globals().update({name: getattr(_source, name) for name in __all__})
