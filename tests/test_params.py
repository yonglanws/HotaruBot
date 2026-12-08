"""Unit tests for the shared argument parsers (rank specs, difficulty words)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

params = importlib.import_module("astrbot_plugin_bdon.bdon.params")


def test_parse_rank_spec_accepts_mixed_syntax() -> None:
    # The roadmap's acceptance example.
    assert params.parse_rank_spec("1-10,20,1k") == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 1000]


def test_parse_rank_spec_sorts_and_dedupes() -> None:
    assert params.parse_rank_spec("100,1,10,1,10") == [1, 10, 100]
    assert params.parse_rank_spec("1k,1-3") == [1, 2, 3, 1000]


def test_parse_rank_spec_units_and_hash() -> None:
    assert params.parse_rank_spec("#1") == [1]
    assert params.parse_rank_spec("＃5") == [5]
    assert params.parse_rank_spec("1k") == [1000]
    assert params.parse_rank_spec("1K") == [1000]
    assert params.parse_rank_spec("1w") == [10000]
    assert params.parse_rank_spec("2.5k") == [2500]
    assert params.parse_rank_spec("1万") == [10000]
    assert params.parse_rank_spec("#1-#3") == [1, 2, 3]


def test_parse_rank_spec_separators() -> None:
    for raw in ("1,10,100", "1，10，100", "1、10、100", "1;10;100", "1 10 100", "1/10/100"):
        assert params.parse_rank_spec(raw) == [1, 10, 100], raw
    # Spaces around a range separator are noise, not a separator.
    assert params.parse_rank_spec("1 - 3") == [1, 2, 3]
    assert params.parse_rank_spec("1~3") == [1, 2, 3]
    assert params.parse_rank_spec("1至3") == [1, 2, 3]


def test_parse_rank_spec_default_is_haruki_ladder() -> None:
    assert params.parse_rank_spec(None) == list(params.DEFAULT_RANKS)
    assert params.parse_rank_spec("") == list(params.DEFAULT_RANKS)
    assert params.parse_rank_spec("   ") == list(params.DEFAULT_RANKS)
    assert len(params.DEFAULT_RANKS) == 34
    assert params.DEFAULT_RANKS[0] == 1 and params.DEFAULT_RANKS[-1] == 300000
    assert list(params.DEFAULT_RANKS) == sorted(set(params.DEFAULT_RANKS))
    assert len(params.DEFAULT_RANKS) <= params.MAX_RANKS
    # The serialised default must round-trip.
    assert params.parse_rank_spec(params.DEFAULT_RANK_SPEC) == list(params.DEFAULT_RANKS)


def test_parse_rank_spec_rejects_bad_input() -> None:
    bad = [
        "0",
        "-5",
        "abc",
        "1-",
        "-",
        "10-1",
        "1..2",
        "1.5",
        "99999999w",
        "1-1000",
        "k",
    ]
    for raw in bad:
        try:
            params.parse_rank_spec(raw)
        except params.RankSpecError:
            continue
        raise AssertionError(f"expected RankSpecError for {raw!r}")


def test_parse_rank_spec_enforces_limit() -> None:
    # 101 distinct ranks is over the backend's 100-value cap.
    try:
        params.parse_rank_spec("1-101")
    except params.RankSpecError as exc:
        assert "100" in str(exc)
    else:
        raise AssertionError("expected the 100-value cap to be enforced")

    assert len(params.parse_rank_spec("1-100")) == 100

    # Duplicates must not count against the cap.
    assert params.parse_rank_spec("1,1,1,1,1") == [1]

    # A custom limit is honoured.
    try:
        params.parse_rank_spec("1-5", limit=3)
    except params.RankSpecError:
        pass
    else:
        raise AssertionError("expected a custom limit to be enforced")


def test_format_rank_spec_round_trip() -> None:
    ranks = params.parse_rank_spec("1-3,1k")
    assert params.format_rank_spec(ranks) == "1,2,3,1000"
    assert params.parse_rank_spec(params.format_rank_spec(ranks)) == ranks
