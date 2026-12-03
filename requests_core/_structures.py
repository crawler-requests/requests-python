"""Case-insensitive header mapping used by responses and requests."""
from __future__ import annotations

from collections import OrderedDict
from typing import Any, Iterator, Mapping, MutableMapping


class CaseInsensitiveDict(MutableMapping):
    """A case-insensitive ``dict``-like object (origin: psf/requests).

    Keys remember the case of the last write; lookups ignore case.
    """

    def __init__(self, headers: Mapping | None = None, encoding: str | None = None, **kwargs: Any) -> None:
        self._store: OrderedDict[str, tuple[str, Any]] = OrderedDict()
        self.update(headers or {}, **kwargs)

    def update(self, headers: Any = None, **kwargs: Any) -> None:  # type: ignore[override]
        """Merge ``headers`` (a mapping or pairs) into this store."""
        if headers is not None:
            pairs = headers.items() if hasattr(headers, "items") else headers
            for name, value in pairs:
                self[name] = value
        for name, value in kwargs.items():
            self[name] = value

    def __setitem__(self, key: str, value: Any) -> None:
        self._store[key.lower()] = (key, value)

    def __getitem__(self, key: str) -> Any:
        return self._store[key.lower()][1]

    def __delitem__(self, key: str) -> None:
        del self._store[key.lower()]

    def __iter__(self) -> Iterator[str]:
        return (cased for cased, _ in self._store.values())

    def __len__(self) -> int:
        return len(self._store)

    # -- curl_cffi's Headers names -----------------------------------------
    @property
    def raw(self) -> Any:
        """The headers as curl_cffi's ``Headers.raw``: bytes objects."""
        return self

    def multi_items(self) -> Iterator[tuple[str, Any]]:
        """Every (name, value) pair; this store keeps one value per name."""
        return iter(self._store.values())

    def get_list(self, key: str, split_commas: bool = False) -> list[tuple[str, Any]]:
        """The pairs for one name, as a list."""
        entry = self._store.get(key.lower())
        if entry is None:
            return []
        if split_commas and isinstance(entry[1], str):
            return [(entry[0], part.strip()) for part in entry[1].split(",")]
        return [entry]

    @property
    def encoding(self) -> str:
        return "utf-8"

    def lower_items(self) -> Iterator[tuple[str, Any]]:
        return ((lower, value) for lower, (_, value) in self._store.items())

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, Mapping):
            other = CaseInsensitiveDict(other)
        else:
            return NotImplemented
        return dict(self.lower_items()) == dict(other.lower_items())

    def copy(self) -> "CaseInsensitiveDict":
        return CaseInsensitiveDict(self._store.values())

    def __repr__(self) -> str:
        return str(dict(self.items()))


Headers = CaseInsensitiveDict
