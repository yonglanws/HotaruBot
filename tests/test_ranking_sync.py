"""Ranking calendar sync (X-05): payload mapping, admin command, cloud path."""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
import types
from datetime import datetime, timezone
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
    api.logger = logging.getLogger("test.bdon.ranking.sync")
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
cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")
constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")

CloudClient = cloud_mod.CloudClient
CloudError = cloud_mod.CloudError


def _event(**overrides):
    values = {
        "id": 42,
        "name": "活动 42",
        "event_type": 1,
        "start_dt": datetime(2026, 9, 30, 18, 0),
        "end_dt": datetime(2026, 10, 8, 20, 59, 59),
        "display_end_dt": datetime(2026, 10, 9, 20, 59, 59),
        "timezone": "Asia/Shanghai",
        "ranking_score": True,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class _FakeEvent:
    def __init__(self, admin: bool = True):
        self.admin = admin
        self.stopped = False

    def is_admin(self) -> bool:
        return self.admin

    def stop_event(self) -> None:
        self.stopped = True

    def plain_result(self, text: str):
        return ("plain", text)


class _FakeCloud:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.calls: list[tuple[str, list[dict]]] = []

    async def sync_ranking_events(self, region, events):
        self.calls.append((region, events))
        if self.error is not None:
            raise self.error
        return {"upserted": len(events)}


class _FakeDataset:
    def __init__(self, events):
        self.events = events

    def items_for(self, kind):
        assert kind == "event"
        return self.events


class _FakeManager:
    def __init__(self, datasets):
        self.datasets = datasets
        self.calls: list[tuple[str, str]] = []

    async def get_dataset(self, region, script):
        self.calls.append((region, script))
        return _FakeDataset(self.datasets.get(region, []))


async def _collect(generator):
    return [item async for item in generator]


def test_build_payload_maps_fields_and_skips_undated() -> None:
    payload, skipped = calendar_mod.build_ranking_events(
        [
            _event(),
            _event(id=43, start_dt=None),
            _event(id=44, end_dt=None),
            _event(id=45, ranking_score=False, event_type=2),
        ]
    )
    assert skipped == 2
    assert [item["eventId"] for item in payload] == [42, 45]
    first = payload[0]
    assert first["startAt"] == int(datetime(2026, 9, 30, 10, 0, tzinfo=timezone.utc).timestamp())
    assert first["endAt"] == int(datetime(2026, 10, 8, 12, 59, 59, tzinfo=timezone.utc).timestamp())
    assert first["rankingEnabled"] is True
    assert payload[1]["rankingEnabled"] is False
    assert payload[1]["eventType"] == 2


def test_build_payload_rejects_zero_length_window() -> None:
    payload, skipped = calendar_mod.build_ranking_events(
        [_event(start_dt=datetime(2026, 9, 30, 18, 0), end_dt=datetime(2026, 9, 30, 18, 0))]
    )
    assert payload == [] and skipped == 1


def test_sync_commands_route_without_becoming_a_kind() -> None:
    for word in constants.RANKING_SYNC_COMMANDS:
        match = plugin_main.COMMAND_RE.match(f"{word}")
        assert match is not None, word
        assert (match.group("cmd") or "").lower() == word.lower()
        assert word not in constants.COMMAND_ALIASES
    match = plugin_main.COMMAND_RE.match("jp 同步榜线活动")
    assert match is not None and match.group("region") == "jp"


def test_cloud_client_posts_the_calendar() -> None:
    client = CloudClient("http://cloud.invalid", "key")
    calls: list[tuple[str, dict]] = []

    async def fake_post_json(path, body):
        calls.append((path, body))
        return {"upserted": 2}

    client.post_json = fake_post_json  # type: ignore[assignment]
    result = asyncio.run(
        client.sync_ranking_events("tw", [{"eventId": 1, "startAt": 1, "endAt": 2}])
    )
    assert result == {"upserted": 2}
    path, body = calls[0]
    assert path == "/v1/ranking/events/sync"
    assert body["region"] == "tw" and body["source"] == "plugin-masterdata"
    assert body["events"][0]["eventId"] == 1


def test_handler_requires_admin() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    event = _FakeEvent(admin=False)
    results = asyncio.run(_collect(plugin._handle_ranking_sync(event, "")))
    assert results[0][0] == "plain" and "管理员" in results[0][1]


def test_handler_requires_cloud() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin._get_cloud_client = lambda: None  # type: ignore[assignment]
    results = asyncio.run(_collect(plugin._handle_ranking_sync(_FakeEvent(), "")))
    assert results[0][0] == "plain"
    assert "cloud" in results[0][1].lower() or "云端" in results[0][1]


def test_handler_syncs_one_region_with_prefix() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _FakeCloud()
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    plugin.manager = _FakeManager({"jp": [_event(id=7)]})  # type: ignore[assignment]
    results = asyncio.run(_collect(plugin._handle_ranking_sync(_FakeEvent(), "jp")))
    assert results[0][0] == "plain"
    assert "日服" in results[0][1] and "1 个活动" in results[0][1]
    assert [call[0] for call in cloud.calls] == ["jp"]
    assert plugin.manager.calls == [("jp", "traditional")]


def test_handler_syncs_all_regions_and_reports_skips() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _FakeCloud()
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    plugin.manager = _FakeManager(  # type: ignore[assignment]
        {
            "tw": [_event(id=1), _event(id=2, start_dt=None)],
            "jp": [],
            "kr": [_event(id=3, ranking_score=False)],
            "en": [_event(id=4)],
        }
    )
    results = asyncio.run(_collect(plugin._handle_ranking_sync(_FakeEvent(), "")))
    text = results[0][1]
    assert "榜线活动同步完成" in text
    assert "繁中服：1 个活动" in text and "跳过 1 个无日期活动" in text
    assert "日服：没有带起止时间的活动" in text
    assert {call[0] for call in cloud.calls} == {"tw", "kr", "en"}
    # rankingEnabled=false still travels so the service can skip it.
    kr_payload = dict(cloud.calls)["kr"]
    assert kr_payload[0]["rankingEnabled"] is False


def test_handler_reports_cloud_errors_per_region() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin._get_cloud_client = lambda: _FakeCloud(  # type: ignore[assignment]
        CloudError("ranking disabled", status=503, code="ranking_disabled")
    )
    plugin.manager = _FakeManager({"jp": [_event(id=7)]})  # type: ignore[assignment]
    results = asyncio.run(_collect(plugin._handle_ranking_sync(_FakeEvent(), "jp")))
    text = results[0][1]
    assert "✗ 日服" in text
    assert "上游暂时不可用" in text or "503" in text
