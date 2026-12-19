"""Reads an authorised MoeNotes save: character ranks and song achievements.

The save is a gzip-compressed ``_player`` JSON object.  Only the two answers
the game does not expose through its profile API are derived here; the raw
player object is never written to disk or logged, and callers keep only the
small summary.
"""

from __future__ import annotations

import gzip
import io
import zlib
from dataclasses import dataclass, field
from typing import Any, Iterable

from .numeric import coerce_int, strict_json_loads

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
SONG_ID_KEYS: tuple[str, ...] = ("_liveMusicId", "_mLiveMusicId", "_musicId", "_masterId", "_id")
DIFFICULTY_KEYS: tuple[str, ...] = ("_difficulty", "_liveDifficulty")
CLEARED_STATUS_KEYS: dict[str, tuple[str, ...]] = {
    difficulty: (
        f"_{difficulty}ClearedStatus",
        f"{difficulty}ClearedStatus",
        f"_{difficulty}ClearStatus",
        f"{difficulty}ClearStatus",
    )
    for difficulty in DIFFICULTY_ORDER
}


class SaveError(RuntimeError):
    """A save that cannot be read, with a message safe to show the user."""


def _int(value: Any, default: int = 0) -> int:
    return coerce_int(value, default)


def _first_present(row: dict[str, Any], *keys: str) -> Any:
    """The first key whose value is not ``None`` (JSON null / missing)."""
    for key in keys:
        value = row.get(key)
        if value is not None:
            return value
    return None


def _sub_lists(entry: dict[str, Any]) -> list[list[Any]]:
    """All nested per-difficulty result lists carried by one song row."""
    return [
        value
        for key in SONG_SUB_LIST_KEYS
        if isinstance((value := entry.get(key)), list)
    ]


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
    # Stream the decompression so a gzip bomb is stopped at 32 MiB instead of
    # being expanded into memory first.
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = stream.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_JSON_BYTES:
                    raise SaveError("存档解压后超过 32 MiB 上限")
                chunks.append(chunk)
            data = b"".join(chunks)
    except SaveError:
        raise
    except (OSError, EOFError, zlib.error) as exc:
        raise SaveError("存档不是有效的 gzip 文件") from exc
    try:
        payload = strict_json_loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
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


def _resolve_difficulty(
    raw: Any, index: int | None = None, *, one_based: bool = False
) -> str | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        if one_based:
            if 1 <= raw <= 4:
                return ONE_BASED_DIFFICULTY[raw - 1]
            return None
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
    if raw is None and index is not None and 0 <= index <= 3:
        return NUMERIC_DIFFICULTY.get(index)
    return None


def _cleared_status_rank(value: Any) -> int:
    """Map LiveClearedStatus (0/5/10/15/20/30) to 0..3.

    15 is an assisted Full Combo and counts as cleared; this matches the
    official site extractor and the cloud progression parser.
    """
    status = _int(value)
    if status >= 30:
        return 3
    if status >= 20:
        return 2
    if status >= 10:
        return 1
    return 0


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


def _difficulty_scheme(sub_list: list[Any]) -> bool:
    """Whether one numeric difficulty sub-list is 1-based (EZ=1..EX=4).

    Explicit ``0`` always means zero-based and explicit ``4`` means one-based,
    regardless of key spelling. A partial list containing only 1..3 has no
    ``4`` to key on: numeric ``_liveDifficulty`` rows are the live 1-based
    encoding and stay one-based even when only easy/normal/hard are present,
    while legacy ``_difficulty`` rows keep the zero-based reading (for example
    a single ``_difficulty: 1`` is normal, not easy). Evaluated once per list
    so every row in the same sub-list uses the same mapping.
    """
    rows: list[tuple[int, int, str]] = []
    for index, sub_row in enumerate(sub_list):
        if not isinstance(sub_row, dict):
            continue
        raw = _first_present(sub_row, *DIFFICULTY_KEYS)
        if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= 4:
            field = "_difficulty" if sub_row.get("_difficulty") is not None else "_liveDifficulty"
            rows.append((index, raw, field))
    if not rows:
        return False
    values = {raw for _, raw, _ in rows}
    if 0 in values:
        return False
    if 4 in values:
        return True
    return any(field == "_liveDifficulty" for _, _, field in rows)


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
            # The live save stores one row per song with a status field for
            # each difficulty (for example _expertClearedStatus: 10/15/20/30).
            for difficulty, keys in CLEARED_STATUS_KEYS.items():
                raw = _first_present(entry, *keys)
                if raw is not None:
                    put(song_id, difficulty, _cleared_status_rank(raw))
            sub_lists = _sub_lists(entry)
            if sub_lists:
                for sub_list in sub_lists:
                    one_based = _difficulty_scheme(sub_list)
                    for index, sub_row in enumerate(sub_list):
                        if not isinstance(sub_row, dict):
                            continue
                        difficulty = _resolve_difficulty(
                            _first_present(sub_row, *DIFFICULTY_KEYS), index,
                            one_based=one_based,
                        )
                        if difficulty:
                            put(song_id, difficulty, _row_status(sub_row))
                        for name, keys in CLEARED_STATUS_KEYS.items():
                            raw = _first_present(sub_row, *keys)
                            if raw is not None:
                                put(song_id, name, _cleared_status_rank(raw))
            else:
                difficulty = _resolve_difficulty(
                    _first_present(entry, *DIFFICULTY_KEYS)
                )
                if difficulty:
                    put(song_id, difficulty, _row_status(entry))
    return result


@dataclass(frozen=True)
class OwnedCard:
    """One member/support card as the save describes it (no raw rows kept)."""

    master_id: int
    exp: int
    awake: int = 0
    rank: int = 0


@dataclass(frozen=True)
class SaveDeck:
    """One saved deck from the player's own save (card master IDs only)."""

    name: str
    member_card_ids: tuple[int, ...]
    support_card_ids: tuple[int, ...]
    leader_member_card_id: int = 0
    source: str = ""


def _valid_deck_row(row: Any, player: dict[str, Any], source: str) -> SaveDeck | None:
    if not isinstance(row, dict):
        return None
    member_values = row.get("_memberCardIDs")
    if not isinstance(member_values, (list, tuple)):
        member_values = []
    support_values = row.get("_supportCardIDs")
    if not isinstance(support_values, (list, tuple)):
        support_values = []
    members = [_int(value) for value in member_values[:5]]
    supports = [_int(value) for value in support_values[:5]]
    if not any(value > 0 for value in members):
        return None
    members = (members + [0] * 5)[:5]
    supports = (supports + [0] * 5)[:5]
    leader = _int(row.get("_leaderMemberCardId"))
    if leader <= 0 and source == "last_live":
        leader = _int(player.get("_lastLiveDeckLeaderMemberCardId"))
    if leader <= 0 and len(members) > 2:
        leader = members[2]
    raw_name = row.get("_name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    return SaveDeck(
        name=name,
        member_card_ids=tuple(members),
        support_card_ids=tuple(supports),
        leader_member_card_id=leader,
        source=source,
    )


def extract_deck(player: dict[str, Any]) -> SaveDeck | None:
    """The last-used or default main deck from a raw ``_player`` object."""
    last = _valid_deck_row(player.get("_lastLiveDeck"), player, "last_live")
    if last is not None:
        return last
    decks = player.get("_decks")
    if not isinstance(decks, list):
        return None
    first: SaveDeck | None = None
    for row in decks:
        deck = _valid_deck_row(row, player, "main")
        if deck is None:
            continue
        if _int(row.get("_id")) == 1:
            return deck
        if first is None:
            first = deck
    return first


HIGH_SCORE_KEYS: dict[str, tuple[str, ...]] = {
    "easy": ("_highScoreOnEasy", "_highScoreEasy"),
    "normal": ("_highScoreOnNormal", "_highScoreNormal"),
    "hard": ("_highScoreOnHard", "_highScoreHard"),
    "expert": ("_highScoreOnExpert", "_highScoreExpert"),
}


def extract_high_scores(player: dict[str, Any]) -> dict[int, int]:
    """``music master id`` -> the best score across its difficulties."""
    result: dict[int, int] = {}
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
            score = _int(_first_present(entry, "_highScore", "highScore"))
            for keys in HIGH_SCORE_KEYS.values():
                score = max(score, _int(_first_present(entry, *keys)))
            for sub_list in _sub_lists(entry):
                for sub_row in sub_list:
                    if not isinstance(sub_row, dict):
                        continue
                    score = max(score, _int(_first_present(sub_row, "_highScore", "highScore")))
                    for keys in HIGH_SCORE_KEYS.values():
                        score = max(score, _int(_first_present(sub_row, *keys)))
            if score > 0:
                result[song_id] = max(result.get(song_id, 0), score)
    return result


RATING_KEYS: tuple[str, ...] = (
    "_highScoreRating",
    "_highScoreRate",
    "_musicRate",
    "_songRate",
)


def extract_top_high_score_ratings(player: dict[str, Any]) -> dict[int, int]:
    """``_topHighScoreRatings`` -> ``music master id`` -> its rating value.

    The game stores the charts that count towards the overall High Score
    Rating in this list, so it is kept separate from the per-song ratings.
    """
    result: dict[int, int] = {}
    entries = player.get("_topHighScoreRatings")
    if not isinstance(entries, list):
        return result
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        song_id = _int(
            _first_present(
                entry,
                "_mstLiveMusicId",
                "_liveMusicId",
                "_musicId",
                "_masterId",
            )
        )
        rating = _int(_first_present(entry, *RATING_KEYS, "_rating"))
        if song_id > 0 and rating > 0:
            result[song_id] = max(result.get(song_id, 0), rating)
    return result


def extract_song_high_score_ratings(player: dict[str, Any]) -> dict[int, int]:
    """``music master id`` -> its best per-song High Score Rating.

    Some exports write the rating on each ``_liveMusics`` row instead of a
    separate list; read the row and its difficulty sub-rows and keep the best.
    """
    result: dict[int, int] = {}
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
            rating = _int(_first_present(entry, *RATING_KEYS))
            for sub_list in _sub_lists(entry):
                for sub_row in sub_list:
                    if isinstance(sub_row, dict):
                        rating = max(
                            rating, _int(_first_present(sub_row, *RATING_KEYS))
                        )
            if rating > 0:
                result[song_id] = max(result.get(song_id, 0), rating)
    return result


def extract_owned_cards(
    player: dict[str, Any], key: str, with_awake: bool
) -> list[OwnedCard]:
    """Current member/support cards, de-duplicated by master id."""
    entries = player.get(key)
    result: dict[int, OwnedCard] = {}
    if not isinstance(entries, list):
        return []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        master_id = _int(_first_present(entry, "_masterId", "_id"))
        if master_id <= 0:
            continue
        exp = _int(entry.get("_exp"))
        awake = _int(entry.get("_awakeCount")) if with_awake else 0
        rank = _int(entry.get("_rank"))
        previous = result.get(master_id)
        if previous is None:
            result[master_id] = OwnedCard(master_id, exp, awake, rank)
        else:
            result[master_id] = OwnedCard(
                master_id,
                max(previous.exp, exp),
                max(previous.awake, awake),
                max(previous.rank, rank),
            )
    return [result[key] for key in sorted(result)]


def has_arena_block(player: dict[str, Any]) -> bool:
    """Whether the save carries an arena section at all (even an empty one)."""
    return any("arena" in str(key).lower() for key in player)


def extract_arena_progress(
    player: dict[str, Any],
) -> tuple[dict[int, int], dict[int, int]]:
    """Per-band arena rank / LP when the save happens to carry an arena block.

    Arena progress is normally server-side; the public profile API and the
    saves seen so far do not include it.  Read any ``*arena*`` list/dict
    defensively so a future export starts working without a schema change.
    A row with zero AP is still recorded so the card can show the lowest tier.
    """
    ranks: dict[int, int] = {}
    points: dict[int, int] = {}

    def take(row: dict[str, Any], band_hint: Any = None) -> None:
        band_id = _int(
            _first_present(
                row,
                "_bandId",
                "_bandID",
                "_band",
                "_leagueId",
                "_arenaLeagueId",
                "_masterId",
            )
        )
        if band_id <= 0:
            band_id = _int(band_hint)
        if band_id <= 0:
            return
        rank = _int(
            _first_present(
                row,
                "_rank",
                "_rankId",
                "_arenaRank",
                "_arenaRankId",
                "_leagueRank",
                "_tier",
                "_grade",
            )
        )
        value = _int(
            _first_present(
                row,
                "_lp",
                "_point",
                "_arenaPoint",
                "_leaguePoint",
                "_ap",
                "_arenaAp",
                "_gekisouPoint",
            )
        )
        if rank > 0:
            ranks[band_id] = max(ranks.get(band_id, 0), rank)
        points[band_id] = max(points.get(band_id, 0), value)

    for key, value in player.items():
        if "arena" not in str(key).lower():
            continue
        if isinstance(value, list):
            for row in value:
                if isinstance(row, dict):
                    take(row)
        elif isinstance(value, dict):
            take(value)
            for band_key, row in value.items():
                if isinstance(row, dict):
                    take(row, band_key)
    return ranks, points


def extract_mission_stage_counts(player: dict[str, Any]) -> dict[int, int]:
    """``_missionLiveStages`` rows per band (0 = rows without a band id)."""
    entries = player.get("_missionLiveStages")
    counts: dict[int, int] = {}
    if not isinstance(entries, list):
        return counts
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        band_id = _int(_first_present(entry, "_bandId", "_bandID"))
        counts[band_id or 0] = counts.get(band_id or 0, 0) + 1
    return counts


@dataclass
class SaveSummary:
    """The small, cacheable answer; the raw player object is not part of it."""

    character_exps: dict[int, int]
    character_ranks: dict[int, int]
    song_progress: dict[tuple[int, str], int]
    high_scores: dict[int, int] = field(default_factory=dict)
    top_high_score_ratings: dict[int, int] = field(default_factory=dict)
    song_high_score_ratings: dict[int, int] = field(default_factory=dict)
    member_cards: list[OwnedCard] = field(default_factory=list)
    support_cards: list[OwnedCard] = field(default_factory=list)
    arena_ranks: dict[int, int] = field(default_factory=dict)
    arena_lp: dict[int, int] = field(default_factory=dict)
    arena_present: bool = False
    mission_stage_counts: dict[int, int] = field(default_factory=dict)
    deck: SaveDeck | None = None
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
    arena_ranks, arena_lp = extract_arena_progress(player)
    return SaveSummary(
        character_exps=exps,
        character_ranks=ranks,
        song_progress=extract_song_progress(player),
        high_scores=extract_high_scores(player),
        top_high_score_ratings=extract_top_high_score_ratings(player),
        song_high_score_ratings=extract_song_high_score_ratings(player),
        member_cards=extract_owned_cards(player, "_memberCards", True),
        support_cards=extract_owned_cards(player, "_supportCards", False),
        arena_ranks=arena_ranks,
        arena_lp=arena_lp,
        arena_present=has_arena_block(player),
        mission_stage_counts=extract_mission_stage_counts(player),
        deck=extract_deck(player),
    )


def _int_dict(raw: Any) -> dict[int, int]:
    result: dict[int, int] = {}
    if not isinstance(raw, dict):
        return result
    for key, value in raw.items():
        k = _int(key)
        if k >= 0:
            result[k] = _int(value)
    return result


def summary_from_progression(
    payload: dict[str, Any],
    rank_rows: Iterable[tuple[int, int]],
    character_ids: Iterable[int],
) -> SaveSummary:
    """Builds a ``SaveSummary`` from ``ournotes-cloud`` ``/v1/saves/progression``."""
    rows = list(rank_rows)
    exps = {k: v for k, v in _int_dict(payload.get("characterExps")).items() if k > 0}
    ranks: dict[int, int] = {}
    if rows:
        for character_id in character_ids:
            rank = rank_for_exp(rows, exps.get(character_id, 0))
            if rank is not None:
                ranks[character_id] = rank

    song_progress: dict[tuple[int, str], int] = {}
    raw_song_progress = payload.get("songProgress")
    if not isinstance(raw_song_progress, (list, tuple)):
        raw_song_progress = ()
    for entry in raw_song_progress:
        if not isinstance(entry, dict):
            continue
        music_id = _int(entry.get("musicId"))
        difficulty = str(entry.get("difficulty") or "").strip().lower()
        status = _int(entry.get("status"))
        if music_id > 0 and difficulty in DIFFICULTY_ORDER and status > 0:
            key = (music_id, difficulty)
            if status > song_progress.get(key, 0):
                song_progress[key] = status

    member_rows = payload.get("memberCards")
    if not isinstance(member_rows, (list, tuple)):
        member_rows = ()
    support_rows = payload.get("supportCards")
    if not isinstance(support_rows, (list, tuple)):
        support_rows = ()
    member_cards = [
        OwnedCard(
            master_id=_int(row.get("masterId")),
            exp=_int(row.get("exp")),
            awake=_int(row.get("awake")),
            rank=_int(row.get("rank")),
        )
        for row in member_rows
        if isinstance(row, dict) and _int(row.get("masterId")) > 0
    ]
    support_cards = [
        OwnedCard(
            master_id=_int(row.get("masterId")),
            exp=_int(row.get("exp")),
            awake=0,
            rank=_int(row.get("rank")),
        )
        for row in support_rows
        if isinstance(row, dict) and _int(row.get("masterId")) > 0
    ]
    deck_raw = payload.get("deck")
    deck: SaveDeck | None = None
    if isinstance(deck_raw, dict):
        raw_members = deck_raw.get("memberCardIds")
        raw_supports = deck_raw.get("supportCardIds")
        if not isinstance(raw_members, (list, tuple)):
            raw_members = ()
        if not isinstance(raw_supports, (list, tuple)):
            raw_supports = ()
        members = tuple(_int(value) for value in raw_members)
        supports = tuple(_int(value) for value in raw_supports)
        if any(value > 0 for value in members):
            members = (members + (0,) * 5)[:5]
            supports = (supports + (0,) * 5)[:5]
            leader = _int(deck_raw.get("leaderMemberCardId"))
            if leader <= 0 and len(members) > 2:
                leader = members[2]
            deck = SaveDeck(
                name=str(deck_raw.get("name") or "").strip(),
                member_card_ids=members,
                support_card_ids=supports,
                leader_member_card_id=leader,
                source=str(deck_raw.get("source") or "").strip(),
            )
    return SaveSummary(
        character_exps=exps,
        character_ranks=ranks,
        song_progress=song_progress,
        high_scores={
            k: v for k, v in _int_dict(payload.get("highScores")).items() if k > 0 and v > 0
        },
        top_high_score_ratings={
            k: v
            for k, v in _int_dict(payload.get("topHighScoreRatings")).items()
            if k > 0 and v > 0
        },
        song_high_score_ratings={
            k: v
            for k, v in _int_dict(payload.get("songHighScoreRatings")).items()
            if k > 0 and v > 0
        },
        member_cards=member_cards,
        support_cards=support_cards,
        arena_ranks={
            k: v for k, v in _int_dict(payload.get("arenaRanks")).items() if k > 0 and v > 0
        },
        arena_lp={k: v for k, v in _int_dict(payload.get("arenaLp")).items() if k > 0},
        arena_present=bool(payload.get("arenaPresent")),
        mission_stage_counts=_int_dict(payload.get("missionStageCounts")),
        deck=deck,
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
