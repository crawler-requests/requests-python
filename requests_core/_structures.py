"""Case-insensitive header mapping used by responses and requests.

The storage is the one httpx/curl_cffi use: a flat list of
``(raw key, lowercased key, value)`` triples, so repeated names survive
(``multi_items()`` and ``get_list()`` see every one), the last write's case is
kept, and lookups ignore case.

``raw`` returns the pairs as bytes, exactly like curl_cffi's ``Headers.raw``,
since header bytes are what hit the wire.
"""
from __future__ import annotations

from collections.abc import ItemsView, Iterator, KeysView, Mapping, MutableMapping, ValuesView
from typing import Any, Optional

_SENSITIVE = {"authorization", "proxy-authorization"}


def obfuscate_sensitive_headers(items: Any) -> "Iterator[tuple[Any, Any]]":
    """Replace the value of an auth header with ``[secure]`` (curl_cffi's repr)."""
    for key, value in items:
        if _to_str(key).lower() in _SENSITIVE:
            value = "[secure]"
        yield key, value


def _to_str(value: Any, encoding: str = "utf-8") -> str:
    return value if isinstance(value, str) else value.decode(encoding)


def _normalize_key(value: Any, lower: bool, encoding: Optional[str] = None) -> bytes:
    raw = value if isinstance(value, bytes) else str(value).encode(encoding or "ascii")
    return raw.lower() if lower else raw


def _normalize_value(value: Any, encoding: Optional[str] = None) -> Optional[bytes]:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value
    if isinstance(value, int):
        return str(value).encode()
    return str(value).encode(encoding or "latin-1")


class Headers(MutableMapping):
    """A case-insensitive, multi-valued header mapping (curl_cffi's ``Headers``).

    Keys remember the case of the last write; lookups ignore case. Repeated
    names are kept as separate entries, which is why ``raw`` is a list and not
    a dict.
    """

    def __init__(self, headers: Any = None, encoding: Optional[str] = None) -> None:
        self._list: list[tuple[bytes, bytes, Optional[bytes]]] = []
        self._encoding = encoding
        if isinstance(headers, Headers):
            # Read through the *method*, not the attribute: `encoding` is a
            # property on this class and a slot on curl_cffi's.
            self._list = list(headers._list)
            self._encoding = encoding or type(headers).encoding.fget(headers)
            return
        elif not headers:
            return
        elif isinstance(headers, Mapping):
            pairs: Any = headers.items()
        elif isinstance(headers, (list, tuple)):
            if not headers:
                return
            first = headers[0]
            if isinstance(first, (str, bytes)):
                sep = b":" if isinstance(first, bytes) else ":"
                pairs = [line.split(sep, maxsplit=1) for line in headers]  # type: ignore[union-attr]
                pairs = [(key, value.strip() if isinstance(value, bytes) else value.strip())
                         for key, value in pairs]
            else:
                pairs = headers
        else:
            pairs = headers
        for raw_key, raw_value in pairs:
            self._list.append((_normalize_key(raw_key, lower=False, encoding=encoding),
                               _normalize_key(raw_key, lower=True, encoding=encoding),
                               _normalize_value(raw_value, encoding)))

    # -- encoding -----------------------------------------------------------
    @property
    def encoding(self) -> str:
        """Header encoding: ascii, falling back to utf-8, then iso-8859-1."""
        if self._encoding is None:
            for candidate in ("ascii", "utf-8"):
                for key, value in self.raw:
                    try:
                        key.decode(candidate)
                        if value is not None:
                            value.decode(candidate)
                    except UnicodeDecodeError:
                        break
                else:
                    self._encoding = candidate
                    break
            else:
                self._encoding = "iso-8859-1"
        return self._encoding

    @encoding.setter
    def encoding(self, value: str) -> None:
        self._encoding = value

    @property
    def raw(self) -> list[tuple[bytes, Optional[bytes]]]:
        """The header pairs as bytes (curl_cffi's ``Headers.raw``)."""
        return [(key, value) for key, _, value in self._list]

    # -- views --------------------------------------------------------------
    def keys(self) -> KeysView:  # type: ignore[override]
        # curl_cffi's Headers iterate lowercased; the original spelling stays
        # in `.raw` and `.multi_items()`.
        return {key.decode(self.encoding).lower(): None for _, key, _ in self._list}.keys()

    def values(self) -> ValuesView:  # type: ignore[override]
        combined = self._combined()
        return combined.values()

    def items(self) -> ItemsView:  # type: ignore[override]
        return self._combined().items()

    def _combined(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for _, key, value in self._list:
            name = key.decode(self.encoding).lower()
            text = value.decode(self.encoding) if value is not None else "None"
            out[name] = f"{out[name]}, {text}" if name in out else text
        return out

    def multi_items(self) -> list[tuple[str, Optional[str]]]:
        """Every (name, value) pair, repeated names included, original case kept."""
        return [(raw.decode(self.encoding),
                 value.decode(self.encoding) if value is not None else None)
                for raw, _, value in self._list]

    def get_list(self, key: str, split_commas: bool = False) -> list[str]:
        """Every value for one name."""
        wanted = key.lower().encode()
        values = []
        for _, lower_key, value in self._list:
            if lower_key == wanted:
                text = value.decode(self.encoding) if value is not None else "None"
                values.extend(part.strip() for part in text.split(",")) if split_commas else values.append(text)
        return values

    def lower_items(self) -> Iterator[tuple[str, Optional[str]]]:
        return ((key.decode(self.encoding),
                 value.decode(self.encoding) if value is not None else None)
                for _, key, value in self._list)

    # -- MutableMapping -----------------------------------------------------
    def __getitem__(self, key: str) -> Optional[str]:
        """One value for a name; repeated names are joined with ", ".

        curl_cffi reads the key the same way (`headers.get("X-Multi")` on two
        `X-Multi` lines gives "first, second"), while `get_list` keeps them
        apart.
        """
        wanted = key.lower().encode()
        found: list[str] = []
        for _, lower_key, value in self._list:
            if lower_key == wanted:
                found.append(value.decode(self.encoding) if value is not None else None)
        if not found:
            raise KeyError(key)
        if len(found) == 1:
            # A single null value (curl_cffi's `headers={"X": None}` before the
            # engine acts on it) reads as None, not the string "None".
            return found[0]
        # Mixed null and real values join with the same spelling curl_cffi
        # uses ("1, None").
        return ", ".join(item if item is not None else "None" for item in found)

    def get(self, key: str, default: Any = None) -> Any:  # type: ignore[override]
        try:
            return self[key]
        except KeyError:
            return default

    def update(self, headers: Any = None) -> None:  # type: ignore[override]
        """Merge ``headers`` (a mapping or pairs) into this store."""
        if headers is None:
            return
        pairs = headers.items() if hasattr(headers, "items") else headers
        for name, value in pairs:
            self[name] = value

    def __setitem__(self, key: str, value: Any) -> None:
        """Replace every entry of that name with the one new value.

        curl_cffi does the same: after `headers["A"] = "9"` a list that had
        two `A` entries has exactly one.
        """
        wanted = key.lower().encode()
        encoded = _normalize_value(value, self._encoding)
        kept = [entry for entry in self._list if entry[1] != wanted]
        kept.append((_normalize_key(key, False, self._encoding), wanted, encoded))
        self._list = kept

    def __delitem__(self, key: str) -> None:
        wanted = key.lower().encode()
        before = len(self._list)
        self._list = [entry for entry in self._list if entry[1] != wanted]
        if len(self._list) == before:
            raise KeyError(key)

    def __len__(self) -> int:
        return len({lower for _, lower, _ in self._list})

    def __iter__(self) -> Iterator[str]:
        # Lowercased, as curl_cffi's Headers iterate; `.raw`/`.multi_items()`
        # keep the original spelling.
        seen: set[bytes] = set()
        for _, lower_key, _ in self._list:
            if lower_key not in seen:
                seen.add(lower_key)
                yield lower_key.decode(self.encoding).lower()

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, Mapping):
            return dict(self.items()) == dict(Headers(other).items())
        return NotImplemented

    def copy(self) -> "Headers":
        return Headers(self)

    def __repr__(self) -> str:
        """curl_cffi's form: the class name, original key case, sensitive
        header values hidden, and the encoding only when it is not ascii."""
        encoding_str = ""
        if self.encoding != "ascii":
            encoding_str = f", encoding={self.encoding!r}"
        entries = obfuscate_sensitive_headers(self.multi_items())
        as_list = list(entries)
        as_dict = dict(as_list)
        if len(as_dict) == len(as_list):
            return f"Headers({as_dict!r}{encoding_str})"
        return f"Headers({as_list!r}{encoding_str})"


CaseInsensitiveDict = Headers
"""The requests-style name for :class:`Headers` (the same class)."""
