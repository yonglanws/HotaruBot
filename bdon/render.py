"""Jinja2 page rendering plus AstrBot's built-in html_render backend."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import time
import uuid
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


def _load_font_face(package_dir: Path) -> str:
    """Reads the bundled font's base64 payload; empty when it has not been built."""
    for candidate in (
        package_dir.parent / "res" / FONT_B64_FILE,
        package_dir / "res" / FONT_B64_FILE,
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
        options: dict[str, Any] = {
            "type": image_type,
            "full_page": True,
            "viewport_width": int(width),
            # Not a cap: full_page still grows to the real document height. See
            # MIN_VIEWPORT_HEIGHT.
            "viewport_height": MIN_VIEWPORT_HEIGHT,
            "device_scale_factor_level": scale,
            "animations": "disabled",
            "caret": "hide",
            "timeout": self.timeout * 1000,
        }
        if image_type.lower() in {"jpeg", "jpg"}:
            options["quality"] = int(quality)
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
        # ``viewport_height`` is the only height knob the t2i service exposes, and
        # it is a starting viewport, not a cap: with ``full_page`` the screenshot
        # still grows to the document's real height. Leaving it at the service
        # default (720) would pad every short page with a blank band of page
        # background, so pin it just tall enough to avoid an extra layout pass.
        options: dict[str, Any] = {
            "full_page": True,
            "type": image_type,
            "device_scale_factor_level": scale,
            "omit_background": False,
            "viewport_width": int(width),
            "viewport_height": MIN_VIEWPORT_HEIGHT,
            "timeout": self.timeout * 1000,
        }
        if image_type.lower() in {"jpeg", "jpg"}:
            options["quality"] = int(quality)
        return options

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
            return await self.fallback.render(
                html,
                width=width,
                image_type=image_type,
                quality=quality,
                scale="normal",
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

    @property
    def env(self) -> Environment:
        if self._env is None:
            self._env = build_environment(self._template_dir)
        return self._env

    @env.setter
    def env(self, value: Environment | None) -> None:
        self._env = value

    @property
    def font_face(self) -> str:
        if self._font_face is None:
            self._font_face = _load_font_face(self._font_package_dir)
            if not self._font_face:
                # A missing subset silently turns every CJK glyph into tofu, so
                # this must be visible in the log. Run tests/build_font.py in the
                # plugin directory to regenerate res/noto-subset.b64.txt.
                logger.warning(
                    "[bdon] embedded font payload not found under %s; pages will "
                    "fall back to system fonts and may show missing glyphs",
                    self._font_package_dir,
                )
        return self._font_face

    @font_face.setter
    def font_face(self, value: str | None) -> None:
        self._font_face = value

    async def close(self) -> None:
        self._font_face = None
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
    ) -> str | Path:
        # Jinja rendering is pure CPU and can take ~190 ms on a large page, so it
        # runs off the event loop; the environment is only read here.
        html = await asyncio.to_thread(self.html, template_name, context)
        html = await asyncio.to_thread(_inject_icons, html)
        if self.font_face:
            html = _inject_font_face(html, self.font_face)
        return await self.service.render(
            html,
            width=width,
            image_type=image_type,
            quality=quality,
            scale=scale,
        )
