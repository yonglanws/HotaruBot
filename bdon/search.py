"""Keyword search for the query commands.

Lists are returned whole (pagination is not shown to users); the page arguments
remain only as a safety valve for a table larger than ``page_size``.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

PAGE_RE = re.compile(
    r"(?:^|\s)(?:-p\s*(\d+)|第\s*(\d+)\s*页|页\s*(\d+)|#p(\d+))\s*$",
    re.IGNORECASE,
)

# Near-misses people type: romaji without macrons, swapped vowels, extra
# trailing characters. Anything at or above this ratio counts as a match.
FUZZY_RATIO = 0.78

# Character names live in one crowded romaji namespace, so a plain ratio is a
# poor discriminator: "tomori" scores 0.77 against the other characters' names
# "timoris" / "mortis" / "amoris", and "saki" scores 0.75 against "taki". A fuzzy
# hit therefore has to beat the *other* words that also resemble the query by a
# clear margin, otherwise it is a coincidence and the item is dropped. Names
# that share a spelling family ("amoris", "doloris", "mortis", "timoris") can
# never clear the margin against each other, which is exactly the intent.
RIVAL_MARGIN = 0.09


def normalise(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def _strip_marks(value: str) -> str:
    """Drops macrons and tone marks so 'rāna' matches 'rana'."""
    return (
        value.replace("ā", "a")
        .replace("ī", "i")
        .replace("ū", "u")
        .replace("ē", "e")
        .replace("ō", "o")
    )


def parse_page(query: str) -> tuple[str, int]:
    """Strips a trailing ``-p2`` / ``第2页`` / ``页2`` and returns the 1-based page."""
    match = PAGE_RE.search(query or "")
    if not match:
        return (query or "").strip(), 1
    page = next((int(group) for group in match.groups() if group), 1)
    return (query[: match.start()].strip(), max(1, page))


@dataclass
class Resolved:
    mode: str  # "detail" | "list"
    query: str = ""
    item: Any | None = None
    items: list[Any] = field(default_factory=list)
    total: int = 0
    page: int = 1
    pages: int = 1
    suggestions: list[Any] = field(default_factory=list)
    exact: bool = False
    # Rows dropped by cap_items(); the page prints a "too many results" hint.
    overflow: int = 0


def cap_items(resolved: Resolved, limit: int) -> Resolved:
    """Returns ``resolved`` with at most ``limit`` rows.

    Every list is one image and the render service rejects bodies over 32 MiB,
    so a broad keyword must not push the whole table into a single page. The
    total is left untouched so the page can still say how many matched.
    """
    if limit <= 0 or resolved.mode != "list" or len(resolved.items) <= limit:
        return resolved
    return replace(
        resolved, items=list(resolved.items[:limit]), overflow=len(resolved.items) - limit
    )


def _display_id(item: Any) -> str:
    """The number shown on the card; songs are 100001+ in MasterData."""
    try:
        return str(item.display_id)
    except AttributeError:
        return str(item.id)


def _terms(item: Any) -> list[str]:
    """Every searchable word for one entry: title, aliases, band, role, ID."""
    title = getattr(item, "title_for_search", "")
    haystack = getattr(item, "search_text", "")
    raw = f"{title} {haystack} {_display_id(item)} {getattr(item, 'id', '')}"
    words = [normalise(word) for word in re.split(r"[\s,、/|]+", raw) if word.strip()]
    # Deduplicate while keeping the first (title) occurrence first.
    seen: set[str] = set()
    unique = []
    for word in words:
        if word not in seen:
            seen.add(word)
            unique.append(word)
    return unique


def _similarity(term: str, query: str) -> float:
    return difflib.SequenceMatcher(None, _strip_marks(term), _strip_marks(query)).ratio()


def _term_score(
    term: str,
    query: str,
    rivals: set[str] | frozenset[str] = frozenset(),
) -> int:
    """How well one searchable word answers the query. 0 means no match."""
    if not term or not query:
        return 0
    if term == query:
        return 1000
    # A term that starts with the query is the strongest partial match; this
    # covers CJK names and romanised aliases alike ("灯" -> "灯的表情1").
    if term.startswith(query):
        return 800 - (len(term) - len(query))
    if query in term:
        # A short romanised alias ("rts", "obl") is often just a fragment of an
        # English word ("curtsies", "hearts"). Only accept an interior hit when
        # the query is long enough that coincidence is implausible.
        if len(query) <= 4 and term.isascii() and not _word_boundary(query, term):
            return 0
        return 500 + len(query) * 4
    # Near-miss spelling: macrons dropped, one character off, or a typo. This is
    # the tier that mis-fires on character names, so it only counts when no other
    # known word resembles the query at least as closely.
    ratio = _similarity(term, query)
    if ratio < FUZZY_RATIO:
        return 0
    if _has_rival(term, query, ratio, rivals):
        return 0
    return int(400 * ratio)


def _word_boundary(query: str, term: str) -> bool:
    """True when ``query`` sits on a separator inside ``term``.

    MasterData titles arrive as whitespace-joined words, so a hit that starts
    right after a separator is a real word ("rts" in "rts special") while one
    buried inside a longer word is a coincidence.
    """
    index = term.find(query)
    if index <= 0:
        return True
    return not term[index - 1].isalnum()


def _score(
    item: Any,
    query: str,
    tokens: list[str],
    rivals: set[str] | frozenset[str] = frozenset(),
) -> int:
    terms = _terms(item)
    # Multi-word queries ("Ave Mujica", "高松灯 生日") have to be scored per token:
    # comparing the whole phrase against one word never matches, because terms are
    # already split on whitespace. The full phrase still wins when some item does
    # carry it verbatim.
    best = max((_term_score(term, query, rivals) for term in terms), default=0)
    if tokens and len(tokens) > 1:
        per_token = max(
            (_term_score(term, token, rivals) for token in tokens for term in terms),
            default=0,
        )
        best = max(best, per_token)
        haystack = normalise(getattr(item, "search_text", ""))
        term_set = set(terms)
        matched = sum(1 for token in tokens if token in haystack or token in term_set)
        if matched == 0:
            return 0
        if matched < len(tokens):
            return best // 2
        best += 200 + len(tokens) * 10
    return best


def _has_rival(
    term: str,
    query: str,
    ratio: float,
    rivals: set[str] | frozenset[str] = frozenset(),
) -> bool:
    """True when another known word matches the query at least as closely.

    ``rivals`` is the vocabulary of the current query (every searchable word of
    every candidate item), built once per ``resolve`` call. Without it a fuzzy
    hit has to be judged in a vacuum, which is what lets one character's romaji
    name answer a query for another.
    """
    if not rivals:
        return False
    for other in rivals:
        if other == term or len(other) < 3:
            continue
        if _similarity(other, query) - ratio > RIVAL_MARGIN:
            return True
    return False


def _rival_vocabulary(items: Sequence[Any]) -> set[str]:
    """Distinct lowercased words of every candidate, for rival detection."""
    words: set[str] = set()
    for item in items:
        for term in _terms(item):
            if len(term) >= 3:
                words.add(term)
    return words


def _fuzzy_suggestions(items: Sequence[Any], query: str, limit: int = 5) -> list[Any]:
    titles = [getattr(item, "title_for_search", "") for item in items]
    lowered = [title.lower() for title in titles]
    matches = difflib.get_close_matches(query.lower(), lowered, n=limit, cutoff=0.35)
    picked: list[Any] = []
    for match in matches:
        index = lowered.index(match)
        picked.append(items[index])
    if picked:
        return picked
    # A short prefix is often enough for CJK titles; otherwise show nothing
    # rather than unrelated newest entries.
    return [
        item
        for item in items
        if normalise(getattr(item, "title_for_search", "")).startswith(query.lower())
    ][:limit]


def unique_by_id(items: Sequence[Any]) -> list[Any]:
    """Keep the first row per raw MasterData ID in one region and kind."""
    unique: dict[int, Any] = {}
    for item in items:
        unique.setdefault(item.id, item)
    return list(unique.values())


def public_id_overrides(items: Sequence[Any], visible: Sequence[Any]) -> dict[int, str]:
    """Give colliding display IDs an exact, round-trippable public selector."""
    counts = Counter(key for item in items for key in {str(item.id), _display_id(item)})
    return {
        item.id: f"#{item.id}" if counts[str(item.id)] == 1 else f"#raw:{item.id}"
        for item in visible
        if counts[_display_id(item)] > 1
    }


def _list_result(items: Sequence[Any], query: str, page: int, page_size: int) -> Resolved:
    total = len(items)
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    start = (page - 1) * page_size
    return Resolved(
        mode="list", query=query, items=list(items[start : start + page_size]),
        total=total, page=page, pages=pages,
    )


def resolve(
    items: Sequence[Any],
    raw_query: str,
    page_size: int = 10_000,
    kind: str = "",
    *,
    public: bool = False,
) -> Resolved:
    """Resolve public catalog searches or keep legacy scoring for asset routes.

    Public callers pass rows unique by raw ID. Their ``#ID`` matches either
    numbering scheme exactly, while ``#raw:ID`` selects only the original row.
    Bare numbers still fall through to keyword scoring if there is no exact ID.
    """
    hash_query = unicodedata.normalize("NFKC", raw_query or "").strip() if public else ""
    id_only = hash_query.startswith("#")
    if id_only:
        query, page = hash_query, 1
    else:
        query, page = parse_page(raw_query or "")
        query = unicodedata.normalize("NFKC", query).strip()
    page_size = max(1, int(page_size))

    if public:
        raw_only = False
        number = query
        if id_only:
            # Do not parse a page suffix or fuzz a malformed explicit selector.
            selector = re.fullmatch(r"#(?:(raw):)?([0-9]+)", query, re.IGNORECASE | re.ASCII)
            if selector is None:
                return Resolved(mode="list", query=query)
            scheme, number = selector.groups()
            raw_only = scheme is not None
        if number.isdigit():
            matches = [
                item for item in items
                if str(item.id) == number or (not raw_only and _display_id(item) == number)
            ]
            if len(matches) == 1:
                return Resolved(mode="detail", query=query, item=matches[0], total=1, exact=True)
            if matches:
                matches.sort(key=lambda item: item.id)
                return _list_result(matches, query, page, page_size)
        if id_only:
            return Resolved(mode="list", query=query)
    else:
        # Outside public search the asset, chart and gacha paths retain their
        # existing lookup and keyword interpretation.
        query = query.lstrip("#").strip()
        if query.isdigit():
            exact = next(
                (item for item in items if str(item.id) == query or _display_id(item) == query),
                None,
            )
            if exact is not None:
                return Resolved(mode="detail", query=query, item=exact, total=1, exact=True)

    if not query:
        return _list_result(items, query, page, page_size)

    tokens = normalise(query).split()
    # Build the candidate vocabulary per resolve call so concurrent queries
    # never share or race on rival terms.
    rivals = _rival_vocabulary(items)
    scored = []
    for item in items:
        value = _score(item, normalise(query), tokens, rivals)
        if value > 0:
            scored.append((value, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1].id))

    if not scored:
        return Resolved(
            mode="list", query=query,
            suggestions=[] if public else _fuzzy_suggestions(items, query),
        )

    top_score, top_item = scored[0]
    title_exact = normalise(getattr(top_item, "title_for_search", "")) == normalise(query)
    # Only the legacy paths may prefer a leading exact title over other hits.
    if len(scored) == 1 or (not public and title_exact and scored[1][0] < top_score):
        return Resolved(
            mode="detail",
            query=query,
            item=top_item,
            total=len(scored),
            exact=title_exact,
        )

    return _list_result([item for _, item in scored], query, page, page_size)
