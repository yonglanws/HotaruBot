"""Bounded in-memory collections with optional TTL eviction."""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, MutableMapping, MutableSet
from typing import TypeVar

_K = TypeVar("_K")
_V = TypeVar("_V")


class BoundedTTLDict(MutableMapping[_K, _V]):
    """OrderedDict-backed bounded mapping with optional monotonic TTL."""

    def __init__(
        self,
        maxsize: int = 4096,
        ttl: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.maxsize = max(1, int(maxsize))
        self.ttl = float(ttl) if ttl is not None else None
        self._clock = clock
        self._data: OrderedDict[_K, tuple[_V, float | None]] = OrderedDict()

    def _expired(self, expires_at: float | None) -> bool:
        return expires_at is not None and self._clock() >= expires_at

    def _purge_expired(self) -> None:
        if self.ttl is None:
            return
        now = self._clock()
        stale = [key for key, (_, exp) in self._data.items() if exp is not None and now >= exp]
        for key in stale:
            self._data.pop(key, None)

    def __getitem__(self, key: _K) -> _V:
        entry = self._data.get(key)
        if entry is None:
            raise KeyError(key)
        value, exp = entry
        if self._expired(exp):
            self._data.pop(key, None)
            raise KeyError(key)
        self._data.move_to_end(key)
        return value

    def __setitem__(self, key: _K, value: _V) -> None:
        exp = (self._clock() + self.ttl) if self.ttl is not None else None
        if key in self._data:
            self._data[key] = (value, exp)
            self._data.move_to_end(key)
            return
        self._data[key] = (value, exp)
        if len(self._data) > self.maxsize:
            self._purge_expired()
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def __delitem__(self, key: _K) -> None:
        del self._data[key]

    def __iter__(self) -> Iterator[_K]:
        self._purge_expired()
        return iter(list(self._data.keys()))

    def __len__(self) -> int:
        self._purge_expired()
        return len(self._data)

    def clear(self) -> None:
        self._data.clear()


class BoundedSet(MutableSet[_K]):
    """OrderedDict-backed bounded set evicting the oldest entries past maxsize."""

    def __init__(self, maxsize: int = 4096) -> None:
        self.maxsize = max(1, int(maxsize))
        self._data: OrderedDict[_K, None] = OrderedDict()

    def __contains__(self, value: object) -> bool:
        return value in self._data

    def __iter__(self) -> Iterator[_K]:
        return iter(list(self._data.keys()))

    def __len__(self) -> int:
        return len(self._data)

    def add(self, value: _K) -> None:
        if value in self._data:
            self._data.move_to_end(value)
            return
        self._data[value] = None
        while len(self._data) > self.maxsize:
            self._data.popitem(last=False)

    def discard(self, value: _K) -> None:
        self._data.pop(value, None)

    def clear(self) -> None:
        self._data.clear()
