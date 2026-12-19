"""Ranking command behaviour: rank-spec parsing, defaults and text output."""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.star" in sys.modules:
        return

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon.ranking")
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
params = importlib.import_module("astrbot_plugin_bdon.bdon.params")


class _FakeEvent:
    def plain_result(self, text: str):
        return ("plain", text)

    def image_result(self, path: str):
        return ("image", path)


class _FailingRenderer:
    """Keeps these assertions on the text formatter; X-04 covers images."""

    async def render(self, *args, **kwargs):
        raise RuntimeError("t2i down")


class _FakeCloud:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int, str]] = []
        self.snapshot_calls: list[tuple[str, int, str]] = []

    async def ranking_line(self, region: str, event_id: int, ranks: str = "1,10,100"):
        self.calls.append((region, event_id, ranks))
        wanted = [int(v) for v in ranks.split(",") if v]
        return {"tiers": [{"rank": rank, "score": 1000 - rank} for rank in wanted]}

    async def event_ranking(self, region: str, event_id: int, ranks: str = "1,10,100"):
        self.snapshot_calls.append((region, event_id, ranks))
        wanted = [int(v) for v in ranks.split(",") if v]
        return {
            "ranking": [
                {"rank": rank, "point": 1000 - rank, "profile": {"name": f"P{rank}"}}
                for rank in wanted
            ]
        }


async def _collect(gen):
    return [item async for item in gen]


def _run_ranking(plugin, cloud, args: str):
    plugin.renderer = _FailingRenderer()  # type: ignore[assignment]
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    return asyncio.run(
        _collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", args))
    )


def test_ranking_defaults_to_haruki_ladder() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _FakeCloud()
    results = _run_ranking(plugin, cloud, "42")
    assert results and results[0][0] == "plain"
    assert cloud.calls == [("tw", 42, params.DEFAULT_RANK_SPEC)]
    # Every default tier is rendered, not just the first 20.
    assert len(results[0][1].splitlines()) == 1 + len(params.DEFAULT_RANKS)


def test_ranking_accepts_haruki_style_space_separated_ranks() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _FakeCloud()
    _run_ranking(plugin, cloud, "42 100 1000")
    assert cloud.calls == [("tw", 42, "100,1000")]


def test_ranking_accepts_range_and_unit_syntax() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _FakeCloud()
    _run_ranking(plugin, cloud, "42 1-10,20,1k")
    assert cloud.calls == [("tw", 42, "1,2,3,4,5,6,7,8,9,10,20,1000")]


def test_ranking_rejects_bad_rank_spec_without_calling_cloud() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _FakeCloud()
    results = _run_ranking(plugin, cloud, "42 0")
    assert results and results[0][0] == "plain"
    assert "名次参数有误" in results[0][1]
    assert cloud.calls == []

    results = _run_ranking(plugin, cloud, "42 1-101")
    assert "名次参数有误" in results[0][1]
    assert cloud.calls == []


def test_ranking_requires_positive_event_id() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _FakeCloud()
    results = _run_ranking(plugin, cloud, "abc")
    assert results and "活动 ID 必须是正整数" in results[0][1]
    assert cloud.calls == []


def test_ranking_usage_mentions_default_and_limit() -> None:
    help_mod = importlib.import_module("astrbot_plugin_bdon.bdon.help")
    text = help_mod.help_text("ranking") or ""
    assert "用法" in text
    assert str(len(params.DEFAULT_RANKS)) in text
    assert str(params.MAX_RANKS) in text


def test_ranking_empty_and_speed_daily_commands_default_to_current_event() -> None:
    from datetime import datetime, timedelta, timezone

    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    now = datetime.now(timezone.utc)
    fake_event = types.SimpleNamespace(
        id=77,
        name="当期示例",
        event_type=1,
        type_label="常规活动",
        status="ongoing",
        start_dt=now - timedelta(days=1),
        end_dt=now + timedelta(days=3),
        display_end_dt=None,
        banner_url="https://assets.invalid/banner.png",
        banner_fallback="",
        timezone="Asia/Taipei",
    )

    class _Manager:
        async def get_dataset(self, region, script):
            return types.SimpleNamespace(events=[fake_event], items_for=lambda k: [fake_event])

    class _HistoryCloud(_FakeCloud):
        def __init__(self):
            super().__init__()
            self.history_calls = []

        async def ranking_history(self, region, event_id, ranks, step):
            self.history_calls.append((region, event_id, ranks, step))
            return {"series": []}

    plugin.manager = _Manager()  # type: ignore[assignment]
    plugin.renderer = _FailingRenderer()  # type: ignore[assignment]
    cloud = _HistoryCloud()
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]

    res = asyncio.run(_collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "")))
    assert res and res[0][0] == "plain" and "活动 77" in res[0][1]
    assert cloud.calls == [("tw", 77, params.DEFAULT_RANK_SPEC)]

    res_5m = asyncio.run(_collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "5m")))
    assert res_5m and "活动 77" in res_5m[0][1]
    assert cloud.history_calls[-1][3] == "5m"

    res_speed = asyncio.run(_collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking_speed", "1-10")))
    assert res_speed and "活动 77" in res_speed[0][1]
    assert cloud.calls[-1] == ("tw", 77, "1,2,3,4,5,6,7,8,9,10")

    res_daily = asyncio.run(_collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking_daily", "")))
    assert res_daily and "活动 77" in res_daily[0][1]
    assert cloud.history_calls[-1][3] == "1d"


def test_format_ranking_renders_every_row() -> None:
    rows = {"ranking": [{"rank": i, "point": i, "profile": {"name": f"N{i}"}} for i in range(1, 31)]}
    text = plugin_main.BdonPlugin._format_ranking("tw", "7", rows)
    assert text.splitlines()[0].startswith("活动 7")
    assert len(text.splitlines()) == 31
    assert "#30" in text

    # Over the cap the tail is summarised instead of printed.
    rows = {"ranking": [{"rank": i, "point": i} for i in range(1, params.MAX_RANKS + 11)]}
    text = plugin_main.BdonPlugin._format_ranking("tw", "7", rows)
    assert len(text.splitlines()) == 1 + params.MAX_RANKS + 1
    assert "共" in text.splitlines()[-1]


def test_disabled_event_ranking_explains_and_guides() -> None:
    from datetime import datetime, timedelta, timezone

    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    now = datetime.now(timezone.utc)
    fake_event = types.SimpleNamespace(
        id=8,
        name="普通第八期",
        event_type=2,
        type_label="常规活动",
        start_at="2026/12/09 12:00:00",
        end_at="2026/12/18 14:59:59",
        start_dt=now - timedelta(days=2),
        end_dt=now + timedelta(days=2),
        banner_url="",
        banner_fallback="",
        timezone="Asia/Taipei",
        ranking_score=False,
        challenge_songs=[],
    )

    class _Manager:
        async def get_dataset(self, region, script):
            return types.SimpleNamespace(events=[fake_event], items_for=lambda k: [fake_event])

    class _EmptyCloud:
        async def ranking_line(self, region, event_id, ranks):
            return {"tiers": [{"rank": 1, "missing": True}]}

        async def event_ranking(self, region, event_id, ranks):
            return {}

    plugin.manager = _Manager()  # type: ignore[assignment]
    plugin.renderer = _FailingRenderer()  # type: ignore[assignment]
    plugin._get_cloud_client = lambda: _EmptyCloud()  # type: ignore[assignment]

    res = asyncio.run(_collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "")))
    assert res and res[0][0] == "plain"
    assert "未开放" in res[0][1] and "活动 #8" in res[0][1]
    assert "查排位" in res[0][1] and "激奏榜" in res[0][1]

    fake_event.challenge_songs = [types.SimpleNamespace(id=1, song=None)]
    res_ch = asyncio.run(_collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "")))
    assert res_ch and "挑战榜 8" in res_ch[0][1]


def test_disabled_event_explicit_id_loads_metadata_for_explanation() -> None:
    from datetime import datetime, timedelta, timezone

    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    now = datetime.now(timezone.utc)
    fake_event = types.SimpleNamespace(
        id=8,
        name="普通第八期",
        event_type=2,
        type_label="常规活动",
        start_at="2026/12/09 12:00:00",
        end_at="2026/12/18 14:59:59",
        start_dt=now - timedelta(days=2),
        end_dt=now + timedelta(days=2),
        banner_url="",
        banner_fallback="",
        timezone="Asia/Taipei",
        ranking_score=False,
        challenge_songs=[],
    )

    class _Manager:
        async def get_dataset(self, region, script):
            return types.SimpleNamespace(events=[fake_event], items_for=lambda k: [fake_event])

    class _EmptyCloud:
        async def ranking_line(self, region, event_id, ranks):
            return {"tiers": [{"rank": 1, "missing": True}]}

        async def event_ranking(self, region, event_id, ranks):
            return {}

    plugin.manager = _Manager()  # type: ignore[assignment]
    plugin.renderer = _FailingRenderer()  # type: ignore[assignment]
    plugin._get_cloud_client = lambda: _EmptyCloud()  # type: ignore[assignment]

    res = asyncio.run(_collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "8")))
    assert res and res[0][0] == "plain"
    assert "未开放" in res[0][1] and "活动 #8" in res[0][1]


def test_auto_ranking_calendar_sync_runs_when_changed() -> None:
    from datetime import datetime, timezone

    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    sync_calls: list[tuple[str, list]] = []

    class _FakeSyncCloud:
        async def sync_ranking_events(self, region, events):
            sync_calls.append((region, events))
            return {"upserted": len(events)}

    fake_ev = types.SimpleNamespace(
        id=8,
        name="活动8",
        event_type=2,
        start_dt=datetime(2026, 12, 9, 4, 0, tzinfo=timezone.utc),
        end_dt=datetime(2026, 12, 18, 6, 59, tzinfo=timezone.utc),
        display_end_dt=None,
        ranking_score=True,
    )
    plugin._get_cloud_client = lambda: _FakeSyncCloud()  # type: ignore[assignment]
    plugin.manager.has_required_data = lambda region: region == "tw"  # type: ignore[assignment]

    async def _fake_dataset(region, script):
        return types.SimpleNamespace(events=[fake_ev])

    plugin.manager.get_dataset = _fake_dataset  # type: ignore[assignment]

    asyncio.run(plugin._sync_ranking_calendar_best_effort(["tw", "jp"]))
    assert len(sync_calls) == 1 and sync_calls[0][0] == "tw"
    assert sync_calls[0][1][0]["eventId"] == 8

    # Unchanged payload is deduplicated on repeat call.
    asyncio.run(plugin._sync_ranking_calendar_best_effort(["tw"]))
    assert len(sync_calls) == 1
