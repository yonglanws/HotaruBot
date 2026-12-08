"""Deck goal variants (挑战组卡 / 长草组卡) and the Haruki aliases that route to them."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")
deck_mod = importlib.import_module("astrbot_plugin_bdon.bdon.deck")


def _sample_catalog() -> dict[str, Any]:
    return deck_mod.index_catalog(
        {
            "events": [
                {
                    "id": 4,
                    "itemId": 71,
                    "startAt": "2020/01/01 00:00:00",
                    "endAt": "2099/01/01 00:00:00",
                }
            ],
            "musics": [
                {
                    "id": 100001,
                    "difficulties": ["easy", "normal", "hard", "expert"],
                    "title": {"zh-Hans": "迷星叫"},
                    "phonetic": {"zh-Hans": "mayoiuta"},
                    "jacket": "jacket_100001",
                    "bandIds": [1],
                },
                {
                    "id": 100109,
                    "difficulties": ["expert"],
                    "title": {"zh-Hans": "春日影"},
                    "phonetic": {"zh-Hans": "haruhikage"},
                    "jacket": "jacket_100109",
                    "bandIds": [1],
                },
            ],
            "challengeMusics": [{"id": 1, "eventId": 4, "musicId": 100109}],
            "memberCards": [{"id": 64 + i, "characterId": 10 + i} for i in range(5)],
            "supportCards": [{"id": 51, "characterIds": [10]}],
            "characters": [
                {"id": 10 + i, "name": {"zh-Hans": f"角色{i}"}, "color": "#77BBDD"}
                for i in range(5)
            ],
            "bands": [{"id": 1, "name": {"zh-Hans": "MyGO!!!!!"}, "mainColor": "#3388BB"}],
        }
    )


def _catalog_with_two_challenge_songs() -> dict[str, Any]:
    catalog = _sample_catalog()
    catalog["challengeMusics"] = [
        {"id": 1, "eventId": 4, "musicId": 100109},
        {"id": 2, "eventId": 4, "musicId": 100001},
    ]
    return catalog


def test_variant_table_matches_kinds() -> None:
    assert deck_mod.DECK_VARIANTS == {
        "deck_challenge": "challenge",
        "deck_power": "power",
    }
    for kind in deck_mod.DECK_VARIANTS:
        assert kind in constants.COMMAND_ALIASES.values()
        assert kind in constants.KIND_LABELS
        assert kind in constants.KIND_COMMANDS
        assert kind in deck_mod.DECK_VARIANT_USAGE


def test_power_variant_needs_no_song() -> None:
    catalog = _sample_catalog()
    parsed = deck_mod.parse_deck_args("", catalog, "tw", default_goal="power")
    assert parsed["goal"]["kind"] == "power"
    # The worker treats songId 0 as absent and only requires a song for non-power goals.
    assert parsed["songId"] == 0
    assert parsed["subject"] == "综合力"
    assert "metric" not in parsed["goal"]


def test_power_variant_never_asks_for_a_song() -> None:
    catalog = _sample_catalog()
    # The plain command must still demand a song.
    try:
        deck_mod.parse_deck_args("", catalog, "tw")
    except deck_mod.DeckUsageError as exc:
        assert "歌曲" in str(exc)
    else:
        raise AssertionError("plain 组卡 with no args must still raise")

    # The variant must not.
    parsed = deck_mod.parse_deck_args("无支援", catalog, "tw", default_goal="power")
    assert parsed["goal"]["kind"] == "power"
    assert parsed["goal"]["noSnaps"] is True


def test_challenge_variant_auto_resolves_single_challenge_song() -> None:
    catalog = _sample_catalog()
    parsed = deck_mod.parse_deck_args("", catalog, "tw", default_goal="challenge")
    assert parsed["goal"]["kind"] == "challenge"
    assert parsed["eventId"] == 4
    assert parsed["songId"] == 100109
    assert parsed["goal"]["challengeMusicId"] == 1


def test_challenge_variant_prompts_when_ambiguous() -> None:
    catalog = _catalog_with_two_challenge_songs()
    try:
        deck_mod.parse_deck_args("", catalog, "tw", default_goal="challenge")
    except deck_mod.DeckUsageError as exc:
        assert "请指定歌曲" in str(exc)
    else:
        raise AssertionError("expected a prompt when several challenge songs exist")

    # Naming one of them resolves the ambiguity.
    parsed = deck_mod.parse_deck_args("100001", catalog, "tw", default_goal="challenge")
    assert parsed["songId"] == 100001
    assert parsed["goal"]["challengeMusicId"] == 2


def test_explicit_goal_token_overrides_the_variant_default() -> None:
    catalog = _sample_catalog()
    parsed = deck_mod.parse_deck_args(
        "迷星叫 ex 综合力", catalog, "tw", default_goal="challenge"
    )
    assert parsed["goal"]["kind"] == "power"

    parsed = deck_mod.parse_deck_args(
        "100109 ex 挑战", catalog, "tw", default_goal="power"
    )
    assert parsed["goal"]["kind"] == "challenge"


def test_variant_default_does_not_break_multi_song_compare() -> None:
    catalog = _sample_catalog()
    parsed = deck_mod.parse_deck_args(
        "对比 迷星叫 春日影", catalog, "tw", default_goal="challenge"
    )
    assert parsed["compare"] is True
    assert parsed["goal"]["kind"] == "score"


def test_haruki_aliases_route_to_the_new_kinds() -> None:
    expected = {
        "挑战组卡": "deck_challenge",
        "挑戰組卡": "deck_challenge",
        "长草组卡": "deck_power",
        "長草組卡": "deck_power",
        "综合力组卡": "deck_power",
        "sk线": "ranking",
        "sk線": "ranking",
    }
    for word, kind in expected.items():
        assert constants.COMMAND_ALIASES[word] == kind, word
    # A bare "sk" must stay unregistered so ordinary chat is not swallowed.
    assert "sk" not in constants.COMMAND_ALIASES
    assert "skl" not in constants.COMMAND_ALIASES
