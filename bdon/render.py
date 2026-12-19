"""Jinja2 page rendering plus AstrBot's built-in html_render backend."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import math
import re
import stat
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from .assets import is_public_http_url
from .bounded import ResponseTooLargeError, read_limited
from .constants import REGIONS
from .story_summary import (
    MAX_EPISODE_SUMMARY_CHARS,
    MAX_EPISODES_PER_REQUEST,
    MAX_OUTLINE_CHARS,
    MAX_OVERALL_SUMMARY_CHARS,
    MAX_STORY_TEXT_CHARS,
    MAX_TITLE_CHARS,
)
from .icons import (
    IconSnapshot,
    IconURI,
    attribute_icon,
    frame_icon,
    icon_class,
    icon_css_for,
    icon_snapshot,
    rank_icon,
    rarity_icon,
    resolve_attribute_icon,
    resolve_frame_icon,
    resolve_rank_icon,
    use_icon_snapshot,
)
from .render_metrics import RenderMetrics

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
# Story summaries contain arbitrary model output; this broader face adds the
# full GB2312 common-character set so uncommon generated glyphs do not turn
# into tofu, while all other pages keep the compact template/masterdata subset.
AI_FONT_B64_FILE = "noto-ai.b64.txt"
AI_FONT_TEMPLATES = frozenset({"story_summary.html"})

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
    # Stock Playwright t2i only supports PNG/JPEG. Even when the configured
    # t2i supports WebP, AstrBot's downloader may save its bytes as `.jpg`.
    # Use a lossless capture and give both paths the same local output policy.
    capture_type = {"webp": "png", "jpg": "jpeg"}.get(
        image_type.lower(), image_type.lower()
    )
    options: dict[str, Any] = {
        "type": capture_type,
        "full_page": bool(full_page),
        "viewport_width": int(width),
        "viewport_height": MIN_VIEWPORT_HEIGHT,
        "device_scale_factor_level": scale,
        "animations": "disabled",
        "caret": "hide",
        "omit_background": False,
        "timeout": max(1, int(timeout)) * 1000,
    }
    if capture_type == "jpeg":
        options["quality"] = int(quality)
    elif capture_type == "png":
        # Override the JPEG quality AstrBot merges into options by default.
        options["quality"] = None
    return options


# Render-result TTL by template (M1). Static pages live long; data pages are
# invalidated by the masterdata version in the cache key, so the TTL only has to
# bound memory. Ranking lines change every sampling interval, and simulated
# draws/deck jobs are per-user and must never be reused.
RENDER_CACHE_TTL: dict[str, float] = {
    "help.html": 1800.0,
    "catalog.html": 1800.0,
    "ranking.html": 30.0,
    "song_ranking.html": 30.0,
    "arena_ranking.html": 30.0,
    "arena_player.html": 30.0,
    "profile.html": 600.0,
    "song_progress.html": 300.0,
    "chart_preview.html": 3600.0,
    "event_list.html": 600.0,
    "event_detail.html": 600.0,
    "story_summary.html": 600.0,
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


def _file_signature(path: Path) -> tuple[int, int, int, int] | None:
    try:
        info = path.stat(follow_symlinks=False)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
        return None
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino


class RenderCache:
    """Bounded LRU of local image paths. Does not own or delete image files."""

    def __init__(
        self, max_entries: int = 128, max_bytes: int = 96 * 1024 * 1024
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.max_bytes = max(1, int(max_bytes))
        self._items: OrderedDict[str, tuple[float, Path, tuple[int, ...], int]] = (
            OrderedDict()
        )
        self._bytes = 0
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Path | None:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                self.misses += 1
                return None
        expires_at, path, signature, size = item
        usable = expires_at > time.monotonic() and _file_signature(path) == signature
        with self._lock:
            if self._items.get(key) is item:
                if usable:
                    self._items.move_to_end(key)
                    self.hits += 1
                    return path
                self._items.pop(key)
                self._bytes -= size
            self.misses += 1
            return None

    def put(self, key: str, path: Path, ttl: float, size: int) -> None:
        if not math.isfinite(ttl) or ttl <= 0 or not 0 < size <= self.max_bytes:
            return
        signature = _file_signature(path)
        if signature is None:
            return
        size = max(size, signature[0])
        if size > self.max_bytes:
            return
        expires_at = time.monotonic() + ttl
        with self._lock:
            previous = self._items.pop(key, None)
            if previous is not None:
                self._bytes -= previous[3]
            self._items[key] = (expires_at, path, signature, size)
            self._bytes += size
            while len(self._items) > self.max_entries or self._bytes > self.max_bytes:
                _, (_, _, _, old_size) = self._items.popitem(last=False)
                self._bytes -= old_size

    def counts(self) -> tuple[int, int]:
        with self._lock:
            return self.hits, self.misses

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


def _json_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _canonical_value(value: Any) -> Any:
    kind = type(value)
    if value is None or kind in (bool, int, str):
        return value
    if isinstance(value, IconURI):
        # The CSS role (not just the string) is visible to the icon filter.
        return [
            "icon",
            value.css_class,
            hashlib.blake2b(value.encode("ascii"), digest_size=16).hexdigest(),
        ]
    if kind is Markup:
        return ["markup", str(value)]
    if kind is float:
        return ["float", value.hex()]
    if kind is bytes:
        return ["bytes", hashlib.blake2b(value, digest_size=32).hexdigest()]
    if isinstance(value, datetime):
        return ["datetime", value.isoformat(), value.fold, value.tzname()]
    if isinstance(value, date):
        return ["date", value.isoformat()]
    if isinstance(value, timedelta):
        return ["timedelta", value.days, value.seconds, value.microseconds]
    if isinstance(value, Path):
        return ["path", str(value)]
    if kind is dict:
        items = [
            (_canonical_value(key), _canonical_value(item))
            for key, item in value.items()
        ]
        return ["dict", sorted(items, key=lambda pair: _json_key(pair[0]))]
    if kind in (list, tuple, set, frozenset):
        items = [_canonical_value(item) for item in value]
        if kind in (set, frozenset):
            items.sort(key=_json_key)
        return [kind.__name__, items]
    if is_dataclass(value) and not isinstance(value, type):
        return [
            "dataclass",
            kind.__module__,
            kind.__qualname__,
            [
                (field.name, _canonical_value(getattr(value, field.name)))
                for field in fields(value)
            ],
        ]
    # Unknown objects may stringify via their address or render differently with
    # hidden state. Skip caching them rather than guessing or dropping fields.
    raise TypeError("Unsupported render context type")


def _canonical_context(context: dict[str, Any]) -> str:
    return _json_key(_canonical_value(context))


@dataclass(frozen=True)
class _FontAsset:
    payload: str
    weight: str
    version: str


def _woff2_has_variations(raw: bytes) -> bool:
    """Recognize the bundled variable Noto face without a Brotli/FontTools runtime."""
    if len(raw) < 48 or raw[:4] != b"wOF2":
        return False
    offset = 48
    try:
        for _ in range(int.from_bytes(raw[12:14], "big")):
            flags = raw[offset]
            offset += 1
            tag = flags & 63
            if tag == 47 or (tag == 63 and raw[offset : offset + 4] == b"fvar"):
                return True
            if tag == 63:
                offset += 4
            # Lengths are UIntBase128. glyf/loca have a different null transform
            # convention from all other tables (WOFF2 table-directory spec).
            transformed = flags >> 6 != (3 if tag in (10, 11) else 0)
            for _ in range(1 + transformed):
                while raw[offset] & 128:
                    offset += 1
                offset += 1
    except IndexError:
        return False
    return False


def _font_asset(
    payload: str, *, static_fallback_weight: str | None = None
) -> _FontAsset | None:
    if not payload:
        return None
    try:
        raw = base64.b64decode(payload, validate=True)
    except ValueError:
        return None
    weight = "400"
    if raw.startswith(b"wOF2"):
        if _woff2_has_variations(raw):
            # The supported variable source is Noto Sans SC wght 100–900.
            weight = "100 900"
        else:
            try:
                # Already used by the offline font builder. Only static
                # deployment overrides need OS/2 decoding at runtime.
                from fontTools.ttLib import TTFont

                with TTFont(io.BytesIO(raw)) as font:
                    static_weight = font["OS/2"].usWeightClass
                if not 1 <= static_weight <= 1000:
                    return None
                weight = str(static_weight)
            except ImportError:
                if static_fallback_weight is None:
                    return None
                # The bundled AI face is built at a known static weight and must
                # load even when the production plugin has no fontTools/Brotli.
                weight = static_fallback_weight
            except Exception:  # noqa: BLE001 - skip unreadable optional overrides
                return None
    digest = hashlib.blake2b(raw, digest_size=16).hexdigest()
    return _FontAsset(payload, weight, digest)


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


def _inject_font_face(html: str, payload: str, weight: str = "100 900") -> str:
    """Prepends an ``@font-face`` rule so the page renders with Noto Sans SC.

    Injected before ``</head>`` (or at the top of the document) so it wins over
    the generic families the stylesheet lists as fallbacks. ``font-display:
    block`` keeps the page from painting a fallback face for the first frames.
    """
    rule = (
        f"<style>@font-face{{font-family:'{FONT_FAMILY}';"
        f"src:url(data:font/woff2;base64,{payload}) format('woff2');"
        f"font-weight:{weight};font-style:normal;font-display:block}}</style>"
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


_META_LEVEL_RE = re.compile(r"\bLv\.?(\d+)\b", re.IGNORECASE)
_META_SKILL_RE = re.compile(r"\bSk\.?(\d+)\b", re.IGNORECASE)
_META_RANK_RE = re.compile(r"\bR([0-5])\b")


def _parse_member_meta(
    meta: str = "",
    level: Any = None,
    skill_level: Any = None,
    rank: Any = None,
) -> dict[str, Any]:
    """Split 'Lv.70 · R5 · Sk5' style strings into structured badges."""
    text = str(meta or "")
    lv = level
    if lv is None:
        m_lv = _META_LEVEL_RE.search(text)
        if m_lv:
            lv = int(m_lv.group(1))
    sk = skill_level
    if sk is None:
        m_sk = _META_SKILL_RE.search(text)
        if m_sk:
            sk = int(m_sk.group(1))
    rk = rank
    if rk is None:
        m_rk = _META_RANK_RE.search(text)
        if m_rk:
            rk = int(m_rk.group(1))
    extra_parts: list[str] = []
    for part in (p.strip() for p in text.split("·")):
        if not part:
            continue
        if (
            _META_LEVEL_RE.fullmatch(part)
            or _META_SKILL_RE.fullmatch(part)
            or _META_RANK_RE.fullmatch(part)
        ):
            continue
        extra_parts.append(part)
    return {
        "level": lv,
        "skill": sk,
        "rank": rk,
        "extra": " · ".join(extra_parts),
    }


def _clip_context_text(value: Any, limit: int) -> str:
    return value[:limit] if isinstance(value, str) else ""


def bounded_story_summary_context(context: dict[str, Any]) -> dict[str, Any]:
    """Clip stored/generated story summaries so the AI-font page stays small.

    Cached entries generated under older, larger limits can still exist on
    disk; bounding happens at render time as well as during validation.
    """
    bounded = dict(context)
    for key, limit in (
        ("story_title", MAX_TITLE_CHARS),
        ("story_name", MAX_TITLE_CHARS),
        ("story_text", MAX_STORY_TEXT_CHARS),
        ("outline", MAX_OUTLINE_CHARS),
        ("overall_summary", MAX_OVERALL_SUMMARY_CHARS),
        ("summary_model", MAX_TITLE_CHARS),
    ):
        if key in context:
            bounded[key] = _clip_context_text(context.get(key), limit)
    rows: list[dict[str, Any]] = []
    raw_rows = context.get("episode_rows")
    if isinstance(raw_rows, (list, tuple)):
        for row in raw_rows[:MAX_EPISODES_PER_REQUEST]:
            if not isinstance(row, dict):
                continue
            item = dict(row)
            item["title"] = _clip_context_text(item.get("title"), MAX_TITLE_CHARS)
            item["summary"] = _clip_context_text(
                item.get("summary"), MAX_EPISODE_SUMMARY_CHARS
            )
            rows.append(item)
    bounded["episode_rows"] = rows
    if isinstance(context.get("episodes"), list):
        bounded["episodes"] = context["episodes"][:MAX_EPISODES_PER_REQUEST]
    return bounded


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
    env.globals["frame_icon"] = frame_icon
    env.globals["rank_icon"] = rank_icon
    env.globals["rarity_icon"] = rarity_icon
    env.globals["attribute_icon"] = attribute_icon
    env.globals["resolve_frame_icon"] = resolve_frame_icon
    env.globals["resolve_rank_icon"] = resolve_rank_icon
    env.globals["resolve_attribute_icon"] = resolve_attribute_icon
    env.globals["parse_member_meta"] = _parse_member_meta
    return env


def _image_type(raw: bytes) -> str | None:
    if raw.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return None


def _verified_image(source: Path | io.BytesIO) -> bool:
    try:
        from PIL import Image
    except ImportError:
        if isinstance(source, io.BytesIO):
            return _image_type(source.read(16)) is not None
        try:
            with source.open("rb") as file:
                return _image_type(file.read(16)) is not None
        except OSError:
            return False
    try:
        with Image.open(source) as image:
            from .imaging import check_image_pixels

            check_image_pixels(image)
            image.verify()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return False
    return True


def _cacheable_image(path: Path, max_bytes: int) -> tuple[int, ...] | None:
    signature = _file_signature(path)
    if signature is None or signature[0] > max_bytes or not _verified_image(path):
        return None
    return signature if _file_signature(path) == signature else None


def _webp_or_original(data: bytes, quality: int) -> tuple[bytes, str]:
    content_type = _image_type(data)
    if content_type is None:
        raise RenderError("渲染服务没有返回可识别的图片")
    if content_type == "image/webp":
        if not _verified_image(io.BytesIO(data)):
            raise RenderError("渲染服务没有返回可用图片")
        return data, content_type
    try:
        from PIL import Image
    except ImportError:
        return data, content_type
    from .imaging import check_image_pixels

    try:
        with Image.open(io.BytesIO(data)) as image:
            check_image_pixels(image)
            image.load()
            try:
                with io.BytesIO() as fast_out:
                    image.save(fast_out, "WEBP", quality=quality, method=1)
                    return fast_out.getvalue(), "image/webp"
            except TypeError:
                with io.BytesIO() as output:
                    try:
                        image.save(output, "WEBP", quality=quality)
                    except (OSError, KeyError, ValueError):
                        return data, content_type
                    return output.getvalue(), "image/webp"
            except (OSError, KeyError, ValueError):
                # Missing codec, unsupported size/mode, etc. Keep the
                # original screen capture (including its actual format).
                return data, content_type
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise RenderError("渲染服务返回的图片无法解码") from exc


# The t2i service accepts HTML up to MAX_HTML_BYTES (default 32 MiB). Keep a
# hard cap matching that default, while ordinary list pages still target 2 MiB
# and profile cards legitimately carry ~0.5 MiB of embedded card images.
MAX_RENDER_REQUEST_BYTES = 32 * 1024 * 1024


def _assert_render_payload_within_budget(html: str, options: dict[str, Any]) -> None:
    payload = json.dumps({"html": html, "options": options}).encode("utf-8")
    if len(payload) > MAX_RENDER_REQUEST_BYTES:
        raise RenderError("页面内容超过渲染服务 32 MiB 请求上限，请减少单页条数后重试")


# Private pages (profile with save data, song progress, deck results) are
# rendered into a separate directory and pruned after 30 minutes instead of
# lingering in the shared render cache for three days.
PRIVATE_RENDER_DIR = "private"
PRIVATE_RENDER_MAX_AGE = 30 * 60.0
PRIVATE_RENDER_KEEP_FILES = 40


def _render_output_dir(output_dir: Path, private: bool) -> Path:
    return Path(output_dir) / PRIVATE_RENDER_DIR if private else Path(output_dir)


def cleanup_private_renders(
    output_dir: Path,
    *,
    max_age_seconds: float = PRIVATE_RENDER_MAX_AGE,
    keep_files: int = PRIVATE_RENDER_KEEP_FILES,
    now: float | None = None,
) -> int:
    """Delete expired/idle private render images even when no new page renders."""
    base = Path(output_dir)
    directory = base if base.name == PRIVATE_RENDER_DIR else base / PRIVATE_RENDER_DIR
    try:
        candidates = list(directory.glob("bdon-*"))
    except OSError:
        return 0
    stamped: list[tuple[float, Path]] = []
    for item in candidates:
        try:
            if item.is_file() and not item.is_symlink():
                stamped.append((item.stat().st_mtime, item))
        except OSError:
            continue
    stamped.sort(key=lambda pair: pair[0], reverse=True)
    cutoff = (time.time() if now is None else float(now)) - max(60.0, float(max_age_seconds))
    removed = 0
    for index, (mtime, old) in enumerate(stamped):
        try:
            if index >= max(1, int(keep_files)) or mtime < cutoff:
                old.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def _save_render(
    output_dir: Path,
    data: bytes,
    content_type: str,
    keep_files: int,
    *,
    max_age_seconds: float = 3 * 24 * 3600,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    extension = {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/webp": ".webp",
    }.get((_image_type(data) or content_type).split(";", 1)[0].strip().lower(), ".png")
    name = f"bdon-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex}{extension}"
    path = output_dir / name
    temporary = output_dir / f".{name}.tmp"
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    stamped: list[tuple[float, Path]] = []
    try:
        candidates = list(output_dir.glob("bdon-*"))
    except OSError:
        return path
    for item in candidates:
        try:
            stamped.append((item.stat().st_mtime, item))
        except OSError:
            continue
    stamped.sort(key=lambda pair: pair[0], reverse=True)
    cutoff = time.time() - max(60.0, float(max_age_seconds))
    for index, (mtime, old) in enumerate(stamped):
        try:
            if old != path and (index >= keep_files or mtime < cutoff):
                old.unlink()
        except OSError:
            continue
    if output_dir.name != PRIVATE_RENDER_DIR:
        cleanup_private_renders(output_dir)
    return path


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
        *,
        private: bool = False,
    ) -> Path:
        options = screenshot_options(width, image_type, quality, scale, self.timeout)
        _assert_render_payload_within_budget(html, options)
        payload = {"html": html, "options": options}
        data, _ = await self._post(payload)
        if not data:
            raise RenderError("渲染服务没有返回图片")
        return await asyncio.to_thread(
            self._save_capture, data, image_type, quality, private
        )

    def _save_capture(
        self, data: bytes, image_type: str, quality: int, private: bool = False
    ) -> Path:
        if image_type.lower() == "webp":
            data, content_type = _webp_or_original(data, quality)
        else:
            content_type = _image_type(data)
            with io.BytesIO(data) as image:
                if content_type is None or not _verified_image(image):
                    raise RenderError("渲染服务没有返回可用图片")
        return self._save(data, content_type, private=private)

    async def _post(self, payload: dict[str, Any]) -> tuple[bytes | None, str]:
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        headers = {
            "Content-Type": "application/json",
            "Accept": "image/png,image/jpeg,image/webp,application/json",
        }
        # The t2i service serves POST /text2img/generate, but AstrBot's
        # t2i_endpoint is often written with that suffix already. Appending the
        # prefix again would only produce dead URLs, so branch on the shape.
        if self.endpoint.endswith("/text2img"):
            urls = [f"{self.endpoint}/generate"]
        else:
            urls = [f"{self.endpoint}/text2img/generate", f"{self.endpoint}/html"]
        last_error: Exception | None = None
        last_render_error: RenderError | None = None
        session = self._get_session()
        for url in urls:
            try:
                async with session.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=timeout,
                    allow_redirects=False,
                ) as response:
                    if response.status == 404:
                        last_render_error = RenderError("渲染服务端点不可用（HTTP 404）")
                        continue
                    try:
                        raw = await read_limited(response, 64 * 1024 * 1024)
                    except ResponseTooLargeError as exc:
                        last_render_error = RenderError("渲染服务响应超过大小上限")
                        continue
                    if response.status >= 400:
                        last_render_error = RenderError(
                            f"渲染服务返回 HTTP {response.status}"
                        )
                        continue
                    content_type = response.headers.get("Content-Type", "")
                    if content_type.startswith("image/"):
                        return raw, content_type
                    return await self._decode_json(raw)
            except RenderError as exc:
                last_render_error = exc
                last_error = exc
            except Exception as exc:  # noqa: BLE001 - try the next endpoint shape
                last_error = exc
        if last_render_error is not None:
            raise last_render_error
        raise RenderError("无法连接渲染服务") from last_error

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
                return raw, _image_type(raw) or "image/png"
        for key in ("url", "path", "file"):
            value = payload.get(key)
            if isinstance(value, str) and value.startswith("/"):
                value = f"{self.endpoint}{value}"
            if isinstance(value, str) and value.startswith("http"):
                raw = await self._download(value)
                return raw, _image_type(raw) or "image/png"
        raise RenderError("渲染服务返回了未知格式")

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
            try:
                return await read_limited(response, 32 * 1024 * 1024)
            except ResponseTooLargeError as exc:
                raise RenderError("渲染图片超过大小上限") from exc

    def _save(self, data: bytes, content_type: str, *, private: bool = False) -> Path:
        if private:
            return _save_render(
                _render_output_dir(self.output_dir, True),
                data,
                content_type,
                PRIVATE_RENDER_KEEP_FILES,
                max_age_seconds=PRIVATE_RENDER_MAX_AGE,
            )
        return _save_render(self.output_dir, data, content_type, self.keep_files)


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
        *,
        output_dir: Path | None = None,
        prefer_direct: bool = False,
    ) -> None:
        self.render_func = render_func
        self.fallback = fallback
        self.timeout = max(15, int(timeout))
        self.scale = scale if scale in {"normal", "high", "ultra"} else "high"
        self.output_dir = output_dir
        self.prefer_direct = bool(prefer_direct)

    def _finish_webp(
        self, result: str | Path, quality: int, *, private: bool = False
    ) -> str | Path:
        # The original belongs to AstrBot and may still be in use. Never
        # rewrite, rename or unlink it, even if its extension is wrong.
        path = Path(result)
        try:
            if path.is_symlink() or not path.is_file():
                raise RenderError("AstrBot 内置生图没有返回本地图片")
            data, mime = _webp_or_original(path.read_bytes(), quality)
        except OSError as exc:
            raise RenderError("AstrBot 内置生图无法读取图片") from exc
        if self.output_dir is None:
            return result
        try:
            if private:
                return _save_render(
                    _render_output_dir(self.output_dir, True),
                    data,
                    mime,
                    PRIVATE_RENDER_KEEP_FILES,
                    max_age_seconds=PRIVATE_RENDER_MAX_AGE,
                )
            return _save_render(self.output_dir, data, mime, keep_files=200)
        except OSError:
            return result

    def _finish_private_capture(self, result: str | Path) -> str | Path:
        """Copy a private AstrBot capture into the short-lived private directory."""
        if self.output_dir is None:
            return result
        path = Path(result)
        try:
            if path.is_symlink() or not path.is_file():
                raise RenderError("AstrBot 内置生图没有返回本地图片")
            data = path.read_bytes()
            mime = _image_type(data)
            if mime is None or not _verified_image(io.BytesIO(data)):
                raise RenderError("AstrBot 内置生图没有返回可用图片")
            return _save_render(
                _render_output_dir(self.output_dir, True),
                data,
                mime,
                PRIVATE_RENDER_KEEP_FILES,
                max_age_seconds=PRIVATE_RENDER_MAX_AGE,
            )
        except OSError as exc:
            raise RenderError("AstrBot 内置生图无法读取图片") from exc

    @staticmethod
    def _escape_jinja(html: str) -> str:
        """Keep already-rendered HTML opaque to the remote Jinja2 pass.

        CSS single braces are untouched; only Jinja delimiters are escaped, so
        text such as ``{{name}}`` in a song title cannot become a template.
        """
        return (
            html.replace("{{", "&#123;&#123;")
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
        return screenshot_options(width, image_type, quality, scale, self.timeout)

    async def render(
        self,
        html: str,
        width: int = 1080,
        image_type: str = "png",
        quality: int = 90,
        scale: str | None = None,
        *,
        private: bool = False,
    ) -> str | Path:
        requested = str(scale or self.scale).lower()
        if requested not in {"normal", "high", "ultra"}:
            requested = "high"
        escaped = await asyncio.to_thread(self._escape_jinja, html)
        _assert_render_payload_within_budget(
            escaped, self._options(width, image_type, quality, requested)
        )
        direct_attempted = False
        if self.prefer_direct and self.fallback is not None:
            direct_attempted = True
            direct_kwargs: dict[str, Any] = {
                "width": width,
                "image_type": image_type,
                "quality": quality,
                "scale": requested,
            }
            if private:
                direct_kwargs["private"] = True
            try:
                direct_result = await self.fallback.render(escaped, **direct_kwargs)
                if direct_result:
                    return direct_result
            except Exception as exc:  # noqa: BLE001 - fall back to built-in html_render
                if self.render_func is None:
                    raise
                last_error = exc
                logger.warning(
                    "[bdon] direct t2i render failed, falling back to AstrBot html_render: %s",
                    exc,
                )
        if self.render_func is None:
            if self.fallback is None:
                raise RenderError(
                    "当前 AstrBot 版本不支持内置 html_render，且未配置回退渲染服务"
                )
            fallback_kwargs: dict[str, Any] = {
                "width": width,
                "image_type": image_type,
                "quality": quality,
                "scale": requested,
            }
            if private:
                fallback_kwargs["private"] = True
            return await self.fallback.render(escaped, **fallback_kwargs)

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
                if result and self.output_dir is not None:
                    if image_type.lower() == "webp":
                        result = await asyncio.to_thread(
                            self._finish_webp, result, quality, private=private
                        )
                    elif private:
                        result = await asyncio.to_thread(
                            self._finish_private_capture, result
                        )
                    elif not await asyncio.to_thread(_verified_image, Path(result)):
                        # AstrBot can save a non-2xx response body with a .jpg
                        # suffix. It is not a successful screenshot.
                        raise RenderError("AstrBot 内置生图没有返回可用图片")
            except Exception as exc:  # noqa: BLE001 - classified below
                timed_out = isinstance(exc, TimeoutError) or type(
                    exc
                ).__name__.endswith("TimeoutError")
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
                        raise RenderError("AstrBot 内置生图超时") from exc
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

        if self.fallback is not None and not direct_attempted:
            # Keep the requested scale: the fallback used to pin "normal", so a
            # page could change resolution just because the primary backend
            # failed (R-09).
            fallback_kwargs: dict[str, Any] = {
                "width": width,
                "image_type": image_type,
                "quality": quality,
                "scale": requested,
            }
            if private:
                fallback_kwargs["private"] = True
            return await self.fallback.render(escaped, **fallback_kwargs)
        raise RenderError("AstrBot 内置生图失败") from last_error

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
        self._font_face: _FontAsset | None = None  # explicit override only
        self._font_disabled = False
        self._font_files: dict[Path, tuple[tuple[int, ...], _FontAsset | None]] = {}
        self._font_lock = threading.Lock()
        self._missing_font_warned = False
        self.cache = RenderCache()
        self.metrics = RenderMetrics()
        self.version_provider: Callable[[dict[str, Any]], str | int] | None = None

    def metrics_text(self) -> str:
        return self.metrics.prometheus(*self.cache.counts())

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
        # to regenerate res/noto-subset.b64.txt and res/noto-ai.b64.txt.
        logger.warning(
            "[bdon] embedded font payload not found under %s; pages will "
            "fall back to system fonts and may show missing glyphs",
            self._font_package_dir,
        )

    @property
    def font_face(self) -> str:
        return self.font_face_for(None)

    @font_face.setter
    def font_face(self, value: str | None) -> None:
        with self._font_lock:
            self._font_disabled = value == ""
            self._font_face = _font_asset(value) if value else None

    def font_face_for(self, region: str | None, template_name: str | None = None) -> str:
        """Per-region font when present, otherwise the shared bundled face.

        Model-generated story-summary pages prefer the broader ``noto-ai`` face
        and fall back to the normal regional/default subset.
        """
        asset = self._font_for(region, template_name)
        return asset.payload if asset else ""

    def _font_for(self, region: str | None, template_name: str | None = None) -> _FontAsset | None:
        with self._font_lock:
            if self._font_disabled or self._font_face is not None:
                return self._font_face
            names: list[str] = []
            if template_name in AI_FONT_TEMPLATES:
                names.append(AI_FONT_B64_FILE)
            names.append(FONT_B64_FILE)
            if region in REGIONS:
                names.insert(
                    len(names) - 1 if template_name in AI_FONT_TEMPLATES else 0,
                    f"noto-subset.{region}.b64.txt",
                )
            for name in names:
                for base in (
                    self._font_package_dir.parent / "res",
                    self._font_package_dir / "res",
                ):
                    path = base / name
                    signature = _file_signature(path)
                    if signature is None:
                        self._font_files.pop(path, None)
                        continue
                    cached = self._font_files.get(path)
                    if cached is None or cached[0] != signature:
                        try:
                            payload = path.read_text(encoding="ascii").strip()
                        except (OSError, UnicodeError):
                            continue
                        asset = _font_asset(
                            payload,
                            static_fallback_weight="400" if name == AI_FONT_B64_FILE else None,
                        )
                        if asset is None:
                            logger.warning(
                                "[bdon] unreadable font subset %s; static subsets require fontTools and Brotli",
                                name,
                            )
                        self._font_files[path] = (signature, asset)
                    else:
                        asset = cached[1]
                    if asset is not None:
                        self._missing_font_warned = False
                        return asset
            if not self._missing_font_warned:
                self._warn_missing_font()
                self._missing_font_warned = True
            return None

    def _cache_key(
        self,
        template_name: str,
        context: dict[str, Any],
        width: int,
        image_type: str,
        quality: int,
        scale: str | None,
        asset_versions: tuple[str, str],
    ) -> str | None:
        try:
            canonical = _canonical_context(context)
            version = self.version_provider(context) if self.version_provider else ""
        except (TypeError, ValueError, RecursionError):
            return None
        key = _json_key(
            (
                template_name,
                width,
                image_type.lower(),
                quality,
                scale,
                asset_versions,
                version,
                canonical,
            )
        )
        return hashlib.blake2b(key.encode("ascii"), digest_size=32).hexdigest()

    def _prepare_render(
        self,
        template_name: str,
        context: dict[str, Any],
        width: int,
        image_type: str,
        quality: int,
        scale: str | None,
        ttl: float,
    ) -> tuple[tuple[_FontAsset | None, IconSnapshot], str | None, Path | None]:
        font = self._font_for(getattr(context.get("region"), "key", None), template_name)
        icons = icon_snapshot()
        assets = (font, icons)
        key = None
        if math.isfinite(ttl) and ttl > 0:
            key = self._cache_key(
                template_name,
                context,
                width,
                image_type,
                quality,
                scale,
                (font.version if font else "", icons.version),
            )
        return assets, key, self.cache.get(key) if key is not None else None

    def _cache_result(self, key: str, result: str | Path, ttl: float) -> None:
        path = Path(result)
        signature = _cacheable_image(path, self.cache.max_bytes)
        if signature is not None:
            self.cache.put(key, path, ttl, signature[0])

    async def close(self) -> None:
        self._font_face = None
        self._font_files.clear()
        self.version_provider = None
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

    def html(
        self,
        template_name: str,
        context: dict[str, Any],
        *,
        assets: tuple[_FontAsset | None, IconSnapshot] | None = None,
    ) -> str:
        if template_name == "story_summary.html":
            context = bounded_story_summary_context(context)
        template = self.env.get_template(template_name)
        if assets is None:
            return template.render(**context)
        font, icons = assets
        with use_icon_snapshot(icons):
            html = _inject_icons(template.render(**context))
        return _inject_font_face(html, font.payload, font.weight) if font else html

    async def render(
        self,
        template_name: str,
        context: dict[str, Any],
        width: int = 1080,
        image_type: str = "png",
        quality: int = 90,
        scale: str | None = None,
        cache_ttl: float | None = None,
        *,
        private: bool = False,
    ) -> str | Path:
        started = time.perf_counter()
        try:
            result = await self._render(
                template_name, context, width, image_type, quality, scale, cache_ttl,
                private=private,
            )
        except Exception:
            self.metrics.observe(False, time.perf_counter() - started)
            raise
        self.metrics.observe(True, time.perf_counter() - started)
        return result

    async def _render(
        self,
        template_name: str,
        context: dict[str, Any],
        width: int,
        image_type: str,
        quality: int,
        scale: str | None,
        cache_ttl: float | None,
        *,
        private: bool = False,
    ) -> str | Path:
        ttl = (
            RENDER_CACHE_TTL.get(template_name, 0.0)
            if cache_ttl is None
            else float(cache_ttl)
        )
        if private:
            ttl = 0.0
        assets, key, hit = await asyncio.to_thread(
            self._prepare_render,
            template_name,
            context,
            width,
            image_type,
            quality,
            scale,
            ttl,
        )
        if hit is not None:
            return hit
        # Use the same resource snapshot for Jinja/injection and the cache key.
        html = await asyncio.to_thread(self.html, template_name, context, assets=assets)
        render_kwargs: dict[str, Any] = {
            "width": width,
            "image_type": image_type,
            "quality": quality,
            "scale": scale,
        }
        if private:
            render_kwargs["private"] = True
        result = await self.service.render(html, **render_kwargs)
        if not result:
            raise RenderError("渲染服务没有返回图片")
        if key is not None and isinstance(result, (str, Path)):
            await asyncio.to_thread(self._cache_result, key, result, ttl)
        return result
