"""Small local persistence for per-user script preferences.

The cloud stores each user's ``defaultRegion`` (tw/jp/en/kr).  The tw server is
served in either Simplified or Traditional Chinese depending on the command
prefix (``cn`` vs ``tw``/``hk``), and the cloud preference has no field for
that choice.  Keep only this tiny mapping locally so a restart preserves the
chosen script; it never stores secrets, save contents or profile ids.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any

_SCRIPTS = frozenset({"simplified", "traditional"})
_MAX_ENTRIES = 4096


class ScriptPreferenceStore:
    """Bounded ``storage_key -> script`` mapping persisted as JSON."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data: dict[str, str] | None = None

    def _load(self) -> dict[str, str]:
        if self._data is not None:
            return self._data
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        entries = raw.get("scripts") if isinstance(raw, dict) else None
        cleaned: dict[str, str] = {}
        if isinstance(entries, dict):
            for key, value in entries.items():
                if (
                    isinstance(key, str)
                    and 0 < len(key) <= 128
                    and isinstance(value, str)
                    and value in _SCRIPTS
                ):
                    cleaned[key] = value
                    if len(cleaned) >= _MAX_ENTRIES:
                        break
        self._data = cleaned
        return cleaned

    def _write(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(
            f"{self.path.name}.{os.getpid()}.{uuid.uuid4().hex}.part"
        )
        try:
            temporary.write_text(
                json.dumps({"version": 1, "scripts": data}, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
        except OSError:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise

    def get(self, key: str) -> str:
        if not key or len(key) > 128:
            return ""
        with self._lock:
            return self._load().get(key, "")

    def set(self, key: str, script: str) -> None:
        if not key or len(key) > 128 or script not in _SCRIPTS:
            return
        with self._lock:
            data = dict(self._load())
            if data.get(key) == script:
                return
            data.pop(key, None)
            data[key] = script
            while len(data) > _MAX_ENTRIES:
                data.pop(next(iter(data)))
            self._write(data)
            self._data = data

    def clear(self, key: str) -> None:
        if not key or len(key) > 128:
            return
        with self._lock:
            data = dict(self._load())
            if key not in data:
                return
            data.pop(key, None)
            self._write(data)
            self._data = data

    def clear_all(self) -> None:
        with self._lock:
            self._data = None
