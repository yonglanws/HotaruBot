"""Jinja2 page rendering plus AstrBot's built-in html_render backend."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .assets import is_public_http_url
from .icons import icon_class, icon_css_for

logger = logging.getLogger("astrbot")

# Starting viewport height for full-page screenshots. ``full_page`` grows the
# capture to the document's real height, so this only has to be tall enough for
# one layout pass; a small value keeps short pages from being padded with blank
# background. See AstrBotRenderService._options.
MIN_VIEWPORT_HEIGHT = 200

# The bundled Noto Sans SC variable face, embedded into every page. The t2i
# service renders a detached document, so a font file on disk is unreachable
# from the page; the face has to travel inside it. ``tests/build_font.py``
# regenerates the WOFF2 subset (only the glyphs the templates and masterdata can
# display) and writes the base64 payload next to it. Keeping the variable wght
# axis means 600-800 headings stay true instead of synthetic bold.
FONT_FAMILY = "NotoSansSCEmbedded"
FONT_B64_FILE = "noto-subset.b64.txt"

# Icon classes the markup may reference; the matching rules are injected once
# per page (see icons.icon_css_for).
ICON_CLASS_RE = re.compile(r"\bbdon-ic-[a-z0-9-]+\b")


def screenshot_options(
    width: int,
    image_type: str,
    quality: int,
    scale: str,
    timeout: int,
    *,
    full_page: bool = True,
) -> dict[str, Any]:
    """One options shape for both render backends (R-09/M5).

    The built-in ``html_render`` and the direct ``RenderService`` used to send
    different keys, so the same page could animate or keep a caret on one backend
    and not the other. ``viewport_height`` is a starting viewport, not a cap:
    with ``full_page`` the capture still grows to the document height.
    """
    options: dict[str, Any] = {
        "type": image_type,
        "full_page": bool(full_page),
        "viewport_width": int(width),
        "viewport_height": MIN_VIEWPORT_HEIGHT,
        "device_scale_factor_level": scale,
        "animations": "disabled",
        "caret": "hide",
        "omit_background": False,
        "timeout": max(1, int(timeout)) * 1000,
    }
    if image_type.lower() in {"jpeg", "jpg", "webp"}:
        options["quality"] = int(quality)
    return options


# Render-result TTL by template (M1). Static pages live long; data pages are
# invalidated by the masterdata version in the cache key, so the TTL only has to
# bound memory. Ranking lines change every sampling interval, and simulated
# draws/deck jobs are per-user and must never be reused.
RENDER_CACHE_TTL: dict[str, float] = {
    "help.html": 1800.0,
    "catalog.html": 1800.0,
    "ranking.html": 30.0,
    "profile.html": 600.0,
    "song_progress.html": 300.0,
    "chart_preview.html": 3600.0,
    "event_list.html": 600.0,
    "event_detail.html": 600.0,
    "song_list.html": 600.0,
    "song_detail.html": 600.0,
    "card_list.html": 600.0,
    "card_detail.html": 600.0,
    "support_list.html": 600.0,
    "support_detail.html": 600.0,
    "stamp_list.html": 600.0,
    "comic_list.html": 600.0,
    "gacha_detail.html": 300.0,
    "gacha_search.html": 300.0,
    "gacha_result.html": 0.0,
    "deck_result.html": 0.0,
}


class RenderCache:
    """Bounded LRU of rendered image paths (M1).

    The value is a path on disk, not the image bytes: AstrBot accepts a file
    path and the render service already wrote the file. Entries are dropped when
    the file disappears (``RenderService._cleanup`` keeps 200 files / 3 days) so
    a cache hit never points at a deleted image.
    """

    def __init__(self, max_entries: int = 128, max_bytes: int = 96 * 1024 * 1024) -> None:
        self.max_entries = max(8, int(max_entries))
        self.max_bytes = max(1 << 20, int(max_bytes))
        self._items: OrderedDict[str, tuple[float, Path, int]] = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Path | None:
        now = time.time()
        with self._lock:
            item = self._items.get(key)
            if item is None:
                self.misses += 1
                return None
            expires_at, path, size = item
            if expires_at <= now or not path.exists():
                self._items.pop(key, None)
                self._bytes -= size
                self.misses += 1
                return None
            self._items.move_to_end(key)
            self.hits += 1
            return path

    def put(self, key: str, path: Path, ttl: float, size: int) -> None:
        if ttl <= 0 or size <= 0:
            return
        expires_at = time.time() + ttl
        with self._lock:
            previous = self._items.pop(key, None)
            if previous is not None:
                self._bytes -= previous[2]
            self._items[key] = (expires_at, path, size)
            self._bytes += size
            while len(self._items) > self.max_entries or (
                self._bytes > self.max_bytes and len(self._items) > 1
            ):
                _, (_, _, old_size) = self._items.popitem(last=False)
                self._bytes -= old_size

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0
            self.hits = 0
            self.misses = 0

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


def _canonical_context(context: dict[str, Any]) -> str:
    """Stable JSON for cache keys; dataclasses fall back to ``repr``."""
    try:
        return json.dumps(
            context,
            sort_keys=True,
            ensure_ascii=False,
            default=repr,
            separators=(",", ":"),
        )
    except TypeError:
        # Mixed key types cannot be sorted; insertion order is deterministic for
        # a given call site, so it is still a usable cache key.
        return json.dumps(
            context,
            sort_keys=False,
            ensure_ascii=False,
            default=repr,
            separators=(",", ":"),
        )


def _load_font_face(package_dir: Path, region: str | None = None) -> str:
    """Reads the bundled font's base64 payload; empty when it has not been built.

    A deployment can build a smaller per-region subset
    (``res/noto-subset.<region>.b64.txt`` via ``tests/build_font.py --region``);
    the all-region default remains the fallback so nothing changes on a stock
    checkout.
    """
    names = [FONT_B64_FILE]
    if region:
        names.insert(0, f"noto-subset.{region}.b64.txt")
    for name in names:
        for candidate in (
            package_dir.parent / "res" / name,
            package_dir / "res" / name,
        ):
            try:
                payload = candidate.read_text(encoding="ascii").strip()
            except OSError:
                continue
            if payload:
                return payload
    return ""


def _inject_style(html: str, rule: str) -> str:
    """Inserts a ``<style>`` rule before ``</head>`` (or at the top of the body).

    Matching runs on the original string: ``html.lower()`` can change the length
    (e.g. U+0130 lowercases to two code points), so an index taken from the
    lowered copy would cut ``</head>`` apart.
    """
    match = re.search(r"</head\s*>", html, re.IGNORECASE)
    if match is None:
        match = re.search(r"<body\b", html, re.IGNORECASE)
    if match is None:
        return rule + html
    index = match.start()
    return html[:index] + rule + html[index:]


def _inject_font_face(html: str, payload: str) -> str:
    """Prepends an ``@font-face`` rule so the page renders with Noto Sans SC.

    Injected before ``</head>`` (or at the top of the document) so it wins over
    the generic families the stylesheet lists as fallbacks. ``font-display:
    block`` keeps the page from painting a fallback face for the first frames.
    """
    rule = (
        f"<style>@font-face{{font-family:'{FONT_FAMILY}';"
        f"src:url(data:font/woff2;base64,{payload}) format('woff2');"
        f"font-weight:100 900;font-style:normal;font-display:block}}</style>"
    )
    return _inject_style(html, rule)


def _inject_icons(html: str) -> str:
    """Adds one CSS rule per icon class the page references.

    The markup only carries class names, so each icon payload appears exactly
    once no matter how many rows use it — a 20-card list page used to inline
    the same two icons 40 times.
    """
    classes = set(ICON_CLASS_RE.findall(html))
    if not classes:
        return html
    css = icon_css_for(classes)
    if not css:
        return html
    return _inject_style(html, f"<style>{css}</style>")


class RenderError(RuntimeError):
    pass


def _num_filter(value: Any) -> str:
    try:
        return f"{int(round(float(value or 0))):,}"
    except (TypeError, ValueError):
        return str(value or 0)


def _pct_filter(value: Any, digits: int = 1) -> str:
    try:
        return f"{float(value or 0):.{digits}f}%"
    except (TypeError, ValueError):
        return str(value or "0%")


def build_environment(template_dir: Path) -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["num"] = _num_filter
    env.filters["pct"] = _pct_filter
    # Maps an icon data URI to its CSS class so the markup can reference an icon
    # without repeating its payload; PageRenderer injects the rules afterwards.
    env.filters["icon_class"] = icon_class
    return env


class RenderService:
    def __init__(
        self,
        endpoint: str,
        output_dir: Path,
        timeout: int = 120,
        keep_files: int = 200,
    ) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.output_dir = Path(output_dir)
        self.timeout = max(15, int(timeout))
        self.keep_files = max(20, int(keep_files))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._session: aiohttp.ClientSession | None = None

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=16, ttl_dns_cache=300),
                timeout=aiohttp.ClientTimeout(total=self.timeout),
            )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def render(
        self,
        html: str,
        width: int = 1080,
        image_type: str = "png",
        quality: int = 90,
        scale: str = "high",
    ) -> Path:
        options = screenshot_options(
            width, image_type, quality, scale, self.timeout
        )
        payload = {"html": html, "options": options}
        data, content_type = await self._post(payload)
        if data is None:
            raise RenderError("渲染服务没有返回图片")
        return await asyncio.to_thread(self._save, data, content_type)

    async def _post(self, payload: dict[str, Any]) -> tuple[bytes | None, str]:
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        headers = {
            "Content-Type": "application/json",
            "Accept": "image/png,image/jpeg,application/json",
        }
        # The t2i service serves POST /text2img/generate, but AstrBot's
        # t2i_endpoint is often written with that suffix already. Appending the
        # prefix again would only produce dead URLs, so branch on the shape.
        if self.endpoint.endswith("/text2img"):
            urls = [f"{self.endpoint}/generate"]
        else:
            urls = [f"{self.endpoint}/text2img/generate", f"{self.endpoint}/html"]
        last_error: Exception | None = None
        session = self._get_session()
        for url in urls:
            try:
                async with session.post(
                    url, json=payload, headers=headers, timeout=timeout
                ) as response:
                    if response.status == 404:
                        last_error = RenderError(f"HTTP 404: {url}")
                        continue
                    if response.status >= 400:
                        body = (await response.text())[:300]
                        raise RenderError(f"HTTP {response.status}: {body}")
                    content_type = response.headers.get("Content-Type", "")
                    raw = await response.read()
                    if content_type.startswith("image/"):
                        return raw, content_type
                    return await self._decode_json(raw)
            except RenderError:
                raise
            except Exception as exc:  # noqa: BLE001 - try the next endpoint shape
                last_error = exc
        raise RenderError(f"无法连接渲染服务 {self.endpoint}: {last_error}")

    async def _decode_json(self, raw: bytes) -> tuple[bytes | None, str]:
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise RenderError("渲染服务返回了无法识别的内容") from exc
        if not isinstance(payload, dict):
            raise RenderError("渲染服务返回了无法识别的内容")
        for key in ("data", "image", "base64"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                if value.startswith("data:image"):
                    value = value.split(",", 1)[-1]
                try:
                    raw = base64.b64decode(value)
                except Exception:  # noqa: BLE001
                    continue
                return raw, self._image_type(raw)
        for key in ("url", "path", "file"):
            value = payload.get(key)
            if isinstance(value, str) and value.startswith("/"):
                value = f"{self.endpoint}{value}"
            if isinstance(value, str) and value.startswith("http"):
                return await self._download(value), "image/png"
        raise RenderError(f"渲染服务返回了未知格式: {str(payload)[:200]}")

    def _same_endpoint_origin(self, url: str) -> bool:
        endpoint = urlsplit(self.endpoint)
        target = urlsplit(url)
        return (
            bool(endpoint.scheme and endpoint.netloc)
            and target.scheme.lower() == endpoint.scheme.lower()
            and target.netloc.lower() == endpoint.netloc.lower()
        )

    async def _download(self, url: str) -> bytes:
        if not self._same_endpoint_origin(url) and not is_public_http_url(url):
            raise RenderError("渲染服务返回了非公网图片地址")
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        session = self._get_session()
        # The render service must point at the image directly; refusing
        # redirects keeps a public URL from bouncing into a private host.
        async with session.get(url, allow_redirects=False, timeout=timeout) as response:
            if response.status != 200:
                raise RenderError(f"下载渲染图片失败: HTTP {response.status}")
            return await response.read()

    @staticmethod
    def _image_type(raw: bytes) -> str:
        if raw.startswith(b"\xff\xd8"):
            return "image/jpeg"
        if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
            return "image/webp"
        return "image/png"

    def _save(self, data: bytes, content_type: str) -> Path:
        lowered = content_type.lower()
        if "jpeg" in lowered or "jpg" in lowered:
            extension = ".jpg"
        elif "webp" in lowered:
            extension = ".webp"
        else:
            extension = ".png"
        name = f"bdon-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}{extension}"
        path = self.output_dir / name
        path.write_bytes(data)
        self._cleanup()
        return path

    def _cleanup(self) -> None:
        try:
            files = sorted(
                self.output_dir.glob("bdon-*"),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return
        cutoff = time.time() - 3 * 24 * 3600
        for index, path in enumerate(files):
            try:
                if index >= self.keep_files or path.stat().st_mtime < cutoff:
                    os.remove(path)
            except OSError:
                continue


class AstrBotRenderService:
    """Renders through AstrBot's built-in ``Star.html_render``.

    AstrBot forwards the template to the t2i endpoint configured in AstrBot
    (``t2i_endpoint``), so plugins do not need their own HTTP client.  The
    direct ``RenderService`` remains available as an optional fallback for
    deployments that want to pin a specific endpoint.
    """

    def __init__(
        self,
        render_func: Callable[..., Any] | None,
        fallback: RenderService | None = None,
        timeout: int = 120,
        scale: str = "high",
    ) -> None:
        self.render_func = render_func
        self.fallback = fallback
        self.timeout = max(15, int(timeout))
        self.scale = scale if scale in {"normal", "high", "ultra"} else "high"

    @staticmethod
    def _escape_jinja(html: str) -> str:
        """Keep already-rendered HTML opaque to the remote Jinja2 pass.

        CSS single braces are untouched; only Jinja delimiters are escaped, so
        text such as ``{{name}}`` in a song title cannot become a template.
        """
        return (
            html.replace("{{", "&#123;{")
            .replace("{%", "&#123;%")
            .replace("{#", "&#123;#")
        )

    def _options(
        self,
        width: int,
        image_type: str,
        quality: int,
        scale: str = "high",
    ) -> dict[str, Any]:
        return screenshot_options(
            width, image_type, quality, scale, self.timeout
        )

    async def render(
        self,
        html: str,
        width: int = 1080,
        image_type: str = "png",
        quality: int = 90,
        scale: str | None = None,
    ) -> str | Path:
        requested = str(scale or self.scale).lower()
        if requested not in {"normal", "high", "ultra"}:
            requested = "high"
        if self.render_func is None:
            if self.fallback is None:
                raise RenderError(
                    "当前 AstrBot 版本不支持内置 html_render，且未配置回退渲染服务"
                )
            return await self.fallback.render(
                html,
                width=width,
                image_type=image_type,
                quality=quality,
                scale=requested,
            )

        escaped = self._escape_jinja(html)
        last_error: Exception | None = None
        # Tall pages are sensitive to the scale factor and the behaviour differs
        # between t2i service builds, so try the requested scale first and only
        # step downward (ultra -> high -> normal) — never upward from normal.
        order = {
            "ultra": ("ultra", "high", "normal"),
            "high": ("high", "normal"),
            "normal": ("normal",),
        }[requested]
        for candidate in order:
            try:
                result = await self.render_func(
                    escaped,
                    {},
                    return_url=False,
                    options=self._options(width, image_type, quality, candidate),
                )
            except Exception as exc:  # noqa: BLE001 - classified below
                timed_out = isinstance(exc, TimeoutError) or type(exc).__name__.endswith(
                    "TimeoutError"
                )
                if timed_out:
                    # A timeout used to raise straight away, so a slow built-in
                    # backend never reached the configured fallback service. The
                    # fallback has its own timeout; only if it also fails does the
                    # user see the timeout error.
                    logger.warning(
                        "[bdon] AstrBot built-in html_render timed out at scale %s: %s",
                        candidate,
                        exc,
                    )
                    if self.fallback is None:
                        raise RenderError(f"AstrBot 内置生图超时：{exc}") from exc
                    last_error = exc
                    break
                last_error = exc
                logger.warning(
                    "[bdon] AstrBot built-in html_render failed at scale %s: %s",
                    candidate,
                    exc,
                )
                continue
            if result:
                return result
            last_error = RenderError("AstrBot 内置生图没有返回图片")

        if self.fallback is not None:
            # Keep the requested scale: the fallback used to pin "normal", so a
            # page could change resolution just because the primary backend
            # failed (R-09).
            return await self.fallback.render(
                html,
                width=width,
                image_type=image_type,
                quality=quality,
                scale=requested,
            )
        raise RenderError(f"AstrBot 内置生图失败：{last_error}") from last_error

    async def close(self) -> None:
        fallback = self.fallback
        self.fallback = None
        # Break bound-method reference cycle (BdonPlugin -> PageRenderer ->
        # AstrBotRenderService -> bound self.html_render -> BdonPlugin).
        self.render_func = None
        if fallback is not None:
            closer = getattr(fallback, "close", None)
            if callable(closer):
                result = closer()
                if asyncio.iscoroutine(result):
                    await result


class PageRenderer:
    def __init__(self, template_dir: Path, service: Any) -> None:
        self._template_dir = Path(template_dir)
        self._env: Environment | None = None
        self.service = service
        # Defer reading the ~1.5 MB embedded base64 font until first render so
        # plugin initialization/hot-reload does not churn large heap blocks.
        self._font_package_dir = self._template_dir.parent
        self._font_face: str | None = None
        self._font_regions: dict[str, str] = {}
        self.cache = RenderCache()
        # Set by the plugin: returns a string that changes when the MasterData
        # snapshot or the deployment's assets change.
        self.version_provider: Callable[[dict[str, Any]], str] | None = None
        self._resource_version: str | None = None
        self._resource_version_at = 0.0

    @property
    def env(self) -> Environment:
        if self._env is None:
            self._env = build_environment(self._template_dir)
        return self._env

    @env.setter
    def env(self, value: Environment | None) -> None:
        self._env = value

    def _warn_missing_font(self) -> None:
        # A missing subset silently turns every CJK glyph into tofu, so this must
        # be visible in the log. Run tests/build_font.py in the plugin directory
        # to regenerate res/noto-subset.b64.txt.
        logger.warning(
            "[bdon] embedded font payload not found under %s; pages will "
            "fall back to system fonts and may show missing glyphs",
            self._font_package_dir,
        )

    @property
    def font_face(self) -> str:
        if self._font_face is None:
            self._font_face = _load_font_face(self._font_package_dir)
            if not self._font_face:
                self._warn_missing_font()
        return self._font_face

    @font_face.setter
    def font_face(self, value: str | None) -> None:
        self._font_face = value
        self._font_regions.clear()

    def font_face_for(self, region: str | None) -> str:
        """Per-region font when the deployment built one, else the default."""
        if self._font_face is not None:
            # Explicit override (tests or a manual font swap) wins everywhere.
            return self._font_face
        if not region:
            return self.font_face
        if region not in self._font_regions:
            payload = _load_font_face(self._font_package_dir, region)
            if not payload:
                payload = self.font_face
                if not payload:
                    self._warn_missing_font()
            self._font_regions[region] = payload
        return self._font_regions[region]

    def resource_version(self) -> str:
        """Font/icon fingerprint, refreshed once a minute."""
        now = time.time()
        if self._resource_version is not None and now - self._resource_version_at < 60:
            return self._resource_version
        parts: list[str] = []
        for base in (
            self._font_package_dir.parent / "res",
            self._font_package_dir / "res",
        ):
            for name in (FONT_B64_FILE,):
                try:
                    stat = (base / name).stat()
                except OSError:
                    continue
                parts.append(f"{name}:{stat.st_size}:{stat.st_mtime_ns}")
        icons = self._font_package_dir.parent / "res" / "icons"
        try:
            files = list(icons.glob("*.webp"))
            parts.append(
                "icons:%d:%d"
                % (len(files), max((path.stat().st_mtime_ns for path in files), default=0))
            )
        except OSError:
            pass
        self._resource_version = "|".join(parts)
        self._resource_version_at = now
        return self._resource_version

    def _cache_key(
        self,
        template_name: str,
        context: dict[str, Any],
        width: int,
        image_type: str,
        quality: int,
        scale: str | None,
    ) -> str:
        digest = hashlib.blake2b(
            _canonical_context(context).encode("utf-8"), digest_size=16
        ).hexdigest()
        version = ""
        if self.version_provider is not None:
            try:
                version = str(self.version_provider(context) or "")
            except Exception:  # noqa: BLE001 - a version failure only costs a miss
                version = ""
        return "|".join(
            (
                template_name,
                str(int(width)),
                image_type.lower(),
                str(int(quality)),
                str(scale or ""),
                self.resource_version(),
                version,
                digest,
            )
        )

    async def close(self) -> None:
        self._font_face = None
        self._font_regions.clear()
        self.cache.clear()
        if self._env is not None:
            cache = getattr(self._env, "cache", None)
            if cache is not None and hasattr(cache, "clear"):
                cache.clear()
            self._env = None
        service = self.service
        self.service = None
        closer = getattr(service, "close", None)
        if callable(closer):
            result = closer()
            if asyncio.iscoroutine(result):
                await result

    def html(self, template_name: str, context: dict[str, Any]) -> str:
        template = self.env.get_template(template_name)
        return template.render(**context)

    async def render(
        self,
        template_name: str,
        context: dict[str, Any],
        width: int = 1080,
        image_type: str = "png",
        quality: int = 90,
        scale: str | None = None,
        cache_ttl: float | None = None,
    ) -> str | Path:
        ttl = (
            RENDER_CACHE_TTL.get(template_name, 0.0)
            if cache_ttl is None
            else float(cache_ttl)
        )
        key = None
        if ttl > 0:
            key = self._cache_key(
                template_name, context, width, image_type, quality, scale
            )
            hit = self.cache.get(key)
            if hit is not None:
                return hit
        # Jinja rendering is pure CPU and can take ~190 ms on a large page, so it
        # runs off the event loop; the environment is only read here.
        html = await asyncio.to_thread(self.html, template_name, context)
        html = await asyncio.to_thread(_inject_icons, html)
        region = getattr(context.get("region"), "key", None)
        font_face = self.font_face_for(region)
        if font_face:
            html = _inject_font_face(html, font_face)
        result = await self.service.render(
            html,
            width=width,
            image_type=image_type,
            quality=quality,
            scale=scale,
        )
        if key is not None and isinstance(result, (str, Path)):
            path = Path(result)
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            if size > 0:
                self.cache.put(key, path, ttl, size)
        return result
