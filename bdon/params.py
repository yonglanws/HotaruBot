"""Argument normalisation shared by the query commands.

The rank syntax mirrors Haruki (``1-10`` closed ranges) plus moebot's ``1k`` /
``1w`` / ``#`` shorthands, so a Haruki user can paste the same argument here.
"""

from __future__ import annotations

import math
import re

# The cloud endpoint accepts at most 100 ranks per request
# (internal/service/query.go: EventRanking). Never raise this without changing
# the backend validation first.
MAX_RANKS = 100
# Guards against absurd inputs such as ``1-999999999`` or ``999999999999w``
# before they reach the upstream URL.
MAX_RANK_VALUE = 10_000_000

# Haruki's 常用名次 ladder for a normal (non world-link) ranking
# (Haruki-Cloud/internal/pjsk/handler/sk_parse.go: defaultSKRanksNormal).
# Our events have no world-link chapters, so one ladder is enough.
DEFAULT_RANKS: tuple[int, ...] = (
    1, 2, 3, 4, 5, 6, 7, 8, 9, 10,
    20, 30, 40, 50, 100, 200, 300, 400, 500,
    1000, 1500, 2000, 2500, 3000, 4000, 5000,
    10000, 20000, 30000, 40000, 50000,
    100000, 200000, 300000,
)
DEFAULT_RANK_SPEC = ",".join(str(rank) for rank in DEFAULT_RANKS)

# Token separators: ASCII and full-width commas, the Chinese enumeration comma,
# semicolons and whitespace. ``/`` is included because players copy rank lists
# out of other bots in that shape.
_SEPARATORS = re.compile(r"[,，、;；/]+|\s+")
# Range separators: hyphen, tilde (ASCII and full-width), en/em dash, 至/到.
_RANGE_CHARS = "-~～–—－至到"
_RANGE = re.compile(rf"^(?P<first>.+?)\s*[{_RANGE_CHARS}]\s*(?P<last>.+)$")
# Spaces hugging a range separator are noise ("1 - 10" means "1-10"); spaces
# between plain ranks are separators and must survive.
_TIGHTEN_RANGE = re.compile(rf"\s*([{_RANGE_CHARS}])\s*")
_NUMBER = re.compile(r"^(?P<value>[0-9]{1,12}(?:\.[0-9]{1,6})?)\s*(?P<unit>[kKwW万]?)$")
_UNIT_MULTIPLIER = {"": 1, "k": 1_000, "K": 1_000, "w": 10_000, "W": 10_000, "万": 10_000}


class RankSpecError(ValueError):
    """A rank argument the user has to fix. The message is shown verbatim."""


def _parse_single(token: str) -> int:
    """``#1`` / ``100`` / ``1k`` / ``2.5w`` -> a positive int."""
    text = token.strip().lstrip("#＃").strip()
    if not text:
        raise RankSpecError("名次不能为空。")
    match = _NUMBER.match(text)
    if match is None:
        raise RankSpecError(f"无法识别的名次「{token}」。可用写法：1、1-10、1k、1w、#1。")
    value = float(match.group("value")) * _UNIT_MULTIPLIER[match.group("unit")]
    if not math.isfinite(value):
        raise RankSpecError(f"名次「{token}」超出上限 {MAX_RANK_VALUE}。")
    rank = int(value)
    if rank <= 0:
        raise RankSpecError("名次必须是正整数。")
    if rank != value:
        raise RankSpecError(f"名次「{token}」不是整数。")
    if rank > MAX_RANK_VALUE:
        raise RankSpecError(f"名次「{token}」超出上限 {MAX_RANK_VALUE}。")
    return rank


def parse_rank_spec(
    text: str | None,
    *,
    limit: int = MAX_RANKS,
    default: tuple[int, ...] = DEFAULT_RANKS,
) -> list[int]:
    """Parses a rank argument into a sorted, de-duplicated list of ranks.

    Accepts ``1,10,100`` / ``1-10`` / ``1k`` / ``1w`` / ``#1`` and any mix of
    them (``1-10,20,1k``). Blank input returns ``default``.

    Raises:
        RankSpecError: on an unparsable token, a non-positive rank, a reversed
            range, or more than ``limit`` distinct ranks.
    """
    if text is None or not str(text).strip():
        ranks = list(default)
        if len(ranks) > limit:
            raise RankSpecError(f"默认名次超过上限 {limit} 个。")
        return ranks

    values: list[int] = []
    for token in _SEPARATORS.split(_TIGHTEN_RANGE.sub(r"\1", str(text))):
        token = token.strip()
        if not token:
            continue
        range_match = _RANGE.match(token)
        if range_match is not None:
            first = _parse_single(range_match.group("first"))
            last = _parse_single(range_match.group("last"))
            if first > last:
                raise RankSpecError(f"名次区间「{token}」的起始值不能大于结束值。")
            if last - first + 1 > limit:
                raise RankSpecError(f"名次区间「{token}」超过 {limit} 个。")
            values.extend(range(first, last + 1))
            continue
        values.append(_parse_single(token))

    if not values:
        raise RankSpecError("没有解析出任何名次。")
    ranks = sorted(set(values))
    if len(ranks) > limit:
        raise RankSpecError(f"一次最多查询 {limit} 个不同名次（当前 {len(ranks)} 个）。")
    return ranks


def format_rank_spec(ranks: list[int] | tuple[int, ...]) -> str:
    """Serialises ranks for the cloud ``ranks`` query parameter."""
    return ",".join(str(int(rank)) for rank in ranks)
