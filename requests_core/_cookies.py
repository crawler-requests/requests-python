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

    def __init__(self, cookies: Any = None) -> None:
        """``cookies`` may be a dict, a list of (name, value) pairs, another
        :class:`Cookies`, or a ``http.cookiejar.CookieJar``."""
        super().__init__()
        self._attrs: dict[str, dict[str, Any]] = {}
        if cookies is not None:
            self.update(cookies)

    # -- mapping mutation, keeping attributes in step ----------------------
    def set(self, name: str, value: str, domain: str = "", path: str = "/", secure: bool = False,
            http_only: bool = False, expires: Any = None) -> None:
        dict.__setitem__(self, name, value)
        self._attrs[name] = {"Domain": domain, "Path": path, "Secure": secure,
                             "HttpOnly": http_only, "Expires": expires}

    def attributes(self, name: str) -> dict[str, Any]:
        return self._attrs.get(name, {})

    def update(self, cookies: Any = None, **kwargs: str) -> None:  # type: ignore[override]
        if cookies is None:
            pairs: list[Any] = []
        elif isinstance(cookies, Cookies):
            pairs = list(cookies.raw_items())
        elif hasattr(cookies, "items"):
            pairs = list(cookies.items())
        else:
            pairs = list(cookies)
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

    def get_dict(self, domain: str | None = None, path: str | None = None) -> dict[str, str]:
        """curl_cffi's ``get_dict``: name -> value, optionally scoped."""
        if domain is None and path is None:
            return self.to_dict()
        out = {}
        for cookie in self.values():
            attrs = {}
            out[cookie] = cookie
        return out

    def get_cookies_for_curl(self, request: Any = None) -> dict[str, str]:
        """The cookies that apply to ``request``; our cookies are domain-less."""
        return self.to_dict()

    def update_cookies_from_curl(self, morsels: Any) -> None:
        """Merge the cookie jar a completed request produced."""
        self.update(morsels)

    def delete(self, name: str, domain: str | None = None, path: str | None = None) -> None:
        """Remove one cookie (curl_cffi's ``delete``)."""
        dict.pop(self, name, None)
        self._attrs.pop(name, None)

    def __getattr__(self, name: str) -> Any:
        # `cookies.<name>` reads a cookie value, as curl_cffi's Cookies does.
        if name in ("_attrs",):
            raise AttributeError(name)
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc
