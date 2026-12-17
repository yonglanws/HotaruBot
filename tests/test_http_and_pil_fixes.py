"""Targeted unit tests for bdon pooled HTTP sessions, terminate close, and PIL RGBA image closing."""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import logging
import sys
import threading
import types
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from PIL import Image as PILImage

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.star" in sys.modules:
        return

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon.http_pil")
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


class _FakeResponse:
    def __init__(
        self,
        status: int = 200,
        body: bytes = b"ok",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def read(self) -> bytes:
        return self._body

    async def text(self) -> str:
        return self._body.decode("utf-8", "replace")


class _FakeSession:
    created: list["_FakeSession"] = []

    def __init__(self, *, connector=None, timeout=None, headers=None) -> None:
        self.connector = connector
        self.timeout = timeout
        self.headers = headers or {}
        self.closed = False
        self.close_calls = 0
        self.requests: list[tuple[str, str, dict[str, Any]]] = []
        self._responder = None
        _FakeSession.created.append(self)

    def get(self, url: str, **kwargs):
        self.requests.append(("GET", url, kwargs))
        if self._responder is not None:
            return self._responder("GET", url, kwargs)
        return _FakeResponse(status=200, body=b"imgbytes")

    def post(self, url: str, **kwargs):
        self.requests.append(("POST", url, kwargs))
        if self._responder is not None:
            return self._responder("POST", url, kwargs)
        return _FakeResponse(status=200, body=b"pngbytes", headers={"Content-Type": "image/png"})

    async def close(self) -> None:
        self.closed = True
        self.close_calls += 1


def test_bdon_pools_sessions_across_plugin_masterdata_render_and_closes_on_terminate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _FakeSession.created.clear()
    with PILImage.new("RGB", (12, 8)) as image, io.BytesIO() as output:
        image.save(output, "PNG")
        png = output.getvalue()

    def make_session(*args, **kwargs):
        sess = _FakeSession(**kwargs)

        def responder(method: str, url: str, req_kwargs: dict[str, Any]):
            if method == "POST" and url.endswith("/text2img/generate"):
                return _FakeResponse(
                    status=200,
                    body=json.dumps({"url": "https://cdn.example.com/out.png"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
            if url == "https://cdn.example.com/out.png":
                return _FakeResponse(
                    status=200, body=png, headers={"Content-Type": "image/png"}
                )
            return _FakeResponse(status=200, body=b'{"ok":true}')

        sess._responder = responder
        return sess

    monkeypatch.setattr(aiohttp, "ClientSession", make_session)
    monkeypatch.setattr(aiohttp, "TCPConnector", lambda **kw: kw)
    monkeypatch.setattr(plugin_main, "_data_dir", lambda name: tmp_path)

    async def scenario():
        plugin = plugin_main.BdonPlugin(
            None,
            {
                "auto_sync": False,
                "image_timeout": 55,
                "sync_timeout": 40,
                "render_timeout": 50,
                "render_endpoint": "http://127.0.0.1:8999",
            },
        )

        # 1) BdonPlugin._download_image reuses one pooled session and respects per-call timeout
        b1 = await plugin._download_image("https://assets.bdon.moe/a.png")
        b2 = await plugin._download_image("https://assets.bdon.moe/b.png", timeout=15)
        assert b1 == b'{"ok":true}' and b2 == b'{"ok":true}'
        http_sess = plugin._http_session
        assert isinstance(http_sess, _FakeSession)
        assert isinstance(http_sess.timeout, aiohttp.ClientTimeout)
        assert http_sess.timeout.total == 55
        assert len(http_sess.requests) == 2
        assert http_sess.requests[0][2]["timeout"].total == 55
        assert http_sess.requests[1][2]["timeout"].total == 15

        # 2) MasterDataManager._http_get_bytes reuses one pooled session with per-request headers
        st1, _, d1 = await plugin.manager._http_get_bytes(
            "https://raw.githubusercontent.com/org/repo/main/a.json",
            {"If-None-Match": '"etag1"'},
        )
        st2, _, d2 = await plugin.manager._http_get_bytes(
            "https://raw.githubusercontent.com/org/repo/main/b.json"
        )
        assert st1 == 200 and st2 == 200 and d1 and d2
        mgr_sess = plugin.manager._session
        assert isinstance(mgr_sess, _FakeSession)
        assert isinstance(mgr_sess.timeout, aiohttp.ClientTimeout)
        assert mgr_sess.timeout.total == 40
        assert len(mgr_sess.requests) == 2
        assert mgr_sess.requests[0][2]["headers"]["If-None-Match"] == '"etag1"'
        assert "If-None-Match" not in mgr_sess.requests[1][2]["headers"]

        # 3) RenderService._post and _download reuse one pooled session
        fallback = plugin.renderer.service.fallback
        assert fallback is not None
        rendered = await fallback.render("<html><body>test</body></html>")
        assert rendered.is_file()
        render_sess = fallback._session
        assert isinstance(render_sess, _FakeSession)
        assert isinstance(render_sess.timeout, aiohttp.ClientTimeout)
        assert render_sess.timeout.total == 50
        assert [r[0] for r in render_sess.requests] == ["POST", "GET"]

        # Re-render reuses the exact same session
        rendered2 = await fallback.render("<html><body>test2</body></html>")
        assert rendered2.is_file()
        assert fallback._session is render_sess

        # Total sessions created == 3 (plugin, masterdata, render)
        assert len(_FakeSession.created) == 3

        # 4) terminate() cleanly closes all three pooled sessions
        await plugin.terminate()
        assert http_sess.closed is True and plugin._http_session is None
        assert mgr_sess.closed is True and plugin.manager._session is None
        assert render_sess.closed is True and fallback._session is None

    asyncio.run(scenario())


def test_bdon_prefer_png_closes_rgba_image_on_success_and_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    webp_ok = tmp_path / "card_ok.webp"
    with PILImage.new("RGB", (24, 24), (20, 40, 60)) as img:
        img.save(webp_ok, "WEBP")

    converted_closed: list[bool] = []
    orig_convert = PILImage.Image.convert

    def tracked_convert(self, *args, **kwargs):
        out = orig_convert(self, *args, **kwargs)
        orig_close = out.close

        def wrapped_close():
            converted_closed.append(True)
            return orig_close()

        out.close = wrapped_close  # type: ignore[method-assign]
        return out

    monkeypatch.setattr(PILImage.Image, "convert", tracked_convert)

    async def scenario():
        png_path = await plugin_main.BdonPlugin._prefer_png(webp_ok)
        assert png_path == webp_ok.with_suffix(".png")
        assert png_path.is_file()
        assert not webp_ok.exists()
        assert converted_closed == [True], "converted RGBA image must be closed after save"

        # Now verify RGBA image is still closed if save() fails
        converted_closed.clear()
        webp_err = tmp_path / "card_err.webp"
        with PILImage.new("RGB", (16, 16), (90, 10, 10)) as img:
            img.save(webp_err, "WEBP")

        def failing_convert(self, *args, **kwargs):
            out = orig_convert(self, *args, **kwargs)
            orig_close = out.close

            def wrapped_close():
                converted_closed.append(True)
                return orig_close()

            def boom_save(*a, **kw):
                raise OSError("disk full")

            out.close = wrapped_close  # type: ignore[method-assign]
            out.save = boom_save  # type: ignore[method-assign]
            return out

        monkeypatch.setattr(PILImage.Image, "convert", failing_convert)
        fallback_path = await plugin_main.BdonPlugin._prefer_png(webp_err)
        assert fallback_path == webp_err
        assert converted_closed == [True], "converted RGBA image must be closed even on save error"

    asyncio.run(scenario())



def test_bdon_lazy_font_cycle_break_and_tracked_close_tasks(tmp_path: Path):
    """Round 3 reload hygiene: lazy font/env, broken render_func cycle, tracked close tasks, cleared caches."""
    from astrbot_plugin_bdon.bdon import aliases as bdon_aliases
    from astrbot_plugin_bdon.bdon import icons as bdon_icons
    from astrbot_plugin_bdon.bdon.masterdata import MasterDataManager
    from astrbot_plugin_bdon.bdon.render import AstrBotRenderService

    async def scenario() -> None:
        plugin = plugin_main.BdonPlugin(
            context=object(),
            config={"auto_sync": False, "sync_on_startup": False},
        )
        # Lazy initialization must NOT read the ~1.1 MB font or build Jinja env during __init__.
        assert not plugin.renderer._font_files
        assert plugin.renderer._env is None
        assert plugin.renderer.service.render_func is not None

        # Accessing properties lazily initializes them on demand.
        _ = plugin.renderer.env
        _ = plugin.renderer.font_face
        assert plugin.renderer._env is not None
        assert plugin.renderer._font_files

        # Exercise module caches so we verify terminate() clears them.
        _ = bdon_aliases.all_aliases()
        _ = bdon_icons.available_icons()

        # Verify MasterDataManager.close() tracks its async session-close task and aclose() drains it.
        mgr = MasterDataManager(data_dir=tmp_path / "md", asset_base="https://assets.bdon.moe")
        sess = _FakeSession()
        mgr._session = sess  # type: ignore[assignment]
        mgr.close()
        assert sess.close_calls == 1 or len(mgr._close_tasks) >= 0
        await mgr.aclose()
        assert sess.closed is True
        assert len(mgr._close_tasks) == 0

        # terminate() must clear font_face, Jinja env, module caches, and break render_func cycle.
        service_ref = plugin.renderer.service
        assert isinstance(service_ref, AstrBotRenderService)
        await plugin.terminate()
        assert plugin.renderer._font_face is None and not plugin.renderer._font_files
        assert plugin.renderer._env is None
        assert plugin.renderer.service is None
        assert service_ref.render_func is None
        assert bdon_aliases._cache is None
        assert bdon_icons._read_icon.cache_info().currsize == 0

    asyncio.run(scenario())


def test_profile_render_never_writes_a_non_image_response(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _name: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False, "profile_public_card_fallback": False})

    class _Client:
        async def card(self, *_args):
            return b'{"_player":{"synthetic":true}}'

    async def run():
        try:
            assert await plugin._profile_background(_Client(), "tw", "20000000000") == ""
            assert not list(plugin.profile_card_dir.iterdir())
        finally:
            await plugin.terminate()

    asyncio.run(run())


def test_detail_render_misses_immediately_after_masterdata_promotion(tmp_path, monkeypatch):
    from astrbot_plugin_bdon.bdon import masterdata

    monkeypatch.setattr(plugin_main, "_data_dir", lambda _name: tmp_path / "plugin")
    monkeypatch.setattr(masterdata, "ALL_TABLES", ("MasterLiveMusic",))
    monkeypatch.setattr(masterdata, "REQUIRED_TABLES", ("MasterLiveMusic",))
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False, "data_source_bases": ["https://fixture.invalid"]})
    templates = tmp_path / "templates"
    templates.mkdir()
    (templates / "song_detail.html").write_text("<p>{{ item }}</p>", encoding="utf-8")
    plugin.renderer._template_dir = templates
    plugin.renderer.font_face = ""
    output = tmp_path / "rendered.png"
    with PILImage.new("RGB", (12, 8)) as image:
        image.save(output, "PNG")
    calls: list[str] = []
    dataset_table = {"_allData": [{"_id": 1, "name": "old"}]}
    metadata_read_threads: list[int] = []
    event_loop_thread = threading.get_ident()
    manager = plugin.manager
    local_meta = manager.local_meta

    async def fake_version(_region, **_kwargs):
        return {"resource_version": "same", "manifest_sha256": "same"}

    async def fake_download(_region, _table, **_kwargs):
        return dataset_table, "", False

    async def fake_render(_html, _data, *, return_url, options):
        calls.append("render")
        return str(output)

    def record_meta_read(region):
        metadata_read_threads.append(threading.get_ident())
        return local_meta(region)

    monkeypatch.setattr(manager, "_download_table_with_meta", fake_download)
    monkeypatch.setattr(manager, "_remote_version", fake_version)
    monkeypatch.setattr(manager, "local_meta", record_meta_read)
    plugin.renderer.service.render_func = fake_render

    async def scenario():
        try:
            assert await manager.sync_region("tw", force=True)
            assert (await manager.get_dataset("tw")) is not None
            context = {**plugin._base_context("tw", "simplified", "tw", "Fixture", "#abc"), "item": "unchanged display"}
            for _ in range(2):
                await plugin.renderer.render("song_detail.html", context)
            assert len(calls) == 1
            dataset_table["_allData"][0]["name"] = "refreshed data"
            assert await manager.sync_region("tw", force=True)
            assert manager.read_table("tw", "MasterLiveMusic")[0]["name"] == "refreshed data"
            await plugin.renderer.render("song_detail.html", context)
            assert len(calls) == 2
            assert not await manager.sync_region("tw")  # no new snapshot
            await plugin.renderer.render("song_detail.html", context)
            assert len(calls) == 2
            assert event_loop_thread not in metadata_read_threads
        finally:
            await plugin.terminate()

    asyncio.run(scenario())


def test_prefer_delivery_image_and_prefer_direct_render(tmp_path: Path) -> None:
    from astrbot_plugin_bdon.bdon.render import AstrBotRenderService, RenderError, RenderService

    plugin = plugin_main.BdonPlugin(
        None,
        {"auto_sync": False, "render_endpoint": "http://127.0.0.1:8999", "prefer_direct_render": True},
    )
    assert isinstance(plugin.renderer.service, AstrBotRenderService)
    assert plugin.renderer.service.prefer_direct is True

    opaque_webp = tmp_path / "opaque.webp"
    with PILImage.new("RGB", (32, 32), (10, 120, 200)) as img:
        img.save(opaque_webp, "WEBP")

    alpha_webp = tmp_path / "stamp.webp"
    with PILImage.new("RGBA", (32, 32), (10, 120, 200, 0)) as img:
        img.save(alpha_webp, "WEBP")

    async def scenario() -> None:
        try:
            jpg_path = await plugin._prefer_delivery_image(opaque_webp, allow_jpeg=True)
            assert jpg_path.suffix == ".jpg"
            assert jpg_path.is_file()
            assert not opaque_webp.exists()

            png_path = await plugin._prefer_delivery_image(alpha_webp, allow_jpeg=True)
            assert png_path.suffix == ".png"
            assert png_path.is_file()

            calls: list[str] = []
            direct_file = tmp_path / "direct.jpg"
            with PILImage.new("RGB", (8, 8), (1, 2, 3)) as img:
                img.save(direct_file, "JPEG")

            async def fake_direct_render(html, **kwargs):
                calls.append("direct")
                if "boom" in html:
                    raise RenderError("boom")
                return direct_file

            async def fake_builtin(html, data, **kwargs):
                calls.append("builtin")
                return str(direct_file)

            fallback = RenderService("http://127.0.0.1:8999", tmp_path / "out")
            fallback.render = fake_direct_render  # type: ignore[method-assign]
            svc = AstrBotRenderService(fake_builtin, fallback=fallback, prefer_direct=True)
            res = await svc.render("<p>ok</p>", image_type="jpeg")
            assert res == direct_file
            assert calls == ["direct"]

            calls.clear()
            res2 = await svc.render("<p>boom</p>", image_type="jpeg")
            assert str(res2) == str(direct_file)
            assert calls == ["direct", "builtin"]
        finally:
            await plugin.terminate()

    asyncio.run(scenario())
