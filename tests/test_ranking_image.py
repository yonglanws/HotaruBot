"""Ranking image (X-04): ranking.html template, image-first dispatch, budgets."""

from __future__ import annotations

import asyncio
import importlib
import json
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
    api.logger = logging.getLogger("test.bdon.ranking.image")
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
render_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")
cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")

CloudError = cloud_mod.CloudError
RenderError = render_mod.RenderError
TEMPLATE_DIR = ROOT / "bdon" / "templates"


class _FakeEvent:
    def plain_result(self, text: str):
        return ("plain", text)

    def image_result(self, path: str):
        return ("image", path)


class _FakeCloud:
    def __init__(self, *, line=None, snapshot=None, line_error=None):
        self.line = line or {}
        self.snapshot = snapshot or {}
        self.line_error = line_error
        self.snapshot_calls = 0

    async def ranking_line(self, region, event_id, ranks):
        if self.line_error is not None:
            raise self.line_error
        return self.line

    async def event_ranking(self, region, event_id, ranks):
        self.snapshot_calls += 1
        return self.snapshot


class _FakeRenderer:
    def __init__(self, result: str | None = "out/ranking.jpg", error: Exception | None = None):
        self.result = result
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    async def render(self, template_name, context, **kwargs):
        self.calls.append((template_name, context))
        if self.error is not None:
            raise self.error
        return self.result


def _line_payload() -> dict:
    return {
        "region": "tw",
        "eventId": 42,
        "eventName": "",
        "windowKnown": True,
        "startAt": 1790000000,
        "endAt": 1790600000,
        "sampledAt": 1790123456,
        "stale": False,
        "staleSeconds": 12,
        "tiers": [
            {"rank": 1, "score": 12345678, "delta": 45678, "speedPerHour": 45678},
            {"rank": 10, "score": 2345678, "delta": 0, "speedPerHour": 0},
            {"rank": 100, "score": None, "missing": True},
        ],
    }


def _snapshot_payload() -> dict:
    return {
        "ranking": [
            {"rank": 1, "point": 1234567, "profile": {"name": "Alice", "profileId": "1"}},
            {"rank": 100, "point": 234567, "profile": {"name": "Bob", "profileId": "2"}},
        ]
    }


async def _collect(generator):
    return [item async for item in generator]


def _plugin(config: dict | None = None):
    return plugin_main.BdonPlugin(None, config or {"auto_sync": False})


def _html(context: dict) -> str:
    env = render_mod.build_environment(TEMPLATE_DIR)
    return env.get_template("ranking.html").render(**context)


def test_ranking_template_renders_line_without_names() -> None:
    plugin = _plugin()
    context = plugin._ranking_context("tw", "tw", "", "42", _line_payload(), "line")
    html = _html(context)
    assert "#1" in html and "#10" in html and "#100" in html
    assert "12,345,678" in html
    assert "+45,678" in html
    assert "暂无采样" in html
    # Line payloads carry no names at all; the page must not invent one.
    assert "Alice" not in html and "Bob" not in html
    assert html.count("data:image") == 0
    # A1/A3-style budget: the page is a table, not a list of card images.
    assert len(html.encode("utf-8")) <= 150 * 1024


def test_ranking_template_snapshot_keeps_id_out_of_both_contexts() -> None:
    payload = _snapshot_payload()
    payload["ranking"][0]["profile"]["profileId"] = "secret-id-1"
    payload["ranking"][1]["profile"] = {"name": "   ", "profileId": "secret-id-2"}
    context = _plugin()._ranking_context("tw", "tw", "", "42", payload, "snapshot")
    assert "Alice" not in repr(context) and "secret-id" not in repr(context)
    html = _html(context)
    assert "1,234,567" in html and "默认隐藏" in html
    assert "Alice" not in html and "secret-id" not in html

    shown = _plugin({"auto_sync": False, "ranking_show_names": True})
    context = shown._ranking_context("tw", "tw", "", "42", payload, "snapshot")
    html = _html(context)
    assert "Alice" in html and "secret-id" not in repr(context) and "secret-id" not in html
    assert html.count('<span class="player-name">') == 1


def test_string_false_is_not_a_privacy_opt_in() -> None:
    context = _plugin({"ranking_show_names": "false"})._ranking_context(
        "tw", "tw", "", "42", _snapshot_payload(), "snapshot",
    )
    assert not context["show_names"] and "Alice" not in repr(context)


def test_ranking_context_gap_window_and_missing() -> None:
    plugin = _plugin()
    context = plugin._ranking_context("tw", "tw", "", "42", _line_payload(), "line")
    tiers = context["tiers"]
    assert [tier["rank"] for tier in tiers] == [1, 10, 100]
    assert tiers[1]["gap"] == 2345678 - 12345678
    assert tiers[2]["missing"] is True and tiers[2]["gap"] is None
    assert context["mode"] == "line"
    assert context["window_label"] and "~" in context["window_label"]
    assert context["sampled_label"]
    assert context["stale"] is False


def test_ranking_handler_renders_image_first() -> None:
    plugin = _plugin()
    cloud = _FakeCloud(line=_line_payload())
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    renderer = _FakeRenderer()
    plugin.renderer = renderer  # type: ignore[assignment]
    results = asyncio.run(
        _collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "42 100"))
    )
    assert results == [("image", "out/ranking.jpg")]
    assert renderer.calls and renderer.calls[0][0] == "ranking.html"
    context = renderer.calls[0][1]
    assert context["mode"] == "line" and context["show_names"] is False


def test_ranking_handler_falls_back_to_text_when_render_fails() -> None:
    plugin = _plugin()
    cloud = _FakeCloud(line=_line_payload())
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    plugin.renderer = _FakeRenderer(error=RenderError("t2i down"))  # type: ignore[assignment]
    results = asyncio.run(
        _collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "42 100"))
    )
    assert results[0][0] == "plain"
    assert "当前榜线" in results[0][1] and "12,345,678" in results[0][1]


def test_ranking_handler_snapshot_image_keeps_names_hidden() -> None:
    plugin = _plugin()
    cloud = _FakeCloud(
        line_error=CloudError("down", status=503),
        snapshot=_snapshot_payload(),
    )
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    renderer = _FakeRenderer()
    plugin.renderer = renderer  # type: ignore[assignment]
    results = asyncio.run(
        _collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "42 100"))
    )
    assert results == [("image", "out/ranking.jpg")]
    context = renderer.calls[0][1]
    assert context["mode"] == "snapshot" and context["show_names"] is False
    assert cloud.snapshot_calls == 1


def _ranking_payload(source: str, count: int) -> dict:
    # Deliberately reverse the order and use int64 scores and long escaped text.
    rows = []
    for rank in range(count, 0, -1):
        if source == "line":
            rows.append({
                "rank": rank, "score": 2**63 - rank, "delta": 2**63 - 1,
                "speedPerHour": -(2**63), "sampledAt": 1790123456,
            })
        else:
            rows.append({
                "rank": str(rank), "point": str(2**63 - rank),
                "profile": {"name": "<&🗾{{" * 512, "profileId": "test-id"},
            })
    return {
        **(_line_payload() | {"tiers": rows} if source == "line" else {"ranking": rows}),
        "eventName": "<&🗾{{" * 8192,
    }


def test_ranking_css_lives_inside_the_base_stylesheet() -> None:
    html = _html(_plugin()._ranking_context("tw", "tw", "", "42", _line_payload(), "line"))
    head, body = html.split("</head>", 1)
    assert head.count("<style>") == head.count("</style>") == 1
    assert ".ranking-page .tier-row" in head.split("</style>", 1)[0]
    assert ".ranking-page .tier-row" not in body


@pytest.mark.parametrize("source", ["line", "snapshot"])
def test_ranking_image_shows_only_first_40_ordered_tiers_and_narrowing_hint(source) -> None:
    context = _plugin()._ranking_context("tw", "tw", "tw", "42", _ranking_payload(source, 100), source)
    assert [row["rank"] for row in context["tiers"]] == list(range(1, 41))
    html = _html(context)
    assert html.count('<div class="tier-row') == 40
    assert "结果过多" in html and "100" in html and "40" in html
    assert "tw 查榜 42 1-10" in html


@pytest.mark.parametrize("source", ["line", "snapshot"])
def test_ranking_worst_case_budget_measures_font_and_serialized_request(source, tmp_path, monkeypatch) -> None:
    from PIL import Image

    image_path = tmp_path / "capture.jpg"
    Image.new("RGB", (1, 1)).save(image_path)
    image_bytes = image_path.read_bytes()
    plugin = _plugin({"auto_sync": False, "ranking_show_names": True})
    context = plugin._ranking_context("tw", "tw", "tw", "42", _ranking_payload(source, 100), source)
    direct = render_mod.RenderService("https://renderer.invalid", tmp_path)
    sizes = []

    def check_budget(html, payload):
        assert html.count("data:font/woff2;base64,") == 1
        assert html.count('<div class="tier-row') == 40
        # Default json.dumps escapes Unicode; this is stricter than UTF-8 HTML alone.
        size = len(json.dumps(payload).encode("utf-8"))
        sizes.append(size)
        assert size <= 2 * 1024 * 1024

    async def record_post(payload):
        check_budget(payload["html"], payload)
        return image_bytes, "image/jpeg"

    async def record_built_in(template, data, *, return_url, options, **_):
        check_budget(template, {"tmpl": template, "data": data, "options": options})
        return str(image_path)

    monkeypatch.setattr(direct, "_post", record_post)
    for backend in (direct, render_mod.AstrBotRenderService(record_built_in)):
        renderer = render_mod.PageRenderer(TEMPLATE_DIR, backend)
        asyncio.run(renderer.render(
            "ranking.html", context, width=plugin_main.LIST_WIDTH, image_type="jpeg",
            quality=plugin_main.LIST_JPEG_QUALITY, scale=plugin_main.LIST_SCALE, cache_ttl=0,
        ))
    assert len(sizes) == 2


@pytest.mark.parametrize("source, rows_key, score_key", [("line", "tiers", "score"), ("snapshot", "ranking", "point")])
def test_gap_is_this_score_minus_previous_displayed_score_and_stops_at_missing(source, rows_key, score_key) -> None:
    data = {rows_key: [
        {"rank": 20, score_key: 125},
        {"rank": 10, score_key: 100},
        {"rank": 5, score_key: 900, "missing": True},
        {"rank": 2, score_key: 1000},
        {"rank": 1, score_key: 1200},
    ]}
    tiers = _plugin()._ranking_context("tw", "tw", "", "42", data, source)["tiers"]
    assert [(tier["rank"], tier["gap"]) for tier in tiers] == [
        (1, None), (2, -200), (5, None), (10, None), (20, 25),
    ]


def test_ranking_treats_out_of_contract_score_as_missing() -> None:
    payload = {"ranking": [{"rank": 1, "point": "9" * 4000}]}
    context = _plugin()._ranking_context("tw", "tw", "", "42", payload, "snapshot")
    assert context["tiers"][0]["missing"] is True
    assert "#1  暂无数据" in plugin_main.BdonPlugin._format_ranking("tw", "42", payload)


@pytest.mark.parametrize("source", ["line", "snapshot"])
@pytest.mark.parametrize("empty_result", [None, "", "   "])
def test_empty_renderer_falls_back_to_ordered_anonymous_full_text(source, empty_result) -> None:
    plugin = _plugin({"auto_sync": False, "ranking_show_names": True})
    data = _ranking_payload(source, 101)
    cloud = _FakeCloud(line=data) if source == "line" else _FakeCloud(
        snapshot=data, line_error=CloudError("down", status=503),
    )
    plugin._get_cloud_client = lambda: cloud
    plugin.renderer = _FakeRenderer(result=empty_result)
    results = asyncio.run(
        _collect(plugin._handle_cloud_query(_FakeEvent(), "tw", "", "ranking", "42 1-100"))
    )
    assert len(results) == 1 and results[0][0] == "plain"
    text = results[0][1]
    assert [int(row.split()[0][1:]) for row in text.splitlines() if row.startswith("#")] == list(range(1, 101))
    assert text.splitlines()[-1].startswith("结果过多：共 101 档")
    assert "test-id" not in text and "🗾" not in text
    assert "9,223,372,036,854,775,807" in text


def test_ranking_config_option_defaults_off() -> None:
    schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
    assert schema["ranking_show_names"]["type"] == "bool"
    assert schema["ranking_show_names"]["default"] is False
