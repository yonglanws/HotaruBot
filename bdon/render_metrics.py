"""Fixed-cardinality render metrics and an optional loopback Prometheus listener."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from aiohttp import web

DEFAULT_METRICS_PORT = 9469


class RenderMetrics:
    """Per-renderer process-local counters, updated on the plugin event loop."""

    def __init__(self) -> None:
        self.ok = 0
        self.error = 0
        self.elapsed = 0.0

    def observe(self, ok: bool, elapsed: float) -> None:
        if ok:
            self.ok += 1
        else:
            self.error += 1
        self.elapsed += elapsed

    def prometheus(self, hits: int, misses: int) -> str:
        return "\n".join(
            (
                "# HELP bdon_render_requests_total Completed page render calls, including cache hits.",
                "# TYPE bdon_render_requests_total counter",
                f'bdon_render_requests_total{{result="ok"}} {self.ok}',
                f'bdon_render_requests_total{{result="error"}} {self.error}',
                "# HELP bdon_render_duration_seconds End-to-end elapsed seconds for completed render calls.",
                "# TYPE bdon_render_duration_seconds summary",
                f"bdon_render_duration_seconds_count {self.ok + self.error}",
                f"bdon_render_duration_seconds_sum {self.elapsed:.9f}",
                "# HELP bdon_render_cache_requests_total Render image cache lookups (uncached pages excluded).",
                "# TYPE bdon_render_cache_requests_total counter",
                f'bdon_render_cache_requests_total{{result="hit"}} {hits}',
                f'bdon_render_cache_requests_total{{result="miss"}} {misses}',
                "",
            )
        )


class MetricsExporter:
    def __init__(self, snapshot: Callable[[], str]) -> None:
        self._snapshot = snapshot
        self._runner: web.AppRunner | None = None

    async def start(self, port: int) -> None:
        if self._runner is not None:
            return
        if not 1 <= port <= 65535:
            raise ValueError("Invalid metrics port")
        app = web.Application()
        app.router.add_get("/metrics", self._serve)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1.0)
        try:
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
        except (Exception, asyncio.CancelledError):
            await runner.cleanup()
            raise
        self._runner = runner

    async def _serve(self, _request: web.Request) -> web.Response:
        return web.Response(
            body=self._snapshot().encode("utf-8"),
            headers={"Content-Type": "text/plain; version=0.0.4; charset=utf-8"},
        )

    async def close(self) -> None:
        runner, self._runner = self._runner, None
        if runner is not None:
            await runner.cleanup()
