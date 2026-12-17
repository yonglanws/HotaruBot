"""Small local persistence for per-user script preferences.

The cloud stores each user's ``defaultRegion`` (tw/jp/en/kr).  The tw server is
served in either Simplified or Traditional Chinese depending on the command
prefix (``cn`` vs ``tw``/``hk``), and the cloud preference has no field for
that choice.  Keep only this tiny mapping locally so a restart preserves the
chosen script; it never stores secrets, save contents or profile ids.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any

_SCRIPTS = frozenset({"simplified", "traditional"})
_MAX_ENTRIES = 4096


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.part")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    except OSError:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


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
        _atomic_write_json(self.path, {"version": 1, "scripts": data})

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

    def drop_cache(self) -> None:
        """Drop the in-memory cache without modifying the persisted file."""
        with self._lock:
            self._data = None

    def clear_all(self) -> None:
        with self._lock:
            self._write({})
            self._data = {}


@dataclass(frozen=True)
class PrivacySettings:
    hide_id: bool = False
    hide_profile: bool = False
    hide_ranking: bool = False

    def to_dict(self) -> dict[str, bool]:
        return {
            "hide_id": bool(self.hide_id),
            "hide_profile": bool(self.hide_profile),
            "hide_ranking": bool(self.hide_ranking),
        }


def mask_profile_id(profile_id: str) -> str:
    """Return a masked representation preserving at most the trailing 4 digits."""
    pid = str(profile_id or "").strip()
    if not pid:
        return ""
    if len(pid) <= 4:
        return "*" * len(pid)
    return "*" * (len(pid) - 4) + pid[-4:]


def format_privacy_status(settings: PrivacySettings, *, prefix: str = "") -> str:
    def flag(v: bool) -> str:
        return "已开启" if v else "已关闭"

    return (
        "当前隐私设置：\n"
        f"· 隐藏资料 ID（资料卡打码）：{flag(settings.hide_id)}\n"
        f"· 隐藏资料（禁止他人 @ 查询资料/名片/查箱）：{flag(settings.hide_profile)}\n"
        f"· 隐藏排行（禁止他人 @ 查询 SK/激奏排行）：{flag(settings.hide_ranking)}\n"
        f"切换指令：{prefix}隐藏id / {prefix}显示id · {prefix}隐藏资料 / {prefix}显示资料 · "
        f"{prefix}隐藏sk / {prefix}显示sk · {prefix}隐藏全部 / {prefix}显示全部"
    )


class UserPrivacyStore:
    """Bounded ``storage_key -> PrivacySettings`` store persisted as JSON."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data: dict[str, PrivacySettings] | None = None

    def _load(self) -> dict[str, PrivacySettings]:
        if self._data is not None:
            return self._data
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        entries = raw.get("users") if isinstance(raw, dict) else None
        cleaned: dict[str, PrivacySettings] = {}
        if isinstance(entries, dict):
            for key, value in entries.items():
                if not (isinstance(key, str) and 0 < len(key) <= 128 and isinstance(value, dict)):
                    continue
                cleaned[key] = PrivacySettings(
                    hide_id=bool(value.get("hide_id")),
                    hide_profile=bool(value.get("hide_profile")),
                    hide_ranking=bool(value.get("hide_ranking")),
                )
                if len(cleaned) >= _MAX_ENTRIES:
                    break
        self._data = cleaned
        return cleaned

    def _write(self, data: dict[str, PrivacySettings]) -> None:
        serialized = {key: item.to_dict() for key, item in data.items()}
        _atomic_write_json(self.path, {"version": 1, "users": serialized})

    def get(self, key: str) -> PrivacySettings:
        if not key or len(key) > 128:
            return PrivacySettings()
        with self._lock:
            return self._load().get(key, PrivacySettings())

    def update(
        self,
        key: str,
        *,
        hide_id: bool | None = None,
        hide_profile: bool | None = None,
        hide_ranking: bool | None = None,
    ) -> PrivacySettings:
        if not key or len(key) > 128:
            return PrivacySettings()
        with self._lock:
            data = dict(self._load())
            current = data.get(key, PrivacySettings())
            updated = PrivacySettings(
                hide_id=current.hide_id if hide_id is None else bool(hide_id),
                hide_profile=current.hide_profile if hide_profile is None else bool(hide_profile),
                hide_ranking=current.hide_ranking if hide_ranking is None else bool(hide_ranking),
            )
            if updated == PrivacySettings():
                if key in data:
                    data.pop(key, None)
                    self._write(data)
                    self._data = data
                return updated
            if data.get(key) == updated:
                return updated
            data.pop(key, None)
            data[key] = updated
            while len(data) > _MAX_ENTRIES:
                data.pop(next(iter(data)))
            self._write(data)
            self._data = data
            return updated

    def set_all(self, key: str, enabled: bool) -> PrivacySettings:
        flag = bool(enabled)
        return self.update(key, hide_id=flag, hide_profile=flag, hide_ranking=flag)

    def clear(self, key: str) -> None:
        self.set_all(key, False)

    def drop_cache(self) -> None:
        with self._lock:
            self._data = None
