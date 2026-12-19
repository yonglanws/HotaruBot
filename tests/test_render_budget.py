"""Render budget and quick-win regressions (rendering.md A1–A5, A7, A8).

Synthetic card rows exercise the actual list template and bundled assets, even
on a clean CI checkout without downloaded MasterData.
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

DATA_URI = "data:image/(?:png|webp);base64,"


def _cards(count: int, *, varied: bool = False) -> list[models.Card]:
    cards = []
    attributes = list(constants.ATTRIBUTES)
    rarities = list(constants.MEMBER_RARITIES)
    for index in range(count):
        attribute = attributes[index % len(attributes)] if varied else 1
        rarity = rarities[index % len(rarities)] if varied else 4
        attr_label, _, attr_color = constants.ATTRIBUTES[attribute]
        rarity_label, rarity_color = constants.MEMBER_RARITIES[rarity]
        thumb = f"https://example.invalid/成员卡/card-{index}/thumb.webp"
        title = f"星光舞台・きらめく & 夢の続き <{index}>"
        cards.append(models.Card(
            id=index + 1, asset_id=index + 1, title=title,
            character_name="测试角色", character_id=1, band_id=1,
            band_name="测试乐队", band_color="#4C9DF0", rarity=rarity,
            rarity_label=rarity_label, rarity_color=rarity_color,
            type_label=attr_label, type_color=attr_color,
            performance=10000, technic=11000, visual=12000, total_power=33000,
            art_url="", art_fallback="", thumb_url=thumb, thumb_fallback=thumb,
            face_url="", face_fallback="", skills=[], start_at="", start_dt=None,
            search_text=title, rarity_icon=icons.rarity_icon("card", rarity),
            type_icon=icons.attribute_icon(attribute), type_id=attribute,
        ))
    return cards


def _renderer() -> PageRenderer:
    renderer = PageRenderer(ROOT / "bdon" / "templates", None)
    renderer.font_face = ""  # the font is measured separately (R-03)
    return renderer


def _card_context(cards: list[models.Card], query: str = "") -> dict:
    resolved = search.cap_items(
        search.resolve(cards, query, page_size=constants.LIST_PAGE_SIZE, kind="card"),
        constants.LIST_ITEM_LIMIT,
    )
    profile = constants.REGIONS["tw"]
    columns = constants.list_columns("card", len(resolved.items))
    return {
        "region": profile,
        "script": "simplified",
        "script_label": constants.SCRIPT_LABELS["simplified"],
        "region_prefix": "",
        "command_label": constants.KIND_COMMANDS["card"],
        "accent": "#B86BD8",
        "page_width": constants.list_width("card", columns),
        "page_title": f"{profile.label} · 查卡 · 汐见萤Bot",
        "resolved": resolved,
        "kind": "card",
        "columns": columns,
    }


def _card_page(renderer: PageRenderer, cards: list[models.Card]) -> str:
    return _inject_icons(renderer.html("card_list.html", _card_context(cards)))


def test_icon_payloads_appear_once_per_page() -> None:
    """A4: the same icon must not be inlined once per row."""
    renderer = _renderer()
    html = _card_page(renderer, _cards(20))
    uris = re.findall(rf"{DATA_URI}[A-Za-z0-9+/=]+", html)
    assert uris, "expected the page to carry at least one icon"
    assert len(uris) == len(set(uris)), "an icon payload is inlined more than once"
    # No <img> may still point at a bundled icon URI.
    assert not re.search(rf'<img[^>]+src="{DATA_URI}', html)
    # The markup references icons by class only.
    assert "bdon-ic-" in html


def test_icon_rules_cover_exactly_the_classes_used() -> None:
    renderer = _renderer()
    html = _card_page(renderer, _cards(20, varied=True))
    used = set(re.findall(r"\bbdon-ic-[a-z0-9-]+\b", html))
    # Every used class must have a rule, and no unused rule may be injected.
    for cls in used:
        assert f".{cls}{{" in html, cls
    assert len(re.findall(r"background-image:url\(", html)) == len(used)


def test_twenty_card_page_stays_under_the_budget() -> None:
    """A3: 20 cards must fit in 150 KiB of HTML."""
    renderer = _renderer()
    html = _card_page(renderer, _cards(20))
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


def test_decorative_bundled_icon_hides_from_accessibility_tree() -> None:
    renderer = _renderer()
    bundled_uri = next(iter(icons.icon_snapshot().by_uri))
    template = renderer.env.from_string(
        "{% from '_macros.html' import icon_el %}"
        "{{ icon_el(uri, 'frame', '') }}"
        "{{ icon_el(uri, 'attr', 'label') }}"
    )
    out = template.render(uri=bundled_uri)
    assert 'aria-hidden="true"' in out
    assert out.count('role="img"') == 1
    assert 'aria-label="label"' in out


def test_jinja_rendering_does_not_block_the_event_loop() -> None:
    """A5: rendering a full page off-thread lets the event loop run."""
    renderer = _renderer()
    context = _card_context(_cards(constants.LIST_ITEM_LIMIT))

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


def test_overflow_note_renders_only_when_rows_were_dropped() -> None:
    renderer = _renderer()
    context = _card_context(_cards(20), "星光")
    html = renderer.html("card_list.html", context)
    assert "结果过多" not in html

    context = _card_context(_cards(200), "星光")
    html = renderer.html("card_list.html", context)
    assert 'class="overflow-note"' in html
    assert "结果过多：共匹配 <b>200</b> 条，仅展示前 <b>40</b> 条" in html


@pytest.mark.parametrize("count", [40, 100, 500, 2000])
def test_capped_list_page_stays_within_the_body_budget(count: int) -> None:
    """A1/A2: a broad query must stay under 2.0 MiB with the real font."""
    context = _card_context(_cards(count, varied=True), "星光")
    renderer = _renderer()
    html = _inject_icons(renderer.html("card_list.html", context))
    assert context["resolved"].total == count
    assert html.count('class="item-card"') == constants.LIST_ITEM_LIMIT
    assert len(re.findall(r"<img\s[^>]*\bsrc=", html)) == constants.LIST_ITEM_LIMIT
    uris = re.findall(rf"{DATA_URI}[A-Za-z0-9+/=]+", html)
    assert uris and len(uris) == len(set(uris))
    font = (ROOT / "res" / "noto-subset.b64.txt").read_text(encoding="ascii").strip()
    assert font
    html = render_mod._inject_font_face(html, font)
    options = render_mod.screenshot_options(
        context["page_width"], "jpeg", constants.LIST_JPEG_QUALITY, constants.LIST_SCALE, 120,
    )
    assert options["viewport_width"] == 1080
    body = json.dumps({"html": html, "options": options}).encode("utf-8")
    assert len(body) <= 2 * 1024 * 1024, f"{count} hits: {len(body)}-byte render request"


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


def test_pixel_bomb_limits_and_render_payload_budget() -> None:
    import io

    from PIL import Image
    from astrbot_plugin_bdon.bdon import imaging, profile
    from astrbot_plugin_bdon.bdon.render import RenderError

    class _Huge:
        size = (10_000, 10_000)

    with pytest.raises(ValueError, match="pixels"):
        imaging.check_image_pixels(_Huge())
    image = Image.new("1", (8000, 8000))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    raw = buffer.getvalue()
    assert imaging.image_header_within_pixel_limit(raw) is False
    assert profile._encode_card_uri(raw, "image/png") == ""

    # Pillow rejects >2x its own MAX_IMAGE_PIXELS with DecompressionBombError
    # before exposing .size; a header-only PNG must still be rejected.
    import struct
    import zlib

    def chunk(kind: bytes, payload: bytes) -> bytes:
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    signature = bytes([0x89]) + b"PNG" + bytes([0x0D, 0x0A, 0x1A, 0x0A])
    bomb = (
        signature
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 50_000, 50_000, 8, 2, 0, 0, 0))
        + chunk(b"IEND", b"")
    )
    assert imaging.image_header_within_pixel_limit(bomb) is False

    options = render_mod.screenshot_options(1080, "png", 90, "high", 120)
    # Profile pages embed the ~1.5 MiB font plus profile-card images, so a
    # realistic payload above the 2 MiB optimization target must still render.
    profile_sized = "x" * (2 * 1024 * 1024 + 200 * 1024)
    render_mod._assert_render_payload_within_budget(profile_sized, options)
    captured: list[str] = []

    async def capture(html, *_args, **_kwargs):
        captured.append(html)
        return "rendered-image"

    service = render_mod.AstrBotRenderService(capture)
    assert asyncio.run(service.render(profile_sized)) == "rendered-image"
    assert captured and len(captured[0]) == len(profile_sized)

    oversized = "x" * render_mod.MAX_RENDER_REQUEST_BYTES
    with pytest.raises(RenderError, match="32 MiB"):
        render_mod._assert_render_payload_within_budget(oversized, options)

    async def should_not_run(*_args, **_kwargs):
        raise AssertionError("oversized payload reached AstrBot html_render")

    service = render_mod.AstrBotRenderService(should_not_run)
    with pytest.raises(RenderError, match="32 MiB"):
        asyncio.run(service.render(oversized))
