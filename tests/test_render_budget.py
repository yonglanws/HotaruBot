"""Render budget and quick-win regressions (rendering.md A1-A5, A7, A8).

Measured against the bundled sample MasterData so the numbers reflect real card
rows rather than hand-written stubs. That fixture lives in ``tests/.data/`` and
is gitignored, so the measurements skip on a clean checkout; every other test in
this file runs without it.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import re
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")
icons = importlib.import_module("astrbot_plugin_bdon.bdon.icons")
render_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")
models = importlib.import_module("astrbot_plugin_bdon.bdon.models")
search = importlib.import_module("astrbot_plugin_bdon.bdon.search")

from astrbot_plugin_bdon.bdon.render import PageRenderer, _inject_icons  # noqa: E402

SAMPLE_DIR = ROOT / "tests" / ".data" / "masterdata" / "hk-tw-mo"
DATA_URI = "data:image/(?:png|webp);base64,"

# The sample MasterData is not committed; a clean checkout has no cards to
# render, so the size and dedup measurements skip instead of failing.
needs_sample = pytest.mark.skipif(
    not (SAMPLE_DIR / "MasterMemberCard.json").is_file(),
    reason="sample MasterData is not downloaded (tests/.data is gitignored)",
)


def _dataset():
    from astrbot_plugin_bdon.bdon.masterdata import DatasetBuilder

    tables: dict[str, dict] = {}
    for name in constants.ALL_TABLES:
        path = SAMPLE_DIR / f"{name}.json"
        tables[name] = (
            json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"_allData": []}
        )
    return DatasetBuilder(
        constants.REGIONS["tw"], "https://example.invalid", script="simplified"
    ).build(tables)


def _renderer() -> PageRenderer:
    renderer = PageRenderer(ROOT / "bdon" / "templates", None)
    renderer.font_face = ""  # the font is measured separately (R-03)
    return renderer


def _card_context(dataset, count: int) -> dict:
    cards = dataset.cards[:count]
    resolved = search.Resolved(
        mode="list", items=list(cards), total=len(cards), query="", suggestions=[]
    )
    profile = constants.REGIONS["tw"]
    return {
        "region": profile,
        "script": "simplified",
        "script_label": constants.SCRIPT_LABELS["simplified"],
        "region_prefix": "",
        "command_label": constants.KIND_COMMANDS["card"],
        "accent": "#B86BD8",
        "page_width": constants.LIST_WIDTH,
        "page_title": f"{profile.label} · 查卡 · 汐见萤Bot",
        "resolved": resolved,
        "kind": "card",
        "columns": constants.list_columns("card", len(cards)),
    }


def _card_page(renderer: PageRenderer, dataset, count: int) -> str:
    return _inject_icons(renderer.html("card_list.html", _card_context(dataset, count)))


@needs_sample
def test_icon_payloads_appear_once_per_page() -> None:
    """A4: the same icon must not be inlined once per row."""
    renderer = _renderer()
    html = _card_page(renderer, _dataset(), 20)
    uris = re.findall(rf"{DATA_URI}[A-Za-z0-9+/=]+", html)
    assert uris, "expected the page to carry at least one icon"
    assert len(uris) == len(set(uris)), "an icon payload is inlined more than once"
    # No <img> may still point at a bundled icon URI.
    assert not re.search(rf'<img[^>]+src="{DATA_URI}', html)
    # The markup references icons by class only.
    assert "bdon-ic-" in html


@needs_sample
def test_icon_rules_cover_exactly_the_classes_used() -> None:
    renderer = _renderer()
    html = _card_page(renderer, _dataset(), 20)
    used = set(re.findall(r"\bbdon-ic-[a-z0-9-]+\b", html))
    # Every used class must have a rule, and no unused rule may be injected.
    style = html[html.index("</head>") - 4000 : html.index("</head>")]
    for cls in used:
        assert f".{cls}{{" in html, cls
    assert len(re.findall(r"background-image:url\(", html)) == len(used)


@needs_sample
def test_twenty_card_page_stays_under_the_budget() -> None:
    """A3: 20 cards must fit in 150 KiB of HTML."""
    renderer = _renderer()
    html = _card_page(renderer, _dataset(), 20)
    size = len(html.encode("utf-8"))
    assert size <= 150 * 1024, f"20-card page is {size} bytes"


def test_icon_injection_is_a_noop_without_icon_classes() -> None:
    plain = "<html><head></head><body><p>no icons</p></body></html>"
    assert _inject_icons(plain) == plain


def test_icon_class_filter_falls_back_for_unknown_uris() -> None:
    assert icons.icon_class("") == ""
    assert icons.icon_class("data:image/png;base64,NOTBUNDLED") == ""
    assert icons.icon_class("https://example.invalid/x.png") == ""
    # A bundled icon maps to a class, and the class carries a real rule.
    cls = icons.icon_class(icons.attribute_icon(1))
    assert cls.startswith(icons.CLASS_PREFIX)
    assert f".{cls}{{" in icons.icon_css_for([cls])


def test_icon_css_for_ignores_unknown_classes() -> None:
    assert icons.icon_css_for([]) == ""
    assert icons.icon_css_for(["bdon-ic-does-not-exist"]) == ""
    assert icons.icon_css_for(["bdon-ic-attr-1"]) == icons.icon_css_for(["bdon-ic-attr-1"])


def test_unbundled_icon_still_renders_as_img() -> None:
    """Templates must not lose an icon that has no generated class."""
    renderer = _renderer()
    template = renderer.env.from_string(
        "{% from '_macros.html' import icon_el %}{{ icon_el('https://x.invalid/a.png', 'attr-icon', 'a') }}"
    )
    out = template.render()
    assert "<img" in out and 'src="https://x.invalid/a.png"' in out


@needs_sample
def test_jinja_rendering_does_not_block_the_event_loop() -> None:
    """A5: a large page must not stall the loop for more than a few ms."""
    renderer = _renderer()
    dataset = _dataset()
    if not dataset.cards:
        return
    context = _card_context(dataset, len(dataset.cards))

    async def run() -> float:
        worst = 0.0
        stop = False

        async def heartbeat() -> None:
            nonlocal worst
            while not stop:
                started = time.perf_counter()
                await asyncio.sleep(0)
                worst = max(worst, time.perf_counter() - started)

        task = asyncio.create_task(heartbeat())
        await asyncio.sleep(0)
        await asyncio.to_thread(renderer.html, "card_list.html", context)
        stop = True
        await task
        return worst

    worst = asyncio.run(run())
    assert worst < 0.05, f"event loop stalled for {worst * 1000:.1f} ms"


def test_render_uses_to_thread_for_jinja(monkeypatch) -> None:
    """The render path must hand Jinja to a worker thread."""
    calls: list[str] = []
    original = asyncio.to_thread

    async def spy(func, *args, **kwargs):
        calls.append(getattr(func, "__name__", repr(func)))
        return await original(func, *args, **kwargs)

    monkeypatch.setattr(render_mod.asyncio, "to_thread", spy)

    renderer = PageRenderer(ROOT / "bdon" / "templates", None)
    renderer.font_face = ""

    class _Service:
        async def render(self, html, **kwargs):
            return "rendered"

    renderer.service = _Service()
    profile = constants.REGIONS["tw"]
    context = {
        "region": profile,
        "script": "simplified",
        "script_label": constants.SCRIPT_LABELS["simplified"],
        "region_prefix": "",
        "command_label": "帮助",
        "accent": "#0072C2",
        "page_width": constants.LIST_WIDTH,
        "page_title": "帮助",
    }
    out = asyncio.run(renderer.render("help.html", context))
    assert out == "rendered"
    assert "html" in calls


def test_missing_font_logs_one_warning(tmp_path, caplog) -> None:
    """A8: a missing font must not silently produce tofu pages."""
    isolated = tmp_path / "package"
    isolated.mkdir()
    renderer = PageRenderer(ROOT / "bdon" / "templates", None)
    renderer._font_package_dir = isolated
    renderer._font_face = None
    with caplog.at_level(logging.WARNING, logger="astrbot"):
        assert renderer.font_face == ""
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1, [r.getMessage() for r in warnings]
    assert "font" in warnings[0].getMessage().lower()


def test_cap_items_truncates_and_records_overflow() -> None:
    items = list(range(200))
    resolved = search.Resolved(mode="list", items=items, total=200)
    capped = search.cap_items(resolved, constants.LIST_ITEM_LIMIT)
    assert len(capped.items) == constants.LIST_ITEM_LIMIT
    assert capped.overflow == 200 - constants.LIST_ITEM_LIMIT
    assert capped.total == 200, "the page must still report the real match count"
    # The original is untouched.
    assert len(resolved.items) == 200 and resolved.overflow == 0

    # Below the cap nothing changes.
    small = search.Resolved(mode="list", items=items[:5], total=5)
    assert search.cap_items(small, constants.LIST_ITEM_LIMIT) is small
    # Detail results are never truncated.
    detail = search.Resolved(mode="detail", item=items[0], total=1)
    assert search.cap_items(detail, constants.LIST_ITEM_LIMIT) is detail


@needs_sample
def test_overflow_note_renders_only_when_rows_were_dropped() -> None:
    renderer = _renderer()
    dataset = _dataset()
    context = _card_context(dataset, 20)
    html = renderer.html("card_list.html", context)
    assert "结果过多" not in html

    resolved = search.cap_items(
        search.Resolved(mode="list", items=list(dataset.cards), total=len(dataset.cards)),
        constants.LIST_ITEM_LIMIT,
    )
    context["resolved"] = resolved
    context["columns"] = constants.list_columns("card", len(resolved.items))
    html = renderer.html("card_list.html", context)
    assert "overflow-note" in html
    assert "结果过多" in html
    assert str(len(dataset.cards)) in html


@needs_sample
def test_capped_list_page_stays_within_the_body_budget() -> None:
    """A1/A2: the worst list request must stay under 2.0 MiB."""
    renderer = _renderer()
    dataset = _dataset()
    resolved = search.cap_items(
        search.Resolved(mode="list", items=list(dataset.cards), total=len(dataset.cards)),
        constants.LIST_ITEM_LIMIT,
    )
    context = _card_context(dataset, len(resolved.items))
    context["resolved"] = resolved
    html = _inject_icons(renderer.html("card_list.html", context))
    assert len(resolved.items) <= constants.LIST_ITEM_LIMIT
    # Worst case: the page plus the 1.5 MB embedded font still fits the service
    # limit by a wide margin.
    assert len(html.encode("utf-8")) + 1_553_080 < 2 * 1024 * 1024


class _RecordingFallback:
    def __init__(self) -> None:
        self.calls = 0
        self.scales: list[str] = []

    async def render(self, html, **kwargs):
        self.calls += 1
        self.scales.append(str(kwargs.get("scale")))
        return "fallback-image"


def test_timeout_falls_back_to_the_configured_service() -> None:
    """A7: a slow built-in backend must not skip the fallback."""
    from astrbot_plugin_bdon.bdon.render import AstrBotRenderService, RenderError

    async def timing_out(*args, **kwargs):
        raise TimeoutError("too slow")

    fallback = _RecordingFallback()
    service = AstrBotRenderService(timing_out, fallback=fallback)
    out = asyncio.run(service.render("<p>x</p>"))
    assert out == "fallback-image"
    assert fallback.calls == 1

    # A timeout class from another library is recognised by name as well.
    class PlaywrightTimeoutError(Exception):
        pass

    async def named_timeout(*args, **kwargs):
        raise PlaywrightTimeoutError("timed out")

    fallback = _RecordingFallback()
    service = AstrBotRenderService(named_timeout, fallback=fallback)
    assert asyncio.run(service.render("<p>x</p>")) == "fallback-image"
    assert fallback.calls == 1

    # Without a fallback the timeout is still reported as a render error.
    service = AstrBotRenderService(timing_out, fallback=None)
    try:
        asyncio.run(service.render("<p>x</p>"))
    except RenderError as exc:
        assert "超时" in str(exc)
    else:
        raise AssertionError("expected RenderError without a fallback")


def test_non_timeout_error_still_steps_down_then_falls_back() -> None:
    from astrbot_plugin_bdon.bdon.render import AstrBotRenderService

    attempts: list[str] = []

    async def failing(html, data, return_url=False, options=None):
        attempts.append(str(options.get("device_scale_factor_level")))
        raise RuntimeError("boom")

    fallback = _RecordingFallback()
    service = AstrBotRenderService(failing, fallback=fallback, scale="high")
    out = asyncio.run(service.render("<p>x</p>"))
    assert out == "fallback-image"
    assert attempts == ["high", "normal"]
    assert fallback.calls == 1


def test_build_sheet_runs_off_the_event_loop() -> None:
    """Q3: chart layout must not block the loop."""
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "await asyncio.to_thread(build_sheet, score)" in source
    assert "sheet = build_sheet(score)" not in source
