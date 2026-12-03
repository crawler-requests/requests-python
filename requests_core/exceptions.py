"""`requests_core.exceptions`: the error classes (public submodule name)."""
from . import _exceptions as _source

__all__ = [n for n in dir(_source) if n[0].isupper()]

globals().update({n: getattr(_source, n) for n in __all__})
