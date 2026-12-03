"""``Cookies``: curl_cffi's cookie container.

curl_cffi's ``Cookies`` is a dict-like of name -> value, with cookie-level
attributes kept alongside. Callers pass one to ``cookies=`` and read one back
from a response, so this is both a mapping and an attribute holder.
"""
from __future__ import annotations

from typing import Any, Iterator


class Cookies(dict):
    """A dict of cookie name -> value that also keeps each cookie's attributes.

    Attributes default to what the engine reports for a plain request cookie:
    ``Domain=""``, ``Path="/"``, ``Secure=False``, ``HttpOnly=False``,
    ``Expires=None``.
    """

    def __init__(self, data: Any = None) -> None:
        super().__init__()
        self._attrs: dict[str, dict[str, Any]] = {}
        if data is not None:
            self.update(data)

    # -- mapping mutation, keeping attributes in step ----------------------
    def set(self, name: str, value: str, domain: str = "", path: str = "/", secure: bool = False,
            http_only: bool = False, expires: Any = None) -> None:
        dict.__setitem__(self, name, value)
        self._attrs[name] = {"Domain": domain, "Path": path, "Secure": secure,
                             "HttpOnly": http_only, "Expires": expires}

    def attributes(self, name: str) -> dict[str, Any]:
        return self._attrs.get(name, {})

    def update(self, other: Any = None, **kwargs: str) -> None:  # type: ignore[override]
        if other is None:
            pairs: list[Any] = []
        elif isinstance(other, Cookies):
            pairs = list(other.raw_items())
        elif hasattr(other, "items"):
            pairs = list(other.items())
        else:
            pairs = list(other)
        for item in pairs:
            if isinstance(item, dict):
                self.set(item.get("Name", item.get("name", "")), item.get("Value", item.get("value", "")),
                         domain=item.get("Domain", ""), path=item.get("Path", "/"),
                         secure=bool(item.get("Secure", False)), http_only=bool(item.get("HttpOnly", False)),
                         expires=item.get("Expires"))
            else:
                name, value = item
                self.set(str(name), str(value))
        for name, value in kwargs.items():
            self.set(name, value)

    def raw_items(self) -> Iterator[tuple[str, Any]]:
        return iter(dict.items(self))

    def to_dict(self) -> dict[str, str]:
        return dict(dict.items(self))

    def copy(self) -> "Cookies":
        clone = Cookies()
        clone.update(self)
        return clone

    def __getattr__(self, name: str) -> Any:
        # `cookies.<name>` reads a cookie value, as curl_cffi's Cookies does.
        if name in ("_attrs",):
            raise AttributeError(name)
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc
