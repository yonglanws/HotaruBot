"""Reads an authorised MoeNotes save: character ranks and song achievements.

The save is a gzip-compressed ``_player`` JSON object.  Only the two answers
the game does not expose through its profile API are derived here; the raw
player object is never written to disk or logged, and callers keep only the
small summary.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field
from typing import Any, Iterable

# The Open Platform enforces these; checking them again keeps a hostile or
# broken response from expanding into memory before we notice.
MAX_GZIP_BYTES = 8 * 1024 * 1024
MAX_JSON_BYTES = 32 * 1024 * 1024

DIFFICULTY_ORDER: tuple[str, ...] = ("easy", "normal", "hard", "expert")
NUMERIC_DIFFICULTY: dict[int, str] = {
    0: "easy",
    1: "normal",
    2: "hard",
    3: "expert",
}
# The second interpretation is for saves that write difficulties 1-based.
ONE_BASED_DIFFICULTY: tuple[str, ...] = DIFFICULTY_ORDER
NAMED_DIFFICULTY: dict[str, str] = {
    "easy": "easy",
    "normal": "normal",
    "hard": "hard",
    "expert": "expert",
    "1": "easy",
    "2": "normal",
    "3": "hard",
    "4": "expert",
}

SONG_LIST_KEYS: tuple[str, ...] = (
    "_liveMusics",
    "_liveMusicResults",
    "_liveResults",
    "_musicClearInfos",
    "_musicResults",
)
SONG_SUB_LIST_KEYS: tuple[str, ...] = ("_difficulties", "_results", "_scores")
SONG_ID_KEYS: tuple[str, ...] = ("_liveMusicId", "_musicId", "_masterId", "_id")
DIFFICULTY_KEYS: tuple[str, ...] = ("_difficulty", "_liveDifficulty")


class SaveError(RuntimeError):
    """A save that cannot be read, with a message safe to show the user."""


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _first_present(row: dict[str, Any], *keys: str) -> Any:
    """The first key whose value is not ``None`` (JSON null / missing)."""
    for key in keys:
        value = row.get(key)
        if value is not None:
            return value
    return None


def extract_player(raw: bytes) -> dict[str, Any]:
    """Decompresses one gzip save and returns its ``_player`` object.

    The decompressed text is parsed and dropped; only the player object is
    returned, and callers are expected to keep it in memory for this request
    only.
    """
    if not raw:
        raise SaveError("存档为空")
    if len(raw) > MAX_GZIP_BYTES:
        raise SaveError("存档超过 8 MiB 上限")
    try:
        data = gzip.decompress(raw)
    except (OSError, EOFError) as exc:
        raise SaveError("存档不是有效的 gzip 文件") from exc
    if len(data) > MAX_JSON_BYTES:
        raise SaveError("存档解压后超过 32 MiB 上限")
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SaveError("存档不是有效的 JSON") from exc
    if not isinstance(payload, dict):
        raise SaveError("存档不是 JSON 对象")
    player = payload.get("_player")
    if not isinstance(player, dict):
        # The platform documents the decompressed payload as the player object
        # itself; some exports wrap it in ``_player``.  Accept both, matching
        # the site's parser.
        if any(
            key in payload
            for key in ("_characters", "_memberCards", "_liveMusics", "_liveResults")
        ):
            player = payload
        else:
            raise SaveError("存档缺少 _player 对象")
    return player


def character_exps(player: dict[str, Any]) -> dict[int, int]:
    """Character master id -> its cumulative rank experience."""
    result: dict[int, int] = {}
    entries = player.get("_characters")
    if not isinstance(entries, list):
        return result
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        character_id = _int(entry.get("_masterId"))
        if character_id <= 0:
            continue
        exp = _int(entry.get("_exp"))
        # Duplicate rows would otherwise make the result depend on list order.
        if exp > result.get(character_id, -1):
            result[character_id] = exp
    return result


def parse_rank_rows(table: Any) -> list[tuple[int, int]]:
    """``MasterCharacterRank`` rows as sorted ``(rank, exp)`` pairs."""
    if isinstance(table, list):
        rows = table
    elif isinstance(table, dict):
        rows = table.get("_allData")
    else:
        rows = None
    pairs: list[tuple[int, int]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        rank = _int(row.get("_rank"))
        exp = _int(row.get("_exp"))
        if rank > 0:
            pairs.append((rank, exp))
    # Equal experience keeps the lower rank first, matching the table order.
    pairs.sort(key=lambda pair: (pair[1], pair[0]))
    return pairs


def rank_for_exp(rows: Iterable[tuple[int, int]], exp: int) -> int | None:
    """The last rank whose threshold does not exceed ``exp``."""
    reached: int | None = None
    for rank, threshold in rows:
        if threshold > exp:
            break
        reached = rank
    return reached


def _resolve_difficulty(raw: Any, index: int | None = None) -> str | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        if 0 <= raw <= 3:
            return NUMERIC_DIFFICULTY.get(raw)
        if 1 <= raw <= 4:
            return ONE_BASED_DIFFICULTY[raw - 1]
        return None
    if isinstance(raw, str):
        value = raw.strip().lower()
        return NAMED_DIFFICULTY.get(value) or (
            value if value in DIFFICULTY_ORDER else None
        )
    if index is not None and 0 <= index <= 3:
        return NUMERIC_DIFFICULTY.get(index)
    return None


def _row_status(row: dict[str, Any]) -> int:
    """0 not cleared / 1 cleared / 2 Full Combo / 3 All Perfect.

    This mirrors the site's ``extractSaveSongProgress`` so a save counts the
    same way there and in the bot.
    """
    if row.get("_isAllPerfect") is True or row.get("isAllPerfect") is True:
        return 3
    if _int(_first_present(row, "_allPerfectCount", "allPerfectCount")) > 0:
        return 3
    if _int(_first_present(row, "_comboRank", "comboRank")) >= 2:
        return 3
    if row.get("_isFullCombo") is True or row.get("isFullCombo") is True:
        return 2
    if _int(_first_present(row, "_fullComboCount", "fullComboCount")) > 0:
        return 2
    if _int(_first_present(row, "_comboRank", "comboRank")) == 1:
        return 2
    if row.get("_isCleared") is True or row.get("isCleared") is True:
        return 1
    if _int(_first_present(row, "_clearCount", "clearCount")) > 0:
        return 1
    if _int(_first_present(row, "_highScore", "highScore")) > 0:
        return 1
    return 0


def extract_song_progress(player: dict[str, Any]) -> dict[tuple[int, str], int]:
    """``(music master id, difficulty)`` -> 0..3, keeping the best result.

    Status 0 is not stored; a missing key means "not cleared", which keeps the
    map small even for a complete save.
    """
    result: dict[tuple[int, str], int] = {}

    def put(song_id: int, difficulty: str, status: int) -> None:
        if song_id <= 0 or status <= 0:
            return
        key = (song_id, difficulty)
        if status > result.get(key, 0):
            result[key] = status

    for list_key in SONG_LIST_KEYS:
        entries = player.get(list_key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            song_id = _int(_first_present(entry, *SONG_ID_KEYS))
            if song_id <= 0:
                continue
            sub_list = next(
                (
                    entry.get(key)
                    for key in SONG_SUB_LIST_KEYS
                    if isinstance(entry.get(key), list)
                ),
                None,
            )
            if isinstance(sub_list, list):
                for index, sub_row in enumerate(sub_list):
                    if not isinstance(sub_row, dict):
                        continue
                    difficulty = _resolve_difficulty(
                        _first_present(sub_row, *DIFFICULTY_KEYS), index
                    )
                    if difficulty:
                        put(song_id, difficulty, _row_status(sub_row))
            else:
                difficulty = _resolve_difficulty(
                    _first_present(entry, *DIFFICULTY_KEYS)
                )
                if difficulty:
                    put(song_id, difficulty, _row_status(entry))
    return result


@dataclass
class SaveSummary:
    """The small, cacheable answer; the raw player object is not part of it."""

    character_exps: dict[int, int]
    character_ranks: dict[int, int]
    song_progress: dict[tuple[int, str], int]
    fetched_at: float = 0.0
    issues: list[str] = field(default_factory=list)


def build_summary(
    player: dict[str, Any],
    rank_rows: Iterable[tuple[int, int]],
    character_ids: Iterable[int],
) -> SaveSummary:
    """Character ranks for every playable character plus the song map.

    A character missing from ``_characters`` has zero experience; the rank
    table's first row is rank 1, so it still gets a rank rather than a gap.
    """
    rows = list(rank_rows)
    exps = character_exps(player)
    ranks: dict[int, int] = {}
    if rows:
        for character_id in character_ids:
            rank = rank_for_exp(rows, exps.get(character_id, 0))
            if rank is not None:
                ranks[character_id] = rank
    return SaveSummary(
        character_exps=exps,
        character_ranks=ranks,
        song_progress=extract_song_progress(player),
    )


@dataclass
class DifficultyProgress:
    total: int = 0
    cleared: int = 0
    full_combo: int = 0
    all_perfect: int = 0

    @property
    def not_cleared(self) -> int:
        return max(0, self.total - self.cleared)

    def as_dict(self) -> dict[str, int]:
        return {
            "total": self.total,
            "cleared": self.cleared,
            "full_combo": self.full_combo,
            "all_perfect": self.all_perfect,
            "not_cleared": self.not_cleared,
        }


@dataclass
class SongProgressSummary:
    """Cumulative counts: cleared includes FC/AP, FC includes AP."""

    by_difficulty: dict[str, DifficultyProgress] = field(default_factory=dict)
    levels: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(item.total for item in self.by_difficulty.values())

    @property
    def cleared(self) -> int:
        return sum(item.cleared for item in self.by_difficulty.values())

    @property
    def full_combo(self) -> int:
        return sum(item.full_combo for item in self.by_difficulty.values())

    @property
    def all_perfect(self) -> int:
        return sum(item.all_perfect for item in self.by_difficulty.values())

    def as_dict(self) -> dict[str, Any]:
        return {
            "by_difficulty": {
                key: value.as_dict() for key, value in self.by_difficulty.items()
            },
            "levels": self.levels,
            "total": self.total,
            "cleared": self.cleared,
            "full_combo": self.full_combo,
            "all_perfect": self.all_perfect,
        }


def summarize_songs(
    progress: dict[tuple[int, str], int],
    charts: Iterable[tuple[int, str, str, int]],
) -> SongProgressSummary:
    """Counts every released chart, not just the ones the save lists.

    ``charts`` items are ``(music_id, difficulty, level_label, level_value)``.
    A chart the save does not mention is counted as not cleared, which is what
    the game shows.
    """
    summary = SongProgressSummary(
        by_difficulty={key: DifficultyProgress() for key in DIFFICULTY_ORDER}
    )
    level_buckets: dict[tuple[str, float], DifficultyProgress] = {}
    for song_id, difficulty, level_label, level_value in charts:
        bucket = summary.by_difficulty.get(difficulty)
        if bucket is None or level_value <= 0:
            continue
        status = progress.get((song_id, difficulty), 0)
        bucket.total += 1
        if status >= 1:
            bucket.cleared += 1
        if status >= 2:
            bucket.full_combo += 1
        if status >= 3:
            bucket.all_perfect += 1
        level_key = (str(level_label or level_value), float(level_value))
        level_bucket = level_buckets.get(level_key)
        if level_bucket is None:
            level_bucket = level_buckets[level_key] = DifficultyProgress()
        level_bucket.total += 1
        if status >= 1:
            level_bucket.cleared += 1
        if status >= 2:
            level_bucket.full_combo += 1
        if status >= 3:
            level_bucket.all_perfect += 1

    summary.levels = [
        {
            "level": label,
            "level_value": value,
            **bucket.as_dict(),
        }
        for (label, value), bucket in sorted(
            level_buckets.items(), key=lambda item: item[0][1], reverse=True
        )
    ]
    return summary
