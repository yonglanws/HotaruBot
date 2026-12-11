"""Ranking history (X-03): cloud paths, snapshot fallback, text output."""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
import types
from pathlib import Path

import pytest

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
cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")
constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")

CloudClient = cloud_mod.CloudClient
CloudError = cloud_mod.CloudError


class _FakeEvent:
    def plain_result(self, text: str):
        return ("plain", text)

    def image_result(self, path: str):
        return ("image", path)


class _FailingRenderer:
    """Forces the text fallback; X-04 image output is covered separately."""

    async def render(self, *args, **kwargs):
        raise RuntimeError("t2i down")


class _FakeCloud:
    def __init__(
        self,
        *,
        line: dict | None = None,
        history: dict | None = None,
        snapshot: dict | None = None,
        line_error: Exception | None = None,
        history_error: Exception | None = None,
        snapshot_error: Exception | None = None,
    ) -> None:
        self.line = line or {}
        self.history = history or {}
        self.snapshot = snapshot or {}
        self.line_error = line_error
        self.history_error = history_error
        self.snapshot_error = snapshot_error
        self.line_calls = 0
        self.history_calls = 0
        self.snapshot_calls = 0

    async def ranking_line(self, region: str, event_id: int, ranks: str):
        self.line_calls += 1
        if self.line_error is not None:
            raise self.line_error
        return self.line

    async def ranking_history(self, region: str, event_id: int, ranks: str, step: str):
        self.history_calls += 1
        if self.history_error is not None:
            raise self.history_error
        return self.history

    async def event_ranking(self, region: str, event_id: int, ranks: str):
        self.snapshot_calls += 1
        if self.snapshot_error is not None:
            raise self.snapshot_error
        return self.snapshot


async def _collect(generator):
    return [item async for item in generator]


def test_cloud_client_uses_the_ranking_paths() -> None:
    client = CloudClient("http://cloud.invalid", "key")
    calls: list[tuple[str, dict | None]] = []

    async def fake_get_json(path: str, params: dict | None = None):
        calls.append((path, params))
        return {"ok": True}

    client.get_json = fake_get_json  # type: ignore[assignment]
    assert asyncio.run(client.ranking_line("tw", 42, "1,10")) == {"ok": True}
    assert asyncio.run(client.ranking_history("jp", 7, "100", "5m")) == {"ok": True}
    assert calls == [
        ("/v1/ranking/events/tw/42/line", {"ranks": "1,10"}),
        ("/v1/ranking/events/jp/7/history", {"ranks": "100", "step": "5m"}),
    ]


def test_line_success_does_not_fall_back() -> None:
    cloud = _FakeCloud(line={"tiers": [{"rank": 1, "score": 100}]})
    source, payload = asyncio.run(
        plugin_main._ranking_line_or_snapshot(cloud, "tw", 42, "1,10")
    )
    assert source == "line" and payload == cloud.line
    assert cloud.snapshot_calls == 0


@pytest.mark.parametrize("status", [0, 502, 503, 504])
def test_line_falls_back_on_transient_errors(status: int) -> None:
    cloud = _FakeCloud(
        line_error=CloudError("down", status=status),
        snapshot={"ranking": [{"rank": 1, "point": 100}]},
    )
    source, payload = asyncio.run(
        plugin_main._ranking_line_or_snapshot(cloud, "tw", 42, "1,10")
    )
    assert source == "snapshot" and payload["ranking"] == cloud.snapshot["ranking"]
    assert payload["snapshotObservedAt"] > 0 and "snapshotObservedAt" not in cloud.snapshot
    assert cloud.snapshot_calls == 1


@pytest.mark.parametrize("status", [400, 404])
def test_line_does_not_fall_back_on_definitive_errors(status: int) -> None:
    cloud = _FakeCloud(line_error=CloudError("bad", status=status))
    with pytest.raises(CloudError):
        asyncio.run(plugin_main._ranking_line_or_snapshot(cloud, "tw", 42, "1,10"))
    assert cloud.snapshot_calls == 0


def test_both_endpoints_failing_reports_both() -> None:
    cloud = _FakeCloud(
        line_error=CloudError("down", status=503),
        snapshot_error=CloudError("also down", status=502),
    )
    with pytest.raises(CloudError) as excinfo:
        asyncio.run(plugin_main._ranking_line_or_snapshot(cloud, "tw", 42, "1,10"))
    assert "实时榜线也失败" in str(excinfo.value)


def test_format_ranking_line() -> None:
    data = {
        "sampledAt": 1790123456,
        "stale": True,
        "staleSeconds": 90,
        "tiers": [
            {"rank": 1, "score": 1234567, "delta": 4567, "speedPerHour": 4567},
            {"rank": 100, "score": None, "missing": True},
        ],
    }
    text = plugin_main.BdonPlugin._format_ranking_line("tw", "42", data)
    assert "活动 42" in text
    assert "1,234,567" in text and "+4,567" in text
    assert "#100  暂无采样" in text
    assert "过期" in text


def test_ranking_history_aliases_route_to_ranking() -> None:
    for word in ("榜线历史", "榜線歷史", "查线历史", "查線歷史", "ranking-history"):
        match = plugin_main.COMMAND_RE.match(f"{word} 42 100 1h")
        assert match is not None, word
        assert (match.group("cmd") or "").lower() == word.lower()
        assert constants.COMMAND_ALIASES[word] == "ranking"
    match = plugin_main.COMMAND_RE.match("查线 42")
    assert match is not None and match.group("cmd") == "查线"


def test_handler_uses_line_output() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.renderer = _FailingRenderer()  # type: ignore[assignment]
    cloud = _FakeCloud(line={"tiers": [{"rank": 1, "score": 1000}]})
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    results = asyncio.run(
        _collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "42 100"))
    )
    assert results[0][0] == "plain"
    assert "当前榜线" in results[0][1] and "1,000" in results[0][1]
    assert cloud.snapshot_calls == 0


def test_handler_falls_back_to_snapshot_text() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.renderer = _FailingRenderer()  # type: ignore[assignment]
    cloud = _FakeCloud(
        line_error=CloudError("down", status=503),
        snapshot={"ranking": [{"rank": 1, "point": 100, "profile": {"name": "synthetic-name", "profileId": "synthetic-id"}}]},
    )
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    results = asyncio.run(
        _collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "42 100"))
    )
    assert results[0][0] == "plain"
    text = results[0][1]
    assert "#1" in text and "100" in text
    assert "synthetic-name" not in text and "synthetic-id" not in text
    assert cloud.snapshot_calls == 1


def test_handler_ranking_with_step_passes_step_to_history() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.renderer = _FailingRenderer()  # type: ignore[assignment]
    calls: list[tuple[str, int, str, str]] = []
    cloud = _FakeCloud(
        line={"tiers": [{"rank": 100, "score": 2000}]},
        history={
            "step": "5m",
            "series": [{"rank": 100, "points": [{"t": 1, "score": 10}, {"t": 2, "score": 20}]}],
        },
    )

    async def tracked_history(region: str, event_id: int, ranks: str, step: str):
        calls.append((region, event_id, ranks, step))
        return cloud.history

    cloud.ranking_history = tracked_history  # type: ignore[assignment]
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    results = asyncio.run(
        _collect(
            plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "42 100 5m")
        )
    )
    assert results[0][0] == "plain"
    assert "2,000" in results[0][1]
    assert calls == [("tw", 42, "100", "5m")]


def test_monotone_cubic_svg_path_and_history_charts() -> None:
    path_d = plugin_main._monotone_cubic_svg_path([(0.0, 100.0), (50.0, 60.0), (100.0, 20.0)])
    assert path_d.startswith("M 0.0,100.0 C ")
    assert plugin_main._monotone_cubic_svg_path([(10.0, 20.0)]) == ""

    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    data = {
        "eventName": "测试活动",
        "step": "1h",
        "coverage": 0.95,
        "gaps": [{"from": 1790007200, "to": 1790010800}],
        "gapsAvailable": True,
        "series": [
            {
                "rank": 100,
                "points": [
                    {"t": 1790000000, "score": 10000},
                    {"t": 1790003600, "score": 25000},
                    {"t": 1790014400, "score": 55000},
                    {"t": 1790018000, "score": 80000},
                ],
            }
        ],
    }
    env = plugin_main.PageRenderer(ROOT / "bdon" / "templates", None).env
    line_ctx = plugin._ranking_context(
        "tw",
        "cn",
        "",
        "42",
        {"tiers": [{"rank": 100, "score": 80000, "delta": 25000, "speedPerHour": 25000}]},
        "line",
        data,
    )
    assert len(line_ctx["history_charts"]) == 2
    ranking_html = env.get_template("ranking.html").render(**line_ctx)
    assert "点数走势" in ranking_html and "时速 / 增量走势" in ranking_html
    assert "断档" in ranking_html
    assert "HotaruBot" in ranking_html and "Designed by yonglanws" in ranking_html
