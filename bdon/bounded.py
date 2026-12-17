"""Bounded in-memory collections with optional TTL eviction."""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, MutableMapping, MutableSet
from typing import Any, TypeVar

_K = TypeVar("_K")
_V = TypeVar("_V")


class ResponseTooLargeError(RuntimeError):
    """A streamed HTTP response exceeded its configured byte budget."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"response exceeds {limit} bytes")
        self.limit = limit


async def read_limited(response: Any, limit: int) -> bytes:
    """Reads a response body, aborting before it grows past ``limit`` bytes.

    Supports both real aiohttp responses (chunked streaming) and small test
    doubles that only implement ``read()``.
    """
    limit = max(1, int(limit))
    headers = getattr(response, "headers", None) or {}
    raw_length = headers.get("Content-Length")
    if raw_length is None:
        raw_length = headers.get("content-length")
    try:
        length = int(raw_length) if raw_length is not None else None
    except (TypeError, ValueError):
        length = None
    if length is not None and length > limit:
        raise ResponseTooLargeError(limit)
    content = getattr(response, "content", None)
    reader = getattr(content, "read", None)
    if reader is None:
        raw = await response.read()
        if len(raw) > limit:
            raise ResponseTooLargeError(limit)
        return bytes(raw)
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await reader(min(65536, limit + 1 - total))
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise ResponseTooLargeError(limit)
        chunks.append(chunk)
    return b"".join(chunks)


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
