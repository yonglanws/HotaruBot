"""Render cache and mid-term optimisations (X-07 M1/M2/M3/M4/M5)."""

from __future__ import annotations

import asyncio
import importlib
import sys
import time
from pathlib import Path

import pytest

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
        self.output.write_bytes(b"image-bytes" * 20)
        self.calls = 0

    async def render(self, html, width=1080, image_type="png", quality=90, scale=None):
        self.calls += 1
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


def _renderer(tmp_path: Path, version: str | None = None) -> tuple[PageRenderer, _FakeService]:
    service = _FakeService(tmp_path / "out.png")
    renderer = PageRenderer(TEMPLATE_DIR, service)
    renderer.font_face = ""  # keep the test fast; font lookup is covered below
    if version is not None:
        renderer.version_provider = lambda context: version
    return renderer, service


def test_static_page_hits_the_render_cache(tmp_path: Path) -> None:
    """A6: the second help render must not call the screenshot backend."""
    renderer, service = _renderer(tmp_path, version="v1")
    first = asyncio.run(renderer.render("help.html", _context()))
    second = asyncio.run(renderer.render("help.html", _context()))
    assert service.calls == 1
    assert Path(first) == Path(second)
    assert renderer.cache.hits == 1 and renderer.cache.misses == 1


def test_cache_key_changes_with_masterdata_version(tmp_path: Path) -> None:
    renderer, service = _renderer(tmp_path, version="v1")
    asyncio.run(renderer.render("help.html", _context()))
    renderer.version_provider = lambda context: "v2"
    asyncio.run(renderer.render("help.html", _context()))
    assert service.calls == 2


def test_cache_key_changes_with_font_or_icon_version(tmp_path: Path) -> None:
    renderer, _ = _renderer(tmp_path, version="v1")
    key_one = renderer._cache_key("help.html", _context(), 1080, "jpeg", 90, "normal")
    renderer._resource_version = "font:v2"
    renderer._resource_version_at = time.time() + 3600
    key_two = renderer._cache_key("help.html", _context(), 1080, "jpeg", 90, "normal")
    assert key_one != key_two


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
        path.write_bytes(b"x" * 1024)
        small.put(f"b{index}", path, 60, 1 << 20)
    assert len(small) <= 3


def test_both_backends_share_one_options_shape() -> None:
    direct = render_mod.screenshot_options(1080, "jpeg", 90, "high", 120)
    builtin = AstrBotRenderService(None)._options(1080, "jpeg", 90, "high")
    assert direct == builtin
    assert direct["animations"] == "disabled" and direct["caret"] == "hide"
    assert direct["viewport_height"] == render_mod.MIN_VIEWPORT_HEIGHT

    webp = render_mod.screenshot_options(1080, "webp", 90, "high", 120)
    assert webp["quality"] == 90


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
        async def render(self, html, width=1080, image_type="png", quality=90, scale="high"):
            calls.append(scale)
            return "fallback"

    service = AstrBotRenderService(failing, fallback=_Fallback(), scale="ultra")
    assert asyncio.run(service.render("<p>x</p>")) == "fallback"
    assert calls == ["ultra"]


def test_card_data_uri_is_cached_by_content(tmp_path: Path) -> None:
    profile_mod._CARD_URI_CACHE.clear()
    raw = b"not-a-real-image"
    first = profile_mod.card_data_uri(raw)
    second = profile_mod.card_data_uri(raw)
    assert first == second
    assert first.startswith("data:image/")
    assert len(profile_mod._CARD_URI_CACHE) == 1


def test_per_region_font_is_preferred(tmp_path: Path) -> None:
    res = tmp_path / "res"
    res.mkdir()
    (res / "noto-subset.b64.txt").write_text("DEFAULT", encoding="ascii")
    (res / "noto-subset.jp.b64.txt").write_text("JAPANESE", encoding="ascii")
    renderer = PageRenderer(tmp_path / "bdon" / "templates", None)
    assert renderer.font_face_for("jp") == "JAPANESE"
    assert renderer.font_face_for("tw") == "DEFAULT"
    assert renderer.font_face_for(None) == "DEFAULT"


@pytest.mark.skipif(
    not (ROOT / "tests" / ".data" / "masterdata" / "jp").is_dir(),
    reason="sample MasterData is not downloaded (tests/.data is gitignored)",
)
def test_build_font_region_option_restricts_characters() -> None:
    build_font = importlib.import_module("tests.build_font")
    jp = build_font.collect_characters(["jp"])
    tw = build_font.collect_characters(["tw"])
    assert len(jp) < len(tw)
    assert build_font._output_paths(Path("out"), ["jp"], 400)[0].name == "noto-subset.jp.woff2"
    assert build_font._output_paths(Path("out"), None, 400)[0].name == "noto-subset.static400.woff2"
    assert build_font._output_paths(Path("out"), None, None)[0].name == "noto-subset.woff2"
