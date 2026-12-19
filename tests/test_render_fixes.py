"""Regression tests for the confirmed render.py defects R-07, R-10 and R-11."""

from __future__ import annotations

import asyncio
import html as html_entities
import io
import logging
import sys
import threading
from pathlib import Path

import pytest
from aiohttp import web
from jinja2 import Environment, StrictUndefined
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_bdon.bdon.render import (  # noqa: E402
    AstrBotRenderService,
    PageRenderer,
    RenderError,
    RenderService,
    _inject_font_face,
)


def test_inject_font_face_keeps_head_when_lowercase_changes_length() -> None:
    # U+0130 lowercases to "i" + combining dot, so html.lower() is one code
    # point longer than html; an index taken from the lowered copy used to cut
    # "</head>" in half.
    html = "<head><title>\u0130x</title></head><body>ok</body>"
    assert len(html.lower()) != len(html)

    out = _inject_font_face(html, "AAAA")
    assert out.count("</head>") == 1
    assert "<title>\u0130x</title>" in out
    assert out.index("@font-face") < out.index("</head>")
    assert out.endswith("</head><body>ok</body>")

    # Case-insensitive tag matching and the <body> fallback keep working. The
    # bundled templates do close </head>; the fallback only covers fragments
    # that have no head at all.
    upper = _inject_font_face("<HEAD></HEAD><body>x</body>", "AAAA")
    assert upper.endswith("</HEAD><body>x</body>")
    page = "<html><head><title>\u0130</title><body>x</body></html>"
    injected = _inject_font_face(page, "AAAA")
    assert injected.count("<body") == 1
    assert "<title>\u0130</title><style>@font-face" in injected
    assert injected.endswith("<body>x</body></html>")
    fragment = _inject_font_face("<div>x</div>", "AAAA")
    assert fragment.startswith("<style>")
    assert fragment.endswith("<div>x</div>")


def test_save_keeps_webp_extension(tmp_path: Path) -> None:
    service = RenderService("http://127.0.0.1:9", tmp_path)
    webp = service._save(b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp")
    assert webp.suffix == ".webp"
    assert webp.read_bytes().startswith(b"RIFF")

    assert service._save(b"\xff\xd8\xff\xe0", "image/jpeg").suffix == ".jpg"
    assert service._save(b"\x89PNG\r\n\x1a\n", "image/png").suffix == ".png"


class _NotFoundResponse:
    status = 404
    headers: dict[str, str] = {}

    async def text(self) -> str:
        return ""

    async def read(self) -> bytes:
        return b""

    async def __aenter__(self) -> _NotFoundResponse:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _RecordingSession:
    closed = False

    def __init__(self) -> None:
        self.urls: list[str] = []

    def post(self, url: str, **kwargs: object) -> _NotFoundResponse:
        self.urls.append(url)
        return _NotFoundResponse()


def _post_urls(endpoint: str, output_dir: Path) -> list[str]:
    service = RenderService(endpoint, output_dir)
    session = _RecordingSession()
    service._session = session  # type: ignore[assignment]
    with pytest.raises(RenderError):
        asyncio.run(service._post({"html": "<p>x</p>", "options": {}}))
    return session.urls


def test_post_url_candidates_respect_text2img_suffix(tmp_path: Path) -> None:
    assert _post_urls("http://render.test:8999", tmp_path) == [
        "http://render.test:8999/text2img/generate",
        "http://render.test:8999/html",
    ]
    # An endpoint that already names the route must not grow a second prefix.
    assert _post_urls("http://render.test:8999/text2img", tmp_path) == [
        "http://render.test:8999/text2img/generate"
    ]


def _screenshot_png() -> bytes:
    with Image.new("RGB", (48, 32), (40, 90, 120)) as image, io.BytesIO() as output:
        image.save(output, "PNG")
        return output.getvalue()


@pytest.mark.parametrize(
    "response_kind", ["primary", "primary_no_webp", "direct", "direct_no_webp"]
)
def test_webp_output_uses_compatible_capture_and_transcodes_off_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, response_kind: str
) -> None:
    async def run() -> None:
        png = _screenshot_png()
        # The local AstrBot save_temp_img() names even PNG/WebP bytes .jpg.
        source = tmp_path / "astrbot-owned.jpg"
        source.write_bytes(png)
        owned = tmp_path / "plugin-renders"
        formats: list[dict] = []
        encodes: list[tuple[int, bool]] = []
        loop_thread = threading.get_ident()
        save = Image.Image.save
        no_webp = response_kind.endswith("_no_webp")

        def record_save(image, fp, format=None, **params):
            if format == "WEBP":
                encodes.append(
                    (params["quality"], threading.get_ident() != loop_thread)
                )
                if no_webp:
                    raise OSError("synthetic missing encoder")
            return save(image, fp, format, **params)

        monkeypatch.setattr(Image.Image, "save", record_save)

        if response_kind.startswith("primary"):

            async def primary(html, data, return_url, options):
                assert not return_url and data == {}
                formats.append(options)
                return str(source)

            # As in the plugin, WebP derivatives go to an owned (not AstrBot) directory.
            service = AstrBotRenderService(primary, output_dir=owned)
            rendered = await service.render(
                "<p>synthetic</p>", image_type="webp", quality=90
            )
        else:

            async def capture(request):
                arguments = await request.json()
                assert arguments["html"] == "<p>synthetic</p>"
                formats.append(arguments["options"])
                if formats[-1]["type"] not in {"png", "jpeg"}:
                    return web.Response(status=422)
                return web.Response(body=png, content_type="image/png")

            app = web.Application()
            app.router.add_post("/text2img/generate", capture)
            runner = web.AppRunner(app)
            await runner.setup()
            try:
                await web.TCPSite(runner, "127.0.0.1", 0).start()
                port = runner.addresses[0][1]
                service = RenderService(f"http://127.0.0.1:{port}", owned)
                try:
                    rendered = await service.render(
                        "<p>synthetic</p>", image_type="webp", quality=90
                    )
                finally:
                    await service.close()
            finally:
                await runner.cleanup()

        assert [options["type"] for options in formats] == ["png"]
        assert formats[0].get("quality") is None  # Playwright rejects PNG with quality
        assert encodes == [(90, True)]
        assert Path(rendered).parent == owned
        assert Path(rendered).suffix == (".png" if no_webp else ".webp")
        with Image.open(rendered) as result:
            assert result.format == ("PNG" if no_webp else "WEBP")
            assert result.size == (48, 32)
            result.load()
        assert source.read_bytes() == png
        if no_webp:
            assert Path(rendered).read_bytes() == png

    asyncio.run(run())


def test_empty_success_response_does_not_create_a_screenshot(
    tmp_path: Path, monkeypatch
) -> None:
    service = RenderService("http://127.0.0.1:9", tmp_path)

    async def post(_payload):
        return b"", "image/png"

    monkeypatch.setattr(service, "_post", post)
    with pytest.raises(RenderError):
        asyncio.run(service.render("<p>synthetic</p>"))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("backend", ["primary", "direct"])
def test_200_error_body_is_not_a_successful_render(tmp_path, monkeypatch, backend):
    directory = tmp_path / "plugin-output"
    invalid = b'{"detail":"synthetic error body"}'
    if backend == "primary":
        returned = tmp_path / "astrbot-owned.jpg"
        returned.write_bytes(invalid)

        async def primary(*args, **kwargs):
            return str(returned)

        service = AstrBotRenderService(primary, output_dir=directory)
    else:
        service = RenderService("http://127.0.0.1:9", directory)

        async def post(_payload):
            return invalid, "image/png"

        monkeypatch.setattr(service, "_post", post)
    templates = tmp_path / "templates"
    templates.mkdir()
    (templates / "fixture.html").write_text("<p>fixture</p>", encoding="utf-8")
    renderer = PageRenderer(templates, service)
    renderer.font_face = ""
    with pytest.raises(RenderError):
        asyncio.run(
            renderer.render(
                "fixture.html", {}, image_type="jpeg", scale="normal", cache_ttl=60
            )
        )
    assert len(renderer.cache) == 0
    assert not list(directory.glob("bdon-*"))
    assert 'bdon_render_requests_total{result="ok"} 0' in renderer.metrics_text()
    assert 'bdon_render_requests_total{result="error"} 1' in renderer.metrics_text()


def test_image_download_uses_actual_webp_format(tmp_path: Path, monkeypatch) -> None:
    service = RenderService("http://127.0.0.1:9", tmp_path)
    with Image.new("RGB", (16, 12)) as image, io.BytesIO() as output:
        image.save(output, "WEBP")
        webp = output.getvalue()

    async def download(_url):
        return webp

    monkeypatch.setattr(service, "_download", download)
    raw, content_type = asyncio.run(service._decode_json(b'{"url":"/screenshot"}'))
    assert content_type == "image/webp"
    output = service._save(raw, content_type)
    assert output.suffix == ".webp"
    with Image.open(output) as decoded:
        decoded.load()
        assert decoded.format == "WEBP"


def test_no_head_insertion_precedes_body_without_cutting_it() -> None:
    out = _inject_font_face(
        '<html lang="ja"><body class="plain">body text</body></html>', "AAAA"
    )
    assert out.startswith('<html lang="ja"><style>@font-face')
    assert out.endswith('</style><body class="plain">body text</body></html>')


def test_page_renderer_escapes_generated_html_for_the_remote_jinja_pass(
    tmp_path: Path,
) -> None:
    templates = tmp_path / "templates"
    templates.mkdir()
    (templates / "fixture.html").write_text(
        "<html><body><p>{{ title }}</p></body></html>", encoding="utf-8"
    )
    source = tmp_path / "out.png"
    source.write_bytes(_screenshot_png())
    title = "{{ missing }} {% if bad %} {# comment #} {{{7*7}}} <b> &"
    received: list[str] = []

    async def remote(tmpl, data, return_url, options):
        assert not return_url
        assert "{{" not in tmpl and "{%" not in tmpl and "{#" not in tmpl
        assert "&#123;&#123; missing" in tmpl
        # Parse and consume the escaped HTML, rather than stubbing the Jinja pass.
        received.append(
            Environment(undefined=StrictUndefined).from_string(tmpl).render(data)
        )
        return str(source)

    renderer = PageRenderer(templates, AstrBotRenderService(remote))
    renderer.font_face = "AAAA"
    assert asyncio.run(renderer.render("fixture.html", {"title": title})) == str(source)
    assert len(received) == 1
    assert received[0].startswith("<html><style>@font-face")
    assert "49" not in received[0]
    assert "{7*7}" in received[0] and "{{7*7}}" not in received[0]
    assert "<b>" not in received[0]
    assert f"<p>{title}</p>" in html_entities.unescape(received[0])


def test_missing_font_renders_and_warns_once_across_two_requests(
    tmp_path: Path, caplog
) -> None:
    templates = tmp_path / "bdon" / "templates"
    templates.mkdir(parents=True)
    (templates / "fixture.html").write_text("<p>synthetic</p>", encoding="utf-8")
    source = tmp_path / "out.png"
    source.write_bytes(_screenshot_png())
    received: list[str] = []

    async def remote(tmpl, data, return_url, options):
        received.append(tmpl)
        return str(source)

    async def run() -> None:
        renderer = PageRenderer(templates, AstrBotRenderService(remote))
        for _ in range(2):
            await renderer.render("fixture.html", {})

    with caplog.at_level(logging.WARNING, logger="astrbot"):
        asyncio.run(run())
    assert received == ["<p>synthetic</p>"] * 2
    assert (
        sum("embedded font payload not found" in line for line in caplog.messages) == 1
    )


def test_private_renders_use_separate_short_lived_directory(tmp_path: Path) -> None:
    png = _screenshot_png()
    service = RenderService("http://127.0.0.1:9", tmp_path / "renders")

    async def post(_payload):
        return png, "image/png"

    service._post = post  # type: ignore[method-assign]
    public_path = asyncio.run(service.render("<p>public</p>", image_type="jpeg"))
    private_path = asyncio.run(
        service.render("<p>private</p>", image_type="jpeg", private=True)
    )
    assert public_path.parent == tmp_path / "renders"
    assert private_path.parent == tmp_path / "renders" / "private"
    assert public_path.exists() and private_path.exists()

    async def primary(_html, _data, return_url, options):
        return str(public_path)

    wrapped = AstrBotRenderService(primary, output_dir=tmp_path / "wrapped")
    private_copy = asyncio.run(wrapped.render("<p>private</p>", private=True))
    assert Path(private_copy).parent == tmp_path / "wrapped" / "private"
    assert Path(private_copy).read_bytes() == png
