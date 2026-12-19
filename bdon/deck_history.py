"""Bounded recent deck references; access to each job is still checked by cloud."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from pathlib import Path

_REGIONS = frozenset({"tw", "jp", "en", "kr"})
_JOB_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
_MAX_AGE = 7 * 24 * 3600


class DeckHistoryStore:
    """Keep one latest submission per sender scope and region across restarts."""

    def __init__(self, path: Path, maxsize: int = 10_000) -> None:
        self.path = Path(path)
        self.maxsize = max(1, maxsize)
        self._entries: dict[tuple[str, str], tuple[str, float]] | None = None
        self._lock = asyncio.Lock()

    def _load_sync(self) -> dict[tuple[str, str], tuple[str, float]]:
        try:
            if self.path.stat().st_size > 4 * 1024 * 1024:
                return {}
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        rows = payload.get("entries") if isinstance(payload, dict) else None
        entries = {}
        if not isinstance(rows, list):
            return entries
        now = time.time()
        for row in rows[-self.maxsize:]:
            if not isinstance(row, dict):
                continue
            scope, region, job, updated = (row.get(key) for key in ("scope", "region", "job", "updated"))
            if (
                isinstance(scope, str) and 0 < len(scope) <= 128
                and isinstance(region, str) and region in _REGIONS
                and isinstance(job, str) and _JOB_RE.fullmatch(job)
                and type(updated) in (int, float) and now - _MAX_AGE < updated <= now
            ):
                entries[(scope, region)] = (job, updated)
        return entries

    async def _loaded(self) -> dict[tuple[str, str], tuple[str, float]]:
        if self._entries is None:
            self._entries = await asyncio.to_thread(self._load_sync)
        return self._entries

    def _save_sync(self) -> None:
        rows = [
            {"scope": scope, "region": region, "job": job, "updated": updated}
            for (scope, region), (job, updated) in (self._entries or {}).items()
        ]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(
            f"{self.path.name}.{os.getpid()}.{uuid.uuid4().hex}.part"
        )
        try:
            temporary.write_text(
                json.dumps({"version": 1, "entries": rows}, separators=(",", ":")),
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
        except OSError:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise

    async def record(self, scope: str, region: str, job: str) -> None:
        if not scope or len(scope) > 128 or region not in _REGIONS or not _JOB_RE.fullmatch(job):
            return
        async with self._lock:
            previous = await self._loaded()
            entries = dict(previous)
            now = time.time()
            for key in [key for key, value in entries.items() if value[1] <= now - _MAX_AGE]:
                entries.pop(key, None)
            entries.pop((scope, region), None)
            entries[(scope, region)] = (job, now)
            while len(entries) > self.maxsize:
                entries.pop(next(iter(entries)))
            self._entries = entries
            try:
                await asyncio.to_thread(self._save_sync)
            except BaseException:
                self._entries = previous
                raise

    async def latest(self, scope: str, region: str | None = None) -> tuple[str, str] | None:
        async with self._lock:
            entries = await self._loaded()
            for (saved_scope, saved_region), (job, updated) in reversed(entries.items()):
                if saved_scope == scope and (region is None or saved_region == region) and updated > time.time() - _MAX_AGE:
                    return saved_region, job
        return None
