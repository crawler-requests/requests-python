"""``Cookies``: curl_cffi's cookie container.

curl_cffi's ``Cookies`` is a ``http.cookiejar.CookieJar`` under the hood, so
domain and path scoping, expiry and the ``__Secure-``/``__Host-`` prefix rules
behave exactly as a browser's jar would. It is also a mutable mapping of
name -> value, which is what most callers use it as.

The same class is what ``session.cookies`` returns and what a response's
``cookies`` attribute holds, so ``session.cookies.set(...)`` and
``for name in resp.cookies`` work the way curl_cffi's do.
"""
from __future__ import annotations

import re
import time
import warnings
from dataclasses import dataclass
from http.cookiejar import Cookie, CookieJar
from typing import Any, Iterator, MutableMapping

from ._exceptions import CookieConflict

_CUT_PORT = re.compile(r":\d+$", re.ASCII)
_IPV4 = re.compile(r"\.\d+$", re.ASCII)

__all__ = ["Cookies", "CurlMorsel", "CookieTypes"]


@dataclass
class CurlMorsel:
    """The tab-separated cookie record curl reports (netscape format)."""

    name: str
    value: str
    hostname: str = ""
    subdomains: bool = False
    path: str = "/"
    secure: bool = False
    expires: int = 0
    http_only: bool = False

    @classmethod
    def from_cookiejar_cookie(cls, cookie: Cookie) -> "CurlMorsel":
        return cls(name=cookie.name, value=cookie.value or "", hostname=cookie.domain,
                   subdomains=cookie.domain_specified, path=cookie.path,
                   secure=cookie.secure, expires=int(cookie.expires or 0), http_only=False)

    def to_cookiejar_cookie(self) -> Cookie:
        return Cookie(
            version=0, name=self.name, value=self.value, port=None, port_specified=False,
            domain=self.hostname, domain_specified=self.subdomains,
            domain_initial_dot=self.hostname.startswith("."), path=self.path,
            path_specified=bool(self.path), secure=self.secure,
            expires=None if self.expires == 0 else self.expires, discard=self.expires == 0,
            comment=None, comment_url=None, rest={"HttpOnly": f"{self.http_only}"},
            rfc2109=False,
        )


def _cookie_record(cookie: Any) -> dict[str, Any]:
    """A cookie as a plain dict (every attribute the jar keeps)."""
    return {
        "version": cookie.version, "name": cookie.name, "value": cookie.value,
        "port": cookie.port, "port_specified": cookie.port_specified,
        "domain": cookie.domain, "domain_specified": cookie.domain_specified,
        "domain_initial_dot": cookie.domain_initial_dot, "path": cookie.path,
        "path_specified": cookie.path_specified, "secure": cookie.secure,
        "expires": cookie.expires, "discard": cookie.discard,
        "comment": cookie.comment, "comment_url": cookie.comment_url,
        "rest": dict(cookie._rest or {}), "rfc2109": cookie.rfc2109,
    }


def _cookies_from_records(records: list[dict[str, Any]]) -> "Cookies":
    """Rebuild a :class:`Cookies` from :func:`_cookie_record` output."""
    jar = Cookies()
    for record in records:
        jar.jar.set_cookie(Cookie(**record))
    return jar


def _ascii_scrub(value: str) -> str:
    """curl_cffi warns when a cookie value is not ASCII and strips control bytes."""
    return "".join(ch for ch in value if ch == " " or 0x20 < ord(ch) < 0x7F)


class Cookies(MutableMapping[str, str]):
    """A mutable name -> value mapping backed by a :class:`CookieJar`."""

    # A Session installs a callback here so a mutation also reaches the
    # engine's jar (`rci_client_set_cookie`/`rci_client_delete_cookies`);
    # a standalone Cookies has no engine behind it and leaves it None.
    _on_change: Any = None
    _loading: bool = False

    def __init__(self, cookies: Any = None) -> None:
        self._on_change = None
        self._loading = True
        try:
            self._load(cookies)
        finally:
            self._loading = False

    def _load(self, cookies: Any = None) -> None:
        if cookies is None or isinstance(cookies, dict):
            self.jar = CookieJar()
            if isinstance(cookies, dict):
                for key, value in cookies.items():
                    self.set(key, value)
        elif isinstance(cookies, Cookies):
            self.jar = CookieJar()
            for cookie in cookies.jar:
                self.jar.set_cookie(cookie)
        elif isinstance(cookies, CookieJar):
            self.jar = cookies
        elif hasattr(cookies, "jar") and isinstance(getattr(cookies, "jar"), CookieJar):
            # A curl_cffi.Cookies from the other package.
            self.jar = CookieJar()
            for cookie in cookies.jar:
                self.jar.set_cookie(cookie)
        elif hasattr(cookies, "items"):
            self.jar = CookieJar()
            for key, value in cookies.items():
                self.set(key, value)
        else:
            self.jar = CookieJar()
            for item in cookies:
                if isinstance(item, Cookie):
                    self.jar.set_cookie(item)
                    continue
                name, value = item
                self.set(str(name), str(value))

    # -- curl_cffi's API ----------------------------------------------------
    def set(self, name: str, value: str, domain: str = "", path: str = "/",
            secure: bool = False, expires: Any = None, http_only: bool = False) -> None:
        """Set a cookie, applying the prefix rules browsers enforce.

        ``__Secure-`` forces ``secure``; ``__Host-`` forces ``secure`` with an
        empty domain and ``path="/"``.
        """
        if name.startswith("__Secure-") and secure is False:
            warnings.warn("`secure` changed to True for `__Secure-` prefixed cookies",
                          stacklevel=2)
            secure = True
        elif name.startswith("__Host-") and (secure is False or domain or path != "/"):
            warnings.warn("`host` changed to True, `domain` removed, `path` changed to `/` "
                          "for `__Host-` prefixed cookies", stacklevel=2)
            secure = True
            domain = ""
            path = "/"
        value = "" if value is None else str(value)
        if not value.isascii():
            warnings.warn("cookie value should be ascii, some characters are stripped",
                          stacklevel=2)
        value = _ascii_scrub(value)
        self.jar.set_cookie(Cookie(
            version=0, name=name, value=value, port=None, port_specified=False,
            domain=domain, domain_specified=bool(domain),
            domain_initial_dot=domain.startswith("."), path=path, path_specified=bool(path),
            secure=secure, expires=expires, discard=expires is None, comment=None,
            comment_url=None, rest={"HttpOnly": http_only}, rfc2109=False,
        ))
        self._notify("set", {"name": name, "value": value, "domain": domain, "path": path,
                             "secure": bool(secure), "http_only": bool(http_only),
                             "expires": int(expires or 0)})

    def get(self, name: str, default: Any = None, domain: Any = None,
            path: Any = None) -> Any:
        """A cookie by name; two domains carrying different values is a conflict."""
        value = None
        matched_domain = ""
        for cookie in self.jar:
            if (cookie.name == name
                    and (domain is None or cookie.domain == domain)
                    and (path is None or cookie.path == path)):
                if (value is not None and value != cookie.value
                        and not matched_domain.endswith(cookie.domain or "")
                        and not str(cookie.domain or "").endswith(matched_domain)):
                    raise CookieConflict(
                        f"Multiple cookies exist with name={name} on {matched_domain} "
                        f"and {cookie.domain}, add domain parameter to suppress this error.")
                value = cookie.value
                matched_domain = cookie.domain or ""
        return default if value is None else value

    def get_dict(self, domain: Any = None, path: Any = None) -> dict[str, str]:
        """Name -> value, optionally scoped to a domain/path."""
        return {cookie.name: cookie.value
                for cookie in self.jar
                if (domain is None or cookie.domain == domain)
                and (path is None or cookie.path == path)}

    def delete(self, name: str, domain: Any = None, path: Any = None) -> None:
        selector: dict[str, Any] = {"name": name}
        if domain is not None:
            selector["domain"] = domain
        if path is not None:
            selector["path"] = path
        self._notify("delete", selector)
        if domain is not None and path is not None:
            self.jar.clear(domain, path, name)
            return
        for cookie in [c for c in self.jar
                       if c.name == name
                       and (domain is None or c.domain == domain)
                       and (path is None or c.path == path)]:
            self.jar.clear(cookie.domain, cookie.path, cookie.name)

    def clear(self, domain: Any = None, path: Any = None) -> None:
        if domain is None and path is None:
            self._notify("delete", {"all": True})
        args: list[Any] = []
        if domain is not None:
            args.append(domain)
            if path is not None:
                args.append(path)
        self.jar.clear(*args)

    def update(self, cookies: Any = None, **kwargs: str) -> None:  # type: ignore[override]
        other = Cookies(cookies)
        for cookie in other.jar:
            self.jar.set_cookie(cookie)
        for name, value in kwargs.items():
            self.set(name, value)

    def _notify(self, action: str, payload: dict[str, Any]) -> None:
        if self._loading or self._on_change is None:
            return
        try:
            self._on_change(action, payload)
        except Exception:  # noqa: BLE001 - the jar must stay usable without an engine
            pass

    def get_cookies_for_curl(self, request: Any = None) -> list["CurlMorsel"]:
        """Every cookie as a morsel; a hostname is filled in when the jar has none."""
        morsels: list[CurlMorsel] = []
        for cookie in self.jar:
            morsel = CurlMorsel.from_cookiejar_cookie(cookie)
            if not morsel.hostname and request is not None:
                morsel.hostname = self._effective_host(request)
            morsels.append(morsel)
        self.jar.clear_expired_cookies()
        return morsels

    def update_cookies_from_curl(self, morsels: Any) -> None:
        for morsel in morsels:
            cookie = morsel if isinstance(morsel, Cookie) else (
                morsel.to_cookiejar_cookie() if isinstance(morsel, CurlMorsel)
                else (dict(morsel) if isinstance(morsel, dict) else morsel))
            if isinstance(cookie, (dict,)):
                self.set(str(cookie.get("Name", cookie.get("name", ""))),
                         str(cookie.get("Value", cookie.get("value", ""))),
                         domain=str(cookie.get("Domain", "") or ""),
                         path=str(cookie.get("Path", "/") or "/"),
                         secure=bool(cookie.get("Secure", False)))
                continue
            self.jar.set_cookie(cookie)
        self.jar.clear_expired_cookies()

    # -- helpers ------------------------------------------------------------
    @staticmethod
    def _effective_host(request: Any) -> str:
        from urllib.parse import urlparse

        host = urlparse(getattr(request, "url", "") or "").netloc
        if not host:
            host = (getattr(request, "headers", {}) or {}).get("Host", "")
        host = _CUT_PORT.sub("", host, 1).lower()
        if "." not in host and not _IPV4.search(host):
            host += ".local"
        return host

    def to_dict(self) -> dict[str, str]:
        return self.get_dict()

    def raw_items(self) -> Iterator[tuple[str, Any]]:
        return ((cookie.name, cookie.value) for cookie in self.jar)

    def attributes(self, name: str) -> dict[str, Any]:
        """The attributes of one cookie (the first one carrying that name)."""
        for cookie in self.jar:
            if cookie.name == name:
                return {"Name": cookie.name, "Value": cookie.value, "Domain": cookie.domain,
                        "Path": cookie.path, "Secure": cookie.secure,
                        "HttpOnly": (cookie._rest or {}).get("HttpOnly"),
                        "Expires": cookie.expires}
        return {}

    def copy(self) -> "Cookies":
        clone = Cookies()
        for cookie in self.jar:
            clone.jar.set_cookie(cookie)
        return clone

    # -- MutableMapping ------------------------------------------------------
    def __setitem__(self, name: str, value: str) -> None:
        self.set(name, value)

    def __getitem__(self, name: str) -> str:
        value = self.get(name)
        if value is None:
            raise KeyError(name)
        return value

    def __delitem__(self, name: str) -> None:
        self.delete(name)

    def __len__(self) -> int:
        return len(self.jar)

    def __iter__(self) -> Iterator[str]:
        return (cookie.name for cookie in self.jar)

    def __bool__(self) -> bool:
        for _ in self.jar:
            return True
        return False

    def __getattr__(self, name: str) -> Any:
        # `cookies.<name>` reads a cookie value, as curl_cffi's Cookies does.
        if name in ("jar", "_attrs"):
            raise AttributeError(name)
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __reduce__(self) -> Any:
        """Pickle as the list of cookies: the jar's lock is not picklable.

        curl_cffi's `Cookies` cannot be pickled at all (its jar holds a lock
        too); this one can, which is what makes a whole `Response` picklable.
        """
        return (_cookies_from_records, ([_cookie_record(c) for c in self.jar],))

    def __repr__(self) -> str:
        inner = ", ".join(f"<Cookie {c.name}={c.value} for {c.domain} />" for c in self.jar)
        return f"<Cookies[{inner}]>"


CookieTypes = Any
"""``cookies=`` accepts a ``Cookies``, a ``CookieJar``, a dict or (name, value) pairs."""
