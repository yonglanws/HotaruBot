"""AstrBot plugin: BanG Dream! Our Notes song / chart / card / support / stamp / comic / event / gacha queries."""

from __future__ import annotations

import asyncio
import hashlib
import os
import random
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import aiohttp
from astrbot.api import logger

try:
    from astrbot.api import AstrBotConfig
except ImportError:  # older AstrBot releases type the config as a plain dict
    AstrBotConfig = dict  # type: ignore[misc,assignment]

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star

from .bdon import aliases as _bdon_aliases
from .bdon import icons as _bdon_icons
from .bdon.assets import AssetBuilder, is_public_http_url
from .bdon.chart import ChartError, Score, load_score
from .bdon.chartsheet import build_sheet, song_chart_metrics
from .bdon.constants import (
    ART_COMMANDS,
    BROWSE_KINDS,
    BROWSE_LIMIT,
    CHART_DIFFICULTY_WORDS,
    COMMAND_ALIASES,
    DEFAULT_ASSET_BASE,
    DEFAULT_DATA_SOURCES,
    DETAIL_WIDTH,
    DIFFICULTIES,
    DIFFICULTY_NAMES,
    EVENT_WIDTH,
    GACHA_SEARCH_LIMIT,
    KIND_COMMANDS,
    KIND_LABELS,
    LIST_JPEG_QUALITY,
    LIST_PAGE_SIZE,
    LIST_SCALE,
    LIST_WIDTH,
    PLUGIN_NAME,
    REGION_ALIASES,
    REGIONS,
    SCRIPT_LABELS,
    STAMP_LIST_WIDTH,
    SYNC_COMMANDS,
    list_columns,
    resolve_region,
)
from .bdon.gacha import (
    GachaStateStore,
    default_gacha,
    parse_sim_args,
    perform_draw,
)
from .bdon.masterdata import MasterDataManager
from .bdon.models import catalog_stats
from .bdon.render import AstrBotRenderService, PageRenderer, RenderError, RenderService
from .bdon.search import Resolved, resolve

KIND_ACCENTS = {
    "song": "#4C9DF0",
    "card": "#B86BD8",
    "support": "#3DBFA0",
    "stamp": "#D9A441",
    "comic": "#FF8899",
    "chart": "#3E53A8",
    "event": "#E05A7A",
    "event_list": "#E05A7A",
    "catalog": "#0072C2",
    "gacha": "#B86BD8",
    "help": "#4C9DF0",
}

CATALOG_SUBKINDS = {
    "歌": "song",
    "曲": "song",
    "歌曲": "song",
    "曲目": "song",
    "song": "song",
    "music": "song",
    "卡": "card",
    "卡牌": "card",
    "卡面": "card",
    "成员": "card",
    "成員": "card",
    "成员卡": "card",
    "成員卡": "card",
    "card": "card",
    "支援": "support",
    "支援卡": "support",
    "支援卡面": "support",
    "snap": "support",
    "scard": "support",
    "贴纸": "stamp",
    "貼紙": "stamp",
    "贴图": "stamp",
    "貼圖": "stamp",
    "表情": "stamp",
    "表情包": "stamp",
    "漫画": "comic",
    "漫畫": "comic",
    "四格": "comic",
    "四格漫画": "comic",
    "四格漫畫": "comic",
    "活动": "event",
    "活動": "event",
    "活动一览": "event",
    "活動一覽": "event",
    "活动列表": "event",
    "活動列表": "event",
    "event": "event",
    "卡池": "gacha",
    "招募": "gacha",
    "转蛋": "gacha",
    "轉蛋": "gacha",
    "扭蛋": "gacha",
    "gacha": "gacha",
}


def _build_command_pattern() -> re.Pattern[str]:
    commands = sorted(
        list(COMMAND_ALIASES) + list(ART_COMMANDS) + list(SYNC_COMMANDS),
        key=len,
        reverse=True,
    )
    regions = sorted(REGION_ALIASES, key=len, reverse=True)
    command_parts = [
        rf"{re.escape(word)}(?![A-Za-z0-9_])"
        if word[-1].isascii() and word[-1].isalnum()
        else re.escape(word)
        for word in commands
    ]
    command_words = "|".join(command_parts)
    region_words = "|".join(re.escape(word) for word in regions)
    return re.compile(
        rf"(?i)^[/／!！]?\s*(?:(?P<region>{region_words})\s*)?"
        rf"(?P<cmd>{command_words})(?P<args>[\s\S]*)$",
        re.IGNORECASE,
    )


COMMAND_RE = _build_command_pattern()


def _data_dir(plugin_name: str) -> Path:
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_data_path

        return Path(get_astrbot_data_path()) / "plugin_data" / plugin_name
    except Exception:  # noqa: BLE001 - older AstrBot layouts
        try:
            from astrbot.api.star import StarTools

            return Path(StarTools.get_data_dir(plugin_name))
        except Exception:  # noqa: BLE001 - direct/test invocation
            return Path(__file__).resolve().parent / "data"


def _display_prefix(prefix: str | None) -> str:
    """The prefix shown in command hints.

    cn is the default, so hints omit it; every other region keeps its prefix and
    a trailing space (``jp查卡`` -> ``jp 查卡``).
    """
    value = (prefix or "").strip().lower()
    if not value or value == "cn":
        return ""
    return f"{value} "


def _discard(path: Path) -> None:
    """Removes a superseded cache file, ignoring races with another request."""
    try:
        path.unlink()
    except OSError:
        pass


def _is_nonempty_file(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _read_nonempty_bytes(path: Path) -> bytes | None:
    try:
        if path.is_file() and path.stat().st_size > 0:
            return path.read_bytes()
    except OSError:
        return None
    return None


def _write_bytes_atomic(path: Path, data: bytes) -> bool:
    temporary = path.with_suffix(path.suffix + ".part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_bytes(data)
        os.replace(temporary, path)
        return True
    except OSError:
        _discard(temporary)
        return False


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class BdonPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        self.config = config or {}
        self.plugin_name = PLUGIN_NAME
        self.data_dir = _data_dir(self.plugin_name)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.image_dir = self.data_dir / "images"
        self.image_dir.mkdir(parents=True, exist_ok=True)
        # Score JSON files are tiny and never change once published, so they are
        # cached separately from the (size-limited) image cache.
        self.chart_dir = self.data_dir / "charts"
        self.chart_dir.mkdir(parents=True, exist_ok=True)
        # Simulated pull counters survive a restart; the file is tiny and only
        # written after a draw or a reset.
        self.gacha_store = GachaStateStore(self.data_dir / "gacha_state.json")

        sources = self.config.get("data_source_bases") or list(DEFAULT_DATA_SOURCES)
        if not isinstance(sources, list):
            sources = list(DEFAULT_DATA_SOURCES)
        self.manager = MasterDataManager(
            data_dir=self.data_dir,
            asset_base=str(self.config.get("asset_base") or DEFAULT_ASSET_BASE),
            sources=[str(source) for source in sources if str(source).strip()],
            timeout=_as_int(self.config.get("sync_timeout"), 60),
        )
        render_endpoint = str(self.config.get("render_endpoint") or "").strip()
        fallback_service = None
        if render_endpoint:
            fallback_service = RenderService(
                endpoint=render_endpoint,
                output_dir=self.data_dir / "renders",
                timeout=_as_int(self.config.get("render_timeout"), 120),
                keep_files=200,
            )
        # Primary backend: AstrBot's own html_render, which forwards to the t2i
        # endpoint configured in AstrBot (t2i_endpoint).
        self.renderer = PageRenderer(
            Path(__file__).resolve().parent / "bdon" / "templates",
            AstrBotRenderService(
                getattr(self, "html_render", None),
                fallback=fallback_service,
                timeout=_as_int(self.config.get("render_timeout"), 120),
            ),
        )
        self._startup_task: asyncio.Task[Any] | None = None
        self._poll_task: asyncio.Task[Any] | None = None
        self._daily_task: asyncio.Task[Any] | None = None
        self._http_session: aiohttp.ClientSession | None = None
        import weakref
        self._download_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._startup_sync_delay_range: tuple[float, float] = (20.0, 45.0)

    def _get_http_session(self) -> aiohttp.ClientSession:
        if self._http_session is None or self._http_session.closed:
            default_timeout = _as_int(self.config.get("image_timeout"), 120)
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0 Safari/537.36"
                ),
                "Accept": "image/webp,image/png,image/jpeg,image/*;q=0.8",
                "Referer": "https://bdon.moe/",
            }
            self._http_session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=24, ttl_dns_cache=300),
                timeout=aiohttp.ClientTimeout(total=default_timeout),
                headers=headers,
            )
        return self._http_session

    def _download_lock(self, key: str) -> asyncio.Lock:
        lock = self._download_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._download_locks[key] = lock
        return lock

    def _clear_chart_cache_sync(self) -> int:
        removed = 0
        try:
            for path in self.chart_dir.glob("*.json"):
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    continue
        except OSError:
            return 0
        return removed

    async def _clear_chart_cache(self) -> int:
        return await asyncio.to_thread(self._clear_chart_cache_sync)

    # -- lifecycle -------------------------------------------------------------
    async def initialize(self) -> None:
        auto_sync = bool(self.config.get("auto_sync", True))
        sync_on_startup = bool(self.config.get("sync_on_startup", True))
        if auto_sync and sync_on_startup:
            self._startup_task = asyncio.create_task(self._startup_sync())
        interval_minutes = max(
            0, _as_int(self.config.get("sync_check_interval_minutes"), 30)
        )
        if auto_sync and interval_minutes > 0:
            self._poll_task = asyncio.create_task(
                self._change_poll_loop(interval_minutes)
            )
        if auto_sync:
            self._daily_task = asyncio.create_task(
                self.manager.daily_loop(
                    lambda: list(REGIONS),
                    hour=_as_int(self.config.get("sync_hour"), 4),
                    minute=30,
                )
            )
        logger.info("[bdon] initialized; default region cn (simplified)")

    async def terminate(self) -> None:
        tasks = [
            task
            for task in (self._startup_task, self._poll_task, self._daily_task)
            if task and not task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._startup_task = None
        self._poll_task = None
        self._daily_task = None
        self._download_locks.clear()
        if self._http_session is not None and not self._http_session.closed:
            await self._http_session.close()
        self._http_session = None
        aclose_manager = getattr(self.manager, "aclose", None)
        if callable(aclose_manager):
            await aclose_manager()
        else:
            close_manager = getattr(self.manager, "close", None)
            if callable(close_manager):
                result = close_manager()
                if asyncio.iscoroutine(result):
                    await result
            else:
                self.manager.invalidate()
        close_renderer = getattr(self.renderer, "close", None)
        if callable(close_renderer):
            result = close_renderer()
            if asyncio.iscoroutine(result):
                await result
        _bdon_aliases.clear_cache()
        _bdon_icons.clear_cache()
        logger.info("[bdon] terminated; tasks cancelled and caches cleared")

    async def _run_change_check(self) -> dict[str, Any]:
        summary = await self.manager.check_and_sync_changes(
            list(REGIONS), force=False, parallel=True
        )
        if summary.get("resource_changed_regions"):
            removed = await self._clear_chart_cache()
            if removed:
                logger.info(
                    "[bdon] cleared %d cached chart file(s) after resource_version change (%s)",
                    removed,
                    ",".join(summary["resource_changed_regions"]),
                )
        return summary

    async def _startup_sync(self) -> None:
        low, high = self._startup_sync_delay_range
        delay = random.uniform(low, high) if high > low else max(0.0, low)
        if delay > 0:
            await asyncio.sleep(delay)
        # Always check every server: the manifest/commit probe is cheap and an
        # unchanged tree skips the download, so this keeps jp/kr/en current even
        # when the admin only ever queries the default server.
        fresh = not any(self.manager.has_required_data(key) for key in REGIONS)
        if fresh:
            logger.info("[bdon] first run: syncing all servers")
        try:
            await self._run_change_check()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - startup must not crash the bot
            logger.exception("[bdon] startup sync failed")

    async def _change_poll_loop(
        self,
        interval_minutes: int,
        sleep: Any = asyncio.sleep,
    ) -> None:
        base_seconds = max(60.0, float(interval_minutes) * 60.0)
        while True:
            jitter = random.uniform(-15.0, 15.0)
            await sleep(max(30.0, base_seconds + jitter))
            try:
                summary = await self._run_change_check()
                changed = summary.get("changed_regions") or []
                if changed:
                    logger.info(
                        "[bdon] periodic sync updated regions: %s",
                        ",".join(changed),
                    )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the polling loop must survive
                logger.exception("[bdon] periodic change check failed")

    # -- command entry ---------------------------------------------------------
    @filter.regex(COMMAND_RE.pattern)
    async def on_bdon_message(self, event: AstrMessageEvent):
        text = event.get_message_str().strip()
        match = COMMAND_RE.match(text)
        if not match:
            return
        raw_command = match.group("cmd") or ""
        region_prefix = (match.group("region") or "").strip()
        args = (match.group("args") or "").strip()

        if raw_command.lower() in {word.lower() for word in SYNC_COMMANDS}:
            event.stop_event()
            async for result in self._handle_sync(event):
                yield result
            return

        kind = COMMAND_ALIASES.get(raw_command) or COMMAND_ALIASES.get(
            raw_command.lower()
        )
        art_kind = ART_COMMANDS.get(raw_command.lower())
        if kind is None and art_kind is None:
            return
        # A bare "图鉴" is too easy to collide with other plugins; require a
        # region prefix for it.
        if not region_prefix and raw_command.lower() in {
            "图鉴",
            "圖鑑",
        }:
            return

        region, script = resolve_region(region_prefix)
        event.stop_event()

        # The help page describes every command and the region prefixes; it
        # needs no MasterData, so it renders even before the first sync.
        if kind == "help":
            try:
                path = await self._render_help(region, script, region_prefix)
            except RenderError as exc:
                logger.warning("[bdon] help render failed: %s", exc)
                yield event.plain_result(f"帮助页渲染失败：{exc}")
                return
            except Exception as exc:  # noqa: BLE001
                logger.exception("[bdon] help render failed")
                yield event.plain_result(f"帮助页渲染失败：{exc}")
                return
            yield event.image_result(str(path))
            return

        if art_kind is not None:
            async for result in self._handle_art(
                event, region, script, region_prefix, art_kind, args
            ):
                yield result
            return

        profile = REGIONS[region]
        if not self.manager.has_required_data(region):
            yield event.plain_result(
                f"首次查询{profile.label}，正在同步 MasterData，请稍候…"
            )
        try:
            dataset = await self.manager.get_dataset(region, script)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[bdon] masterdata unavailable for %s", region)
            yield event.plain_result(
                f"{profile.label} 数据暂不可用：{exc}\n请稍后重试，或让管理员发送「同步数据」。"
            )
            return

        if kind == "chart":
            async for result in self._handle_chart(
                event, region, script, region_prefix, dataset, args
            ):
                yield result
            return

        if kind == "jacket":
            async for result in self._handle_jacket(
                event, region, script, region_prefix, dataset, args
            ):
                yield result
            return

        if kind in {"gacha", "gacha_sim", "gacha_reset"}:
            try:
                async for result in self._handle_gacha(
                    event,
                    region,
                    script,
                    region_prefix,
                    dataset,
                    kind,
                    raw_command,
                    args,
                ):
                    yield result
            except RenderError as exc:
                logger.warning("[bdon] gacha render failed: %s", exc)
                yield event.plain_result(f"图片渲染失败：{exc}")
            except Exception as exc:  # noqa: BLE001
                logger.exception("[bdon] gacha command failed")
                yield event.plain_result(f"卡池操作失败：{exc}")
            return

        try:
            if kind == "event_list":
                path = await self._render_event_list(
                    region, script, region_prefix, dataset
                )
            elif kind == "catalog":
                subkind_key = unicodedata.normalize("NFKC", args or "").strip().lower()
                subkind = CATALOG_SUBKINDS.get(subkind_key)
                if subkind == "event":
                    path = await self._render_event_list(
                        region, script, region_prefix, dataset, "图鉴"
                    )
                elif subkind == "gacha":
                    try:
                        async for result in self._handle_gacha(
                            event,
                            region,
                            script,
                            region_prefix,
                            dataset,
                            "gacha_list",
                            raw_command,
                            args,
                        ):
                            yield result
                    except RenderError as exc:
                        logger.warning("[bdon] gacha catalog render failed: %s", exc)
                        yield event.plain_result(f"图片渲染失败：{exc}")
                    except Exception as exc:  # noqa: BLE001
                        logger.exception("[bdon] gacha catalog failed")
                        yield event.plain_result(f"卡池图鉴查询失败：{exc}")
                    return
                elif subkind:
                    path = await self._render_query(
                        region, script, region_prefix, dataset, subkind, ""
                    )
                else:
                    path = await self._render_catalog(
                        region, script, region_prefix, dataset
                    )
            else:
                path = await self._render_query(
                    region, script, region_prefix, dataset, kind, args
                )
        except RenderError as exc:
            logger.warning("[bdon] render failed: %s", exc)
            yield event.plain_result(f"图片渲染失败：{exc}")
            return
        except Exception as exc:  # noqa: BLE001
            logger.exception("[bdon] query failed")
            yield event.plain_result(f"查询失败：{exc}")
            return
        yield event.image_result(str(path))

    # -- sync ------------------------------------------------------------------
    async def _handle_sync(self, event: AstrMessageEvent):
        if not event.is_admin():
            yield event.plain_result("只有管理员可以同步 MasterData。")
            return
        # A manual sync always covers every server: an admin asking for a refresh
        # means "make sure everything is up to date", not "refresh the default".
        regions = list(REGIONS)
        yield event.plain_result(
            f"开始同步 {len(regions)} 个区服的数据："
            + "、".join(REGIONS[key].label for key in regions)
        )
        summary = await self.manager.check_and_sync_changes(
            regions, force=True, parallel=True
        )
        results = summary.get("results", {})
        if any(ok for ok, _ in results.values()):
            await self._clear_chart_cache()
        lines = []
        for key, (ok, message) in results.items():
            lines.append(f"{'✓' if ok else '✗'} {REGIONS[key].label}：{message}")
        yield event.plain_result("同步完成\n" + "\n".join(lines))

    # -- 2D chart preview ------------------------------------------------------
    @staticmethod
    def _parse_chart_args(args: str) -> tuple[str, str | None]:
        """Splits ``[歌曲名/ID] [难度]`` into ``(query, difficulty)``.

        Difficulty words are EZ/NM/HD/EX (and Chinese equivalents); bare digits
        name the song, so ``查谱面 3`` is song #3. Explicit ``#ID`` always names
        the song even when paired with a difficulty digit (``查谱面 #15 4``), and
        a second bare digit after the song ID reads as the difficulty number
        (``查谱面 1 4`` = song 1, expert).
        """
        tokens = [
            token
            for token in re.split(r"\s+", unicodedata.normalize("NFKC", args or "").strip())
            if token
        ]
        difficulty: str | None = None
        names: list[str] = []
        explicit_ids: list[str] = []
        bare_digits: list[str] = []
        for token in tokens:
            stripped = token.lstrip("#＃")
            if stripped != token and stripped.isdigit():
                explicit_ids.append(stripped)
                continue
            if token.isdigit():
                bare_digits.append(token)
                continue
            key = CHART_DIFFICULTY_WORDS.get(token.lower())
            if key:
                difficulty = key
            elif stripped:
                names.append(stripped)
        if explicit_ids:
            if difficulty is None and bare_digits:
                difficulty = CHART_DIFFICULTY_WORDS.get(bare_digits[0])
            query_parts = names + explicit_ids[:1]
        else:
            if difficulty is None and len(bare_digits) >= 2:
                difficulty = CHART_DIFFICULTY_WORDS.get(bare_digits[1])
            query_parts = names + bare_digits[:1]
        return " ".join(query_parts), difficulty

    async def _handle_chart(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        args: str,
    ):
        """``查谱面``: renders one difficulty's chart as a 2D sheet image."""
        prefix = _display_prefix(region_prefix)
        query, difficulty_key = self._parse_chart_args(args)
        if not query:
            yield event.plain_result(
                f"用法：{prefix}查谱面 歌曲名/ID [EZ|NM|HD|EX 或 1-4]（默认 EX，"
                f"例如 {prefix}查谱面 迷星叫 ex 或 {prefix}查谱面 1 hd）。"
            )
            return

        songs = dataset.items_for("song")
        resolved = resolve(songs, query, page_size=LIST_PAGE_SIZE, kind="song")
        song = None
        if resolved.mode == "detail" and resolved.item is not None:
            song = resolved.item
        elif resolved.items:
            if resolved.total > 1:
                shown = resolved.items[:10]
                listing = "、".join(
                    f"{item.title_for_search} #{item.display_id}" for item in shown
                )
                more = f"……共 {resolved.total} 首" if resolved.total > len(shown) else ""
                yield event.plain_result(
                    f"匹配到 {resolved.total} 首歌：{listing}{more}\n"
                    f"请用更准确的名字或 ID，例如 {prefix}查谱面 {shown[0].display_id} ex；"
                    f"也可发送「{prefix}查歌 {query}」查看列表。"
                )
                return
            song = resolved.items[0]
        if song is None:
            yield event.plain_result(
                f"没有找到匹配「{query}」的歌曲，可尝试歌曲 ID、别名或发送「{prefix}查歌」浏览曲库。"
            )
            return

        difficulties = {d.key: d for d in song.difficulties if d.chart_key}
        if not difficulties:
            yield event.plain_result(
                f"「{song.title_for_search}」#{song.display_id} 暂无谱面数据。"
            )
            return
        wanted = difficulty_key or "expert"
        if wanted not in difficulties:
            wanted = next(
                key for key, _, _, _ in reversed(DIFFICULTIES) if key in difficulties
            )
        difficulty = difficulties[wanted]

        try:
            score = await self._load_chart_score(region, script, difficulty.chart_key)
        except ChartError as exc:
            logger.warning("[bdon] chart parse failed for %s: %s", difficulty.chart_key, exc)
            yield event.plain_result(f"谱面文件无法解析：{exc}")
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bdon] chart download failed for %s: %s", difficulty.chart_key, exc)
            yield event.plain_result(f"谱面文件下载失败：{exc}\n请稍后重试。")
            return
        if not score.notes:
            yield event.plain_result(
                f"「{song.title_for_search}」{difficulty.label} "
                f"#{song.display_id} 的谱面数据还没有发布。"
            )
            return

        credits = []
        if song.lyricist:
            credits.append(f"作词 {song.lyricist}")
        if song.composer:
            credits.append(f"作曲 {song.composer}")
        if song.arranger:
            credits.append(f"编曲 {song.arranger}")
        # The sheet's width follows its column count (fixed height, wide image);
        # the header stays on its usual 1080 px block at the top-left.
        try:
            sheet = build_sheet(score)
            context = self._base_context(
                region,
                script,
                region_prefix,
                KIND_COMMANDS["chart"],
                difficulty.color,
                page_width=sheet["page_width"],
            )
            context.update(
                song=song,
                difficulty=difficulty,
                difficulty_name=DIFFICULTY_NAMES.get(difficulty.key, difficulty.label),
                sheet=sheet,
                prefix=prefix,
                credit_line=" · ".join(credits),
            )
            path = await self.renderer.render(
                "chart_preview.html",
                context,
                width=sheet["page_width"],
                image_type="jpeg",
                quality=LIST_JPEG_QUALITY,
                scale=LIST_SCALE,
            )
        except ChartError as exc:
            logger.warning("[bdon] chart sheet build failed for %s: %s", difficulty.chart_key, exc)
            yield event.plain_result(f"谱面排版失败：{exc}")
            return
        except RenderError as exc:
            logger.warning("[bdon] chart render failed: %s", exc)
            yield event.plain_result(f"图片渲染失败：{exc}")
            return
        except Exception as exc:  # noqa: BLE001
            logger.exception("[bdon] chart render failed")
            yield event.plain_result(f"谱面渲染失败：{exc}")
            return
        yield event.image_result(str(path))

    async def _load_chart_score(
        self,
        region: str,
        script: str,
        chart_key: str,
        timeout: int | None = None,
    ) -> Score:
        """Downloads (once) and parses the score JSON for one difficulty."""
        builder = AssetBuilder(self.manager.asset_base, REGIONS[region], script)
        label = f"{chart_key.rsplit('/', 1)[-1]}.json"
        path = f"Live/MusicScore/{chart_key}"
        urls = [url for url in (builder.url(path, label), builder.alternate(path, label)) if url]
        failures = []
        for url in urls:
            data = await self._fetch_chart_json(url, timeout=timeout)
            if data is None:
                failures.append(url)
                continue
            return load_score(data)
        raise RenderError(f"谱面服务没有返回数据（尝试 {len(failures)} 个地址）")

    async def _fetch_chart_json(
        self, url: str, timeout: int | None = None
    ) -> bytes | None:
        if not is_public_http_url(url):
            logger.warning("[bdon] refusing non-public chart URL: %s", url)
            return None
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
        cached = self.chart_dir / f"{digest}.json"
        async with self._download_lock(f"chart:{digest}"):
            existing = await asyncio.to_thread(_read_nonempty_bytes, cached)
            if existing is not None:
                return existing
            data = await self._download_image(url, timeout=timeout)
            if not data:
                return None
            await asyncio.to_thread(_write_bytes_atomic, cached, data)
            return data

    async def _song_metrics(
        self, song: Any, region: str, script: str, dataset: Any = None
    ) -> dict[str, Any] | None:
        """BPM / duration / density / skill coverage / gekisou timing from the hardest chart."""
        difficulty = next(
            (entry for entry in reversed(song.difficulties) if entry.chart_key), None
        )
        if difficulty is None:
            return None
        try:
            # Song details should stay quick: a slow mirror only costs the
            # extra metrics, never the page.
            score = await self._load_chart_score(
                region, script, difficulty.chart_key, timeout=15
            )
        except Exception as exc:  # noqa: BLE001 - optional data
            logger.info("[bdon] chart metrics unavailable for %s: %s", song.id, exc)
            return None
        return song_chart_metrics(
            song,
            difficulty,
            score,
            perfect_timings=getattr(dataset, "perfect_timings", None),
            just_types=getattr(dataset, "just_types", None),
        )

    # -- jacket art ------------------------------------------------------------
    async def _handle_jacket(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        args: str,
    ):
        """``查曲绘``: one hit sends the song's jacket, several the song list."""
        prefix = _display_prefix(region_prefix)
        query = unicodedata.normalize("NFKC", args).strip().lstrip("#＃").strip()
        if not query:
            sample = dataset.songs[0].display_id if dataset.songs else 1
            yield event.plain_result(
                f"用法：{prefix}查曲绘 歌曲名/ID（例如 {prefix}查曲绘 {sample}）。"
                "匹配唯一结果时直接发送曲绘原图，多个结果时返回歌曲列表。"
            )
            return

        if query.isdigit():
            song = next(
                (
                    entry
                    for entry in dataset.songs
                    if str(entry.id) == query or str(entry.display_id) == query
                ),
                None,
            )
            if song is None:
                yield event.plain_result(
                    f"没有找到 ID 为 {query} 的歌曲，可发送「{prefix}查歌」确认编号。"
                )
                return
        else:
            resolved = resolve(
                dataset.songs, query, page_size=LIST_PAGE_SIZE, kind="song"
            )
            if resolved.mode == "detail" and resolved.item is not None:
                song = resolved.item
            elif resolved.items:
                # Several songs share the keyword and the song list already
                # shows every jacket, so let the user pick from it.
                try:
                    path = await self._render_query(
                        region, script, region_prefix, dataset, "song", args
                    )
                except RenderError as exc:
                    logger.warning("[bdon] jacket list render failed: %s", exc)
                    yield event.plain_result(f"图片渲染失败：{exc}")
                    return
                except Exception as exc:  # noqa: BLE001
                    logger.exception("[bdon] jacket list render failed")
                    yield event.plain_result(f"曲绘列表渲染失败：{exc}")
                    return
                yield event.image_result(str(path))
                return
            else:
                yield event.plain_result(
                    f"没有找到匹配「{query}」的歌曲，可尝试歌曲 ID、别名或发送「{prefix}查歌」浏览。"
                )
                return

        path = await self._fetch_image(song.jacket_url)
        if path is None and song.jacket_fallback:
            path = await self._fetch_image(song.jacket_fallback)
        if path is not None:
            yield event.image_result(str(path))
        elif song.jacket_url or song.jacket_fallback:
            # Let the adapter fetch the asset itself rather than showing nothing.
            yield event.image_result(song.jacket_url or song.jacket_fallback)
        else:
            yield event.plain_result(
                f"「{song.title_for_search}」#{song.display_id} 暂无曲绘。"
            )

    # -- 卡池 ------------------------------------------------------------------
    @staticmethod
    def _gacha_user(event: AstrMessageEvent) -> str:
        """The sender key for the pull counters; one bucket per user."""
        getter = getattr(event, "get_sender_id", None)
        if callable(getter):
            try:
                value = getter()
                if value:
                    return str(value)
            except Exception:  # noqa: BLE001 - older event implementations
                pass
        return "default"

    @staticmethod
    def _gacha_candidates_text(
        resolved: Resolved, command: str, example_suffix: str = ""
    ) -> str:
        """Plain-text candidate list; a growing pool table never becomes an image."""
        order = {"ongoing": 0, "permanent": 1, "upcoming": 2, "ended": 3}
        candidates = sorted(
            resolved.items,
            key=lambda gacha: (order.get(gacha.status, 4), -gacha.id),
        )
        shown = candidates[:10]
        lines = [
            (
                f"匹配到多个卡池（共 {resolved.total} 个），"
                "请用更准确的名字、Pick Up 角色名或卡池 ID："
            )
        ]
        for gacha in shown:
            if gacha.status == "permanent":
                state = "常驻开放"
            else:
                state = f"{gacha.status_label} · {gacha.period_label}"
            lines.append(f"· {gacha.name} #{gacha.id} · {state}")
        if resolved.total > len(shown):
            lines.append(f"……共 {resolved.total} 个")
        lines.append(f"例如：{command} {shown[0].id}{example_suffix}")
        return "\n".join(lines)

    @staticmethod
    def _gacha_by_query(
        gachas: list[Any],
        query: str,
        command: str = "模拟抽卡",
        example_suffix: str = " 10",
        prefix: str = "",
    ) -> tuple[Any | None, str]:
        """One pool for a simulation/reset, or a message when ambiguous."""
        if not query:
            gacha = default_gacha(gachas)
            return gacha, "" if gacha is not None else "暂无卡池数据。"
        resolved = resolve(gachas, query, page_size=LIST_PAGE_SIZE, kind="gacha")
        if resolved.mode == "detail" and resolved.item is not None:
            return resolved.item, ""
        if resolved.items:
            return None, BdonPlugin._gacha_candidates_text(
                resolved, f"{prefix}{command}", example_suffix
            )
        return (
            None,
            f"没有找到匹配「{query}」的卡池，可发送「{prefix}查卡池 招募」查看卡池列表。",
        )

    async def _handle_gacha(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        kind: str,
        raw_command: str,
        args: str,
    ):
        """``查卡池`` / ``模拟抽卡`` / ``重置抽卡``."""
        prefix = _display_prefix(region_prefix)
        gachas = list(getattr(dataset, "gachas", []) or [])
        gacha_tables = (
            "MasterGacha",
            "MasterGachaLot",
            "MasterGachaPrize",
        )
        if not gachas and not all(
            self.manager.table_path(region, table).is_file()
            for table in gacha_tables
        ):
            # The gacha tables are optional, so an install from before this
            # feature keeps the required tables and get_dataset never re-syncs.
            # A partial download is treated the same way.
            try:
                dataset = await self.manager.get_dataset(
                    region, script, force_sync=True
                )
                gachas = list(getattr(dataset, "gachas", []) or [])
            except Exception as exc:  # noqa: BLE001 - reported below
                logger.warning("[bdon] gacha table sync failed: %s", exc)
        if not gachas:
            yield event.plain_result(
                "招募卡池数据暂不可用，请让管理员发送「同步数据」后重试。"
            )
            return

        if kind == "gacha_list":
            order = {"ongoing": 0, "upcoming": 1, "permanent": 2, "ended": 3}
            ordered = sorted(
                gachas,
                key=lambda gacha: (
                    order.get(gacha.status, 4),
                    -getattr(gacha, "priority", 0),
                    -gacha.id,
                ),
            )
            items = ordered[:GACHA_SEARCH_LIMIT]
            context = self._base_context(
                region,
                script,
                region_prefix,
                "图鉴 · 招募",
                KIND_ACCENTS["gacha"],
                page_width=LIST_WIDTH,
            )
            context["resolved"] = Resolved(
                mode="list",
                query="",
                items=items,
                total=len(gachas),
            )
            context["search_capped"] = len(gachas) > len(items)
            path = await self.renderer.render(
                "gacha_search.html",
                context,
                width=LIST_WIDTH,
                image_type="jpeg",
                quality=LIST_JPEG_QUALITY,
                scale=LIST_SCALE,
            )
            yield event.image_result(str(path))
            return

        if kind == "gacha_reset":
            gacha, message = self._gacha_by_query(
                gachas, args.strip(), command="重置抽卡", example_suffix="", prefix=prefix
            )
            if gacha is None:
                yield event.plain_result(message)
                return
            cleared = await self.gacha_store.reset(
                self._gacha_user(event), gacha.id
            )
            if cleared:
                yield event.plain_result(
                    f"已重置「{gacha.name}」#{gacha.id} 的模拟抽卡记录，累计抽数归零。"
                )
            else:
                yield event.plain_result(
                    f"「{gacha.name}」#{gacha.id} 还没有模拟抽卡记录。"
                )
            return

        if kind == "gacha_sim":
            default_count = (
                10
                if any(
                    word in raw_command
                    for word in ("十连", "十連", "十抽", "十次", "10连", "10連")
                )
                else 1
            )
            query, count = parse_sim_args(args, default_count=default_count)
            gacha, message = self._gacha_by_query(
                gachas, query, command="模拟抽卡", example_suffix=" 10", prefix=prefix
            )
            if gacha is None:
                yield event.plain_result(message)
                return
            results = perform_draw(gacha, count)
            if not results:
                yield event.plain_result(
                    f"「{gacha.name}」#{gacha.id} 暂无可抽取内容。"
                )
                return
            stats = await self.gacha_store.record(
                self._gacha_user(event), gacha.id, results
            )
            context = self._base_context(
                region,
                script,
                region_prefix,
                "模拟抽卡",
                KIND_ACCENTS["gacha"],
                page_width=LIST_WIDTH,
            )
            context.update(
                gacha=gacha,
                results=results,
                stats=stats,
                count=len(results),
            )
            path = await self.renderer.render(
                "gacha_result.html",
                context,
                width=LIST_WIDTH,
                image_type="jpeg",
                quality=LIST_JPEG_QUALITY,
                scale=LIST_SCALE,
            )
            yield event.image_result(str(path))
            return

        # 查卡池: a unique hit (or the current pool with no query) opens the
        # detail page; anything else is a normal search-results grid of the
        # matches, capped so a generic keyword cannot overflow the image.
        query = unicodedata.normalize("NFKC", args or "").strip()
        if query:
            resolved = resolve(gachas, query, page_size=LIST_PAGE_SIZE, kind="gacha")
            if resolved.mode == "detail" and resolved.item is not None:
                gacha = resolved.item
            else:
                items = resolved.items[:GACHA_SEARCH_LIMIT]
                context = self._base_context(
                    region,
                    script,
                    region_prefix,
                    f"卡池搜索 · {resolved.query}",
                    KIND_ACCENTS["gacha"],
                    page_width=LIST_WIDTH,
                )
                context["resolved"] = Resolved(
                    mode="list",
                    query=resolved.query,
                    items=items,
                    total=resolved.total,
                    suggestions=resolved.suggestions,
                )
                context["search_capped"] = resolved.total > len(items)
                path = await self.renderer.render(
                    "gacha_search.html",
                    context,
                    width=LIST_WIDTH,
                    image_type="jpeg",
                    quality=LIST_JPEG_QUALITY,
                    scale=LIST_SCALE,
                )
                yield event.image_result(str(path))
                return
        else:
            gacha = default_gacha(gachas)
            if gacha is None:
                yield event.plain_result("暂无卡池数据。")
                return

        context = self._base_context(
            region,
            script,
            region_prefix,
            "卡池详情",
            KIND_ACCENTS["gacha"],
            page_width=LIST_WIDTH,
        )
        context["gacha"] = gacha
        path = await self.renderer.render(
            "gacha_detail.html",
            context,
            width=LIST_WIDTH,
            image_type="jpeg",
            quality=LIST_JPEG_QUALITY,
            scale=LIST_SCALE,
        )
        yield event.image_result(str(path))

    # -- raw artwork -----------------------------------------------------------
    async def _handle_art(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        kind: str,
        args: str,
    ):
        """``card <id>`` / ``scard <id>``: send the original card art."""
        profile = REGIONS[region]
        if not self.manager.has_required_data(region):
            yield event.plain_result(
                f"首次查询{profile.label}，正在同步 MasterData，请稍候…"
            )
        try:
            dataset = await self.manager.get_dataset(region, script)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[bdon] masterdata unavailable for %s", region)
            yield event.plain_result(
                f"{profile.label} 数据暂不可用：{exc}\n请稍后重试，或让管理员发送「同步数据」。"
            )
            return

        items = dataset.items_for(kind)
        label = KIND_LABELS[kind]
        command = "card" if kind == "card" else "scard"
        prefix = _display_prefix(region_prefix)
        query = unicodedata.normalize("NFKC", args).strip().lstrip("#＃").strip()
        if not query:
            sample = items[0].display_id if items else 1
            yield event.plain_result(
                f"用法：{prefix}{command} {label}ID（例如 {prefix}{command} {sample}），"
                f"直接发送原图；也可发送 {prefix}{command} 名称关键词。"
            )
            return

        item = None
        if query.isdigit():
            item = next(
                (
                    entry
                    for entry in items
                    if str(entry.id) == query or str(entry.display_id) == query
                ),
                None,
            )
            if item is None:
                yield event.plain_result(
                    f"没有找到 ID 为 {query} 的{label}，可发送「{prefix}{KIND_COMMANDS[kind]}」查看列表。"
                )
                return
        else:
            resolved = resolve(items, query, page_size=1, kind=kind)
            if resolved.mode == "detail" and resolved.item is not None:
                item = resolved.item
            elif resolved.items:
                item = resolved.items[0]
                if resolved.total > 1:
                    yield event.plain_result(
                        f"匹配到 {resolved.total} 个{label}，先返回最接近的"
                        f"「{item.title_for_search}」#{item.display_id}"
                        f"（查看全部可发送「{prefix}{KIND_COMMANDS[kind]} {query}」）。"
                    )
            else:
                yield event.plain_result(
                    f"没有找到匹配「{query}」的{label}，可尝试角色名、别名或发送「{prefix}{KIND_COMMANDS[kind]}」搜索。"
                )
                return

        primary = getattr(item, "art_url", "")
        fallback = getattr(item, "art_fallback", "")
        path = await self._fetch_image(primary)
        if path is None and fallback:
            path = await self._fetch_image(fallback)
        if path is not None:
            yield event.image_result(str(path))
        elif primary or fallback:
            # Let the adapter fetch the asset itself rather than showing nothing.
            yield event.image_result(primary or fallback)
        else:
            yield event.plain_result(
                f"「{item.title_for_search}」#{item.display_id} 暂无卡面图片。"
            )

    async def _fetch_image(self, url: str) -> Path | None:
        """Downloads an asset once and keeps it in the plugin data directory."""
        url = (url or "").strip()
        if not url:
            return None
        suffix = Path(urlparse(url).path).suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            suffix = ".png"
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]
        cached = self.image_dir / f"{digest}{suffix}"
        async with self._download_lock(f"image:{digest}"):
            # webp originals are converted to png and the webp is removed, so the
            # converted file is what a warm cache looks like.
            if suffix != ".png":
                converted = cached.with_suffix(".png")
                if await asyncio.to_thread(_is_nonempty_file, converted):
                    return converted
            if await asyncio.to_thread(_is_nonempty_file, cached):
                return await self._prefer_png(cached)

            data = await self._download_image(url)
            if not data:
                return None
            if not await asyncio.to_thread(_write_bytes_atomic, cached, data):
                return None
            await asyncio.to_thread(self._cleanup_images)
            return await self._prefer_png(cached)

    async def _download_image(
        self, url: str, timeout: int | None = None
    ) -> bytes | None:
        if not is_public_http_url(url):
            logger.warning("[bdon] refusing non-public image URL: %s", url)
            return None
        effective_timeout = timeout or _as_int(self.config.get("image_timeout"), 120)
        try:
            session = self._get_http_session()
            client_timeout = aiohttp.ClientTimeout(total=effective_timeout)
            async with session.get(url, timeout=client_timeout) as response:
                if response.status != 200:
                    return None
                return await response.read()
        except Exception as exc:  # noqa: BLE001 - fall back to the remote URL
            logger.warning("[bdon] image download failed: %s (%s)", url, exc)
            return None

    @staticmethod
    async def _prefer_png(path: Path) -> Path:
        """Converts webp to png when Pillow is available, for wider adapter support.

        The asset service only publishes webp, but several chat adapters refuse
        it, so ``card`` / ``scard`` / 漫画 would silently fail to display. The
        converted png replaces the webp once it is on disk, keeping the cache at
        one file per asset.
        """
        if path.suffix.lower() != ".webp":
            return path
        png = path.with_suffix(".png")
        if await asyncio.to_thread(_is_nonempty_file, png):
            await asyncio.to_thread(_discard, path)
            return png
        try:
            from PIL import Image
        except ImportError:
            return path

        def convert() -> None:
            png_part = png.with_suffix(".png.part")
            try:
                with Image.open(path) as image:
                    rgba = image.convert("RGBA")
                    try:
                        rgba.save(png_part, "PNG", optimize=True)
                    finally:
                        rgba.close()
                os.replace(png_part, png)
            except Exception:
                _discard(png_part)
                raise
            _discard(path)

        try:
            await asyncio.to_thread(convert)
        except Exception:  # noqa: BLE001 - send the original webp
            # Another request may have finished the conversion and removed the
            # webp while this one was reading it.
            if await asyncio.to_thread(_is_nonempty_file, png):
                return png
            return path
        return png

    def _cleanup_images(self) -> None:
        entries: list[tuple[float, Path]] = []
        try:
            for item in self.image_dir.iterdir():
                if not item.is_file() or item.name.endswith(".part"):
                    continue
                try:
                    entries.append((item.stat().st_mtime, item))
                except OSError:
                    continue
        except OSError:
            return
        entries.sort(key=lambda pair: pair[0], reverse=True)
        cutoff = time.time() - 7 * 24 * 3600
        for index, (mtime, path) in enumerate(entries):
            try:
                if index >= 300 or mtime < cutoff:
                    path.unlink()
            except OSError:
                continue

    # -- rendering -------------------------------------------------------------
    def _base_context(
        self,
        region: str,
        script: str,
        region_prefix: str,
        command_label: str,
        accent: str,
        page_width: int = LIST_WIDTH,
    ) -> dict[str, Any]:
        profile = REGIONS[region]
        # JP masterdata only ships Japanese text, so the traditional-script
        # selection falls through to Japanese there; label the footer by what
        # the page actually shows.
        script_label = "日文" if region == "jp" else SCRIPT_LABELS.get(script, "")
        return {
            "region": profile,
            "script": script,
            "script_label": script_label,
            "region_prefix": _display_prefix(region_prefix),
            "command_label": command_label,
            "accent": accent,
            "page_width": page_width,
            "page_title": f"{profile.label} · {command_label} · 汐见萤Bot",
        }

    async def _render_help(
        self, region: str, script: str, region_prefix: str
    ) -> str | Path:
        """The command guide. Static content lives in help.html itself."""
        context = self._base_context(
            region,
            script,
            region_prefix,
            "帮助",
            KIND_ACCENTS["help"],
            page_width=LIST_WIDTH,
        )
        return await self.renderer.render(
            "help.html",
            context,
            width=LIST_WIDTH,
            image_type="jpeg",
            quality=LIST_JPEG_QUALITY,
            scale=LIST_SCALE,
        )

    async def _render_catalog(
        self, region: str, script: str, region_prefix: str, dataset: Any
    ) -> str | Path:
        context = self._base_context(
            region,
            script,
            region_prefix,
            KIND_COMMANDS["catalog"],
            KIND_ACCENTS["catalog"],
            page_width=LIST_WIDTH,
        )
        context["stats"] = catalog_stats(dataset)
        return await self.renderer.render(
            "catalog.html",
            context,
            width=LIST_WIDTH,
            image_type="jpeg",
            quality=LIST_JPEG_QUALITY,
            scale=LIST_SCALE,
        )

    async def _render_event_list(
        self,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        command_label: str = "活动一览",
    ) -> str | Path:
        items = dataset.items_for("event")
        resolved = Resolved(mode="list", items=list(items), total=len(items))
        return await self._render_event_listing(
            region, script, region_prefix, resolved, command_label
        )

    async def _render_event_listing(
        self,
        region: str,
        script: str,
        region_prefix: str,
        resolved: Resolved,
        command_label: str,
    ) -> str | Path:
        context = self._base_context(
            region,
            script,
            region_prefix,
            command_label,
            KIND_ACCENTS["event"],
            page_width=EVENT_WIDTH,
        )
        context["resolved"] = resolved
        context["kind"] = "event"
        return await self.renderer.render(
            "event_list.html",
            context,
            width=EVENT_WIDTH,
            image_type="jpeg",
            quality=LIST_JPEG_QUALITY,
            scale=LIST_SCALE,
        )

    @staticmethod
    def _resolve_event(events: list[Any], args: str) -> Resolved:
        """Empty query shows what is running now, else the nearest event."""
        query = (args or "").strip()
        if query:
            return resolve(events, query, page_size=LIST_PAGE_SIZE, kind="event")

        current = [event for event in events if event.status == "ongoing"]
        if current:
            if len(current) == 1:
                return Resolved(
                    mode="detail", item=current[0], total=1, exact=True
                )
            return Resolved(mode="list", items=current, total=len(current))

        upcoming = sorted(
            (event for event in events if event.status == "upcoming" and event.start_dt),
            key=lambda event: event.start_dt,
        )
        if upcoming:
            return Resolved(mode="detail", item=upcoming[0], total=1, exact=True)

        ended = sorted(
            (event for event in events if event.start_dt),
            key=lambda event: event.start_dt,
            reverse=True,
        )
        if ended:
            return Resolved(mode="detail", item=ended[0], total=1, exact=True)
        return Resolved(mode="list", total=0)

    async def _render_query(
        self,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        kind: str,
        args: str,
    ) -> str | Path:
        items = dataset.items_for(kind)
        command_label = KIND_COMMANDS[kind]
        browse: dict[str, int] | None = None

        if kind == "event":
            resolved = self._resolve_event(items, args)
        else:
            if (
                not (args or "").strip()
                and kind in BROWSE_KINDS
                and len(items) > BROWSE_LIMIT
            ):
                ordered = sorted(
                    items,
                    key=lambda item: (
                        (
                            item.start_dt.replace(tzinfo=None)
                            if getattr(item, "start_dt", None) is not None and item.start_dt.tzinfo
                            else (getattr(item, "start_dt", None) or datetime.min)
                        ),
                        item.id,
                    ),
                    reverse=True,
                )
                browse = {
                    "shown": BROWSE_LIMIT,
                    "total": len(items),
                    "limit": BROWSE_LIMIT,
                }
                items = ordered[:BROWSE_LIMIT]
            resolved = resolve(items, args, page_size=LIST_PAGE_SIZE, kind=kind)

        if resolved.mode == "detail" and resolved.item is not None:
            item = resolved.item
            # Stickers and comics are single finished images: send the asset
            # itself instead of wrapping it in a rendered page.
            if kind in {"stamp", "comic"}:
                label = KIND_LABELS[kind]
                path = await self._fetch_image(item.image_url)
                if path is None and item.image_fallback:
                    path = await self._fetch_image(item.image_fallback)
                if path is not None:
                    return path
                if item.image_url or item.image_fallback:
                    return item.image_url or item.image_fallback
                raise RenderError(f"「{item.name}」暂无{label}图片")
            accent = getattr(item, "band_color", "") or KIND_ACCENTS[kind]
            detail_width = EVENT_WIDTH if kind == "event" else DETAIL_WIDTH
            context = self._base_context(
                region,
                script,
                region_prefix,
                f"{command_label} · {KIND_LABELS[kind]}详情",
                accent,
                page_width=detail_width,
            )
            context["item"] = item
            context[kind] = item
            if kind == "song":
                context["metrics"] = await self._song_metrics(
                    item, region, script, dataset
                )
            return await self.renderer.render(
                f"{kind}_detail.html",
                context,
                width=detail_width,
                scale=LIST_SCALE,
            )

        if kind == "event":
            return await self._render_event_listing(
                region,
                script,
                region_prefix,
                resolved,
                command_label + (f" · {resolved.query}" if resolved.query else ""),
            )

        # The sticker grid keeps its original denser canvas; every other list
        # shares the wider canvas so cards line up at a readable size.
        width = STAMP_LIST_WIDTH if kind == "stamp" else LIST_WIDTH
        context = self._base_context(
            region,
            script,
            region_prefix,
            f"{command_label}" + (f" · {resolved.query}" if resolved.query else ""),
            KIND_ACCENTS[kind],
            page_width=width,
        )
        context["resolved"] = resolved
        context["kind"] = kind
        context["columns"] = list_columns(kind, len(resolved.items))
        if browse is not None:
            context["browse"] = browse
        # Long card grids compress well as high-quality JPEG while keeping text
        # crisp; detail pages stay PNG.
        return await self.renderer.render(
            f"{kind}_list.html",
            context,
            width=width,
            image_type="jpeg",
            quality=LIST_JPEG_QUALITY,
            scale=LIST_SCALE,
        )
