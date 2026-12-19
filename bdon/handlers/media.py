"""Media, jacket, and raw card artwork handlers."""

from __future__ import annotations

import asyncio
import re
import unicodedata
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from astrbot.api import logger

from ..assets import is_public_http_url
from ..constants import (
    KIND_COMMANDS,
    KIND_LABELS,
    LIST_ITEM_LIMIT,
    LIST_PAGE_SIZE,
    REGIONS,
    display_prefix as _display_prefix,
)
from ..render import RenderError
from ..search import Resolved, cap_items, resolve, unique_by_id

_HASH_ID_RE = re.compile(r"#(?:(raw):)?([0-9]+)", re.IGNORECASE | re.ASCII)


def resolve_hash_selector(items: list[Any], raw_query: str) -> tuple[bool, Resolved]:
    """Handle explicit ``#ID`` / ``#raw:ID`` selectors without fuzzy fallback."""
    normalized = unicodedata.normalize("NFKC", raw_query or "").strip()
    if not normalized.startswith("#"):
        return False, Resolved(mode="list", query=normalized)
    match = _HASH_ID_RE.fullmatch(normalized)
    if match is None:
        return True, Resolved(mode="list", query=normalized)
    scheme, number = match.groups()
    raw_only = scheme is not None
    exact = next(
        (
            item
            for item in items
            if str(item.id) == number
            or (not raw_only and str(getattr(item, "display_id", item.id)) == number)
        ),
        None,
    )
    if exact is not None:
        return True, Resolved(mode="detail", query=normalized, item=exact, total=1, exact=True)
    return True, Resolved(mode="list", query=normalized)


async def handle_jacket(
    plugin: Any,
    event: Any,
    region: str,
    script: str,
    region_prefix: str,
    dataset: Any,
    args: str,
):
    """``查曲绘``: one hit sends the song's jacket, several the song list."""
    prefix = _display_prefix(region_prefix)
    query = unicodedata.normalize("NFKC", args).strip()
    if not query.lstrip("#").strip():
        sample = dataset.songs[0].display_id if dataset.songs else 1
        yield event.plain_result(
            f"用法：{prefix}查曲绘 歌曲名/ID（例如 {prefix}查曲绘 {sample}）。"
            "匹配唯一结果时直接发送曲绘原图，多个结果时返回歌曲列表。"
        )
        return

    is_hash, hash_resolved = await asyncio.to_thread(resolve_hash_selector, dataset.songs, query)
    if is_hash:
        song = hash_resolved.item
        if song is None:
            yield event.plain_result(
                f"没有找到 ID 为 {query} 的歌曲，可发送「{prefix}查歌」确认编号。"
            )
            return
    elif query.isdigit():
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
        resolved = await asyncio.to_thread(
            lambda: resolve(
                dataset.songs, query, page_size=LIST_PAGE_SIZE, kind="song"
            )
        )
        if resolved.mode == "detail" and resolved.item is not None:
            song = resolved.item
        elif resolved.items:
            capped = await asyncio.to_thread(cap_items, resolved, LIST_ITEM_LIMIT)
            try:
                path = await plugin._render_query(
                    region, script, region_prefix, dataset, "song", args,
                    resolved=capped,
                )
            except RenderError as exc:
                logger.warning("[bdon] jacket list render failed: %s", exc)
                yield event.plain_result("图片渲染失败，请稍后重试。")
                return
            except Exception as exc:  # noqa: BLE001
                logger.exception("[bdon] jacket list render failed")
                yield event.plain_result("曲绘列表渲染失败，请稍后重试。")
                return
            yield event.image_result(str(path))
            return
        else:
            yield event.plain_result(
                f"没有找到匹配「{query}」的歌曲，可尝试歌曲 ID、别名或发送「{prefix}查歌」浏览。"
            )
            return

    with plugin._delivery_jpeg_context(True) if hasattr(plugin, "_delivery_jpeg_context") else nullcontext():
        path = await plugin._fetch_image(song.jacket_url)
        if path is None and song.jacket_fallback:
            path = await plugin._fetch_image(song.jacket_fallback)
    if path is not None:
        yield event.image_result(str(path))
    else:
        fallback_url = song.jacket_url or song.jacket_fallback
        if fallback_url and is_public_http_url(fallback_url):
            yield event.image_result(fallback_url)
        elif fallback_url:
            yield event.plain_result(
                f"「{song.title_for_search}」曲绘地址无效或下载失败，请稍后重试。"
            )
        else:
            yield event.plain_result(
                f"「{song.title_for_search}」#{song.display_id} 暂无曲绘。"
            )


async def handle_art(
    plugin: Any,
    event: Any,
    region: str,
    script: str,
    region_prefix: str,
    kind: str,
    args: str,
):
    """``card <id>`` / ``scard <id>``: send the original card art."""
    profile = REGIONS[region]
    if not plugin.manager.has_required_data(region):
        progress = event.plain_result(
            f"首次查询{profile.label}，正在同步 MasterData，请稍候…"
        )
        send = getattr(event, "send", None)
        if callable(send):
            # AstrBot closes a stopped event's generator at its first yield;
            # send the progress notice directly so the image result still runs.
            await send(progress)
        else:
            yield progress
    try:
        dataset = await plugin.manager.get_dataset(region, script)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[bdon] masterdata unavailable for %s", region)
        yield event.plain_result(
            f"{profile.label} 数据暂不可用，请稍后重试，或让管理员发送「同步数据」。"
        )
        return

    items = await asyncio.to_thread(lambda: unique_by_id(dataset.items_for(kind)))
    label = KIND_LABELS[kind]
    command = "card" if kind == "card" else "scard"
    prefix = _display_prefix(region_prefix)
    query = unicodedata.normalize("NFKC", args).strip()
    if not query.lstrip("#").strip():
        sample = items[0].display_id if items else 1
        yield event.plain_result(
            f"用法：{prefix}{command} {label}ID（例如 {prefix}{command} {sample}），"
            f"直接发送原图；也可发送 {prefix}{command} 名称关键词。"
        )
        return

    item = None
    is_hash, hash_resolved = await asyncio.to_thread(resolve_hash_selector, items, query)
    if is_hash:
        item = hash_resolved.item
        if item is None:
            yield event.plain_result(
                f"没有找到 ID 为 {query} 的{label}，可发送「{prefix}{KIND_COMMANDS[kind]}」查看列表。"
            )
            return
    elif query.isdigit():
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
        resolved = await asyncio.to_thread(
            lambda: resolve(items, query, page_size=1, kind=kind)
        )
        if resolved.mode == "detail" and resolved.item is not None:
            item = resolved.item
        elif resolved.items:
            item = resolved.items[0]
            if resolved.total > 1:
                # stop_event() is set for command replies; yielding here would
                # make AstrBot close this generator before the image is yielded.
                await event.send(
                    event.plain_result(
                        f"匹配到 {resolved.total} 个{label}，先返回最接近的"
                        f"「{item.title_for_search}」#{item.display_id}"
                        f"（查看全部可发送「{prefix}{KIND_COMMANDS[kind]} {query}」）。"
                    )
                )
        else:
            yield event.plain_result(
                f"没有找到匹配「{query}」的{label}，可尝试角色名、别名或发送「{prefix}{KIND_COMMANDS[kind]}」搜索。"
            )
            return

    primary = getattr(item, "art_url", "")
    fallback = getattr(item, "art_fallback", "")
    with plugin._delivery_jpeg_context(True) if hasattr(plugin, "_delivery_jpeg_context") else nullcontext():
        path = await plugin._fetch_image(primary)
        if path is None and fallback:
            path = await plugin._fetch_image(fallback)
    if path is not None:
        yield event.image_result(str(path))
    else:
        fallback_url = primary or fallback
        if fallback_url and is_public_http_url(fallback_url):
            yield event.image_result(fallback_url)
        elif fallback_url:
            yield event.plain_result(
                f"「{item.title_for_search}」卡面地址无效或下载失败，请稍后重试。"
            )
        else:
            yield event.plain_result(
                f"「{item.title_for_search}」#{item.display_id} 暂无卡面图片。"
            )


async def render_query(
    plugin: Any,
    region: str,
    script: str,
    region_prefix: str,
    dataset: Any,
    kind: str,
    args: str,
    *,
    resolved: Resolved | None = None,
    browse: dict[str, int] | None = None,
) -> str | Path:
    if resolved is None:
        items = await asyncio.to_thread(lambda: unique_by_id(dataset.items_for(kind)))
        is_hash, hash_resolved = await asyncio.to_thread(resolve_hash_selector, items, args)
        if is_hash:
            resolved, browse = hash_resolved, None
        else:
            resolved, browse = await asyncio.to_thread(
                plugin._resolve_query, region, items, kind, args
            )
    return await plugin._render_resolved_query(
        region, script, region_prefix, dataset, kind, resolved, browse=browse,
    )
