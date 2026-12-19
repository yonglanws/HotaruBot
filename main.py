"""AstrBot plugin: BanG Dream! Our Notes song / chart / card / support / stamp / comic / event / gacha queries."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import math
import os
import random
import re
import time
import unicodedata
import uuid
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo

import aiohttp
from astrbot.api import logger

try:
    from astrbot.api import AstrBotConfig
except ImportError:  # older AstrBot releases type the config as a plain dict
    AstrBotConfig = dict  # type: ignore[misc,assignment]

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star

from .bdon import aliases as _bdon_aliases
from .bdon import catalog_pages as _catalog_pages
from .bdon import icons as _bdon_icons
from .bdon.bounded import BoundedSet, BoundedTTLDict, ResponseTooLargeError, read_limited
from .bdon.handlers import media as _media_handlers
from .bdon.assets import AssetBuilder, is_public_http_url
from .bdon.binding_ui import (
    PAIR_UNCONFIRMED,
    SAVE_STATE_AUTHORIZED,
    SAVE_STATE_ERROR,
    SAVE_STATE_IMPORTED,
    SAVE_STATE_UNAUTHORIZED,
    SAVE_STATE_UNAVAILABLE,
    build_bind_error_prompt,
    build_bind_status_prompt,
    build_binding_link_prompt,
    format_binding_results,
    build_default_region_prompt,
    build_private_only_bind_prompt,
    build_save_error_prompt,
    build_switch_binding_prompt,
    build_unbind_confirmation_prompt,
    build_unbind_prompt,
    build_unbound_action_prompt,
    region_cmd_prefix,
    sort_region_bindings,
)
from .bdon.chart import ChartError, Score, load_score
from .bdon.chartsheet import build_sheet, song_chart_metrics
from .bdon.calendar import (
    EventSelectorError,
    build_ranking_events,
    current_arena_season,
    event_unix_seconds,
    parse_event_id,
    parse_event_selector,
    resolve_event_selector,
)
from .bdon.cloud import CloudClient, CloudError, validate_binding_link
from .bdon.commands import (
    ART_COMMANDS,
    COMMAND_ALIASES,
    COMMAND_RE,
    RANKING_SYNC_COMMANDS,
    SYNC_COMMANDS,
    SlotArgumentError,
    parse_command,
    resolve_command_spec,
)
from .bdon.constants import (
    BROWSE_KINDS,
    BROWSE_LIMIT,
    CHART_DIFFICULTY_WORDS,
    DECK_SCALE,
    DECK_WIDTH,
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
    LIST_ITEM_LIMIT,
    LIST_PAGE_SIZE,
    LIST_SCALE,
    LIST_WIDTH,
    PLUGIN_NAME,
    PREFIX_SCRIPTS,
    PROFILE_JPEG_QUALITY,
    PROFILE_WIDTH,
    REGION_ALIASES,
    REGIONS,
    SCRIPT_LABELS,
    UNSUPPORTED_DIFFICULTY,
    UNSUPPORTED_DIFFICULTY_TEXT,
    display_prefix as _display_prefix,
    list_columns,
    list_width,
    resolve_region,
)
from .bdon.chart_stats import (
    cancel_music_data_refresh_tasks,
    chart_score_factors,
    compute_chart_skill_effect,
    format_skill_effect_text,
    load_music_data,
    load_music_data_cached_or_refresh,
    music_data_cache_path,
    rank_charts_from_music_data,
    read_cached_music_data,
)
from .bdon.deck import (
    DECK_GUIDE_TEXT,
    DECK_VARIANTS,
    DeckUsageError,
    DECK_ATTRIBUTION,
    build_deck_view,
    compare_deck_with_save,
    deck_early_text,
    deck_region,
    find_songs as find_deck_songs,
    format_deck_text,
    index_catalog as index_deck_catalog,
    parse_deck_args,
    pick_name as pick_deck_name,
    tokenize as tokenize_args,
)
from .bdon.deck_history import DeckHistoryStore
from .bdon.gacha import (
    GachaStateStore,
    default_gacha,
    parse_live_gacha_rates,
    parse_sim_args,
    perform_draw,
    summarize_batch_draws,
)
from .bdon.help import RANKING_SYNC_USAGE, help_groups, help_text, is_help_arg
from .bdon.masterdata import MasterDataManager
from .bdon.models import catalog_stats
from .bdon.params import (
    DEFAULT_RANKS,
    MAX_RANKS,
    RankSpecError,
    format_rank_spec,
    parse_rank_spec,
)
from .bdon.numeric import bounded_text, coerce_float, coerce_int, parse_digits
from .bdon.owner import (
    Actor,
    SaveAccess,
    actor_for_target,
    actor_from_event,
    extract_at_labels,
    extract_at_targets,
    original_sender_id,
)
from .bdon.preferences import (
    ScriptPreferenceStore,
    UserPrivacyStore,
    format_privacy_status,
    mask_profile_id,
)
from .bdon.progression import build_band_rows, build_profile_overview
from .bdon.qq_buttons import (
    QQButton,
    QQButtonSender,
    RichPrompt,
    escape_markdown,
    plain_text_with_links,
)
from .bdon.profile import (
    DEFAULT_API_BASE,
    PROFILE_CARD_SIZE,
    DeckSlot,
    EventDeck,
    ScopedBindingStore,
    MoeNotesClient,
    ProfileBundle,
    ProfileError,
    SAVE_SERVERS,
    SaveBinding,
    card_data_uri,
    clear_card_uri_cache,
    format_timestamp,
    infer_profile_region,
    now_label,
    public_card_url,
    validate_profile_id,
)
from .bdon.render import (
    AstrBotRenderService, PageRenderer, RenderError, RenderService, _verified_image,
    cleanup_private_renders,
)
from .bdon.render_metrics import DEFAULT_METRICS_PORT, MetricsExporter
from .bdon.save import (
    DIFFICULTY_ORDER,
    SaveError,
    SaveSummary,
    parse_rank_rows,
    rank_for_exp,
    summarize_songs,
    summary_from_progression,
)
from .bdon.search import Resolved, cap_items, has_bpm_filter, public_id_overrides, resolve, unique_by_id
from .bdon.story_summary import (
    DEFAULT_STORY_SITE_BASE,
    MAX_EPISODE_SUMMARY_CHARS,
    MAX_EPISODES_PER_REQUEST,
    MAX_OUTLINE_CHARS,
    MAX_OVERALL_SUMMARY_CHARS,
    MAX_STORY_TEXT_CHARS,
    MAX_TITLE_CHARS,
    AstrBotLLM,
    StorySummaryError,
    StorySummaryService,
    StorySummaryStore,
    chapter_source_metadata,
    event_source_metadata,
    format_summary_text,
    summary_key,
)

PUBLIC_SEARCH_KINDS = {"card", "support", "song", "event"}
MAX_PROFILE_CARDS = 5
PROFILE_CARD_THUMB_SIZE = (360, 202)
MAX_IMAGE_BYTES = 16 * 1024 * 1024

KIND_ACCENTS = {
    "song": "#4C9DF0",
    "card": "#B86BD8",
    "support": "#3DBFA0",
    "stamp": "#D9A441",
    "comic": "#FF8899",
    "chart": "#3E53A8",
    "event": "#E05A7A",
    "event_list": "#E05A7A",
    "story_summary": "#8F57B6",
    "catalog": "#0072C2",
    "gacha": "#B86BD8",
    "profile": "#0072C2",
    "song_progress": "#3E53A8",
    "help": "#4C9DF0",
    "ranking": "#D9A441",
    "ranking_speed": "#D97706",
    "ranking_daily": "#0891B2",
    "song_ranking": "#4C9DF0",
    "challenge_ranking": "#E05A7A",
    "arena_ranking": "#D9A441",
    "personal_ranking": "#D9A441",
    "card_box": "#0072C2",
    "reward_mining": "#D97706",
    "character_info": "#4F51BE",
    "birthday": "#D3487A",
    "schedule": "#4F51BE",
    "band_items": "#3DBFA0",
    "exchange": "#B86BD8",
    "degree": "#D9A441",
    "aliases": "#4F51BE",
    "circle": "#0072C2",
    "arena_deck_trend": "#D9A441",
    "song_efficiency": "#006D38",
}

SCRIPT_LABELS_END = None
_DELIVERY_ALLOW_JPEG: ContextVar[bool] = ContextVar("_DELIVERY_ALLOW_JPEG", default=False)


@contextmanager
def delivery_jpeg_mode(enabled: bool = True):
    token = _DELIVERY_ALLOW_JPEG.set(bool(enabled))
    try:
        yield
    finally:
        _DELIVERY_ALLOW_JPEG.reset(token)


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


class BindingSlotError(RuntimeError):
    """Raised when a user requests an account slot ``u1..uN`` that does not exist."""

    def __init__(
        self,
        region: str,
        slot: int,
        total: int,
        *,
        other_regions: tuple[str, ...] = (),
    ) -> None:
        label = REGIONS[region].label if region in REGIONS else region
        region_prefix = f"{region} " if region in REGIONS and region != "tw" else ""
        if total <= 0:
            message = (
                f"{label}当前还没有绑定任何账号，请先私聊发送「{region_prefix}绑定」配对 MoeNotes 存档。"
            )
            if other_regions:
                labels = "、".join(
                    REGIONS[key].label for key in other_regions if key in REGIONS
                )
                if labels:
                    message += f"你已在{labels}绑定账号；可发送「绑定列表」查看。"
        else:
            message = (
                f"{label}当前只绑定了 {total} 个账号，没有 u{slot} 槽位；"
                "可发送「绑定列表」查看已有槽位。"
            )
        super().__init__(message)
        self.region = region
        self.slot = slot
        self.total = total


@dataclass(frozen=True, slots=True)
class _UnbindTarget:
    """Immutable identity captured from the binding chooser."""

    binding_id: int
    region: str
    profile_id: str
    generation: int
    display_name: str


@dataclass(frozen=True, slots=True)
class _UnbindButtonState:
    """Short-lived state for one button selection or confirmation action."""

    actor: Actor
    chat_context: tuple[str, ...]
    cloud: Any
    cloud_key: str
    targets: tuple[_UnbindTarget, ...]
    stage: str


_UNBIND_SELECT_MARKER = "__bdon_unbind_select__"
_UNBIND_CONFIRM_MARKER = "__bdon_unbind_confirm__"
_UNBIND_CANCEL_MARKER = "__bdon_unbind_cancel__"

# 0 covers the plugin's own transport timeout; 502/503/504 are what cloud
# returns when the ranking history service is down or disabled.
_RANKING_FALLBACK_STATUS = frozenset({0, 502, 503, 504})


_RANKING_SNAPSHOT_BUDGET = 2.0


async def _ranking_line_or_snapshot(
    cloud: CloudClient, region: str, event_id: int, ranks: str
) -> tuple[str, dict[str, Any]]:
    """Keep sampled scores, supplement documented holes once, and never write history."""
    try:
        line = await cloud.ranking_line(region, event_id, ranks)
    except CloudError as exc:
        if exc.status not in _RANKING_FALLBACK_STATUS:
            raise
        try:
            async with asyncio.timeout(_RANKING_SNAPSHOT_BUDGET):
                snapshot = await cloud.event_ranking(region, event_id, ranks)
        except TimeoutError as timed_out:
            raise CloudError("榜线历史服务不可用，实时快照也超时。", status=504, code="snapshot_timeout") from timed_out
        except CloudError as fallback_exc:
            raise CloudError(
                f"榜线历史服务不可用，实时榜线也失败：{fallback_exc}",
                status=fallback_exc.status, code=fallback_exc.code, retry_after=fallback_exc.retry_after,
            ) from fallback_exc
        return "snapshot", {**snapshot, "snapshotObservedAt": int(time.time())}

    tiers = line.get("tiers")
    requested = {_ranking_int(value) for value in ranks.split(",")}
    missing = {
        rank for rank, row in _ordered_ranking_rows(tiers)
        if rank in requested and row.get("missing") is True
    }
    if not missing:
        return "line", line
    try:
        async with asyncio.timeout(_RANKING_SNAPSHOT_BUDGET):
            snapshot = await cloud.event_ranking(region, event_id, format_rank_spec(sorted(missing)))
    except (CloudError, TimeoutError):
        return "line", line
    scores: dict[int, int] = {}
    for rank, row in _ordered_ranking_rows(snapshot.get("ranking")):
        score = _ranking_int(row.get("point"))
        if rank in missing and score is not None and score >= 0 and not row.get("missing"):
            scores.setdefault(rank, score)
    if not scores:
        return "line", line
    merged = []
    for row in tiers:
        rank = _ranking_int(row.get("rank")) if isinstance(row, dict) and row.get("missing") is True else None
        merged.append({"rank": rank, "score": scores[rank], "source": "snapshot"} if rank in scores else row)
    return "line", {**line, "tiers": merged, "snapshotObservedAt": int(time.time())}


def _ranking_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        # A string can carry a full int64; converting through float loses precision.
        number = int(value)
    except (ValueError, OverflowError):
        return None
    return number if -(2**63) <= number < 2**63 else None


def _public_rank_value(value: Any) -> str:
    """Bound a value for chat output while preserving its upstream representation."""
    if value is None or isinstance(value, (bool, list, dict)):
        return ""
    return str(value).replace("\r", " ").replace("\n", " ").strip()[:64]


def _parse_song_ranking_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Sort song rows by score and attach competition ranks plus tie flags."""
    players = data.get("players")
    if players is None:
        players = []
    if not isinstance(players, list):
        raise CloudError("ournotes-cloud 返回了无法识别的歌曲排位格式", code="protocol")
    # Bound oversized/malformed responses before sorting, while keeping enough
    # rows to report the overflow count accurately for ordinary boards.
    players = players[: MAX_RANKS * 10]
    scored: list[tuple[int, int, int | None]] = []
    for index, player in enumerate(players):
        if not isinstance(player, dict):
            raise CloudError("ournotes-cloud 返回了无法识别的歌曲排位记录", code="protocol")
        score = _ranking_int(player.get("score"))
        deck = player.get("highScoreDeck")
        total_power = _ranking_int(deck.get("totalPower")) if isinstance(deck, dict) else None
        if total_power is not None and total_power <= 0:
            total_power = None
        scored.append((score if score is not None else 0, index, total_power))
    scored.sort(key=lambda item: (-item[0], item[1]))
    counts: dict[int, int] = {}
    for score, _, _ in scored:
        counts[score] = counts.get(score, 0) + 1
    top_score = scored[0][0] if scored else None
    rows: list[dict[str, Any]] = []
    rank = 0
    previous_score: int | None = None
    for position, (score, _, total_power) in enumerate(scored):
        if position == 0 or score != previous_score:
            rank = position + 1
        previous_score = score
        gap_top = (score - top_score) if top_score is not None and position > 0 else None
        rows.append(
            {
                "rank": rank,
                "score": score,
                "score_label": f"{score:,}",
                "gap_top": gap_top,
                "gap_top_label": f"{gap_top:,}" if gap_top is not None and gap_top < 0 else "",
                "total_power": total_power,
                "total_power_label": f"{total_power:,}" if total_power is not None else "",
                "tied": counts[score] > 1,
                "top": rank <= 3,
            }
        )
    return rows


def _format_song_score_ranking(
    region: str, title: str, data: dict[str, Any]
) -> str:
    """Sort the public song board by score; tied scores share the better rank."""
    rows = _parse_song_ranking_rows(data)
    label = REGIONS[region].label if region in REGIONS else region
    if not rows:
        return f"{title} · {label}暂无排位数据。"

    lines = [f"{title} · {label}（按分数排序，同分并列；隐藏玩家姓名）"]
    for row in rows[:MAX_RANKS]:
        lines.append(f"#{row['rank']}  {row['score']}")
    if len(rows) > MAX_RANKS:
        lines.append(f"结果过多：共 {len(rows)} 条，显示前 {MAX_RANKS} 条。")
    return "\n".join(lines)


def _format_public_int_label(value: str) -> str:
    if re.fullmatch(r"-?\d+", value):
        return f"{int(value):,}"
    return value


class _RankingRowList(list):
    """Visible rows bounded to MAX_RANKS while retaining the real total count."""

    def __init__(self, rows: list[dict[str, Any]], total_count: int) -> None:
        super().__init__(rows)
        self.total_count = max(len(rows), int(total_count))
        self.total = self.total_count


def _parse_arena_ranking_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Keep Arena rows in upstream order and preserve rank/point as returned."""
    raw_rows = data.get("ranking")
    if raw_rows is None:
        raw_rows = []
    if not isinstance(raw_rows, list):
        raise CloudError("ournotes-cloud 返回了无法识别的激奏舞台排行格式", code="protocol")
    rows: list[dict[str, Any]] = []
    first_point: int | None = None
    prev_point: int | None = None
    for idx, raw_row in enumerate(raw_rows[:MAX_RANKS]):
        if not isinstance(raw_row, dict):
            raise CloudError("ournotes-cloud 返回了无法识别的激奏舞台排行记录", code="protocol")
        rank = _public_rank_value(raw_row.get("rank"))
        if not rank:
            raise CloudError("ournotes-cloud 返回的激奏舞台排行缺少 rank", code="protocol")
        point = _public_rank_value(0 if raw_row.get("point") is None else raw_row.get("point"))
        rank_number = _ranking_int(rank)
        point_num = _ranking_int(point)
        if idx == 0:
            first_point = point_num
        gap_prev_label = ""
        if idx > 0 and point_num is not None and prev_point is not None:
            diff_prev = point_num - prev_point
            gap_prev_label = f"{diff_prev:+,}" if diff_prev != 0 else "0"
        gap_top_label = ""
        if idx > 0 and point_num is not None and first_point is not None:
            diff_top = point_num - first_point
            gap_top_label = f"{diff_top:+,}" if diff_top != 0 else "0"
        prev_point = point_num
        rows.append(
            {
                "rank": rank,
                "point": point,
                "point_label": _format_public_int_label(point),
                "gap_prev_label": gap_prev_label,
                "gap_top_label": gap_top_label,
                "top": rank_number is not None and 0 < rank_number <= 3,
            }
        )
    return _RankingRowList(rows, len(raw_rows))


def _format_arena_ranking(
    region: str, title: str, data: dict[str, Any]
) -> str:
    """Format Arena data in upstream order, without recalculating rank or point."""
    rows = _parse_arena_ranking_rows(data)
    label = REGIONS[region].label if region in REGIONS else region
    if not rows:
        return f"{title} · {label}暂无排位数据。"
    lines = [f"{title} · {label}（隐藏玩家姓名）"]
    max_rank = _public_rank_value(data.get("maxRank"))
    if max_rank:
        lines.append(f"榜单上限：{max_rank}")
    for row in rows[:MAX_RANKS]:
        lines.append(f"#{row['rank']}  {row['point']}")
    total_rows = int(getattr(rows, "total_count", len(rows)))
    if total_rows > MAX_RANKS:
        lines.append(f"结果过多：共 {total_rows} 条，显示前 {MAX_RANKS} 条。")
    return "\n".join(lines)


@dataclass(frozen=True)
class ArenaRankingArgs:
    season_id: int | None
    ranking_start: int
    ranking_end: int
    band_query: str | None


def _parse_human_rank_number(raw: str) -> int | None:
    text = unicodedata.normalize("NFKC", raw or "").strip().lstrip("#＃")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kKwW万萬])?", text)
    if not m or len(m.group(1)) > 16:
        return None
    base = coerce_float(m.group(1), -1.0)
    if base <= 0 or not math.isfinite(base):
        return None
    unit = (m.group(2) or "").lower()
    mult = 1000 if unit == "k" else (10000 if unit in {"w", "万", "萬"} else 1)
    value = base * mult
    if not math.isfinite(value) or value > 1e12 or not value.is_integer() or value <= 0:
        return None
    return int(value)


def _parse_arena_ranking_args(tokens: list[str]) -> ArenaRankingArgs:
    season_id: int | None = None
    ranking_window: tuple[int, int] | None = None
    extra_numbers: list[int] = []
    band_parts: list[str] = []
    explicit_band = False
    index = 0
    while index < len(tokens):
        token = unicodedata.normalize("NFKC", tokens[index]).strip()
        lowered = token.lower()
        band_match = re.fullmatch(r"(?:band(?:id)?|乐队)\s*[:=]\s*(.*)", token, re.IGNORECASE)
        if band_match:
            if explicit_band or band_parts:
                raise ValueError("乐队筛选只能指定一次，请使用 bandId=<ID> 或乐队名称。")
            band_query = unicodedata.normalize("NFKC", band_match.group(1)).strip()
            if not band_query:
                raise ValueError("bandId 不能为空。")
            if re.fullmatch(r"-\d+", band_query):
                raise ValueError("bandId 必须是非负整数或有效乐队名称。")
            explicit_band = True
            band_parts = [band_query]
            index += 1
            continue
        if lowered in {"band", "bandid", "乐队"}:
            if explicit_band or band_parts or index + 1 >= len(tokens):
                raise ValueError("用法：bandId=<乐队ID>，例如 bandId=0。")
            explicit_band = True
            index += 1
            band_parts = [unicodedata.normalize("NFKC", tokens[index]).strip()]
            if not band_parts[0] or re.fullmatch(r"-\d+", band_parts[0]):
                raise ValueError("bandId 必须是非负整数或有效乐队名称。")
            index += 1
            continue
        range_match = re.fullmatch(
            r"#?(\d+(?:\.\d+)?[kKwW万萬]?)\s*[-~～–—－至到]\s*#?(\d+(?:\.\d+)?[kKwW万萬]?)",
            token,
        )
        if range_match:
            if ranking_window is not None or extra_numbers:
                raise ValueError("名次范围只能指定一次。")
            lo = _parse_human_rank_number(range_match.group(1))
            hi = _parse_human_rank_number(range_match.group(2))
            if lo is None or hi is None:
                raise ValueError("名次范围必须是正整数（支持 1k / 1w）。")
            ranking_window = (lo, hi)
            index += 1
            continue
        if re.fullmatch(r"-\d+", token):
            raise ValueError("seasonID 必须是正整数，bandId 必须是非负整数。")
        unit_rank = _parse_human_rank_number(token)
        if unit_rank is not None and re.search(r"[kKwW万萬]", token):
            extra_numbers.append(unit_rank)
            index += 1
            continue
        normalized_id = token.lstrip("#＃")
        if normalized_id.isdecimal():
            number = parse_digits(normalized_id, max_digits=19)
            if number is None:
                raise ValueError("seasonID/名次超出有效范围。")
            if season_id is None:
                if number <= 0 or number > 2**63 - 1:
                    raise ValueError("seasonID 必须是正整数。")
                season_id = number
            else:
                extra_numbers.append(number)
            index += 1
            continue
        band_parts.append(token)
        index += 1

    if explicit_band and len(band_parts) != 1:
        raise ValueError("一次只能指定一个乐队筛选条件。")
    if ranking_window is not None and extra_numbers:
        raise ValueError("名次范围请使用 start-end 写法。")
    if extra_numbers:
        if len(extra_numbers) != 2:
            raise ValueError("名次范围请同时提供起止名次，或使用 start-end 写法。")
        ranking_window = (extra_numbers[0], extra_numbers[1])
    start, end = ranking_window or (1, 10)
    if start <= 0 or end < start:
        raise ValueError("名次范围必须是正整数，且结束名次不能小于起始名次。")
    if end > 10_000_000 or end - start + 1 > MAX_RANKS:
        raise ValueError(f"名次最多查询 {MAX_RANKS} 条，且不能超过 10000000。")
    band_query = " ".join(part for part in band_parts if part).strip() or None
    return ArenaRankingArgs(season_id, start, end, band_query)


def _resolve_arena_band_id(query: str, dataset: Any | None) -> int:
    normalized = unicodedata.normalize("NFKC", query).strip()
    if normalized.isdecimal():
        band_id = parse_digits(normalized, max_digits=19)
        if band_id is not None and band_id <= 2**63 - 1:
            return band_id
        raise ValueError("bandId 超出有效范围。")
    if dataset is None:
        raise ValueError("乐队名称暂不可用，请改用 bandId=<乐队ID>。")
    needle = normalized.casefold()
    matches = [
        band for band in dataset.bands.values()
        if needle == str(band.id)
        or needle == str(band.name).casefold()
        or needle in str(getattr(band, "search_names", "")).casefold().split()
    ]
    if len(matches) != 1:
        raise ValueError("无法唯一识别乐队，请使用 bandId=<乐队ID> 指定。")
    return int(matches[0].id)


@dataclass(frozen=True)
class PersonalRankingArgs:
    target_kind: str  # self | slot | profile
    slot: int | None = None
    profile_id: str | None = None
    season_id: int | None = None
    band_query: str | None = None


def _parse_personal_ranking_args(tokens: list[str], region: str) -> PersonalRankingArgs:
    """Parse ``[激奏] [我|uN|资料ID] [乐队|bandId=N] [S赛季]``.

    The leading region token is handled by the caller so it can also choose the
    render script. A short bare number is a season when the target is already
    known; a number that is a valid profile id for the region is a target.
    Omitting the ``激奏`` keyword defaults to Arena mode.
    """
    if not tokens:
        return PersonalRankingArgs("self", None, None, None, None)
    mode = unicodedata.normalize("NFKC", tokens[0]).strip().lower()
    if mode in {"激奏", "激奏舞台", "arena", "gekisou"}:
        index = 1
    elif mode in {"歌曲", "活动", "活動", "song", "music", "event"}:
        raise ValueError("目前支持「激奏」模式，例如：查排行 tw 激奏 我。")
    else:
        index = 0
    target_kind: str | None = None
    slot: int | None = None
    profile_id: str | None = None
    season_id: int | None = None
    band_query: str | None = None
    band_parts: list[str] = []
    explicit_band = False
    while index < len(tokens):
        token = unicodedata.normalize("NFKC", tokens[index]).strip()
        lowered = token.lower()
        if not token:
            index += 1
            continue
        if lowered in {"我", "自己", "本人", "me", "self"}:
            if target_kind is not None:
                raise ValueError("查询目标只能指定一次。")
            target_kind = "self"
            index += 1
            continue
        slot_match = re.fullmatch(r"u([1-9]\d?)", lowered)
        if slot_match:
            if target_kind is not None:
                raise ValueError("查询目标只能指定一次。")
            target_kind = "slot"
            slot = int(slot_match.group(1))
            index += 1
            continue
        season_match = re.fullmatch(r"(?:season|赛季|賽季)\s*[:=]?\s*([1-9]\d*)", token, re.IGNORECASE)
        if season_match is None:
            season_match = re.fullmatch(r"[sS]([1-9]\d*)", token)
        if season_match:
            if season_id is not None:
                raise ValueError("赛季只能指定一次。")
            parsed_season = parse_digits(season_match.group(1), max_digits=19)
            if parsed_season is None or parsed_season <= 0 or parsed_season > 2**63 - 1:
                raise ValueError("赛季必须是正整数。")
            season_id = parsed_season
            index += 1
            continue
        if re.fullmatch(r"[sS]\d+", token):
            raise ValueError("赛季必须是正整数，例如 S2。")
        if lowered in {"season", "赛季", "賽季"}:
            if season_id is not None or index + 1 >= len(tokens):
                raise ValueError("赛季请写成 S2 或 season=2。")
            raw = unicodedata.normalize("NFKC", tokens[index + 1]).strip()
            parsed_season = parse_digits(raw, max_digits=19) if raw.isdecimal() else None
            if parsed_season is None or parsed_season <= 0 or parsed_season > 2**63 - 1:
                raise ValueError("赛季必须是正整数。")
            season_id = parsed_season
            index += 2
            continue
        band_match = re.fullmatch(r"(?:band(?:id)?|乐队|樂隊)\s*[:=]\s*(.*)", token, re.IGNORECASE)
        if band_match:
            if explicit_band or band_parts:
                raise ValueError("乐队只能指定一次，请使用 bandId=<ID> 或乐队名称。")
            band_query = unicodedata.normalize("NFKC", band_match.group(1)).strip()
            if not band_query:
                raise ValueError("bandId 不能为空。")
            if re.fullmatch(r"-\d+", band_query):
                raise ValueError("bandId 必须是正整数或有效乐队名称。")
            explicit_band = True
            index += 1
            continue
        if lowered in {"band", "bandid", "乐队", "樂隊"}:
            if explicit_band or band_parts or index + 1 >= len(tokens):
                raise ValueError("用法：bandId=<乐队ID>，例如 bandId=1。")
            explicit_band = True
            index += 1
            band_query = unicodedata.normalize("NFKC", tokens[index]).strip()
            if not band_query or re.fullmatch(r"-\d+", band_query):
                raise ValueError("bandId 必须是正整数或有效乐队名称。")
            index += 1
            continue
        normalized = token.lstrip("#＃")
        if normalized.isdecimal():
            number = parse_digits(normalized, max_digits=19)
            if target_kind is None and validate_profile_id(region, normalized):
                target_kind = "profile"
                profile_id = normalized
            elif season_id is None:
                if number is None or number <= 0 or number > 2**63 - 1:
                    raise ValueError("赛季必须是正整数。")
                season_id = number
            else:
                raise ValueError("无法识别的数字参数；请用 S2 指定赛季，或直接填写资料 ID。")
            index += 1
            continue
        if explicit_band and band_query:
            raise ValueError("乐队只能指定一次，请使用 bandId=<ID> 或乐队名称。")
        band_parts.append(token)
        index += 1
    if explicit_band and band_parts:
        raise ValueError("乐队只能指定一次，请使用 bandId=<ID> 或乐队名称。")
    if band_parts:
        band_query = " ".join(band_parts).strip()
    if target_kind is None:
        target_kind = "self"
    return PersonalRankingArgs(target_kind, slot, profile_id, season_id, band_query)


def _parse_personal_ranking_response(
    data: dict[str, Any],
    region: str,
    season_id: int,
    band_id: int,
    profile_id: str,
) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise CloudError("ournotes-cloud 返回了无法识别的个人激奏排行格式", code="protocol")
    raw_rows = data.get("ranking")
    if not isinstance(raw_rows, list):
        raise CloudError("ournotes-cloud 返回了无法识别的个人激奏排行格式", code="protocol")

    def positive(value: Any, field: str, *, allow_zero: bool = False) -> int:
        number = _ranking_int(value)
        if number is None or (number < 0 if allow_zero else number <= 0):
            raise CloudError(f"ournotes-cloud 返回的个人激奏排行缺少有效的 {field}", code="protocol")
        return number

    rank = positive(data.get("rank"), "rank")
    point = positive(data.get("point"), "point", allow_zero=True)
    max_rank = positive(data.get("maxRank"), "maxRank")
    window_start = positive(data.get("windowStart"), "windowStart")
    window_end = positive(data.get("windowEnd"), "windowEnd")
    if window_end < window_start:
        raise CloudError("ournotes-cloud 返回的个人激奏排行窗口无效", code="protocol")
    if bounded_text(data.get("profileId"), 128) != profile_id:
        raise CloudError("ournotes-cloud 返回了其他玩家的个人激奏排行", code="protocol")
    rows: list[dict[str, Any]] = []
    previous_point: int | None = None
    self_row: dict[str, Any] | None = None
    self_index: int | None = None
    for row_index, raw_row in enumerate(raw_rows[: MAX_RANKS * 10]):
        if not isinstance(raw_row, dict):
            raise CloudError("ournotes-cloud 返回了无法识别的个人激奏排行记录", code="protocol")
        row_rank = positive(raw_row.get("rank"), "rank")
        row_point = positive(raw_row.get("point"), "point", allow_zero=True)
        profile = raw_row.get("profile")
        if not isinstance(profile, dict):
            raise CloudError("ournotes-cloud 返回的个人激奏排行缺少玩家资料", code="protocol")
        name = bounded_text(profile.get("name"), 64) or "未知玩家"
        row_profile_id = bounded_text(profile.get("profileId"), 128)
        favorite = profile.get("favoriteMemberCard")
        favorite = favorite if isinstance(favorite, dict) else {}
        favorite_id = _ranking_int(favorite.get("cardId")) or 0
        rank_exp = _ranking_int(profile.get("rankExp")) or 0
        deck = raw_row.get("deck")
        deck = deck if isinstance(deck, dict) else {}
        total_power = _ranking_int(deck.get("totalPower"))
        total_power_label = f"{total_power:,}" if total_power is not None and total_power > 0 else ""
        raw_cards = deck.get("cards") if isinstance(deck.get("cards"), list) else []
        card_entries: list[tuple[int, int]] = []
        for idx, slot_item in enumerate(raw_cards[:32]):
            if not isinstance(slot_item, dict):
                continue
            member_ref = slot_item.get("memberCard")
            if not isinstance(member_ref, dict):
                continue
            cid = _ranking_int(member_ref.get("cardId"))
            if cid is not None and cid > 0:
                slot_idx = _ranking_int(slot_item.get("slot"))
                card_entries.append((slot_idx if slot_idx is not None else idx, cid))
        card_entries.sort(key=lambda item: item[0])
        card_ids = [cid for _, cid in card_entries[:5]]
        gap: int | None = None
        if previous_point is not None:
            gap = previous_point - row_point
        previous_point = row_point
        gap_label = ""
        if gap is not None and gap != 0:
            # "距前一名" is a distance, not a signed score delta: always show
            # the positive magnitude. Equal points are covered by tied/并列.
            gap_label = f"{abs(gap):,}"
        is_self = bool(raw_row.get("isSelf")) or row_profile_id == profile_id
        diff_self = row_point - point
        diff_self_label = ""
        if not is_self and diff_self != 0:
            diff_self_label = f"{diff_self:+,}"
        entry = {
            "rank": row_rank,
            "rank_label": f"#{row_rank}",
            "tied": bool(raw_row.get("tied")),
            "point": row_point,
            "point_label": _format_public_int_label(str(row_point)),
            "gap": gap,
            "gap_label": gap_label,
            "diff_self": diff_self,
            "diff_self_label": diff_self_label,
            "is_self": is_self,
            "profile_id": row_profile_id,
            "name": name,
            "rank_exp": rank_exp,
            "player_rank": None,
            "favorite_card_id": favorite_id,
            "deck_name": bounded_text(deck.get("name"), 64),
            "total_power": total_power,
            "total_power_label": total_power_label,
            "deck_card_ids": card_ids,
            "deck_cards": [],
            "top": 0 < row_rank <= 3,
        }
        if is_self:
            self_row = entry
            self_index = row_index
        rows.append(entry)
    if self_row is None:
        raise CloudError("ournotes-cloud 返回的个人激奏排行未包含本人", code="protocol")
    if len(rows) > MAX_RANKS:
        if self_index is not None and self_index >= MAX_RANKS:
            rows = rows[: MAX_RANKS - 1] + [self_row]
        else:
            rows = rows[:MAX_RANKS]
    return {
        "region": region,
        "season_id": season_id,
        "band_id": band_id,
        "profile_id": profile_id,
        "rank": rank,
        "point": point,
        "point_label": _format_public_int_label(str(point)),
        "max_rank": max_rank,
        "max_rank_label": _format_public_int_label(str(max_rank)),
        "window_start": window_start,
        "window_end": window_end,
        "observed_at": _ranking_int(data.get("observedAt")) or 0,
        "rows": rows,
    }


def _format_personal_ranking(
    region: str,
    band_label: str,
    season_id: int,
    parsed: dict[str, Any],
) -> str:
    label = REGIONS[region].label if region in REGIONS else region
    lines = [
        f"激奏舞台 · 个人排行 · {label} · 赛季 {season_id} · {band_label}",
        f"第 {parsed['window_start']}–{parsed['window_end']} 名 · 榜单末名 {parsed['max_rank_label']} · 竞技场积分 {parsed['point_label']}",
    ]
    for row in parsed["rows"]:
        marker = " ▶" if row["is_self"] else ""
        rank_text = f"Rank {row['player_rank']}" if row["player_rank"] else ""
        gap_text = f" · 距前 {row['gap_label']}" if row["gap_label"] else ""
        details = " · ".join(part for part in (rank_text, row.get("band_name", "")) if part)
        detail_text = f"（{details}）" if details else ""
        lines.append(
            f"#{row['rank']}{marker} {row['name']}{detail_text}  "
            f"{row['point_label']}{gap_text}"
        )
    return "\n".join(lines)


def _ordered_ranking_rows(raw: Any) -> list[tuple[int, dict[str, Any]]]:
    rows: list[tuple[int, dict[str, Any]]] = []
    raw_rows = raw if isinstance(raw, list) else []
    for row in raw_rows[: MAX_RANKS * 10]:
        if isinstance(row, dict):
            rank = _ranking_int(row.get("rank"))
            if rank is not None and rank > 0:
                rows.append((rank, row))
    return sorted(rows, key=lambda item: item[0])


_CHART_PALETTE: tuple[str, ...] = (
    "#0072C2",
    "#D3487A",
    "#006D38",
    "#8F57B6",
    "#D97706",
    "#0891B2",
    "#E11D48",
    "#4F46E5",
)
_PRIORITY_CHART_RANKS: tuple[int, ...] = (1, 10, 50, 100, 300, 500, 1000, 5000, 10000, 50000)
_HISTORY_STEP_LABELS: dict[str, str] = {"5m": "5 分钟", "1h": "1 小时", "1d": "1 天"}
_HISTORY_MAX_SERIES = 64
_HISTORY_MAX_POINTS_PER_RANK = 2048
_HISTORY_MAX_GAPS = 2048


def _select_chart_ranks(ranks: list[int], limit: int = 6) -> list[int]:
    """Pick up to ``limit`` representative ascending ranks for line charts."""
    ordered = sorted({int(r) for r in ranks if int(r) > 0})
    if len(ordered) <= limit:
        return ordered
    picked: list[int] = [r for r in _PRIORITY_CHART_RANKS if r in ordered]
    if len(picked) > limit:
        step = (len(picked) - 1) / max(1, limit - 1)
        picked = [picked[round(i * step)] for i in range(limit)]
    elif len(picked) < limit:
        remaining = [r for r in ordered if r not in picked]
        need = limit - len(picked)
        if len(remaining) <= need:
            picked.extend(remaining)
        else:
            step = (len(remaining) - 1) / max(1, need - 1) if need > 1 else 0.0
            for i in range(need):
                picked.append(remaining[round(i * step)])
    return sorted(set(picked))[:limit]


def _ranking_ts(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            num = float(value)
        except (OverflowError, ValueError):
            return None
        return num if math.isfinite(num) and num > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if len(text) > 64:
            return None
        try:
            num = float(text)
            return num if math.isfinite(num) and num > 0 else None
        except (ValueError, OverflowError):
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
                return dt.timestamp() if dt.timestamp() > 0 else None
            except ValueError:
                return None
    return None


def _format_compact_metric(value: float) -> str:
    sign = "-" if value < 0 else ""
    av = abs(value)
    if av >= 100_000_000:
        return f"{sign}{av / 100_000_000:.2f}亿"
    if av >= 10_000:
        wan = av / 10_000
        if wan >= 100 or abs(wan - round(wan)) < 0.05:
            return f"{sign}{int(round(wan)):,}万"
        return f"{sign}{wan:.1f}万"
    return f"{sign}{int(round(av)):,}"


def _nice_ceil(value: float) -> float:
    if value <= 0 or not math.isfinite(value):
        return 100.0
    exp = math.floor(math.log10(value))
    base = 10.0 ** exp
    frac = value / base
    for mult in (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if frac <= mult + 1e-9:
            return mult * base
    return 10.0 * base


def _nice_floor(value: float) -> float:
    if value <= 0 or not math.isfinite(value):
        return 0.0
    exp = math.floor(math.log10(value))
    base = 10.0 ** exp
    frac = value / base
    for mult in (10.0, 8.0, 6.0, 5.0, 4.0, 3.0, 2.5, 2.0, 1.5, 1.2, 1.0):
        if frac >= mult - 1e-9:
            return mult * base
    return 0.0


def _compute_night_bands(lo_t: float, hi_t: float, tz_name: str) -> list[tuple[float, float]]:
    """Return clipped local 00:00-06:00 Unix intervals for day/night chart shading."""
    span = hi_t - lo_t
    if span <= 0 or span > 14 * 86400:
        return []
    try:
        tz = ZoneInfo(tz_name)
    except Exception:  # noqa: BLE001
        return []
    start_dt = datetime.fromtimestamp(lo_t, tz=timezone.utc).astimezone(tz)
    day_cursor = datetime(start_dt.year, start_dt.month, start_dt.day, 0, 0, 0, tzinfo=tz) - timedelta(days=1)
    bands: list[tuple[float, float]] = []
    for _ in range(16):
        n0 = day_cursor.timestamp()
        n1 = (day_cursor + timedelta(hours=6)).timestamp()
        if n0 >= hi_t:
            break
        c0, c1 = max(lo_t, n0), min(hi_t, n1)
        if c1 > c0:
            bands.append((c0, c1))
        day_cursor += timedelta(days=1)
    return bands


def _monotone_cubic_svg_path(pts: list[tuple[float, float]]) -> str:
    """Build a Fritsch-Carlson monotone cubic Bezier SVG path (zero overshoot)."""
    n = len(pts)
    if n == 0:
        return ""
    if n == 1:
        return ""
    if n == 2:
        return f"M {pts[0][0]:.1f},{pts[0][1]:.1f} L {pts[1][0]:.1f},{pts[1][1]:.1f}"

    dxs = [pts[i + 1][0] - pts[i][0] for i in range(n - 1)]
    slopes = [
        (pts[i + 1][1] - pts[i][1]) / dxs[i] if dxs[i] > 1e-9 else 0.0
        for i in range(n - 1)
    ]
    tangents = [0.0] * n
    tangents[0] = slopes[0]
    tangents[-1] = slopes[-1]
    for i in range(1, n - 1):
        if slopes[i - 1] * slopes[i] <= 0:
            tangents[i] = 0.0
        else:
            tangents[i] = 0.5 * (slopes[i - 1] + slopes[i])
    for i in range(n - 1):
        dk = slopes[i]
        if abs(dk) < 1e-12:
            tangents[i] = 0.0
            tangents[i + 1] = 0.0
            continue
        ak = tangents[i] / dk
        bk = tangents[i + 1] / dk
        sq = ak * ak + bk * bk
        if sq > 9.0:
            tau = 3.0 / math.sqrt(sq)
            tangents[i] = tau * ak * dk
            tangents[i + 1] = tau * bk * dk

    parts = [f"M {pts[0][0]:.1f},{pts[0][1]:.1f}"]
    for i in range(n - 1):
        dx = dxs[i] / 3.0
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        cx1 = x0 + dx
        cy1 = y0 + tangents[i] * dx
        cx2 = x1 - dx
        cy2 = y1 - tangents[i + 1] * dx
        parts.append(f"C {cx1:.1f},{cy1:.1f} {cx2:.1f},{cy2:.1f} {x1:.1f},{y1:.1f}")
    return " ".join(parts)


def _format_axis_time(seconds: float, tz_name: str, *, include_date: bool) -> str:
    dt = datetime.fromtimestamp(seconds, tz=timezone.utc).astimezone(ZoneInfo(tz_name))
    return dt.strftime("%m-%d %H:%M" if include_date else "%H:%M")


def _render_smooth_svg_chart(
    series_list: list[tuple[int, str, list[tuple[float, int]]]],
    gaps: list[tuple[float, float]],
    tz_name: str,
    t_min: float,
    t_max: float,
    *,
    title: str,
    subtitle: str,
    empty_text: str,
    width: int = 1000,
    height: int = 250,
    unit_suffix: str = "",
) -> dict[str, Any]:
    pad_l, pad_r, pad_t, pad_b = 88, 24, 16, 36
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    non_empty = [(r, c, pts) for r, c, pts in series_list if pts]
    if not non_empty:
        return {
            "title": title,
            "subtitle": subtitle,
            "empty_text": empty_text,
            "width": width,
            "height": height,
            "pad_l": pad_l,
            "pad_r": pad_r,
            "pad_t": pad_t,
            "plot_h": plot_h,
            "gaps": [],
            "y_ticks": [],
            "x_ticks": [],
            "curves": [],
        }

    lo_t, hi_t = t_min, t_max
    if hi_t <= lo_t:
        lo_t -= 1800.0
        hi_t += 1800.0
    t_span = hi_t - lo_t

    all_vals = [v for _, _, pts in non_empty for _, v in pts]
    v_min = min(all_vals)
    v_max = max(all_vals)
    if v_min >= 0:
        if v_min > 0 and v_max > v_min and (v_max - v_min) < v_max * 0.45:
            pad_span = max((v_max - v_min) * 0.14, v_max * 0.02)
            y_min = _nice_floor(max(0.0, v_min - pad_span))
            y_max = _nice_ceil(v_max + pad_span)
        else:
            y_min = 0.0
            y_max = _nice_ceil(max(v_max * 1.08, 10.0))
    else:
        y_min = -_nice_ceil(max(abs(v_min) * 1.08, 10.0))
        y_max = _nice_ceil(max(v_max * 1.08, 10.0)) if v_max > 0 else 0.0
    y_span = max(1.0, y_max - y_min)

    def to_x(t_val: float) -> float:
        return pad_l + ((t_val - lo_t) / t_span) * plot_w

    def to_y(val: float) -> float:
        return pad_t + plot_h - ((val - y_min) / y_span) * plot_h

    y_zero = to_y(0.0 if y_min <= 0 <= y_max else y_min)
    y_ticks = []
    for i in range(5):
        val = y_min + y_span * i / 4.0
        y_ticks.append(
            {
                "y": round(to_y(val), 1),
                "label": _format_compact_metric(val) + unit_suffix,
            }
        )

    multi_day = t_span > 86400
    x_ticks = []
    for i in range(5):
        tv = lo_t + t_span * i / 4.0
        anchor = "start" if i == 0 else ("end" if i == 4 else "middle")
        x_ticks.append(
            {
                "x": round(to_x(tv), 1),
                "anchor": anchor,
                "label": _format_axis_time(tv, tz_name, include_date=multi_day or i in (0, 4)),
            }
        )

    night_rects = []
    for n0, n1 in _compute_night_bands(lo_t, hi_t, tz_name):
        x0, x1 = to_x(n0), to_x(n1)
        if x1 - x0 >= 3.0:
            night_rects.append({"x": round(x0, 1), "w": round(x1 - x0, 1)})

    gap_rects = []
    for g0, g1 in gaps:
        cg0, cg1 = max(lo_t, g0), min(hi_t, g1)
        if cg1 > cg0:
            x0, x1 = to_x(cg0), to_x(cg1)
            gap_rects.append({"x": round(x0, 1), "w": round(max(2.0, x1 - x0), 1)})

    show_area = len(non_empty) <= 4
    curves = []
    for rank, color, pts in non_empty:
        intervals = sorted(t1 - t0 for (t0, _), (t1, _) in zip(pts, pts[1:]) if t1 > t0)
        med_dt = intervals[len(intervals) // 2] if len(intervals) >= 3 else 0.0
        split_threshold = max(med_dt * 3.5, 7200.0) if med_dt > 0 else 0.0

        chunks: list[list[tuple[float, int]]] = [[pts[0]]]
        for prev_pt, cur_pt in zip(pts, pts[1:]):
            t0, _ = prev_pt
            t1, _ = cur_pt
            crosses_gap = any(g0 < t1 and g1 > t0 and (g1 - g0) > max(med_dt * 1.5, 3600.0) for g0, g1 in gaps)
            too_wide = split_threshold > 0 and (t1 - t0) > split_threshold
            if crosses_gap or too_wide:
                chunks.append([cur_pt])
            else:
                chunks[-1].append(cur_pt)

        segments = []
        dots = []
        for chunk in chunks:
            pts_px = [(to_x(t), to_y(float(v))) for t, v in chunk]
            if len(pts_px) == 1:
                dots.append({"cx": round(pts_px[0][0], 1), "cy": round(pts_px[0][1], 1)})
                continue
            path_d = _monotone_cubic_svg_path(pts_px)
            area_d = ""
            if show_area and path_d:
                area_d = f"{path_d} L {pts_px[-1][0]:.1f},{y_zero:.1f} L {pts_px[0][0]:.1f},{y_zero:.1f} Z"
            segments.append({"path_d": path_d, "area_d": area_d})

        last_t, last_v = pts[-1]
        end_dot = {"cx": round(to_x(last_t), 1), "cy": round(to_y(float(last_v)), 1)}
        curves.append(
            {
                "rank": rank,
                "color": color,
                "latest_label": _format_compact_metric(float(last_v)) + unit_suffix,
                "segments": segments,
                "dots": dots,
                "end_dot": end_dot,
            }
        )

    return {
        "title": title,
        "subtitle": subtitle,
        "empty_text": empty_text,
        "width": width,
        "height": height,
        "pad_l": pad_l,
        "pad_r": pad_r,
        "pad_t": pad_t,
        "plot_h": plot_h,
        "night_bands": night_rects,
        "gaps": gap_rects,
        "y_ticks": y_ticks,
        "x_ticks": x_ticks,
        "curves": curves,
    }


def _build_ranking_history_view(
    data: dict[str, Any],
    tz_name: str,
    step: str,
    *,
    max_curves: int = 6,
    score_height: int = 260,
    speed_height: int = 230,
) -> dict[str, Any]:
    raw_series = _ordered_ranking_rows(data.get("series"))[:_HISTORY_MAX_SERIES]
    parsed_by_rank: list[tuple[int, list[tuple[float, int]]]] = []
    for rank, item in raw_series:
        pts_map: dict[float, int] = {}
        raw_points = item.get("points") if isinstance(item.get("points"), list) else []
        for pt in raw_points[:_HISTORY_MAX_POINTS_PER_RANK]:
            if not isinstance(pt, dict):
                continue
            ts = _ranking_ts(pt.get("t") if pt.get("t") is not None else (pt.get("sampledAt") or pt.get("ts")))
            score = _ranking_int(pt.get("score"))
            if ts is not None and score is not None:
                pts_map[ts] = score
        pts = sorted(pts_map.items(), key=lambda pair: pair[0])
        parsed_by_rank.append((rank, pts))

    non_empty_ranks = [rank for rank, pts in parsed_by_rank if pts]
    plotted_ranks = _select_chart_ranks(non_empty_ranks, limit=max_curves)
    color_map = {
        rank: _CHART_PALETTE[idx % len(_CHART_PALETTE)]
        for idx, rank in enumerate(plotted_ranks)
    }

    gaps: list[tuple[float, float]] = []
    raw_gaps = data.get("gaps") if isinstance(data.get("gaps"), list) else []
    for gap in raw_gaps[:_HISTORY_MAX_GAPS]:
        if not isinstance(gap, dict):
            continue
        g0 = _ranking_ts(gap.get("from") if gap.get("from") is not None else gap.get("start"))
        g1 = _ranking_ts(gap.get("to") if gap.get("to") is not None else gap.get("end"))
        if g0 is not None and g1 is not None and g1 > g0:
            gaps.append((g0, g1))

    all_ts = [t for _, pts in parsed_by_rank for t, _ in pts]
    t_min = min(all_ts) if all_ts else 0.0
    t_max = max(all_ts) if all_ts else 0.0

    score_series: list[tuple[int, str, list[tuple[float, int]]]] = []
    speed_series: list[tuple[int, str, list[tuple[float, int]]]] = []
    summary_rows: list[dict[str, Any]] = []
    summary_by_rank: dict[int, dict[str, Any]] = {}

    for rank, pts in parsed_by_rank[:LIST_ITEM_LIMIT]:
        color = color_map.get(rank, "")
        intervals = sorted(t1 - t0 for (t0, _), (t1, _) in zip(pts, pts[1:]) if t1 > t0)
        med_dt = intervals[len(intervals) // 2] if len(intervals) >= 3 else 0.0
        split_threshold = max(med_dt * 3.5, 7200.0) if med_dt > 0 else 0.0
        spd_pts: list[tuple[float, int]] = []
        for (t0, s0), (t1, s1) in zip(pts, pts[1:]):
            if t1 <= t0:
                continue
            crosses_gap = any(g0 < t1 and g1 > t0 and (g1 - g0) > max(med_dt * 1.5, 3600.0) for g0, g1 in gaps)
            too_wide = split_threshold > 0 and (t1 - t0) > split_threshold
            if crosses_gap or too_wide:
                continue
            spd_pts.append((t1, round((s1 - s0) * 3600 / (t1 - t0))))
        if rank in color_map:
            score_series.append((rank, color, pts))
            if spd_pts:
                speed_series.append((rank, color, spd_pts))

        if not pts:
            row_info = {"rank": rank, "color": color, "missing": True, "point_count": 0}
            summary_rows.append(row_info)
            summary_by_rank[rank] = row_info
            continue
        start_score = pts[0][1]
        end_score = pts[-1][1]
        change = end_score - start_score
        total_dt = pts[-1][0] - pts[0][0]
        avg_speed = round(change * 3600 / total_dt) if total_dt > 0 else None
        latest_speed = spd_pts[-1][1] if spd_pts else None
        row_info = {
            "rank": rank,
            "color": color,
            "missing": False,
            "point_count": len(pts),
            "start_score": start_score,
            "end_score": end_score,
            "change": change,
            "change_label": f"{'+' if change > 0 else ''}{_format_compact_metric(float(change))}",
            "avg_speed": avg_speed,
            "avg_speed_label": f"{_format_compact_metric(float(avg_speed))}/h" if avg_speed is not None else "",
            "latest_speed": latest_speed,
            "latest_speed_label": f"{_format_compact_metric(float(latest_speed))}/h" if latest_speed is not None else "",
        }
        summary_rows.append(row_info)
        summary_by_rank[rank] = row_info

    step_label = _HISTORY_STEP_LABELS.get(step, step)
    score_chart = _render_smooth_svg_chart(
        score_series,
        gaps,
        tz_name,
        t_min,
        t_max,
        title="点数走势",
        subtitle=f"时间轴累计点数 · 粒度 {step_label}",
        empty_text="暂无足够的历史点数采样数据",
        height=score_height,
    )
    speed_chart = _render_smooth_svg_chart(
        speed_series,
        gaps,
        tz_name,
        t_min,
        t_max,
        title="时速 / 增量走势",
        subtitle="每小时增量 (pt/h)",
        empty_text="需要至少 2 个采样点才可计算时速变化曲线",
        height=speed_height,
        unit_suffix="/h",
    )
    for chart in (score_chart, speed_chart):
        is_speed_chart = chart is speed_chart
        for curve in chart.get("curves", []):
            info = summary_by_rank.get(curve["rank"], {})
            curve["change_label"] = "" if is_speed_chart else info.get("change_label", "")
            curve["avg_speed_label"] = info.get("avg_speed_label", "")

    span_label = ""
    if t_min > 0 and t_max > 0:
        span_label = (
            f"{_format_axis_time(t_min, tz_name, include_date=True)}"
            f" ~ {_format_axis_time(t_max, tz_name, include_date=True)}"
        )
    return {
        "score_chart": score_chart,
        "speed_chart": speed_chart,
        "rows": summary_rows,
        "row_total": len(parsed_by_rank),
        "span_label": span_label,
    }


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
    temporary = path.with_name(
        f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.part"
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_bytes(data)
        os.replace(temporary, path)
        return True
    except OSError:
        _discard(temporary)
        return False


def _as_int(value: Any, default: int) -> int:
    return coerce_int(value, default)


_MAIN_STORY_COMMANDS = {
    "主线剧情",
    "主線劇情",
    "主线总结",
    "主線總結",
    "主线故事",
    "主線故事",
    "main-story",
    "mainstory",
}
_MAIN_STORY_PREFIXES = (
    "主线剧情",
    "主線劇情",
    "主线故事",
    "主線故事",
    "主线总结",
    "主線總結",
    "主线",
    "主線",
    "main-story",
    "mainstory",
)
_CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "兩": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}


def _story_chapter_number(value: str) -> int | None:
    """Parse ``1`` / ``第1章`` / ``第一章`` / ``主线1`` as a chapter id."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or "")).strip()
    if not text:
        return None
    for prefix in ("主线剧情", "主線劇情", "主线故事", "主線故事", "主线", "主線"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    match = re.fullmatch(r"第?([0-9]+|[零一二两兩三四五六七八九十]+)章?", text)
    if not match:
        return None
    token = match.group(1)
    if token.isdigit():
        number = parse_digits(token, max_digits=9) or 0
    elif "十" in token:
        left, _, right = token.partition("十")
        if left not in _CN_DIGITS and left not in {"", "一", "二", "两", "兩", "三"}:
            return None
        if right not in _CN_DIGITS and right != "":
            return None
        tens = 1 if not left else _CN_DIGITS.get(left, 0)
        ones = _CN_DIGITS.get(right, 0) if right else 0
        number = tens * 10 + ones
    else:
        number = _CN_DIGITS.get(token, -1)
    return number if number > 0 else None


def _format_story_chapter_list(chapters: list[Any], prefix: str) -> str:
    lines = ["主线剧情章节："]
    for chapter in chapters:
        kind = (
            "特别篇"
            if getattr(chapter, "is_special", False)
            else (getattr(chapter, "band_name", "") or "主线")
        )
        lines.append(
            f"#{chapter.id} {chapter.name}（{kind} · {len(getattr(chapter, 'episodes', []) or [])} 话）"
        )
    lines.append(
        f"发送「{prefix}剧情总结 主线 <章节ID或关键词>」生成 AI 总结，"
        f"例如「{prefix}剧情总结 主线 1」。"
    )
    return "\n".join(lines)


_STORY_REFRESH_TOKENS = {
    "刷新",
    "refresh",
    "重生成",
    "重新生成",
    "重新总结",
    "重新總結",
}


def _parse_adv_digits(digits: str) -> int | None:
    if not digits or not digits.isascii() or not digits.isdigit():
        return None
    if len(digits) > 10:
        return 10_000_000_000
    try:
        return int(digits)
    except ValueError:
        return None


def _parse_story_summary_args(args: str) -> tuple[str, list[str], int | None, bool]:
    """Parse story-summary arguments into (query, query_tokens, adv_id, refresh)."""
    raw_tokens = [
        token
        for token in re.split(r"\s+", unicodedata.normalize("NFKC", args or "").strip())
        if token
    ]
    refresh = False
    query_tokens: list[str] = []
    for token in raw_tokens:
        if token.lower() in _STORY_REFRESH_TOKENS:
            refresh = True
        else:
            query_tokens.append(token)
    query = " ".join(query_tokens).strip()
    adv_id: int | None = None
    if query:
        adv_match = re.fullmatch(r"(?:advid|adv)?#?(\d+)", query, re.IGNORECASE)
        if adv_match:
            parsed = _parse_adv_digits(adv_match.group(1))
            if parsed is not None and (
                query.lower().startswith(("adv", "advid")) or parsed >= 10000
            ):
                adv_id = parsed
        if adv_id is None and (
            len(query_tokens) == 2
            and query_tokens[0].lower() in {"adv", "advid"}
            and query_tokens[1].isdigit()
        ):
            adv_id = _parse_adv_digits(query_tokens[1])
    return query, query_tokens, adv_id, refresh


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
        # Player profile state: bindings are tiny, card pages are cached on
        # disk, and the parsed save summary stays in memory only.
        self.profile_card_dir = self.data_dir / "profile_cards"
        self.profile_card_dir.mkdir(parents=True, exist_ok=True)
        self.binding_store = ScopedBindingStore(
            self.data_dir / "profile_bindings_v2.json", self.data_dir / "profile_bindings.json"
        )
        self._profile_client: MoeNotesClient | None = None
        self._profile_client_key: tuple[str, str] = ("", "")
        self._cloud_client: CloudClient | None = None
        self._cloud_client_key: tuple[str, str] = ("", "")
        # Bumped whenever an online client is rebuilt; cache keys include it
        # so a reused object id can never alias an old client's cached data.
        self._client_generation = 0
        self._deck_catalogs: dict[str, dict[str, Any]] = {}
        self._deck_catalog_loaded: dict[str, float] = {}
        self.deck_history = DeckHistoryStore(self.data_dir / "deck_history.json")
        self._profile_bundles: OrderedDict[tuple[str, str, int | None], ProfileBundle] = OrderedDict()
        self._profile_deck_skip_until: dict[tuple[str, int, str], float] = {}
        self._save_summaries: OrderedDict[tuple[str, Actor, SaveAccess, str], SaveSummary] = OrderedDict()
        self._profile_cooldowns: BoundedTTLDict[str, float] = BoundedTTLDict(maxsize=4096)
        self._user_default_regions: BoundedTTLDict[str, str] = BoundedTTLDict(maxsize=4096, ttl=3600.0)
        self._user_default_region_retry: BoundedTTLDict[str, float] = BoundedTTLDict(maxsize=4096, ttl=60.0)
        self._user_default_scripts: BoundedTTLDict[str, str] = BoundedTTLDict(maxsize=4096, ttl=3600.0)
        self.script_preferences = ScriptPreferenceStore(self.data_dir / "default_scripts.json")
        self.privacy_store = UserPrivacyStore(self.data_dir / "privacy_settings.json")
        self.alias_store = _bdon_aliases.CommunityAliasStore(
            self.data_dir / "community_aliases.json"
        )
        _bdon_aliases.set_community_store(self.alias_store)
        self._binding_save_versions: BoundedTTLDict[int, str] = BoundedTTLDict(
            maxsize=4096, ttl=1800.0
        )
        self._legacy_binding_notified: BoundedSet[str] = BoundedSet(maxsize=4096)
        self._binding_link_tasks: dict[str, asyncio.Task[None]] = {}
        self._deck_tasks: dict[str, asyncio.Task[None]] = {}
        self._binding_link_generation: BoundedTTLDict[str, int] = BoundedTTLDict(maxsize=4096)
        # Short-lived, bounded state for QQ button-driven unbind confirmation.
        # Manual ``解绑存档 uN/资料ID/全部`` never enters this map.
        self._unbind_button_states: BoundedTTLDict[str, _UnbindButtonState] = BoundedTTLDict(
            maxsize=512, ttl=120.0
        )
        # storage_key -> (invite, code, deadline_monotonic, origin, cloud)
        self._binding_link_prompts: dict[str, tuple[str, str, float, str, Any]] = {}
        self._binding_link_locks: dict[str, asyncio.Lock] = {}
        self._character_rank_sync_attempted_at: BoundedTTLDict[str, float] = BoundedTTLDict(maxsize=64, ttl=3600.0)
        # (storage_key, client_key) -> {binding_id: (state, note, expires_at_monotonic)}
        self._binding_save_cache: dict[
            tuple[str, str], dict[int, tuple[str, str, float]]
        ] = {}
        self._closing = False
        self._qq_buttons = QQButtonSender()
        self._story_summary_cooldowns: BoundedTTLDict[str, float] = BoundedTTLDict(maxsize=4096)
        self.story_summary_store = StorySummaryStore(self.data_dir / "story_summaries.json")
        self.story_summary_service = StorySummaryService(
            self.story_summary_store,
            self._fetch_story_bytes,
            self._story_llm_call,
            site_base=str(self.config.get("story_site_base") or DEFAULT_STORY_SITE_BASE),
            timeout=float(max(10, _as_int(self.config.get("story_summary_timeout"), 90))),
        )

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
                output_dir=self.data_dir / "renders",
                prefer_direct=bool(self.config.get("prefer_direct_render", False)),
            ),
        )
        self.renderer.version_provider = self._render_version
        self._metrics_exporter: MetricsExporter | None = None
        if self.config.get("render_metrics_enabled") is True:
            self._metrics_exporter = MetricsExporter(self.renderer.metrics_text)
        self._startup_task: asyncio.Task[Any] | None = None
        self._poll_task: asyncio.Task[Any] | None = None
        self._daily_task: asyncio.Task[Any] | None = None
        self._private_cleanup_task: asyncio.Task[Any] | None = None
        self._http_session: aiohttp.ClientSession | None = None
        import weakref
        self._download_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._startup_sync_delay_range: tuple[float, float] = (20.0, 45.0)
        self._ranking_sync_hashes: dict[str, str] = {}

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
    def _clear_private_renders(self) -> None:
        """Remove short-lived private render files on startup/shutdown."""
        directory = self.data_dir / "renders" / "private"
        try:
            for path in directory.glob("bdon-*"):
                try:
                    path.unlink()
                except OSError:
                    continue
        except OSError:
            return

    async def _cleanup_private_renders_once(self) -> int:
        return await asyncio.to_thread(
            cleanup_private_renders, self.data_dir / "renders"
        )

    async def _private_render_cleanup_loop(self) -> None:
        while not self._closing:
            try:
                await self._cleanup_private_renders_once()
            except Exception as exc:  # noqa: BLE001 - cleanup must never break the bot
                logger.warning("[bdon] private render cleanup failed: %s", type(exc).__name__)
            await asyncio.sleep(60.0)

    async def initialize(self) -> None:
        self._closing = False
        self._clear_private_renders()
        try:
            await asyncio.to_thread(self.alias_store.all_song_aliases)
        except Exception:  # noqa: BLE001 - alias metadata is optional
            pass
        if self._private_cleanup_task is None or self._private_cleanup_task.done():
            self._private_cleanup_task = asyncio.create_task(
                self._private_render_cleanup_loop()
            )
        if self._get_cloud_client() is None:
            try:
                await self.binding_store.migrate()
            except (OSError, ValueError):
                logger.warning("[bdon] public bookmark migration failed; explicit profile queries remain available")
        elif self.binding_store.path.is_file():
            logger.info(
                "[bdon] cloud_base configured; keeping legacy %s read-only for user migration guidance",
                self.binding_store.path.name,
            )
        if self._metrics_exporter is not None:
            port = _as_int(self.config.get("render_metrics_port"), DEFAULT_METRICS_PORT)
            try:
                await self._metrics_exporter.start(port)
            except (OSError, ValueError):
                logger.warning("[bdon] could not start the loopback render metrics listener")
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
        default_prefix = str(self.config.get("default_region") or "").strip().lower()
        global_region, global_script = resolve_region(
            default_prefix if default_prefix in REGION_ALIASES else ""
        )
        logger.info(
            "[bdon] initialized; global default region %s (%s)",
            global_region,
            global_script,
        )

    async def terminate(self) -> None:
        self._closing = True
        cancel_music_data_refresh_tasks()
        self._binding_link_generation.clear()
        self._binding_link_prompts.clear()
        self._binding_link_locks.clear()
        self._binding_save_cache.clear()
        self._unbind_button_states.clear()
        binding_tasks = list(self._binding_link_tasks.values())
        self._binding_link_tasks.clear()
        for task in binding_tasks:
            if not task.done():
                task.cancel()
        if binding_tasks:
            await asyncio.gather(*binding_tasks, return_exceptions=True)
        deck_tasks = list(self._deck_tasks.values())
        self._deck_tasks.clear()
        for task in deck_tasks:
            if not task.done():
                task.cancel()
        if deck_tasks:
            await asyncio.gather(*deck_tasks, return_exceptions=True)
        if self._metrics_exporter is not None:
            await self._metrics_exporter.close()
        tasks = [
            task
            for task in (
                self._startup_task,
                self._poll_task,
                self._daily_task,
                self._private_cleanup_task,
            )
            if task and not task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._startup_task = None
        self._poll_task = None
        self._daily_task = None
        self._private_cleanup_task = None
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
        self._clear_private_renders()
        if self._profile_client is not None:
            await self._profile_client.close()
            self._profile_client = None
        self._profile_client_key = ("", "")
        if self._cloud_client is not None:
            await self._cloud_client.close()
            self._cloud_client = None
        self._cloud_client_key = ("", "")
        self._deck_catalogs.clear()
        self._deck_catalog_loaded.clear()
        self._profile_bundles.clear()
        self._profile_deck_skip_until.clear()
        self._save_summaries.clear()
        self._profile_cooldowns.clear()
        self._story_summary_cooldowns.clear()
        self._user_default_regions.clear()
        self._user_default_region_retry.clear()
        self._user_default_scripts.clear()
        self.script_preferences.drop_cache()
        self.privacy_store.drop_cache()
        self._binding_save_versions.clear()
        self._legacy_binding_notified.clear()
        self._qq_buttons.clear_cache()
        clear_card_uri_cache()
        _bdon_aliases.set_community_store(None)
        _bdon_aliases.clear_cache()
        _bdon_icons.clear_cache()
        logger.info("[bdon] terminated; tasks cancelled and caches cleared")

    async def _sync_ranking_calendar_best_effort(
        self, regions: list[str] | None = None
    ) -> None:
        """Push MasterEvent windows to moenotes-ranking when MasterData loads or updates."""
        cloud = self._get_cloud_client()
        sync_fn = getattr(cloud, "sync_ranking_events", None) if cloud is not None else None
        if not callable(sync_fn):
            return
        targets = [r for r in (regions or list(REGIONS)) if r in REGIONS]
        for region in targets:
            if not self.manager.has_required_data(region):
                continue
            try:
                _, default_script = resolve_region(region)
                dataset = await self.manager.get_dataset(region, default_script)
                items_fn = getattr(dataset, "items_for", None)
                events_list = items_fn("event") if callable(items_fn) else (getattr(dataset, "events", []) or [])
                payload, _ = build_ranking_events(events_list)
                if not payload:
                    continue
                digest = hashlib.sha256(
                    json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
                ).hexdigest()
                if digest == self._ranking_sync_hashes.get(region):
                    continue
                result = await sync_fn(region, payload)
                self._ranking_sync_hashes[region] = digest
                upserted = result.get("upserted") if isinstance(result, dict) else None
                logger.info(
                    "[bdon] auto-synced ranking events for %s (%d events, upserted=%s)",
                    region,
                    len(payload),
                    upserted,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - ranking service is optional
                logger.debug("[bdon] auto ranking sync skipped for %s: %s", region, type(exc).__name__)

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
        changed = list(summary.get("changed_regions") or [])
        if changed:
            await self._sync_ranking_calendar_best_effort(changed)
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
            await self._sync_ranking_calendar_best_effort(list(REGIONS))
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

    async def _resolve_user_default_region(self, event: AstrMessageEvent) -> str:
        """Returns the user's cloud ``defaultRegion`` preference if configured."""
        cloud = self._get_cloud_client()
        if cloud is None:
            return ""
        actor = actor_from_event(event)
        if actor is None:
            return ""
        cached = self._user_default_regions.get(actor.storage_key)
        if cached is not None:
            return cached
        # A failed/slow preference lookup must not stall every command; back
        # off briefly before asking the cloud again.
        if self._user_default_region_retry.get(actor.storage_key) is not None:
            return ""
        getter = getattr(cloud, "get_preferences", None)
        if not callable(getter):
            return ""
        try:
            pref = str(
                await asyncio.wait_for(
                    getter(actor.platform, actor.sender, actor=actor),
                    timeout=1.5,
                )
                or ""
            ).strip().lower()
        except Exception:  # noqa: BLE001 - preferences must never block queries
            self._user_default_region_retry[actor.storage_key] = time.monotonic()
            return ""
        if pref not in REGIONS:
            pref = ""
        self._user_default_region_retry.pop(actor.storage_key, None)
        self._user_default_regions[actor.storage_key] = pref
        return pref

    async def _saved_user_script(self, actor: Actor | None) -> str:
        if actor is None:
            return ""
        cached = self._user_default_scripts.get(actor.storage_key)
        if cached in SCRIPT_LABELS:
            return cached
        persisted = await asyncio.to_thread(
            self.script_preferences.get, actor.storage_key
        )
        if persisted in SCRIPT_LABELS:
            self._user_default_scripts[actor.storage_key] = persisted
            return persisted
        return ""

    async def _remember_user_script(self, actor: Actor, script: str) -> None:
        if script in SCRIPT_LABELS:
            self._user_default_scripts[actor.storage_key] = script
            try:
                await asyncio.to_thread(
                    self.script_preferences.set, actor.storage_key, script
                )
            except OSError:
                logger.warning("[bdon] could not persist script preference")
        else:
            self._user_default_scripts.pop(actor.storage_key, None)
            try:
                await asyncio.to_thread(
                    self.script_preferences.clear, actor.storage_key
                )
            except OSError:
                logger.warning("[bdon] could not clear script preference")

    async def _resolve_effective_region(
        self, event: AstrMessageEvent, region_prefix: str
    ) -> tuple[str, str]:
        """Priority: explicit prefix > user default region > plugin global default."""
        if region_prefix:
            return resolve_region(region_prefix)
        plugin_default = str(self.config.get("default_region") or "").strip().lower()
        user_default = await self._resolve_user_default_region(event)
        if user_default in REGIONS:
            if user_default == "tw":
                actor = actor_from_event(event)
                saved_script = await self._saved_user_script(actor)
                if saved_script in SCRIPT_LABELS:
                    return "tw", saved_script
                fallback_script = resolve_region(plugin_default if plugin_default in REGION_ALIASES else "cn")[1]
                return "tw", fallback_script
            return resolve_region(user_default)
        if plugin_default in REGION_ALIASES:
            return resolve_region(plugin_default)
        return resolve_region("")

    # -- command entry ---------------------------------------------------------
    @filter.regex(COMMAND_RE.pattern)
    async def on_bdon_message(self, event: AstrMessageEvent):
        text = event.get_message_str().strip()
        try:
            parsed = parse_command(text, pattern=COMMAND_RE, help_checker=is_help_arg)
        except SlotArgumentError as exc:
            event.stop_event()
            yield event.plain_result(str(exc))
            return
        if parsed is None:
            return

        raw_command = parsed.raw_command
        region_prefix = parsed.region_prefix
        args = parsed.args
        account_slot = parsed.account_slot

        # "<指令> help" answers in plain text before any data load or admin
        # action, so "同步数据 help" shows usage instead of running a sync.
        if parsed.is_help:
            event.stop_event()
            spec = parsed.spec
            if spec.is_art or spec.is_admin_op:
                body = spec.format_help().replace(
                    "{prefix}", _display_prefix(region_prefix)
                )
            else:
                body = help_text(spec.kind, _display_prefix(region_prefix))
            yield event.plain_result(
                body or f"【{spec.primary}】暂无帮助说明。"
            )
            return

        if parsed.is_sync:
            event.stop_event()
            async for result in self._handle_sync(event):
                yield result
            return

        if parsed.is_ranking_sync:
            event.stop_event()
            async for result in self._handle_ranking_sync(event, region_prefix, args):
                yield result
            return

        kind = None if parsed.spec.is_art else parsed.spec.kind
        art_kind = parsed.spec.kind if parsed.spec.is_art else None
        event.stop_event()

        if kind == "deck" and not args:
            yield event.plain_result(help_text("deck", _display_prefix(region_prefix)))
            return

        region, script = await self._resolve_effective_region(event, region_prefix)

        if kind == "privacy":
            async for result in self._handle_privacy(
                event, region_prefix, parsed.raw_command, args
            ):
                yield result
            return

        if kind == "refresh_save":
            async for result in self._handle_refresh_save(
                event, region, region_prefix, account_slot=account_slot
            ):
                yield result
            return

        if kind == "default_region":
            async for result in self._handle_default_region(
                event, region, region_prefix, args
            ):
                yield result
            return

        if kind == "list_bindings":
            async for result in self._handle_list_bindings(
                event, region, region_prefix
            ):
                yield result
            return

        if kind == "switch_binding":
            async for result in self._handle_switch_binding(
                event, region, region_prefix, args, account_slot
            ):
                yield result
            return

        # Save bindings only touch the binding store / cloud; they must work
        # even when MasterData has not been synced yet.
        if kind in {"bind_save", "unbind_save"}:
            async for result in self._handle_binding(
                event, region, region_prefix, kind, args, account_slot=account_slot
            ):
                yield result
            return

        if kind == "profile_card_raw":
            async for result in self._handle_profile_card_raw(
                event, region, region_prefix, args, account_slot=account_slot
            ):
                yield result
            return

        if kind in {"ranking", "ranking_speed", "ranking_daily", "song_ranking", "challenge_ranking", "arena_ranking", "personal_ranking", "announcements", "event_deck"}:
            async for result in self._handle_cloud_query(
                event,
                region,
                region_prefix,
                kind,
                args,
                script=script,
                raw_command=parsed.raw_command,
                account_slot=account_slot,
            ):
                yield result
            return

        if kind in {"deck", "deck_challenge", "deck_power", "deck_songs", "deck_events", "deck_result", "deck_guide"}:
            async for result in self._handle_deck_command(
                event, region, script, region_prefix, kind, args, account_slot=account_slot
            ):
                yield result
            return

        if kind == "effective_score":
            async for result in self._handle_effective_score(
                event, region, script, region_prefix, args
            ):
                yield result
            return

        if kind == "song_efficiency":
            async for result in self._handle_song_efficiency(
                event, region, script, region_prefix, args
            ):
                yield result
            return

        if kind in {"circle", "arena_deck_trend"}:
            async for result in self._handle_extended_cloud_feature(
                event, region, script, region_prefix, kind, args
            ):
                yield result
            return

        # The help page describes every command and the region prefixes; it
        # needs no MasterData, so it renders even before the first sync.
        if kind == "help":
            topic = unicodedata.normalize("NFKC", args).strip()
            topic_key = topic.lower()
            quick_help = topic_key in {"常用", "精简", "精簡", "简版", "簡版", "快速", "quick", "short"}
            full_aliases = topic_key in {"全部", "完整", "all", "full"}
            full_help = not quick_help
            prefix = _display_prefix(region_prefix)
            if topic and not quick_help and not full_aliases:
                topic_spec = resolve_command_spec(topic)
                if topic_spec is None:
                    yield event.plain_result(
                        f"没有找到指令「{topic}」。直接发送「{prefix}帮助」可查看完整指令图鉴，"
                        f"「{prefix}帮助 常用」看精简速查，或发送「<指令> help」查看单条用法。"
                    )
                    return
                if topic_spec.is_art or topic_spec.is_admin_op:
                    body = topic_spec.format_help().replace("{prefix}", prefix)
                else:
                    body = help_text(topic_spec.kind, prefix)
                yield event.plain_result(
                    body or f"【{topic_spec.primary}】暂无帮助说明。"
                )
                return
            try:
                path = await self._render_help(
                    region, script, region_prefix, full=full_help,
                )
            except RenderError as exc:
                logger.warning("[bdon] help render failed: %s", exc)
                yield event.plain_result("帮助页渲染失败，请稍后重试（可用「<指令> help」查看纯文本说明）。")
                return
            except Exception as exc:  # noqa: BLE001
                logger.exception("[bdon] help render failed")
                yield event.plain_result("帮助页渲染失败，请稍后重试（可用「<指令> help」查看纯文本说明）。")
                return
            yield event.image_result(str(path))
            return

        if art_kind is not None:
            async for result in self._handle_art(
                event, region, script, region_prefix, art_kind, args
            ):
                yield result
            return

        # Profile commands need either ournotes-cloud or the Open Platform Secret;
        # bail out before a first-run sync if neither has been configured.
        if kind in {"profile", "song_progress"} and self._get_online_client() is None:
            yield event.plain_result(self._missing_secret_text())
            return
        cooldown_checked = False
        if kind in {"profile", "song_progress"}:
            # Reject repeated calls cheaply, but only start the cooldown timer
            # once a real query is about to run (see _handle_profile_command).
            cooldown_actor = actor_from_event(event)
            cooldown_key = (
                cooldown_actor.storage_key if cooldown_actor else self._gacha_user(event)
            )
            wait = self._profile_cooldown(cooldown_key, mark=False)
            if wait:
                yield event.plain_result(f"查询太频繁，请 {wait} 秒后再试。")
                return

        if kind == "story_summary":
            _, _, adv_query_id, _ = _parse_story_summary_args(args)
            if adv_query_id is not None:
                # Single-ADV summaries fetch the story site directly and do not
                # need MasterData; route them before a first-run sync or outage.
                async for result in self._handle_story_summary(
                    event, region, script, region_prefix, None, args,
                    raw_command=parsed.raw_command,
                ):
                    yield result
                return

        profile = REGIONS[region]
        if not self.manager.has_required_data(region):
            # AstrBot closes a stopped event's handler generator at its first
            # yield, so progress text must be sent directly before continuing.
            await event.send(
                event.plain_result(
                    f"首次查询{profile.label}，正在同步 MasterData，请稍候…"
                )
            )
        try:
            dataset = await self.manager.get_dataset(region, script)
        except Exception as exc:  # noqa: BLE001
            if kind == "event" and (not args or parse_event_selector(args) is not None):
                error = EventSelectorError("活动日历不可用，请稍后重试或让管理员同步数据。")
                yield event.plain_result(self._event_selector_hint(error, _display_prefix(region_prefix)))
                return
            logger.exception("[bdon] masterdata unavailable for %s", region)
            yield event.plain_result(
                f"{profile.label} 数据暂不可用，请稍后重试，或让管理员发送「同步数据」。"
            )
            return

        if kind == "story_summary":
            async for result in self._handle_story_summary(
                event, region, script, region_prefix, dataset, args,
                raw_command=parsed.raw_command,
            ):
                yield result
            return

        if kind in {"profile", "song_progress"}:
            async for result in self._handle_profile_command(
                event, region, script, region_prefix, dataset, kind, args,
                account_slot=account_slot, cooldown_checked=cooldown_checked,
            ):
                yield result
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
                yield event.plain_result("图片渲染失败，请稍后重试。")
            except Exception as exc:  # noqa: BLE001
                logger.exception("[bdon] gacha command failed")
                yield event.plain_result("卡池操作失败，请稍后重试。")
            return

        if kind in {"card_box", "reward_mining", "character_info", "birthday", "schedule", "band_items", "exchange", "degree", "aliases"}:
            async for result in self._handle_catalog_extension(
                event,
                region,
                script,
                region_prefix,
                dataset,
                kind,
                parsed.raw_command,
                args,
                account_slot=account_slot,
            ):
                yield result
            return

        try:
            subkind = None
            if kind == "catalog":
                subkind_key = unicodedata.normalize("NFKC", args or "").strip().lower()
                subkind = CATALOG_SUBKINDS.get(subkind_key)
            query_kind = subkind or kind
            list_label = None
            if kind == "event_list":
                query_kind, list_label = "event", "活动一览"
            elif subkind in PUBLIC_SEARCH_KINDS:
                list_label = "图鉴" if subkind == "event" else KIND_COMMANDS[subkind]
            if query_kind in PUBLIC_SEARCH_KINDS:
                async for result in self._handle_public_search(
                    event, region, script, region_prefix, dataset, query_kind,
                    "" if list_label else args, list_label=list_label,
                ):
                    yield result
                return
            if kind == "catalog":
                if subkind == "gacha":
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
                        yield event.plain_result("图片渲染失败，请稍后重试。")
                    except Exception as exc:  # noqa: BLE001
                        logger.exception("[bdon] gacha catalog failed")
                        yield event.plain_result("卡池图鉴查询失败，请稍后重试。")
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
        except EventSelectorError as exc:
            yield event.plain_result(self._event_selector_hint(exc, _display_prefix(region_prefix)))
            return
        except RenderError as exc:
            logger.warning("[bdon] render failed: %s", exc)
            yield event.plain_result("图片渲染失败，请稍后重试。")
            return
        except Exception as exc:  # noqa: BLE001
            logger.exception("[bdon] query failed")
            yield event.plain_result("查询失败，请稍后重试。")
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
        await event.send(
            event.plain_result(
                f"开始同步 {len(regions)} 个区服的数据："
                + "、".join(REGIONS[key].label for key in regions)
            )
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

    async def _handle_ranking_sync(
        self, event: AstrMessageEvent, region_prefix: str, args: str = ""
    ):
        """Import the MasterEvent calendar; the plugin's cloud Bearer is unchanged."""
        if not event.is_admin():
            yield event.plain_result("只有管理员可以同步榜线活动。")
            return
        if args:
            yield event.plain_result(RANKING_SYNC_USAGE)
            return
        cloud = self._get_cloud_client()
        if cloud is None:
            yield event.plain_result(self._missing_cloud_text())
            return
        regions = (
            [resolve_region(region_prefix)] if region_prefix
            else [resolve_region(key) for key in REGIONS]
        )
        lines: list[str] = []
        for key, script in regions:
            label = REGIONS[key].label
            try:
                dataset = await self.manager.get_dataset(key, script)
            except Exception as exc:  # noqa: BLE001 - report per region
                lines.append(f"✗ {label}：MasterData 不可用，请稍后重试")
                continue
            payload, skipped = build_ranking_events(dataset.items_for("event"))
            if not payload:
                lines.append(f"✗ {label}：没有有效的活动（跳过 {skipped} 个）")
                continue
            try:
                result = await cloud.sync_ranking_events(key, payload)
            except CloudError as exc:
                lines.append(f"✗ {label}：{self._cloud_error_text(exc)}")
                continue
            upserted = result.get("upserted")
            upserted_count = (
                coerce_int(upserted, -1, min_value=0)
                if isinstance(upserted, (int, float))
                and not isinstance(upserted, bool)
                else -1
            )
            upserted_text = (
                f"{upserted_count} 个已写入"
                if upserted_count >= 0
                else "已提交"
            )
            lines.append(
                f"✓ {label}：{len(payload)} 个活动，{upserted_text}"
                + (f"，跳过 {skipped} 个活动（缺少日期或日期/ID 无效）" if skipped else "")
            )
        yield event.plain_result("榜线活动同步完成\n" + "\n".join(lines))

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
            ascii_digits = stripped.isascii() and stripped.isdigit()
            if stripped != token and ascii_digits:
                explicit_ids.append(stripped)
                continue
            if stripped != token and re.fullmatch(r"raw:[0-9]+", stripped, re.IGNORECASE):
                explicit_ids.append("raw:" + stripped.split(":", 1)[1])
                continue
            if token.isascii() and token.isdigit():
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
        elif names:
            # With a song name present, a lone digit is the difficulty
            # ("查谱面 迷星叫 1" = easy), not part of the title.
            if difficulty is None and bare_digits:
                difficulty = CHART_DIFFICULTY_WORDS.get(bare_digits[0])
            query_parts = names
        else:
            if difficulty is None and len(bare_digits) >= 2:
                difficulty = CHART_DIFFICULTY_WORDS.get(bare_digits[1])
            query_parts = bare_digits[:1]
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
        if difficulty_key == UNSUPPORTED_DIFFICULTY:
            yield event.plain_result(UNSUPPORTED_DIFFICULTY_TEXT)
            return
        if not query:
            yield event.plain_result(
                f"用法：{prefix}查谱面 歌曲名/ID [EZ|NM|HD|EX 或 1-4]（默认 EX，"
                f"例如 {prefix}查谱面 迷星叫 ex 或 {prefix}查谱面 1 hd）。"
            )
            return

        songs = await asyncio.to_thread(lambda: unique_by_id(dataset.items_for("song")))
        raw_norm = unicodedata.normalize("NFKC", args or "")
        raw_selector = bool(
            re.search(r"(?:^|\s)#(?:raw:)?\d+(?:\s|$)", raw_norm, re.IGNORECASE | re.ASCII)
        )
        query_selector = bool(re.fullmatch(r"(?:raw:)?\d+", query, re.IGNORECASE))
        if raw_selector and query_selector:
            is_hash, resolved = await asyncio.to_thread(
                _media_handlers.resolve_hash_selector, songs, f"#{query}"
            )
        else:
            is_hash, resolved = await asyncio.to_thread(
                _media_handlers.resolve_hash_selector, songs, query
            )
        if not is_hash:
            resolved = await asyncio.to_thread(
                resolve, songs, query, page_size=LIST_PAGE_SIZE, kind="song"
            )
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
            if difficulty_key:
                available = "/".join(
                    {"easy": "EZ", "normal": "NM", "hard": "HD", "expert": "EX"}.get(
                        key, key.upper()
                    )
                    for key, _, _, _ in DIFFICULTIES
                    if key in difficulties
                )
                wanted_label = {
                    "easy": "EZ", "normal": "NM", "hard": "HD", "expert": "EX"
                }.get(wanted, wanted.upper())
                yield event.plain_result(
                    f"「{song.title_for_search}」#{song.display_id} 没有 {wanted_label} 难度谱面；"
                    f"可用：{available or '无'}。"
                )
                return
            wanted = next(
                key for key, _, _, _ in reversed(DIFFICULTIES) if key in difficulties
            )
        difficulty = difficulties[wanted]

        try:
            score = await self._load_chart_score(region, script, difficulty.chart_key)
        except ChartError as exc:
            logger.warning("[bdon] chart parse failed for %s: %s", difficulty.chart_key, exc)
            yield event.plain_result("谱面文件无法解析，请稍后重试。")
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bdon] chart download failed for %s: %s", difficulty.chart_key, exc)
            yield event.plain_result("谱面文件下载失败，请稍后重试。")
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
        try:
            sheet = await asyncio.to_thread(build_sheet, score)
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
            yield event.plain_result("谱面排版失败，请稍后重试。")
            return
        except RenderError as exc:
            logger.warning("[bdon] chart render failed: %s", exc)
            yield event.plain_result("图片渲染失败，请稍后重试。")
            return
        except Exception as exc:  # noqa: BLE001
            logger.exception("[bdon] chart render failed")
            yield event.plain_result("谱面渲染失败，请稍后重试。")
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
        last_error: Exception | None = None
        for url in urls:
            data = await self._fetch_chart_json(url, timeout=timeout)
            if data is None:
                failures.append(url)
                continue
            try:
                return await asyncio.to_thread(load_score, data)
            except Exception as exc:  # noqa: BLE001 - drop bad cache and try next URL
                digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
                await asyncio.to_thread(_discard, self.chart_dir / f"{digest}.json")
                failures.append(url)
                last_error = exc
        if last_error is not None:
            if isinstance(last_error, ChartError):
                raise last_error
            raise ChartError("谱面文件无法解析") from last_error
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
            data = await self._download_image(
                url, timeout=timeout, accept="application/json,*/*"
            )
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
        return await asyncio.to_thread(
            song_chart_metrics,
            song,
            difficulty,
            score,
            perfect_timings=getattr(dataset, "perfect_timings", None),
            just_types=getattr(dataset, "just_types", None),
        )

    @staticmethod
    def _bpm_by_song_id(data: Any) -> dict[int, tuple[float, float, float]]:
        """Extract ``songId -> (main, min, max)`` BPM from MoeNotes music-data."""
        if not isinstance(data, dict):
            return {}
        entries: list[Any] | None = None
        for key in ("songs", "musics"):
            songs = data.get(key)
            if isinstance(songs, dict) and songs:
                entries = list(songs.values())
                break
            if isinstance(songs, list) and songs:
                entries = songs
                break
        if entries is None:
            return {}

        def number(value: Any) -> float | None:
            if isinstance(value, bool):
                return None
            try:
                parsed = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return parsed if math.isfinite(parsed) and parsed > 0 else None

        out: dict[int, tuple[float, float, float]] = {}
        for item in entries:
            if not isinstance(item, dict):
                continue
            song_id = _as_int(item.get("id"), 0)
            charts = item.get("charts")
            if song_id <= 0 or not isinstance(charts, list):
                continue
            main_value: float | None = None
            low: float | None = None
            high: float | None = None
            for chart in charts:
                if not isinstance(chart, dict):
                    continue
                bpm = chart.get("bpm")
                if isinstance(bpm, dict):
                    main = number(bpm.get("main")) or number(bpm.get("max")) or number(bpm.get("min"))
                    chart_low = number(bpm.get("min")) or main
                    chart_high = number(bpm.get("max")) or main
                else:
                    main = chart_low = chart_high = number(bpm)
                if main is None or chart_low is None or chart_high is None:
                    continue
                if main_value is None:
                    main_value = main
                if low is None or chart_low < low:
                    low = chart_low
                if high is None or chart_high > high:
                    high = chart_high
            if main_value is not None and low is not None and high is not None:
                out[song_id] = (main_value, low, high)
        return out

    async def _attach_song_bpm(self, region: str, items: list[Any]) -> bool:
        """Attach BPM metadata from the local/cached MoeNotes music-data."""
        if not items:
            return False

        def has_bpm(song: Any) -> bool:
            return any(
                isinstance(getattr(song, key, None), (int, float))
                and not isinstance(getattr(song, key, None), bool)
                for key in ("bpm", "bpm_min", "bpm_max")
            )

        if all(has_bpm(song) for song in items):
            return True
        data: Any = None
        try:
            data = await asyncio.wait_for(
                load_music_data(self.data_dir, region, timeout_seconds=10.0),
                timeout=12.0,
            )
        except Exception as exc:  # noqa: BLE001 - explicit user message follows
            logger.warning("[bdon] music data unavailable for BPM filter: %s", type(exc).__name__)
            data = None
        by_id = await asyncio.to_thread(self._bpm_by_song_id, data)
        if not by_id:
            return False
        attached = False
        for song in items:
            info = by_id.get(_as_int(getattr(song, "id", 0), 0))
            if info is None:
                continue
            try:
                song.bpm, song.bpm_min, song.bpm_max = info
                attached = True
            except Exception:  # noqa: BLE001 - read-only/stub song objects
                continue
        return attached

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
        async for result in _media_handlers.handle_jacket(
            self, event, region, script, region_prefix, dataset, args
        ):
            yield result

    # -- 卡池 ------------------------------------------------------------------
    @staticmethod
    def _gacha_user(event: AstrMessageEvent) -> str:
        """The sender key for the pull counters; one bucket per user."""
        try:
            actor = actor_from_event(event)
            if actor is not None and actor.sender:
                return actor.storage_key
        except Exception:  # noqa: BLE001 - older/stub event implementations
            pass
        getter = getattr(event, "get_sender_id", None)
        if callable(getter):
            try:
                value = getter()
                if value:
                    platform_getter = getattr(event, "get_platform_name", None)
                    platform = str(platform_getter() or "").strip() if callable(platform_getter) else ""
                    return f"{platform}:{value}" if platform else str(value)
            except Exception:  # noqa: BLE001 - older event implementations
                pass
        origin = getattr(event, "unified_msg_origin", None)
        if origin:
            return str(origin)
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
            gacha, message = await asyncio.to_thread(
                self._gacha_by_query,
                gachas, args.strip(), command="重置抽卡", example_suffix="", prefix=prefix,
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
            gacha, message = await asyncio.to_thread(
                self._gacha_by_query,
                gachas, query, command="模拟抽卡", example_suffix=" 10", prefix=prefix,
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
            batch_summary = summarize_batch_draws(results) if len(results) > 1 else None
            context.update(
                gacha=gacha,
                results=results,
                display_results=batch_summary["display_results"] if (batch_summary and len(results) > 20) else results,
                batch_summary=batch_summary,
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
            resolved = await asyncio.to_thread(
                resolve, gachas, query, page_size=LIST_PAGE_SIZE, kind="gacha"
            )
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

        live_rates = None
        cloud = self._get_cloud_client()
        if cloud is not None and callable(getattr(cloud, "gacha_rates", None)):
            try:
                rates_payload = await asyncio.wait_for(
                    cloud.gacha_rates(region, gacha.id), timeout=4.0
                )
                live_rates = parse_live_gacha_rates(gacha, rates_payload)
            except Exception:
                live_rates = None

        context = self._base_context(
            region,
            script,
            region_prefix,
            "卡池详情",
            KIND_ACCENTS["gacha"],
            page_width=LIST_WIDTH,
        )
        context["gacha"] = gacha
        context["live_rates"] = live_rates
        path = await self.renderer.render(
            "gacha_detail.html",
            context,
            width=LIST_WIDTH,
            image_type="jpeg",
            quality=LIST_JPEG_QUALITY,
            scale=LIST_SCALE,
        )
        yield event.image_result(str(path))

    # -- player profile / save / cloud -----------------------------------------
    def _get_cloud_client(self) -> CloudClient | None:
        """The ournotes-cloud client, rebuilt when base or API key changes."""
        base = str(self.config.get("cloud_base") or "").strip().rstrip("/")
        if not base:
            return None
        key = str(self.config.get("cloud_api_key") or "").strip()
        cache_key = (base, key)
        if self._cloud_client is None or self._cloud_client_key != cache_key:
            previous = self._cloud_client
            self._cloud_client = CloudClient(
                base,
                key,
                timeout=_as_int(self.config.get("cloud_timeout"), 20),
                invite_base=str(self.config.get("invite_base") or "https://bdon.moe/account"),
            )
            self._cloud_client_key = cache_key
            self._client_generation += 1
            self._save_summaries.clear()
            self._profile_bundles.clear()
            self._deck_catalogs.clear()
            self._deck_catalog_loaded.clear()
            self._profile_deck_skip_until.clear()
            self._binding_save_cache.clear()
            self._binding_save_versions.clear()
            self._unbind_button_states.clear()
            if previous is not None:
                try:
                    asyncio.get_running_loop().create_task(previous.close())
                except RuntimeError:
                    pass
        return self._cloud_client

    def _cloud_cache_key(self, cloud: Any) -> str:
        return f"{self._client_generation}:{id(cloud)}"

    def _get_profile_client(self) -> MoeNotesClient | None:
        """The Open Platform client, rebuilt when the Secret or base changes."""
        secret = str(self.config.get("moenotes_client_secret") or "").strip()
        if not secret:
            return None
        base = str(self.config.get("moenotes_api_base") or DEFAULT_API_BASE).strip()
        key = (secret, base)
        if self._profile_client is None or self._profile_client_key != key:
            previous = self._profile_client
            self._profile_client = MoeNotesClient(
                secret,
                base,
                timeout=_as_int(self.config.get("moenotes_timeout"), 25),
            )
            self._profile_client_key = key
            self._client_generation += 1
            self._profile_bundles.clear()
            if previous is not None:
                try:
                    asyncio.get_running_loop().create_task(previous.close())
                except RuntimeError:
                    pass
        return self._profile_client

    def _get_online_client(self) -> CloudClient | MoeNotesClient | None:
        return self._get_cloud_client() or self._get_profile_client()

    @staticmethod
    def _first_arg(args: str) -> str:
        tokens = [
            token
            for token in re.split(
                r"\s+", unicodedata.normalize("NFKC", args or "").strip()
            )
            if token
        ]
        if not tokens:
            return ""
        token = tokens[0]
        return token[1:] if token[:1] in {"#", "＃"} else token

    @staticmethod
    def _profile_region(region: str, explicit: bool, profile_id: str) -> str:
        """The server a profile id belongs to.

        An explicit prefix always wins.  A bare 11-digit id carries its server
        in the first digit; any other bare number is a Japanese id.
        """
        if explicit:
            return region
        inferred = infer_profile_region(profile_id)
        if inferred:
            return inferred
        ascii_digits = profile_id.isascii() and profile_id.isdigit()
        return "jp" if ascii_digits else region

    def _profile_cooldown(self, user_key: str, *, mark: bool = True) -> int:
        seconds = max(0, _as_int(self.config.get("profile_cooldown_seconds"), 10))
        if seconds <= 0:
            return 0
        now = time.monotonic()
        last = self._profile_cooldowns.get(user_key, 0.0)
        remaining = seconds - (now - last)
        if remaining > 0:
            return int(remaining) + 1
        if not mark:
            return 0
        self._profile_cooldowns[user_key] = now
        if len(self._profile_cooldowns) > 512:
            cutoff = now - 3600
            for key, value in list(self._profile_cooldowns.items()):
                if value < cutoff:
                    self._profile_cooldowns.pop(key, None)
        return 0

    @staticmethod
    def _missing_secret_text() -> str:
        return "玩家资料功能暂未开放，请联系管理员完成 MoeNotes 接口配置后再试。"

    @staticmethod
    def _missing_cloud_text() -> str:
        return "该功能需要连接 ournotes-cloud 云端，请联系管理员配置后再试。"

    @staticmethod
    def _profile_usage_text(prefix: str, *, has_cloud: bool = True) -> str:
        if has_cloud:
            return (
                f"还没有绑定账号。请私聊发送「{prefix}绑定」获取 MoeNotes 链接配对并同步存档；"
                f"临时查公开资料可发送「{prefix}查资料 资料ID」。"
            )
        return (
            f"还没有绑定账号。绑定与同步存档需要管理员配置 ournotes-cloud 后私聊发送「{prefix}绑定」配对；"
            f"临时查公开资料可发送「{prefix}查资料 资料ID」。"
        )

    @staticmethod
    def _profile_id_format_text(region: str, *, action: str = "查资料") -> str:
        if region == "jp":
            return f"日服资料 ID 应为正整数，例如「jp {action} 123456789」。"
        prefix = {"tw": "2", "en": "3", "kr": "4"}.get(region, "2")
        return (
            f"{REGIONS[region].label}资料 ID 应为 11 位数字并以 {prefix} 开头，"
            f"例如「{region} {action} {prefix}1119987976」。"
        )

    async def _emit_prompt(self, event: AstrMessageEvent, prompt: RichPrompt):
        """Send QQ Official Markdown+Keyboard when enabled, or yield plain text."""
        before = actor_from_event(event)
        if bool(self.config.get("qq_official_buttons", True)):
            if await self._qq_buttons.send(self.context, event, prompt):
                return
            after = actor_from_event(event)
            if before is not None and before.private and after != before:
                return
        yield event.plain_result(plain_text_with_links(prompt.plain_text, prompt.buttons))

    def _cancel_binding_link(self, actor: Actor) -> None:
        self._binding_link_generation[actor.storage_key] = self._binding_link_generation.get(actor.storage_key, 0) + 1
        self._binding_link_prompts.pop(actor.storage_key, None)
        task = self._binding_link_tasks.pop(actor.storage_key, None)
        if task is not None and not task.done():
            task.cancel()

    @staticmethod
    def _private_binding_origin(event: AstrMessageEvent, actor: Actor, origin: str) -> bool:
        if not origin:
            return True
        parts = origin.split(":", 2)
        if len(parts) != 3 or parts[1] not in {"FriendMessage", "private"}:
            return False
        get_platform = getattr(event, "get_platform_id", None)
        get_sender = getattr(event, "get_sender_id", None)
        try:
            if not callable(get_platform) or str(get_platform()) != parts[0]:
                return False
            if not callable(get_sender):
                return False
            sender = str(get_sender())
            if sender != str(actor.sender):
                return False
            if parts[2] == sender:
                return True
            # Other plugins (e.g. qqofficial_bind per_user_replace) may rewrite
            # sender.user_id to a bound QQ number while the private session id
            # remains the adapter openid. Accept that original id as well.
            original = original_sender_id(event)
            return bool(original and parts[2] == original)
        except Exception:  # noqa: BLE001 - untrusted or unsupported UMO
            return False

    def _binding_link_is_current(
        self, task: asyncio.Task[Any], event: AstrMessageEvent, actor: Actor,
        cloud: Any, origin: str, generation: int,
    ) -> bool:
        return bool(
            not self._closing
            and self._binding_link_generation.get(actor.storage_key) == generation
            and self._binding_link_tasks.get(actor.storage_key) is task
            and self._get_cloud_client() is cloud
            and actor.private and not actor.group
            and actor_from_event(event) == actor
            and self._private_binding_origin(event, actor, origin)
            and (not origin or getattr(event, "unified_msg_origin", "") == origin)
        )

    async def _send_binding_link_result(
        self, task: asyncio.Task[Any], event: AstrMessageEvent, actor: Actor,
        cloud: Any, origin: str, generation: int, text: str,
    ) -> None:
        if not self._binding_link_is_current(task, event, actor, cloud, origin, generation):
            return
        result = event.plain_result(text)
        sender = getattr(event, "send", None)
        if callable(sender):
            try:
                await sender(result)
                return
            except Exception:  # noqa: BLE001 - proactive replies must not leak payloads
                pass
        proactive = getattr(self.context, "send_message", None)
        if callable(proactive) and origin:
            try:
                await proactive(origin, result)
            except Exception:  # noqa: BLE001 - proactive replies must not leak payloads
                pass

    @staticmethod
    def _binding_link_response_valid(data: Any, invite_base: str = "") -> bool:
        try:
            validate_binding_link(data, invite_base=invite_base)
            return True
        except CloudError:
            return False

    def _binding_link_failure_prompt(
        self, exc: Any, *, prefix: str, legacy_on_failure: bool = False, invite: str = "",
    ) -> RichPrompt:
        if isinstance(exc, CloudError) and exc.code == "binding_link_rate_limited":
            wait = max(1, int(getattr(exc, "retry_after", 0) or 30))
            message = f"配对启动过于频繁，请 {wait} 秒后重试。"
            return RichPrompt(
                plain_text=message, markdown_text=escape_markdown(message),
                buttons=(
                    QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings"),
                ),
            )
        if isinstance(exc, CloudError) and exc.code == "expired":
            message = "本次配对链接已过期，请重新发送「绑定 MoeNotes」发起配对。"
            return RichPrompt(
                plain_text=message, markdown_text=escape_markdown(message),
                buttons=(
                    QQButton("重试配对", "command", "/绑定 MoeNotes", enter=True, style=1, button_id="bdon_pair"),
                    QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings"),
                ),
            )
        if isinstance(exc, CloudError) and exc.code == "binding_links_disabled":
            message = (
                "服务器未启用 MoeNotes 配对，请联系管理员；"
                f"如需临时查询公开资料，可发送「{prefix}查资料 资料ID」。"
            )
            return RichPrompt(
                plain_text=message, markdown_text=escape_markdown(message),
                buttons=(
                    QQButton("重试配对", "command", "/绑定 MoeNotes", enter=True, style=1, button_id="bdon_pair"),
                    QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings"),
                ),
            )
        message = (
            "MoeNotes 配对服务暂不可用，请稍后重试；"
            f"如需临时查询公开资料，可发送「{prefix}查资料 资料ID」。"
        )
        return RichPrompt(
            plain_text=message, markdown_text=escape_markdown(message),
            buttons=(
                QQButton("重试配对", "command", "/绑定 MoeNotes", enter=True, style=1, button_id="bdon_pair"),
                QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings"),
            ),
        )

    async def _begin_binding_link(
        self, event: AstrMessageEvent, actor: Actor, cloud: Any, *, prefix: str = "",
        legacy_on_failure: bool = False, notice: str = "",
    ) -> RichPrompt | None:
        origin = str(getattr(event, "unified_msg_origin", "") or "")
        if not self._private_binding_origin(event, actor, origin):
            # A mismatched origin is rejected silently so a spoofed event can
            # never receive a link or confirmation code.
            return None
        key = actor.storage_key
        lock = self._binding_link_locks.get(key)
        if lock is None:
            if len(self._binding_link_locks) > 512:
                for old_key, old_lock in list(self._binding_link_locks.items()):
                    if not old_lock.locked():
                        self._binding_link_locks.pop(old_key, None)
            lock = asyncio.Lock()
            self._binding_link_locks[key] = lock

        async with lock:
            def still_current() -> bool:
                return bool(
                    not self._closing
                    and actor.private
                    and not actor.group
                    and actor_from_event(event) == actor
                    and self._get_cloud_client() is cloud
                    and self._private_binding_origin(event, actor, origin)
                    and str(getattr(event, "unified_msg_origin", "") or "") == origin
                )

            if not still_current():
                return None
            now = time.monotonic()
            active_task = self._binding_link_tasks.get(key)
            cached = self._binding_link_prompts.get(key)
            if (
                active_task is not None and not active_task.done() and cached is not None
                and cached[4] is cloud and cached[3] == origin and cached[2] > now
                and still_current()
            ):
                invite, code, deadline, _, _ = cached
                remaining = max(1, int(deadline - now))
                return build_binding_link_prompt(
                    invite, code, remaining, prefix=prefix, notice=notice
                )

            generation = self._binding_link_generation.get(key, 0)
            create_started = time.monotonic()
            creator = getattr(cloud, "create_binding_link", None)
            failure: Any = None
            data: Any = None
            ttl = 0
            try:
                if not actor.private or actor.group or not callable(creator):
                    raise CloudError("binding links unavailable", status=404, code="binding_links_disabled")
                if not still_current():
                    return None
                data = await creator(actor=actor)
                if generation != self._binding_link_generation.get(key, 0) or not still_current():
                    return None
                if not self._binding_link_response_valid(data, getattr(cloud, "invite_base", "")):
                    raise CloudError("binding link response invalid", code="protocol")
                ttl = min(300, data["expiresIn"]) - max(0, int(time.monotonic() - create_started))
                if ttl <= 0:
                    raise CloudError("binding link expired", code="expired")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - do not echo cloud details or link tokens
                if generation != self._binding_link_generation.get(key, 0) or not still_current():
                    return None
                failure = exc
            if failure is not None:
                return self._binding_link_failure_prompt(
                    failure, prefix=prefix, legacy_on_failure=legacy_on_failure,
                )

            old_task = self._binding_link_tasks.pop(key, None)
            self._binding_link_prompts.pop(key, None)
            if old_task is not None and not old_task.done():
                old_task.cancel()
            generation += 1
            self._binding_link_generation[key] = generation
            task = asyncio.create_task(
                self._poll_binding_link(
                    event, actor, cloud, origin, data["ticket"], ttl, generation,
                )
            )
            self._binding_link_tasks[key] = task
            self._binding_link_prompts[key] = (
                data["invite"], data["code"], time.monotonic() + ttl, origin, cloud,
            )

            def clear_task(done: asyncio.Task[Any]) -> None:
                if self._binding_link_tasks.get(key) is done:
                    self._binding_link_tasks.pop(key, None)
                    self._binding_link_prompts.pop(key, None)

            task.add_done_callback(clear_task)
            return build_binding_link_prompt(
                data["invite"], data["code"], ttl, prefix=prefix, notice=notice
            )

    async def _poll_binding_link(
        self, event: AstrMessageEvent, actor: Actor, cloud: Any, origin: str,
        ticket: str, expires_in: int, generation: int,
    ) -> None:
        task = asyncio.current_task()
        if task is None:
            return
        ttl = min(300, expires_in)
        deadline = time.monotonic() + ttl
        elapsed = 0.0
        delays = (4, 6, 10, 15, 20, 30)
        delay_index = 0
        delay = delays[delay_index]
        terminal_text = PAIR_UNCONFIRMED
        timeout_text = "MoeNotes 配对已超时，尚未确认绑定。请私聊发送「绑定列表」检查结果，或重新发送「绑定」或「绑定 MoeNotes」。"
        resolved = False
        poller = getattr(cloud, "binding_link_status", None)
        while elapsed < ttl:
            remaining = min(ttl - elapsed, deadline - time.monotonic())
            if remaining <= 0:
                terminal_text = timeout_text
                break
            wait_for = min(float(delay), remaining)
            try:
                await asyncio.sleep(wait_for)
            except asyncio.CancelledError:
                raise
            elapsed += wait_for
            if elapsed >= ttl or time.monotonic() >= deadline:
                terminal_text = timeout_text
                break
            if not self._binding_link_is_current(task, event, actor, cloud, origin, generation):
                return
            if not callable(poller):
                terminal_text = PAIR_UNCONFIRMED
                resolved = True
                break
            request_started = time.monotonic()
            try:
                status = await poller(ticket, actor=actor)
            except asyncio.CancelledError:
                raise
            except CloudError as exc:
                elapsed += max(0.0, time.monotonic() - request_started)
                if exc.code in {"protocol", "invalid_response"} or (
                    exc.status not in {0, 408, 429, 502, 503, 504}
                    and exc.code not in {"timeout", "network"}
                ):
                    terminal_text = PAIR_UNCONFIRMED
                    resolved = True
                    break
                delay_index = min(len(delays) - 1, delay_index + 1)
                delay = delays[delay_index]
                if exc.status == 429 and exc.retry_after > 0:
                    delay = max(delay, min(exc.retry_after, 300))
                continue
            except Exception:  # noqa: BLE001 - retry count and lifetime remain bounded
                elapsed += max(0.0, time.monotonic() - request_started)
                delay_index = min(len(delays) - 1, delay_index + 1)
                delay = delays[delay_index]
                continue
            elapsed += max(0.0, time.monotonic() - request_started)
            if time.monotonic() >= deadline or elapsed >= ttl:
                terminal_text = timeout_text
                break
            if not self._binding_link_is_current(task, event, actor, cloud, origin, generation):
                return
            if not isinstance(status, dict):
                terminal_text = PAIR_UNCONFIRMED
                resolved = True
                break
            state = status.get("state")
            if state == "completed":
                self._invalidate_binding_save_cache(actor)
                terminal_text = format_binding_results(status.get("results"))
                resolved = True
                break
            if state == "expired":
                terminal_text = "MoeNotes 一次性配对已过期，未确认新的绑定。请私聊发送「绑定」或「绑定 MoeNotes」重新开始。"
                resolved = True
                break
            if state != "pending":
                terminal_text = PAIR_UNCONFIRMED
                resolved = True
                break
            if time.monotonic() >= deadline or elapsed >= ttl:
                terminal_text = timeout_text
                break
            delay_index = min(len(delays) - 1, delay_index + 1)
            delay = delays[delay_index]
        else:
            terminal_text = timeout_text

        if not resolved and (elapsed >= ttl or time.monotonic() >= deadline):
            terminal_text = timeout_text
        await self._send_binding_link_result(
            task, event, actor, cloud, origin, generation, terminal_text,
        )

    async def _safe_invite_link(self) -> str:
        try:
            return await self._invite_link()
        except Exception:  # noqa: BLE001 - invite link failure must not block prompts
            return ""

    async def _emit_unbound_prompt(
        self,
        event: AstrMessageEvent,
        message: str,
        *,
        prefix: str = "",
        actor: Actor | None = None,
        cloud: Any | None = None,
        allow_id_bind: bool = False,
    ):
        is_private = bool(actor and actor.private)
        has_cloud = cloud is not None
        prompt = build_unbound_action_prompt(
            message,
            prefix=prefix,
            is_private=is_private,
            has_cloud=has_cloud,
            allow_id_bind=allow_id_bind,
        )
        async for result in self._emit_prompt(event, prompt):
            yield result

    async def _emit_save_error(
        self,
        event: AstrMessageEvent,
        exc: ProfileError | CloudError,
        *,
        prefix: str = "",
        actor: Actor | None = None,
        deck: bool = False,
    ):
        message = self._save_profile_error_text(exc, deck=deck)
        code = str(getattr(exc, "code", "") or "")
        is_private = bool(actor and actor.private)
        if exc.status in {401, 403} and code not in {"proof_required", "binding_scope_required"}:
            code = "unauthorized"
        if deck and code == "proof_required":
            code = "deck_state_changed"
        prompt = build_save_error_prompt(
            message,
            code=code,
            prefix=prefix,
            is_private=is_private,
        )
        async for result in self._emit_prompt(event, prompt):
            yield result

    @staticmethod
    def _format_request_ref(exc: Any) -> str:
        req_id = str(getattr(exc, "request_id", "") or "").strip()
        return f"（追踪码：{req_id[-8:]}）" if req_id else ""

    @classmethod
    def _shared_cloud_error_text(cls, exc: CloudError) -> str | None:
        """Maps proof/verifier/binding-limit machine codes uniformly across handlers."""
        ref = cls._format_request_ref(exc)
        if exc.code == "proof_required":
            return f"尚未完成 MoeNotes 存档配对，请私聊发送「绑定」重新配对。{ref}"
        if exc.code == "binding_scope_required":
            return f"该操作仅限私聊；请私聊发送「绑定」配对存档。{ref}"
        if exc.code == "owner_verifier_unavailable":
            return f"存档核验暂不可用，请稍后重试。{ref}"
        if exc.code == "binding_limit_exceeded":
            return f"该区服绑定数量已达上限，请先解绑不用的账号。{ref}"
        if exc.code == "binding_link_rate_limited":
            seconds = max(1, int(getattr(exc, "retry_after", 0) or 30))
            return f"配对启动过于频繁，请 {seconds} 秒后再试。{ref}"
        if exc.code == "binding_links_disabled":
            return f"服务器未启用 MoeNotes 配对，请联系管理员。{ref}"
        return None

    @classmethod
    def _profile_error_text(cls, exc: ProfileError | CloudError) -> str:
        if exc.not_found:
            return "没有找到该玩家，或对方未公开资料。"
        if isinstance(exc, CloudError):
            shared = cls._shared_cloud_error_text(exc)
            if shared:
                return shared
            ref = cls._format_request_ref(exc)
            if exc.status in {401, 403}:
                return f"ournotes-cloud 鉴权失败，请管理员检查 cloud_api_key。{ref}"
            if exc.rate_limited:
                return f"请求过于频繁，请 {exc.retry_after or 60} 秒后重试。{ref}"
            if exc.status == 503:
                return f"上游暂时不可用，请稍后重试。{ref}"
            if exc.status == 0:
                return f"无法连接 ournotes-cloud，请稍后重试。{ref}"
            return f"查询玩家资料失败，请稍后重试。{ref}"
        if exc.status == 401:
            return "Open Platform Secret 无效，请管理员检查插件配置。"
        if exc.status == 403:
            return "Open Platform Secret 缺少所需权限（scope），请管理员检查应用配置。"
        if exc.rate_limited:
            return f"Open Platform 限流，请 {exc.retry_after or 60} 秒后重试。"
        return "查询玩家资料失败，请稍后重试。"

    @classmethod
    def _save_profile_error_text(
        cls, exc: ProfileError | CloudError, *, deck: bool = False
    ) -> str:
        ref = cls._format_request_ref(exc)
        code = str(getattr(exc, "code", "") or "")
        if deck and isinstance(exc, CloudError) and code == "proof_required":
            return f"当前组卡任务的存档状态已变化或归属核验未通过，请重新组卡。{ref}"
        if isinstance(exc, CloudError):
            shared = cls._shared_cloud_error_text(exc)
            if shared:
                return shared
        retry_after = max(1, int(getattr(exc, "retry_after", 0) or 5))
        if code == "deck_queue_full":
            return f"组卡队列已满，请 {retry_after} 秒后重试。{ref}"
        if code == "deck_user_limit":
            return f"排队或运行中的组卡任务过多，请等待完成后再试（约 {retry_after} 秒）。{ref}"
        if exc.rate_limited:
            return f"请求过于频繁，请 {exc.retry_after or 60} 秒后重试。{ref}"
        if exc.status in {408, 504} or code == "timeout":
            return f"存档服务暂时超时，请稍后重试。{ref}"
        if exc.not_found:
            return f"暂未取得可用存档：请先用 StarMoe Box 上传存档，再私聊发送「绑定」完成配对（已配对可发「更新存档」）。{ref}"
        if code == "group_save_refresh_required":
            return f"群聊仅显示已同步的存档进度；请私聊发送「更新存档」（或「查资料」）刷新后再试。{ref}"
        if exc.status == 409:
            return f"绑定或存档已变更，请重新查询。{ref}"
        if exc.status == 401 or code in {"unauthorized", "forbidden"}:
            return f"ournotes-cloud 鉴权失败，请管理员检查 cloud_api_key。{ref}"
        if exc.status == 403:
            return f"存档配对已失效，请私聊发送「绑定」重新配对。{ref}"
        if exc.status == 413:
            return f"存档超过大小上限。{ref}"
        return f"存档服务暂不可用，请稍后重试。{ref}"

    @staticmethod
    def _proof_required() -> CloudError:
        return CloudError("save owner proof is required", status=403, code="proof_required")

    async def _private_access(
        self, event: AstrMessageEvent, cloud: CloudClient, actor: Actor,
        binding_id: int, region: str, *, allow_group: bool = False,
    ) -> SaveAccess:
        allowed = actor.private or (allow_group and actor.group)
        if not allowed or actor_from_event(event) != actor or self._get_cloud_client() is not cloud:
            raise self._proof_required()
        access = await cloud.save_access(binding_id, actor=actor, region=region)
        if actor_from_event(event) != actor or self._get_cloud_client() is not cloud:
            raise self._proof_required()
        return access

    async def _catalog_access_error(
        self,
        event: AstrMessageEvent,
        cloud: CloudClient,
        actor: Actor,
        access: SaveAccess,
        region: str,
    ) -> CloudError | None:
        try:
            current = await self._private_access(
                event,
                cloud,
                actor,
                access.binding_id,
                region,
                allow_group=bool(actor.group),
            )
        except CloudError as exc:
            return exc
        if current != access:
            return self._proof_required()
        return None

    async def _import_and_recheck(
        self,
        event: AstrMessageEvent,
        cloud: CloudClient,
        actor: Actor,
        access: SaveAccess,
    ) -> tuple[SaveAccess, dict[str, Any]]:
        """Import the current save and verify the version lock did not move."""
        data = await cloud.import_save(access.binding_id, actor=actor, region=access.region)
        current = await self._private_access(
            event, cloud, actor, access.binding_id, access.region
        )
        if (
            not access.same_binding(current)
            or not current.snapshot_version
            or current.stale
            or not current.matches(data)
        ):
            raise self._proof_required()
        return current, data

    async def _ensure_save_imported(
        self,
        event: AstrMessageEvent,
        cloud: CloudClient,
        actor: Actor,
        binding_id: int,
        region: str,
        *,
        access: SaveAccess | None = None,
    ) -> tuple[SaveAccess, dict[str, Any] | None]:
        """Return an access stamp with a snapshot, auto-importing when authorized."""
        if access is None:
            access = await self._private_access(event, cloud, actor, binding_id, region)
        if access.snapshot_version > 0 and not access.stale:
            return access, None
        current, data = await self._import_and_recheck(event, cloud, actor, access)
        return current, data

    @classmethod
    def _cloud_error_text(cls, exc: CloudError) -> str:
        shared = cls._shared_cloud_error_text(exc)
        if shared:
            return shared
        ref = cls._format_request_ref(exc)
        if exc.status == 404:
            return f"没有找到目标数据或玩家未公开资料。{ref}"
        if exc.status in {401, 403}:
            return f"ournotes-cloud 鉴权失败，请管理员检查 cloud_api_key。{ref}"
        if exc.status == 429:
            return f"请求过于频繁，请 {exc.retry_after or 60} 秒后重试。{ref}"
        if exc.status == 503:
            return f"上游暂时不可用，请稍后重试。{ref}"
        if exc.status == 0:
            return f"无法连接 ournotes-cloud，请稍后重试。{ref}"
        return f"查询失败，请稍后重试。{ref}"

    async def _invite_link(self) -> str:
        cloud = self._get_cloud_client()
        if cloud is not None:
            try:
                invite = await cloud.openplatform_invite()
                if invite:
                    return invite
            except CloudError:
                pass
        client_id = str(self.config.get("moenotes_client_id") or "").strip()
        if client_id:
            base = str(self.config.get("invite_base") or "https://bdon.moe/account").rstrip("/")
            return f"{base}?invite={quote(client_id, safe='')}"
        return "https://bdon.moe/account"

    @staticmethod
    def _sort_region_bindings(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sort_region_bindings(rows)

    async def _fetch_cloud_bindings(
        self,
        event: AstrMessageEvent,
        cloud: Any,
        preferred_region: str | None = None,
    ) -> tuple[list[dict[str, Any]], str]:
        actor = actor_from_event(event)
        if actor is None:
            return [], ""
        with_prefs = getattr(cloud, "list_bindings_with_preferences", None)
        if callable(with_prefs):
            rows, default_region = await with_prefs(
                actor.platform, actor.sender, actor=actor, region=preferred_region
            )
        else:
            rows = await cloud.list_bindings(
                actor.platform, actor.sender, actor=actor, region=preferred_region
            )
            default_region = ""
        if default_region in REGIONS or (preferred_region is None and callable(with_prefs)):
            self._user_default_regions[actor.storage_key] = default_region if default_region in REGIONS else ""
        bounded = [row for row in (rows or []) if isinstance(row, dict)][:20]
        return bounded, default_region

    @staticmethod
    def _unbind_chat_context(event: AstrMessageEvent) -> tuple[str, ...]:
        """Capture the originating adapter, bot, conversation and private session."""
        def value(getter: str) -> str:
            try:
                result = getattr(event, getter)()
            except Exception:  # noqa: BLE001 - adapter metadata is optional
                return ""
            return str(result or "")

        message_obj = getattr(event, "message_obj", None)
        origin = str(getattr(event, "unified_msg_origin", "") or "")
        session = str(getattr(message_obj, "session_id", "") or "")
        try:
            private = str(event.is_private_chat())
        except Exception:  # noqa: BLE001
            private = "unknown"
        return (
            value("get_platform_name"),
            value("get_platform_id"),
            value("get_self_id"),
            origin,
            session,
            value("get_group_id"),
            private,
            original_sender_id(event),
        )

    @staticmethod
    def _unbind_target(row: dict[str, Any]) -> _UnbindTarget | None:
        binding_id = row.get("id")
        region = row.get("region")
        profile_id = row.get("profileId")
        generation = row.get("generation")
        if (
            type(binding_id) is not int or binding_id <= 0
            or region not in REGIONS
            or not isinstance(profile_id, str) or not profile_id
            or type(generation) is not int or generation <= 0
        ):
            return None
        return _UnbindTarget(
            binding_id=binding_id,
            region=region,
            profile_id=profile_id,
            generation=generation,
            display_name=" ".join(str(row.get("displayName") or "").split())[:48],
        )

    def _new_unbind_button_token(
        self,
        event: AstrMessageEvent,
        actor: Actor,
        cloud: Any,
        targets: tuple[_UnbindTarget, ...],
        stage: str,
    ) -> str:
        token = uuid.uuid4().hex
        self._unbind_button_states[token] = _UnbindButtonState(
            actor=actor,
            chat_context=self._unbind_chat_context(event),
            cloud=cloud,
            cloud_key=self._cloud_cache_key(cloud),
            targets=targets,
            stage=stage,
        )
        return token

    def _unbind_button_is_current(
        self,
        state: _UnbindButtonState,
        event: AstrMessageEvent,
        actor: Actor,
        cloud: Any,
    ) -> bool:
        return bool(
            state.actor == actor
            and state.chat_context == self._unbind_chat_context(event)
            and state.cloud is cloud
            and state.cloud_key == self._cloud_cache_key(cloud)
            and self._get_cloud_client() is cloud
        )

    @staticmethod
    def _match_unbind_targets(
        rows: list[dict[str, Any]], targets: tuple[_UnbindTarget, ...]
    ) -> list[dict[str, Any]] | None:
        matched: list[dict[str, Any]] = []
        for target in targets:
            if target.generation <= 0:
                return None
            candidates = [row for row in rows if row.get("id") == target.binding_id]
            if len(candidates) != 1:
                return None
            row = candidates[0]
            if (
                row.get("region") != target.region
                or row.get("profileId") != target.profile_id
                or type(row.get("generation")) is not int
                or row.get("generation") != target.generation
            ):
                return None
            matched.append(row)
        return matched if matched else None

    def _unbind_button_command(
        self,
        event: AstrMessageEvent,
        actor: Actor,
        cloud: Any,
        targets: tuple[_UnbindTarget, ...],
        stage: str,
    ) -> str:
        token = self._new_unbind_button_token(event, actor, cloud, targets, stage)
        marker = _UNBIND_SELECT_MARKER if stage == "select" else _UNBIND_CONFIRM_MARKER
        return f"/解绑存档 {marker}{token}"

    def _invalidate_binding_save_cache(self, actor: Actor | None) -> None:
        if actor is None:
            return
        key = actor.storage_key
        for cache_key in [item for item in self._binding_save_cache if item[0] == key]:
            self._binding_save_cache.pop(cache_key, None)
        for summary_key in [item for item in self._save_summaries if len(item) > 1 and item[1] == actor]:
            self._save_summaries.pop(summary_key, None)

    async def _binding_save_states(
        self,
        event: AstrMessageEvent,
        cloud: Any,
        rows: list[dict[str, Any]],
    ) -> tuple[dict[int, str], str]:
        """Probe save state for bound slots in private chat and auto-import when authorized."""
        actor = actor_from_event(event)
        if actor is None or not actor.private or cloud is None or not rows:
            return {}, ""
        valid_rows = [
            row for row in rows
            if isinstance(row, dict)
            and type(row.get("id")) is int
            and row["id"] > 0
            and str(row.get("region") or "") in REGIONS
        ][:20]
        if not valid_rows:
            return {}, ""
        # Display labels are cached briefly; real save access still performs a
        # live ownership check on every private read/import/deck operation.
        cache_key = (actor.storage_key, self._cloud_cache_key(cloud))
        now = time.monotonic()
        cached_entries = self._binding_save_cache.get(cache_key, {})
        states: dict[int, str] = {}
        notices: list[str] = []
        pending_rows: list[dict[str, Any]] = []
        for row in valid_rows:
            bid = row["id"]
            entry = cached_entries.get(bid)
            if entry is not None and entry[2] > now:
                states[bid] = entry[0]
                if entry[1] and entry[1] not in notices:
                    notices.append(entry[1])
            else:
                pending_rows.append(row)
        if not pending_rows:
            return states, " ".join(notices)
        semaphore = asyncio.Semaphore(4)

        async def probe(row: dict[str, Any]) -> tuple[int, str, str]:
            bid = row["id"]
            region = str(row.get("region") or "")
            async with semaphore:
                try:
                    access = await self._private_access(event, cloud, actor, bid, region)
                except CloudError as exc:
                    code = str(getattr(exc, "code", "") or "")
                    if code == "owner_verifier_unavailable" or exc.status == 503:
                        return bid, SAVE_STATE_UNAVAILABLE, ""
                    if code in {"proof_required", "binding_scope_required"} or exc.status in {403, 404, 409}:
                        return bid, SAVE_STATE_UNAUTHORIZED, ""
                    return bid, SAVE_STATE_ERROR, ""
                except Exception:  # noqa: BLE001 - status probing must never break the panel
                    return bid, SAVE_STATE_ERROR, ""
                if access.snapshot_version > 0 and not access.stale:
                    self._binding_save_versions[bid] = f"快照 v{access.snapshot_version}"
                    return bid, SAVE_STATE_IMPORTED, ""
                try:
                    current, _data = await self._import_and_recheck(event, cloud, actor, access)
                    if current.snapshot_version > 0:
                        self._binding_save_versions[bid] = f"刚刚同步 · v{current.snapshot_version}"
                except CloudError as exc:
                    code = str(getattr(exc, "code", "") or "")
                    if code == "owner_verifier_unavailable" or exc.status == 503:
                        return bid, SAVE_STATE_UNAVAILABLE, ""
                    if code in {"proof_required", "binding_scope_required"} or exc.status in {403, 409}:
                        return bid, SAVE_STATE_UNAUTHORIZED, ""
                    if exc.status == 404:
                        return bid, SAVE_STATE_AUTHORIZED, (
                            "尚未上传存档或存档暂不可用。"
                        )
                    if exc.status == 429:
                        return bid, SAVE_STATE_AUTHORIZED, "存档导入被限流，请稍后重试。"
                    return bid, SAVE_STATE_AUTHORIZED, "存档导入暂未成功，请稍后重试。"
                except Exception:  # noqa: BLE001 - keep the panel usable on unexpected failures
                    return bid, SAVE_STATE_AUTHORIZED, "存档导入暂未成功，请稍后重试。"
                return bid, SAVE_STATE_IMPORTED, ""

        unavailable_notice = "存档核验暂不可用，请联系管理员。"
        # Verifier availability is global: one 503 should not fan out to every slot.
        first = await probe(pending_rows[0])
        if first[1] == SAVE_STATE_UNAVAILABLE:
            return {row["id"]: SAVE_STATE_UNAVAILABLE for row in valid_rows}, unavailable_notice
        results: list[Any] = [first]
        if len(pending_rows) > 1:
            results.extend(
                await asyncio.gather(*(probe(row) for row in pending_rows[1:]), return_exceptions=True)
            )
        fresh_entries = {
            bid: value for bid, value in cached_entries.items() if value[2] > now
        }
        for item in results:
            if isinstance(item, tuple) and len(item) == 3:
                bid, state, note = item
                states[bid] = state
                if note and note not in notices:
                    notices.append(note)
                if state not in {SAVE_STATE_UNAVAILABLE, SAVE_STATE_ERROR}:
                    fresh_entries[bid] = (state, note, now + 60.0)
        if fresh_entries:
            if len(self._binding_save_cache) >= 512 and cache_key not in self._binding_save_cache:
                for old_key in list(self._binding_save_cache)[:64]:
                    self._binding_save_cache.pop(old_key, None)
            self._binding_save_cache[cache_key] = fresh_entries
        if SAVE_STATE_UNAVAILABLE in states.values():
            return states, unavailable_notice
        return states, " ".join(notices)

    @classmethod
    def _select_cloud_binding_row(
        cls,
        bindings: list[dict[str, Any]],
        preferred_region: str | None = None,
        *,
        slot: int | None = None,
        preferred_default_region: str | None = None,
    ) -> dict[str, Any] | None:
        if preferred_region:
            region_rows = [row for row in bindings if row.get("region") == preferred_region]
            target_region = preferred_region
        else:
            order: list[str] = []
            for candidate in (preferred_default_region, "tw", "jp", "en", "kr"):
                if candidate and candidate in REGIONS and candidate not in order:
                    order.append(candidate)
            target_region = next(
                (r for r in order if any(row.get("region") == r for row in bindings)),
                order[0] if order else "tw",
            )
            region_rows = [row for row in bindings if row.get("region") == target_region]

        if not region_rows:
            if slot is not None:
                other_regions = tuple(
                    sorted(
                        {
                            str(row.get("region") or "")
                            for row in bindings
                            if str(row.get("region") or "") in REGIONS
                        }
                    )
                )
                raise BindingSlotError(
                    target_region, slot, 0, other_regions=other_regions
                )
            return None

        ordered = cls._sort_region_bindings(region_rows)
        if slot is not None:
            if slot <= 0 or slot > len(ordered):
                raise BindingSlotError(target_region, slot, len(ordered))
            return ordered[slot - 1]
        return next((row for row in ordered if row.get("isPrimary") is True), ordered[0])

    async def _resolve_cloud_binding(
        self,
        event: AstrMessageEvent,
        cloud: Any,
        preferred_region: str | None = None,
        *,
        slot: int | None = None,
        preferred_default_region: str | None = None,
    ) -> dict[str, Any] | None:
        actor = actor_from_event(event)
        if actor is None:
            return None
        bindings, fetched_default = await self._fetch_cloud_bindings(event, cloud, preferred_region)
        cached_default = self._user_default_regions.get(actor.storage_key, "")
        plugin_default = str(self.config.get("default_region") or "").strip().lower()
        plugin_region = resolve_region(plugin_default)[0] if plugin_default in REGION_ALIASES else ""
        effective_default = ""
        for candidate in (fetched_default, preferred_default_region, cached_default, plugin_region):
            if candidate in REGIONS:
                effective_default = candidate
                break
        return self._select_cloud_binding_row(
            bindings,
            preferred_region,
            slot=slot,
            preferred_default_region=effective_default or None,
        )

    async def _resolve_cloud_binding_slot(
        self,
        event: AstrMessageEvent,
        cloud: Any,
        preferred_region: str | None = None,
        *,
        slot: int | None = None,
        preferred_default_region: str | None = None,
    ) -> dict[str, Any] | None:
        # Preserve compatibility with tests that monkeypatch a 3-arg _resolve_cloud_binding.
        if "_resolve_cloud_binding" in self.__dict__:
            return await self._resolve_cloud_binding(event, cloud, preferred_region)
        return await self._resolve_cloud_binding(
            event,
            cloud,
            preferred_region,
            slot=slot,
            preferred_default_region=preferred_default_region,
        )

    async def _resolve_user_binding(
        self,
        event: AstrMessageEvent,
        client: CloudClient | MoeNotesClient,
        preferred_region: str | None = None,
        *,
        slot: int | None = None,
        preferred_default_region: str | None = None,
    ) -> tuple[SaveBinding | None, int | None]:
        if client is self._get_cloud_client():
            row = await self._resolve_cloud_binding_slot(
                event, client, preferred_region,
                slot=slot, preferred_default_region=preferred_default_region,
            )
            if not row:
                return None, None
            region = str(row.get("region") or "")
            profile_id = validate_profile_id(region, str(row.get("profileId") or ""))
            if not profile_id:
                return None, None
            binding = SaveBinding(region, profile_id, SAVE_SERVERS[region], str(row.get("createdAt") or ""))
            binding_id = row.get("id")
            return binding, binding_id if type(binding_id) is int and binding_id > 0 else None
        actor = actor_from_event(event)
        if not actor:
            return None, None
        try:
            existing = await self.binding_store.get(actor, preferred_region)
        except (ValueError, OSError) as exc:
            raise CloudError("本地资料绑定不可用，请使用资料 ID 直接查询", code="binding_store") from exc
        if slot is not None:
            if existing is None:
                raise BindingSlotError(preferred_region or "tw", slot, 0)
            if slot != 1:
                raise BindingSlotError(existing.region, slot, 1)
        return existing, None

    async def _legacy_migration_notice(
        self,
        actor: Actor | None,
        cloud_bindings: list[dict[str, Any]] | None = None,
    ) -> str:
        """One-time read-only migration notice when legacy ``profile_bindings_v2.json`` exists."""
        if self._get_cloud_client() is None or actor is None:
            return ""
        if actor.storage_key in self._legacy_binding_notified:
            return ""
        if not self.binding_store.path.is_file():
            return ""
        local_bookmarks = await self.binding_store.peek_actor_bookmarks(actor)
        cloud_pairs = {
            (str(row.get("region") or ""), str(row.get("profileId") or ""))
            for row in (cloud_bindings or [])
        }
        pending = [
            item for item in local_bookmarks if (item.region, item.profile_id) not in cloud_pairs
        ]
        if pending:
            self._legacy_binding_notified.add(actor.storage_key)
            if actor.private:
                summary = "、".join(
                    f"{REGIONS[item.region].label} {item.profile_id}" for item in pending
                )
            else:
                summary = f"{len(pending)} 条"
            return (
                f"\n\n💡 检测到旧版本地绑定文件 {self.binding_store.path.name} 保留有未迁移记录"
                f"（{summary}）。当前已切换为云端单真源且仅支持私聊链接配对，本地文件不再写入；"
                "可私聊发送「绑定」重新配对至云端。"
            )
        return ""

    async def _handle_default_region(
        self,
        event: AstrMessageEvent,
        region: str,
        region_prefix: str,
        args: str,
    ):
        actor = actor_from_event(event)
        if actor is None:
            yield event.plain_result("无法识别当前聊天账号，不能保存默认区服偏好。")
            return
        cloud = self._get_cloud_client()
        if cloud is None:
            yield event.plain_result(self._missing_cloud_text())
            return
        prefix = _display_prefix(region_prefix)
        raw = self._first_arg(args).lower()
        plugin_default = str(self.config.get("default_region") or "").strip().lower()
        global_region, global_script = resolve_region(
            plugin_default if plugin_default in REGION_ALIASES else ""
        )
        global_label = (
            f"{REGIONS[global_region].label} / {SCRIPT_LABELS.get(global_script, '简体')}"
        )

        if not raw and not region_prefix:
            try:
                current = await asyncio.wait_for(
                    cloud.get_preferences(actor.platform, actor.sender, actor=actor),
                    timeout=5.0,
                )
            except asyncio.TimeoutError:
                yield event.plain_result("读取默认区服超时，请稍后重试。")
                return
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            current = current if isinstance(current, str) and current in REGIONS else ""
            self._user_default_regions[actor.storage_key] = current
            prompt = build_default_region_prompt(
                current=current,
                default_label=f"未设置（默认 {global_label}）",
            )
            async for result in self._emit_prompt(event, prompt):
                yield result
            return

        if raw in {"清除", "清空", "重置", "默认", "取消", "clear", "reset", "none", "default"}:
            try:
                saved = await cloud.set_preferences(actor.platform, actor.sender, "", actor=actor)
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            self._user_default_regions[actor.storage_key] = saved if saved in REGIONS else ""
            await self._remember_user_script(actor, "")
            clear_msg = f"已清除个人默认区服设置，未指定区服前缀时将使用插件全局默认（{global_label}）。"
            clear_prompt = RichPrompt(
                plain_text=clear_msg,
                markdown_text=escape_markdown(clear_msg),
                buttons=(
                    QQButton("设置默认区服", "command", "/默认区服", enter=True, style=0, button_id="bdon_default_region"),
                    QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings"),
                ),
            )
            async for result in self._emit_prompt(event, clear_prompt):
                yield result
            return

        target_input = raw or region_prefix.strip().lower()
        if target_input not in REGION_ALIASES:
            yield event.plain_result(
                "不支持的区服。可选：cn（繁中服·简体）、tw/hk（繁中服·繁体）、jp（日服）、kr（韩服）、en（国际服），"
                f"或发送「{prefix}默认区服 清除」。"
            )
            return
        target_region = REGION_ALIASES[target_input]
        try:
            saved = await cloud.set_preferences(
                actor.platform, actor.sender, target_region, actor=actor
            )
        except CloudError as exc:
            yield event.plain_result(self._cloud_error_text(exc))
            return
        effective = saved if saved in REGIONS else target_region
        self._user_default_regions[actor.storage_key] = effective
        preferred_script = PREFIX_SCRIPTS.get(target_input, "")
        await self._remember_user_script(
            actor, preferred_script if effective == "tw" else ""
        )
        script_note = (
            f"（{SCRIPT_LABELS.get(preferred_script, '')}）"
            if effective == "tw" and preferred_script in SCRIPT_LABELS
            else ""
        )
        set_msg = (
            f"已将你的默认区服设为 {REGIONS[effective].label}（{effective}）{script_note}。\n"
            "后续不带区服前缀的查询将优先使用该区服；发送「默认区服 清除」可恢复全局默认。"
        )
        eprefix = region_cmd_prefix(effective, default_region=effective)
        set_buttons: list[QQButton] = [
            QQButton("查资料", "command", f"/{eprefix}查资料", enter=True, style=1, button_id="bdon_profile"),
        ]
        if actor.private:
            set_buttons.append(
                QQButton("绑定 MoeNotes", "command", "/绑定 MoeNotes", enter=True, style=0, button_id="bdon_pair")
            )
        else:
            set_buttons.append(
                QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings")
            )
        set_prompt = RichPrompt(
            plain_text=set_msg,
            markdown_text=escape_markdown(set_msg),
            buttons=tuple(set_buttons),
        )
        async for result in self._emit_prompt(event, set_prompt):
            yield result

    async def _handle_list_bindings(
        self,
        event: AstrMessageEvent,
        region: str,
        region_prefix: str,
    ):
        actor = actor_from_event(event)
        if actor is None:
            yield event.plain_result("无法识别当前聊天账号，不能查看绑定列表。")
            return
        prefix = _display_prefix(region_prefix)
        cloud = self._get_cloud_client()
        if cloud is None:
            try:
                lines: list[str] = []
                for cand in ((region,) if region_prefix else ("tw", "jp", "en", "kr")):
                    item = await self.binding_store.get(actor, cand)
                    if item is not None:
                        lines.append(f"· {REGIONS[cand].label} u1（主号）：{item.profile_id}")
            except (OSError, ValueError):
                yield event.plain_result("本地资料绑定不可用，请使用资料 ID 直接查询。")
                return
            if not lines:
                async for result in self._emit_unbound_prompt(
                    event,
                    f"当前还没有绑定账号。请先由管理员配置 ournotes-cloud 后，私聊发送「绑定」配对 MoeNotes 存档。",
                    prefix=prefix,
                    actor=actor,
                    cloud=None,
                ):
                    yield result
                return
            plain = "当前本地绑定：\n" + "\n".join(lines)
            local_prompt = RichPrompt(
                plain_text=plain,
                markdown_text=escape_markdown(plain),
                buttons=(
                    QQButton("查资料", "command", f"/{prefix}查资料", enter=True, style=1, button_id="bdon_profile"),
                ),
            )
            async for result in self._emit_prompt(event, local_prompt):
                yield result
            return

        selected = region if region_prefix else None
        try:
            rows, default_region = await self._fetch_cloud_bindings(event, cloud, selected)
        except CloudError as exc:
            yield event.plain_result(self._cloud_error_text(exc))
            return

        notice = await self._legacy_migration_notice(actor, rows)
        save_states, save_notice = await self._binding_save_states(event, cloud, rows)
        # Save sync labels are a private-chat detail. Never re-render cached
        # versions from earlier private probes in a group reply.
        save_times = (
            {
                row["id"]: self._binding_save_versions[row["id"]]
                for row in rows
                if isinstance(row.get("id"), int) and row["id"] in self._binding_save_versions
            }
            if actor is not None and actor.private
            else {}
        )
        prompt = build_bind_status_prompt(
            rows,
            default_region=default_region,
            prefix=prefix,
            selected_region=selected or "",
            is_private=actor.private,
            has_cloud=True,
            notice=notice,
            save_states=save_states,
            save_times=save_times,
            save_notice=save_notice,
        )
        async for result in self._emit_prompt(event, prompt):
            yield result

    async def _handle_switch_binding(
        self,
        event: AstrMessageEvent,
        region: str,
        region_prefix: str,
        args: str,
        account_slot: int | None,
    ):
        actor = actor_from_event(event)
        if actor is None:
            yield event.plain_result("无法识别当前聊天账号，不能切换主号。")
            return
        cloud = self._get_cloud_client()
        if cloud is None:
            yield event.plain_result(self._missing_cloud_text())
            return
        prefix = _display_prefix(region_prefix)
        raw_target = self._first_arg(args)
        selected = region if region_prefix else None
        if account_slot is None and not raw_target:
            try:
                rows, default_region = await self._fetch_cloud_bindings(event, cloud, selected)
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            prompt = build_switch_binding_prompt(rows, prefix=prefix, default_region=default_region)
            async for result in self._emit_prompt(event, prompt):
                yield result
            return

        try:
            rows, default_region = await self._fetch_cloud_bindings(event, cloud, selected)
            if account_slot is not None:
                target_row = self._select_cloud_binding_row(
                    rows,
                    selected,
                    slot=account_slot,
                    preferred_default_region=default_region or None,
                )
            else:
                matches = [
                    row for row in rows
                    if str(row.get("profileId") or "") == raw_target
                    and (selected is None or row.get("region") == selected)
                ]
                if len(matches) > 1:
                    regions_found = sorted({str(row.get("region") or "") for row in matches})
                    lines = [f"资料 ID {raw_target} 在多个区服都有绑定，请加区服前缀指定："]
                    ambiguous_buttons: list[QQButton] = []
                    for reg in regions_found:
                        if reg not in REGIONS:
                            continue
                        lines.append(f"· {REGIONS[reg].label}（{reg}）")
                        ambiguous_buttons.append(
                            QQButton(
                                f"切{REGIONS[reg].label[:2]}为主号",
                                "command",
                                f"/{reg} 切换账号 {raw_target}",
                                enter=True,
                                style=0,
                                button_id=f"bdon_switch_{reg}",
                            )
                        )
                    msg = "\n".join(lines)
                    prompt = RichPrompt(
                        plain_text=msg,
                        markdown_text=escape_markdown(msg),
                        buttons=tuple(ambiguous_buttons),
                        per_row=2,
                    )
                    async for result in self._emit_prompt(event, prompt):
                        yield result
                    return
                target_row = matches[0] if matches else None
            if target_row is None or not isinstance(target_row.get("id"), int):
                not_found_msg = f"没有找到匹配的绑定账号；请先发送「{prefix}绑定列表」确认槽位或资料 ID。"
                not_found_buttons: list[QQButton] = [
                    QQButton("绑定列表", "command", "/绑定列表", enter=True, style=1, button_id="bdon_list_bindings"),
                ]
                if actor.private:
                    not_found_buttons.append(
                        QQButton("绑定 MoeNotes", "command", "/绑定 MoeNotes", enter=True, style=0, button_id="bdon_pair")
                    )
                not_found_prompt = RichPrompt(
                    plain_text=not_found_msg,
                    markdown_text=escape_markdown(not_found_msg),
                    buttons=tuple(not_found_buttons),
                )
                async for result in self._emit_prompt(event, not_found_prompt):
                    yield result
                return
            target_region = str(target_row.get("region") or region)
            updated = await cloud.set_primary_binding(
                target_row["id"], actor=actor, region=target_region
            )
            self._invalidate_binding_save_cache(actor)
        except BindingSlotError as exc:
            yield event.plain_result(str(exc))
            return
        except CloudError as exc:
            yield event.plain_result(self._cloud_error_text(exc))
            return

        pid = str(updated.get("profileId") or target_row.get("profileId") or "")
        name = str(updated.get("displayName") or target_row.get("displayName") or "").strip()
        name_part = f"（{name}）" if name else ""
        slot_label = f"u{account_slot} " if account_slot is not None else ""
        msg = f"已将{REGIONS[target_region].label}主号切换为 {slot_label}{pid}{name_part}。"
        if default_region in REGIONS and default_region != target_region:
            msg += (
                f"\n提示：你的个人默认区服当前为{REGIONS[default_region].label}（{default_region}），"
                f"如需不带前缀默认查{REGIONS[target_region].label}，可发送「默认区服 {target_region}」。"
            )
        eprefix = region_cmd_prefix(target_region, default_region=default_region)
        buttons = [
            QQButton("查资料", "command", f"/{eprefix}查资料", enter=True, style=1, button_id="bdon_profile"),
            QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings"),
        ]
        if default_region in REGIONS and default_region != target_region:
            buttons.append(
                QQButton(
                    f"默认切{REGIONS[target_region].label[:2]}",
                    "command",
                    f"/默认区服 {target_region}",
                    enter=True,
                    style=0,
                    button_id="bdon_switch_default",
                )
            )
        switch_prompt = RichPrompt(
            plain_text=msg,
            markdown_text=escape_markdown(msg),
            buttons=tuple(buttons),
            per_row=2,
        )
        async for result in self._emit_prompt(event, switch_prompt):
            yield result

    async def _handle_binding(
        self,
        event: AstrMessageEvent,
        region: str,
        region_prefix: str,
        kind: str,
        args: str,
        *,
        account_slot: int | None = None,
    ):
        """Manage public profile bookmarks without authorizing access to a save."""
        actor = actor_from_event(event)
        if actor is None:
            yield event.plain_result("无法识别当前聊天账号，不能管理绑定。可用资料 ID 查询公开资料。")
            return
        prefix = _display_prefix(region_prefix)
        cloud = self._get_cloud_client()

        if kind == "unbind_save":
            self._cancel_binding_link(actor)
            selected = region if region_prefix else None
            if cloud is None:
                if account_slot is not None and account_slot > 1:
                    yield event.plain_result(str(BindingSlotError(selected or region, account_slot, 1)))
                    return
                try:
                    removed = await self.binding_store.remove(actor, selected)
                except (OSError, ValueError):
                    yield event.plain_result("未能确认所有解绑操作完成；请稍后重试。")
                    return
                if removed:
                    yield event.plain_result("已解绑资料。若需撤销平台上的存档授权，请在 bdon.moe 账号页操作。")
                else:
                    yield event.plain_result("该范围内没有已绑定资料。")
                return

            # Cloud mode: never write or mutate local profile_bindings_v2.json.
            raw_target = self._first_arg(args)
            unbind_all = raw_target.lower() in {"全部", "所有", "all", "清空"}
            removed = False
            removed_labels: list[str] = []
            failure_msg: str | None = None
            promoted_note = ""
            button_marker = next(
                (marker for marker in (
                    _UNBIND_SELECT_MARKER,
                    _UNBIND_CONFIRM_MARKER,
                    _UNBIND_CANCEL_MARKER,
                ) if raw_target.startswith(marker)),
                "",
            )
            button_token = raw_target[len(button_marker):] if button_marker else ""
            button_state = self._unbind_button_states.get(button_token) if button_marker else None
            if button_marker:
                if (
                    not button_token
                    or button_state is None
                    or not self._unbind_button_is_current(button_state, event, actor, cloud)
                ):
                    if button_state is not None and (
                        button_state.cloud is not cloud
                        or button_state.cloud_key != self._cloud_cache_key(cloud)
                    ):
                        self._unbind_button_states.pop(button_token, None)
                    yield event.plain_result("该解绑操作已失效或不属于当前聊天，请重新发送「解绑存档」选择。")
                    return
                expected_stage = "select" if button_marker == _UNBIND_SELECT_MARKER else "confirm"
                if button_state.stage != expected_stage:
                    yield event.plain_result("该解绑操作已使用，请重新发送「解绑存档」选择。")
                    return
                if button_marker == _UNBIND_CANCEL_MARKER:
                    self._unbind_button_states.pop(button_token, None)
                    yield event.plain_result("已取消解绑。")
                    return
            try:
                rows, default_region = await self._fetch_cloud_bindings(event, cloud, selected)
                scoped_rows = [
                    row for row in rows
                    if row.get("region") in SAVE_SERVERS and (selected is None or row.get("region") == selected)
                ]
                if button_marker:
                    matched = self._match_unbind_targets(rows, button_state.targets)
                    if matched is None:
                        self._unbind_button_states.pop(button_token, None)
                        yield event.plain_result(
                            "绑定记录已变化或已不存在，未执行解绑。请重新发送「解绑存档」选择。"
                        )
                        return
                    if button_marker == _UNBIND_SELECT_MARKER:
                        self._unbind_button_states.pop(button_token, None)
                        confirm_token = self._new_unbind_button_token(
                            event, actor, cloud, button_state.targets, "confirm"
                        )
                        prompt = build_unbind_confirmation_prompt(
                            matched,
                            confirm_data=f"/解绑存档 {_UNBIND_CONFIRM_MARKER}{confirm_token}",
                            cancel_data=f"/解绑存档 {_UNBIND_CANCEL_MARKER}{confirm_token}",
                        )
                        async for result in self._emit_prompt(event, prompt):
                            yield result
                        return
                    self._unbind_button_states.pop(button_token, None)
                    targets = matched
                elif account_slot is None and not raw_target:
                    if scoped_rows:
                        button_commands: dict[int, str] = {}
                        valid_targets: list[_UnbindTarget] = []
                        for row in scoped_rows:
                            target = self._unbind_target(row)
                            if target is None:
                                continue
                            valid_targets.append(target)
                            button_commands[target.binding_id] = self._unbind_button_command(
                                event, actor, cloud, (target,), "select"
                            )
                        if len(valid_targets) == len(scoped_rows):
                            button_commands[0] = self._unbind_button_command(
                                event, actor, cloud, tuple(valid_targets), "select"
                            )
                        prompt = build_unbind_prompt(
                            scoped_rows,
                            prefix=prefix,
                            default_region=default_region,
                            button_commands=button_commands,
                        )
                        async for result in self._emit_prompt(event, prompt):
                            yield result
                        return
                    targets = []
                elif account_slot is not None:
                    row = self._select_cloud_binding_row(
                        rows,
                        selected,
                        slot=account_slot,
                        preferred_default_region=default_region or None,
                    )
                    targets = [row] if row is not None else []
                elif unbind_all:
                    targets = scoped_rows
                else:
                    targets = [
                        row for row in rows
                        if str(row.get("profileId") or "") == raw_target
                        and (selected is None or row.get("region") == selected)
                    ]
                    if len(targets) > 1 and selected is None:
                        regions_found = sorted({
                            str(row.get("region") or "") for row in targets
                            if row.get("region") in SAVE_SERVERS
                        })
                        if len(regions_found) > 1:
                            lines = ["资料 ID 在多个区服都有绑定，请加区服前缀指定要解绑的账号："]
                            ambiguous_buttons: list[QQButton] = []
                            for reg in regions_found:
                                region_rows = self._sort_region_bindings([
                                    row for row in rows if row.get("region") == reg
                                ])
                                matched_index = next(
                                    (idx for idx, row in enumerate(region_rows, start=1)
                                     if str(row.get("profileId") or "") == raw_target),
                                    None,
                                )
                                if matched_index is None:
                                    continue
                                pid = str(next(
                                    row.get("profileId") for row in region_rows
                                    if str(row.get("profileId") or "") == raw_target
                                ) or "")
                                display_id = (
                                    pid if validate_profile_id(reg, pid) == pid else "（资料 ID 已隐藏）"
                                )
                                lines.append(
                                    f"· {REGIONS[reg].label}（{reg}） u{matched_index} · {display_id}"
                                )
                                target_row = next(
                                    row for row in region_rows
                                    if str(row.get("profileId") or "") == raw_target
                                )
                                target = self._unbind_target(target_row)
                                if target is None:
                                    continue
                                token = self._new_unbind_button_token(
                                    event, actor, cloud, (target,), "select"
                                )
                                ambiguous_buttons.append(
                                    QQButton(
                                        f"解绑{REGIONS[reg].label[:2]}",
                                        "command",
                                        f"/{reg} 解绑存档 {_UNBIND_SELECT_MARKER}{token}",
                                        enter=True,
                                        style=0,
                                        button_id=f"bdon_unbind_{reg}",
                                    )
                                )
                            if ambiguous_buttons:
                                msg = "\n".join(lines)
                                prompt = RichPrompt(
                                    plain_text=msg,
                                    markdown_text=escape_markdown(msg),
                                    buttons=tuple(ambiguous_buttons),
                                    per_row=2,
                                )
                                async for result in self._emit_prompt(event, prompt):
                                    yield result
                            else:
                                yield event.plain_result(
                                    "无法确认该绑定身份，未执行解绑。请使用带区服前缀的资料 ID 指令。"
                                )
                            return
                    if not targets:
                        yield event.plain_result("没有找到该资料 ID 的绑定记录。")
                        return

                rows_by_id = {row.get("id"): row for row in rows if isinstance(row.get("id"), int)}
                for row in targets:
                    target = row.get("region")
                    bid = row.get("id")
                    if target in SAVE_SERVERS and type(bid) is int:
                        res = await cloud.delete_binding(bid, actor=actor, region=target)
                        removed = True
                        self._binding_save_versions.pop(bid, None)
                        pid_label = str(row.get("profileId") or bid)
                        removed_labels.append(f"{REGIONS[target].label} {pid_label}")
                        promoted_id = res.get("promotedBindingId") if isinstance(res, dict) else None
                        if isinstance(promoted_id, int) and promoted_id in rows_by_id:
                            prow = rows_by_id[promoted_id]
                            promoted_note = (
                                f" 原主号已解绑，已自动将{REGIONS[target].label}账号 "
                                f"{prow.get('profileId', '')} 递补为主号。"
                            )
            except BindingSlotError as exc:
                failure_msg = str(exc)
            except CloudError as exc:
                failure_msg = self._cloud_error_text(exc)
            finally:
                if removed:
                    self._invalidate_binding_save_cache(actor)
            if failure_msg is not None:
                if removed:
                    yield event.plain_result(
                        f"已解绑部分资料（{'、'.join(removed_labels)}），其余解绑失败：{failure_msg}"
                    )
                else:
                    yield event.plain_result(failure_msg)
                return
            if removed:
                unbind_msg = f"已解绑资料。{promoted_note}若需撤销平台上的存档授权，请在 bdon.moe 账号页操作。"
                unbind_buttons: list[QQButton] = [
                    QQButton("绑定列表", "command", "/绑定列表", enter=True, style=1, button_id="bdon_list_bindings"),
                ]
                if actor.private:
                    unbind_buttons.append(
                        QQButton("绑定 MoeNotes", "command", "/绑定 MoeNotes", enter=True, style=0, button_id="bdon_pair")
                    )
                unbind_prompt = RichPrompt(
                    plain_text=unbind_msg,
                    markdown_text=escape_markdown(unbind_msg),
                    buttons=tuple(unbind_buttons),
                )
                async for result in self._emit_prompt(event, unbind_prompt):
                    yield result
            else:
                yield event.plain_result("该范围内没有已绑定资料。")
            return

        # Binding is restricted to private chat via MoeNotes one-time pairing
        # links so every bound account directly syncs its save.
        if not actor.private or actor.group:
            prompt = build_private_only_bind_prompt(
                prefix=prefix,
                has_cloud=cloud is not None,
            )
            async for result in self._emit_prompt(event, prompt):
                yield result
            return

        if cloud is None:
            yield event.plain_result(
                "当前仅支持通过 MoeNotes 链接配对绑定并同步存档，请先由管理员配置 ournotes-cloud 后端。\n"
                f"临时查公开资料可发送「{prefix}查资料 资料ID」。"
            )
            return

        tokens = tokenize_args(args)
        if not tokens or (len(tokens) == 1 and tokens[0].casefold() == "moenotes"):
            prompt = await self._begin_binding_link(event, actor, cloud, prefix=prefix)
            if prompt is not None:
                async for result in self._emit_prompt(event, prompt):
                    yield result
            return

        prompt = build_bind_error_prompt(
            "当前仅支持通过 MoeNotes 链接绑定并同步存档，无需输入资料 ID。\n"
            f"请直接发送「绑定」获取配对链接；临时查公开资料请发送「{prefix}查资料 资料ID」。",
            prefix=prefix,
            code="private_link_only",
        )
        async for result in self._emit_prompt(event, prompt):
            yield result

    @staticmethod
    def _strip_at_tokens(event: AstrMessageEvent, args: str) -> str:
        targets = extract_at_targets(event)
        if not targets:
            return args
        labels = {label.casefold() for label in extract_at_labels(event)}
        kept: list[str] = []
        dropped_generic = False
        for tok in tokenize_args(args):
            lowered = unicodedata.normalize("NFKC", tok).strip().casefold()
            if lowered in labels:
                continue
            if not dropped_generic and lowered.startswith("@"):
                dropped_generic = True
                continue
            kept.append(tok)
        return " ".join(kept).strip()

    @staticmethod
    def _resolve_at_actor(event: AstrMessageEvent) -> tuple[Actor | None, Actor | None, bool]:
        """Return ``(caller_actor, target_actor, is_other_member)`` from event + At segments."""
        caller = actor_from_event(event)
        targets = extract_at_targets(event)
        if not targets:
            return caller, caller, False
        target_actor = actor_for_target(event, targets[0])
        if target_actor is None:
            return caller, None, True
        is_other = caller is None or target_actor.storage_key != caller.storage_key
        return caller, target_actor, is_other

    async def _resolve_target_binding(
        self,
        target_actor: Actor,
        client: CloudClient | MoeNotesClient,
        preferred_region: str | None = None,
        *,
        slot: int | None = None,
    ) -> SaveBinding | None:
        """Resolve another member's public ``SaveBinding`` (never authorizes private save access)."""
        if client is self._get_cloud_client():
            with_prefs = getattr(client, "list_bindings_with_preferences", None)
            if callable(with_prefs):
                rows, default_region = await with_prefs(
                    target_actor.platform,
                    target_actor.sender,
                    actor=target_actor,
                    region=preferred_region,
                )
            else:
                rows = await client.list_bindings(
                    target_actor.platform,
                    target_actor.sender,
                    actor=target_actor,
                    region=preferred_region,
                )
                default_region = ""
            row = self._select_cloud_binding_row(
                rows,
                preferred_region,
                slot=slot,
                preferred_default_region=default_region if default_region in REGIONS else None,
            )
            if not row:
                return None
            reg = str(row.get("region") or "")
            pid = validate_profile_id(reg, str(row.get("profileId") or ""))
            if not pid:
                return None
            return SaveBinding(reg, pid, SAVE_SERVERS[reg], str(row.get("createdAt") or ""))
        try:
            existing = await self.binding_store.get(target_actor, preferred_region)
        except (ValueError, OSError):
            return None
        if slot is not None:
            if existing is None:
                raise BindingSlotError(preferred_region or "tw", slot, 0)
            if slot != 1:
                raise BindingSlotError(existing.region, slot, 1)
        return existing

    async def _handle_privacy(
        self,
        event: AstrMessageEvent,
        region_prefix: str,
        raw_command: str,
        args: str,
    ):
        actor = actor_from_event(event)
        if actor is None:
            yield event.plain_result("无法识别当前账号，暂不能修改隐私设置。")
            return
        prefix = _display_prefix(region_prefix)
        norm = lambda s: unicodedata.normalize("NFKC", s or "").strip().lower().translate(
            str.maketrans({"隱": "隐", "資": "资", "顯": "显", "設": "设", "置": "置"})
        )
        cmd_key = norm(raw_command)
        arg_key = norm(args)
        action = arg_key if cmd_key in {"隐私设置", "隐私", "privacy"} and arg_key else cmd_key

        toggles: dict[str, tuple[str, dict[str, Any]]] = {
            "隐藏id": ("已开启「隐藏资料 ID」（资料卡上将自动打码）。", {"hide_id": True}),
            "显示id": ("已关闭「隐藏资料 ID」。", {"hide_id": False}),
            "隐藏资料": ("已开启「隐藏资料」（禁止他人 @ 查询资料卡与名片）。", {"hide_profile": True}),
            "显示资料": ("已关闭「隐藏资料」。", {"hide_profile": False}),
            "隐藏sk": ("已开启「隐藏排行」（禁止他人 @ 查询个人激奏排行）。", {"hide_ranking": True}),
            "隐藏排行": ("已开启「隐藏排行」（禁止他人 @ 查询个人激奏排行）。", {"hide_ranking": True}),
            "显示sk": ("已关闭「隐藏排行」。", {"hide_ranking": False}),
            "显示排行": ("已关闭「隐藏排行」。", {"hide_ranking": False}),
        }
        async def privacy_op(func: Any, *call_args: Any, **kwargs: Any) -> tuple[bool, Any]:
            try:
                return True, await asyncio.to_thread(func, *call_args, **kwargs)
            except (OSError, UnicodeError) as exc:
                logger.warning("[bdon] privacy store unavailable: %s", type(exc).__name__)
                return False, None

        if action in {"隐藏全部", "全部隐藏", "hideall"}:
            ok, updated = await privacy_op(
                self.privacy_store.set_all, actor.storage_key, True
            )
            if not ok:
                yield event.plain_result("隐私设置暂不可用，请稍后重试。")
                return
            yield event.plain_result("已开启全部隐私限制。\n" + format_privacy_status(updated, prefix=prefix))
            return
        if action in {"显示全部", "全部显示", "showall"}:
            ok, updated = await privacy_op(
                self.privacy_store.set_all, actor.storage_key, False
            )
            if not ok:
                yield event.plain_result("隐私设置暂不可用，请稍后重试。")
                return
            yield event.plain_result("已关闭全部隐私限制。\n" + format_privacy_status(updated, prefix=prefix))
            return
        if action in toggles:
            msg, fields = toggles[action]
            ok, updated = await privacy_op(
                self.privacy_store.update, actor.storage_key, **fields
            )
            if not ok:
                yield event.plain_result("隐私设置暂不可用，请稍后重试。")
                return
            yield event.plain_result(f"{msg}\n" + format_privacy_status(updated, prefix=prefix))
            return
        if cmd_key in {"隐私设置", "隐私", "privacy"} and not arg_key:
            ok, current = await privacy_op(
                self.privacy_store.get, actor.storage_key
            )
            if not ok:
                yield event.plain_result("隐私设置暂不可用，请稍后重试。")
                return
            yield event.plain_result(format_privacy_status(current, prefix=prefix))
            return
        ok, current = await privacy_op(self.privacy_store.get, actor.storage_key)
        if not ok:
            yield event.plain_result("隐私设置暂不可用，请稍后重试。")
            return
        yield event.plain_result(
            f"未知隐私选项「{args}」。\n" + format_privacy_status(current, prefix=prefix)
        )

    async def _handle_refresh_save(
        self,
        event: AstrMessageEvent,
        region: str,
        region_prefix: str,
        *,
        account_slot: int | None = None,
    ):
        prefix = _display_prefix(region_prefix)
        actor = actor_from_event(event)
        if actor is None or not actor.private or actor.group:
            yield event.plain_result("存档更新仅可在私聊执行；请私聊发送「更新存档」。")
            return
        cloud = self._get_cloud_client()
        if cloud is None:
            yield event.plain_result(self._missing_cloud_text())
            return
        preferred_default = self._user_default_regions.get(actor.storage_key, "")
        try:
            binding, cloud_binding_id = await self._resolve_user_binding(
                event,
                cloud,
                region if region_prefix else None,
                slot=account_slot,
                preferred_default_region=preferred_default or None,
            )
        except BindingSlotError as exc:
            yield event.plain_result(str(exc))
            return
        except CloudError as exc:
            yield event.plain_result(self._cloud_error_text(exc))
            return
        if binding is None or cloud_binding_id is None:
            async for result in self._emit_unbound_prompt(
                event,
                f"尚未绑定账号，请先私聊发送「{prefix}绑定」配对存档。",
                prefix=prefix,
                actor=actor,
                cloud=cloud,
            ):
                yield result
            return
        try:
            access = await self._private_access(event, cloud, actor, cloud_binding_id, binding.region)
            had_snapshot = access.snapshot_version > 0 and not access.stale
            current, _data = await self._ensure_save_imported(
                event, cloud, actor, cloud_binding_id, binding.region, access=access
            )
        except CloudError as exc:
            yield event.plain_result(self._save_profile_error_text(exc))
            return
        except Exception:  # noqa: BLE001
            logger.exception("[bdon] refresh_save failed")
            yield event.plain_result("同步存档失败，请稍后重试。")
            return
        self._invalidate_binding_save_cache(actor)
        for bundle_key in [
            item for item in self._profile_bundles
            if len(item) >= 2 and item[0] == binding.region and item[1] == binding.profile_id
        ]:
            self._profile_bundles.pop(bundle_key, None)
        version_tag = f"v{current.snapshot_version}" if current.snapshot_version > 0 else ""
        if current.snapshot_version > 0:
            self._binding_save_versions[cloud_binding_id] = (
                f"快照 {version_tag}" if had_snapshot else f"刚刚同步 · {version_tag}"
            )
        region_label = REGIONS[binding.region].label
        if had_snapshot:
            yield event.plain_result(
                f"{region_label} 存档已是最新版本（{version_tag or '已导入'}），已刷新本地缓存。"
            )
        else:
            yield event.plain_result(
                f"已同步 {region_label} 最新存档（{version_tag or '已导入'}），可直接查看资料或组卡。"
            )

    async def _handle_profile_command(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        kind: str,
        args: str,
        *,
        account_slot: int | None = None,
        cooldown_checked: bool = False,
    ):
        client = self._get_online_client()
        if client is None:
            yield event.plain_result(self._missing_secret_text())
            return
        actor, target_actor, is_at_other = self._resolve_at_actor(event)
        clean_args = self._strip_at_tokens(event, args) if (is_at_other or extract_at_targets(event)) else args
        if is_at_other and target_actor is None:
            yield event.plain_result("无法识别被 @ 的用户，请确认对方是有效账号后再试。")
            return
        user_key = actor.storage_key if actor else self._gacha_user(event)
        query = self._first_arg(clean_args)
        if kind in {"profile", "song_progress"} and account_slot is not None and query:
            prefix = _display_prefix(region_prefix)
            command = "查资料" if kind == "profile" else "查歌曲进度"
            yield event.plain_result(
                f"用法冲突：已指定绑定槽位 u{account_slot}，请勿同时填写资料 ID「{query}」。"
                f"可发送「{prefix}{command} u{account_slot}」或「{prefix}{command} {query}」。"
            )
            return
        if kind == "song_progress" and (actor is None or not actor.private or is_at_other):
            yield event.plain_result("「查歌曲进度」仅支持私聊查询本人账号；请私聊发送「查歌曲进度」（未绑定请先私聊发送「绑定」）。")
            return
        if not cooldown_checked:
            wait = self._profile_cooldown(user_key, mark=False)
            if wait:
                yield event.plain_result(f"查询太频繁，请 {wait} 秒后再试。")
                return
        if kind == "profile" and is_at_other and target_actor is not None:
            if query:
                yield event.plain_result("已 @ 群友查询，请不要同时填写资料 ID。")
                return
            target_privacy = await asyncio.to_thread(
                self.privacy_store.get, target_actor.storage_key
            )
            if target_privacy.hide_profile:
                yield event.plain_result("对方已开启「隐藏资料」，无法通过 @ 查询。")
                return
            try:
                target_binding = await self._resolve_target_binding(
                    target_actor,
                    client,
                    region if region_prefix else None,
                    slot=account_slot,
                )
            except BindingSlotError as exc:
                yield event.plain_result(str(exc))
                return
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            if target_binding is None:
                yield event.plain_result("对方尚未绑定对应区服账号。")
                return
            if target_binding.region != region:
                region = target_binding.region
                script = resolve_region(region)[1]
                try:
                    dataset = await self.manager.get_dataset(region, script)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("[bdon] masterdata unavailable for %s", region)
                    yield event.plain_result(f"{REGIONS[region].label} 数据暂不可用，请稍后重试")
                    return
            if not cooldown_checked:
                wait = self._profile_cooldown(user_key)
                if wait:
                    yield event.plain_result(f"查询太频繁，请 {wait} 秒后再试。")
                    return
                cooldown_checked = True
            async for result in self._handle_profile(
                event,
                client,
                user_key,
                target_binding,
                None,
                region,
                script,
                region_prefix,
                dataset,
                target_binding.profile_id,
                cooldown_checked=True,
                owner_storage_key=target_actor.storage_key,
                allow_private_save=False,
            ):
                yield result
            return
        binding, cloud_binding_id = None, None
        preferred_default = self._user_default_regions.get(actor.storage_key, "") if actor else ""
        if not query or kind == "song_progress" or account_slot is not None:
            preferred = region if region_prefix else (infer_profile_region(query) if query else None)
            try:
                binding, cloud_binding_id = await self._resolve_user_binding(
                    event, client, preferred,
                    slot=account_slot,
                    preferred_default_region=preferred_default or None,
                )
            except BindingSlotError as exc:
                yield event.plain_result(str(exc))
                return
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return

        if kind == "song_progress":
            async for result in self._handle_song_progress(
                event,
                client,
                user_key,
                binding,
                cloud_binding_id,
                region,
                script,
                region_prefix,
                dataset,
                query,
                cooldown_checked=cooldown_checked,
            ):
                yield result
            return

        profile_id = query or (binding.profile_id if binding else "")
        if not profile_id:
            cloud_client = self._get_cloud_client()
            notice = await self._legacy_migration_notice(actor)
            async for result in self._emit_unbound_prompt(
                event,
                self._profile_usage_text(
                    _display_prefix(region_prefix), has_cloud=cloud_client is not None
                ) + notice,
                prefix=_display_prefix(region_prefix),
                actor=actor,
                cloud=cloud_client,
            ):
                yield result
            return
        effective = (
            self._profile_region(region, bool(region_prefix), profile_id)
            if query
            else (binding.region if binding else region)
        )
        normalised = validate_profile_id(effective, profile_id)
        if normalised is None:
            yield event.plain_result(self._profile_id_format_text(effective))
            return
        if query and binding is None and client is self._get_cloud_client():
            # An explicit own profile ID should still show the bound save
            # progress instead of silently degrading to public-only data.
            try:
                rows, _ = await self._fetch_cloud_bindings(event, client)
            except CloudError:
                rows = []
            for row in rows:
                if (
                    str(row.get("region") or "") == effective
                    and str(row.get("profileId") or "").strip() == normalised
                ):
                    binding = SaveBinding(
                        effective, normalised, SAVE_SERVERS[effective],
                        str(row.get("createdAt") or ""),
                    )
                    row_id = row.get("id")
                    cloud_binding_id = row_id if type(row_id) is int and row_id > 0 else None
                    break
        if effective != region:
            # A bare Japanese id (or another server's 11-digit id) selects a
            # different MasterData tree than the default region. The region was
            # inferred here (an explicit prefix never reaches this branch), so
            # the text follows that server's own script instead of the cn
            # default's Simplified Chinese.
            region = effective
            script = resolve_region(region)[1]
            try:
                dataset = await self.manager.get_dataset(region, script)
            except Exception as exc:  # noqa: BLE001
                logger.exception("[bdon] masterdata unavailable for %s", region)
                yield event.plain_result(
                    f"{REGIONS[region].label} 数据暂不可用，请稍后重试"
                )
                return

        if not cooldown_checked:
            wait = self._profile_cooldown(user_key)
            if wait:
                yield event.plain_result(f"查询太频繁，请 {wait} 秒后再试。")
                return
            cooldown_checked = True
        async for result in self._handle_profile(
            event,
            client,
            user_key,
            binding,
            cloud_binding_id,
            region,
            script,
            region_prefix,
            dataset,
            normalised,
            cooldown_checked=True,
        ):
            yield result

    async def _handle_profile(
        self,
        event: AstrMessageEvent,
        client: CloudClient | MoeNotesClient,
        user_key: str,
        binding: SaveBinding | None,
        cloud_binding_id: int | None,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        profile_id: str,
        *,
        cooldown_checked: bool = False,
        owner_storage_key: str | None = None,
        allow_private_save: bool = True,
    ):
        if not cooldown_checked:
            wait = self._profile_cooldown(user_key)
            if wait:
                yield event.plain_result(f"查询太频繁，请 {wait} 秒后再试。")
                return
        actor = actor_from_event(event)
        has_cloud = client is self._get_cloud_client()
        save_note = (
            "当前显示公开资料；存档进度仅对本人已配对账号显示。"
            if has_cloud
            else "当前显示公开资料；配置 ournotes-cloud 并私聊发送「绑定」后可显示存档进度。"
        )
        can_load_save = bool(
            allow_private_save
            and cloud_binding_id is not None
            and actor
            and (actor.private or actor.group)
            and binding
            and binding.region == region
            and binding.profile_id == profile_id
        )
        privacy_owner = owner_storage_key or (
            actor.storage_key
            if (actor and binding and binding.region == region and binding.profile_id == profile_id)
            else ""
        )
        owner_privacy = (
            await asyncio.to_thread(self.privacy_store.get, privacy_owner)
            if privacy_owner
            else None
        )
        mask_id = bool(owner_privacy and owner_privacy.hide_id)

        async def load_save() -> tuple[SaveSummary | None, SaveAccess | None]:
            nonlocal save_note
            try:
                summary, access = await self._get_save_summary(
                    event, actor, client, binding, dataset, region, script,
                    cloud_binding_id=cloud_binding_id,
                    allow_group=bool(actor and actor.group),
                )
            except SaveError as exc:
                save_note = str(exc)
                return None, None
            except CloudError as exc:
                save_note = self._save_profile_error_text(exc)
                return None, None
            except Exception:  # noqa: BLE001 - keep the profile page renderable
                logger.warning("[bdon] save summary unavailable")
                save_note = "存档进度暂不可用。"
                return None, None
            save_note = "；".join(summary.issues)
            return summary, access

        # The public card, the private save summary and the profile card image
        # are independent network calls; run them concurrently so a profile
        # view waits for the slowest one instead of the sum.
        background_task = asyncio.create_task(
            self._profile_background(client, region, profile_id)
        )
        summary_task = (
            asyncio.create_task(load_save()) if can_load_save else None
        )
        extra_task: asyncio.Task[Any] | None = None
        try:
            try:
                bundle = await self._fetch_profile_bundle(
                    client, region, profile_id, dataset
                )
            except (ProfileError, CloudError) as exc:
                yield event.plain_result(self._profile_error_text(exc))
                return
            except Exception:  # noqa: BLE001 - a bad payload must not kill the command
                logger.exception("[bdon] profile fetch failed")
                yield event.plain_result("读取玩家资料失败，请稍后重试。")
                return

            try:
                profile_obj = getattr(bundle, "profile", None)
                total_card_pages = getattr(profile_obj, "profile_card_pages", 0)
                if total_card_pages > 1:
                    extra_task = asyncio.create_task(
                        self._profile_extra_cards(
                            client, region, profile_id, total_card_pages
                        )
                    )
                background = await background_task
                if summary_task is not None:
                    summary, access = await summary_task
                else:
                    summary, access = None, None
                if "_profile_context" in self.__dict__:
                    context = await asyncio.to_thread(
                        self._profile_context,
                        region,
                        script,
                        dataset,
                        bundle,
                        summary,
                        background,
                        save_note,
                    )
                else:
                    profile_reader = await self._profile_table_reader(region, summary)
                    context = await asyncio.to_thread(
                        self._profile_context,
                        region,
                        script,
                        dataset,
                        bundle,
                        summary,
                        background,
                        save_note,
                        display_profile_id=mask_profile_id(profile_id) if mask_id else profile_id,
                        read_table=profile_reader,
                    )
                if extra_task is not None:
                    extra_cards = await extra_task
                    if extra_cards and isinstance(context, dict):
                        cards = list(context.get("profile_cards") or [])
                        cards.extend(extra_cards)
                        context["profile_cards"] = cards
            except Exception:  # noqa: BLE001 - keep command failures user-visible
                logger.exception("[bdon] profile context failed")
                yield event.plain_result("读取玩家资料失败，请稍后重试。")
                return
        finally:
            tasks = [
                task for task in (background_task, summary_task, extra_task)
                if task is not None
            ]
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

        try:
            path = await self.renderer.render(
                "profile.html", context, width=PROFILE_WIDTH, image_type="jpeg",
                quality=PROFILE_JPEG_QUALITY, scale="high",
                **({"cache_ttl": 0, "private": True} if access is not None else {}),
            )
            # One live recheck after rendering is the delivery boundary; the
            # summary itself already authorized the exact snapshot above.
            if access is not None:
                current = await self._private_access(
                    event, client, actor, access.binding_id, region,
                    allow_group=bool(actor and actor.group),
                )
                if current != access:
                    raise self._proof_required()
        except CloudError as exc:
            yield event.plain_result(self._save_profile_error_text(exc))
            return
        except Exception:  # noqa: BLE001 - never echo private render payloads or paths
            logger.warning("[bdon] profile render failed")
            yield event.plain_result("资料图片渲染失败，请稍后重试。")
            return
        yield event.image_result(str(path))

    async def _fetch_profile_bundle(
        self,
        client: CloudClient | MoeNotesClient,
        region: str,
        profile_id: str,
        dataset: Any,
    ) -> ProfileBundle:
        event = self._current_event(dataset)
        event_id = event.id if event is not None else None
        key = (region, profile_id, event_id)
        ttl = max(1, _as_int(self.config.get("profile_cache_minutes"), 10)) * 60
        cached = self._profile_bundles.get(key)
        if cached is not None and time.time() - cached.fetched_at < ttl:
            self._profile_bundles.move_to_end(key)
            return cached

        complete = True
        level: int | None = None
        avatar_id: int | None = None

        async def fetch_players() -> tuple[list[dict[str, Any]], bool]:
            try:
                return await client.players(region, [profile_id]), True
            except (ProfileError, CloudError) as exc:
                logger.info(
                    "[bdon] profile subquery unavailable: region=%s field=players status=%s code=%s",
                    region, getattr(exc, "status", 0), getattr(exc, "code", ""),
                )
                return [], bool(exc.not_found)

        # ``players`` is independent of the profile response and is the
        # authoritative accountId -> playerId mapping.
        players_task = asyncio.create_task(fetch_players())
        try:
            profile = await client.profile(region, profile_id)
        except BaseException:
            # CancelledError is a BaseException; always cancel the sibling
            # request when the profile fetch is cancelled or fails.
            players_task.cancel()
            await asyncio.gather(players_task, return_exceptions=True)
            raise
        players, players_complete = await players_task
        complete = complete and players_complete
        player_id = profile.player_id
        match = next(
            (
                player
                for player in players
                if str(player.get("playerId")) == profile.player_id
                or str(player.get("accountId")) == profile_id
            ),
            None,
        )
        if match is not None:
            level = _as_int(match.get("level"), 0) or None
            avatar_id = _as_int(match.get("avatarId"), 0) or None
            player_id = str(match.get("playerId") or player_id)

        async def fetch_favorites() -> tuple[int | None, bool]:
            try:
                return await client.favorites(region, player_id), True
            except (ProfileError, CloudError) as exc:
                logger.info(
                    "[bdon] profile subquery unavailable: region=%s field=favorites status=%s code=%s",
                    region, getattr(exc, "status", 0), getattr(exc, "code", ""),
                )
                return None, bool(exc.not_found)

        async def fetch_deck() -> tuple[Any | None, bool]:
            if event_id is None:
                return None, True
            skip_key = (region, event_id, player_id)
            global_key = (region, event_id, "*")
            now = time.monotonic()
            if (
                self._profile_deck_skip_until.get(skip_key, 0.0) > now
                or self._profile_deck_skip_until.get(global_key, 0.0) > now
            ):
                return None, False
            try:
                deck = await client.event_deck(region, event_id, player_id)
            except (ProfileError, CloudError) as exc:
                logger.info(
                    "[bdon] profile subquery unavailable: region=%s field=event_deck status=%s code=%s",
                    region, getattr(exc, "status", 0), getattr(exc, "code", ""),
                )
                # The public event-deck endpoint is optional and can fail
                # upstream. A 5xx/timeout is usually global (the same endpoint
                # fails for every player), so back off the whole region/event
                # briefly instead of probing once per viewer.
                status = getattr(exc, "status", 0)
                code = str(getattr(exc, "code", "") or "")
                upstream_wide = status in {502, 503, 504} or code in {"timeout", "network"}
                if len(self._profile_deck_skip_until) >= 512:
                    self._profile_deck_skip_until.clear()
                if upstream_wide:
                    self._profile_deck_skip_until[global_key] = now + 180.0
                else:
                    self._profile_deck_skip_until[skip_key] = now + 60.0
                return None, bool(exc.not_found)
            self._profile_deck_skip_until.pop(skip_key, None)
            return deck, True

        (favorites, favorites_complete), (deck, deck_complete) = await asyncio.gather(
            fetch_favorites(), fetch_deck()
        )
        complete = complete and favorites_complete and deck_complete
        bundle = ProfileBundle(
            profile=profile,
            favorites=favorites,
            level=level,
            deck=deck,
            fetched_at=time.time(),
            avatar_id=avatar_id,
            event_id=event_id,
            complete=complete,
        )
        if not complete:
            return bundle
        self._profile_bundles[key] = bundle
        self._profile_bundles.move_to_end(key)
        while len(self._profile_bundles) > 128:
            self._profile_bundles.popitem(last=False)
        return bundle

    @staticmethod
    def _current_event(dataset: Any) -> Any | None:
        ongoing = [event for event in dataset.events if event.status == "ongoing"]
        if not ongoing:
            return None

        def sort_key(event: Any) -> float:
            start = getattr(event, "start_dt", None)
            return start.timestamp() if start is not None else 0.0

        return max(ongoing, key=sort_key)

    async def _profile_background(
        self,
        client: CloudClient | MoeNotesClient,
        region: str,
        profile_id: str,
        page: int = 1,
        *,
        size: tuple[int, int] = PROFILE_CARD_SIZE,
    ) -> str:
        path = self.profile_card_dir / f"{region}-{profile_id}-{page}.png"
        ttl = max(1, _as_int(self.config.get("profile_cache_minutes"), 10)) * 60

        def read_cached() -> str:
            try:
                if path.is_file() and time.time() - path.stat().st_mtime < ttl:
                    return card_data_uri(path.read_bytes(), size=size)
            except OSError:
                pass
            return ""

        cached = await asyncio.to_thread(read_cached)
        if cached:
            return cached

        raw: bytes | None = None
        try:
            raw = await client.card(region, profile_id, page)
        except (ProfileError, CloudError) as exc:
            if not exc.not_found:
                logger.info(
                    "[bdon] profile card unavailable for %s page=%s: status=%s code=%s",
                    region,
                    page,
                    getattr(exc, "status", 0),
                    getattr(exc, "code", ""),
                )
        if raw is None and bool(self.config.get("profile_public_card_fallback", True)):
            raw = await self._download_image(public_card_url(region, profile_id, page))
        if not raw:
            return ""
        uri = await asyncio.to_thread(card_data_uri, raw, size=size)
        if not uri:
            return ""
        await asyncio.to_thread(_write_bytes_atomic, path, raw)
        await asyncio.to_thread(self._cleanup_profile_cards)
        return uri

    async def _profile_extra_cards(
        self,
        client: CloudClient | MoeNotesClient,
        region: str,
        profile_id: str,
        total_pages: int,
    ) -> list[dict[str, Any]]:
        limit = min(int(total_pages or 0), MAX_PROFILE_CARDS)
        if limit <= 1:
            return []
        pages = list(range(2, limit + 1))
        results = await asyncio.gather(
            *(
                self._profile_background(
                    client,
                    region,
                    profile_id,
                    page=p,
                    size=PROFILE_CARD_THUMB_SIZE,
                )
                for p in pages
            ),
            return_exceptions=True,
        )
        return [
            {"page": p, "src": uri}
            for p, uri in zip(pages, results)
            if isinstance(uri, str) and uri
        ]

    def _cleanup_profile_cards(self) -> None:
        stamped: list[tuple[float, Path]] = []
        try:
            candidates = [
                path
                for pattern in ("*.png", "*.jpg", "*.jpeg")
                for path in self.profile_card_dir.glob(pattern)
            ]
        except OSError:
            return
        for item in candidates:
            try:
                stamped.append((item.stat().st_mtime, item))
            except OSError:
                continue
        stamped.sort(key=lambda pair: pair[0], reverse=True)
        cutoff = time.time() - 24 * 3600
        for index, (mtime, path) in enumerate(stamped):
            try:
                if index >= 80 or mtime < cutoff:
                    path.unlink()
            except OSError:
                continue

    async def _character_rank_rows(
        self, region: str, script: str
    ) -> list[tuple[int, int]]:
        read_table = getattr(self.manager, "read_table", None)
        if not callable(read_table):
            return []
        rows = await asyncio.to_thread(read_table, region, "MasterCharacterRank")
        if not rows:
            now = time.monotonic()
            last_attempt = self._character_rank_sync_attempted_at.get(region, float("-inf"))
            if now - last_attempt >= 600.0:
                self._character_rank_sync_attempted_at[region] = now
                # Older installs synced before this table was listed as optional;
                # one forced sync (rate-limited per region) fills it without repeated full syncs.
                try:
                    get_dataset = getattr(self.manager, "get_dataset", None)
                    if callable(get_dataset):
                        await get_dataset(region, script, force_sync=True)
                    rows = await asyncio.to_thread(read_table, region, "MasterCharacterRank")
                except Exception as exc:  # noqa: BLE001 - ranks are optional
                    logger.info("[bdon] character rank table unavailable: %s", exc)
        return parse_rank_rows(rows)

    async def _profile_table_reader(
        self, region: str, summary: SaveSummary | None
    ) -> Any:
        """Preload profile power tables off the event loop.

        ``build_band_rows`` is synchronous and reads up to six MemberCard /
        SupportCard tables. Loading them in worker threads here keeps the
        event loop responsive while preserving the sync rendering helper.
        """
        if summary is None:
            return None
        member_cards = getattr(summary, "member_cards", None) or []
        support_cards = getattr(summary, "support_cards", None) or []
        if not member_cards and not support_cards:
            return None
        tables: list[str] = []
        if member_cards:
            tables.extend([
                "MasterMemberCard",
                "MasterMemberCardLevel",
                "MasterMemberCardAwake",
                "MasterMemberCardRank",
            ])
        if support_cards:
            tables.extend(["MasterSupportCard", "MasterSupportCardLevel"])
        loaded: dict[str, list[dict[str, Any]]] = {}
        for table in tables:
            try:
                loaded[table] = await asyncio.to_thread(
                    self.manager.read_table, region, table
                )
            except Exception:  # noqa: BLE001 - optional profile tables
                loaded[table] = []
        return lambda _region, table: loaded.get(table, [])

    async def _catalog_tables(
        self, region: str, names: tuple[str, ...]
    ) -> dict[str, list[dict[str, Any]]]:
        """Load catalog MasterData tables off the event loop."""
        read_table = getattr(self.manager, "read_table", None)
        if not callable(read_table):
            return {name: [] for name in names}

        def load() -> dict[str, list[dict[str, Any]]]:
            loaded: dict[str, list[dict[str, Any]]] = {}
            for name in names:
                try:
                    rows = read_table(region, name)
                except Exception:  # noqa: BLE001 - optional catalog tables
                    rows = []
                loaded[name] = rows if isinstance(rows, list) else []
            return loaded

        return await asyncio.to_thread(load)

    async def _get_save_summary(
        self,
        event: AstrMessageEvent,
        actor: Actor,
        client: CloudClient | MoeNotesClient,
        binding: SaveBinding,
        dataset: Any,
        region: str,
        script: str,
        *,
        cloud_binding_id: int | None = None,
        allow_group: bool = False,
    ) -> tuple[SaveSummary, SaveAccess]:
        if cloud_binding_id is None or client is not self._get_cloud_client():
            raise self._proof_required()
        access = await self._private_access(
            event, client, actor, cloud_binding_id, region, allow_group=allow_group,
        )
        if access.profile_id != binding.profile_id:
            raise self._proof_required()
        if allow_group and (access.snapshot_version <= 0 or access.stale):
            raise CloudError(
                "group save refresh requires private chat",
                status=403,
                code="group_save_refresh_required",
            )
        ttl = max(1, _as_int(self.config.get("save_cache_minutes"), 10)) * 60
        client_key = self._cloud_cache_key(client)
        key = (client_key, actor, access, script)
        cached = self._save_summaries.get(key)
        if (
            cached is not None
            and time.time() - cached.fetched_at < ttl
            and not access.stale
            and access.snapshot_version > 0
        ):
            self._save_summaries.move_to_end(key)
            return cached, access
        # SaveProgression(autoImport=1) imports a missing/stale snapshot on the
        # server, so one request replaces the old save-access + import + recheck
        # + progression sequence. Group chat is read-only: only the sender's
        # own profile card, card box, reward-mining and character pages may
        # read an existing snapshot, never trigger a download/import from a
        # group message.
        progression = await client.save_progression(
            cloud_binding_id, refresh=False, auto_import=not allow_group,
            actor=actor, region=region,
        )
        fresh = SaveAccess.from_response(progression, cloud_binding_id, region)
        if (
            fresh is None
            or fresh.profile_id != binding.profile_id
            or fresh.snapshot_version <= 0
            or fresh.stale
            or not access.same_binding(fresh)
        ):
            raise self._proof_required()
        access = fresh
        key = (client_key, actor, access, script)
        cached = self._save_summaries.get(key)
        if cached is not None and time.time() - cached.fetched_at < ttl:
            self._save_summaries.move_to_end(key)
            return cached, access
        rank_rows = await self._character_rank_rows(region, script)
        character_ids = [
            character.id for character in dataset.characters.values() if not character.is_non_playable
        ]
        summary = await asyncio.to_thread(summary_from_progression, progression, rank_rows, character_ids)
        summary.fetched_at = time.time()
        if not rank_rows:
            summary.issues.append("MasterCharacterRank 数据表未同步，角色 Rank 暂不可用")
        self._save_summaries[key] = summary
        self._save_summaries.move_to_end(key)
        while len(self._save_summaries) > 64:
            self._save_summaries.popitem(last=False)
        return summary, access

    @staticmethod
    def _song_charts(dataset: Any) -> list[tuple[int, str, str, float]]:
        charts: list[tuple[int, str, str, float]] = []
        now = datetime.now(timezone.utc)
        for song in dataset.songs:
            start = getattr(song, "start_dt", None)
            if start is not None:
                if start.tzinfo is None:
                    try:
                        start = start.replace(
                            tzinfo=ZoneInfo(getattr(song, "timezone", "UTC"))
                        )
                    except Exception:  # noqa: BLE001 - missing tzdata
                        start = start.replace(tzinfo=timezone.utc)
                if start > now:
                    # Unreleased songs are spoilers on the site and have no
                    # achievable clear record yet.
                    continue
            for difficulty in song.difficulties:
                if difficulty.level <= 0:
                    continue
                # display_level carries the fractional chart level (26.9);
                # the integer level alone would merge those buckets.
                try:
                    level_value = float(difficulty.display_level)
                except (TypeError, ValueError, OverflowError):
                    try:
                        level_value = float(difficulty.level)
                    except (TypeError, ValueError, OverflowError):
                        continue
                charts.append(
                    (
                        song.id,
                        difficulty.key,
                        difficulty.display_level,
                        level_value,
                    )
                )
        return charts

    @staticmethod
    def _profile_bands(dataset: Any, summary: SaveSummary | None) -> list[dict[str, Any]]:
        bands: list[dict[str, Any]] = []
        for band_id in sorted(dataset.bands):
            band = dataset.bands[band_id]
            characters = sorted(
                (
                    character
                    for character in dataset.characters.values()
                    if character.band_id == band_id and not character.is_non_playable
                ),
                key=lambda character: character.id,
            )[:5]
            if not characters:
                continue
            rows = [
                {
                    "name": character.short_name or character.name,
                    "full_name": character.name,
                    "face": character.face_url,
                    "face_fallback": character.face_fallback,
                    "rank": (
                        summary.character_ranks.get(character.id)
                        if summary is not None
                        else None
                    ),
                }
                for character in characters
            ]
            ranks = [row["rank"] for row in rows if row["rank"] is not None]
            bands.append(
                {
                    "name": band.name,
                    "color": band.color,
                    "characters": rows,
                    "avg": round(sum(ranks) / len(ranks), 1) if ranks else None,
                    "max": max(ranks) if ranks else None,
                }
            )
        return bands

    @staticmethod
    def _profile_deck(
        dataset: Any, builder: AssetBuilder, deck: Any
    ) -> dict[str, Any] | None:
        if deck is None or not getattr(deck, "slots", None):
            return None
        cards = {card.id: card for card in dataset.cards}
        supports = {support.id: support for support in dataset.supports}
        characters = getattr(dataset, "characters", {}) or {}
        slots: list[dict[str, Any]] = []
        for slot in deck.slots[:5]:
            member = cards.get(slot.member_card_id)
            support = supports.get(slot.support_card_id)
            member_art, member_fallback = (
                builder.derivative(f"MemberCard/{member.asset_id}/member_thumbnail")
                if member is not None
                else ("", "")
            )
            member_char = (
                characters.get(member.character_id) if member is not None else None
            )
            support_art, support_fallback = (
                builder.derivative(f"SupportCard/{support.asset_id}/snap_thumbnail")
                if support is not None
                else ("", "")
            )
            slots.append(
                {
                    "member_art": member_art,
                    "member_art_fallback": member_fallback,
                    "member_face_fallback": (
                        member_char.face_url if member_char is not None else ""
                    ),
                    "member_rarity": member.rarity if member is not None else None,
                    "member_rarity_label": (
                        member.rarity_label if member is not None else ""
                    ),
                    "member_rarity_icon": (
                        member.rarity_icon if member is not None else ""
                    ),
                    "member_attr": member.type_label if member is not None else "",
                    "member_awake": slot.member_awake,
                    "member_rank": slot.member_rank,
                    "support_art": support_art,
                    "support_art_fallback": support_fallback,
                    "support_rarity": support.rarity if support is not None else None,
                    "support_rarity_label": (
                        support.rarity_label if support is not None else ""
                    ),
                    "support_rarity_icon": (
                        support.rarity_icon if support is not None else ""
                    ),
                    "support_attr": support.type_label if support is not None else "",
                    "support_rank": slot.support_rank,
                }
            )
        if not slots:
            return None
        return {
            "name": deck.name or "当前编队",
            "total_power": deck.total_power,
            "slots": slots,
        }

    @classmethod
    def _profile_save_deck(
        cls,
        dataset: Any,
        builder: AssetBuilder,
        summary: SaveSummary | None,
    ) -> dict[str, Any] | None:
        """Fallback current formation from the player's own save.

        The public event-deck endpoint is optional upstream and can fail or be
        unavailable for a region.  A bound player's save still carries their
        last/main deck, so the profile card can show it without guessing.
        """
        if summary is None or summary.deck is None:
            return None
        saved = summary.deck
        owned_members = {card.master_id: card for card in summary.member_cards}
        owned_supports = {card.master_id: card for card in summary.support_cards}
        slots: list[DeckSlot] = []
        for member_id, support_id in zip(saved.member_card_ids, saved.support_card_ids):
            if member_id <= 0:
                continue
            member = owned_members.get(member_id)
            support = owned_supports.get(support_id)
            slots.append(
                DeckSlot(
                    member_id,
                    member.awake if member is not None else 0,
                    member.rank if member is not None else 0,
                    support_id,
                    support.rank if support is not None else 0,
                )
            )
        if not slots:
            return None
        rendered = cls._profile_deck(
            dataset,
            builder,
            EventDeck(name=saved.name or "当前编队", total_power=0, slots=slots),
        )
        if rendered is not None:
            rendered["source"] = saved.source or "save"
        return rendered

    def _profile_context(
        self,
        region: str,
        script: str,
        dataset: Any,
        bundle: ProfileBundle,
        summary: SaveSummary | None,
        background: str,
        save_note: str,
        *,
        display_profile_id: str | None = None,
        read_table: Any = None,
    ) -> dict[str, Any]:
        region_profile = REGIONS[region]
        builder = AssetBuilder(self.manager.asset_base, region_profile, script)
        # The profile API exposes an avatar id but no avatar URL.  The id is a
        # character id, so its face is the same picture the game shows; the
        # favorite card's character is the fallback.
        avatar_face = ""
        if bundle.avatar_id:
            character = dataset.characters.get(bundle.avatar_id)
            if character is not None:
                avatar_face = character.face_url
        if not avatar_face:
            favorite_card = next(
                (
                    item
                    for item in dataset.cards
                    if item.id == bundle.profile.favorite_card_id
                ),
                None,
            )
            if favorite_card is not None:
                character = dataset.characters.get(favorite_card.character_id)
                if character is not None:
                    avatar_face = character.face_url
        bands = self._profile_bands(dataset, summary)
        table_reader = read_table or self.manager.read_table
        band_rows = build_band_rows(
            dataset, summary, table_reader, region
        )
        ranks = [
            character["rank"]
            for band in bands
            for character in band["characters"]
            if character["rank"] is not None
        ]
        songs = summarize_songs(
            summary.song_progress if summary is not None else {},
            self._song_charts(dataset),
        )
        short_labels = {entry[0]: entry[1] for entry in DIFFICULTIES}
        song_rows = []
        for key in DIFFICULTY_ORDER:
            item = songs.by_difficulty.get(key)
            if item is None:
                continue
            song_rows.append(
                {
                    "key": key,
                    "short": short_labels.get(key, key.upper()),
                    "long": key.upper(),
                    "total": item.total,
                    "cleared": item.cleared,
                    "fc": item.full_combo,
                    "ap": item.all_perfect,
                    "cleared_pct": (
                        round(item.cleared / item.total * 100, 1)
                        if item.total
                        else 0
                    ),
                    "fc_pct": (
                        round(item.full_combo / item.total * 100, 1)
                        if item.total
                        else 0
                    ),
                    "ap_pct": (
                        round(item.all_perfect / item.total * 100, 1)
                        if item.total
                        else 0
                    ),
                }
            )
        # Level bands complement the difficulty table: they show how far into
        # the chart-level range the player is, which is the number rhythm-game
        # players actually compare.
        level_bands = []
        for label, low, high in (
            ("31+", 31.0, float("inf")),
            ("29–30", 29.0, 30.999),
            ("27–28", 27.0, 28.999),
            ("25–26", 25.0, 26.999),
            ("≤24", 0.0, 24.999),
        ):
            total = cleared = fc = ap = 0
            for level in songs.levels:
                value = coerce_float(level.get("level_value"), 0.0)
                if low <= value <= high:
                    total += int(level.get("total") or 0)
                    cleared += int(level.get("cleared") or 0)
                    fc += int(level.get("full_combo") or 0)
                    ap += int(level.get("all_perfect") or 0)
            if total:
                level_bands.append(
                    {
                        "label": label,
                        "total": total,
                        "cleared": cleared,
                        "fc": fc,
                        "ap": ap,
                        "cleared_pct": round(cleared / total * 100, 1),
                    }
                )
        highest_cleared = next(
            (
                level["level"]
                for level in songs.levels
                if int(level.get("cleared") or 0) > 0
            ),
            None,
        )
        rank_stats = {
            "avg": round(sum(ranks) / len(ranks), 1) if ranks else None,
            "max": max(ranks) if ranks else None,
            "sum": sum(ranks),
            "count": len(ranks),
        }
        deck = self._profile_deck(dataset, builder, bundle.deck)
        if deck is None:
            deck = self._profile_save_deck(dataset, builder, summary)
        overview = build_profile_overview(
            dataset, summary, deck.get("total_power") if deck else None
        )
        current_event = next((event for event in dataset.events if event.id == bundle.event_id), None)
        shown_id = display_profile_id or bundle.profile.profile_id
        shown_name = bundle.profile.name
        raw_profile_id = str(bundle.profile.profile_id or "")
        if (
            display_profile_id
            and raw_profile_id
            and display_profile_id != raw_profile_id
            and raw_profile_id in shown_name
        ):
            # The fallback name ("玩家 <profileId>") must not bypass hide_id.
            shown_name = shown_name.replace(raw_profile_id, display_profile_id)
        player_view = (
            replace(bundle.profile, name=shown_name)
            if shown_name != bundle.profile.name
            else bundle.profile
        )
        return {
            "region": region_profile,
            "page_title": f"{shown_name} · 玩家资料 · 汐见萤Bot",
            "background": background,
            "profile_cards": [{"page": 1, "src": background}] if background else [],
            "player": player_view,
            "display_profile_id": shown_id,
            "level": bundle.level,
            "favorites": bundle.favorites,
            "avatar_face": avatar_face,
            "updated": format_timestamp(
                bundle.profile.last_updated_at, region_profile.timezone
            ),
            "region_label": region_profile.label,
            "profile_card_name": bundle.profile.profile_card_name or "—",
            "profile_card_pages": bundle.profile.profile_card_pages,
            "deck": deck,
            "deck_power": deck.get("total_power") if deck else None,
            "overview": overview,
            "event_name": current_event.name if current_event is not None else "",
            "event_period": (
                current_event.period_label if current_event is not None else ""
            ),
            "bands": bands,
            "band_rows": band_rows,
            "band_count": len(bands),
            "character_count": sum(len(band["characters"]) for band in bands),
            "rank_stats": rank_stats,
            "avg_rank": rank_stats["avg"],
            "song_rows": song_rows,
            "song_totals": {
                "total": songs.total,
                "cleared": songs.cleared,
                "fc": songs.full_combo,
                "ap": songs.all_perfect,
                "cleared_pct": (
                    round(songs.cleared / songs.total * 100, 1)
                    if songs.total
                    else 0
                ),
                "fc_pct": (
                    round(songs.full_combo / songs.total * 100, 1)
                    if songs.total
                    else 0
                ),
                "ap_pct": (
                    round(songs.all_perfect / songs.total * 100, 1)
                    if songs.total
                    else 0
                ),
            },
            "song_level_bands": level_bands,
            "highest_cleared": highest_cleared,
            "has_save": summary is not None,
            "save_note": save_note,
        }

    async def _handle_song_progress(
        self,
        event: AstrMessageEvent,
        client: CloudClient | MoeNotesClient,
        user_key: str,
        binding: SaveBinding | None,
        cloud_binding_id: int | None,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        query: str,
        *,
        cooldown_checked: bool = False,
    ):
        prefix = _display_prefix(region_prefix)
        actor = actor_from_event(event)
        if actor is None or not actor.private or client is not self._get_cloud_client():
            yield event.plain_result("「查歌曲进度」仅支持在私聊中使用；且开放平台直连只支持公开查询，存档同步与进度统计需要配置 ournotes-cloud。")
            return
        if binding is None:
            async for result in self._emit_unbound_prompt(
                event,
                "还没有绑定存档。请先私聊发送「绑定」或「绑定 MoeNotes」配对并同步存档。",
                prefix=prefix,
                actor=actor,
                cloud=self._get_cloud_client(),
                allow_id_bind=False,
            ):
                yield result
            return
        if query and query != binding.profile_id:
            yield event.plain_result(
                "只能查询当前绑定存档的进度；暂不支持查询其他玩家。"
                f"如需查看公开资料，请发送「{prefix}查资料 {query}」。"
            )
            return
        if binding.region != region:
            if region_prefix:
                label = REGIONS[binding.region].label if binding.region in REGIONS else binding.region
                yield event.plain_result(
                    f"该存档属于{label}，请发送「{binding.region} 查歌曲进度」查询。"
                )
                return
            region = binding.region
            # No explicit prefix reached this branch, so use the bound server's
            # own script rather than the cn default's Simplified Chinese.
            script = resolve_region(region)[1]
            try:
                dataset = await self.manager.get_dataset(region, script)
            except Exception as exc:  # noqa: BLE001
                logger.exception("[bdon] masterdata unavailable for %s", region)
                yield event.plain_result(
                    f"{REGIONS[region].label} 数据暂不可用，请稍后重试"
                )
                return

        if not cooldown_checked:
            wait = self._profile_cooldown(user_key)
            if wait:
                yield event.plain_result(f"查询太频繁，请 {wait} 秒后再试。")
                return
        try:
            summary, access = await self._get_save_summary(
                event, actor, client,
                binding,
                dataset,
                region,
                script,
                cloud_binding_id=cloud_binding_id,
            )
        except SaveError as exc:
            yield event.plain_result(str(exc))
            return
        except CloudError as exc:
            async for result in self._emit_save_error(event, exc, prefix=prefix, actor=actor):
                yield result
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bdon] could not load song progression")
            yield event.plain_result("歌曲进度暂不可用。")
            return

        player_name = f"玩家 {binding.profile_id}"
        try:
            bundle = await self._fetch_profile_bundle(
                client, region, binding.profile_id, dataset
            )
            player_name = bundle.profile.name
        except Exception:  # noqa: BLE001 - the name is optional
            pass

        songs = await asyncio.to_thread(
            lambda: summarize_songs(
                summary.song_progress if summary is not None else {},
                self._song_charts(dataset),
            )
        )
        context = self._base_context(
            region,
            script,
            region_prefix,
            "歌曲进度",
            KIND_ACCENTS["song_progress"],
            page_width=LIST_WIDTH,
        )
        context.update(
            player_name=player_name,
            profile_id=binding.profile_id,
            summary=songs.as_dict(),
            difficulty_order=DIFFICULTY_ORDER,
            difficulty_short={entry[0]: entry[1] for entry in DIFFICULTIES},
            dt=now_label(REGIONS[region].timezone),
        )
        try:
            path = await self.renderer.render(
                "song_progress.html", context, width=LIST_WIDTH, image_type="jpeg",
                quality=LIST_JPEG_QUALITY, scale=LIST_SCALE, cache_ttl=0,
                private=True,
            )
            # Delivery boundary: recheck the exact snapshot after rendering.
            current = await self._private_access(event, client, actor, access.binding_id, region)
            if current != access:
                raise self._proof_required()
        except CloudError as exc:
            yield event.plain_result(self._save_profile_error_text(exc))
            return
        except Exception:  # noqa: BLE001
            logger.warning("[bdon] song progress render failed")
            yield event.plain_result("歌曲进度图片渲染失败，请稍后重试。")
            return
        yield event.image_result(str(path))

    # -- raw profile card / ranking / deck -------------------------------------
    async def _handle_profile_card_raw(
        self,
        event: AstrMessageEvent,
        region: str,
        region_prefix: str,
        args: str,
        *,
        account_slot: int | None = None,
    ):
        client = self._get_online_client()
        if client is None:
            yield event.plain_result(self._missing_secret_text())
            return
        prefix = _display_prefix(region_prefix)
        _caller, target_actor, is_at_other = self._resolve_at_actor(event)
        clean_args = self._strip_at_tokens(event, args) if (is_at_other or extract_at_targets(event)) else args
        if is_at_other and target_actor is None:
            yield event.plain_result("无法识别被 @ 的用户，请确认对方是有效账号后再试。")
            return
        tokens = tokenize_args(clean_args)
        if is_at_other and target_actor is not None:
            target_privacy = await asyncio.to_thread(
                self.privacy_store.get, target_actor.storage_key
            )
            if target_privacy.hide_profile:
                yield event.plain_result("对方已开启「隐藏资料」，无法通过 @ 查询。")
                return
            if len(tokens) > 1 or (
                len(tokens) == 1
                and not (tokens[0].isascii() and tokens[0].isdigit() and 1 <= _as_int(tokens[0], 0) <= 50)
            ):
                yield event.plain_result(f"用法：{prefix}名片原图 @群友 [页码]")
                return
            try:
                binding = await self._resolve_target_binding(
                    target_actor,
                    client,
                    region if region_prefix else None,
                    slot=account_slot,
                )
            except BindingSlotError as exc:
                yield event.plain_result(str(exc))
                return
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            if binding is None:
                yield event.plain_result("对方尚未绑定对应区服账号。")
                return
            page = _as_int(tokens[0], 1) if tokens else 1
            page = max(1, min(50, page))
            tokens = []
            query = ""
        else:
            binding = None
            page = 1
            query = tokens[0].lstrip("#＃") if tokens else ""
        first_token = tokens[0] if tokens else ""
        first_number = _as_int(first_token, 0) if first_token.isascii() and first_token.isdigit() else None
        last_token = tokens[-1] if len(tokens) >= 2 else ""
        last_number = _as_int(last_token, 0) if last_token.isascii() and last_token.isdigit() else None
        slot_page = (
            account_slot is not None
            and len(tokens) == 1
            and first_number is not None
            and 1 <= first_number <= 50
        )
        if account_slot is not None and tokens and not slot_page:
            yield event.plain_result(
                f"用法冲突：已指定绑定槽位 u{account_slot}，请勿同时填写资料 ID「{query}」。"
                f"可发送「{prefix}名片原图 u{account_slot} [页码]」或「{prefix}名片原图 {query} [页码]」。"
            )
            return
        # A bare 1..50 is a page shortcut for the bound account only when no
        # explicit region prefix was supplied; with a prefix it is a profile ID.
        page_or_id = (
            account_slot is None
            and not region_prefix
            and len(tokens) == 1
            and first_number is not None
            and 1 <= first_number <= 50
        )
        if len(tokens) >= 2 and last_number is not None:
            page = max(1, min(50, last_number))
        elif (not tokens or page_or_id or slot_page) and not is_at_other:
            actor = actor_from_event(event)
            preferred_default = self._user_default_regions.get(actor.storage_key, "") if actor else ""
            try:
                binding, _ = await self._resolve_user_binding(
                    event, client, region if region_prefix else None,
                    slot=account_slot, preferred_default_region=preferred_default or None,
                )
            except BindingSlotError as exc:
                yield event.plain_result(str(exc))
                return
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            if binding and (page_or_id or slot_page) and first_number is not None:
                page, query = max(1, first_number), ""

        profile_id = query or (binding.profile_id if binding else "")
        if not profile_id:
            yield event.plain_result(
                f"用法：{prefix}名片原图 [资料ID] [页码]，或先私聊发送「{prefix}绑定」配对存档。"
            )
            return
        effective = (
            self._profile_region(region, bool(region_prefix), profile_id)
            if query
            else (binding.region if binding else region)
        )
        normalised = validate_profile_id(effective, profile_id)
        if normalised is None:
            yield event.plain_result(self._profile_id_format_text(effective))
            return
        actor = actor_from_event(event)
        user_key = actor.storage_key if actor else self._gacha_user(event)
        wait = self._profile_cooldown(user_key)
        if wait:
            yield event.plain_result(f"查询太频繁，请 {wait} 秒后再试。")
            return

        raw: bytes | None = None
        try:
            raw = await client.card(effective, normalised, page)
        except (ProfileError, CloudError) as exc:
            if not exc.not_found:
                yield event.plain_result(self._profile_error_text(exc))
                return
        if raw is None and bool(self.config.get("profile_public_card_fallback", True)):
            raw = await self._download_image(public_card_url(effective, normalised, page))
        if not raw:
            yield event.plain_result("没有找到该玩家的名片图片。")
            return
        from .bdon.imaging import image_payload_is_safe

        if not await asyncio.to_thread(image_payload_is_safe, raw):
            yield event.plain_result("名片图片尺寸异常或无法识别，已拒绝保存。")
            return
        ext = "png"
        payload = raw
        if len(raw) > 400_000:
            converted = await asyncio.to_thread(self._compress_opaque_jpeg_bytes, raw, 92)
            if converted is not None:
                payload, ext = converted
        path = self.profile_card_dir / f"raw-{effective}-{normalised}-{page}.{ext}"
        if not await asyncio.to_thread(_write_bytes_atomic, path, payload):
            yield event.plain_result("名片图片保存失败，请稍后重试。")
            return
        await asyncio.to_thread(self._cleanup_profile_cards)
        yield event.image_result(str(path))

    async def _load_event_calendar(self, region: str, script: str) -> list[Any]:
        try:
            dataset = await self.manager.get_dataset(region, script)
            return dataset.items_for("event")
        except Exception as exc:  # noqa: BLE001 - calendar failure is user-visible, not its details
            raise EventSelectorError("活动日历不可用，请稍后重试或让管理员同步数据。") from exc

    @staticmethod
    def _event_selector_hint(error: EventSelectorError, prefix: str) -> str:
        return f"{error} 请尝试直接输入活动 ID，或用「{prefix}活动一览」查看。"

    async def _resolve_event_arg(
        self, region: str, script: str, token: str, prefix: str
    ) -> tuple[str, str | None]:
        """Return a positive ID or a useful error, without loading data for IDs."""
        event_id_raw, error, _ = await self._resolve_event_arg_with_meta(
            region, script, token, prefix
        )
        return event_id_raw, error

    async def _resolve_event_arg_with_meta(
        self, region: str, script: str, token: str, prefix: str
    ) -> tuple[str, str | None, Any]:
        """Return ``(event_id_str, error, event_meta)`` with at most one calendar load."""
        if parse_event_selector(token) is None:
            event_id = parse_event_id(token)
            if event_id is None:
                return "", "活动 ID 必须是正整数，也可用当期/上期/下期。", None
            cached_ds = None
            datasets = getattr(self.manager, "_datasets", None)
            if isinstance(datasets, dict):
                entry = datasets.get((region, script))
                cached_ds = entry[0] if isinstance(entry, tuple) and entry else entry
            event_meta = None
            if cached_ds is not None:
                event_meta = next(
                    (item for item in getattr(cached_ds, "events", []) if getattr(item, "id", None) == event_id),
                    None,
                )
            return str(event_id), None, event_meta
        try:
            calendar = await self._load_event_calendar(region, script)
            selected = resolve_event_selector(calendar, token, timezone_name=REGIONS[region].timezone)
        except EventSelectorError as exc:
            return "", self._event_selector_hint(exc, prefix), None
        return str(selected.id), None, selected

    async def _handle_song_ranking(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        args: str,
        cloud: CloudClient,
    ):
        prefix = _display_prefix(region_prefix)
        query = " ".join(tokenize_args(args))
        if not query:
            yield event.plain_result(f"用法：{prefix}查排位 <歌曲名 | musicID>\n例：{prefix}查排位 迷星叫")
            return
        normalized_query = unicodedata.normalize("NFKC", query).strip()
        explicit_music_id = normalized_query.lstrip("#＃")
        numeric_id: int | None = None
        if explicit_music_id.isdecimal():
            numeric_id = parse_digits(explicit_music_id, max_digits=19)
            if numeric_id is None or numeric_id <= 0 or numeric_id > 2**63 - 1:
                yield event.plain_result("musicID 必须是有效的正整数。")
                return

        song = None
        dataset = None
        if numeric_id is not None:
            # Numeric IDs are a cloud API selector themselves; local MasterData
            # is only best-effort for a friendly title, never a prerequisite.
            if self.manager.has_required_data(region):
                try:
                    dataset = await self.manager.get_dataset(region, script)
                    song = next(
                        (item for item in dataset.songs if item.id == numeric_id or item.display_id == numeric_id),
                        None,
                    )
                    if song is not None:
                        numeric_id = int(song.id)
                except Exception as exc:  # noqa: BLE001 - cloud ranking still works
                    logger.debug("[bdon] song title lookup unavailable: %s", type(exc).__name__)
        else:
            try:
                dataset = await self.manager.get_dataset(region, script)
            except Exception as exc:  # noqa: BLE001 - names require local MasterData
                logger.warning("[bdon] song ranking selector unavailable: %s", type(exc).__name__)
                yield event.plain_result(
                    f"{REGIONS[region].label}歌曲数据暂不可用，无法按名称选择歌曲；请稍后重试或让管理员同步数据。"
                )
                return
            resolved = await asyncio.to_thread(
                lambda: resolve(
                    unique_by_id(dataset.songs), query, kind="song", public=True
                )
            )
            if resolved.mode != "detail" or resolved.item is None:
                if not resolved.total:
                    yield event.plain_result(
                        f"没有找到匹配「{resolved.query}」的歌曲。可输入歌曲名或 musicID 查询。"
                    )
                    return
                matches = resolved.items[:10]
                lines = [f"{item.title}（musicID {item.id}）" for item in matches]
                more = f"\n共匹配 {resolved.total} 首，请用名称或 musicID 缩小范围。" if resolved.total > len(matches) else "\n请用名称或 musicID 指定歌曲。"
                yield event.plain_result("歌曲名称匹配多首：\n" + "\n".join(lines) + more)
                return
            song = resolved.item
            numeric_id = int(song.id)

        assert numeric_id is not None
        song_title = str(getattr(song, "title", "") or f"歌曲 musicID {numeric_id}")
        try:
            data = await cloud.music_ranking(region, numeric_id)
            try:
                context = self._song_ranking_context(
                    region, script, region_prefix, song_title, numeric_id, data, song=song
                )
                path = await self.renderer.render(
                    "song_ranking.html",
                    context,
                    width=LIST_WIDTH,
                    image_type="jpeg",
                    quality=LIST_JPEG_QUALITY,
                    scale=LIST_SCALE,
                )
            except CloudError:
                raise
            except Exception as exc:  # noqa: BLE001 - text fallback below
                logger.warning("[bdon] song ranking render failed: %s", type(exc).__name__)
            else:
                if isinstance(path, (str, Path)) and str(path).strip():
                    yield event.image_result(str(path))
                    return
            yield event.plain_result(
                _format_song_score_ranking(
                    region,
                    f"歌曲排位：{song_title}（musicID {numeric_id}）",
                    data,
                )
            )
        except CloudError as exc:
            yield event.plain_result(self._cloud_error_text(exc))
        except Exception:  # noqa: BLE001 - public ranking has no local fallback
            logger.exception("[bdon] song ranking query failed")
            yield event.plain_result("歌曲排位查询失败，请稍后重试。")

    async def _handle_arena_ranking(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        args: str,
        cloud: CloudClient,
    ):
        prefix = _display_prefix(region_prefix)
        try:
            request = _parse_arena_ranking_args(tokenize_args(args))
        except (ValueError, OverflowError) as exc:
            yield event.plain_result(f"排行参数有误：{exc}\n用法：{prefix}查激奏舞台排行 [seasonID] [rankingStart-rankingEnd] [bandId=N]")
            return

        season_id = request.season_id
        dataset = None
        if season_id is None:
            try:
                table_path = self.manager.table_path(region, "MasterArenaSeason")
                if not table_path.is_file():
                    await self.manager.sync_region(region, force=False)
                seasons = await asyncio.to_thread(
                    self.manager.read_table, region, "MasterArenaSeason"
                )
                season_id = current_arena_season(
                    seasons, timezone_name=REGIONS[region].timezone
                )
            except Exception as exc:  # noqa: BLE001 - explicit season ID remains a fallback
                logger.warning("[bdon] ArenaSeason unavailable: %s", type(exc).__name__)
                season_id = None
            if season_id is None:
                yield event.plain_result(
                    f"{REGIONS[region].label}没有可用的当前激奏赛季；请检查 MasterArenaSeason 数据，"
                    f"或直接指定 seasonID：{prefix}查激奏舞台排行 <seasonID>。"
                )
                return

        band_id = None
        if request.band_query is not None:
            try:
                band_query = unicodedata.normalize("NFKC", request.band_query).strip()
                if not band_query.isdecimal():
                    dataset = await self.manager.get_dataset(region, script)
                band_id = _resolve_arena_band_id(band_query, dataset)
            except ValueError as exc:
                yield event.plain_result(f"乐队筛选参数有误：{exc}")
                return
            except Exception as exc:  # noqa: BLE001 - numeric bandId needs no MasterData
                logger.warning("[bdon] Arena band selector unavailable: %s", type(exc).__name__)
                yield event.plain_result("乐队数据暂不可用，请改用 bandId=<乐队ID> 指定。")
                return

        try:
            band_name = ""
            band_color = ""
            season_window = None
            if hasattr(self.manager, "has_required_data") and self.manager.has_required_data(region):
                try:
                    if dataset is None:
                        dataset = await self.manager.get_dataset(region, script)
                    if band_id is not None and band_id > 0:
                        band_obj = getattr(dataset, "bands", {}).get(band_id)
                        if band_obj is not None:
                            band_name = str(getattr(band_obj, "name", "") or "").strip()
                            band_color = str(getattr(band_obj, "color", "") or "").strip()
                except Exception:  # noqa: BLE001 - optional visual enrichment
                    pass
                try:
                    if hasattr(self.manager, "read_table"):
                        seasons = await asyncio.to_thread(
                            self.manager.read_table, region, "MasterArenaSeason"
                        )
                        for item in seasons:
                            if isinstance(item, dict) and parse_event_id(str(item.get("_id") or "")) == season_id:
                                season_window = event_unix_seconds(
                                    {"startAt": item.get("_startAt"), "endAt": item.get("_endAt")},
                                    timezone_name=REGIONS[region].timezone,
                                )
                                break
                except Exception:  # noqa: BLE001 - optional season window
                    season_window = None
            data = await cloud.arena_ranking(
                region,
                season_id,
                request.ranking_start,
                request.ranking_end,
                band_id=band_id,
            )
            auto_band_note = ""
            if request.band_query is None and dataset is not None:
                bands_map = getattr(dataset, "bands", {}) or {}
                initial_rows = _parse_arena_ranking_rows(data)
                initial_max_rank = _ranking_int(data.get("maxRank"))
                if (not initial_rows or (initial_max_rank is not None and initial_max_rank < 50)) and bands_map:
                    fallback_band_id = 1 if 1 in bands_map else min(bands_map)
                    try:
                        fallback_data = await cloud.arena_ranking(
                            region,
                            season_id,
                            request.ranking_start,
                            request.ranking_end,
                            band_id=fallback_band_id,
                        )
                    except CloudError:
                        fallback_data = None
                    if isinstance(fallback_data, dict):
                        fallback_rows = _parse_arena_ranking_rows(fallback_data)
                        fallback_max = _ranking_int(fallback_data.get("maxRank")) or 0
                        if len(fallback_rows) > len(initial_rows) or fallback_max > (initial_max_rank or 0):
                            data = fallback_data
                            band_id = fallback_band_id
                            band_obj = bands_map.get(fallback_band_id)
                            if band_obj is not None:
                                band_name = str(getattr(band_obj, "name", "") or "").strip()
                                band_color = str(getattr(band_obj, "color", "") or "").strip()
                            shown_band = band_name or f"bandId={band_id}"
                            auto_band_note = (
                                f"未指定乐队且全局池仅 {initial_max_rank or 0} 人，已自动切换至 {shown_band} 分榜；"
                                f"可用「{prefix}激奏榜 乐队名」筛选其他乐队。"
                            )
            try:
                context = self._arena_ranking_context(
                    region,
                    script,
                    region_prefix,
                    season_id,
                    request.ranking_start,
                    request.ranking_end,
                    band_id,
                    data,
                    band_name=band_name,
                    band_color=band_color,
                    season_window=season_window,
                    auto_band_note=auto_band_note,
                )
                path = await self.renderer.render(
                    "arena_ranking.html",
                    context,
                    width=LIST_WIDTH,
                    image_type="jpeg",
                    quality=LIST_JPEG_QUALITY,
                    scale=LIST_SCALE,
                )
            except CloudError:
                raise
            except Exception as exc:  # noqa: BLE001 - text fallback below
                logger.warning("[bdon] Arena ranking render failed: %s", type(exc).__name__)
            else:
                if isinstance(path, (str, Path)) and str(path).strip():
                    yield event.image_result(str(path))
                    return
            title = (
                f"激奏舞台排行 · 赛季 {season_id} · "
                f"第 {request.ranking_start}–{request.ranking_end} 名"
            )
            if band_id is not None:
                title += f" · bandId={band_id}"
            yield event.plain_result(
                _format_arena_ranking(region, title, data)
            )
        except CloudError as exc:
            yield event.plain_result(self._cloud_error_text(exc))
        except Exception:  # noqa: BLE001 - public ranking has no local fallback
            logger.exception("[bdon] Arena ranking query failed")
            yield event.plain_result("激奏舞台排行查询失败，请稍后重试。")

    async def _handle_challenge_ranking(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        args: str,
        cloud: CloudClient,
        *,
        raw_command: str = "",
    ):
        prefix = _display_prefix(region_prefix)
        tokens = tokenize_args(args)
        want_total = raw_command.strip() in {"挑战总榜", "挑戰總榜"}
        want_split = False
        explicit_limit: int | None = None
        filtered: list[str] = []
        for tok in tokens:
            norm = unicodedata.normalize("NFKC", tok).strip().lower()
            if norm in {"总榜", "總榜", "total", "总分", "總分"}:
                want_total = True
                continue
            if norm in {"分图", "分圖", "分开", "分開", "split", "4图", "四图"}:
                want_split = True
                continue
            if norm in {"all", "full", "全部"}:
                explicit_limit = MAX_RANKS
                continue
            if norm.startswith("top") and norm[3:].isdecimal():
                val = parse_digits(norm[3:], max_digits=6)
                if val is not None and 1 <= val <= MAX_RANKS:
                    explicit_limit = val
                    continue
            filtered.append(tok)

        try:
            calendar_events = await self._load_event_calendar(region, script)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bdon] challenge ranking calendar unavailable: %s", type(exc).__name__)
            yield event.plain_result(
                f"{REGIONS[region].label}活动与挑战曲数据暂不可用，请稍后重试或让管理员同步数据。"
            )
            return

        explicit_event = False
        event_token: str | None = None
        song_tokens: list[str] = []
        if filtered:
            first = filtered[0]
            first_norm = unicodedata.normalize("NFKC", first).strip()
            bare_event_id = (
                not first_norm.startswith("#")
                and parse_event_id(first_norm) is not None
            )
            if parse_event_selector(first) is not None or bare_event_id:
                event_token = first
                explicit_event = True
                song_tokens = filtered[1:]
            else:
                song_tokens = filtered

        # Allow a trailing bare limit like "挑战榜 7 #1 50" or "挑战总榜 7 50".
        if (
            explicit_limit is None
            and song_tokens
            and (want_total or len(song_tokens) >= 2)
        ):
            last_norm = unicodedata.normalize("NFKC", song_tokens[-1]).strip()
            last_limit = parse_digits(last_norm, max_digits=6) if last_norm.isdecimal() else None
            if last_limit is not None and 1 <= last_limit <= MAX_RANKS:
                val = last_limit
                if want_total or val >= 10:
                    explicit_limit = val
                    song_tokens = song_tokens[:-1]

        auto_event_note = ""
        selected_event = None
        if event_token is not None:
            if parse_event_selector(event_token) is not None:
                try:
                    selected_event = resolve_event_selector(
                        calendar_events, event_token, timezone_name=REGIONS[region].timezone
                    )
                except EventSelectorError as exc:
                    yield event.plain_result(self._event_selector_hint(exc, prefix))
                    return
            else:
                explicit_ev_id = parse_event_id(event_token)
                selected_event = next(
                    (ev for ev in calendar_events if getattr(ev, "id", None) == explicit_ev_id),
                    None,
                )
                if selected_event is None:
                    yield event.plain_result(
                        f"{REGIONS[region].label}没有找到活动 #{explicit_ev_id}；"
                        f"可用「{prefix}活动一览」查看活动 ID。"
                    )
                    return
        else:
            try:
                current_ev = resolve_event_selector(
                    calendar_events, "当期", timezone_name=REGIONS[region].timezone
                )
            except EventSelectorError:
                current_ev = None
            if current_ev is not None and getattr(current_ev, "challenge_songs", None):
                selected_event = current_ev
            else:
                challenge_events = [
                    ev for ev in calendar_events if getattr(ev, "challenge_songs", None)
                ]
                if challenge_events:
                    challenge_events.sort(
                        key=lambda ev: (
                            getattr(ev, "start_dt", None) is not None,
                            getattr(ev, "start_dt", None) or datetime.min.replace(tzinfo=timezone.utc),
                            int(getattr(ev, "id", 0) or 0),
                        )
                    )
                    selected_event = challenge_events[-1]
                    if current_ev is not None:
                        auto_event_note = (
                            f"当期活动 #{current_ev.id}《{current_ev.name}》未设挑战曲，"
                            f"已自动展示最近一期挑战活动 #{selected_event.id}《{selected_event.name}》。"
                        )

        if selected_event is None:
            yield event.plain_result(f"{REGIONS[region].label}暂无带挑战曲的活动记录。")
            return

        challenge_songs = list(getattr(selected_event, "challenge_songs", []) or [])
        if not challenge_songs and not (want_total and getattr(selected_event, "ranking_total_music", False)):
            hint = (
                f"可改查常规歌曲榜：{prefix}查排位 <歌名>"
                if not explicit_event
                else (
                    f"可不填活动号直接发送「{prefix}挑战榜」查看最近一期挑战活动，"
                    f"或使用「{prefix}查排位 <歌名>」查看常规歌曲榜。"
                )
            )
            yield event.plain_result(
                f"活动 #{selected_event.id}《{selected_event.name}》不是挑战活动，未开启挑战歌曲榜。\n{hint}"
            )
            return

        song_query = " ".join(song_tokens).strip()
        is_overview = (not want_total) and (not song_query)

        if is_overview:
            song_enabled = bool(getattr(selected_event, "ranking_music", True))
            total_enabled = bool(getattr(selected_event, "ranking_total_music", True))
            if not song_enabled and not total_enabled:
                yield event.plain_result(f"活动 #{selected_event.id}《{selected_event.name}》未开放挑战榜。")
                return

            async def _fetch_song_board(ch: Any) -> tuple[Any, dict[str, Any] | None, Exception | None]:
                if not song_enabled or not callable(getattr(cloud, "challenge_ranking", None)):
                    return ch, None, RuntimeError("unavailable")
                try:
                    payload = await cloud.challenge_ranking(region, int(ch.id))
                    return ch, payload, None
                except Exception as exc:  # noqa: BLE001
                    return ch, None, exc

            async def _fetch_total_board() -> tuple[dict[str, Any] | None, Exception | None]:
                if not total_enabled or not callable(getattr(cloud, "challenge_total_ranking", None)):
                    return None, RuntimeError("disabled")
                try:
                    payload = await cloud.challenge_total_ranking(region, int(selected_event.id))
                    return payload, None
                except Exception as exc:  # noqa: BLE001
                    return None, exc

            song_results, total_result = await asyncio.gather(
                asyncio.gather(*(_fetch_song_board(ch) for ch in challenge_songs)),
                _fetch_total_board(),
            )
            total_payload, total_err = total_result
            any_song_ok = any(err is None and payload is not None for _, payload, err in song_results)
            if not any_song_ok and total_err is not None:
                if isinstance(total_err, CloudError):
                    yield event.plain_result(self._cloud_error_text(total_err))
                    return
                first_err = next((err for _, _, err in song_results if isinstance(err, CloudError)), None)
                if first_err is not None:
                    yield event.plain_result(self._cloud_error_text(first_err))
                    return
                yield event.plain_result("挑战榜查询失败，请稍后重试。")
                return

            if want_split:
                board_limit = explicit_limit or 20
                rendered_any = False
                for ch, payload, err in song_results:
                    if err is not None or payload is None:
                        continue
                    try:
                        ctx = self._challenge_ranking_context(
                            region, script, region_prefix, selected_event, ch, payload,
                            is_total=False, auto_event_note=auto_event_note if not rendered_any else "",
                            display_limit=board_limit,
                        )
                        path = await self.renderer.render(
                            "challenge_ranking.html", ctx,
                            width=LIST_WIDTH, image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                        )
                    except Exception:  # noqa: BLE001
                        path = ""
                    if isinstance(path, (str, Path)) and str(path).strip():
                        await event.send(event.image_result(str(path)))
                        rendered_any = True
                if total_err is None and total_payload is not None:
                    try:
                        ctx = self._challenge_ranking_context(
                            region, script, region_prefix, selected_event, None, total_payload,
                            is_total=True, auto_event_note="", display_limit=board_limit,
                        )
                        path = await self.renderer.render(
                            "challenge_ranking.html", ctx,
                            width=LIST_WIDTH, image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                        )
                    except Exception:  # noqa: BLE001
                        path = ""
                    if isinstance(path, (str, Path)) and str(path).strip():
                        await event.send(event.image_result(str(path)))
                        rendered_any = True
                if rendered_any:
                    return

            overview_limit = explicit_limit or 10
            try:
                context = self._challenge_overview_context(
                    region,
                    script,
                    region_prefix,
                    selected_event,
                    song_results,
                    total_result,
                    auto_event_note=auto_event_note,
                    display_limit=overview_limit,
                )
                path = await self.renderer.render(
                    "challenge_ranking.html",
                    context,
                    width=LIST_WIDTH,
                    image_type="jpeg",
                    quality=LIST_JPEG_QUALITY,
                    scale=LIST_SCALE,
                )
            except Exception as exc:  # noqa: BLE001 - text fallback below
                logger.warning("[bdon] challenge overview render failed: %s", type(exc).__name__)
            else:
                if isinstance(path, (str, Path)) and str(path).strip():
                    yield event.image_result(str(path))
                    return
            # Compact plain-text fallback for overview
            parts: list[str] = [f"活动 #{selected_event.id}《{selected_event.name}》挑战榜总览（每榜前 {overview_limit}）"]
            for idx, (ch, payload, err) in enumerate(song_results):
                ch_song = getattr(ch, "song", None)
                ch_title = str(getattr(ch_song, "title", "") or f"challengeId {getattr(ch, 'id', '')}")
                if payload is not None and err is None:
                    rows = _parse_song_ranking_rows(payload)[:overview_limit]
                    top_text = " / ".join(f"#{r['rank']} {r['score_label']}" for r in rows[:5]) or "暂无"
                    parts.append(f"#{idx + 1} {ch_title}：{top_text}")
            if total_payload is not None and total_err is None:
                t_rows = _parse_song_ranking_rows(total_payload)[:overview_limit]
                top_text = " / ".join(f"#{r['rank']} {r['score_label']}" for r in t_rows[:5]) or "暂无"
                parts.append(f"总榜：{top_text}")
            yield event.plain_result("\n".join(parts))
            return

        selected_ch = None
        if not want_total:
            if not challenge_songs:
                yield event.plain_result(f"活动 #{selected_event.id} 没有可用的挑战歌曲。")
                return
            norm_q = unicodedata.normalize("NFKC", song_query).strip()
            stripped_q = norm_q.lstrip("#＃")
            if stripped_q.isdecimal():
                num = parse_digits(stripped_q, max_digits=19)
            else:
                num = None
            if num is not None:
                if 1 <= num <= len(challenge_songs) and (norm_q.startswith(("#", "＃")) or num <= 10):
                    selected_ch = challenge_songs[num - 1]
                else:
                    selected_ch = next(
                        (
                            ch
                            for ch in challenge_songs
                            if int(getattr(ch, "id", 0) or 0) == num
                            or (getattr(ch, "song", None) is not None and int(ch.song.id) == num)
                        ),
                        None,
                    )
            if selected_ch is None:
                lowered_q = norm_q.lower()
                matches = [
                    ch
                    for ch in challenge_songs
                    if getattr(ch, "song", None) is not None
                    and (
                        lowered_q in str(getattr(ch.song, "title", "") or "").lower()
                        or any(lowered_q in str(alias).lower() for alias in (getattr(ch.song, "search_names", ()) or ()))
                    )
                ]
                if len(matches) == 1:
                    selected_ch = matches[0]
                elif len(matches) > 1:
                    lines = [
                        f"#{idx + 1} {ch.song.title}（musicID {ch.song.id}）"
                        for idx, ch in enumerate(challenge_songs)
                        if ch in matches and ch.song is not None
                    ]
                    yield event.plain_result("挑战曲匹配多首：\n" + "\n".join(lines))
                    return
            if selected_ch is None:
                lines = [
                    f"#{idx + 1} {ch.song.title if ch.song is not None else f'challengeId {ch.id}'}"
                    for idx, ch in enumerate(challenge_songs)
                ]
                yield event.plain_result(
                    f"活动 #{selected_event.id} 没有匹配「{song_query}」的挑战曲。\n可选挑战曲：\n"
                    + "\n".join(lines)
                )
                return

        detail_limit = explicit_limit or 20
        try:
            if want_total:
                if not getattr(selected_event, "ranking_total_music", True):
                    yield event.plain_result(f"活动 #{selected_event.id}《{selected_event.name}》未开放挑战总榜。")
                    return
                if not callable(getattr(cloud, "challenge_total_ranking", None)):
                    yield event.plain_result("当前 cloud 客户端暂不支持挑战总榜。")
                    return
                data = await cloud.challenge_total_ranking(region, int(selected_event.id))
            else:
                assert selected_ch is not None
                if not getattr(selected_event, "ranking_music", True):
                    yield event.plain_result(f"活动 #{selected_event.id}《{selected_event.name}》未开放挑战歌曲榜。")
                    return
                if not callable(getattr(cloud, "challenge_ranking", None)):
                    yield event.plain_result("当前 cloud 客户端暂不支持挑战歌曲榜。")
                    return
                data = await cloud.challenge_ranking(region, int(selected_ch.id))

            try:
                context = self._challenge_ranking_context(
                    region,
                    script,
                    region_prefix,
                    selected_event,
                    selected_ch,
                    data,
                    is_total=want_total,
                    auto_event_note=auto_event_note,
                    display_limit=detail_limit,
                )
                path = await self.renderer.render(
                    "challenge_ranking.html",
                    context,
                    width=LIST_WIDTH,
                    image_type="jpeg",
                    quality=LIST_JPEG_QUALITY,
                    scale=LIST_SCALE,
                )
            except CloudError:
                raise
            except Exception as exc:  # noqa: BLE001 - text fallback below
                logger.warning("[bdon] challenge ranking render failed: %s", type(exc).__name__)
            else:
                if isinstance(path, (str, Path)) and str(path).strip():
                    yield event.image_result(str(path))
                    return
            if want_total:
                title = f"挑战总榜 · 活动 #{selected_event.id}《{selected_event.name}》"
            else:
                song_title = (
                    selected_ch.song.title
                    if selected_ch is not None and selected_ch.song is not None
                    else f"challengeId {getattr(selected_ch, 'id', '')}"
                )
                title = f"挑战曲榜 · 活动 #{selected_event.id} · {song_title}"
            yield event.plain_result(_format_song_score_ranking(region, title, data))
        except CloudError as exc:
            if want_total and exc.status == 400 and region == "jp":
                yield event.plain_result(
                    "日服暂不支持挑战总榜，请改为查看挑战单曲榜，或切换繁中/国际/韩服。"
                )
                return
            yield event.plain_result(self._cloud_error_text(exc))
        except Exception:  # noqa: BLE001
            logger.exception("[bdon] challenge ranking query failed")
            yield event.plain_result("挑战榜查询失败，请稍后重试。")

    async def _handle_personal_ranking(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        args: str,
        cloud: CloudClient,
        *,
        account_slot: int | None = None,
    ):
        prefix = _display_prefix(region_prefix)
        actor, target_actor, is_at_other = self._resolve_at_actor(event)
        clean_args = self._strip_at_tokens(event, args) if (is_at_other or extract_at_targets(event)) else args
        if is_at_other and target_actor is None:
            yield event.plain_result("无法识别被 @ 的用户，请确认对方是有效账号后再试。")
            return
        tokens = tokenize_args(clean_args)
        if tokens:
            normalized_region = unicodedata.normalize("NFKC", tokens[0]).strip().lower()
            if normalized_region in REGION_ALIASES:
                tokens = tokens[1:]
                arg_region, arg_script = resolve_region(normalized_region)
                if region_prefix:
                    prefix_region, _ = resolve_region(region_prefix)
                    if arg_region != prefix_region:
                        yield event.plain_result("指令前缀与参数区服不一致，请使用同一区服。")
                        return
                else:
                    region, script = arg_region, arg_script
        try:
            request = _parse_personal_ranking_args(tokens, region)
        except ValueError as exc:
            yield event.plain_result(
                f"排行参数有误：{exc}\n"
                f"用法：{prefix}查排行 [区服] 激奏 [我|uN|@群友|资料ID] [乐队名|bandId=N] [S赛季]"
            )
            return

        if account_slot is not None:
            if request.target_kind != "self":
                yield event.plain_result("排行参数有误：查询目标只能指定一次。")
                return
            request = PersonalRankingArgs("slot", account_slot, None, request.season_id, request.band_query)

        dataset = None
        try:
            if not hasattr(self.manager, "has_required_data") or self.manager.has_required_data(region):
                dataset = await self.manager.get_dataset(region, script)
        except Exception as exc:  # noqa: BLE001 - numeric bandId and profile still work
            logger.warning("[bdon] personal ranking dataset unavailable: %s", type(exc).__name__)
            dataset = None

        if is_at_other and target_actor is not None:
            if request.target_kind == "profile":
                yield event.plain_result("排行参数有误：已 @ 群友，请不要同时指定资料 ID。")
                return
            target_privacy = await asyncio.to_thread(
                self.privacy_store.get, target_actor.storage_key
            )
            if target_privacy.hide_ranking:
                yield event.plain_result("对方已开启「隐藏排行（SK）」，无法通过 @ 查询。")
                return
            try:
                target_binding = await self._resolve_target_binding(
                    target_actor,
                    cloud,
                    region,
                    slot=request.slot,
                )
            except BindingSlotError as exc:
                yield event.plain_result(str(exc))
                return
            if target_binding is None:
                yield event.plain_result("对方尚未绑定对应区服账号。")
                return
            profile_id = target_binding.profile_id
        elif request.target_kind in {"self", "slot"}:
            try:
                preferred_default = self._user_default_regions.get(actor.storage_key, "") if actor else ""
                row = await self._resolve_cloud_binding_slot(
                    event, cloud, region, slot=request.slot,
                    preferred_default_region=preferred_default or None,
                )
            except BindingSlotError as exc:
                yield event.plain_result(str(exc))
                return
            if row is None:
                yield event.plain_result(
                    f"尚未绑定{REGIONS[region].label}账号。请先私聊发送「{prefix}绑定」配对存档，"
                    f"或直接查询资料 ID：{prefix}查排行 {region} 激奏 资料ID。"
                )
                return
            profile_id = validate_profile_id(region, str(row.get("profileId") or ""))
            if not profile_id:
                yield event.plain_result(
                    f"绑定资料 ID 格式无效：{self._profile_id_format_text(region, action='查排行')}"
                )
                return
        else:
            profile_id = validate_profile_id(region, str(request.profile_id or ""))
            if not profile_id:
                yield event.plain_result(
                    f"排行参数有误：{self._profile_id_format_text(region, action='查排行')}"
                )
                return

        seasons: list[dict[str, Any]] = []
        try:
            manager = self.manager
            if hasattr(manager, "table_path") and hasattr(manager, "read_table"):
                table_path = manager.table_path(region, "MasterArenaSeason")
                if request.season_id is None and not table_path.is_file() and hasattr(manager, "sync_region"):
                    await manager.sync_region(region, force=False)
                seasons = await asyncio.to_thread(manager.read_table, region, "MasterArenaSeason")
        except Exception as exc:  # noqa: BLE001 - explicit season ID remains a fallback
            logger.warning("[bdon] ArenaSeason unavailable: %s", type(exc).__name__)
            seasons = []
        season_id = request.season_id
        if season_id is None:
            season_id = current_arena_season(
                seasons, timezone_name=REGIONS[region].timezone
            )
            if season_id is None:
                yield event.plain_result(
                    f"{REGIONS[region].label}没有可用的当前激奏赛季；请检查 MasterArenaSeason 数据，"
                    f"或直接指定 S2：{prefix}查排行 {region} 激奏 我 S2。"
                )
                return
        season_window = None
        for item in seasons:
            if not isinstance(item, dict):
                continue
            if parse_event_id(str(item.get("_id") or "")) != season_id:
                continue
            season_window = event_unix_seconds(
                {"startAt": item.get("_startAt"), "endAt": item.get("_endAt")},
                timezone_name=REGIONS[region].timezone,
            )
            break

        band_id = 0
        if request.band_query is not None:
            try:
                band_id = _resolve_arena_band_id(request.band_query, dataset)
            except ValueError as exc:
                yield event.plain_result(f"乐队参数有误：{exc}")
                return
            if band_id <= 0:
                yield event.plain_result("乐队参数有误：bandId 必须是正整数。")
                return
        else:
            if dataset is not None:
                profile_fn = getattr(cloud, "profile", None)
                if callable(profile_fn):
                    try:
                        profile = await profile_fn(region, profile_id)
                        favorite_id = _ranking_int(getattr(profile, "favorite_card_id", 0)) or 0
                        if favorite_id:
                            card = next(
                                (item for item in dataset.cards if item.id == favorite_id), None
                            )
                            if card is not None and int(getattr(card, "band_id", 0) or 0) > 0:
                                band_id = int(card.band_id)
                    except Exception as exc:  # noqa: BLE001 - default band fallback
                        logger.debug("[bdon] favorite band unavailable: %s", type(exc).__name__)
            if band_id <= 0:
                bands = getattr(dataset, "bands", {}) if dataset is not None else {}
                band_id = 1 if not bands or 1 in bands else min(bands)
        band = getattr(dataset, "bands", {}).get(band_id) if dataset is not None else None
        band_name = str(getattr(band, "name", "") or "").strip() or f"bandId={band_id}"
        band_color = str(getattr(band, "color", "") or "").strip() or KIND_ACCENTS["personal_ranking"]

        try:
            data = await cloud.arena_player(region, season_id, band_id, profile_id, window=5)
            parsed = _parse_personal_ranking_response(
                data, region, season_id, band_id, profile_id
            )
            cards_by_id: dict[int, Any] = {}
            if dataset is not None:
                cards_by_id = {
                    int(item.id): item
                    for item in getattr(dataset, "cards", [])
                    if isinstance(getattr(item, "id", None), int)
                }
            player_rank_rows: list[tuple[int, int]] = []
            if hasattr(self.manager, "read_table"):
                try:
                    player_rank_rows = parse_rank_rows(
                        await asyncio.to_thread(
                            self.manager.read_table, region, "MasterPlayerRank"
                        )
                    )
                except Exception as exc:  # noqa: BLE001 - player rank is optional
                    logger.debug("[bdon] MasterPlayerRank unavailable: %s", type(exc).__name__)
            for row in parsed["rows"]:
                card = cards_by_id.get(row["favorite_card_id"])
                if card is not None:
                    row["avatar"] = str(getattr(card, "thumb_url", "") or getattr(card, "face_url", "") or "")
                    row["avatar_fallback"] = str(getattr(card, "thumb_fallback", "") or "")
                    row["favorite_title"] = str(getattr(card, "title", "") or "")
                    row["band_name"] = str(getattr(card, "band_name", "") or band_name)
                    row["band_color"] = str(getattr(card, "band_color", "") or band_color)
                else:
                    row["avatar"] = ""
                    row["avatar_fallback"] = ""
                    row["favorite_title"] = ""
                    row["band_name"] = band_name
                    row["band_color"] = band_color
                if row["rank_exp"] > 0 and player_rank_rows:
                    row["player_rank"] = rank_for_exp(player_rank_rows, row["rank_exp"])
                deck_cards: list[dict[str, str]] = []
                for cid in row.get("deck_card_ids", []):
                    dcard = cards_by_id.get(cid)
                    if dcard is not None:
                        dthumb = str(getattr(dcard, "thumb_url", "") or getattr(dcard, "face_url", "") or "")
                        dfallback = str(getattr(dcard, "thumb_fallback", "") or "")
                        if dthumb:
                            deck_cards.append({
                                "thumb": dthumb,
                                "fallback": dfallback,
                                "title": str(getattr(dcard, "title", "") or ""),
                            })
                row["deck_cards"] = deck_cards
                row["initial"] = (row["name"] or "?")[:1]
            try:
                context = self._personal_ranking_context(
                    region,
                    script,
                    region_prefix,
                    season_id,
                    band_id,
                    band_name,
                    band_color,
                    parsed,
                    season_window,
                )
                path = await self.renderer.render(
                    "arena_player.html",
                    context,
                    width=LIST_WIDTH,
                    image_type="jpeg",
                    quality=LIST_JPEG_QUALITY,
                    scale=LIST_SCALE,
                )
            except CloudError:
                raise
            except Exception as exc:  # noqa: BLE001 - text fallback below
                logger.warning("[bdon] personal ranking render failed: %s", type(exc).__name__)
            else:
                if isinstance(path, (str, Path)) and str(path).strip():
                    yield event.image_result(str(path))
                    return
            yield event.plain_result(
                _format_personal_ranking(region, band_name, season_id, parsed)
            )
        except CloudError as exc:
            if exc.code == "arena_player_not_found":
                yield event.plain_result(
                    f"该玩家在赛季 {season_id} · {band_name} 的激奏舞台榜单未上榜。"
                    f"{self._format_request_ref(exc)}"
                )
            elif exc.code == "arena_lookup_disabled":
                yield event.plain_result(
                    "个人激奏排行查询暂未启用，请管理员检查 ournotes-cloud 的 ARENA_LOOKUP_BASE 配置。"
                )
            else:
                yield event.plain_result(self._cloud_error_text(exc))
        except Exception:  # noqa: BLE001 - public ranking has no local fallback
            logger.exception("[bdon] personal ranking query failed")
            yield event.plain_result("个人激奏排行查询失败，请稍后重试。")

    async def _handle_cloud_query(
        self,
        event: AstrMessageEvent,
        region: str,
        region_prefix: str,
        kind: str,
        args: str,
        script: str = "cn",
        raw_command: str = "",
        account_slot: int | None = None,
    ):
        prefix = _display_prefix(region_prefix)
        tokens = tokenize_args(args)
        cloud = self._get_cloud_client()

        if kind == "event_deck":
            client = self._get_online_client()
            if client is None:
                yield event.plain_result(self._missing_secret_text())
                return
            if len(tokens) < 2:
                yield event.plain_result(f"用法：{prefix}查卡组 <活动ID|当期/上期/下期> <玩家ID>")
                return
            event_id_raw, error = await self._resolve_event_arg(region, script, tokens[0], prefix)
            if error:
                yield event.plain_result(error)
                return
            player_id = tokens[1]
            if (
                not re.fullmatch(r"[A-Za-z0-9._~-]{1,128}", player_id)
                or ".." in player_id
            ):
                yield event.plain_result(
                    "玩家 ID 格式无效；玩家 ID 是玩家资料里的 id，不是资料 ID。"
                )
                return
            try:
                deck = await client.event_deck(
                    region, int(event_id_raw), player_id
                )
                if deck is None:
                    yield event.plain_result(
                        f"活动 {event_id_raw}（{REGIONS[region].label}）没有找到卡组。"
                    )
                    return
                payload = {
                    "deck": {
                        "name": deck.name,
                        "totalPower": deck.total_power,
                        "cards": [
                            {
                                "memberCard": {"cardId": slot.member_card_id},
                                "supportCard": {"cardId": slot.support_card_id},
                            }
                            for slot in deck.slots
                        ],
                    }
                }
                yield event.plain_result(
                    self._format_event_deck(region, event_id_raw, payload)
                )
            except CloudError as exc:
                if self._transient_deck_error(exc) or exc.status == 0 or exc.code in {"timeout", "network"}:
                    fallback = await self._event_deck_save_fallback(
                        event, region, player_id, event_id_raw
                    )
                    if fallback:
                        yield event.plain_result(fallback)
                        return
                yield event.plain_result(self._cloud_error_text(exc))
            except ProfileError as exc:
                yield event.plain_result(self._profile_error_text(exc))
            return

        if cloud is None:
            yield event.plain_result(self._missing_cloud_text())
            return

        try:
            if kind == "song_ranking":
                async for result in self._handle_song_ranking(
                    event, region, script, region_prefix, args, cloud
                ):
                    yield result
                return
            if kind == "challenge_ranking":
                async for result in self._handle_challenge_ranking(
                    event,
                    region,
                    script,
                    region_prefix,
                    args,
                    cloud,
                    raw_command=raw_command,
                ):
                    yield result
                return
            if kind == "arena_ranking":
                async for result in self._handle_arena_ranking(
                    event, region, script, region_prefix, args, cloud
                ):
                    yield result
                return
            if kind == "personal_ranking":
                async for result in self._handle_personal_ranking(
                    event,
                    region,
                    script,
                    region_prefix,
                    args,
                    cloud,
                    account_slot=account_slot,
                ):
                    yield result
                return
            if kind in {"ranking", "ranking_speed", "ranking_daily"}:
                default_step = "1d" if kind == "ranking_daily" else "1h"
                step = default_step
                explicit_tokens: list[str] = []
                for tok in tokens:
                    lowered = unicodedata.normalize("NFKC", tok).strip().lower()
                    if lowered in {"5m", "1h", "1d"}:
                        step = lowered
                        continue
                    if lowered in {"full", "all", "全部"}:
                        continue
                    explicit_tokens.append(tok)

                if not explicit_tokens:
                    event_token = "当期"
                    rest = []
                else:
                    event_token = explicit_tokens[0]
                    rest = list(explicit_tokens[1:])
                    normalized_first = unicodedata.normalize("NFKC", event_token).strip()
                    stripped_first = normalized_first.lstrip("#＃")
                    hash_only_rank = (
                        len(explicit_tokens) == 1
                        and normalized_first.startswith(("#", "＃"))
                        and stripped_first.isdigit()
                    )
                    if parse_event_selector(event_token) is None and (
                        hash_only_rank
                        or (
                            not stripped_first.isdigit()
                            and (
                                "-" in event_token
                                or "," in event_token
                                or event_token.lower().endswith(("k", "w", "万"))
                            )
                        )
                    ):
                        try:
                            parse_rank_spec(event_token)
                        except RankSpecError:
                            pass
                        else:
                            event_token = "当期"
                            rest = list(explicit_tokens)

                if "_resolve_event_arg" in vars(self) or type(self)._resolve_event_arg is not BdonPlugin._resolve_event_arg:
                    event_id_raw, error = await self._resolve_event_arg(
                        region, script, event_token, prefix
                    )
                    event_meta = None
                else:
                    event_id_raw, error, event_meta = await self._resolve_event_arg_with_meta(
                        region, script, event_token, prefix
                    )
                if error:
                    yield event.plain_result(error)
                    return
                # Accepts space-separated ranks ("/榜线 100 1000") as well as "1-10,20,1k".
                try:
                    ranks = parse_rank_spec(" ".join(rest) if rest else None)
                except RankSpecError as exc:
                    yield event.plain_result(f"名次参数有误：{exc}")
                    return

                source, data = await _ranking_line_or_snapshot(
                    cloud, region, int(event_id_raw), format_rank_spec(ranks)
                )
                if source == "line":
                    has_any_score = any(
                        isinstance(item, dict)
                        and not item.get("missing")
                        and _ranking_int(item.get("score")) is not None
                        for item in (data.get("tiers") or [])
                    )
                else:
                    has_any_score = any(
                        isinstance(item, dict)
                        and not item.get("missing")
                        and _ranking_int(item.get("point")) is not None
                        for item in (data.get("ranking") or [])
                    )
                if not has_any_score and event_meta is None:
                    # Explicit event IDs skip the calendar load; fetch the
                    # MasterEvent flag only when the empty result actually
                    # needs an explanation.
                    try:
                        dataset = await self.manager.get_dataset(region, script)
                        event_meta = next(
                            (
                                item
                                for item in getattr(dataset, "events", [])
                                if getattr(item, "id", None) == int(event_id_raw)
                            ),
                            None,
                        )
                    except Exception:  # noqa: BLE001 - metadata is optional
                        event_meta = None
                if (
                    not has_any_score
                    and event_meta is not None
                    and getattr(event_meta, "ranking_score", True) is False
                ):
                    ev_title = str(getattr(event_meta, "name", "") or "").strip()
                    ev_label = f"活动 #{event_id_raw}" + (f"《{ev_title}》" if ev_title else "")
                    msg_lines = [
                        f"{ev_label}（{REGIONS[region].label}）在游戏内未开放「活动积分排行榜（pt 档线）」，因此没有榜线或采样数据。"
                    ]
                    if getattr(event_meta, "challenge_songs", None):
                        msg_lines.append(
                            f"本期属于挑战活动，可用「{prefix}挑战榜 {event_id_raw}」查看挑战歌曲榜 / 挑战总榜。"
                        )
                    else:
                        msg_lines.append(
                            f"目前可改查常规歌曲榜（{prefix}查排位 <歌名>）或激奏榜（{prefix}激奏榜 MyGO）。"
                        )
                    yield event.plain_result("\n".join(msg_lines))
                    return
                history_data: dict[str, Any] | None = None
                history_error = False
                if source == "line" and callable(getattr(cloud, "ranking_history", None)):
                    history_ranks = _select_chart_ranks(ranks, limit=5)
                    if history_ranks:
                        try:
                            async with asyncio.timeout(8.0):
                                candidate = await cloud.ranking_history(
                                    region, int(event_id_raw), format_rank_spec(history_ranks), step
                                )
                        except (CloudError, asyncio.TimeoutError, TimeoutError):
                            history_error = True
                            candidate = None
                        if isinstance(candidate, dict) and candidate.get("series"):
                            history_data = candidate
                        elif not history_error:
                            history_error = True
                # Image first, text fallback: a failed render must never hide
                # the data the cloud already returned.
                try:
                    history_view = None
                    if isinstance(history_data, dict) and history_data.get("series"):
                        history_view = await asyncio.to_thread(
                            _build_ranking_history_view,
                            history_data,
                            REGIONS[region].timezone,
                            str(history_data.get("step") or step or "1h"),
                            max_curves=5,
                            score_height=220,
                            speed_height=205,
                        )
                    context = self._ranking_context(
                        region,
                        script,
                        region_prefix,
                        event_id_raw,
                        data,
                        source,
                        history_data,
                        ranking_kind=kind,
                        event_meta=event_meta,
                        requested_step=step,
                        history_error=history_error,
                        history_view=history_view,
                    )
                    path = await self.renderer.render(
                        "ranking.html",
                        context,
                        width=LIST_WIDTH,
                        image_type="jpeg",
                        quality=LIST_JPEG_QUALITY,
                        scale=LIST_SCALE,
                    )
                except Exception as exc:  # noqa: BLE001 - text fallback below
                    logger.warning("[bdon] ranking render failed: %s", type(exc).__name__)
                else:
                    if isinstance(path, (str, Path)) and str(path).strip():
                        yield event.image_result(str(path))
                        return
                if source == "line":
                    yield event.plain_result(
                        self._format_ranking_line(
                            region, event_id_raw, data, history_error=history_error
                        )
                    )
                else:
                    yield event.plain_result(
                        self._format_ranking(region, event_id_raw, data)
                    )
                return

            if kind == "announcements":
                tab = tokens[0].upper() if tokens else "ALL"
                data = await cloud.announcements(region, tab)
                yield event.plain_result(self._format_announcements(region, data))
                return
        except CloudError as exc:
            yield event.plain_result(self._cloud_error_text(exc))
        except Exception:  # noqa: BLE001
            logger.exception("[bdon] cloud query %s failed", kind)
            yield event.plain_result("查询失败，请稍后重试。")

    def _song_ranking_context(
        self,
        region: str,
        script: str,
        region_prefix: str,
        song_title: str,
        music_id: int,
        data: dict[str, Any],
        *,
        song: Any = None,
    ) -> dict[str, Any]:
        """Build the public song-score ranking image context without player identity."""
        rows = _parse_song_ranking_rows(data)
        visible = rows[:MAX_RANKS]
        title = song_title.strip()[:128] or f"歌曲 {music_id}"
        band_color = str(getattr(song, "band_color", "") or "").strip() if song is not None else ""
        band_name = str(getattr(song, "band_name", "") or "").strip() if song is not None else ""
        song_jacket = str(getattr(song, "jacket_url", "") or "").strip() if song is not None else ""
        song_jacket_fallback = str(getattr(song, "jacket_fallback", "") or "").strip() if song is not None else ""
        song_type_label = str(getattr(song, "type_label", "") or "").strip() if song is not None else ""
        context = self._base_context(
            region,
            script,
            region_prefix,
            f"查排位 · {title}",
            band_color or KIND_ACCENTS["song_ranking"],
            page_width=LIST_WIDTH,
        )
        context.update(
            {
                "song_title": title,
                "music_id": music_id,
                "song_jacket": song_jacket,
                "song_jacket_fallback": song_jacket_fallback,
                "band_name": band_name,
                "band_color": band_color or KIND_ACCENTS["song_ranking"],
                "song_type_label": song_type_label,
                "has_power": any(row.get("total_power") is not None for row in visible),
                "rows": visible,
                "total": len(rows),
                "top_score_label": f"{rows[0]['score']:,}" if rows else "暂无",
                "overflow": len(rows) > len(visible),
            }
        )
        return context

    def _arena_ranking_context(
        self,
        region: str,
        script: str,
        region_prefix: str,
        season_id: int,
        ranking_start: int,
        ranking_end: int,
        band_id: int | None,
        data: dict[str, Any],
        *,
        band_name: str = "",
        band_color: str = "",
        season_window: tuple[int, int, int] | None = None,
        auto_band_note: str = "",
    ) -> dict[str, Any]:
        """Build the public Arena ranking image context, keeping upstream order."""
        rows = _parse_arena_ranking_rows(data)
        visible = rows[:MAX_RANKS]
        total_rows = int(getattr(rows, "total_count", len(rows)))
        accent = band_color or KIND_ACCENTS["arena_ranking"]
        if band_id is None:
            band_label = "全部乐队"
        elif band_name:
            band_label = f"{band_name} (bandId={band_id})"
        else:
            band_label = f"bandId={band_id}"
        remaining_label = ""
        window_label = ""
        if season_window is not None:
            start_ts, end_ts, _ = season_window
            tz = REGIONS[region].timezone
            try:
                window_label = f"{format_timestamp(start_ts, tz)} ~ {format_timestamp(end_ts, tz)}"
            except (OSError, OverflowError, ValueError):
                window_label = ""
            remaining = end_ts - int(time.time())
            if remaining > 0:
                days, rem = divmod(remaining, 86400)
                hours, rem = divmod(rem, 3600)
                minutes = rem // 60
                if days:
                    remaining_label = f"{days} 天 {hours} 小时"
                elif hours:
                    remaining_label = f"{hours} 小时 {minutes} 分"
                else:
                    remaining_label = f"{max(1, minutes)} 分钟"
            else:
                remaining_label = "已结束"
        context = self._base_context(
            region,
            script,
            region_prefix,
            f"激奏舞台排行 · 赛季 {season_id}",
            accent,
            page_width=LIST_WIDTH,
        )
        context.update(
            {
                "season_id": season_id,
                "ranking_start": ranking_start,
                "ranking_end": ranking_end,
                "band_id": band_id,
                "band_name": band_name,
                "band_color": accent,
                "band_label": band_label,
                "remaining_label": remaining_label,
                "window_label": window_label,
                "top_point_label": visible[0]["point_label"] if visible else "暂无",
                "rows": visible,
                "total": total_rows,
                "max_rank": _public_rank_value(data.get("maxRank")),
                "overflow": total_rows > len(visible),
                "auto_band_note": auto_band_note,
            }
        )
        return context

    def _challenge_ranking_context(
        self,
        region: str,
        script: str,
        region_prefix: str,
        event_obj: Any,
        challenge_song: Any,
        data: dict[str, Any],
        *,
        is_total: bool = False,
        auto_event_note: str = "",
        display_limit: int = 20,
    ) -> dict[str, Any]:
        """Build the public Challenge Live song/total ranking context without player identity."""
        cap = max(1, min(MAX_RANKS, int(display_limit or 20)))
        rows = _parse_song_ranking_rows(data)
        visible = rows[:cap]
        prefix = _display_prefix(region_prefix)
        event_id = int(getattr(event_obj, "id", 0) or 0)
        event_name = str(getattr(event_obj, "name", "") or f"活动 #{event_id}")
        song_obj = getattr(challenge_song, "song", None) if challenge_song is not None else None
        if is_total:
            board_title = f"{event_name} · 挑战总榜"
            cover_url = str(getattr(event_obj, "banner_url", "") or getattr(event_obj, "logo_url", "") or "")
            cover_fallback = str(getattr(event_obj, "banner_fallback", "") or getattr(event_obj, "logo_fallback", "") or "")
            cover_alt = event_name
            band_name = ""
            band_color = KIND_ACCENTS["challenge_ranking"]
            music_id = 0
            challenge_music_id = 0
            example_cmd = f"{prefix}挑战榜 {event_id} 总榜"
            expand_cmd = f"{prefix}挑战榜 {event_id} 总榜 100"
        else:
            song_title = (
                str(getattr(song_obj, "title", "") or "")
                if song_obj is not None
                else f"挑战曲 #{getattr(challenge_song, 'id', '')}"
            )
            board_title = song_title
            cover_url = str(getattr(song_obj, "jacket_url", "") or "") if song_obj is not None else ""
            cover_fallback = str(getattr(song_obj, "jacket_fallback", "") or "") if song_obj is not None else ""
            cover_alt = song_title
            band_name = str(getattr(song_obj, "band_name", "") or "") if song_obj is not None else ""
            band_color = str(getattr(song_obj, "band_color", "") or "") if song_obj is not None else ""
            band_color = band_color or KIND_ACCENTS["challenge_ranking"]
            music_id = int(getattr(song_obj, "id", 0) or 0) if song_obj is not None else 0
            challenge_music_id = int(getattr(challenge_song, "id", 0) or 0) if challenge_song is not None else 0
            example_cmd = f"{prefix}挑战榜 {event_id}"
            song_ord = next(
                (i + 1 for i, c in enumerate(getattr(event_obj, "challenge_songs", []) or []) if int(getattr(c, "id", 0) or 0) == challenge_music_id),
                1,
            )
            expand_cmd = f"{prefix}挑战榜 {event_id} #{song_ord} 100"

        challenge_songs = list(getattr(event_obj, "challenge_songs", []) or [])
        tabs: list[dict[str, Any]] = []
        for idx, ch in enumerate(challenge_songs):
            ch_song = getattr(ch, "song", None)
            tabs.append(
                {
                    "ord": f"#{idx + 1}",
                    "title": str(getattr(ch_song, "title", "") or f"challengeId {getattr(ch, 'id', '')}"),
                    "active": (not is_total) and challenge_song is not None and int(getattr(ch, "id", 0) or 0) == challenge_music_id,
                }
            )
        if getattr(event_obj, "ranking_total_music", False):
            tabs.append(
                {
                    "ord": "总榜",
                    "title": "挑战合计总榜",
                    "active": is_total,
                }
            )

        status_label = ""
        status_fn = getattr(event_obj, "status_at", None)
        if callable(status_fn):
            st = status_fn()
            status_label = {"upcoming": "即将开始", "ongoing": "进行中", "ended": "已结束"}.get(st, "")

        context = self._base_context(
            region,
            script,
            region_prefix,
            f"挑战榜 · {board_title}",
            band_color,
            page_width=LIST_WIDTH,
        )
        context.update(
            {
                "is_overview": False,
                "event_id": event_id,
                "event_name": event_name,
                "board_title": board_title,
                "is_total": is_total,
                "cover_url": cover_url,
                "cover_fallback": cover_fallback,
                "cover_alt": cover_alt,
                "band_name": band_name,
                "band_color": band_color,
                "event_status_label": status_label,
                "music_id": music_id,
                "challenge_music_id": challenge_music_id,
                "example_cmd": example_cmd,
                "expand_cmd": expand_cmd,
                "auto_event_note": auto_event_note,
                "tabs": tabs,
                "switch_hint": f"{prefix}挑战榜 {event_id} #2 / {prefix}挑战榜 {event_id} 总榜",
                "has_power": any(row.get("total_power") is not None for row in visible),
                "rows": visible,
                "total": len(rows),
                "display_limit": cap,
                "top_score_label": f"{rows[0]['score']:,}" if rows else "暂无",
                "overflow": len(rows) > len(visible),
                "empty_reason": "",
            }
        )
        return context

    def _challenge_overview_context(
        self,
        region: str,
        script: str,
        region_prefix: str,
        event_obj: Any,
        song_results: list[tuple[Any, dict[str, Any] | None, Exception | None]],
        total_result: tuple[dict[str, Any] | None, Exception | None],
        *,
        auto_event_note: str = "",
        display_limit: int = 10,
    ) -> dict[str, Any]:
        """Build a 4-panel overview (challenge songs + total ranking) in one 1080px image."""
        cap = max(1, min(MAX_RANKS, int(display_limit or 10)))
        prefix = _display_prefix(region_prefix)
        event_id = int(getattr(event_obj, "id", 0) or 0)
        event_name = str(getattr(event_obj, "name", "") or f"活动 #{event_id}")
        banner_url = str(getattr(event_obj, "banner_url", "") or getattr(event_obj, "logo_url", "") or "")
        banner_fallback = str(getattr(event_obj, "banner_fallback", "") or getattr(event_obj, "logo_fallback", "") or "")

        panels: list[dict[str, Any]] = []
        for idx, (ch, payload, err) in enumerate(song_results):
            ch_song = getattr(ch, "song", None)
            title = str(getattr(ch_song, "title", "") or f"挑战曲 #{idx + 1}")
            band_name = str(getattr(ch_song, "band_name", "") or "") if ch_song is not None else ""
            band_color = str(getattr(ch_song, "band_color", "") or "") if ch_song is not None else ""
            cover_url = str(getattr(ch_song, "jacket_url", "") or "") if ch_song is not None else ""
            cover_fallback = str(getattr(ch_song, "jacket_fallback", "") or "") if ch_song is not None else ""
            if err is not None or payload is None:
                err_msg = "暂未开放或读取失败" if isinstance(err, CloudError) else "未开启"
                panels.append(
                    {
                        "kind": "song",
                        "ord": f"#{idx + 1}",
                        "title": title,
                        "band_name": band_name,
                        "band_color": band_color or "#4C9DF0",
                        "cover_url": cover_url,
                        "cover_fallback": cover_fallback,
                        "rows": [],
                        "total": 0,
                        "has_power": False,
                        "top_score_label": "暂无",
                        "error_text": err_msg,
                        "detail_cmd": f"{prefix}挑战榜 {event_id} #{idx + 1}",
                    }
                )
                continue
            rows = _parse_song_ranking_rows(payload)
            visible = rows[:cap]
            panels.append(
                {
                    "kind": "song",
                    "ord": f"#{idx + 1}",
                    "title": title,
                    "band_name": band_name,
                    "band_color": band_color or "#4C9DF0",
                    "cover_url": cover_url,
                    "cover_fallback": cover_fallback,
                    "rows": visible,
                    "total": len(rows),
                    "has_power": any(r.get("total_power") is not None for r in visible),
                    "top_score_label": f"{rows[0]['score']:,}" if rows else "暂无",
                    "error_text": "" if rows else "暂无上榜记录",
                    "detail_cmd": f"{prefix}挑战榜 {event_id} #{idx + 1}",
                }
            )

        total_payload, total_err = total_result
        total_enabled = bool(getattr(event_obj, "ranking_total_music", True))
        if total_enabled:
            if total_err is None and total_payload is not None:
                t_rows = _parse_song_ranking_rows(total_payload)
                t_visible = t_rows[:cap]
                panels.append(
                    {
                        "kind": "total",
                        "ord": "总榜",
                        "title": "挑战合计总榜",
                        "band_name": "全曲总分",
                        "band_color": KIND_ACCENTS["challenge_ranking"],
                        "cover_url": "",
                        "cover_fallback": "",
                        "rows": t_visible,
                        "total": len(t_rows),
                        "has_power": any(r.get("total_power") is not None for r in t_visible),
                        "top_score_label": f"{t_rows[0]['score']:,}" if t_rows else "暂无",
                        "error_text": "" if t_rows else "暂无上榜记录",
                        "detail_cmd": f"{prefix}挑战榜 {event_id} 总榜",
                    }
                )
            else:
                if region == "jp":
                    t_err_text = "日服暂不支持挑战总榜"
                elif isinstance(total_err, CloudError) and total_err.status in {404, 502}:
                    t_err_text = "挑战总榜暂不可用，请稍后重试或先查看单曲挑战榜"
                else:
                    t_err_text = "总榜暂未返回数据"
                panels.append(
                    {
                        "kind": "total",
                        "ord": "总榜",
                        "title": "挑战合计总榜",
                        "band_name": "全曲总分",
                        "band_color": KIND_ACCENTS["challenge_ranking"],
                        "cover_url": "",
                        "cover_fallback": "",
                        "rows": [],
                        "total": 0,
                        "has_power": False,
                        "top_score_label": "暂无",
                        "error_text": t_err_text,
                        "detail_cmd": f"{prefix}挑战榜 {event_id} 总榜",
                    }
                )

        status_label = ""
        status_fn = getattr(event_obj, "status_at", None)
        if callable(status_fn):
            status_label = {"upcoming": "即将开始", "ongoing": "进行中", "ended": "已结束"}.get(status_fn(), "")

        context = self._base_context(
            region,
            script,
            region_prefix,
            f"挑战榜总览 · {event_name}",
            KIND_ACCENTS["challenge_ranking"],
            page_width=LIST_WIDTH,
        )
        context.update(
            {
                "is_overview": True,
                "event_id": event_id,
                "event_name": event_name,
                "board_title": f"{event_name} · 挑战榜总览",
                "is_total": False,
                "cover_url": banner_url,
                "cover_fallback": banner_fallback,
                "cover_alt": event_name,
                "band_name": f"{len(song_results)} 曲 + 总榜" if total_enabled else f"{len(song_results)} 首挑战曲",
                "band_color": KIND_ACCENTS["challenge_ranking"],
                "event_status_label": status_label,
                "music_id": 0,
                "challenge_music_id": 0,
                "example_cmd": f"{prefix}挑战榜 {event_id}",
                "expand_cmd": f"{prefix}挑战榜 {event_id} 分图",
                "auto_event_note": auto_event_note,
                "tabs": [],
                "panels": panels,
                "display_limit": cap,
                "switch_hint": f"{prefix}挑战榜 {event_id} #1（单榜前 20）/ {prefix}挑战榜 {event_id} 分图",
                "rows": [],
                "total": sum(p["total"] for p in panels),
                "has_power": False,
                "top_score_label": "",
                "overflow": False,
                "empty_reason": "",
            }
        )
        return context

    def _personal_ranking_context(
        self,
        region: str,
        script: str,
        region_prefix: str,
        season_id: int,
        band_id: int,
        band_name: str,
        band_color: str,
        parsed: dict[str, Any],
        season_window: tuple[int, int, int] | None,
    ) -> dict[str, Any]:
        """Build the personal Arena page context (11-row window around self)."""
        remaining_label = ""
        if season_window is not None:
            _, end_ts, _ = season_window
            remaining = end_ts - int(time.time())
            if remaining > 0:
                days, rem = divmod(remaining, 86400)
                hours, rem = divmod(rem, 3600)
                minutes = rem // 60
                if days:
                    remaining_label = f"{days} 天 {hours} 小时"
                elif hours:
                    remaining_label = f"{hours} 小时 {minutes} 分"
                else:
                    remaining_label = f"{max(1, minutes)} 分钟"
            else:
                remaining_label = "已结束"
        observed_label = ""
        if parsed["observed_at"]:
            try:
                tz = ZoneInfo(REGIONS[region].timezone)
                observed_label = datetime.fromtimestamp(
                    parsed["observed_at"], tz
                ).strftime("%m-%d %H:%M")
            except Exception:  # noqa: BLE001 - optional timestamp label
                observed_label = ""
        context = self._base_context(
            region,
            script,
            region_prefix,
            f"查排行 · {band_name}",
            band_color,
            page_width=LIST_WIDTH,
        )
        context.update(
            {
                "season_id": season_id,
                "band_id": band_id,
                "band_name": band_name,
                "band_color": band_color,
                "remaining_label": remaining_label,
                "observed_at_label": observed_label,
                "rank": parsed["rank"],
                "rank_label": f"{parsed['rank']:,}",
                "point": parsed["point"],
                "point_label": parsed["point_label"],
                "max_rank": parsed["max_rank"],
                "max_rank_label": parsed["max_rank_label"],
                "window_start": parsed["window_start"],
                "window_end": parsed["window_end"],
                "profile_id": parsed["profile_id"],
                "rows": parsed["rows"],
                "self_row": next(
                    (row for row in parsed["rows"] if row["is_self"]), None
                ),
                "total": len(parsed["rows"]),
            }
        )
        return context

    def _ranking_context(
        self,
        region: str,
        script: str,
        region_prefix: str,
        event_id: str,
        data: dict[str, Any],
        source: str,
        history_data: dict[str, Any] | None = None,
        *,
        ranking_kind: str = "ranking",
        event_meta: Any = None,
        requested_step: str = "1h",
        history_error: bool = False,
        history_view: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build the bounded, identity-free-by-default ranking image context."""
        accent = KIND_ACCENTS.get(ranking_kind, KIND_ACCENTS["ranking"])
        context = self._base_context(
            region,
            script,
            region_prefix,
            f"查榜 · 活动 {event_id}",
            accent,
            page_width=LIST_WIDTH,
        )
        line = source == "line"
        tz = REGIONS[region].timezone
        show_names = not line and self.config.get("ranking_show_names") is True
        rows = _ordered_ranking_rows(data.get("tiers" if line else "ranking"))
        tiers: list[dict[str, Any]] = []
        previous: int | None = None
        previous_sample = False
        milestones = {10, 20, 30, 50, 100, 200, 300, 500, 1000, 2000, 3000, 5000, 10000, 20000, 50000, 100000}

        def time_label(value: Any) -> str:
            seconds = _ranking_int(value)
            if seconds is None or seconds <= 0:
                return ""
            try:
                return format_timestamp(seconds, tz)
            except (OSError, OverflowError, ValueError):
                return ""

        for rank, row in rows[:LIST_ITEM_LIMIT]:
            score = None if row.get("missing") else _ranking_int(row.get("score" if line else "point"))
            sampled = line and row.get("source") != "snapshot"
            delta = _ranking_int(row.get("delta")) if sampled else None
            speed = _ranking_int(row.get("speedPerHour")) if sampled else None
            gap = score - previous if score is not None and previous is not None and sampled == previous_sample else None
            previous, previous_sample = score, sampled
            tier = {
                "rank": rank,
                "score": score,
                "delta": delta,
                "speed": speed,
                "delta_label": f"{delta:+,}" if delta is not None else "",
                "speed_label": f"{speed:+,}" if speed is not None else "",
                "gap": gap,
                "gap_label": f"{gap:+,}" if gap is not None else "",
                "missing": score is None,
                "sampled_label": time_label(row.get("sampledAt")) if sampled else time_label(data.get("snapshotObservedAt")),
                "snapshot": not sampled,
                "medal": rank if 1 <= rank <= 3 else 0,
                "milestone": rank in milestones,
            }
            if show_names and score is not None and isinstance(row.get("profile"), dict):
                name = row["profile"].get("name")
                if isinstance(name, str):
                    tier["name"] = name.strip()[:64]
            tiers.append(tier)

        # Bound formatted labels as well as rows; escaped user text contributes
        # to both the HTML and the serialized render request (A1).
        raw_event_name = data.get("eventName")
        event_name = raw_event_name.strip()[:128] if isinstance(raw_event_name, str) and raw_event_name.strip() else ""
        if not event_name and event_meta is not None:
            meta_name = getattr(event_meta, "name", "")
            if isinstance(meta_name, str):
                event_name = meta_name.strip()[:128]
        banner_url = str(getattr(event_meta, "banner_url", "") or "").strip() if event_meta is not None else ""
        banner_fallback = str(getattr(event_meta, "banner_fallback", "") or "").strip() if event_meta is not None else ""
        event_type_label = str(getattr(event_meta, "type_label", "") or "").strip() if event_meta is not None else ""

        start_ts = _ranking_int(data.get("startAt")) or 0
        end_ts = _ranking_int(data.get("endAt")) or 0
        if (start_ts <= 0 or end_ts <= start_ts) and event_meta is not None:
            win = event_unix_seconds(event_meta, timezone_name=tz)
            if win is not None:
                start_ts, end_ts, _ = win
        window_start = time_label(start_ts)
        window_end = time_label(end_ts)

        now_ts = int(time.time())
        progress_pct: int | None = None
        event_status = ""
        event_status_label = ""
        remaining_label = ""
        if start_ts > 0 and end_ts > start_ts:
            if now_ts < start_ts:
                event_status = "upcoming"
                event_status_label = "即将开始"
                progress_pct = 0
                rem_sec = start_ts - now_ts
                d, rem = divmod(rem_sec, 86400)
                h, rem = divmod(rem, 3600)
                m = rem // 60
                remaining_label = f"距开始 {d}天{h}小时" if d else (f"距开始 {h}小时{m}分" if h else f"距开始 {max(1, m)}分")
            elif now_ts <= end_ts:
                event_status = "ongoing"
                event_status_label = "进行中"
                progress_pct = max(0, min(100, round((now_ts - start_ts) * 100 / (end_ts - start_ts))))
                rem_sec = end_ts - now_ts
                d, rem = divmod(rem_sec, 86400)
                h, rem = divmod(rem, 3600)
                m = rem // 60
                remaining_label = f"距结束 {d}天{h}小时" if d else (f"距结束 {h}小时{m}分" if h else f"距结束 {max(1, m)}分")
            else:
                event_status = "ended"
                event_status_label = "已结束"
                progress_pct = 100
                remaining_label = "已结束"

        history_charts: list[dict[str, Any]] = []
        coverage_label = ""
        history_span_label = ""
        if isinstance(history_data, dict) and history_data.get("series"):
            if history_view is None:
                history_view = _build_ranking_history_view(
                    history_data,
                    tz,
                    str(history_data.get("step") or requested_step or "1h"),
                    max_curves=5,
                    score_height=220,
                    speed_height=205,
                )
            history_span_label = history_view.get("span_label") or ""
            if history_view["score_chart"]["curves"] or history_view["speed_chart"]["curves"]:
                if ranking_kind == "ranking_speed":
                    history_charts = [history_view["speed_chart"], history_view["score_chart"]]
                else:
                    history_charts = [history_view["score_chart"], history_view["speed_chart"]]
            cov = history_data.get("coverage")
            if isinstance(cov, (int, float)) and not isinstance(cov, bool) and math.isfinite(cov):
                coverage_label = f"{max(0.0, min(100.0, float(cov) * 100.0)):.0f}%"

        lead_tier = next((t for t in tiers if not t["missing"]), None)
        if ranking_kind == "ranking_speed":
            mode_label = "时速视角" if line else "实时快照"
        elif ranking_kind == "ranking_daily":
            mode_label = "日速视角" if line else "实时快照"
        else:
            mode_label = "当前线" if line else "实时快照"

        context.update(
            {
                "event_id": event_id,
                "event_name": event_name,
                "banner_url": banner_url,
                "banner_fallback": banner_fallback,
                "event_type_label": event_type_label,
                "ranking_kind": ranking_kind,
                "is_speed_mode": ranking_kind == "ranking_speed",
                "is_daily_mode": ranking_kind == "ranking_daily",
                "requested_step": requested_step,
                "mode": source,
                "mode_label": mode_label,
                "tiers": tiers,
                "tier_total": len(rows),
                "lead_tier": lead_tier,
                "sampled_label": time_label(data.get("sampledAt") if line else data.get("snapshotObservedAt")),
                "supplemented": line and bool(data.get("snapshotObservedAt")),
                "stale": bool(data.get("stale")),
                "stale_seconds": max(0, _ranking_int(data.get("staleSeconds")) or 0),
                "window_label": f"{window_start} ~ {window_end}" if window_start and window_end else "",
                "progress_pct": progress_pct,
                "event_status": event_status,
                "event_status_label": event_status_label,
                "remaining_label": remaining_label,
                "coverage_label": coverage_label,
                "history_span_label": history_span_label,
                "show_names": show_names,
                "history_charts": history_charts,
                "history_error": bool(history_error),
            }
        )
        return context

    @staticmethod
    def _format_ranking(region: str, event_id: str, data: dict[str, Any]) -> str:
        rows = _ordered_ranking_rows(data.get("ranking"))
        label = REGIONS[region].label if region in REGIONS else region
        if not rows:
            return f"活动 {event_id}（{label}）暂无榜线数据。"
        lines = [f"活动 {event_id} · {label} 榜线（当前线不可用，显示快照）"]
        observed = _ranking_int(data.get("snapshotObservedAt")) or 0
        if observed > 0:
            lines.append(f"查看时间：{format_timestamp(observed, REGIONS[region].timezone)}（可能来自缓存）")
        for rank, row in rows[:MAX_RANKS]:
            point = None if row.get("missing") else _ranking_int(row.get("point"))
            lines.append(f"#{rank}  {point:,}" if point is not None else f"#{rank}  暂无数据")
        if len(rows) > MAX_RANKS:
            lines.append(f"结果过多：共 {len(rows)} 档，显示前 {MAX_RANKS} 档。")
        return "\n".join(lines)

    @staticmethod
    def _format_ranking_line(
        region: str,
        event_id: str,
        data: dict[str, Any],
        *,
        history_error: bool = False,
    ) -> str:
        label = REGIONS[region].label if region in REGIONS else region
        tiers = _ordered_ranking_rows(data.get("tiers"))
        if not tiers:
            return f"活动 {event_id}（{label}）暂无榜线采样。"
        tz = REGIONS[region].timezone if region in REGIONS else "UTC"
        lines = [f"活动 {event_id} · {label} 当前榜线"]
        sampled_at = _ranking_int(data.get("sampledAt")) or 0
        if sampled_at > 0:
            try:
                lines.append(f"采样：{format_timestamp(sampled_at, tz)}")
            except (OSError, OverflowError, ValueError):
                pass
        if data.get("stale"):
            stale_seconds = _ranking_int(data.get("staleSeconds")) or 0
            if stale_seconds > 0:
                lines.append(f"⚠ 数据可能已过期（{stale_seconds} 秒前）")
            else:
                lines.append("⚠ 数据可能已过期")
        observed = _ranking_int(data.get("snapshotObservedAt")) or 0
        if observed > 0:
            lines.append(f"快照补档 · 查看于 {format_timestamp(observed, tz)}（可能来自缓存，不是历史采样）")
        for rank, tier in tiers[:MAX_RANKS]:
            score = None if tier.get("missing") else _ranking_int(tier.get("score"))
            if score is None:
                lines.append(f"#{rank}  暂无采样")
                continue
            if tier.get("source") == "snapshot":
                lines.append(f"#{rank}  {score:,}（快照）")
                continue
            details: list[str] = []
            delta = _ranking_int(tier.get("delta"))
            speed = _ranking_int(tier.get("speedPerHour"))
            if delta is not None:
                details.append(f"1h {delta:+,}")
            if speed is not None:
                details.append(f"时速 {speed:+,}")
            suffix = f"（{'，'.join(details)}）" if details else ""
            lines.append(f"#{rank}  {score:,}{suffix}")
        if history_error:
            lines.append("历史曲线暂不可用，仅显示当前榜线。")
        if len(tiers) > MAX_RANKS:
            lines.append(f"结果过多：共 {len(tiers)} 档，显示前 {MAX_RANKS} 档。")
        return "\n".join(lines)

    @staticmethod
    def _format_announcements(region: str, data: dict[str, Any]) -> str:
        rows = data.get("announcements") if isinstance(data, dict) else None
        label = REGIONS[region].label if region in REGIONS else region
        if not isinstance(rows, list) or not rows:
            return f"{label} 暂无公告。"
        lines = [f"{label} 公告"]
        for row in rows[:8]:
            if not isinstance(row, dict):
                continue
            title = row.get("title") or row.get("name") or "(无标题)"
            lines.append(f"#{row.get('id', '?')}  {title}")
        if len(rows) > 8:
            lines.append(f"…… 共 {len(rows)} 条")
        return "\n".join(lines)

    async def _event_deck_save_fallback(
        self,
        event: AstrMessageEvent,
        region: str,
        player_id: str,
        event_id: str,
    ) -> str | None:
        """Show the sender's own saved current deck when the public event-deck
        upstream is unavailable (it currently returns 502 from StarMoe)."""
        cloud = self._get_cloud_client()
        if cloud is None or self._get_online_client() is not cloud:
            return None
        actor = actor_from_event(event)
        if actor is None or not (actor.private or actor.group):
            return None
        try:
            rows, _ = await self._fetch_cloud_bindings(event, cloud)
        except CloudError:
            return None
        match = next(
            (
                row for row in rows
                if str(row.get("region") or "") == region
                and player_id in {
                    str(row.get("profileId") or "").strip(),
                    str(row.get("playerId") or "").strip(),
                }
            ),
            None,
        )
        if not match:
            return None
        binding_id = match.get("id")
        if type(binding_id) is not int or binding_id <= 0:
            return None
        try:
            access = await self._private_access(
                event, cloud, actor, binding_id, region, allow_group=True,
            )
        except CloudError:
            return None
        if access.profile_id != str(match.get("profileId") or "").strip():
            return None
        if not access.snapshot_version or access.stale:
            if not actor.private:
                return None
            try:
                access, _imported = await self._ensure_save_imported(
                    event, cloud, actor, binding_id, region, access=access,
                )
            except CloudError:
                return None
        progression = getattr(cloud, "save_progression", None)
        if not callable(progression):
            return None
        try:
            payload = await progression(
                binding_id, refresh=False, auto_import=False, actor=actor, region=region,
            )
        except Exception:  # noqa: BLE001 - fallback is best-effort
            return None
        fresh = SaveAccess.from_response(payload, binding_id, region)
        if (
            fresh is None
            or fresh.profile_id != access.profile_id
            or fresh.snapshot_version <= 0
            or fresh.stale
            or not access.same_binding(fresh)
        ):
            return None
        try:
            current = await self._private_access(
                event, cloud, actor, binding_id, region, allow_group=True,
            )
        except CloudError:
            return None
        if current != fresh:
            return None
        try:
            summary = await asyncio.to_thread(
                summary_from_progression, payload, [], []
            )
        except Exception:  # noqa: BLE001
            return None
        deck = summary.deck
        if deck is None:
            return None
        label = REGIONS[region].label if region in REGIONS else region
        lines = [
            f"活动 {event_id} · {label} 卡组（存档当前编队）",
            "活动编队接口暂不可用，以下为本人存档中的当前编队。",
        ]
        if deck.name:
            lines.append(f"名称：{deck.name}")
        for index, (member_id, support_id) in enumerate(
            zip(deck.member_card_ids, deck.support_card_ids), start=1
        ):
            if member_id <= 0:
                continue
            line = f"{index}. 卡 #{member_id}"
            if support_id > 0:
                line += f" · 支援 #{support_id}"
            lines.append(line)
        return "\n".join(lines) if len(lines) > 2 else None

    @staticmethod
    def _format_event_deck(region: str, event_id: str, data: dict[str, Any]) -> str:
        deck = data.get("deck") if isinstance(data, dict) else None
        label = REGIONS[region].label if region in REGIONS else region
        if not isinstance(deck, dict) or not deck:
            return f"活动 {event_id}（{label}）没有找到卡组。"
        lines = [f"活动 {event_id} · {label} 卡组"]
        if deck.get("name"):
            lines.append(f"名称：{deck['name']}")
        if deck.get("totalPower"):
            lines.append(f"综合力：{deck['totalPower']}")
        raw_cards = deck.get("cards")
        cards = raw_cards if isinstance(raw_cards, list) else []
        for index, card in enumerate(cards, start=1):
            if not isinstance(card, dict):
                continue
            member = card.get("memberCard")
            support = card.get("supportCard")
            member = member if isinstance(member, dict) else {}
            support = support if isinstance(support, dict) else {}
            lines.append(
                f"{index}. 卡 #{member.get('cardId', '?')} · 支援 #{support.get('cardId', '-')}"
            )
        return "\n".join(lines)

    async def _deck_catalog(self, region: str) -> dict[str, Any]:
        cloud = self._get_cloud_client()
        if cloud is None:
            return {}
        line = "jp" if region == "jp" else "intl"
        cached = self._deck_catalogs.get(line)
        if (
            cached is not None
            and time.monotonic() - self._deck_catalog_loaded.get(line, 0) < 600
        ):
            return cached
        try:
            data = await asyncio.wait_for(cloud.deck_catalog(region), timeout=5)
        except (CloudError, asyncio.TimeoutError) as exc:
            logger.warning("[bdon] 组卡目录不可用：%s", exc)
            return {}
        indexed = index_deck_catalog(data)
        self._deck_catalogs[line] = indexed
        self._deck_catalog_loaded[line] = time.monotonic()
        return indexed

    @staticmethod
    def _deck_image_enabled(config: Any) -> bool:
        value = config.get("deck_image") if hasattr(config, "get") else None
        if value is None:
            return True
        if isinstance(value, str):
            return value.strip().lower() not in {"0", "false", "off", "no", "disabled", ""}
        return bool(value)

    @staticmethod
    def _deck_wait_seconds(config: Any) -> int:
        value = config.get("deck_wait_seconds") if hasattr(config, "get") else 20
        try:
            seconds = int(value if value is not None else 20)
        except (TypeError, ValueError):
            seconds = 20
        return max(0, min(120, seconds))

    _DECK_WATCH_DELAYS = (2.0, 3.0, 5.0, 8.0, 10.0, 15.0, 20.0, 30.0)
    _DECK_WATCH_TTL = 11 * 60.0

    @staticmethod
    def _transient_deck_error(exc: CloudError) -> bool:
        return exc.status in {502, 503, 504} or exc.code == "owner_verifier_unavailable"

    def _deck_task_is_current(
        self, task: asyncio.Task[Any], job_id: str, event: AstrMessageEvent,
        actor: Actor, cloud: CloudClient, origin: str,
    ) -> bool:
        return bool(
            not self._closing
            and self._deck_tasks.get(job_id) is task
            and self._get_cloud_client() is cloud
            and actor_from_event(event) == actor
            and (not origin or str(getattr(event, "unified_msg_origin", "") or "") == origin)
        )

    async def _send_proactive_result(self, event: AstrMessageEvent, result: Any) -> bool:
        sender = getattr(event, "send", None)
        if callable(sender):
            try:
                await sender(result)
                return True
            except Exception:  # noqa: BLE001 - proactive replies must not leak payloads
                pass
        proactive = getattr(self.context, "send_message", None)
        origin = str(getattr(event, "unified_msg_origin", "") or "")
        if callable(proactive) and origin:
            try:
                await proactive(origin, result)
                return True
            except Exception:  # noqa: BLE001 - proactive replies must not leak payloads
                pass
        return False

    def _start_deck_watcher(
        self, event: AstrMessageEvent, actor: Actor, cloud: CloudClient,
        job_id: str, region: str, script: str,
    ) -> bool:
        if self._closing or not job_id:
            return False
        existing = self._deck_tasks.get(job_id)
        if existing is not None and not existing.done():
            return True
        if len(self._deck_tasks) >= 128:
            for key, task in list(self._deck_tasks.items()):
                if task.done():
                    self._deck_tasks.pop(key, None)
            if len(self._deck_tasks) >= 128:
                logger.warning("[bdon] deck watcher limit reached")
                return False
        task = asyncio.create_task(
            self._watch_deck_job(event, actor, cloud, job_id, region, script)
        )
        self._deck_tasks[job_id] = task

        def clear(done: asyncio.Task[Any]) -> None:
            if self._deck_tasks.get(job_id) is done:
                self._deck_tasks.pop(job_id, None)

        task.add_done_callback(clear)
        return True

    async def _watch_deck_job(
        self, event: AstrMessageEvent, actor: Actor, cloud: CloudClient,
        job_id: str, region: str, script: str,
    ) -> None:
        task = asyncio.current_task()
        if task is None:
            return
        origin = str(getattr(event, "unified_msg_origin", "") or "")
        deadline = time.monotonic() + self._DECK_WATCH_TTL
        delays = self._DECK_WATCH_DELAYS
        delay_index = 0
        while time.monotonic() < deadline:
            delay = delays[min(delay_index, len(delays) - 1)]
            delay_index += 1
            await asyncio.sleep(delay)
            if not self._deck_task_is_current(task, job_id, event, actor, cloud, origin):
                return
            try:
                data = await cloud.get_deck_job(job_id, actor=actor, region=region)
            except asyncio.CancelledError:
                raise
            except CloudError as exc:
                if self._transient_deck_error(exc):
                    continue
                if exc.status == 429 or exc.code == "owner_verifier_rate_limited":
                    retry_after = max(1, min(int(getattr(exc, "retry_after", 0) or 0), 120))
                    await asyncio.sleep(retry_after)
                    continue
                if not self._deck_task_is_current(task, job_id, event, actor, cloud, origin):
                    return
                expired_or_changed = exc.not_found or exc.code == "proof_required"
                text = (
                    "最近任务已过期或存档状态已变化，请重新组卡。"
                    if expired_or_changed
                    else "存档状态已变化，请重新组卡。"
                )
                await self._send_proactive_result(event, event.plain_result(text))
                return
            except Exception:  # noqa: BLE001 - keep polling bounded and quiet
                logger.warning("[bdon] deck background poll failed")
                continue
            if not isinstance(data, dict) or data.get("id") != job_id:
                return
            status = str(data.get("status") or "")
            if status in {"queued", "running"}:
                continue
            if not self._deck_task_is_current(task, job_id, event, actor, cloud, origin):
                return
            if status == "done":
                try:
                    reply_kind, payload = await self._prepare_deck_reply(
                        event, cloud, actor, data, region, script,
                    )
                except asyncio.CancelledError:
                    raise
                except CloudError as exc:
                    if self._transient_deck_error(exc):
                        continue
                    if exc.status == 429 or exc.code == "owner_verifier_rate_limited":
                        retry_after = max(1, min(int(getattr(exc, "retry_after", 0) or 0), 120))
                        await asyncio.sleep(retry_after)
                        continue
                    if not self._deck_task_is_current(task, job_id, event, actor, cloud, origin):
                        return
                    expired_or_changed = exc.not_found or exc.code == "proof_required"
                    text = (
                        "最近任务已过期或存档状态已变化，请重新组卡。"
                        if expired_or_changed
                        else "存档状态已变化，请重新组卡。"
                    )
                    await self._send_proactive_result(event, event.plain_result(text))
                    return
                except Exception:  # noqa: BLE001 - do not leak internal errors
                    logger.warning("[bdon] deck background reply failed")
                    if self._deck_task_is_current(task, job_id, event, actor, cloud, origin):
                        await self._send_proactive_result(
                            event, event.plain_result("组卡完成，但结果发送失败，请重新组卡。")
                        )
                    return
                if not self._deck_task_is_current(task, job_id, event, actor, cloud, origin):
                    return
                result = (
                    event.image_result(str(payload))
                    if reply_kind == "image"
                    else event.plain_result(str(payload))
                )
                if not await self._send_proactive_result(event, result):
                    logger.warning("[bdon] deck background delivery failed")
                return
            if self._deck_task_is_current(task, job_id, event, actor, cloud, origin):
                await self._send_proactive_result(
                    event, event.plain_result(deck_early_text(data) or "这次组卡失败了，请重新组卡。")
                )
            return
        if self._deck_task_is_current(task, job_id, event, actor, cloud, origin):
            await self._send_proactive_result(
                event, event.plain_result("这次组卡等待超时了，请重新组卡。")
            )

    async def _wait_deck_job(
        self, cloud: CloudClient, job_id: str, seconds: int, *, actor: Actor, region: str,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + seconds
        data: dict[str, Any] = {}
        # Each poll re-verifies save ownership on the cloud. Polling every
        # 0.5s amplified one deck job into dozens of StarMoe verify-owner calls
        # and caused avoidable timeouts/429s. Back off instead.
        delays = (1.0, 1.5, 2.0, 2.5, 3.0)
        index = 0
        while time.monotonic() < deadline:
            await asyncio.sleep(delays[min(index, len(delays) - 1)])
            index += 1
            try:
                data = await cloud.get_deck_job(job_id, actor=actor, region=region)
            except CloudError as exc:
                if exc.status == 429 or exc.code == "owner_verifier_rate_limited":
                    # Leave the original queued job to the background watcher
                    # instead of failing the whole command on a rate limit.
                    break
                if self._transient_deck_error(exc):
                    continue
                raise
            if str(data.get("status")) in {"done", "failed", "unavailable"}:
                break
        return data

    async def _deck_access(
        self, event: AstrMessageEvent, cloud: CloudClient, actor: Actor,
        data: dict[str, Any], region: str | None,
    ) -> SaveAccess:
        binding_id = data.get("bindingId")
        target = data.get("region")
        if type(binding_id) is not int or binding_id <= 0 or target not in REGIONS or (region and target != region):
            raise self._proof_required()
        access = await self._private_access(event, cloud, actor, binding_id, target, allow_group=True)
        if not access.snapshot_version or access.stale or not access.matches(data, include_profile=False):
            raise self._proof_required()
        return access

    async def _prepare_deck_reply(
        self, event: AstrMessageEvent, cloud: Any, actor: Actor,
        data: dict[str, Any], region: str | None, script: str,
    ) -> tuple[str, Any]:
        access = await self._deck_access(event, cloud, actor, data, region)
        current_deck = None
        target_region = str(data.get("region") or region or access.region)
        profile_id = getattr(access, "profile_id", "")
        if profile_id:
            # Best-effort: never fail or delay deck delivery if no cached profile bundle exists.
            for key, bundle in reversed(list(self._profile_bundles.items())):
                if len(key) >= 2 and key[0] == target_region and key[1] == profile_id:
                    current_deck = getattr(bundle, "deck", None)
                    if current_deck is not None:
                        break
        if "_deck_reply" in self.__dict__:
            reply = await self._deck_reply(data, script=script)
        else:
            reply = await self._deck_reply(data, script=script, current_deck=current_deck)
        if await self._private_access(event, cloud, actor, access.binding_id, access.region, allow_group=True) != access:
            raise self._proof_required()
        return reply

    async def _deck_reply(
        self, data: dict[str, Any], *, script: str = "simplified", current_deck: Any = None,
    ) -> tuple[str, Any]:
        early = deck_early_text(data)
        if early:
            return "text", early
        region = str(data.get("region") or "tw")
        catalog = await self._deck_catalog(region)
        asset_base = str(self.config.get("asset_base") or DEFAULT_ASSET_BASE)
        width = max(
            720, min(1440, _as_int(self.config.get("deck_render_width"), DECK_WIDTH))
        )
        view = build_deck_view(
            data,
            catalog,
            default_region=region,
            asset_base=asset_base,
            script=script,
        )
        if isinstance(view, dict):
            view["page_width"] = width
            comp = compare_deck_with_save(view, current_deck, catalog)
            if comp is not None:
                view["currentDeckCompare"] = comp
        if self._deck_image_enabled(self.config):
            scale = str(self.config.get("deck_render_scale") or DECK_SCALE).lower()
            if scale not in {"normal", "high", "ultra"}:
                scale = DECK_SCALE
            try:
                path = await self.renderer.render(
                    "deck_result.html",
                    view,
                    width=width,
                    image_type="webp",
                    quality=90,
                    scale=scale,
                    private=True,
                )
                if path:
                    return "image", path
            except Exception as exc:  # noqa: BLE001 - text fallback keeps deck usable
                logger.warning("[bdon] deck render failed; using text")
        return "text", format_deck_text(view)

    async def _handle_effective_score(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        args: str,
    ):
        prefix = _display_prefix(region_prefix)
        tokens = tokenize_args(args)
        if not tokens:
            yield event.plain_result(help_text("effective_score", prefix) or f"用法：{prefix}实效 <歌曲名或ID> [EZ|NM|HD|EX] [技能增幅%]")
            return
        try:
            dataset = await self.manager.get_dataset(region, script)
        except Exception:
            yield event.plain_result(f"{REGIONS[region].label} 歌曲数据暂不可用，请稍后重试。")
            return
        diff_key = ""
        avg_bonus = 1.0
        song_tokens: list[str] = []
        diff_map = {"ez": "easy", "easy": "easy", "nm": "normal", "normal": "normal", "hd": "hard", "hard": "hard", "ex": "expert", "expert": "expert"}
        for tok in tokens:
            low = unicodedata.normalize("NFKC", tok).strip().lower()
            if low in diff_map:
                diff_key = diff_map[low]
                continue
            if low.endswith("%"):
                m_pct = re.fullmatch(r"(\d{1,3}(?:\.\d{1,2})?)%", low)
                if not m_pct:
                    yield event.plain_result(
                        f"技能增幅格式无效，请写 0%~500% 的数字，例如：{prefix}实效 迷星叫 ex 100%"
                    )
                    return
                try:
                    pct = float(m_pct.group(1))
                except ValueError:
                    yield event.plain_result(
                        f"技能增幅格式无效，请写 0%~500% 的数字，例如：{prefix}实效 迷星叫 ex 100%"
                    )
                    return
                if not math.isfinite(pct) or not (0.0 <= pct <= 500.0):
                    yield event.plain_result("技能增幅需在 0%~500% 之间。")
                    return
                avg_bonus = pct / 100.0
                continue
            song_tokens.append(tok)
        song_query = " ".join(song_tokens).strip()
        if not song_query:
            yield event.plain_result(f"请指定歌曲名或 ID，例如：{prefix}实效 迷星叫 ex 100%")
            return
        resolved = await asyncio.to_thread(
            lambda: resolve(
                unique_by_id(dataset.items_for("song")),
                song_query,
                page_size=10,
                kind="song",
                public=True,
            )
        )
        if resolved.mode != "detail" or resolved.item is None:
            if not resolved.items:
                yield event.plain_result(f"没有找到匹配「{song_query}」的歌曲。")
            else:
                lines = [f"找到多首匹配「{song_query}」的歌曲，请使用 #ID 指定："]
                for s in resolved.items[:8]:
                    lines.append(f"· {s.title} (#{s.display_id})")
                yield event.plain_result("\n".join(lines))
            return
        song = resolved.item
        diffs = list(getattr(song, "difficulties", ()) or ())
        if diff_key:
            difficulty = next((d for d in diffs if d.key == diff_key), None)
            if difficulty is None:
                label = {"easy": "EZ", "normal": "NM", "hard": "HD", "expert": "EX"}[diff_key]
                yield event.plain_result(f"「{song.title}」没有 {label} 难度的谱面。")
                return
        else:
            difficulty = next((d for d in reversed(diffs) if d.chart_key), diffs[-1] if diffs else None)
        if difficulty is None:
            yield event.plain_result(f"「{song.title}」暂无可用难度。")
            return
        md_chart = None
        try:
            md_json = await asyncio.wait_for(
                load_music_data_cached_or_refresh(
                    self.data_dir, region, timeout_seconds=10.0
                ),
                timeout=12.0,
            )
        except Exception as exc:  # noqa: BLE001 - chart score fallback follows
            logger.warning(
                "[bdon] music data unavailable for effective score: %s",
                type(exc).__name__,
            )
            md_json = None
        if isinstance(md_json, dict):
            try:
                entries = md_json.get("musics")
                if entries is None:
                    entries = md_json.get("songs")
                if isinstance(entries, dict):
                    m_entry = entries.get(str(song.id))
                elif isinstance(entries, list):
                    m_entry = next(
                        (
                            m
                            for m in entries
                            if isinstance(m, dict) and m.get("id") == song.id
                        ),
                        None,
                    )
                else:
                    m_entry = None
                if isinstance(m_entry, dict):
                    raw_chart = next(
                        (
                            c
                            for c in m_entry.get("charts") or []
                            if isinstance(c, dict)
                            and c.get("difficulty") == difficulty.key
                        ),
                        None,
                    )
                    md_chart = (
                        await asyncio.to_thread(
                            chart_score_factors, md_json, raw_chart, mode="free"
                        )
                        if raw_chart is not None
                        else None
                    )
            except (LookupError, TypeError, ValueError):
                md_chart = None
        score = None
        if md_chart is None and difficulty.chart_key:
            try:
                score = await self._load_chart_score(region, script, difficulty.chart_key, timeout=15)
            except Exception:
                score = None
        effect = await asyncio.to_thread(
            compute_chart_skill_effect,
            music_id=song.id,
            difficulty_key=difficulty.key,
            difficulty_label=difficulty.label,
            level_label=str(difficulty.display_level or difficulty.level),
            score=score,
            music_data_chart=md_chart,
            average_skill_bonus=avg_bonus,
        )
        if effect is None:
            yield event.plain_result(f"「{song.title}」[{difficulty.label}] 谱面数据暂不可用，无法测算实效。")
            return
        yield event.plain_result(format_skill_effect_text(song.title, effect, prefix=prefix))

    # -- catalog extensions / cloud extras / chart efficiency ------------------
    async def _handle_catalog_extension(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        kind: str,
        raw_command: str,
        args: str,
        *,
        account_slot: int | None = None,
    ):
        prefix = _display_prefix(region_prefix)
        if kind in {"card_box", "reward_mining"}:
            actor = actor_from_event(event)
            if actor is None:
                yield event.plain_result("无法识别当前账号，暂不能查询存档。")
                return
            cloud = self._get_cloud_client()
            if cloud is None:
                yield event.plain_result(self._missing_cloud_text())
                return
            preferred_default = self._user_default_regions.get(actor.storage_key, "")
            try:
                binding, cloud_binding_id = await self._resolve_user_binding(
                    event,
                    cloud,
                    region if region_prefix else None,
                    slot=account_slot,
                    preferred_default_region=preferred_default or None,
                )
            except BindingSlotError as exc:
                yield event.plain_result(str(exc))
                return
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            if binding is None or cloud_binding_id is None:
                async for result in self._emit_unbound_prompt(
                    event,
                    f"尚未绑定账号，请先私聊发送「{prefix}绑定」配对存档。",
                    prefix=prefix,
                    actor=actor,
                    cloud=cloud,
                ):
                    yield result
                return
            if binding.region != region:
                if region_prefix:
                    label = (
                        REGIONS[binding.region].label
                        if binding.region in REGIONS
                        else binding.region
                    )
                    yield event.plain_result(
                        f"该存档属于{label}，请发送「{binding.region} {KIND_COMMANDS[kind]}」查询。"
                    )
                    return
                region = binding.region
                script = resolve_region(region)[1]
                try:
                    dataset = await self.manager.get_dataset(region, script)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("[bdon] masterdata unavailable for %s", region)
                    yield event.plain_result(f"{REGIONS[region].label} 数据暂不可用，请稍后重试")
                    return
            try:
                summary, access = await self._get_save_summary(
                    event,
                    actor,
                    cloud,
                    binding,
                    dataset,
                    region,
                    script,
                    cloud_binding_id=cloud_binding_id,
                    allow_group=bool(actor.group),
                )
            except SaveError as exc:
                yield event.plain_result(str(exc))
                return
            except CloudError as exc:
                async for result in self._emit_save_error(event, exc, prefix=prefix, actor=actor):
                    yield result
                return
            except Exception:  # noqa: BLE001
                logger.warning("[bdon] extension save summary unavailable")
                yield event.plain_result("存档数据暂不可用，请稍后重试。")
                return

            if kind == "card_box":
                box = await asyncio.to_thread(
                    _catalog_pages.build_card_box_context, dataset, summary, args
                )
                context = self._base_context(
                    region, script, region_prefix, "我的卡箱",
                    KIND_ACCENTS["card_box"], page_width=LIST_WIDTH,
                )
                context["box"] = box
                try:
                    path = await self.renderer.render(
                        "card_box.html", context, width=LIST_WIDTH,
                        image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                        cache_ttl=0, private=True,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[bdon] card box render failed: %s", type(exc).__name__)
                    path = None
                access_error = await self._catalog_access_error(event, cloud, actor, access, region)
                if access_error is not None:
                    async for result in self._emit_save_error(
                        event, access_error, prefix=prefix, actor=actor
                    ):
                        yield result
                    return
                if path:
                    yield event.image_result(str(path))
                    return
                lines = [
                    f"我的{box['kind_label']}（{box['mode_label']}）"
                    f"{box['total_owned']}/{box['total_catalog']} · 收集率 {box['completion_pct']}%"
                ]
                for entry in box["items"][:20]:
                    card = entry["card"]
                    suffix = (
                        f"特训{entry.get('awake') or 0}·觉醒{entry.get('rank') or 0}"
                        if entry["owned"] and (entry.get("awake") or entry.get("rank"))
                        else ("持有" if entry["owned"] else "未持有")
                    )
                    lines.append(
                        f"· #{card.display_id} {card.title}（{entry.get('sub_name') or ''}）{suffix}"
                    )
                if not box["items"]:
                    lines.append("暂无符合条件的卡牌。")
                yield event.plain_result("\n".join(lines))
                return

            diff_key = ""
            diff_map = {
                "ez": "easy", "easy": "easy", "nm": "normal", "normal": "normal",
                "hd": "hard", "hard": "hard", "ex": "expert", "expert": "expert",
            }
            invalid_tokens: list[str] = []
            for tok in tokenize_args(args):
                low = unicodedata.normalize("NFKC", tok).strip().lower()
                if low in diff_map:
                    diff_key = diff_map[low]
                else:
                    invalid_tokens.append(tok)
            if invalid_tokens:
                yield event.plain_result(
                    f"难度参数无效：{' '.join(invalid_tokens[:4])}；"
                    f"可用 ez / nm / hd / ex，例如：{prefix}歌曲奖励 ex"
                )
                return
            mining = await asyncio.to_thread(
                _catalog_pages.build_reward_mining_context,
                dataset, summary, diff_filter=diff_key
            )
            context = self._base_context(
                region, script, region_prefix, "歌曲奖励",
                KIND_ACCENTS["reward_mining"], page_width=LIST_WIDTH,
            )
            context["mining"] = mining
            try:
                path = await self.renderer.render(
                    "reward_mining.html", context, width=LIST_WIDTH,
                    image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                    cache_ttl=0, private=True,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] reward mining render failed: %s", type(exc).__name__)
                path = None
            access_error = await self._catalog_access_error(event, cloud, actor, access, region)
            if access_error is not None:
                async for result in self._emit_save_error(
                    event, access_error, prefix=prefix, actor=actor
                ):
                    yield result
                return
            if path:
                yield event.image_result(str(path))
                return
            lines = [
                f"歌曲未领奖励测算（{mining['diff_filter']}）",
                f"可挖星石 {mining['remaining_stars']} · 未 Clear {mining['unclear_charts']} · "
                f"未 FC {mining['unfc_charts']} · 未 AP {mining['unap_charts']}",
            ]
            for row in mining["songs"][:15]:
                lines.append(
                    f"· #{row['display_id']} {row['title']} +{row['stars']} 星石 · {row['preview']}"
                )
            if not mining["songs"]:
                lines.append("没有待补的曲目奖励。")
            yield event.plain_result("\n".join(lines))
            return

        if kind == "character_info":
            await asyncio.to_thread(_bdon_aliases.all_aliases)
            query = unicodedata.normalize("NFKC", args or "").strip()
            char, matches = _catalog_pages.resolve_character(dataset, query)
            if char is None and query:
                ql = query.casefold()
                alias_hits = [
                    c
                    for c in (getattr(dataset, "characters", {}) or {}).values()
                    if any(
                        ql == str(a).casefold() or ql in str(a).casefold()
                        for a in _bdon_aliases.character_aliases(c.id)
                    )
                ]
                if len(alias_hits) == 1:
                    char, matches = alias_hits[0], alias_hits
                elif alias_hits:
                    matches = alias_hits
            if char is None:
                if not query:
                    playable = matches[:24]
                    lines = [f"用法：{prefix}查角色 <角色名、别名或ID>"]
                    if playable:
                        lines.append(
                            "可用角色："
                            + "、".join(
                                f"{c.short_name or c.name}(#{c.id})" for c in playable
                            )
                        )
                    yield event.plain_result("\n".join(lines))
                    return
                if matches:
                    lines = [
                        f"找到 {len(matches)} 位匹配「{query}」的角色，请使用更精确的名字或 #ID："
                    ]
                    for c in matches[:12]:
                        lines.append(
                            f"· {c.name}（{c.short_name}） #{c.id} · {c.band_name}"
                        )
                    yield event.plain_result("\n".join(lines))
                    return
                yield event.plain_result(f"没有找到匹配「{query}」的角色。")
                return
            summary = None
            access = None
            save_note = ""
            actor = actor_from_event(event)
            cloud = self._get_cloud_client()
            if actor is not None and cloud is not None:
                try:
                    preferred_default = self._user_default_regions.get(actor.storage_key, "")
                    binding, cloud_binding_id = await self._resolve_user_binding(
                        event,
                        cloud,
                        region if region_prefix else None,
                        preferred_default_region=preferred_default or None,
                    )
                    if (
                        binding is not None
                        and cloud_binding_id is not None
                        and binding.region == region
                    ):
                        summary, access = await self._get_save_summary(
                            event,
                            actor,
                            cloud,
                            binding,
                            dataset,
                            region,
                            script,
                            cloud_binding_id=cloud_binding_id,
                            allow_group=bool(actor.group),
                        )
                except (CloudError, ProfileError) as exc:
                    summary = None
                    access = None
                    save_note = self._save_profile_error_text(exc)
                except Exception as exc:  # noqa: BLE001 - rank is optional, but say so
                    logger.warning(
                        "[bdon] character save summary unavailable: %s",
                        type(exc).__name__,
                    )
                    summary = None
                    access = None
                    save_note = "存档进度暂不可用，请稍后重试。"
            aliases = _bdon_aliases.character_aliases(char.id)
            detail = await asyncio.to_thread(
                _catalog_pages.build_character_detail_context,
                dataset, char, summary=summary, aliases=aliases, save_note=save_note
            )
            context = self._base_context(
                region, script, region_prefix, f"角色 · {char.name}",
                KIND_ACCENTS["character_info"], page_width=LIST_WIDTH,
            )
            context["detail"] = detail
            try:
                path = await self.renderer.render(
                    "character_detail.html", context, width=LIST_WIDTH,
                    image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                    **({"cache_ttl": 0, "private": True} if access is not None else {}),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] character detail render failed: %s", type(exc).__name__)
                path = None
            if access is not None and actor is not None and cloud is not None:
                access_error = await self._catalog_access_error(event, cloud, actor, access, region)
                if access_error is not None:
                    async for result in self._emit_save_error(
                        event, access_error, prefix=prefix, actor=actor
                    ):
                        yield result
                    return
            if path:
                yield event.image_result(str(path))
                return
            lines = [f"{char.name}（{char.short_name}） #{char.id}"]
            for key, value in detail["facts"]:
                lines.append(f"· {key}：{value}")
            if detail["aliases"]:
                lines.append("别名：" + " · ".join(detail["aliases"]))
            if detail["cards"]:
                lines.append(
                    "代表卡牌："
                    + " / ".join(f"#{c.display_id} {c.title}" for c in detail["cards"][:6])
                )
            if detail.get("save_note"):
                lines.append(f"存档提示：{detail['save_note']}")
            yield event.plain_result("\n".join(lines))
            return

        if kind == "birthday":
            bday = await asyncio.to_thread(
                _catalog_pages.build_birthday_context, region, dataset
            )
            context = self._base_context(
                region, script, region_prefix, "角色生日日历",
                KIND_ACCENTS["birthday"], page_width=LIST_WIDTH,
            )
            context["bday"] = bday
            try:
                path = await self.renderer.render(
                    "birthday.html", context, width=LIST_WIDTH,
                    image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] birthday render failed: %s", type(exc).__name__)
                path = None
            if path:
                yield event.image_result(str(path))
                return
            lines = [f"角色生日日历 · 今天 {bday['today_label']}"]
            for row in bday["rows"][:20]:
                lines.append(
                    f"· {row['char'].name}（{row['char'].band_name}） {row['date_label']} · {row['days_label']}"
                )
            if not bday["rows"]:
                lines.append("暂无角色生日数据。")
            yield event.plain_result("\n".join(lines))
            return

        if kind == "schedule":
            sched = await asyncio.to_thread(
                _catalog_pages.build_schedule_context, region, dataset
            )
            context = self._base_context(
                region, script, region_prefix, "近期日程总览",
                KIND_ACCENTS["schedule"], page_width=LIST_WIDTH,
            )
            context["sched"] = sched
            try:
                path = await self.renderer.render(
                    "schedule.html", context, width=LIST_WIDTH,
                    image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] schedule render failed: %s", type(exc).__name__)
                path = None
            if path:
                yield event.image_result(str(path))
                return
            lines = [f"近期日程总览 · {sched['now_label']}"]
            for ev in sched["events"]:
                lines.append(f"· [活动] #{ev['id']} {ev['title']} · {ev['status_label']} {ev['period']}")
            for g in sched["gachas"]:
                lines.append(f"· [招募] #{g['id']} {g['title']} · {g['status_label']} {g['period']}")
            for row in sched["birthdays"]:
                lines.append(f"· [生日] {row['char'].name} {row['date_label']} · {row['days_label']}")
            yield event.plain_result("\n".join(lines))
            return

        if kind == "band_items":
            tables = await self._catalog_tables(
                region,
                (
                    "MasterBandItem",
                    "MasterBandItemLevel",
                    "MasterBandItemSkillEffect",
                    "MasterText",
                ),
            )
            bi = await asyncio.to_thread(
                _catalog_pages.build_band_items_context,
                self.manager, region, script, dataset, args, tables=tables
            )
            context = self._base_context(
                region, script, region_prefix, "乐队道具图鉴",
                KIND_ACCENTS["band_items"], page_width=LIST_WIDTH,
            )
            context["bi"] = bi
            try:
                path = await self.renderer.render(
                    "band_items.html", context, width=LIST_WIDTH,
                    image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] band items render failed: %s", type(exc).__name__)
                path = None
            if path:
                yield event.image_result(str(path))
                return
            lines = [f"乐队道具图鉴（共 {bi['total']} 项）"]
            for item in bi["items"][:20]:
                lines.append(
                    f"· {item['name']} [{item['band_name']}] 最高 Lv.{item['max_level']}"
                    + (f" · {item['effect_label']}" if item.get("effect_label") else "")
                )
            if not bi["items"]:
                lines.append("暂无乐队道具数据。")
            yield event.plain_result("\n".join(lines))
            return

        if kind == "exchange":
            tables = await self._catalog_tables(
                region,
                (
                    "MasterExchange",
                    "MasterExchangeProduct",
                    "MasterItem",
                    "MasterText",
                ),
            )
            ex = await asyncio.to_thread(
                _catalog_pages.build_exchange_context,
                self.manager, region, script, args, tables=tables
            )
            context = self._base_context(
                region, script, region_prefix, "兑换所与道具",
                KIND_ACCENTS["exchange"], page_width=LIST_WIDTH,
            )
            context["ex"] = ex
            try:
                path = await self.renderer.render(
                    "exchange_list.html", context, width=LIST_WIDTH,
                    image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] exchange render failed: %s", type(exc).__name__)
                path = None
            if path:
                yield event.image_result(str(path))
                return
            lines = [f"兑换所与道具（共 {ex['shop_total']} 个商店）"]
            for shop in ex["shops"]:
                lines.append(f"· {shop['name']}（{shop['currency']}）")
                for product in shop["products"][:6]:
                    lines.append(
                        f"  - {product['name']} · {product['cost']} · {product['limit_text']}"
                    )
            for item in ex["items"][:10]:
                lines.append(f"· 道具 #{item['id']} {item['name']}")
            if not ex["shops"] and not ex["items"]:
                lines.append("暂无数据。")
            yield event.plain_result("\n".join(lines))
            return

        if kind == "degree":
            tables = await self._catalog_tables(
                region, ("MasterDegree", "MasterText")
            )
            deg = await asyncio.to_thread(
                _catalog_pages.build_degree_context,
                self.manager, region, script, dataset, args, tables=tables
            )
            context = self._base_context(
                region, script, region_prefix, "称号图鉴",
                KIND_ACCENTS["degree"], page_width=LIST_WIDTH,
            )
            context["deg"] = deg
            try:
                path = await self.renderer.render(
                    "degree_list.html", context, width=LIST_WIDTH,
                    image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] degree render failed: %s", type(exc).__name__)
                path = None
            if path:
                yield event.image_result(str(path))
                return
            lines = [f"称号图鉴（共 {deg['total']} 枚）"]
            for d in deg["degrees"][:24]:
                lines.append(
                    f"· #{d['id']} {d['name']}"
                    + (f" · {d['characters']}" if d["characters"] else "")
                )
            if not deg["degrees"]:
                lines.append("暂无称号数据。")
            yield event.plain_result("\n".join(lines))
            return

        if kind == "aliases":
            store = _bdon_aliases.get_community_store() or self.alias_store
            # Load shipped/community alias files off the event loop before the
            # synchronous lookup helpers run below.
            await asyncio.to_thread(_bdon_aliases.all_aliases)
            trans = str.maketrans({
                "別": "别", "審": "审", "過": "过", "刪": "删",
                "認": "认", "證": "证", "號": "号", "編": "编",
            })
            cmd = unicodedata.normalize("NFKC", raw_command or "").strip().lower().translate(trans)
            is_admin = False
            try:
                is_admin = bool(event.is_admin())
            except Exception:  # noqa: BLE001
                is_admin = False
            actor = actor_from_event(event)
            submitter = actor.storage_key if actor is not None else ""

            def resolve_song_target(text: str):
                q = unicodedata.normalize("NFKC", text or "").strip()
                if not q:
                    return None, []
                songs = unique_by_id(dataset.items_for("song"))
                norm = q.lstrip("#＃")
                if norm.isdecimal():
                    exact = next(
                        (
                            s
                            for s in songs
                            if str(s.id) == norm
                            or str(getattr(s, "display_id", "")) == norm
                        ),
                        None,
                    )
                    if exact is not None:
                        return exact, [exact]
                resolved = resolve(songs, q, page_size=10, kind="song", public=True)
                if resolved.mode == "detail" and resolved.item is not None:
                    return resolved.item, [resolved.item]
                return None, list(resolved.items)

            def resolve_char_target(text: str):
                q = unicodedata.normalize("NFKC", text or "").strip()
                if not q:
                    return None, []
                char, matches = _catalog_pages.resolve_character(dataset, q)
                if char is None:
                    ql = q.casefold()
                    hits = [
                        c
                        for c in (getattr(dataset, "characters", {}) or {}).values()
                        if any(
                            ql == str(a).casefold() or ql in str(a).casefold()
                            for a in _bdon_aliases.character_aliases(c.id)
                        )
                    ]
                    if len(hits) == 1:
                        return hits[0], hits
                    if hits:
                        matches = hits
                return char, matches

            def split_target_alias(raw: str) -> tuple[str, str] | None:
                text = (raw or "").strip()
                parts = text.rsplit(None, 1)
                if len(parts) != 2:
                    return None
                target, alias = parts[0].strip(), parts[1].strip()
                if not target or not alias:
                    return None
                return target, alias

            usage = (
                f"用法：{prefix}歌曲别名 <歌> / {prefix}角色别名 <角色>\n"
                f"· {prefix}添加歌曲别名 <歌> <别名> / {prefix}添加角色别名 <角色> <别名>\n"
                f"· 管理员：{prefix}待审核别名 · {prefix}同意别名 <编号> · {prefix}拒绝别名 <编号> · "
                f"{prefix}删除歌曲别名 <歌> <别名>"
            )

            if cmd in {"歌曲别名", "查歌曲别名", "曲名别名"}:
                if not (args or "").strip():
                    yield event.plain_result(usage)
                    return
                song, matches = await asyncio.to_thread(resolve_song_target, args)
                if song is None:
                    if matches:
                        lines = [f"找到多首匹配「{args}」的歌曲，请使用更精确的名字或 #ID："]
                        for s in matches[:10]:
                            lines.append(f"· {s.title} (#{s.display_id})")
                        yield event.plain_result("\n".join(lines))
                    else:
                        yield event.plain_result(f"没有找到匹配「{args}」的歌曲。")
                    return
                aliases = _bdon_aliases.song_aliases(song.id)
                lines = [f"「{song.title}」#{song.display_id} 的别名："]
                lines.append(" · ".join(aliases) if aliases else "暂无别名。")
                yield event.plain_result("\n".join(lines))
                return

            if cmd in {"角色别名", "查角色别名"}:
                if not (args or "").strip():
                    yield event.plain_result(usage)
                    return
                char, matches = await asyncio.to_thread(resolve_char_target, args)
                if char is None:
                    if matches:
                        lines = [f"找到 {len(matches)} 位匹配「{args}」的角色："]
                        for c in matches[:10]:
                            lines.append(f"· {c.name}（{c.short_name}） #{c.id}")
                        yield event.plain_result("\n".join(lines))
                    else:
                        yield event.plain_result(f"没有找到匹配「{args}」的角色。")
                    return
                aliases = _bdon_aliases.character_aliases(char.id)
                lines = [f"「{char.name}」#{char.id} 的别名："]
                lines.append(" · ".join(aliases) if aliases else "暂无别名。")
                yield event.plain_result("\n".join(lines))
                return

            if cmd in {"添加歌曲别名", "添加角色别名"}:
                is_song = "歌曲" in cmd or "曲名" in cmd
                parsed = split_target_alias(args)
                if parsed is None:
                    yield event.plain_result(usage)
                    return
                target_text, alias = parsed
                target_resolver = resolve_song_target if is_song else resolve_char_target
                target, matches = await asyncio.to_thread(target_resolver, target_text)
                if target is None:
                    if matches:
                        lines = [f"找到多首匹配「{target_text}」的目标，请使用更精确的名字或 #ID："]
                        for item in matches[:10]:
                            lines.append(
                                f"· {getattr(item, 'title', getattr(item, 'name', ''))} "
                                f"#{getattr(item, 'display_id', item.id)}"
                            )
                        yield event.plain_result("\n".join(lines))
                    else:
                        yield event.plain_result(f"没有找到匹配「{target_text}」的目标。")
                    return
                kind_name = "song" if is_song else "character"
                display = (
                    getattr(target, "title", "")
                    if is_song
                    else getattr(target, "name", "")
                ) or f"#{target.id}"
                target_id = coerce_int(getattr(target, "id", 0), 0)
                if is_admin:
                    try:
                        ok = await asyncio.to_thread(
                            store.add_alias, kind_name, target_id, alias
                        )
                    except (OSError, UnicodeError) as exc:
                        logger.warning("[bdon] alias store save failed: %s", type(exc).__name__)
                        yield event.plain_result("别名保存失败，请稍后重试。")
                        return
                    if ok:
                        _bdon_aliases.clear_cache(drop_store=False)
                        yield event.plain_result(f"已为「{display}」添加别名「{alias}」。")
                    else:
                        yield event.plain_result(
                            f"无法添加「{alias}」：可能已存在或别名数量已达上限。"
                        )
                else:
                    try:
                        ok, reason, pid = await asyncio.to_thread(
                            store.submit_pending,
                            kind_name, target_id, display, alias, submitter,
                        )
                    except (OSError, UnicodeError) as exc:
                        logger.warning("[bdon] alias store save failed: %s", type(exc).__name__)
                        yield event.plain_result("别名保存失败，请稍后重试。")
                        return
                    if ok:
                        yield event.plain_result(
                            f"已提交别名「{alias}」（编号 #{pid}），等待管理员审核。"
                        )
                    else:
                        yield event.plain_result(f"投稿失败：{reason}")
                return

            if cmd in {"删除歌曲别名", "删除角色别名"}:
                if not is_admin:
                    yield event.plain_result("只有管理员可以删除别名。")
                    return
                is_song = "歌曲" in cmd or "曲名" in cmd
                parsed = split_target_alias(args)
                if parsed is None:
                    yield event.plain_result(usage)
                    return
                target_text, alias = parsed
                target_resolver = resolve_song_target if is_song else resolve_char_target
                target, _matches = await asyncio.to_thread(target_resolver, target_text)
                if target is None:
                    yield event.plain_result(f"没有找到匹配「{target_text}」的目标。")
                    return
                kind_name = "song" if is_song else "character"
                display = (
                    getattr(target, "title", "")
                    if is_song
                    else getattr(target, "name", "")
                ) or f"#{target.id}"
                try:
                    removed = await asyncio.to_thread(
                        store.remove_alias,
                        kind_name,
                        coerce_int(getattr(target, "id", 0), 0),
                        alias,
                    )
                except (OSError, UnicodeError) as exc:
                    logger.warning("[bdon] alias store save failed: %s", type(exc).__name__)
                    yield event.plain_result("别名保存失败，请稍后重试。")
                    return
                if removed:
                    _bdon_aliases.clear_cache(drop_store=False)
                    yield event.plain_result(f"已删除「{display}」的别名「{alias}」。")
                else:
                    yield event.plain_result(f"「{display}」没有别名「{alias}」。")
                return

            if cmd == "待审核别名":
                if not is_admin:
                    yield event.plain_result("只有管理员可以查看待审核别名。")
                    return
                try:
                    rows = await asyncio.to_thread(store.list_pending)
                except (OSError, UnicodeError) as exc:
                    logger.warning("[bdon] alias store read failed: %s", type(exc).__name__)
                    yield event.plain_result("别名保存失败，请稍后重试。")
                    return
                if not rows:
                    yield event.plain_result("没有待审核的别名。")
                    return
                lines = [f"待审核别名（共 {len(rows)} 条）："]
                for row in rows:
                    kind_label = "歌曲" if row.get("kind") == "song" else "角色"
                    lines.append(
                        f"#{row.get('id')} [{kind_label}] {row.get('target_name')} → "
                        f"{row.get('alias')}（{row.get('submitter', '')} · {row.get('created_at', '')}）"
                    )
                yield event.plain_result("\n".join(lines))
                return

            if cmd in {"同意别名", "通过别名", "拒绝别名"}:
                if not is_admin:
                    yield event.plain_result("只有管理员可以审核别名。")
                    return
                raw_id = (args or "").strip().lstrip("#＃")
                pending_id = parse_digits(raw_id, max_digits=19) if raw_id.isdecimal() else None
                if pending_id is None or pending_id <= 0:
                    yield event.plain_result(usage)
                    return
                if cmd == "拒绝别名":
                    try:
                        row = await asyncio.to_thread(store.reject_pending, pending_id)
                    except (OSError, UnicodeError) as exc:
                        logger.warning("[bdon] alias store save failed: %s", type(exc).__name__)
                        yield event.plain_result("别名保存失败，请稍后重试。")
                        return
                    if row is None:
                        yield event.plain_result(f"没有找到编号 #{pending_id} 的待审核别名。")
                        return
                    yield event.plain_result(
                        f"已拒绝 #{pending_id}：{row.get('target_name')} → {row.get('alias')}。"
                    )
                    return
                try:
                    row = await asyncio.to_thread(store.approve_pending, pending_id)
                except (OSError, UnicodeError) as exc:
                    logger.warning("[bdon] alias store save failed: %s", type(exc).__name__)
                    yield event.plain_result("别名保存失败，请稍后重试。")
                    return
                if row is None:
                    yield event.plain_result(
                        f"#{pending_id} 无法通过：编号不存在，或目标别名已达上限 {store.MAX_PER_TARGET} 条。"
                    )
                    return
                _bdon_aliases.clear_cache(drop_store=False)
                yield event.plain_result(
                    f"已通过 #{pending_id}：{row.get('target_name')} → {row.get('alias')}。"
                )
                return

            yield event.plain_result(usage)
            return

        yield event.plain_result(f"暂不支持该查询：{kind}")

    async def _handle_extended_cloud_feature(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        kind: str,
        args: str,
    ):
        prefix = _display_prefix(region_prefix)
        cloud = self._get_cloud_client()
        if cloud is None:
            yield event.plain_result(self._missing_cloud_text())
            return

        if kind == "circle":
            query = unicodedata.normalize("NFKC", args or "").strip()
            if not query:
                yield event.plain_result(f"用法：{prefix}查社团 <社团ID 或 社团名称>")
                return
            numeric = query.lstrip("#＃")
            is_search = not numeric.isdecimal()
            if not is_search and parse_digits(numeric, max_digits=19) is None:
                yield event.plain_result("社团 ID 必须是有效的正整数。")
                return
            if is_search and (
                len(query) > 100
                or query in {".", ".."}
                or "/" in query
                or "\r" in query
                or "\n" in query
            ):
                yield event.plain_result(
                    "社团名称无效：最多 100 个字符，不能为单独的点，也不能包含 / 或换行；可改用社团 ID 查询。"
                )
                return
            try:
                if is_search:
                    payload = await cloud.circle_search(region, query)
                else:
                    payload = await cloud.circle(region, numeric)
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            if not is_search and not payload:
                yield event.plain_result(f"没有找到社团 #{numeric}。")
                return
            view = await asyncio.to_thread(
                _catalog_pages.build_circle_context,
                region, payload, query, is_search=is_search
            )
            context = self._base_context(
                region, script, region_prefix, "社团查询",
                KIND_ACCENTS["circle"], page_width=LIST_WIDTH,
            )
            context["club"] = view
            try:
                path = await self.renderer.render(
                    "circle.html", context, width=LIST_WIDTH,
                    image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] circle render failed: %s", type(exc).__name__)
                path = None
            if path:
                yield event.image_result(str(path))
                return
            yield event.plain_result(_catalog_pages.format_circle_text(view))
            return

        if kind == "arena_deck_trend":
            tokens = tokenize_args(args)
            season_id: int | None = None
            song_tokens: list[str] = []
            for tok in tokens:
                norm = unicodedata.normalize("NFKC", tok).strip()
                match = re.fullmatch(r"(?:s|season=|赛季|賽季)(\d+)", norm, re.IGNORECASE)
                if match:
                    season_id = parse_digits(match.group(1), max_digits=19)
                    if season_id is None or season_id <= 0:
                        yield event.plain_result("赛季编号必须是正整数。")
                        return
                    continue
                song_tokens.append(norm)
            song_query = " ".join(song_tokens).strip()
            if not song_query:
                yield event.plain_result(f"用法：{prefix}激奏配队 <歌曲名或ID> [S赛季]")
                return
            try:
                dataset = await self.manager.get_dataset(region, script)
            except Exception as exc:  # noqa: BLE001
                logger.exception("[bdon] masterdata unavailable for %s", region)
                yield event.plain_result(f"{REGIONS[region].label} 数据暂不可用，请稍后重试")
                return
            songs = await asyncio.to_thread(lambda: unique_by_id(dataset.songs))
            numeric = song_query.lstrip("#＃")
            song = None
            if numeric.isdecimal():
                song = await asyncio.to_thread(
                    lambda: next(
                        (
                            s
                            for s in songs
                            if str(s.id) == numeric
                            or str(getattr(s, "display_id", "")) == numeric
                        ),
                        None,
                    )
                )
                if song is None:
                    yield event.plain_result(f"没有找到 ID 为 {song_query} 的歌曲。")
                    return
            else:
                resolved = await asyncio.to_thread(
                    resolve, songs, song_query, kind="song", public=True
                )
                if resolved.mode != "detail" or resolved.item is None:
                    if not resolved.total:
                        yield event.plain_result(f"没有找到匹配「{resolved.query}」的歌曲。")
                        return
                    lines = [f"找到多首匹配「{resolved.query}」的歌曲，请使用 #ID 指定："]
                    for item in resolved.items[:8]:
                        lines.append(f"· {item.title} (#{item.display_id})")
                    yield event.plain_result("\n".join(lines))
                    return
                song = resolved.item
            if season_id is None:
                try:
                    seasons = await asyncio.to_thread(
                        self.manager.read_table, region, "MasterArenaSeason"
                    )
                    season_id = current_arena_season(
                        seasons, timezone_name=REGIONS[region].timezone
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[bdon] ArenaSeason unavailable: %s", type(exc).__name__)
                    season_id = None
                if season_id is None:
                    yield event.plain_result(
                        f"{REGIONS[region].label}没有可用的当前激奏赛季；请指定 S<赛季>，"
                        f"例如：{prefix}激奏配队 {song.title} S2。"
                    )
                    return
            try:
                payload = await cloud.arena_deck_trend(region, season_id, int(song.id))
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            trend = await asyncio.to_thread(
                _catalog_pages.build_arena_deck_trend_context,
                region, season_id, song, dataset, payload
            )
            context = self._base_context(
                region, script, region_prefix, "激奏配队趋势",
                KIND_ACCENTS["arena_deck_trend"], page_width=LIST_WIDTH,
            )
            context["trend"] = trend
            try:
                path = await self.renderer.render(
                    "arena_deck_trend.html", context, width=LIST_WIDTH,
                    image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] arena deck trend render failed: %s", type(exc).__name__)
                path = None
            if path:
                yield event.image_result(str(path))
                return
            yield event.plain_result(_catalog_pages.format_arena_deck_trend_text(trend))
            return

        yield event.plain_result(f"暂不支持该查询：{kind}")

    async def _handle_song_efficiency(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        args: str,
    ):
        prefix = _display_prefix(region_prefix)
        tokens = tokenize_args(args)
        mode = "free"
        sort_by = "efficiency"
        diff_map = {
            "ez": "easy", "easy": "easy", "nm": "normal", "normal": "normal",
            "hd": "hard", "hard": "hard", "ex": "expert", "expert": "expert",
        }
        difficulty_filter = ""
        min_level: float | None = None
        max_level: float | None = None
        unknown: list[str] = []
        for tok in tokens:
            norm = unicodedata.normalize("NFKC", tok).strip().lower()
            if norm in {"自由", "free", "普通", "自由live"}:
                mode = "free"
                continue
            if norm in {"激奏", "battle", "激奏live"}:
                mode = "battle"
                continue
            if norm in {"效率", "efficiency", "单位时间", "单位时间效率"}:
                sort_by = "efficiency"
                continue
            if norm in {"得分", "score", "期望得分"}:
                sort_by = "score"
                continue
            if norm in {"pt", "活动pt", "pt收益"}:
                sort_by = "pt"
                continue
            if norm in {"短", "短曲", "short", "最短", "时长"}:
                sort_by = "short"
                continue
            diff_ge = re.fullmatch(
                r"(ez|nm|hd|ex|easy|normal|hard|expert)\s*(?:>=|≥)\s*(\d+(?:\.\d+)?)",
                norm,
            )
            if diff_ge:
                difficulty_filter = diff_map[diff_ge.group(1)]
                min_level = float(diff_ge.group(2))
                continue
            range_match = re.fullmatch(
                r"(?:lv\.?|等级)?\s*(\d+(?:\.\d+)?)\s*[-~～]\s*(\d+(?:\.\d+)?)",
                norm,
            )
            if range_match:
                min_level = float(range_match.group(1))
                max_level = float(range_match.group(2))
                continue
            ge_match = re.fullmatch(
                r"(?:lv\.?|等级)?\s*(?:>=|≥)\s*(\d+(?:\.\d+)?)", norm
            )
            if ge_match:
                min_level = float(ge_match.group(1))
                continue
            le_match = re.fullmatch(
                r"(?:lv\.?|等级)?\s*(?:<=|≤)\s*(\d+(?:\.\d+)?)", norm
            )
            if le_match:
                max_level = float(le_match.group(1))
                continue
            eq_match = re.fullmatch(r"(?:lv\.?|等级)?\s*(\d+(?:\.\d+)?)", norm)
            if eq_match:
                min_level = max_level = float(eq_match.group(1))
                continue
            if norm in diff_map:
                difficulty_filter = diff_map[norm]
                continue
            unknown.append(tok)
        if unknown:
            yield event.plain_result(
                f"无法识别参数「{' '.join(unknown)}」。\n"
                f"用法：{prefix}歌曲排行 [自由|激奏] [效率|得分|PT|短曲] [EZ|NM|HD|EX] [lv>=27|26-28]"
            )
            return
        try:
            dataset = await self.manager.get_dataset(region, script)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[bdon] masterdata unavailable for %s", region)
            yield event.plain_result(f"{REGIONS[region].label} 数据暂不可用，请稍后重试")
            return
        try:
            music_data = await load_music_data(self.data_dir, region)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bdon] music-data unavailable: %s", type(exc).__name__)
            yield event.plain_result("谱面系数数据暂不可用，请稍后重试。")
            return
        rows = await asyncio.to_thread(
            rank_charts_from_music_data,
            music_data,
            mode=mode,
            sort_by=sort_by,
            difficulty_filter=difficulty_filter,
            min_level=min_level,
            max_level=max_level,
            limit=25,
        )

        def attach_song_titles() -> None:
            songs_by_id = {
                coerce_int(getattr(song, "id", 0), 0): song
                for song in getattr(dataset, "songs", [])
            }
            for row in rows:
                song = songs_by_id.get(coerce_int(row.get("music_id"), 0))
                if song is not None and getattr(song, "title", ""):
                    row["title"] = str(song.title)

        await asyncio.to_thread(attach_song_titles)
        filter_parts: list[str] = []
        if difficulty_filter:
            filter_parts.append(
                {"easy": "EZ", "normal": "NM", "hard": "HD", "expert": "EX"}.get(
                    difficulty_filter, difficulty_filter.upper()
                )
            )
        if min_level is not None or max_level is not None:
            if min_level is not None and min_level == max_level:
                filter_parts.append(f"Lv.{min_level:g}")
            else:
                lo = f"{min_level:g}" if min_level is not None else ""
                hi = f"{max_level:g}" if max_level is not None else ""
                if lo and hi:
                    filter_parts.append(f"Lv.{lo}-{hi}")
                elif lo:
                    filter_parts.append(f"Lv.>={lo}")
                else:
                    filter_parts.append(f"Lv.<={hi}")
        filter_label = " · ".join(filter_parts) or "全部难度"
        if not rows:
            yield event.plain_result(f"没有符合条件（{filter_label}）的谱面数据。")
            return
        eff = await asyncio.to_thread(
            _catalog_pages.build_song_efficiency_context,
            region, dataset, rows, mode=mode, sort_by=sort_by, filter_label=filter_label
        )
        context = self._base_context(
            region, script, region_prefix, "曲目效率排行榜",
            KIND_ACCENTS["song_efficiency"], page_width=LIST_WIDTH,
        )
        context["eff"] = eff
        try:
            path = await self.renderer.render(
                "song_efficiency.html", context, width=LIST_WIDTH,
                image_type="jpeg", quality=LIST_JPEG_QUALITY, scale=LIST_SCALE,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bdon] song efficiency render failed: %s", type(exc).__name__)
            path = None
        if path:
            yield event.image_result(str(path))
            return
        lines = [
            f"曲目效率排行榜 · {REGIONS[region].label} · {eff['mode_label']} · "
            f"{eff['sort_label']} · {filter_label}"
        ]
        for row in eff["rows"][:15]:
            lines.append(
                f"{row['rank']}. #{row['display_id']} {row['title']} "
                f"[{row['difficulty_label']} Lv.{row['level_label']}] "
                f"效率 {row['efficiency']} · 指数 {row['score_index']}% · {row['duration']}s"
            )
        yield event.plain_result("\n".join(lines))

    def _deck_history_scope(self, actor: Actor, cloud: CloudClient) -> str:
        base = str(getattr(cloud, "base", None) or self.config.get("cloud_base") or "").strip().rstrip("/")
        return hashlib.sha256(f"{base}\0{actor.storage_key}".encode("utf-8")).hexdigest()

    async def _handle_deck_command(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        kind: str,
        args: str,
        *,
        account_slot: int | None = None,
    ):
        actor = actor_from_event(event)
        prefix = _display_prefix(region_prefix)
        if kind == "deck_guide":
            yield event.plain_result(DECK_GUIDE_TEXT.replace("{prefix}", prefix))
            return
        if kind not in {"deck_songs", "deck_events"} and (
            actor is None or not (actor.private or actor.group)
        ):
            yield event.plain_result(
                "请在私聊或群聊中使用组卡。"
            )
            return
        cloud = self._get_cloud_client()
        if cloud is None:
            yield event.plain_result(self._missing_cloud_text())
            return

        job_created = False
        try:
            if kind == "deck_result":
                job_id = self._first_arg(args)
                explicit_job = bool(job_id)
                if explicit_job and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job_id):
                    yield event.plain_result(
                        "任务 ID 格式无效；请发送「组卡结果」查看最近任务，或重新组卡。"
                    )
                    return
                requested = region if region_prefix else None
                if not job_id:
                    scope = self._deck_history_scope(actor, cloud)
                    latest = await self.deck_history.latest(scope, requested)
                    if latest is None:
                        yield event.plain_result(
                            f"没有最近任务；先发送「{prefix}组卡 迷星叫」组卡。"
                        )
                        return
                    requested, job_id = latest
                try:
                    data = await cloud.get_deck_job(job_id, actor=actor, region=requested)
                except CloudError as exc:
                    # Backend intentionally maps missing/expired/other-sender
                    # jobs and stale snapshots to 403 proof_required rather
                    # than exposing existence; do not mislabel that as an
                    # incomplete MoeNotes pairing for deck lookups.
                    if exc.not_found or exc.code == "proof_required":
                        if not explicit_job:
                            yield event.plain_result(
                                f"最近任务已过期或存档状态已变化，请重新组卡：{prefix}组卡 迷星叫。"
                            )
                        else:
                            yield event.plain_result(
                                "没有找到该任务，或任务已过期/存档状态已变化；请重新组卡。"
                            )
                        return
                    raise
                if data.get("id") != job_id:
                    raise self._proof_required()
                job_created = True
                reply_region = str(data.get("region") or requested or region)
                reply_script = script if reply_region == region else resolve_region(reply_region)[1]
                reply_kind, payload = await self._prepare_deck_reply(event, cloud, actor, data, requested, reply_script)
                if str(data.get("status") or "") in {"queued", "running"}:
                    self._start_deck_watcher(event, actor, cloud, job_id, reply_region, reply_script)
                if reply_kind == "image":
                    yield event.image_result(str(payload))
                else:
                    yield event.plain_result(payload)
                return

            if kind == "deck_songs":
                catalog = await self._deck_catalog(region)
                songs = sorted(
                    (catalog.get("_musics") or {}).values(),
                    key=lambda item: coerce_int(item.get("id"), 0),
                )
                if not songs:
                    yield event.plain_result(
                        "组卡歌曲暂不可用，请稍后重试。"
                    )
                    return
                keyword = " ".join(tokenize_args(args)).strip()
                matched = find_deck_songs(catalog, keyword) if keyword else songs
                if not matched:
                    yield event.plain_result(f"没有找到包含「{keyword}」的歌曲。")
                    return
                matched.sort(key=lambda item: coerce_int(item.get("id"), 0))
                lines = [f"{REGIONS[region].label} 组卡歌曲（{len(matched)} 首）"]
                for song in matched[:15]:
                    title = pick_deck_name(song.get("title")) or f"#{song.get('id')}"
                    phonetic = pick_deck_name(song.get("phonetic"))
                    difficulties = "/".join(
                        {"easy": "EZ", "normal": "NM", "hard": "HD", "expert": "EX"}.get(
                            str(value), str(value)
                        )
                        for value in song.get("difficulties") or []
                    )
                    band_name = ""
                    band_ids = song.get("bandIds")
                    if isinstance(band_ids, list) and band_ids:
                        band = (catalog.get("_bands") or {}).get(band_ids[0]) or {}
                        band_name = pick_deck_name(band.get("name"))
                    tags = [
                        part
                        for part in (
                            f"[{difficulties}]" if difficulties else "",
                            band_name,
                            "LUCK" if song.get("hasLuck") is True else "",
                        )
                        if part
                    ]
                    suffix = f"  {phonetic}" if phonetic and phonetic != title else ""
                    tag_text = f"  {' · '.join(tags)}" if tags else ""
                    lines.append(f"{song.get('id')}  {title}{suffix}{tag_text}")
                if len(matched) > 15:
                    lines.append(f"…… 还有 {len(matched) - 15} 首，请输入更具体的关键词")
                else:
                    lines.append("用歌曲 ID 或标题指定；「组卡歌曲 <关键词>」可筛选。")
                lines.append("组卡：组卡 [活动] [歌曲] [难度] [目标/场地] [条件]")
                yield event.plain_result("\n".join(lines))
                return

            if kind == "deck_events":
                catalog = await self._deck_catalog(region)
                raw_events = catalog.get("events")
                events = [
                    item for item in raw_events if isinstance(item, dict)
                ] if isinstance(raw_events, list) else []
                if not events:
                    yield event.plain_result(
                        "组卡活动暂不可用，请稍后重试。"
                    )
                    return
                event_names: dict[int, str] = {}
                current_id = None
                if self.manager.has_required_data(region):
                    try:
                        calendar = await self._load_event_calendar(region, script)
                    except EventSelectorError:
                        calendar = []
                    for calendar_event in calendar or []:
                        event_key = getattr(calendar_event, "id", None)
                        event_name = str(getattr(calendar_event, "name", "") or "").strip()
                        if isinstance(event_key, int) and event_name:
                            event_names[event_key] = event_name
                    try:
                        current_event = resolve_event_selector(
                            calendar or [], "当期", timezone_name=REGIONS[region].timezone
                        )
                        current_id = int(current_event.id)
                    except (EventSelectorError, AttributeError):
                        current_id = None
                raw_challenges = catalog.get("challengeMusics")
                challenge_rows = [
                    row for row in raw_challenges if isinstance(row, dict)
                ] if isinstance(raw_challenges, list) else []
                music_map = catalog.get("_musics")
                music_map = music_map if isinstance(music_map, dict) else {}
                lines = [f"{REGIONS[region].label} 组卡活动（{len(events)}）"]
                for item in sorted(events, key=lambda row: coerce_int(row.get("id"), 0), reverse=True):
                    event_id = item.get("id")
                    name = event_names.get(int(event_id), "") if isinstance(event_id, int) else ""
                    start = str(item.get("startAt") or "")[:10]
                    end = str(item.get("endAt") or "")[:10]
                    marker = " · 当期" if event_id == current_id else ""
                    challenges = [
                        row for row in challenge_rows if row.get("eventId") == event_id
                    ]
                    challenge_text = ""
                    if challenges:
                        names = []
                        for row in challenges[:4]:
                            song = music_map.get(row.get("musicId"))
                            song = song if isinstance(song, dict) else {}
                            names.append(
                                f"{pick_deck_name(song.get('title')) or row.get('musicId')}"
                                f"({row.get('musicId')})"
                            )
                        challenge_text = " · 挑战曲 " + " / ".join(names)
                    title = f"活动 {event_id}" + (f" · {name}" if name else "")
                    lines.append(
                        f"{title} · 徽章 {item.get('itemId') or '-'} · {start} ~ {end}"
                        f"{marker}{challenge_text}"
                    )
                lines.append("组卡：组卡 [当前|活动ID] [歌曲] [难度] [目标/场地] [条件]")
                yield event.plain_result("\n".join(lines))
                return

            # Pick the account region before reading either event calendar.
            tokens = tokenize_args(args)
            argument_region = deck_region(tokens)
            if region_prefix and argument_region and argument_region != region:
                yield event.plain_result("指令前缀与参数区服不一致，请使用同一区服。")
                return
            requested_region = region if region_prefix else argument_region
            preferred_default = self._user_default_regions.get(actor.storage_key, "") if actor else ""
            row = await self._resolve_cloud_binding_slot(
                event, cloud, requested_region,
                slot=account_slot, preferred_default_region=preferred_default or None,
            )
            if row is None or not isinstance(row.get("id"), int):
                notice = await self._legacy_migration_notice(actor)
                if actor and actor.private:
                    unbound_message = f"请先发送「{prefix}绑定」完成存档配对。{notice}"
                else:
                    unbound_message = f"请先私聊发送「{prefix}绑定」配对存档，再回群组卡。{notice}"
                async for result in self._emit_unbound_prompt(
                    event,
                    unbound_message,
                    prefix=prefix,
                    actor=actor,
                    cloud=cloud,
                    allow_id_bind=False,
                ):
                    yield result
                return
            target_region = str(row.get("region") or requested_region or region)
            if requested_region and requested_region != target_region:
                if actor and actor.private:
                    region_message = f"该区服尚未绑定，请私聊发送「{requested_region} 绑定」。"
                else:
                    region_message = f"该区服尚未绑定，请先私聊发送「{requested_region} 绑定」，再回来组卡。"

                async for result in self._emit_unbound_prompt(
                    event,
                    region_message,
                    prefix=f"{requested_region} ",
                    actor=actor,
                    cloud=cloud,
                    allow_id_bind=False,
                ):
                    yield result
                return
            access = await self._private_access(
                event, cloud, actor, row["id"], target_region, allow_group=True
            )
            if access.profile_id != row.get("profileId"):
                raise self._proof_required()
            if not access.snapshot_version or access.stale:
                if actor and actor.private:
                    access, _imported = await self._ensure_save_imported(
                        event, cloud, actor, row["id"], target_region, access=access
                    )
                else:
                    need_import_msg = (
                        "请先私聊发送「查歌曲进度」导入存档，再回群组卡。"
                    )
                    import_prompt = RichPrompt(
                        plain_text=need_import_msg,
                        markdown_text=escape_markdown(need_import_msg),
                    )
                    async for result in self._emit_prompt(event, import_prompt):
                        yield result
                    return
            event_calendar = None
            if any(parse_event_selector(token) is not None for token in tokens):
                # A relative selector uses regional MasterData, not potentially
                # stale/different dates in the worker's intl or jp catalog.
                target_script = script if target_region == region else resolve_region(target_region)[1]
                try:
                    event_calendar = await self._load_event_calendar(target_region, target_script)
                except EventSelectorError as exc:
                    yield event.plain_result(f"{exc} 请用「组卡活动」查看活动 ID 后直接输入。")
                    return
            catalog = await self._deck_catalog(target_region)
            if not catalog.get("_musics"):
                yield event.plain_result(
                    "组卡目录暂不可用，请稍后重试。"
                )
                return
            vip_rank = max(1, min(100, _as_int(self.config.get("deck_vip_rank"), 1)))
            default_goal = DECK_VARIANTS.get(kind)

            try:
                parsed = parse_deck_args(
                    args,
                    catalog,
                    target_region,
                    vip_rank=vip_rank,
                    default_goal=default_goal,
                    event_calendar=event_calendar,
                )
            except DeckUsageError as exc:
                yield event.plain_result(str(exc))
                return

            data = await cloud.create_deck_job(
                binding_id=row["id"],
                event_id=parsed["eventId"],
                song_id=parsed["songId"],
                difficulty=parsed["difficulty"],
                goal=parsed["goal"], actor=actor, region=target_region,
            )
            job_created = True
            if not access.matches(data, include_profile=False):
                raise self._proof_required()
            job_id = str(data.get("id") or "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job_id):
                raise self._proof_required()
            status = str(data.get("status") or "")
            if status != "unavailable":
                scope = self._deck_history_scope(actor, cloud)
                try:
                    await self.deck_history.record(scope, target_region, job_id)
                except OSError:
                    logger.warning("[bdon] recent deck reference could not be saved")
            if status == "unavailable":
                await self._deck_access(event, cloud, actor, data, target_region)
                yield event.plain_result(deck_early_text(data))
                return

            wait_seconds = self._deck_wait_seconds(self.config)
            if wait_seconds > 0 and status not in {"done", "failed"} and job_id:
                data = await self._wait_deck_job(cloud, job_id, wait_seconds, actor=actor, region=target_region) or data
                if data.get("id") != job_id:
                    raise self._proof_required()
                status = str(data.get("status") or "")

            reply_script = resolve_region(target_region)[1] if target_region != "tw" else script
            if status == "done":
                reply_kind, payload = await self._prepare_deck_reply(
                    event, cloud, actor, data, target_region, reply_script,
                )
                if reply_kind == "image":
                    yield event.image_result(str(payload))
                else:
                    yield event.plain_result(payload)
                return

            try:
                await self._deck_access(event, cloud, actor, data, target_region)
            except CloudError as exc:
                if not (status in {"queued", "running"} and self._transient_deck_error(exc)):
                    raise
            if status not in {"queued", "running"}:
                yield event.plain_result(deck_early_text(data))
                return

            rerun_command = {
                "deck_challenge": "挑战组卡",
                "deck_power": "长草组卡",
            }.get(kind, "组卡")
            slot_prefix = f"u{account_slot} " if account_slot else ""
            rerun_args = f"{slot_prefix}{args.strip()}".strip()
            # Start the watcher before composing the reply so the message only
            # promises an automatic push when one is actually scheduled.
            watching = self._start_deck_watcher(
                event, actor, cloud, job_id, target_region, reply_script
            )
            if watching:
                text = "正在组卡，完成后会自动发送结果。"
            else:
                text = (
                    "正在组卡；当前后台结果推送较忙，请稍后发送"
                    f"「{prefix}组卡结果 {job_id}」查看结果。"
                )
            buttons = (
                QQButton(
                    "查看结果",
                    "command",
                    f"/{prefix}组卡结果 {job_id}",
                    enter=True,
                    style=1,
                    button_id="bdon_deck_result",
                ),
            )
            if rerun_args:
                buttons += (
                    QQButton(
                        "重新组卡",
                        "command",
                        f"/{prefix}{rerun_command} {rerun_args}",
                        enter=True,
                        style=0,
                        button_id="bdon_deck_rerun",
                    ),
                )
            prompt = RichPrompt(
                plain_text=text,
                markdown_text=escape_markdown(text),
                buttons=buttons,
            )
            async for result in self._emit_prompt(event, prompt):
                yield result
        except BindingSlotError as exc:
            yield event.plain_result(str(exc))
        except CloudError as exc:
            async for result in self._emit_save_error(
                event, exc, prefix=prefix, actor=actor, deck=job_created
            ):
                yield result
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bdon] deck command failed")
            yield event.plain_result("组卡暂不可用，请稍后重试。")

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
        async for result in _media_handlers.handle_art(
            self, event, region, script, region_prefix, kind, args
        ):
            yield result

    @staticmethod
    def _delivery_jpeg_context(enabled: bool = True):
        return delivery_jpeg_mode(enabled)

    async def _fetch_image(self, url: str) -> Path | None:
        """Downloads an asset once and keeps it in the plugin data directory."""
        url = (url or "").strip()
        if not url:
            return None
        allow_jpeg = _DELIVERY_ALLOW_JPEG.get()
        suffix = Path(urlparse(url).path).suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            suffix = ".png"
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]
        cached = self.image_dir / f"{digest}{suffix}"
        async with self._download_lock(f"image:{digest}"):
            if allow_jpeg:
                jpg = cached.with_suffix(".jpg")
                if await asyncio.to_thread(_is_nonempty_file, jpg):
                    return jpg
            # webp originals are converted to png (or jpg for opaque artwork)
            # and the webp is removed, so the converted file is what a warm
            # cache looks like.
            if suffix != ".png":
                converted = cached.with_suffix(".png")
                if await asyncio.to_thread(_is_nonempty_file, converted):
                    if allow_jpeg:
                        return await self._prefer_delivery_image(converted, allow_jpeg=True)
                    return converted
            if await asyncio.to_thread(_is_nonempty_file, cached):
                if allow_jpeg:
                    return await self._prefer_delivery_image(cached, allow_jpeg=True)
                return await self._prefer_png(cached)

            data = await self._download_image(url)
            if not data:
                return None
            from .bdon.imaging import image_payload_is_safe

            if not await asyncio.to_thread(image_payload_is_safe, data):
                logger.warning("[bdon] image rejected by safety check: %s", urlparse(url).netloc)
                return None
            if not await asyncio.to_thread(_write_bytes_atomic, cached, data):
                return None
            await asyncio.to_thread(self._cleanup_images)
            if allow_jpeg:
                return await self._prefer_delivery_image(cached, allow_jpeg=True)
            return await self._prefer_png(cached)

    async def _download_image(
        self, url: str, timeout: int | None = None, *, accept: str | None = None
    ) -> bytes | None:
        if not is_public_http_url(url):
            logger.warning("[bdon] refusing non-public image URL: %s", urlparse(url).netloc)
            return None
        effective_timeout = timeout or _as_int(self.config.get("image_timeout"), 120)
        try:
            session = self._get_http_session()
            client_timeout = aiohttp.ClientTimeout(total=effective_timeout)
            headers = {"Accept": accept} if accept else None
            async with session.get(
                url, timeout=client_timeout, allow_redirects=False, headers=headers
            ) as response:
                if response.status != 200:
                    return None
                return await read_limited(response, MAX_IMAGE_BYTES)
        except ResponseTooLargeError:
            logger.warning(
                "[bdon] image download exceeded size limit: %s", urlparse(url).netloc
            )
            return None
        except Exception as exc:  # noqa: BLE001 - fall back to the remote URL
            logger.warning(
                "[bdon] image download failed: %s (%s)",
                urlparse(url).netloc,
                type(exc).__name__,
            )
            return None

    @staticmethod
    def _compress_opaque_jpeg_bytes(raw: bytes, quality: int = 92) -> tuple[bytes, str] | None:
        """Convert large opaque PNG/WebP artwork into compact RGB JPEG bytes."""
        try:
            import io
            from PIL import Image
        except ImportError:
            return None
        from .bdon.imaging import check_image_pixels

        try:
            with Image.open(io.BytesIO(raw)) as image:
                check_image_pixels(image)
                if image.mode in {"RGBA", "LA"}:
                    alpha = image.getchannel("A")
                    lo, _ = alpha.getextrema()
                    if lo < 255:
                        return None
                elif image.mode == "P" and "transparency" in image.info:
                    rgba = image.convert("RGBA")
                    try:
                        lo, _ = rgba.getchannel("A").getextrema()
                    finally:
                        rgba.close()
                    if lo < 255:
                        return None
                rgb = image.convert("RGB")
                try:
                    out = io.BytesIO()
                    rgb.save(out, "JPEG", quality=quality, optimize=True)
                    data = out.getvalue()
                    if data and len(data) < len(raw):
                        return data, "jpg"
                finally:
                    rgb.close()
        except Exception:  # noqa: BLE001 - keep original bytes on error
            return None
        return None

    async def _prefer_delivery_image(self, path: Path, *, allow_jpeg: bool = True) -> Path:
        """Use compact RGB JPEG for opaque assets; keep PNG for transparent art."""
        if not allow_jpeg or path.suffix.lower() not in {".webp", ".png"}:
            return await self._prefer_png(path)
        jpg = path.with_suffix(".jpg")
        if await asyncio.to_thread(_is_nonempty_file, jpg):
            await asyncio.to_thread(_discard, path)
            return jpg
        try:
            from PIL import Image
        except ImportError:
            return await self._prefer_png(path)

        def convert() -> Path | None:
            from .bdon.imaging import check_image_pixels

            jpg_part = jpg.with_suffix(".jpg.part")
            try:
                with Image.open(path) as image:
                    check_image_pixels(image)
                    if image.mode in {"RGBA", "LA"}:
                        lo, _ = image.getchannel("A").getextrema()
                        if lo < 255:
                            return None
                    elif image.mode == "P" and "transparency" in image.info:
                        rgba = image.convert("RGBA")
                        try:
                            lo, _ = rgba.getchannel("A").getextrema()
                        finally:
                            rgba.close()
                        if lo < 255:
                            return None
                    rgb = image.convert("RGB")
                    try:
                        rgb.save(jpg_part, "JPEG", quality=92, optimize=True)
                    finally:
                        rgb.close()
                os.replace(jpg_part, jpg)
            except Exception:
                _discard(jpg_part)
                raise
            _discard(path)
            return jpg

        try:
            converted = await asyncio.to_thread(convert)
            if converted is not None:
                return converted
        except Exception:  # noqa: BLE001 - fall back to PNG conversion/original
            if await asyncio.to_thread(_is_nonempty_file, jpg):
                return jpg
        return await self._prefer_png(path)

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
            from .bdon.imaging import check_image_pixels

            png_part = png.with_suffix(".png.part")
            try:
                with Image.open(path) as image:
                    check_image_pixels(image)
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
    def _render_version(self, context: dict[str, Any]) -> int:
        region = getattr(context.get("region"), "key", "")
        render_generation = getattr(self.manager, "render_generation", None)
        if not callable(render_generation):
            return 0
        try:
            return int(render_generation(region))
        except Exception:  # noqa: BLE001 - optional cache-busting counter
            return 0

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
        self, region: str, script: str, region_prefix: str, *, full: bool = True,
    ) -> str | Path:
        """The command guide, passing registry-driven help groups in context."""
        prefix = _display_prefix(region_prefix)
        width = 1360 if full else LIST_WIDTH
        context = self._base_context(
            region,
            script,
            region_prefix,
            "帮助",
            KIND_ACCENTS["help"],
            page_width=width,
        )
        context["help_groups"] = help_groups(prefix, full=full)
        context["full_help"] = full
        return await self.renderer.render(
            "help.html",
            context,
            width=width,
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
        context["stats"] = await asyncio.to_thread(catalog_stats, dataset)
        return await self.renderer.render(
            "catalog.html",
            context,
            width=LIST_WIDTH,
            image_type="jpeg",
            quality=LIST_JPEG_QUALITY,
            scale=LIST_SCALE,
        )

    async def _fetch_story_bytes(self, url: str, max_bytes: int) -> bytes:
        parts = urlparse(url)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.netloc
            or not is_public_http_url(url)
        ):
            raise StorySummaryError("config", "剧情站点地址配置无效。")
        timeout = max(5, min(60, _as_int(self.config.get("story_summary_timeout"), 90)))
        try:
            session = self._get_http_session()
            async with session.get(
                url,
                headers={
                    "Accept": "application/json, */*",
                    "Referer": "https://bdon.moe/",
                },
                timeout=aiohttp.ClientTimeout(total=timeout),
                allow_redirects=False,
            ) as response:
                if response.status == 404:
                    raise StorySummaryError("not_found", "未找到该话剧情数据（可能尚未实装）。")
                if response.status != 200:
                    raise StorySummaryError("unavailable", "剧情站点暂不可用，请稍后重试。")
                try:
                    return await read_limited(response, max_bytes)
                except ResponseTooLargeError as exc:
                    raise StorySummaryError("protocol", "剧情数据格式异常，请稍后重试。") from exc
        except StorySummaryError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - map network failures safely
            logger.warning("[bdon] story site fetch failed: %s", type(exc).__name__)
            raise StorySummaryError("unavailable", "剧情站点暂不可用，请稍后重试。") from exc

    async def _story_llm_call(self, system_prompt: str, user_prompt: str) -> Any:
        provider_id = str(self.config.get("story_summary_provider_id") or "").strip()
        return await AstrBotLLM(self.context, provider_id)(system_prompt, user_prompt)

    def _story_summary_cooldown(self, user_key: str, *, mark: bool = True) -> int:
        seconds = max(0, _as_int(self.config.get("story_summary_cooldown_seconds"), 20))
        if seconds <= 0:
            return 0
        now = time.monotonic()
        last = self._story_summary_cooldowns.get(user_key, 0.0)
        remaining = seconds - (now - last)
        if remaining > 0:
            return int(remaining) + 1
        if not mark:
            return 0
        self._story_summary_cooldowns[user_key] = now
        return 0

    async def _handle_story_summary(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        args: str,
        *,
        raw_command: str = "",
    ):
        prefix = _display_prefix(region_prefix)
        query, query_tokens, adv_id, refresh = _parse_story_summary_args(args)
        if adv_id is not None and not (1 <= adv_id <= 9_999_999_999):
            yield event.plain_result("ADV ID 无效，请写例如 #10998。")
            return

        raw_command_key = unicodedata.normalize("NFKC", raw_command or "").strip().lower()
        main_query: str | None = None
        if adv_id is None:
            if raw_command_key in _MAIN_STORY_COMMANDS:
                main_query = query
            elif query:
                norm_query = unicodedata.normalize("NFKC", query).strip()
                lower_query = norm_query.lower()
                for word in _MAIN_STORY_PREFIXES:
                    if lower_query.startswith(word.lower()):
                        main_query = norm_query[len(word) :].strip()
                        break
                if main_query is None and norm_query.startswith("第") and norm_query.endswith("章"):
                    main_query = norm_query
                elif main_query is None and lower_query in {
                    "特别篇", "特別篇", "特别故事", "特別故事", "special",
                }:
                    main_query = norm_query
            if main_query is not None:
                main_query = unicodedata.normalize("NFKC", main_query).strip()
                lower_main = main_query.lower()
                for word in _MAIN_STORY_PREFIXES:
                    if lower_main.startswith(word.lower()):
                        main_query = main_query[len(word) :].strip()
                        break

        story_event = None
        story_chapter = None
        job = None
        entry = None
        mode = "event"
        cache_key = ""
        summary_title_fallback = ""
        refresh_command = ""
        progress_label = ""
        expected_metadata = None
        service = self.story_summary_service
        try:
            configured_site = str(self.config.get("story_site_base") or "").strip()
            if configured_site:
                service.site_base = configured_site
            elif not getattr(service, "site_base", ""):
                service.site_base = DEFAULT_STORY_SITE_BASE
            service.timeout = float(
                max(10, _as_int(self.config.get("story_summary_timeout"), 90))
            )
            if adv_id is not None:
                mode = "adv"
                cache_key = summary_key(region, script, "adv", adv_id)
                summary_title_fallback = f"ADV {adv_id}"
                progress_label = f"《{summary_title_fallback}》"
                refresh_command = f"{prefix}剧情总结 #{adv_id} 刷新"
            elif main_query is not None:
                chapters = list(getattr(dataset, "story_chapters", []) or [])
                if not chapters:
                    yield event.plain_result(
                        "当前区服暂无主线剧情数据，请稍后重试或让管理员同步数据。"
                    )
                    return
                chapter = None
                chapter_id = _story_chapter_number(main_query)
                if chapter_id is not None:
                    chapter = next(
                        (
                            item
                            for item in chapters
                            if int(getattr(item, "id", 0) or 0) == chapter_id
                        ),
                        None,
                    )
                    if chapter is None:
                        yield event.plain_result(
                            f"没有找到主线章节 #{chapter_id}。\n"
                            + _format_story_chapter_list(chapters, prefix)
                        )
                        return
                elif main_query:
                    if main_query.lower() in {
                        "特别篇", "特別篇", "特别故事", "特別故事", "special",
                    }:
                        specials = [
                            item for item in chapters if getattr(item, "is_special", False)
                        ]
                        if len(specials) == 1:
                            chapter = specials[0]
                        elif specials:
                            lines = "\n".join(
                                f"#{item.id} {item.name}" for item in specials[:10]
                            )
                            yield event.plain_result(
                                f"找到多个特别篇章节，请用章节 ID 指定：\n{lines}"
                            )
                            return
                    if chapter is None:
                        resolved_chapter = await asyncio.to_thread(
                            resolve,
                            chapters,
                            main_query,
                            page_size=LIST_PAGE_SIZE,
                            kind="story_chapter",
                            public=True,
                        )
                        if resolved_chapter.mode == "detail" and resolved_chapter.item is not None:
                            chapter = resolved_chapter.item
                        elif resolved_chapter.items:
                            if len(resolved_chapter.items) == 1:
                                chapter = resolved_chapter.items[0]
                            else:
                                lines = "\n".join(
                                    f"#{item.id} {item.name}"
                                    for item in resolved_chapter.items[:10]
                                )
                                yield event.plain_result(
                                    f"找到多个主线章节，请用章节 ID 指定：\n{lines}"
                                )
                                return
                    if chapter is None:
                        yield event.plain_result(
                            f"没有找到匹配「{main_query}」的主线章节。\n"
                            + _format_story_chapter_list(chapters, prefix)
                        )
                        return
                else:
                    yield event.plain_result(_format_story_chapter_list(chapters, prefix))
                    return
                story_chapter = chapter
                expected_metadata = chapter_source_metadata(chapter)
                mode = "chapter"
                cache_key = summary_key(region, script, "chapter", chapter.id)
                summary_title_fallback = str(getattr(chapter, "name", "") or "")
                progress_label = f"《{summary_title_fallback}》"
                refresh_command = f"{prefix}剧情总结 主线 {chapter.id} 刷新"
            else:
                event_query = query or "当期"
                try:
                    resolved = await asyncio.to_thread(
                        self._resolve_event,
                        dataset.events,
                        event_query,
                        timezone_name=REGIONS[region].timezone,
                    )
                except EventSelectorError as exc:
                    yield event.plain_result(self._event_selector_hint(exc, prefix))
                    return
                if resolved.mode != "detail" or resolved.item is None:
                    matches = list(resolved.items[:10]) if resolved.items else []
                    if matches:
                        lines = "\n".join(
                            f"#{item.id} {getattr(item, 'name', '')}" for item in matches
                        )
                        yield event.plain_result(f"找到多个活动，请用活动 ID 指定：\n{lines}")
                    else:
                        yield event.plain_result(
                            f"没有找到匹配「{event_query}」的活动。"
                            f"试试活动 ID、关键词，或「{prefix}活动一览」。"
                        )
                    return
                story_event = resolved.item
                expected_metadata = event_source_metadata(story_event)
                mode = "event"
                cache_key = summary_key(region, script, "event", story_event.id)
                summary_title_fallback = str(getattr(story_event, "name", "") or "")
                progress_label = f"《{summary_title_fallback}》"
                refresh_command = f"{prefix}剧情总结 {story_event.id} 刷新"
            refresh_hint = f"刷新：{refresh_command}"
            if not refresh:
                entry = await service.cached_key(
                    cache_key, expected_metadata=expected_metadata, mode=mode
                )
        except StorySummaryError as exc:
            yield event.plain_result(exc.user_message)
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bdon] story summary prepare failed: %s", type(exc).__name__)
            yield event.plain_result("剧情数据读取失败，请稍后重试。")
            return

        if entry is None:
            # Protect the story-site fetch/parse and LLM generation with the
            # cooldown before any prepare_* work. Fast-path cache hits above
            # remain exempt; misses are rejected before downloading episodes.
            try:
                actor = actor_from_event(event)
            except Exception:  # noqa: BLE001 - older/stub event implementations
                actor = None
            user_key = actor.storage_key if actor else self._gacha_user(event)
            wait = self._story_summary_cooldown(user_key, mark=False)
            if wait:
                yield event.plain_result(f"剧情总结生成太频繁，请 {wait} 秒后再试。")
                return
            self._story_summary_cooldown(user_key, mark=True)
            try:
                if mode == "adv":
                    job = await service.prepare_adv(region, script, adv_id)
                    progress_label = f"《{job.title}》"
                    summary_title_fallback = job.title
                elif mode == "chapter":
                    job = await service.prepare_chapter(region, script, story_chapter)
                else:
                    job = await service.prepare_event(region, script, story_event)
                if not refresh:
                    entry = await service.cached(job)
            except StorySummaryError as exc:
                yield event.plain_result(exc.user_message)
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] story summary prepare failed: %s", type(exc).__name__)
                yield event.plain_result("剧情数据读取失败，请稍后重试。")
                return
        if entry is None:
            available = sum(1 for item in job.episodes if item.source is not None)
            total = len(job.episodes)
            if job.mode in {"event", "chapter"}:
                progress = f"正在生成{progress_label}剧情总结（{available}/{total} 话），请稍候…"
            else:
                progress = f"正在生成{progress_label}剧情总结，请稍候…"
            # stop_event() is set for command replies; yielding here would
            # make AstrBot close this generator before generation starts.
            await event.send(event.plain_result(progress))

            async def _send_progress(done: int, count: int) -> None:
                if done >= count or done % 5 != 0:
                    return
                await event.send(
                    event.plain_result(
                        f"正在生成{progress_label}剧情总结（已整理 {done}/{count} 话），请稍候…"
                    )
                )

            try:
                entry = await service.generate(
                    job,
                    refresh=refresh,
                    on_progress=_send_progress if total > 1 and available > 1 else None,
                )
            except StorySummaryError as exc:
                yield event.plain_result(exc.user_message)
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("[bdon] story summary generation failed: %s", type(exc).__name__)
                yield event.plain_result("生成剧情总结失败，请稍后重试。")
                return

        summary = entry.get("summary") if isinstance(entry, dict) else None
        if not isinstance(summary, dict):
            yield event.plain_result("剧情总结数据异常，请重试。")
            return

        event_episodes: dict[int, Any] = {}
        if story_event is not None:
            for ep in getattr(story_event, "story_episodes", []) or []:
                event_episodes[_as_int(getattr(ep, "adv_id", 0), 0)] = ep
        elif story_chapter is not None:
            for ep in getattr(story_chapter, "episodes", []) or []:
                event_episodes[_as_int(getattr(ep, "adv_id", 0), 0)] = ep
        episode_rows: list[dict[str, Any]] = []
        raw_episodes = summary.get("episodes")
        if isinstance(raw_episodes, list):
            for index, item in enumerate(
                raw_episodes[:MAX_EPISODES_PER_REQUEST], 1
            ):
                if not isinstance(item, dict):
                    continue
                ep_adv = _as_int(item.get("adv_id"), 0)
                source_ep = event_episodes.get(ep_adv)
                kind = str(item.get("kind") or "main")
                kind_label = {"another": "Another", "extra": "Extra"}.get(kind, "")
                episode_rows.append(
                    {
                        "number": _as_int(item.get("number"), index),
                        "title": str(item.get("title") or "")[:MAX_TITLE_CHARS],
                        "summary": str(item.get("summary") or "")[
                            :MAX_EPISODE_SUMMARY_CHARS
                        ],
                        "available": bool(item.get("available")),
                        "kind": kind,
                        "kind_label": kind_label,
                        "adv_id": ep_adv,
                        "banner_url": getattr(source_ep, "banner_url", "") if source_ep else "",
                        "banner_fallback": getattr(source_ep, "banner_fallback", "") if source_ep else "",
                    }
                )
        generated_at = summary.get("generated_at")
        generated_label = ""
        if isinstance(generated_at, (int, float)) and generated_at > 0:
            generated_label = time.strftime("%Y-%m-%d %H:%M", time.localtime(generated_at))
        story_event_view = None
        if story_event is not None:
            story_event_view = {
                "id": story_event.id,
                "name": getattr(story_event, "name", ""),
                "logo_url": getattr(story_event, "logo_url", ""),
                "logo_fallback": getattr(story_event, "logo_fallback", ""),
            }
        context = self._base_context(
            region,
            script,
            region_prefix,
            "剧情总结",
            KIND_ACCENTS["story_summary"],
            page_width=EVENT_WIDTH,
        )
        context.update(
            {
                "story_event": story_event_view,
                "story_chapter_id": _as_int(getattr(story_chapter, "id", 0), 0) if story_chapter is not None else 0,
                "story_chapter_kind": (
                    "特别篇" if getattr(story_chapter, "is_special", False) else "主线"
                ) if story_chapter is not None else "",
                "story_chapter_band": str(getattr(story_chapter, "band_name", "") or "") if story_chapter is not None else "",
                "story_mode": mode,
                "story_summary": summary,
                "episode_rows": episode_rows,
                "outline": str(summary.get("outline") or "")[:MAX_OUTLINE_CHARS],
                "overall_summary": str(summary.get("summary") or "")[
                    :MAX_OVERALL_SUMMARY_CHARS
                ],
                "story_title": str(
                    summary.get("title") or summary_title_fallback
                )[:MAX_TITLE_CHARS],
                "story_name": str(summary.get("story_name") or "")[:MAX_TITLE_CHARS],
                "story_text": str(summary.get("story_text") or "")[
                    :MAX_STORY_TEXT_CHARS
                ],
                "summary_model": str(summary.get("model") or "")[:MAX_TITLE_CHARS],
                "generated_label": generated_label,
                "refresh_command": refresh_command,
                "episode_count": len(episode_rows),
                "available_count": sum(1 for row in episode_rows if row["available"]),
            }
        )
        try:
            path = await self.renderer.render(
                "story_summary.html",
                context,
                width=EVENT_WIDTH,
                image_type="webp",
                quality=90,
                scale=LIST_SCALE,
            )
            if not path or not await asyncio.to_thread(_verified_image, Path(path)):
                raise RenderError("渲染没有返回可用图片")
        except Exception as exc:  # noqa: BLE001 - keep the summary readable as text
            logger.warning("[bdon] story summary render failed: %s", type(exc).__name__)
            yield event.plain_result(format_summary_text(summary, refresh_hint=refresh_hint))
            return
        yield event.image_result(str(path))

    async def _render_event_listing(
        self,
        region: str,
        script: str,
        region_prefix: str,
        resolved: Resolved,
        command_label: str,
    ) -> str | Path:
        resolved = cap_items(resolved, LIST_ITEM_LIMIT)
        width = list_width("event", len(resolved.items))
        context = self._base_context(
            region,
            script,
            region_prefix,
            command_label,
            KIND_ACCENTS["event"],
            page_width=width,
        )
        context["resolved"] = resolved
        context["kind"] = "event"
        return await self.renderer.render(
            "event_list.html",
            context,
            width=width,
            image_type="jpeg",
            quality=LIST_JPEG_QUALITY,
            scale=LIST_SCALE,
        )

    @staticmethod
    def _resolve_event(
        events: list[Any], args: str, *, timezone_name: str | None = None,
    ) -> Resolved:
        """An empty event query means 当期; numeric IDs and keywords still search."""
        query = (args or "").strip() or "当期"
        if parse_event_selector(query) is not None:
            item = resolve_event_selector(events, query, timezone_name=timezone_name)
            return Resolved(mode="detail", item=item, total=1, exact=True)
        return resolve(events, query, page_size=LIST_PAGE_SIZE, kind="event", public=True)

    @staticmethod
    def _resolve_query(
        region: str, items: list[Any], kind: str, args: str, *, public: bool = False,
    ) -> tuple[Resolved, dict[str, int] | None]:
        browse = None
        if kind == "event":
            resolved = BdonPlugin._resolve_event(items, args, timezone_name=REGIONS[region].timezone)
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
            resolved = resolve(items, args, page_size=LIST_PAGE_SIZE, kind=kind, public=public)
        # Route on the full selection before applying the image row limit.
        return cap_items(resolved, LIST_ITEM_LIMIT), browse

    async def _handle_public_search(
        self,
        event: AstrMessageEvent,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        kind: str,
        args: str,
        *,
        list_label: str | None = None,
    ):
        items = await asyncio.to_thread(lambda: unique_by_id(dataset.items_for(kind)))
        prefix = _display_prefix(region_prefix)
        command = f"{prefix}{KIND_COMMANDS[kind]}"
        if kind == "event" and list_label:
            resolved = cap_items(Resolved(mode="list", items=items, total=len(items)), LIST_ITEM_LIMIT)
            browse = None
        else:
            if kind == "song" and has_bpm_filter(args):
                if not await self._attach_song_bpm(region, items):
                    yield event.plain_result(
                        f"{REGIONS[region].label}暂无 BPM 数据，暂时无法按 BPM 筛选；"
                        f"可发送「{command} 关键词」按歌名查询，或稍后重试。"
                    )
                    return
            resolved, browse = await asyncio.to_thread(
                self._resolve_query, region, items, kind, args, public=True
            )
        label = KIND_LABELS[kind]
        no_data = f"{REGIONS[region].label}暂无{label}数据，请稍等自动同步完成或联系管理员发送「同步数据」。"
        if not resolved.total and not list_label:
            if not items:
                yield event.plain_result(no_data)
            else:
                browse_command = f"{prefix}活动一览" if kind == "event" else command
                yield event.plain_result(
                    f"没有找到匹配「{resolved.query}」的{label}。试试其他关键词，"
                    f"或用「{command} #ID」精确查询；也可发送「{browse_command}」浏览。"
                )
            return

        rows = [resolved.item] if resolved.mode == "detail" else resolved.items
        id_overrides = await asyncio.to_thread(public_id_overrides, items, rows)
        try:
            path = await self._render_resolved_query(
                region, script, region_prefix, dataset, kind, resolved,
                browse=browse, id_overrides=id_overrides, list_label=list_label,
            )
            # Cache admission validates images, but a rejected entry can still
            # be returned by the renderer. Never send an unusable screenshot.
            if not path or not await asyncio.to_thread(_verified_image, Path(path)):
                raise RenderError("渲染没有返回可用图片")
            reply = event.image_result(str(path))
        except Exception as exc:  # noqa: BLE001 - preserve public results on any image failure
            logger.warning("[bdon] public %s image failed: %s", kind, type(exc).__name__)
            if not rows:
                yield event.plain_result(f"图片渲染失败。{no_data}")
                return
            ids = [id_overrides.get(item.id, f"#{getattr(item, 'display_id', item.id)}") for item in rows]
            lines = "\n".join(f"{item.title_for_search} {item_id}" for item, item_id in zip(rows, ids))
            total = browse["total"] if browse else resolved.total
            count = f"（显示 {len(rows)} / {total} 项）" if resolved.mode == "list" else ""
            action = "查看详情" if resolved.mode == "list" else "重试"
            yield event.plain_result(
                f"图片渲染失败，文字结果{count}：\n{lines}\n例如发送「{command} {ids[0]}」{action}。"
            )
        else:
            yield reply

    async def _render_query(
        self,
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
        return await _media_handlers.render_query(
            self, region, script, region_prefix, dataset, kind, args,
            resolved=resolved, browse=browse,
        )

    async def _render_resolved_query(
        self,
        region: str,
        script: str,
        region_prefix: str,
        dataset: Any,
        kind: str,
        resolved: Resolved,
        *,
        browse: dict[str, int] | None = None,
        id_overrides: dict[int, str] | None = None,
        list_label: str | None = None,
    ) -> str | Path:
        command_label = list_label or KIND_COMMANDS[kind]
        if resolved.mode == "detail" and resolved.item is not None:
            item = resolved.item
            # Stickers and comics are single finished images: send the asset
            # itself instead of wrapping it in a rendered page.
            if kind in {"stamp", "comic"}:
                label = KIND_LABELS[kind]
                with delivery_jpeg_mode(kind == "comic"):
                    path = await self._fetch_image(item.image_url)
                    if path is None and item.image_fallback:
                        path = await self._fetch_image(item.image_fallback)
                if path is not None:
                    return path
                if item.image_url or item.image_fallback:
                    fallback_url = item.image_url or item.image_fallback
                    if is_public_http_url(fallback_url):
                        return fallback_url
                    raise RenderError(f"「{item.name}」{label}图片地址无效")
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
                context["another_vocals"] = await asyncio.to_thread(
                    _catalog_pages.extract_another_vocals,
                    self.manager,
                    region,
                    script,
                    item.id,
                    dataset,
                )
            return await self.renderer.render(
                f"{kind}_detail.html",
                context,
                width=detail_width,
                image_type="webp",
                quality=90,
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

        columns = list_columns(kind, len(resolved.items))
        width = list_width(kind, columns)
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
        context["columns"] = columns
        if id_overrides:
            context["id_overrides"] = id_overrides
        if browse is not None:
            context["browse"] = browse
        # Long card grids compress well as high-quality JPEG while keeping text
        # crisp; detail pages and deck results use WebP q90 (M4).
        return await self.renderer.render(
            f"{kind}_list.html",
            context,
            width=width,
            image_type="jpeg",
            quality=LIST_JPEG_QUALITY,
            scale=LIST_SCALE,
        )
