"""Per-band progression for the player profile card.

The public profile API only exposes level / favorites / profile-card images.
Band rank, High Score Rating and Gekisou Arena progress come from the linked
save instead:

* band rank / score: the current power of every owned member and support card
  of the band, summed and mapped through ``MasterBandRank`` (24 steps ->
  D1-D4 / C1-C4 / B1-B4 / A1-A4 / S1-S4 / SS1-SS4);
* High Score Rating: per band, the best saved song rating of each music type,
  summed and mapped through ``MasterLiveBandHighScoreRating``; the overall
  value sums the save's top ratings and maps through
  ``MasterLiveTotalHighScoreRating``;
* Gekisou Arena: the save's per-band AP / rank, mapped through
  ``MasterArenaRank``.  Server ranking is not part of the save, so it stays
  empty instead of being guessed.
"""

from __future__ import annotations

import math
import struct
from typing import Any, Callable, Iterable, Mapping

from .models import Dataset
from .numeric import coerce_int
from .save import OwnedCard, SaveSummary

TableReader = Callable[[str, str], list[dict[str, Any]]]
GRADE_ORDER = {"D": 0, "C": 1, "B": 2, "A": 3, "S": 4, "SS": 5}
# MasterBandRank has 24 steps: D1-D4, C1-C4, B1-B4, A1-A4, S1-S4, SS1-SS4.
BAND_RANK_GRADES = ("D", "C", "B", "A", "S", "SS")
# MasterLiveBandHighScoreRating / MasterLiveTotalHighScoreRating use three
# medal grades and six steps (0-V) each.
HSR_GRADE_LABELS = ("青铜", "白银", "黄金")
HSR_GRADE_KINDS = ("bronze", "silver", "gold")
ROMAN_STEPS = ("", "I", "II", "III", "IV", "V")
# The overall High Score Rating sums the player's best charts.  The game's
# exact cut-off is client-side; 50 is the usual "top charts" bucket and is
# only used when the save has per-song ratings but no top list.
TOP_HIGH_SCORE_CHARTS = 50


def band_rank_label(rank: int | None) -> str | None:
    """24 band ranks -> the in-game D1 / C2 / SS4 label."""
    if not rank or rank <= 0:
        return None
    index = min(rank - 1, len(BAND_RANK_GRADES) * 4 - 1)
    return f"{BAND_RANK_GRADES[index // 4]}{index % 4 + 1}"


def _f32(value: float) -> float:
    return struct.unpack("f", struct.pack("f", value))[0]


def _scale(maximum: int, rate: int) -> int:
    """The client's FloorToInt((float)(rate * max) / 1e4f)."""
    return math.floor(_f32(_f32(rate * maximum) / 10000))


def _factor(maximum: int, rate: int) -> int:
    """The client's awake term, which multiplies in the other order."""
    return math.floor(_f32(_f32(rate / 10000) * _f32(maximum)))


def _group_rows(
    rows: Iterable[Mapping[str, Any]], key: str = "_group"
) -> dict[int, list[Mapping[str, Any]]]:
    grouped: dict[int, list[Mapping[str, Any]]] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        group = coerce_int(row.get(key), 0)
        grouped.setdefault(group, []).append(row)
    return grouped


def _level_row(
    rows: list[Mapping[str, Any]], exp: int
) -> Mapping[str, Any] | None:
    """The last row whose cumulative experience does not exceed ``exp``."""
    rows = [row for row in rows if isinstance(row, Mapping)]
    if not rows:
        return None
    current: Mapping[str, Any] | None = None
    for row in sorted(rows, key=lambda item: coerce_int(item.get("_level"), 0)):
        if coerce_int(row.get("_exp"), 0) <= exp:
            current = row
        else:
            break
    return current or sorted(rows, key=lambda item: coerce_int(item.get("_level"), 0))[0]


def _current_row(
    rows: list[Mapping[str, Any]], key: str, value: int
) -> Mapping[str, Any] | None:
    """The last row whose step does not exceed ``value``."""
    rows = [row for row in rows if isinstance(row, Mapping)]
    if not rows:
        return None
    current: Mapping[str, Any] | None = None
    for row in sorted(rows, key=lambda item: coerce_int(item.get(key), 0)):
        if coerce_int(row.get(key), 0) <= value:
            current = row
        else:
            break
    return current or sorted(rows, key=lambda item: coerce_int(item.get(key), 0))[0]


def _rates(row: Mapping[str, Any] | None) -> tuple[int, int, int]:
    if row is None:
        return (0, 0, 0)
    return (
        coerce_int(row.get("_performanceRate"), 0),
        coerce_int(row.get("_technicRate"), 0),
        coerce_int(row.get("_visualRate"), 0),
    )


def _base(row: Mapping[str, Any]) -> tuple[int, int, int]:
    return (
        coerce_int(row.get("_performancePowerMax"), 0),
        coerce_int(row.get("_technicPowerMax"), 0),
        coerce_int(row.get("_visualPowerMax"), 0),
    )


def _member_power(
    row: Mapping[str, Any],
    owned: OwnedCard,
    levels: Mapping[int, list[Mapping[str, Any]]],
    awakes: Mapping[int, list[Mapping[str, Any]]],
    ranks: Mapping[int, list[Mapping[str, Any]]],
) -> int:
    level = _level_row(levels.get(coerce_int(row.get("_memberCardLevelGroup"), 0), []), owned.exp)
    awake = _current_row(
        awakes.get(coerce_int(row.get("_memberCardAwakeGroup"), 0), []),
        "_awakeCount",
        owned.awake,
    )
    rank = _current_row(
        ranks.get(coerce_int(row.get("_memberCardRankGroup"), 0), []),
        "_rank",
        owned.rank,
    )
    base = _base(row)
    level_rates = _rates(level)
    awake_rates = _rates(awake)
    rank_rates = _rates(rank)
    return sum(
        _scale(base[index], level_rates[index])
        + _factor(base[index], awake_rates[index])
        + _scale(base[index], rank_rates[index])
        for index in range(3)
    )


def _support_power(
    row: Mapping[str, Any],
    owned: OwnedCard,
    levels: Mapping[int, list[Mapping[str, Any]]],
) -> int:
    level = _level_row(
        levels.get(coerce_int(row.get("_supportCardLevelGroup"), 0), []), owned.exp
    )
    base = _base(row)
    rates = _rates(level)
    return sum(_scale(base[index], rates[index]) for index in range(3))


def _band_power(
    dataset: Dataset,
    summary: SaveSummary,
    read_table: TableReader,
    region: str,
) -> dict[int, int]:
    totals: dict[int, int] = {}
    if summary.member_cards:
        rows = {
            coerce_int(row.get("_id"), 0): row
            for row in read_table(region, "MasterMemberCard")
            if isinstance(row, Mapping)
        }
        levels = _group_rows(read_table(region, "MasterMemberCardLevel"))
        awakes = _group_rows(read_table(region, "MasterMemberCardAwake"))
        ranks = _group_rows(read_table(region, "MasterMemberCardRank"))
        card_band = {card.id: card.band_id for card in dataset.cards}
        for owned in summary.member_cards:
            row = rows.get(owned.master_id)
            band_id = card_band.get(owned.master_id)
            if not row or coerce_int(band_id, 0) <= 0:
                continue
            totals[band_id] = totals.get(band_id, 0) + _member_power(
                row, owned, levels, awakes, ranks
            )
    if summary.support_cards:
        rows = {
            coerce_int(row.get("_id"), 0): row
            for row in read_table(region, "MasterSupportCard")
            if isinstance(row, Mapping)
        }
        levels = _group_rows(read_table(region, "MasterSupportCardLevel"))
        support_band = {support.id: support.band_id for support in dataset.supports}
        for owned in summary.support_cards:
            row = rows.get(owned.master_id)
            band_id = support_band.get(owned.master_id)
            if not row or coerce_int(band_id, 0) <= 0:
                continue
            totals[band_id] = totals.get(band_id, 0) + _support_power(row, owned, levels)
    return totals


def _rank_for_value(
    thresholds: Iterable[tuple[int, int]], value: int
) -> int | None:
    reached: int | None = None
    for rank, required in sorted(thresholds, key=lambda item: item[1]):
        if required <= value:
            reached = rank
        else:
            break
    return reached


def _best_score_grade(
    dataset: Dataset, summary: SaveSummary, band_id: int
) -> tuple[str | None, int]:
    best: str | None = None
    best_score = 0
    for song in dataset.songs:
        if song.band_id != band_id:
            continue
        score = summary.high_scores.get(song.id, 0)
        if score <= 0:
            continue
        label: str | None = None
        for rank in song.score_ranks:
            if score >= rank.required:
                label = rank.label
        if label and GRADE_ORDER.get(label, 0) > GRADE_ORDER.get(best or "D", 0):
            best = label
        best_score = max(best_score, score)
    return best, best_score


def _high_score_step(
    rows: Iterable[tuple[int, int, int]], rating: int
) -> tuple[int, int] | None:
    """The last (grade, step) whose rating threshold does not exceed ``rating``."""
    current: tuple[int, int, int] | None = None
    for grade, step, threshold in sorted(rows, key=lambda item: item[2]):
        if threshold <= rating:
            current = (grade, step, threshold)
        else:
            break
    return (current[0], current[1]) if current is not None else None


def _high_score_label(
    step: tuple[int, int] | None,
) -> tuple[str | None, str | None]:
    """(label, css kind) for a High Score Rating step."""
    if step is None:
        return None, None
    grade, value = step
    label = (
        HSR_GRADE_LABELS[grade]
        if 0 <= grade < len(HSR_GRADE_LABELS)
        else f"G{grade}"
    )
    if 0 < value < len(ROMAN_STEPS):
        label = f"{label} {ROMAN_STEPS[value]}"
    kind = (
        HSR_GRADE_KINDS[grade]
        if 0 <= grade < len(HSR_GRADE_KINDS)
        else "gold"
    )
    return label, kind


def _band_high_score_rating(
    dataset: Dataset, summary: SaveSummary, band_id: int
) -> int:
    """Sum the best song rating of each music type, as the game does per band."""
    ratings = summary.song_high_score_ratings or summary.top_high_score_ratings
    best_by_type: dict[int, int] = {}
    for song in dataset.songs:
        if song.band_id != band_id:
            continue
        rating = ratings.get(song.id, 0)
        if rating <= 0:
            continue
        key = song.type_id or 0
        best_by_type[key] = max(best_by_type.get(key, 0), rating)
    return sum(best_by_type.values())


def _band_high_score_label(
    dataset: Dataset, band_id: int, rating: int
) -> tuple[str | None, str | None]:
    rows = [
        (grade, step, threshold)
        for row_band, grade, step, threshold in dataset.band_high_score_ratings
        if row_band in (0, band_id)
    ]
    return _high_score_label(_high_score_step(rows, rating))


def _arena_label(
    dataset: Dataset, summary: SaveSummary, band_id: int
) -> str | None:
    if not summary.arena_present:
        return None
    # AP is the authoritative number: it maps directly to the arena ladder.
    if band_id in summary.arena_lp:
        points = summary.arena_lp.get(band_id, 0)
        candidates = [
            (threshold, dataset.arena_rank_names[key])
            for key, threshold in dataset.arena_rank_lp.items()
            if key[0] == band_id
            and threshold <= points
            and key in dataset.arena_rank_names
        ]
        if candidates:
            return max(candidates, key=lambda item: item[0])[1]
    rank = summary.arena_ranks.get(band_id)
    if rank:
        # Some exports store the 1-20 ladder index, others the 1-5 tier.
        tier = (rank - 1) // 4 + 1
        division = (rank - 1) % 4 + 1
        name = dataset.arena_rank_names.get((band_id, tier, division))
        if name:
            return name
        name = dataset.arena_rank_names.get((band_id, rank, 1))
        if name:
            return name
    return None


def _arena_points(summary: SaveSummary, band_id: int) -> int | None:
    if not summary.arena_present:
        return None
    if band_id in summary.arena_lp:
        return summary.arena_lp.get(band_id, 0)
    return None


def build_band_rows(
    dataset: Dataset,
    summary: SaveSummary | None,
    read_table: TableReader,
    region: str,
) -> list[dict[str, Any]]:
    """One row per band for the profile card's band table."""
    bands = sorted(dataset.bands.values(), key=lambda band: band.id)
    if summary is None:
        return [
            {
                "id": band.id,
                "name": band.name,
                "color": band.color,
                "rating": None,
                "rating_rank": None,
                "rank_label": None,
                "hsr": None,
                "hsr_label": None,
                "hsr_grade": None,
                "grade": None,
                "score": 0,
                "ap": None,
                "arena": None,
            }
            for band in bands
        ]
    power = _band_power(dataset, summary, read_table, region)
    rows: list[dict[str, Any]] = []
    for band in bands:
        rating = power.get(band.id, 0)
        rating_rank = (
            _rank_for_value(dataset.band_ranks, rating)
            if dataset.band_ranks
            else None
        )
        hsr = _band_high_score_rating(dataset, summary, band.id)
        hsr_label, hsr_grade = _band_high_score_label(dataset, band.id, hsr)
        grade, score = _best_score_grade(dataset, summary, band.id)
        rows.append(
            {
                "id": band.id,
                "name": band.name,
                "color": band.color,
                "rating": rating,
                "rating_rank": rating_rank,
                "rank_label": band_rank_label(rating_rank),
                "hsr": hsr,
                "hsr_label": hsr_label,
                "hsr_grade": hsr_grade,
                "grade": grade,
                "score": score,
                "ap": _arena_points(summary, band.id),
                "arena": _arena_label(dataset, summary, band.id),
            }
        )
    return rows


def build_profile_overview(
    dataset: Dataset,
    summary: SaveSummary | None,
    deck_power: int | None,
) -> dict[str, Any]:
    """Overall High Score Rating, stage points and deck power for the header."""
    if summary is None:
        return {
            "hsr": None,
            "hsr_label": None,
            "hsr_grade": None,
            "stage_points": None,
            "deck_power": deck_power,
        }
    # ``_topHighScoreRatings`` already holds the charts that count towards the
    # overall rating; fall back to the best per-song ratings when it is absent.
    if summary.top_high_score_ratings:
        hsr = sum(summary.top_high_score_ratings.values())
    else:
        ratings = sorted(
            summary.song_high_score_ratings.values(), reverse=True
        )
        hsr = sum(ratings[:TOP_HIGH_SCORE_CHARTS])
    hsr_label, hsr_grade = _high_score_label(
        _high_score_step(dataset.total_high_score_ratings, hsr)
    )
    return {
        "hsr": hsr,
        "hsr_label": hsr_label,
        "hsr_grade": hsr_grade,
        "stage_points": sum(summary.arena_lp.values()),
        "deck_power": deck_power,
    }
