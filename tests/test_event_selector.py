"""Event selectors (X-06): 当期/上期/下期/-1/+1 for ranking, events and decks."""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.star" in sys.modules:
        return

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon.selector")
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
calendar_mod = importlib.import_module("astrbot_plugin_bdon.bdon.calendar")
deck_mod = importlib.import_module("astrbot_plugin_bdon.bdon.deck")
search_mod = importlib.import_module("astrbot_plugin_bdon.bdon.search")
cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")

CloudError = cloud_mod.CloudError

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _event(event_id: int, start: datetime, end: datetime, **overrides):
    values = {
        "id": event_id,
        "name": f"活动 {event_id}",
        "event_type": 1,
        "start_dt": start,
        "end_dt": end,
        "display_end_dt": end,
        "timezone": "UTC",
        "ranking_score": True,
        "status": "ongoing",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _events():
    return [
        _event(1, NOW - timedelta(days=20), NOW - timedelta(days=10), status="ended"),
        _event(2, NOW - timedelta(days=2), NOW + timedelta(days=5)),
        _event(3, NOW + timedelta(days=10), NOW + timedelta(days=20), status="upcoming"),
    ]


class _FakeEvent:
    def plain_result(self, text: str):
        return ("plain", text)

    def image_result(self, path: str):
        return ("image", path)


class _FailingRenderer:
    async def render(self, *args, **kwargs):
        raise RuntimeError("t2i down")


class _FakeCloud:
    def __init__(self):
        self.calls: list[tuple[str, int, str]] = []

    async def ranking_line(self, region, event_id, ranks):
        self.calls.append((region, event_id, ranks))
        return {"tiers": [{"rank": 1, "score": 100}]}


class _FakeDataset:
    def __init__(self, events):
        self.events = events

    def items_for(self, kind):
        return self.events


class _FakeManager:
    def __init__(self, events):
        self.events = events

    async def get_dataset(self, region, script):
        return _FakeDataset(self.events)


async def _collect(generator):
    return [item async for item in generator]


def test_parse_event_selector_words_and_offsets() -> None:
    assert calendar_mod.parse_event_selector("当期") == 0
    assert calendar_mod.parse_event_selector("上期") == -1
    assert calendar_mod.parse_event_selector("下期") == 1
    assert calendar_mod.parse_event_selector("-2") == -2
    assert calendar_mod.parse_event_selector("+1") == 1
    assert calendar_mod.parse_event_selector("42") is None
    assert calendar_mod.parse_event_selector("活动") is None


def test_resolve_selector_walks_the_calendar() -> None:
    events = _events()
    assert calendar_mod.resolve_event_selector(events, "当期", NOW).id == 2
    assert calendar_mod.resolve_event_selector(events, "上期", NOW).id == 1
    assert calendar_mod.resolve_event_selector(events, "下期", NOW).id == 3
    assert calendar_mod.resolve_event_selector(events, "-1", NOW).id == 1
    assert calendar_mod.resolve_event_selector(events, "+1", NOW).id == 3
    assert calendar_mod.resolve_event_selector(events, "上期", NOW - timedelta(days=40)) is None


def test_resolve_selector_falls_back_to_nearest_event() -> None:
    upcoming_only = [
        _event(5, NOW + timedelta(days=1), NOW + timedelta(days=9), status="upcoming"),
        _event(6, NOW + timedelta(days=11), NOW + timedelta(days=19), status="upcoming"),
    ]
    assert calendar_mod.resolve_event_selector(upcoming_only, "当期", NOW).id == 5
    ended_only = [
        _event(7, NOW - timedelta(days=9), NOW - timedelta(days=1), status="ended"),
        _event(8, NOW - timedelta(days=19), NOW - timedelta(days=11), status="ended"),
    ]
    assert calendar_mod.resolve_event_selector(ended_only, "当期", NOW).id == 7


def test_event_command_resolves_selectors() -> None:
    events = _events()
    resolved = plugin_main.BdonPlugin._resolve_event(events, "上期")
    assert resolved.mode == "detail" and resolved.item.id == 1
    resolved = plugin_main.BdonPlugin._resolve_event(events, "下期")
    assert resolved.mode == "detail" and resolved.item.id == 3
    missing = plugin_main.BdonPlugin._resolve_event(events, "下期")
    assert missing.item is not None


def test_handler_resolves_selector_before_calling_cloud() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager = _FakeManager(_events())  # type: ignore[assignment]
    plugin.renderer = _FailingRenderer()  # type: ignore[assignment]
    cloud = _FakeCloud()
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    results = asyncio.run(
        _collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "上期 100"))
    )
    assert results[0][0] == "plain"
    assert cloud.calls == [("tw", 1, "100")]


def test_handler_reports_out_of_range_selector() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager = _FakeManager(_events())  # type: ignore[assignment]
    plugin._get_cloud_client = lambda: _FakeCloud()  # type: ignore[assignment]
    results = asyncio.run(
        _collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "+2 100"))
    )
    assert results[0][0] == "plain" and "没有找到" in results[0][1]


def test_ranking_history_accepts_selector() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager = _FakeManager(_events())  # type: ignore[assignment]
    cloud = _FakeCloud()
    calls: list[tuple[int, str]] = []

    async def fake_history(region, event_id, ranks, step):
        calls.append((event_id, step))
        return {"series": [{"rank": 100, "points": []}]}

    cloud.ranking_history = fake_history  # type: ignore[assignment]
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    results = asyncio.run(
        _collect(
            plugin._handle_cloud_query(
                _FakeEvent(), "tw", "", "ranking_history", "下期 100 5m"
            )
        )
    )
    assert results[0][0] == "plain"
    assert calls == [(3, "5m")]


def _deck_catalog() -> dict:
    return deck_mod.index_catalog(
        {
            "events": [
                {"id": 1, "startAt": "2026/11/01 00:00:00", "endAt": "2026/11/20 00:00:00"},
                {"id": 2, "startAt": "2026/12/01 00:00:00", "endAt": "2026/12/20 00:00:00"},
                {"id": 3, "startAt": "2027/01/01 00:00:00", "endAt": "2027/01/20 00:00:00"},
            ],
            "musics": [
                {
                    "id": 100001,
                    "difficulties": ["easy", "normal", "hard", "expert"],
                    "title": {"zh-Hans": "迷星叫"},
                    "phonetic": {"zh-Hans": "mayoiuta"},
                    "jacket": "jacket_100001",
                    "bandIds": [1],
                }
            ],
            "challengeMusics": [],
            "memberCards": [],
            "supportCards": [],
            "characters": [],
            "bands": [],
        }
    )


def test_deck_selector_words_and_offsets() -> None:
    catalog = _deck_catalog()
    for token, expected in (("当期", 2), ("上期", 1), ("下期", 3), ("-1", 1), ("+1", 3)):
        parsed = deck_mod.parse_deck_args(f"{token} 100001", catalog, "tw")
        assert parsed["eventId"] == expected, token


def test_deck_selector_out_of_range_is_friendly() -> None:
    catalog = _deck_catalog()
    try:
        deck_mod.parse_deck_args("-2", catalog, "tw")
    except deck_mod.DeckUsageError as exc:
        assert "没有" in str(exc)
    else:  # pragma: no cover - the call must raise
        raise AssertionError("expected DeckUsageError")
