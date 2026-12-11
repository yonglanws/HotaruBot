"""Render cache and mid-term optimisations (X-07 M1/M2/M3/M4/M5)."""

from __future__ import annotations

import asyncio
import base64
import importlib
import importlib.util
import io
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")
profile_mod = importlib.import_module("astrbot_plugin_bdon.bdon.profile")
render_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")

PageRenderer = render_mod.PageRenderer
RenderCache = render_mod.RenderCache
AstrBotRenderService = render_mod.AstrBotRenderService

TEMPLATE_DIR = ROOT / "bdon" / "templates"


class _FakeService:
    def __init__(self, output: Path):
        self.output = output
        with Image.new("RGB", (12, 8), "blue") as image:
            image.save(self.output, "PNG")
        self.calls = 0
        self.html: list[str] = []

    async def render(self, html, width=1080, image_type="png", quality=90, scale=None):
        self.calls += 1
        self.html.append(html)
        return str(self.output)


def _context() -> dict:
    return {
        "region": constants.REGIONS["tw"],
        "script": "simplified",
        "script_label": "简体",
        "region_prefix": "",
        "command_label": "帮助",
        "accent": "#4C9DF0",
        "page_width": constants.LIST_WIDTH,
        "page_title": "帮助",
    }


def _renderer(
    tmp_path: Path, version: str | None = None
) -> tuple[PageRenderer, _FakeService]:
    service = _FakeService(tmp_path / "out.png")
    renderer = PageRenderer(TEMPLATE_DIR, service)
    renderer.font_face = ""  # keep the test fast; font lookup is covered below
    if version is not None:
        renderer.version_provider = lambda context: version
    return renderer, service


@pytest.mark.parametrize("template_name", ["help.html", "catalog.html"])
def test_static_page_hits_the_render_cache(tmp_path: Path, template_name: str) -> None:
    """A6: a second help or catalog request makes zero screenshot calls."""
    models = importlib.import_module("astrbot_plugin_bdon.bdon.models")
    renderer, service = _renderer(tmp_path, version="v1")
    renderer.font_face = None  # Exercise the shipped font lookup and cache key.
    context = _context()
    if template_name == "catalog.html":
        dataset = models.DatasetBuilder(
            constants.REGIONS["tw"], "https://assets.invalid", "simplified"
        ).build({})
        context["stats"] = models.catalog_stats(dataset)

    async def run():
        first = await renderer.render(template_name, context)
        assert service.calls == 1
        start = time.perf_counter()
        second = await renderer.render(template_name, context)
        assert time.perf_counter() - start < 0.100
        assert service.calls == 1
        assert Path(first) == Path(second)
        assert renderer.cache.hits == 1 and renderer.cache.misses == 1

    asyncio.run(run())


def test_cache_key_changes_with_masterdata_version(tmp_path: Path) -> None:
    renderer, service = _renderer(tmp_path, version="v1")
    asyncio.run(renderer.render("help.html", _context()))
    renderer.version_provider = lambda context: "v2"
    asyncio.run(renderer.render("help.html", _context()))
    assert service.calls == 2


@dataclass
class _View:
    values: dict
    when: datetime
    tags: set[str]


def test_equivalent_nested_contexts_share_cache_without_stringifying_views(
    tmp_path, monkeypatch
):
    loop_thread = threading.get_ident()
    threads: list[int] = []
    original = render_mod._canonical_context

    def tracing_canonical(context):
        threads.append(threading.get_ident())
        return original(context)

    monkeypatch.setattr(render_mod, "_canonical_context", tracing_canonical)
    renderer, service = _renderer(tmp_path)
    date = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
    context = _context()
    context["view"] = _View(
        {"nested": {1: "number", "1": "text", "two": "next"}}, date, {"a", "b"}
    )
    equal = dict(reversed(list(context.items())))
    equal["view"] = _View(
        {"nested": {"two": "next", "1": "text", 1: "number"}}, date, {"b", "a"}
    )

    async def run():
        await renderer.render("help.html", context)
        await renderer.render("help.html", equal)
        assert service.calls == 1
        equal["view"].values["nested"][1] = "different"
        await renderer.render("help.html", equal)
        assert service.calls == 2

    asyncio.run(run())
    assert threads and loop_thread not in threads


def test_unsupported_context_renders_uncached_without_using_repr(tmp_path):
    class Opaque:
        def __repr__(self):
            raise AssertionError("must not read a repr for cache keys")

    renderer, service = _renderer(tmp_path)
    context = {**_context(), "opaque": Opaque()}

    async def run():
        await renderer.render("help.html", context)
        await renderer.render("help.html", context)

    asyncio.run(run())
    assert service.calls == 2
    assert len(renderer.cache) == 0


def test_per_template_ttls(tmp_path: Path) -> None:
    assert render_mod.RENDER_CACHE_TTL["help.html"] >= 600
    assert render_mod.RENDER_CACHE_TTL["ranking.html"] <= 60
    assert render_mod.RENDER_CACHE_TTL["deck_result.html"] == 0
    renderer, service = _renderer(tmp_path, version="v1")
    asyncio.run(renderer.render("help.html", _context(), cache_ttl=0))
    asyncio.run(renderer.render("help.html", _context(), cache_ttl=0))
    assert service.calls == 2


def test_cache_drops_entries_when_the_file_disappears(tmp_path: Path) -> None:
    renderer, service = _renderer(tmp_path, version="v1")
    asyncio.run(renderer.render("help.html", _context()))
    service.output.unlink()
    asyncio.run(renderer.render("help.html", _context()))
    assert service.calls == 2


def test_render_cache_evicts_by_entry_and_byte_budget(tmp_path: Path) -> None:
    cache = RenderCache(max_entries=8, max_bytes=1 << 20)
    files = []
    for index in range(10):
        path = tmp_path / f"{index}.png"
        path.write_bytes(b"x" * 1024)
        files.append(path)
        cache.put(f"k{index}", path, 60, 1024)
    assert len(cache) == 8
    assert cache.get("k0") is None
    assert cache.get("k9") is not None

    small = RenderCache(max_entries=8, max_bytes=3 << 20)
    for index in range(6):
        path = tmp_path / f"big{index}.png"
        path.write_bytes(b"x" * (1 << 20))
        small.put(f"b{index}", path, 60, 1 << 20)
    assert len(small) == 3


def test_single_oversize_cache_entry_does_not_displace_a_valid_hit(tmp_path):
    cache = RenderCache(max_entries=2, max_bytes=1 << 20)
    small, large = tmp_path / "small.png", tmp_path / "large.png"
    small.write_bytes(b"small")
    large.write_bytes(b"x" * (2 << 20))
    cache.put("small", small, 60, 5)
    cache.put("large", large, 60, 2 << 20)
    assert cache.get("large") is None
    assert cache.get("small") == small


@pytest.mark.parametrize("bad_output", ["empty", "corrupt", "directory", "missing"])
def test_invalid_backend_outputs_are_never_cached(tmp_path, bad_output):
    renderer, service = _renderer(tmp_path)
    if bad_output == "empty":
        service.output.write_bytes(b"")
    elif bad_output == "corrupt":
        service.output.write_bytes(b"\x89PNG\r\n\x1a\nnot really a PNG")
    else:
        service.output.unlink()
        if bad_output == "directory":
            service.output.mkdir()
    for _ in range(2):
        asyncio.run(renderer.render("help.html", _context()))
    assert service.calls == 2
    assert len(renderer.cache) == 0


def test_truncated_previously_cached_output_is_a_miss(tmp_path):
    renderer, service = _renderer(tmp_path)
    asyncio.run(renderer.render("help.html", _context()))
    service.output.write_bytes(b"")
    asyncio.run(renderer.render("help.html", _context()))
    assert service.calls == 2
    assert len(renderer.cache) == 0


def test_both_backends_share_one_options_shape() -> None:
    direct = render_mod.screenshot_options(1080, "jpeg", 90, "high", 120)
    builtin = AstrBotRenderService(None)._options(1080, "jpeg", 90, "high")
    assert direct == builtin
    assert direct["animations"] == "disabled" and direct["caret"] == "hide"
    assert direct["viewport_height"] == render_mod.MIN_VIEWPORT_HEIGHT

    webp = render_mod.screenshot_options(1080, "webp", 90, "high", 120)
    assert webp == AstrBotRenderService(None)._options(1080, "webp", 90, "high")
    assert webp["type"] == "png" and webp["quality"] is None


def test_detail_and_deck_pages_use_webp() -> None:
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert 'image_type="webp"' in source
    # The detail page call and the deck result call are the two M4 targets.
    detail = source.index('f"{kind}_detail.html"')
    assert 'image_type="webp"' in source[detail : detail + 400]
    deck = source.index('"deck_result.html"')
    assert 'image_type="webp"' in source[deck : deck + 300]


def test_fallback_keeps_the_requested_scale() -> None:
    calls: list[str] = []

    async def failing(html, data, return_url=False, options=None):
        raise RuntimeError("boom")

    class _Fallback:
        async def render(
            self, html, width=1080, image_type="png", quality=90, scale="high"
        ):
            calls.append(scale)
            return "fallback"

    service = AstrBotRenderService(failing, fallback=_Fallback(), scale="ultra")
    assert asyncio.run(service.render("<p>x</p>")) == "fallback"
    assert calls == ["ultra"]


@pytest.fixture
def pil_card_call_counts(monkeypatch):
    profile_mod._CARD_URI_CACHE.clear()
    calls = {"open": 0, "jpeg": 0}
    open_image, save_image = Image.open, Image.Image.save

    def track_open(*args, **kwargs):
        calls["open"] += 1
        return open_image(*args, **kwargs)

    def track_save(self, out, format=None, **kwargs):
        if format == "JPEG":
            calls["jpeg"] += 1
        return save_image(self, out, format, **kwargs)

    monkeypatch.setattr(Image, "open", track_open)
    monkeypatch.setattr(Image.Image, "save", track_save)
    yield calls
    profile_mod._CARD_URI_CACHE.clear()


def test_card_data_uri_skips_real_pil_decode_and_encode_on_a_content_hit(
    pil_card_call_counts,
):
    raw = _png_bytes("blue")
    first = profile_mod.card_data_uri(raw)
    second = profile_mod.card_data_uri(bytes(bytearray(raw)))
    assert first == second and first.startswith("data:image/jpeg;base64,")
    assert pil_card_call_counts == {"open": 1, "jpeg": 1}
    with Image.open(io.BytesIO(base64.b64decode(first.split(",", 1)[1]))) as decoded:
        decoded.load()
        assert decoded.size == profile_mod.PROFILE_CARD_SIZE


def test_card_data_uri_cache_expires_even_if_read_before_ttl(
    monkeypatch, pil_card_call_counts
):
    monkeypatch.setattr(profile_mod, "_CARD_URI_CACHE_TTL", 10, raising=False)
    clock = [0]
    monkeypatch.setattr(profile_mod.time, "monotonic", lambda: clock[0])
    raw = _png_bytes("blue")
    profile_mod.card_data_uri(raw)
    clock[0] = 9
    profile_mod.card_data_uri(raw)
    assert pil_card_call_counts == {"open": 1, "jpeg": 1}
    clock[0] = 10
    profile_mod.card_data_uri(raw)
    assert pil_card_call_counts == {"open": 2, "jpeg": 2}


def test_card_data_uri_cache_does_not_keep_over_budget_outputs(
    monkeypatch, pil_card_call_counts
):
    monkeypatch.setattr(profile_mod, "_CARD_URI_CACHE_MAX_BYTES", 16, raising=False)
    raw = _png_bytes("blue")
    assert len(profile_mod.card_data_uri(raw)) > 16
    assert profile_mod.card_data_uri(raw)
    assert pil_card_call_counts == {"open": 2, "jpeg": 2}
    assert not profile_mod._CARD_URI_CACHE


def test_card_data_uri_rejects_non_image_instead_of_retaining_or_embedding_it(
    pil_card_call_counts,
):
    assert profile_mod.card_data_uri(b'{"_player":{"synthetic":true}}') == ""
    assert not profile_mod._CARD_URI_CACHE
    assert pil_card_call_counts == {"open": 0, "jpeg": 0}


def _png_bytes(color: str) -> bytes:
    with Image.new("RGB", (16, 8), color) as image, io.BytesIO() as output:
        image.save(output, "PNG")
        return output.getvalue()


def test_icon_updates_are_used_by_already_loaded_views_without_duplication(
    tmp_path, monkeypatch
):
    icons = importlib.import_module("astrbot_plugin_bdon.bdon.icons")
    directory = tmp_path / "icons"
    directory.mkdir()
    monkeypatch.setattr(icons, "ICON_DIR", directory)
    png_path = directory / "CardType-Red.png"
    old_bytes = _png_bytes("red")
    png_path.write_bytes(old_bytes)
    # MasterData views can retain the URI returned during an earlier dataset build.
    old_icon = icons.attribute_icon(1)
    templates = tmp_path / "templates"
    templates.mkdir()
    (templates / "fixture.html").write_text(
        '{% for item in items %}<i class="{{ item | icon_class }}"></i>{% endfor %}',
        encoding="utf-8",
    )
    service = _FakeService(tmp_path / "out.png")
    renderer = PageRenderer(templates, service)
    renderer.font_face = ""

    async def run():
        context = {"items": [old_icon] * 8}
        await renderer.render("fixture.html", context, cache_ttl=60)
        await renderer.render("fixture.html", context, cache_ttl=60)
        assert service.calls == 1
        assert service.html[-1].count(base64.b64encode(old_bytes).decode("ascii")) == 1

        new_bytes = _png_bytes("green")
        png_path.write_bytes(new_bytes)  # PNG-fallback assets must also change the key
        await renderer.render("fixture.html", context, cache_ttl=60)
        assert service.calls == 2
        assert service.html[-1].count(base64.b64encode(new_bytes).decode("ascii")) == 1
        assert old_icon not in service.html[-1]

        with Image.new("RGB", (16, 8), "blue") as icon, io.BytesIO() as output:
            icon.save(output, "WEBP")
            preferred = output.getvalue()
        (directory / "CardType-Red.webp").write_bytes(preferred)
        await renderer.render("fixture.html", context, cache_ttl=60)
        assert service.calls == 3
        assert service.html[-1].count(base64.b64encode(preferred).decode("ascii")) == 1
        await renderer.render("fixture.html", context, cache_ttl=60)
        assert service.calls == 3

    asyncio.run(run())


def test_per_region_font_follows_actual_payload_and_reuses_default(
    tmp_path: Path, monkeypatch
) -> None:
    res = tmp_path / "res"
    res.mkdir()
    default = res / "noto-subset.b64.txt"
    regional = res / "noto-subset.jp.b64.txt"
    default.write_text("REVGQVVMVA==", encoding="ascii")
    regional.write_text("SkFQQU5FU0U=", encoding="ascii")
    templates = tmp_path / "bdon" / "templates"
    templates.mkdir(parents=True)
    (templates / "fixture.html").write_text("<p>fixture</p>", encoding="utf-8")
    service = _FakeService(tmp_path / "out.png")
    renderer = PageRenderer(templates, service)
    reads: list[tuple[Path, int]] = []
    original = Path.read_text
    loop_thread = threading.get_ident()

    def tracked_read(path, *args, **kwargs):
        if path in {default, regional}:
            reads.append((path, threading.get_ident()))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", tracked_read)
    first_default = renderer.font_face  # default access must not suppress JP lookup
    assert first_default == "REVGQVVMVA=="
    assert renderer.font_face_for("tw") is first_default
    assert renderer.font_face_for("kr") is first_default

    async def run():
        context = {"region": constants.REGIONS["jp"]}
        await renderer.render("fixture.html", context, cache_ttl=60)
        assert "base64,SkFQQU5FU0U=" in service.html[0]
        regional.write_text("UkVQTEFDRU1FTlQ=", encoding="ascii")
        await renderer.render("fixture.html", context, cache_ttl=60)
        assert service.calls == 2
        assert "base64,UkVQTEFDRU1FTlQ=" in service.html[-1]
        regional.unlink()
        await renderer.render("fixture.html", context, cache_ttl=60)
        assert service.calls == 3
        assert "base64,REVGQVVMVA==" in service.html[-1]

    asyncio.run(run())
    assert [path for path, _ in reads].count(default) == 1
    assert [path for path, _ in reads].count(regional) == 2
    assert all(
        thread_id != loop_thread for path, thread_id in reads if path == regional
    )


@pytest.fixture
def font_build_fixture(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "bdon_test_build_font", ROOT / "tests" / "build_font.py"
    )
    build_font = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_font)
    # Kept as synthetic fixtures in this test, never sourced from tests/.data
    # or from a machine-specific system font.
    fixture = tmp_path / "masterdata"
    for folder, name in [("jp", "\u9ffd"), ("hk-tw-mo", "\u9ffe")]:
        table = fixture / folder / "MasterLiveMusic.json"
        table.parent.mkdir(parents=True)
        table.write_text(
            '{"_allData":[{"display":{"title":"' + name + '"}}]}', encoding="utf-8"
        )
    monkeypatch.setattr(build_font, "MASTERDATA_DIRS", [fixture])
    return build_font


def test_font_filter_selects_regional_masterdata_from_the_synthetic_fixture(
    font_build_fixture,
):
    jp = font_build_fixture.collect_characters(["jp"])
    tw = font_build_fixture.collect_characters(["tw"])
    assert "\u9ffd" in jp and "\u9ffe" not in jp
    assert "\u9ffe" in tw and "\u9ffd" not in tw
    assert {"\u9ffd", "\u9ffe"} <= font_build_fixture.collect_characters()


def test_regional_font_build_covers_only_selected_rows_and_declares_static_weight(
    tmp_path, font_build_fixture
):
    pytest.importorskip("brotli")
    pytest.importorskip("fontTools")
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTFont

    build_font = font_build_fixture
    glyphs = {
        ord(char): name
        for char, name in [("A", "ascii"), ("\u9ffd", "jp"), ("\u9ffe", "tw")]
    }
    order = [".notdef", *glyphs.values()]
    source = tmp_path / "source.ttf"
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap(glyphs)
    builder.setupGlyf({name: TTGlyphPen(None).glyph() for name in order})
    builder.setupHorizontalMetrics({name: (1000, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Fixture", "styleName": "Regular"})
    builder.setupOS2(
        sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200
    )
    builder.setupPost()
    builder.setupFvar([("wght", 100, 400, 900, "Weight")], [])
    builder.save(source)

    res = tmp_path / "res"
    _, _, default = build_font.build(source, res)
    _, _, jp = build_font.build(source, res, regions=["jp"], static_weight=650)
    _, _, tw = build_font.build(source, res, regions=["tw"])
    with TTFont(default) as font:
        assert set(glyphs) <= font.getBestCmap().keys()
    with TTFont(jp) as font:
        assert set(font.getBestCmap()) == {ord("A"), 0x9FFD}
        assert "fvar" not in font and font["OS/2"].usWeightClass == 650
    with TTFont(tw) as font:
        assert set(font.getBestCmap()) == {ord("A"), 0x9FFE}
        assert "fvar" in font
    assert jp.name == "noto-subset.jp.woff2" and tw.name == "noto-subset.tw.woff2"

    templates = tmp_path / "bdon" / "templates"
    templates.mkdir(parents=True)
    (templates / "fixture.html").write_text("<p>fixture</p>", encoding="utf-8")
    service = _FakeService(tmp_path / "out.png")
    renderer = PageRenderer(templates, service)

    async def run():
        await renderer.render("fixture.html", {"region": constants.REGIONS["jp"]})
        await renderer.render("fixture.html", {"region": constants.REGIONS["tw"]})

    asyncio.run(run())
    assert "font-weight:650;" in service.html[0]
    assert "font-weight:100 900;" in service.html[1]
