"""Regression tests for the confirmed render.py defects R-07, R-10 and R-11."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_bdon.bdon.render import (  # noqa: E402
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
    page = '<html><head><title>\u0130</title><body>x</body></html>'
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
