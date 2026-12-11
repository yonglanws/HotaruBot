"""Difficulty words that BanG Dream does not have, and inferred-region scripts."""

from __future__ import annotations

import importlib
import logging
import sys
import types
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.star" in sys.modules:
        return

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon.difficulty")
    api.AstrBotConfig = dict

    event_module = types.ModuleType("astrbot.api.event")

    class AstrMessageEvent:
        pass

    class _Filter:
        def regex(self, pattern):
            def decorator(function):
                function.__regex_pattern__ = pattern
                return function

            return decorator

    event_module.AstrMessageEvent = AstrMessageEvent
    event_module.filter = _Filter()

    star_module = types.ModuleType("astrbot.api.star")

    class Star:
        def __init__(self, context, config=None):
            self.context = context

        async def initialize(self):
            return None

        async def terminate(self):
            return None

        async def html_render(self, tmpl, data, return_url=True, options=None, umo=None):
            return ""

    class Context:
        pass

    star_module.Star = Star
    star_module.Context = Context
    sys.modules.update(
        {
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.event": event_module,
            "astrbot.api.star": star_module,
        }
    )


_ensure_astrbot_stubs()

plugin_main = importlib.import_module("astrbot_plugin_bdon.main")
constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")
deck_mod = importlib.import_module("astrbot_plugin_bdon.bdon.deck")

import asyncio


class _FakeEvent:
    def plain_result(self, text: str):
        return ("plain", text)

    def image_result(self, path: str):
        return ("image", path)


async def _collect(gen):
    return [item async for item in gen]


def test_unsupported_words_never_map_to_a_real_difficulty() -> None:
    for word, label in constants.UNSUPPORTED_DIFFICULTY_WORDS.items():
        assert constants.CHART_DIFFICULTY_WORDS[word] == constants.UNSUPPORTED_DIFFICULTY
        assert label in {"MASTER", "APPEND"}
    # Real difficulties must keep their own mapping.
    for word, key in (("ez", "easy"), ("nm", "normal"), ("hd", "hard"), ("ex", "expert")):
        assert constants.CHART_DIFFICULTY_WORDS[word] == key
    # "unsupported" is a sentinel, never a real difficulty key.
    assert constants.UNSUPPORTED_DIFFICULTY not in {
        "easy",
        "normal",
        "hard",
        "expert",
    }


def test_parse_chart_args_reports_unsupported() -> None:
    parse = plugin_main.BdonPlugin._parse_chart_args
    for raw in ("迷星叫 ma", "迷星叫 master", "迷星叫 apd", "迷星叫 append", "ma 迷星叫"):
        query, difficulty = parse(raw)
        assert difficulty == constants.UNSUPPORTED_DIFFICULTY, raw
        # The word must not leak into the song query.
        assert query == "迷星叫", (raw, query)
    # Real difficulties are untouched.
    assert parse("迷星叫 ex") == ("迷星叫", "expert")
    assert parse("#15 4") == ("15", "expert")


def test_chart_handler_answers_before_touching_masterdata() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})

    class _ExplodingDataset:
        def items_for(self, kind: str):  # pragma: no cover - must not be reached
            raise AssertionError("masterdata must not be read for an unsupported difficulty")

    results = asyncio.run(
        _collect(
            plugin._handle_chart(_FakeEvent(), "tw", "simplified", "", _ExplodingDataset(), "迷星叫 ma")
        )
    )
    assert results and results[0][0] == "plain"
    assert "MASTER" in results[0][1]
    assert "EZ" in results[0][1] and "EX" in results[0][1]


def _deck_catalog() -> dict[str, Any]:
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
                    "id": 100109,
                    "difficulties": ["expert"],
                    "title": {"zh-Hans": "春日影"},
                    "phonetic": {"zh-Hans": "haruhikage"},
                    "jacket": "jacket_100109",
                    "bandIds": [1],
                }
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


def test_deck_args_reject_unsupported_difficulty() -> None:
    catalog = _deck_catalog()
    for raw in ("100109 ma", "100109 apd", "100109 master", "100109 append", "100109ma"):
        try:
            deck_mod.parse_deck_args(raw, catalog, "tw")
        except deck_mod.DeckUsageError as exc:
            assert "MASTER" in str(exc) or "APPEND" in str(exc), raw
        else:
            raise AssertionError(f"expected DeckUsageError for {raw!r}")

    # The same argument with a real difficulty still parses.
    parsed = deck_mod.parse_deck_args("100109 ex", catalog, "tw")
    assert parsed["difficulty"] == "expert"


def test_inferred_region_uses_its_own_script() -> None:
    # resolve_region maps a server key to that server's own script; only the cn
    # prefix is Simplified Chinese.
    assert constants.resolve_region("tw")[1] == "traditional"
    assert constants.resolve_region("kr")[1] == "traditional"
    assert constants.resolve_region("en")[1] == "traditional"
    assert constants.resolve_region("jp")[1] == "traditional"
    assert constants.resolve_region("cn")[1] == "simplified"
    assert constants.resolve_region(None)[1] == "simplified"
    # Every server key must be resolvable as its own prefix.
    for key in constants.REGIONS:
        assert constants.resolve_region(key)[0] == key


def test_script_forcing_is_gone_from_the_source() -> None:
    """The old expression forced Simplified Chinese on inferred kr/en/tw ids."""
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert 'resolve_region("jp" if region == "jp" else "")' not in source
    assert source.count("script = resolve_region(region)[1]") >= 2
