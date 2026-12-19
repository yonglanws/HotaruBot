"""Community-maintained character aliases for search.

The game's own tables only carry the official name in each language, but
players search by nicknames ("灯"), romanised short forms ("tomori", "tmr")
or Chinese-circle spellings.  ``res/character_aliases.json`` holds those
extra spellings, keyed by character ID, and is merged into each character's
search text when the dataset is built.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from functools import lru_cache

from .numeric import coerce_int

ALIAS_FILE = Path(__file__).resolve().parents[1] / "res" / "character_aliases.json"

_lock = threading.Lock()
_cache: dict[int, tuple[str, ...]] | None = None
_active_store: CommunityAliasStore | None = None


def set_community_store(store: CommunityAliasStore | None) -> None:
    """Register the active runtime community alias store."""
    global _active_store
    _active_store = store


def get_community_store() -> CommunityAliasStore | None:
    return _active_store


def _load() -> dict[int, tuple[str, ...]]:
    global _cache
    if _cache is not None:
        return _cache
    with _lock:
        if _cache is not None:
            return _cache
        table: dict[int, tuple[str, ...]] = {}
        try:
            payload = json.loads(ALIAS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _cache = table
            return table
        raw = payload.get("characters") if isinstance(payload, dict) else None
        if isinstance(raw, dict):
            for key, values in raw.items():
                try:
                    character_id = int(key)
                except (TypeError, ValueError):
                    continue
                if isinstance(values, str):
                    values = [values]
                table[character_id] = tuple(
                    str(value).strip() for value in values or [] if str(value).strip()
                )
        _cache = table
        return table


@lru_cache(maxsize=1)
def all_aliases() -> dict[int, tuple[str, ...]]:
    """Every known character alias (shipped + approved community), keyed by character ID."""
    merged: dict[int, list[str]] = {k: list(v) for k, v in _load().items()}
    if _active_store is not None:
        for cid, extras in _active_store.all_character_aliases().items():
            cur = merged.setdefault(cid, [])
            for a in extras:
                if a not in cur:
                    cur.append(a)
    return {k: tuple(v) for k, v in merged.items()}


def clear_cache(*, drop_store: bool = True) -> None:
    """Clear in-memory alias caches on plugin unload/reload or after local saves."""
    global _cache
    with _lock:
        _cache = None
    all_aliases.cache_clear()
    if drop_store and _active_store is not None:
        _active_store.drop_cache()


def character_aliases(character_id: int) -> tuple[str, ...]:
    """Aliases for one character (shipped + community)."""
    cid = int(character_id or 0)
    base = list(_load().get(cid, ()))
    if _active_store is not None:
        for a in _active_store.get_character_aliases(cid):
            if a not in base:
                base.append(a)
    return tuple(base)


def song_aliases(song_id: int) -> tuple[str, ...]:
    """Approved community aliases for one song ID."""
    if _active_store is None:
        return ()
    return _active_store.get_song_aliases(int(song_id or 0))


def extra_search_terms(item: Any) -> tuple[str, ...]:
    """Return dynamic community aliases applicable to ``item`` without rebuilding datasets."""
    if _active_store is None:
        return ()
    cls_name = type(item).__name__
    terms: list[str] = []
    if cls_name == "Song":
        mid = int(getattr(item, "id", 0) or 0)
        if mid:
            terms.extend(_active_store.get_song_aliases(mid))
    elif cls_name == "Character":
        cid = int(getattr(item, "id", 0) or 0)
        if cid:
            terms.extend(_active_store.get_character_aliases(cid))
    else:
        cid = getattr(item, "character_id", None)
        if isinstance(cid, int) and cid > 0:
            terms.extend(_active_store.get_character_aliases(cid))
        chars = getattr(item, "characters", None)
        if isinstance(chars, (list, tuple)):
            for ch in chars:
                chid = getattr(ch, "id", None)
                if isinstance(chid, int) and chid > 0:
                    terms.extend(_active_store.get_character_aliases(chid))
    return tuple(terms)


class CommunityAliasStore:
    """Thread-safe JSON store for user-submitted and approved song/character aliases."""

    MAX_PER_TARGET = 30
    MAX_PENDING = 200

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._state: dict[str, Any] | None = None

    def _load(self) -> dict[str, Any]:
        if self._state is not None:
            return self._state
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        state: dict[str, Any] = {
            "version": 1,
            "next_id": max(1, coerce_int(raw.get("next_id"), 1)) if isinstance(raw, dict) else 1,
            "songs": {},
            "characters": {},
            "pending": [],
        }
        if isinstance(raw, dict):
            for section in ("songs", "characters"):
                src = raw.get(section)
                if isinstance(src, dict):
                    cleaned: dict[int, list[str]] = {}
                    for k, vals in src.items():
                        tid = coerce_int(k, 0)
                        if tid <= 0:
                            continue
                        if isinstance(vals, list):
                            uniq = []
                            for v in vals[: self.MAX_PER_TARGET]:
                                s = str(v).strip()[:40]
                                if s and s not in uniq:
                                    uniq.append(s)
                            if uniq:
                                cleaned[tid] = uniq
                    state[section] = cleaned
            pend = raw.get("pending")
            if isinstance(pend, list):
                cleaned_rows: list[dict[str, Any]] = []
                for row in pend[: self.MAX_PENDING]:
                    if not (
                        isinstance(row, dict)
                        and row.get("kind") in {"song", "character"}
                        and str(row.get("alias") or "").strip()
                    ):
                        continue
                    row_id = coerce_int(row.get("id"), 0)
                    target_id = coerce_int(row.get("target_id"), 0)
                    if row_id <= 0 or target_id <= 0:
                        continue
                    cleaned_rows.append(
                        {
                            **row,
                            "id": row_id,
                            "target_id": target_id,
                            "alias": str(row.get("alias") or "").strip()[:40],
                            "target_name": str(row.get("target_name") or f"#{target_id}")[:100],
                            "submitter": str(row.get("submitter") or "")[:128],
                            "created_at": str(row.get("created_at") or "")[:64],
                        }
                    )
                state["pending"] = cleaned_rows
        self._state = state
        return state

    def _save(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "next_id": state["next_id"],
            "songs": {str(k): v for k, v in state["songs"].items()},
            "characters": {str(k): v for k, v in state["characters"].items()},
            "pending": state["pending"],
        }
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.{uuid.uuid4().hex}.part")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except (OSError, UnicodeError):
            raise
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        self._state = state
        all_aliases.cache_clear()

    def drop_cache(self) -> None:
        with self._lock:
            self._state = None

    def get_song_aliases(self, song_id: int) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._load()["songs"].get(int(song_id), ()))

    def get_character_aliases(self, char_id: int) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._load()["characters"].get(int(char_id), ()))

    def all_character_aliases(self) -> dict[int, tuple[str, ...]]:
        with self._lock:
            return {k: tuple(v) for k, v in self._load()["characters"].items()}

    def all_song_aliases(self) -> dict[int, tuple[str, ...]]:
        with self._lock:
            return {k: tuple(v) for k, v in self._load()["songs"].items()}

    def list_pending(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._load()["pending"]]

    def add_alias(self, kind: str, target_id: int, alias: str) -> bool:
        section = "songs" if kind == "song" else "characters"
        cleaned = str(alias or "").strip()
        if not cleaned or len(cleaned) > 40:
            return False
        with self._lock:
            state = dict(self._load())
            bucket = {k: list(v) for k, v in state[section].items()}
            entries = bucket.setdefault(int(target_id), [])
            if any(x.casefold() == cleaned.casefold() for x in entries):
                return False
            if len(entries) >= self.MAX_PER_TARGET:
                return False
            entries.append(cleaned)
            state[section] = bucket
            self._save(state)
            return True

    def remove_alias(self, kind: str, target_id: int, alias: str) -> bool:
        section = "songs" if kind == "song" else "characters"
        cleaned = str(alias or "").strip().casefold()
        with self._lock:
            state = dict(self._load())
            bucket = {k: list(v) for k, v in state[section].items()}
            entries = bucket.get(int(target_id))
            if not entries:
                return False
            new_entries = [x for x in entries if x.casefold() != cleaned]
            if len(new_entries) == len(entries):
                return False
            if new_entries:
                bucket[int(target_id)] = new_entries
            else:
                bucket.pop(int(target_id), None)
            state[section] = bucket
            self._save(state)
            return True

    def submit_pending(
        self, kind: str, target_id: int, target_name: str, alias: str, submitter: str
    ) -> tuple[bool, str, int]:
        section = "songs" if kind == "song" else "characters"
        cleaned = str(alias or "").strip()
        if not cleaned or len(cleaned) > 40:
            return False, "别名长度需在 1–40 字符之间。", 0
        with self._lock:
            state = dict(self._load())
            existing = state[section].get(int(target_id), [])
            if any(x.casefold() == cleaned.casefold() for x in existing):
                return False, f"「{cleaned}」已经是「{target_name}」的别名。", 0
            pending = list(state["pending"])
            if any(
                row.get("kind") == kind
                and int(row.get("target_id") or 0) == int(target_id)
                and str(row.get("alias") or "").casefold() == cleaned.casefold()
                for row in pending
            ):
                return False, f"「{cleaned}」已在待审核队列中。", 0
            if len(pending) >= self.MAX_PENDING:
                return False, "待审核别名队列已满，请等待管理员处理。", 0
            pid = int(state["next_id"])
            state["next_id"] = pid + 1
            pending.append({
                "id": pid,
                "kind": kind,
                "target_id": int(target_id),
                "target_name": str(target_name or f"#{target_id}"),
                "alias": cleaned,
                "submitter": str(submitter or ""),
                "created_at": time.strftime("%Y-%m-%d %H:%M"),
            })
            state["pending"] = pending
            self._save(state)
            return True, "submitted", pid

    def approve_pending(self, pending_id: int) -> dict[str, Any] | None:
        with self._lock:
            state = dict(self._load())
            pending = list(state["pending"])
            target = next(
                (row for row in pending if coerce_int(row.get("id"), 0) == coerce_int(pending_id, 0)),
                None,
            )
            if target is None:
                return None
            section = "songs" if target["kind"] == "song" else "characters"
            bucket = {k: list(v) for k, v in state[section].items()}
            entries = bucket.setdefault(int(target["target_id"]), [])
            alias = str(target["alias"])
            if not any(x.casefold() == alias.casefold() for x in entries):
                if len(entries) >= self.MAX_PER_TARGET:
                    # Leave the pending row untouched when the target is full.
                    return None
                entries.append(alias)
            state["pending"] = [
                row for row in pending if coerce_int(row.get("id"), 0) != coerce_int(pending_id, 0)
            ]
            state[section] = bucket
            self._save(state)
            return dict(target)

    def reject_pending(self, pending_id: int) -> dict[str, Any] | None:
        with self._lock:
            state = dict(self._load())
            pending = list(state["pending"])
            target = next(
                (row for row in pending if coerce_int(row.get("id"), 0) == coerce_int(pending_id, 0)),
                None,
            )
            if target is None:
                return None
            state["pending"] = [
                row for row in pending if coerce_int(row.get("id"), 0) != coerce_int(pending_id, 0)
            ]
            self._save(state)
            return dict(target)

