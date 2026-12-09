"""X-08 Prometheus scrapes use the actual plugin lifecycle and local sockets."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
from pathlib import Path

import aiohttp
import pytest
from PIL import Image

from test_http_and_pil_fixes import plugin_main

ROOT = Path(__file__).resolve().parents[1]


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_plugin_scrape_uses_live_renderer_counters_and_closes_on_unload(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _name: tmp_path)
    port = _free_loopback_port()
    plugin = plugin_main.BdonPlugin(
        None,
        {
            "auto_sync": False,
            "render_metrics_enabled": True,
            "render_metrics_port": port,
        },
    )
    renderer = plugin.renderer
    renderer.font_face = ""
    png = tmp_path / "synthetic-output.png"
    with Image.new("RGB", (16, 12)) as image:
        image.save(png, "PNG")

    class _Backend:
        calls = 0

        async def render(self, _html, **_kwargs):
            self.calls += 1
            if self.calls == 2:
                raise plugin_main.RenderError("synthetic user-private text")
            return png

    backend = _Backend()
    renderer.service = backend
    url = f"http://127.0.0.1:{port}/metrics"

    async def run():
        async with aiohttp.ClientSession() as session:
            await plugin.initialize()
            try:
                async with session.get(url) as response:
                    assert response.status == 200
                    assert (
                        'bdon_render_requests_total{result="ok"} 0'
                        in await response.text()
                    )
                context = plugin._base_context("tw", "simplified", "tw", "Help", "#abc")
                context["private"] = "synthetic per-user account 12345"
                await renderer.render("help.html", context)
                await renderer.render("help.html", context)  # one hit
                with pytest.raises(plugin_main.RenderError, match="synthetic"):
                    await renderer.render(
                        "help.html", {**context, "page_title": "changed"}
                    )
                await renderer.render(
                    "help.html", context, cache_ttl=0
                )  # neither hit nor miss
                assert backend.calls == 3

                async with session.get(url) as response:
                    assert response.status == 200
                    assert response.headers["Content-Type"].startswith(
                        "text/plain; version=0.0.4"
                    )
                    text = await response.text()
                metrics = {
                    line.rsplit(" ", 1)[0]: float(line.rsplit(" ", 1)[1])
                    for line in text.splitlines()
                    if not line.startswith("#")
                }
                assert metrics.keys() == {
                    'bdon_render_requests_total{result="ok"}',
                    'bdon_render_requests_total{result="error"}',
                    'bdon_render_cache_requests_total{result="hit"}',
                    'bdon_render_cache_requests_total{result="miss"}',
                    "bdon_render_duration_seconds_sum",
                    "bdon_render_duration_seconds_count",
                }
                assert metrics['bdon_render_requests_total{result="ok"}'] == 3
                assert metrics['bdon_render_requests_total{result="error"}'] == 1
                assert metrics['bdon_render_cache_requests_total{result="hit"}'] == 1
                assert metrics['bdon_render_cache_requests_total{result="miss"}'] == 2
                assert metrics["bdon_render_duration_seconds_count"] == 4
                assert metrics["bdon_render_duration_seconds_sum"] > 0
                assert "private" not in text and "12345" not in text
                async with session.get(url.replace("/metrics", "/other")) as response:
                    assert response.status == 404
                async with session.post(url) as response:
                    assert response.status == 405
            finally:
                await plugin.terminate()
            await plugin.terminate()
            with pytest.raises(aiohttp.ClientConnectorError):
                await session.get(url)

    asyncio.run(run())


def test_metrics_default_disabled_even_with_port_configured(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _name: tmp_path)
    schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
    assert schema["render_metrics_enabled"]["default"] is False
    assert "127.0.0.1" in schema["render_metrics_port"]["hint"]
    port = _free_loopback_port()
    plugin = plugin_main.BdonPlugin(
        None, {"auto_sync": False, "render_metrics_port": port}
    )

    async def run():
        await plugin.initialize()
        try:
            async with aiohttp.ClientSession() as session:
                with pytest.raises(aiohttp.ClientConnectorError):
                    await session.get(f"http://127.0.0.1:{port}/metrics")
        finally:
            await plugin.terminate()

    asyncio.run(run())


def test_metrics_bind_is_loopback_and_bind_error_leaves_plugin_running(
    tmp_path, monkeypatch, caplog
):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _name: tmp_path)
    requested_hosts: list[str] = []
    from aiohttp import web

    real_site = web.TCPSite

    def create_site(runner, host, port, **kwargs):
        requested_hosts.append(host)
        return real_site(runner, host, port, **kwargs)

    monkeypatch.setattr(web, "TCPSite", create_site)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        plugin = plugin_main.BdonPlugin(
            None,
            {
                "auto_sync": False,
                "render_metrics_enabled": True,
                "render_metrics_port": port,
                "render_metrics_host": "0.0.0.0",  # neither supported nor honored
            },
        )

        async def run():
            await plugin.initialize()
            await plugin.terminate()

        with caplog.at_level(logging.WARNING):
            asyncio.run(run())
    assert requested_hosts == ["127.0.0.1"]
    assert any("metrics" in message.lower() for message in caplog.messages)
