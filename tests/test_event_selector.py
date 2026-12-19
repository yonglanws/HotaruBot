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

import pytest
from PIL import Image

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
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _freeze_selector_clock(monkeypatch):
    monkeypatch.setattr(calendar_mod, "_utc_now", lambda: NOW)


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
    def __init__(self, text=""):
        self.text = text
        self.stopped = False

    def get_platform_id(self) -> str:
        return "fixture-adapter"

    def get_self_id(self) -> str:
        return "fixture-bot"

    def get_group_id(self) -> str:
        return ""

    def is_private_chat(self) -> bool:
        return True

    def get_platform_name(self) -> str:
        return "fixture"

    def get_sender_id(self) -> str:
        return "fixture-sender"

    def get_message_str(self):
        return self.text

    def stop_event(self):
        self.stopped = True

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
        self.calls = []

    def has_required_data(self, region):
        return True

    async def get_dataset(self, region, script):
        self.calls.append((region, script))
        if isinstance(self.events, Exception):
            raise self.events
        return _FakeDataset(self.events)


async def _collect(generator):
    return [item async for item in generator]


def test_compatibility_aliases_are_registered_for_the_actual_commands() -> None:
    for alias, expected in {"查bpm": "song", "榜线": "ranking", "sk线": "ranking", "活動": "event"}.items():
        match = plugin_main.COMMAND_RE.fullmatch(f"/jp {alias} 参数")
        assert match and match.group("cmd") == alias
        assert plugin_main.COMMAND_ALIASES[match.group("cmd")] == expected
    assert plugin_main.COMMAND_RE.match("查bpm123") is None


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
    with pytest.raises(ValueError, match="超出活动日历范围"):
        calendar_mod.resolve_event_selector(events, "上期", NOW - timedelta(days=40))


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
    # Most recently ended is based on the end, not the start.
    ended_only[1].end_dt = NOW - timedelta(hours=1)
    assert calendar_mod.resolve_event_selector(ended_only, "当前", NOW).id == 8


def test_selector_handles_invalid_windows_ties_and_exact_end_second() -> None:
    start = NOW - timedelta(days=1)
    # Same instant in different time zones; ordered by actual start then ID.
    other_zone = timezone(timedelta(hours=9))
    events = [
        _event(5, start.astimezone(other_zone), NOW.astimezone(other_zone)),
        _event(4, NOW - timedelta(days=2), None),
        _event(8, NOW + timedelta(minutes=30), NOW + timedelta(days=1)),
        _event(3, start, NOW),
        _event(7, NOW + timedelta(seconds=4), NOW - timedelta(seconds=4)),
    ]
    assert calendar_mod.resolve_event_selector(events, "當前", NOW).id == 3
    assert calendar_mod.resolve_event_selector(events[::-1], "＋１", NOW).id == 5
    assert calendar_mod.resolve_event_selector(events, "本期", NOW + timedelta(seconds=1)).id == 8
    with pytest.raises(ValueError, match="活动日历.*不可用"):
        calendar_mod.resolve_event_selector([events[1], events[4]], "当期", NOW)


def test_event_command_resolves_selectors() -> None:
    events = _events()
    resolved = plugin_main.BdonPlugin._resolve_event(events, "上期")
    assert resolved.mode == "detail" and resolved.item.id == 1
    resolved = plugin_main.BdonPlugin._resolve_event(events, "下期")
    assert resolved.mode == "detail" and resolved.item.id == 3
    assert plugin_main.BdonPlugin._resolve_event(events, "＃１").item.id == 1
    with pytest.raises(ValueError, match="超出活动日历范围"):
        plugin_main.BdonPlugin._resolve_event(events, "+2")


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


def test_ranking_accepts_selector_and_step() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager = _FakeManager(_events())  # type: ignore[assignment]
    cloud = _FakeCloud()
    calls: list[tuple[int, str]] = []

    async def fake_line(region, event_id, ranks):
        return {"tiers": [{"rank": 100, "score": 1000}]}

    async def fake_history(region, event_id, ranks, step):
        calls.append((event_id, step))
        return {"series": [{"rank": 100, "points": []}]}

    cloud.ranking_line = fake_line  # type: ignore[assignment]
    cloud.ranking_history = fake_history  # type: ignore[assignment]
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    results = asyncio.run(
        _collect(
            plugin._handle_cloud_query(
                _FakeEvent(), "tw", "", "ranking", "下期 100 5m"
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
    with pytest.raises(deck_mod.DeckUsageError, match="超出活动日历范围"):
        deck_mod.parse_deck_args("-2", catalog, "tw")


def test_deck_uses_the_target_region_timezone_not_jst() -> None:
    catalog = _deck_catalog()
    catalog["events"] = [
        {"id": 1, "startAt": "2026/12/09 00:00:00", "endAt": "2026/12/09 14:00:00"},
        {"id": 2, "startAt": "2026/12/09 18:00:00", "endAt": "2026/12/09 22:00:00"},
        {"id": 3, "startAt": "2026/12/09 22:00:00", "endAt": None},
    ]
    assert deck_mod.parse_deck_args("当前 100001", catalog, "tw")["eventId"] == 2
    assert deck_mod.parse_deck_args("当前 100001 en", catalog, "tw")["eventId"] == 1
    with pytest.raises(deck_mod.DeckUsageError, match="超出活动日历范围"):
        deck_mod.parse_deck_args("下期 100001", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError, match="只指定一个活动"):
        deck_mod.parse_deck_args("上期 当期 100001", catalog, "tw")
    assert deck_mod.parse_deck_args("活動1 100001 -#64", catalog, "tw")["eventId"] == 1
    assert deck_mod.parse_deck_args("2 100001", catalog, "tw")["eventId"] == 2


@pytest.mark.parametrize("commands, expected_id", [
    (["jp 查榜 当前 100", "jp 榜線歷史 當期 100 5m", "jp 查卡組 本期 test-player", "jp 活動", "组卡 当前 100001"], 2),
    (["jp sk线 ＋１ 100", "jp 查线历史 下期 100 1d", "jp 查卡组 下一期 test-player", "jp 查活动 下期", "组卡 +1 100001 jp"], 3),
])
def test_real_dispatch_selects_from_the_same_regional_calendar(commands, expected_id, tmp_path) -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False, "deck_wait_seconds": 0})
    screenshot = tmp_path / "fixture.png"
    with Image.new("RGB", (4, 4)) as image:
        image.save(screenshot)
    # The MasterData anchor is the *nearest upcoming* row during a gap.
    events = [
        _event(1, NOW - timedelta(days=2), NOW - timedelta(days=1)),
        _event(2, datetime(2026, 12, 9, 21, 30), datetime(2026, 12, 10, 21), timezone="Asia/Tokyo"),
        _event(3, NOW + timedelta(days=2), NOW + timedelta(days=3)),
    ]
    plugin.manager = _FakeManager(events)
    calls = []
    binding_regions = []

    class Cloud:
        async def ranking_line(self, region, event_id, ranks):
            calls.append(("line", region, event_id))
            return {"tiers": [{"rank": 100, "score": 1000}]}

        async def ranking_history(self, region, event_id, ranks, step):
            calls.append(("history", region, event_id))
            assert step in {"5m", "1h", "1d"}
            return {"series": [{"rank": 100, "points": []}]}

        async def event_deck(self, region, event_id, player_id):
            calls.append(("event_deck", region, event_id))
            assert player_id == "test-player"
            return None

        async def save_access(self, binding_id, *, actor, region):
            assert actor.private and region == "jp"
            return plugin_main.SaveAccess(binding_id, region, "101", 1, 1, "fixture")

        async def create_deck_job(self, *, binding_id, event_id, song_id, **_):
            assert binding_id == 11 and song_id == 100001
            calls.append(("job", "jp", event_id))
            return {"id": "fixture-job", "status": "queued", "bindingId": 11, "region": "jp",
                    "generation": 1, "snapshotVersion": 1, "proofVersion": "fixture"}

    class Renderer:
        async def render(self, template, context, **_):
            if template == "event_detail.html":
                calls.append(("event", context["region"].key, context["event"].id))
                return screenshot
            return "fixture.jpg"

    async def get_binding(event, cloud, region):
        binding_regions.append(region)
        return {"id": 11, "region": region or "jp", "profileId": "101"}

    async def get_catalog(region):
        assert region == "jp"
        catalog = _deck_catalog()
        # Worker windows differ: do not anchor an explicit selector to this catalog.
        catalog["events"][1]["startAt"] = "2027/02/01"
        catalog["events"][1]["endAt"] = "2027/02/05"
        return catalog

    cloud = Cloud()
    plugin._get_cloud_client = plugin._get_online_client = lambda: cloud
    plugin._resolve_cloud_binding = get_binding
    plugin._deck_catalog = get_catalog
    plugin.renderer = Renderer()
    for command in commands:
        event = _FakeEvent(command)
        replies = asyncio.run(_collect(plugin.on_bdon_message(event)))
        assert event.stopped and replies, command
        if "jp 活動" == command or command.startswith("jp 查活动 "):
            assert replies == [("image", str(screenshot))]
    assert calls == [(kind, "jp", expected_id) for kind in ("line", "history", "line", "history", "event_deck", "event", "job")]
    assert plugin.manager.calls == [("jp", "traditional")] * 5
    assert binding_regions == (["jp"] if commands[-1].endswith(" jp") else [None])
    listing, = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("jp 组卡活动"))))
    assert listing[0] == "plain"
    markers = [line for line in listing[1].splitlines() if " · 当期" in line]
    assert len(markers) == 1 and markers[0].startswith("活动 2 ")


@pytest.mark.parametrize("calendar, token, expected", [
    ([], "当期", "活动日历不可用"),
    (RuntimeError("backend detail"), "当期", "活动日历不可用"),
    (_events(), "+100", "超出活动日历范围"),
])
@pytest.mark.parametrize("command, tail", [("查榜", " 100"), ("榜线历史", " 100 1h"), ("查卡组", " player"), ("查活动", "")])
def test_selector_errors_are_helpful_and_never_use_the_token_as_an_id(calendar, token, expected, command, tail) -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager = _FakeManager(calendar)
    # No query/render methods: a calendar error must be handled before dispatching either service.
    plugin._get_cloud_client = plugin._get_online_client = lambda: object()
    plugin.renderer = object()
    reply, = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent(f"jp {command} {token}{tail}"))))
    assert reply[0] == "plain" and expected in reply[1]
    assert "活动 ID" in reply[1] and "jp 活动一览" in reply[1]
    assert "backend detail" not in reply[1]


@pytest.mark.parametrize("calendar, token, expected", [
    ([], "当期", "活动日历不可用"),
    (RuntimeError("backend detail"), "当期", "活动日历不可用"),
    (_events(), "-2", "超出活动日历范围"),
    (RuntimeError("no data"), "活动2", "正在组卡"),
])
def test_deck_calendar_error_and_explicit_worker_id_compatibility(calendar, token, expected) -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False, "deck_wait_seconds": 0})
    plugin.manager = _FakeManager(calendar)
    submitted = []

    async def binding(event, cloud, region):
        return {"id": 11, "region": "tw", "profileId": "21111111111"}

    async def catalog(region):
        assert region == "tw"
        return _deck_catalog()

    async def create_deck_job(*, event_id, **_):
        submitted.append(event_id)
        return {"id": "test-job", "status": "queued", "bindingId": 11, "region": "tw",
                "generation": 1, "snapshotVersion": 1, "proofVersion": "fixture"}

    async def save_access(binding_id, *, actor, region):
        assert actor.private and region == "tw"
        return plugin_main.SaveAccess(binding_id, region, "21111111111", 1, 1, "fixture")

    cloud = SimpleNamespace(create_deck_job=create_deck_job, save_access=save_access)
    plugin._get_cloud_client = lambda: cloud
    plugin._resolve_cloud_binding = binding
    plugin._deck_catalog = catalog
    reply, = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent(f"组卡 {token} 100001"))))
    assert reply[0] == "plain" and expected in reply[1]
    if token == "活动2":
        assert submitted == [2] and not plugin.manager.calls
    else:
        assert "活动 ID" in reply[1] and "组卡活动" in reply[1]
        assert "backend detail" not in reply[1] and not submitted


@pytest.mark.parametrize("command, tail", [("查榜", "#100 5m"), ("时速", "#100 5m"), ("查榜", "#100")])
def test_hash_rank_examples_use_the_current_event(command, tail) -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager = _FakeManager(_events())
    plugin.renderer = _FailingRenderer()
    cloud = _FakeCloud()
    plugin._get_cloud_client = lambda: cloud
    reply, = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent(f"{command} {tail}"))))
    assert cloud.calls == [("tw", 2, "100")]
    assert reply[0] == "plain" and "活动 2" in reply[1]


@pytest.mark.parametrize("token", ["42", "#42", "＃４２"])
def test_explicit_event_ids_work_with_no_calendar(token) -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager = _FakeManager(RuntimeError("unexpected MasterData request"))
    plugin.renderer = _FailingRenderer()
    cloud = _FakeCloud()
    plugin._get_cloud_client = lambda: cloud
    reply, = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent(f"查榜 {token} 100"))))
    assert reply[0] == "plain" and "活动 42" in reply[1]
    assert cloud.calls == [("tw", 42, "100")]
    assert not plugin.manager.calls
