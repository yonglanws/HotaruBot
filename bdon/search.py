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

from .numeric import parse_digits

PAGE_RE = re.compile(
    r"(?:^|\s)(?:-?p\s*(\d+)|第\s*(\d+)\s*页|页\s*(\d+)|#p(\d+))\s*$",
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
    raw_page = next((group for group in match.groups() if group), "")
    page = parse_digits(raw_page, max_digits=9) if raw_page else None
    if page is None or page < 1:
        page = 1
    return (query[: match.start()].strip(), page)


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
    from .aliases import extra_search_terms

    title = getattr(item, "title_for_search", "")
    haystack = getattr(item, "search_text", "")
    extras = " ".join(extra_search_terms(item))
    raw = f"{title} {haystack} {extras} {_display_id(item)} {getattr(item, 'id', '')}"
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


_CARD_RARITY_TOKENS: dict[str, int] = {
    "1星": 1, "一星": 1, "1★": 1,
    "2星": 2, "二星": 2, "两星": 2, "r": 2, "r卡": 2, "2★": 2,
    "3星": 3, "三星": 3, "sr": 3, "sr卡": 3, "3★": 3,
    "4星": 4, "四星": 4, "ssr": 4, "ssr卡": 4, "4★": 4,
}

_CARD_ATTR_ALIASES: dict[str, tuple[str, ...]] = {
    "powerful": ("power", "powerful", "红赤", "紅赤", "红", "紅", "火", "red", "力量"),
    "pure": ("pure", "翡翠", "绿", "綠", "风", "風", "green", "纯粹", "純粹"),
    "cool": ("cool", "绀碧", "紺碧", "蓝", "藍", "冰", "blue", "冷静", "冷靜"),
    "happy": ("happy", "山吹", "橙", "黄", "黃", "光", "yellow", "快乐", "快樂", "开心", "開心"),
    "cute": ("cute", "紫苑", "粉", "purple", "pink", "甜美", "可爱", "可愛"),
}

_ATTR_TOKEN_TO_TERMS: dict[str, tuple[str, ...]] = {
    alias: terms
    for terms in _CARD_ATTR_ALIASES.values()
    for alias in terms
}

_LIMITED_TOKENS: dict[str, tuple[str, ...]] = {
    "限定": ("限定", "limited"),
    "常驻": ("常驻", "常駐", "permanent"),
    "常駐": ("常驻", "常駐", "permanent"),
    "活动": ("活动", "活動", "event", "报酬", "報酬"),
    "活動": ("活动", "活動", "event", "报酬", "報酬"),
    "生日": ("生日", "birthday"),
    "fes": ("fes", "梦幻祭", "夢幻祭"),
}

_SONG_DIFF_TOKENS: dict[str, str] = {
    "ez": "easy", "easy": "easy",
    "nm": "normal", "normal": "normal",
    "hd": "hard", "hard": "hard",
    "ex": "expert", "expert": "expert",
}

_BPM_FILTER_RE = re.compile(r"bpm(>=|<=|>|<|=)?(\d{2,3})(?:-(\d{2,3}))?", re.IGNORECASE)


def has_bpm_filter(raw_query: str) -> bool:
    """Whether a public song query asks for BPM filtering."""
    query, _page = parse_page(unicodedata.normalize("NFKC", raw_query or ""))
    return any(_BPM_FILTER_RE.fullmatch(token) for token in normalise(query).split())


def _match_card_filters(
    items: Sequence[Any], tokens: list[str]
) -> tuple[list[Any], list[str]] | None:
    rarities: set[int] = set()
    attr_terms: set[str] = set()
    limited_mode: str = ""
    years: set[int] = set()
    remaining: list[str] = []

    for tok in tokens:
        low = tok.lower()
        if low in _CARD_RARITY_TOKENS:
            rarities.add(_CARD_RARITY_TOKENS[low])
            continue
        if low in _ATTR_TOKEN_TO_TERMS:
            attr_terms.update(_ATTR_TOKEN_TO_TERMS[low])
            continue
        if low in _LIMITED_TOKENS:
            limited_mode = low
            continue
        ym = re.fullmatch(r"(20[123]\d)年?", low)
        if ym:
            years.add(int(ym.group(1)))
            continue
        remaining.append(tok)

    if not (rarities or attr_terms or limited_mode or years):
        return None

    filtered: list[Any] = []
    for item in items:
        if rarities and getattr(item, "rarity", None) not in rarities:
            continue
        if attr_terms:
            tlabel = normalise(str(getattr(item, "type_label", "") or ""))
            hay = normalise(str(getattr(item, "search_text", "") or ""))
            if not any(term in tlabel or term in hay for term in attr_terms):
                continue
        if years:
            sdt = getattr(item, "start_dt", None)
            if sdt is None or sdt.year not in years:
                continue
        if limited_mode:
            hay = normalise(
                f"{getattr(item, 'title_for_search', '')} {getattr(item, 'search_text', '')} "
                f"{getattr(item, 'gacha_voice', '')}"
            )
            if limited_mode == "常驻" or limited_mode == "常駐":
                if any(word in hay for word in ("限定", "limited", "生日", "birthday")):
                    continue
            else:
                want_words = _LIMITED_TOKENS[limited_mode]
                if not any(word in hay for word in want_words):
                    continue
        filtered.append(item)
    return filtered, remaining


def _match_song_filters(
    items: Sequence[Any], tokens: list[str]
) -> tuple[list[Any], list[str]] | None:
    diff_key: str = ""
    min_lv: float | None = None
    max_lv: float | None = None
    min_bpm: float | None = None
    max_bpm: float | None = None
    category_kw: str = ""
    remaining: list[str] = []

    for tok in tokens:
        low = tok.lower()
        if low in _SONG_DIFF_TOKENS:
            diff_key = _SONG_DIFF_TOKENS[low]
            continue
        m_diff_lv = re.fullmatch(r"(ez|nm|hd|ex|easy|normal|hard|expert)(>=|<=|>|<|=)?(\d{1,2})(?:-(\d{1,2}))?", low)
        if m_diff_lv:
            diff_key = _SONG_DIFF_TOKENS[m_diff_lv.group(1)]
            op = m_diff_lv.group(2) or ""
            v1 = float(m_diff_lv.group(3))
            v2 = m_diff_lv.group(4)
            if v2:
                lo, hi = min(v1, float(v2)), max(v1, float(v2))
                min_lv = lo if min_lv is None else max(min_lv, lo)
                max_lv = hi if max_lv is None else min(max_lv, hi)
            elif op in {">=", ">"}:
                bound = v1 + (0.1 if op == ">" else 0.0)
                min_lv = bound if min_lv is None else max(min_lv, bound)
            elif op in {"<=", "<"}:
                bound = v1 - (0.1 if op == "<" else 0.0)
                max_lv = bound if max_lv is None else min(max_lv, bound)
            else:
                min_lv = v1
                max_lv = v1
            continue
        m_lv = re.fullmatch(r"(?:lv)?(>=|<=|>|<|=)(\d{1,2})|(?:lv)?(\d{1,2})-(\d{1,2})|lv(\d{1,2})", low)
        if m_lv:
            if m_lv.group(1):
                op, val = m_lv.group(1), float(m_lv.group(2))
                if op in {">=", ">"}:
                    bound = val + (0.1 if op == ">" else 0.0)
                    min_lv = bound if min_lv is None else max(min_lv, bound)
                elif op in {"<=", "<"}:
                    bound = val - (0.1 if op == "<" else 0.0)
                    max_lv = bound if max_lv is None else min(max_lv, bound)
                else:
                    min_lv = val
                    max_lv = val
            elif m_lv.group(3):
                lo, hi = min(float(m_lv.group(3)), float(m_lv.group(4))), max(float(m_lv.group(3)), float(m_lv.group(4)))
                min_lv = lo if min_lv is None else max(min_lv, lo)
                max_lv = hi if max_lv is None else min(max_lv, hi)
            elif m_lv.group(5):
                val = float(m_lv.group(5))
                min_lv = val
                max_lv = val
            continue
        m_bpm = _BPM_FILTER_RE.fullmatch(low)
        if m_bpm:
            op = m_bpm.group(1) or ""
            b1 = float(m_bpm.group(2))
            b2 = m_bpm.group(3)
            if b2:
                min_bpm, max_bpm = min(b1, float(b2)), max(b1, float(b2))
            elif op in {">=", ">"}:
                min_bpm = b1 + (0.1 if op == ">" else 0.0)
            elif op in {"<=", "<"}:
                max_bpm = b1 - (0.1 if op == "<" else 0.0)
            else:
                min_bpm = b1 - 2.0
                max_bpm = b1 + 2.0
            continue
        if low in {"原创", "原創", "original"}:
            category_kw = "original"
            continue
        if low in {"翻唱", "cover"}:
            category_kw = "cover"
            continue
        remaining.append(tok)

    if not (diff_key or min_lv is not None or max_lv is not None or min_bpm is not None or max_bpm is not None or category_kw):
        return None

    filtered: list[Any] = []
    for song in items:
        if category_kw:
            cats = " ".join(str(c) for c in (getattr(song, "categories", ()) or ())) + " " + str(getattr(song, "type_label", "") or "")
            cats_low = cats.lower()
            if category_kw == "original" and not any(k in cats_low for k in ("original", "原创", "原創")):
                continue
            if category_kw == "cover" and not any(k in cats_low for k in ("cover", "翻唱")):
                continue
        if min_bpm is not None or max_bpm is not None:
            bpm_val = getattr(song, "bpm", None)
            if not isinstance(bpm_val, (int, float)) or isinstance(bpm_val, bool):
                bpm_val = getattr(song, "bpm_max", None)
            if not isinstance(bpm_val, (int, float)) or isinstance(bpm_val, bool):
                bpm_val = getattr(song, "bpm_min", None)
            if not isinstance(bpm_val, (int, float)) or isinstance(bpm_val, bool):
                continue
            value = float(bpm_val)
            if min_bpm is not None and value < min_bpm:
                continue
            if max_bpm is not None and value > max_bpm:
                continue
        if diff_key or min_lv is not None or max_lv is not None:
            matched_diff = False
            for d in getattr(song, "difficulties", ()) or ():
                if diff_key and getattr(d, "key", "").lower() != diff_key:
                    continue
                lv = float(getattr(d, "level", 0) or 0)
                if min_lv is not None and lv < min_lv:
                    continue
                if max_lv is not None and lv > max_lv:
                    continue
                matched_diff = True
                break
            if not matched_diff:
                continue
        filtered.append(song)
    return filtered, remaining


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
    if kind in {"card", "support"}:
        filtered_res = _match_card_filters(items, tokens)
    elif kind == "song":
        filtered_res = _match_song_filters(items, tokens)
    else:
        filtered_res = None

    if filtered_res is not None:
        pool, remaining_tokens = filtered_res
        if not remaining_tokens:
            ordered = sorted(pool, key=lambda item: -int(getattr(item, "id", 0) or 0))
            if len(ordered) == 1:
                return Resolved(mode="detail", query=query, item=ordered[0], total=1, exact=False)
            return _list_result(ordered, query, page, page_size)
        if not pool:
            return Resolved(mode="list", query=query)
        rivals = _rival_vocabulary(pool)
        rem_query = " ".join(remaining_tokens)
        scored = []
        for item in pool:
            value = _score(item, rem_query, remaining_tokens, rivals)
            if value > 0:
                scored.append((value, item))
        scored.sort(key=lambda pair: (-pair[0], -int(getattr(pair[1], "id", 0) or 0)))
        if not scored:
            return Resolved(mode="list", query=query)
        if len(scored) == 1:
            return Resolved(mode="detail", query=query, item=scored[0][1], total=1, exact=False)
        return _list_result([item for _, item in scored], query, page, page_size)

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
