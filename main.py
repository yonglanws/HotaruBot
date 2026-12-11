"""AstrBot plugin: BanG Dream! Our Notes song / chart / card / support / stamp / comic / event / gacha queries."""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
import random
import re
import time
import unicodedata
from collections import OrderedDict
from datetime import datetime, timezone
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
from .bdon import icons as _bdon_icons
from .bdon.assets import AssetBuilder, is_public_http_url
from .bdon.binding_ui import (
    build_bind_error_prompt,
    build_bind_onboarding_prompt,
    build_bind_status_prompt,
    build_bind_success_prompt,
    build_default_region_prompt,
    build_save_error_prompt,
    build_switch_binding_prompt,
    build_unbound_action_prompt,
    region_cmd_prefix,
    sort_region_bindings,
)
from .bdon.chart import ChartError, Score, load_score
from .bdon.chartsheet import build_sheet, song_chart_metrics
from .bdon.calendar import (
    EventSelectorError,
    build_ranking_events,
    parse_event_id,
    parse_event_selector,
    resolve_event_selector,
)
from .bdon.cloud import CloudClient, CloudError
from .bdon.commands import (
    ART_COMMANDS,
    COMMAND_ALIASES,
    COMMAND_RE,
    RANKING_SYNC_COMMANDS,
    SYNC_COMMANDS,
    SlotArgumentError,
    parse_command,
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
    PROFILE_JPEG_QUALITY,
    PROFILE_WIDTH,
    REGION_ALIASES,
    REGIONS,
    SCRIPT_LABELS,
    UNSUPPORTED_DIFFICULTY,
    UNSUPPORTED_DIFFICULTY_TEXT,
    list_columns,
    list_width,
    resolve_region,
)
from .bdon.deck import (
    DECK_USAGE,
    DECK_VARIANT_USAGE,
    DECK_VARIANTS,
    DeckUsageError,
    HANEOKA_ATTRIBUTION,
    build_deck_view,
    deck_early_text,
    deck_region,
    find_songs as find_deck_songs,
    format_deck_text,
    index_catalog as index_deck_catalog,
    parse_deck_args,
    pick_name as pick_deck_name,
    tokenize as tokenize_args,
)
from .bdon.gacha import (
    GachaStateStore,
    default_gacha,
    parse_sim_args,
    perform_draw,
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
from .bdon.owner import Actor, SaveAccess, actor_from_event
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
)
from .bdon.render_metrics import DEFAULT_METRICS_PORT, MetricsExporter
from .bdon.save import (
    DIFFICULTY_ORDER,
    SaveError,
    SaveSummary,
    parse_rank_rows,
    summarize_songs,
    summary_from_progression,
)
from .bdon.search import Resolved, cap_items, public_id_overrides, resolve, unique_by_id

PUBLIC_SEARCH_KINDS = {"card", "support", "song", "event"}
MAX_PROFILE_CARDS = 5
PROFILE_CARD_THUMB_SIZE = (360, 202)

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
    "profile": "#0072C2",
    "song_progress": "#3E53A8",
    "help": "#4C9DF0",
    "ranking": "#D9A441",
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


class BindingSlotError(RuntimeError):
    """Raised when a user requests an account slot ``u1..uN`` that does not exist."""

    def __init__(self, region: str, slot: int, total: int) -> None:
        label = REGIONS[region].label if region in REGIONS else region
        if total <= 0:
            message = f"{label}当前还没有绑定任何账号，请先发送「绑定存档 资料ID」。"
        else:
            message = (
                f"{label}当前只绑定了 {total} 个账号，没有 u{slot} 槽位；"
                "可发送「绑定列表」查看已有槽位。"
            )
        super().__init__(message)
        self.region = region
        self.slot = slot
        self.total = total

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


def _ordered_ranking_rows(raw: Any) -> list[tuple[int, dict[str, Any]]]:
    rows: list[tuple[int, dict[str, Any]]] = []
    for row in raw if isinstance(raw, list) else []:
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
        num = float(value)
        return num if math.isfinite(num) and num > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            num = float(text)
            return num if math.isfinite(num) and num > 0 else None
        except ValueError:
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
    raw_series = _ordered_ranking_rows(data.get("series"))
    parsed_by_rank: list[tuple[int, list[tuple[float, int]]]] = []
    for rank, item in raw_series:
        pts_map: dict[float, int] = {}
        for pt in item.get("points") if isinstance(item.get("points"), list) else []:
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
    for gap in data.get("gaps") if isinstance(data.get("gaps"), list) else []:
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

    for rank, pts in parsed_by_rank[:LIST_ITEM_LIMIT]:
        color = color_map.get(rank, "")
        spd_pts = [
            (t1, round((s1 - s0) * 3600 / (t1 - t0)))
            for (t0, s0), (t1, s1) in zip(pts, pts[1:])
            if t1 > t0
        ]
        if rank in color_map:
            score_series.append((rank, color, pts))
            if spd_pts:
                speed_series.append((rank, color, spd_pts))

        if not pts:
            summary_rows.append({"rank": rank, "color": color, "missing": True, "point_count": 0})
            continue
        start_score = pts[0][1]
        end_score = pts[-1][1]
        change = end_score - start_score
        total_dt = pts[-1][0] - pts[0][0]
        avg_speed = round(change * 3600 / total_dt) if total_dt > 0 else None
        latest_speed = spd_pts[-1][1] if spd_pts else None
        summary_rows.append(
            {
                "rank": rank,
                "color": color,
                "missing": False,
                "point_count": len(pts),
                "start_score": start_score,
                "end_score": end_score,
                "change": change,
                "change_label": f"{change:+,}",
                "avg_speed": avg_speed,
                "avg_speed_label": f"{avg_speed:+,}/h" if avg_speed is not None else "",
                "latest_speed": latest_speed,
                "latest_speed_label": f"{latest_speed:+,}/h" if latest_speed is not None else "",
            }
        )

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
        subtitle="按间隔折算每小时增量 (pt/h)",
        empty_text="需要至少 2 个采样点才可计算时速变化曲线",
        height=speed_height,
        unit_suffix="/h",
    )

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
        self._deck_catalogs: dict[str, dict[str, Any]] = {}
        self._deck_catalog_loaded: dict[str, float] = {}
        self._profile_bundles: OrderedDict[tuple[str, str, int | None], ProfileBundle] = OrderedDict()
        self._save_summaries: OrderedDict[tuple[int, Actor, SaveAccess, str], SaveSummary] = OrderedDict()
        self._profile_cooldowns: dict[str, float] = {}
        self._user_default_regions: dict[str, str] = {}
        self._legacy_binding_notified: set[str] = set()
        self._qq_buttons = QQButtonSender()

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
            ),
        )
        self.renderer.version_provider = self._render_version
        self._metrics_exporter: MetricsExporter | None = None
        if self.config.get("render_metrics_enabled") is True:
            self._metrics_exporter = MetricsExporter(self.renderer.metrics_text)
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
        logger.info("[bdon] initialized; default region cn (simplified)")

    async def terminate(self) -> None:
        if self._metrics_exporter is not None:
            await self._metrics_exporter.close()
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
        self._save_summaries.clear()
        self._profile_cooldowns.clear()
        self._user_default_regions.clear()
        self._legacy_binding_notified.clear()
        self._qq_buttons.clear_cache()
        clear_card_uri_cache()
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
        getter = getattr(cloud, "get_preferences", None)
        if not callable(getter):
            return ""
        try:
            pref = str(await getter(actor.platform, actor.sender, actor=actor) or "").strip().lower()
        except Exception:  # noqa: BLE001 - preferences must never block queries
            return ""
        if pref not in REGIONS:
            pref = ""
        self._user_default_regions[actor.storage_key] = pref
        return pref

    async def _resolve_effective_region(
        self, event: AstrMessageEvent, region_prefix: str
    ) -> tuple[str, str]:
        """Priority: explicit prefix > user default region > plugin global default."""
        if region_prefix:
            return resolve_region(region_prefix)
        user_default = await self._resolve_user_default_region(event)
        if user_default in REGIONS:
            if user_default == "tw":
                return "tw", "simplified"
            return resolve_region(user_default)
        plugin_default = str(self.config.get("default_region") or "").strip().lower()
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

        # "<指令> help" answers in plain text before any data is loaded, so it
        # works before the first sync and in clients that cannot show images.
        if parsed.is_help:
            help_kind = kind or art_kind
            body = help_text(help_kind or "", _display_prefix(region_prefix))
            if body:
                yield event.plain_result(body)
                return

        region, script = await self._resolve_effective_region(event, region_prefix)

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

        if kind == "import_save":
            async for result in self._handle_import_save(
                event, region, region_prefix, account_slot=account_slot
            ):
                yield result
            return

        if kind == "profile_card_raw":
            async for result in self._handle_profile_card_raw(
                event, region, region_prefix, args, account_slot=account_slot
            ):
                yield result
            return

        if kind in {"ranking", "announcements", "event_deck"}:
            async for result in self._handle_cloud_query(
                event, region, region_prefix, kind, args, script=script
            ):
                yield result
            return

        if kind in {"deck", "deck_challenge", "deck_power", "deck_songs", "deck_events", "deck_result"}:
            async for result in self._handle_deck_command(
                event, region, script, region_prefix, kind, args, account_slot=account_slot
            ):
                yield result
            return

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

        # Profile commands need either ournotes-cloud or the Open Platform Secret;
        # bail out before a first-run sync if neither has been configured.
        if kind in {"profile", "song_progress"} and self._get_online_client() is None:
            yield event.plain_result(self._missing_secret_text())
            return

        profile = REGIONS[region]
        if not self.manager.has_required_data(region):
            yield event.plain_result(
                f"首次查询{profile.label}，正在同步 MasterData，请稍候…"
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
                f"{profile.label} 数据暂不可用：{exc}\n请稍后重试，或让管理员发送「同步数据」。"
            )
            return

        if kind in {"profile", "song_progress"}:
            async for result in self._handle_profile_command(
                event, region, script, region_prefix, dataset, kind, args, account_slot=account_slot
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
                yield event.plain_result(f"图片渲染失败：{exc}")
            except Exception as exc:  # noqa: BLE001
                logger.exception("[bdon] gacha command failed")
                yield event.plain_result(f"卡池操作失败：{exc}")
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
        except EventSelectorError as exc:
            yield event.plain_result(self._event_selector_hint(exc, _display_prefix(region_prefix)))
            return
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
                lines.append(f"✗ {label}：MasterData 不可用（{exc}）")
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
            upserted_text = (
                f"{int(upserted)} 个已写入"
                if isinstance(upserted, (int, float))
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
        if difficulty_key == UNSUPPORTED_DIFFICULTY:
            yield event.plain_result(UNSUPPORTED_DIFFICULTY_TEXT)
            return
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
            # Laying the sheet out is pure CPU (~100 ms) and must not stall the
            # event loop for other commands.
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
            )
            self._cloud_client_key = cache_key
            self._save_summaries.clear()
            if previous is not None:
                try:
                    asyncio.get_running_loop().create_task(previous.close())
                except RuntimeError:
                    pass
        return self._cloud_client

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
        return tokens[0].lstrip("#＃") if tokens else ""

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
        return "jp" if profile_id.isdigit() else region

    def _profile_cooldown(self, user_key: str) -> int:
        seconds = max(0, _as_int(self.config.get("profile_cooldown_seconds"), 10))
        if seconds <= 0:
            return 0
        now = time.monotonic()
        last = self._profile_cooldowns.get(user_key, 0.0)
        remaining = seconds - (now - last)
        if remaining > 0:
            return int(remaining) + 1
        self._profile_cooldowns[user_key] = now
        if len(self._profile_cooldowns) > 512:
            cutoff = now - 3600
            for key, value in list(self._profile_cooldowns.items()):
                if value < cutoff:
                    self._profile_cooldowns.pop(key, None)
        return 0

    @staticmethod
    def _missing_secret_text() -> str:
        return (
            "管理员尚未配置 ournotes-cloud（cloud_base）或 MoeNotes Open Platform Secret，"
            "玩家资料功能不可用。\n"
            "请填入插件配置 cloud_base，或在 https://bdon.moe/open-platform 创建应用后填入 moenotes_client_secret。"
        )

    @staticmethod
    def _missing_cloud_text() -> str:
        return (
            "该功能需要连接 ournotes-cloud 后端。\n"
            "请管理员在插件配置中填写 cloud_base（例如 http://127.0.0.1:8081）与 cloud_api_key。"
        )

    @staticmethod
    def _profile_usage_text(prefix: str) -> str:
        return (
            f"用法：{prefix}查资料 资料ID，或先发送「{prefix}绑定存档 资料ID」，"
            f"之后直接「{prefix}查资料」。\n"
            "繁中服 ID 以 2 开头、国际服以 3 开头、韩服以 4 开头，均为 11 位；"
            "日服为数字 ID。"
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
        if bool(self.config.get("qq_official_buttons", True)):
            if await self._qq_buttons.send(self.context, event, prompt):
                return
        yield event.plain_result(plain_text_with_links(prompt.plain_text, prompt.buttons))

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
    ):
        is_private = bool(actor and actor.private)
        has_cloud = cloud is not None
        invite_url = await self._safe_invite_link() if (has_cloud and is_private) else ""
        prompt = build_unbound_action_prompt(
            message,
            prefix=prefix,
            invite_url=invite_url,
            is_private=is_private,
            has_cloud=has_cloud,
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
    ):
        message = self._save_profile_error_text(exc)
        code = str(getattr(exc, "code", "") or "")
        is_private = bool(actor and actor.private)
        invite_url = ""
        if code in {"proof_required", "binding_scope_required"} and is_private and isinstance(exc, CloudError):
            invite_url = await self._safe_invite_link()
        prompt = build_save_error_prompt(
            message,
            code=code,
            prefix=prefix,
            invite_url=invite_url,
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
        if exc.code in {"proof_required", "binding_scope_required"}:
            return (
                "无法核验当前用户与存档的归属（403 proof_required）："
                "请先用同一 StarMoe 通行证在 bdon.moe/account 完成存档授权并绑定对应账号。"
                f"{ref}"
            )
        if exc.code == "owner_verifier_unavailable":
            return (
                "存档归属核验服务暂不可用（503 owner_verifier_unavailable）："
                "当前部署未启用或无法连接归属核验服务，导入存档、私有进度与组卡已安全拒绝，"
                f"请联系管理员检查归属核验配置或稍后重试。{ref}"
            )
        if exc.code == "binding_limit_exceeded":
            return (
                "该区服绑定数量已达上限（binding_limit_exceeded），"
                f"请先使用「解绑存档」移除不需要的账号槽位后再绑定。{ref}"
            )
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
                return f"上游服务暂时不可用：{exc}{ref}"
            if exc.status == 0:
                return f"无法连接 ournotes-cloud：{exc}{ref}"
            return f"查询玩家资料失败：{exc}{ref}"
        if exc.status == 401:
            return "Open Platform Secret 无效，请管理员检查插件配置。"
        if exc.status == 403:
            return "Open Platform Secret 缺少所需权限（scope），请管理员检查应用配置。"
        if exc.rate_limited:
            return f"Open Platform 限流，请 {exc.retry_after or 60} 秒后重试。"
        return f"查询玩家资料失败：{exc}"

    @classmethod
    def _save_profile_error_text(cls, exc: ProfileError | CloudError) -> str:
        if isinstance(exc, CloudError):
            shared = cls._shared_cloud_error_text(exc)
            if shared:
                return shared
        ref = cls._format_request_ref(exc)
        if exc.rate_limited:
            return f"请求过于频繁，请 {exc.retry_after or 60} 秒后重试。{ref}"
        if exc.status in {408, 504} or getattr(exc, "code", "") == "timeout":
            return f"存档服务暂时超时，请稍后重试。{ref}"
        if exc.not_found:
            return f"暂未取得可用存档，请在私聊检查授权和导入状态。{ref}"
        if exc.status == 409:
            return f"绑定或存档已变更，请重新查询。{ref}"
        if exc.status in {401, 403}:
            return f"存档服务未授权，请在 bdon.moe 账号页核对存档授权，或联系管理员。{ref}"
        if exc.status == 413:
            return f"存档超过大小上限。{ref}"
        return f"存档服务暂不可用，请稍后重试。{ref}"

    @staticmethod
    def _proof_required() -> CloudError:
        return CloudError("save owner proof is required", status=403, code="proof_required")

    async def _private_access(
        self, event: AstrMessageEvent, cloud: CloudClient, actor: Actor,
        binding_id: int, region: str,
    ) -> SaveAccess:
        if not actor.private or actor_from_event(event) != actor or self._get_cloud_client() is not cloud:
            raise self._proof_required()
        access = await cloud.save_access(binding_id, actor=actor, region=region)
        if actor_from_event(event) != actor or self._get_cloud_client() is not cloud:
            raise self._proof_required()
        return access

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
            return f"查询过于频繁，请稍后重试。{ref}"
        if exc.status == 503:
            return f"上游暂时不可用：{exc}{ref}"
        if exc.status == 0:
            return f"无法连接 ournotes-cloud：{exc}{ref}"
        return f"查询失败：{exc}{ref}"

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
        return rows, default_region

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
                raise BindingSlotError(target_region, slot, 0)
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
        effective_default = preferred_default_region or (
            fetched_default if fetched_default in REGIONS else self._user_default_regions.get(actor.storage_key, "")
        )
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
            summary = "、".join(f"{REGIONS[item.region].label} {item.profile_id}" for item in pending)
            first = pending[0]
            cmd_hint = (
                f"{first.region} 绑定存档 {first.profile_id}"
                if first.region != "tw"
                else f"绑定存档 {first.profile_id}"
            )
            return (
                f"\n\n💡 检测到旧版本地绑定文件 {self.binding_store.path.name} 保留有未迁移记录"
                f"（{summary}）。当前已切换为云端单真源，本地文件不再写入；"
                f"可发送「{cmd_hint}」迁移至云端。"
            )
        if not cloud_pairs and await self.binding_store.has_legacy_bookmarks():
            self._legacy_binding_notified.add(actor.storage_key)
            return (
                f"\n\n💡 检测到历史本地绑定文件 {self.binding_store.path.name}。"
                "当前已切换为云端单真源，请使用「绑定存档 资料ID」将账号重新绑定至云端。"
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

        if not raw and not region_prefix:
            try:
                current = await cloud.get_preferences(actor.platform, actor.sender, actor=actor)
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            self._user_default_regions[actor.storage_key] = current if current in REGIONS else ""
            rows: list[dict[str, Any]] = []
            if not current:
                try:
                    rows, _ = await self._fetch_cloud_bindings(event, cloud)
                except CloudError:
                    rows = []
            prompt = build_default_region_prompt(current=current, rows=rows)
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
            clear_msg = "已清除个人默认区服设置，未指定区服前缀时将使用插件全局默认（cn / 繁中服简体）。"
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
                "不支持的区服。可选：tw（繁中服）、jp（日服）、en（国际服）、kr（韩服），"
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
        set_msg = (
            f"已将你的默认区服设为 {REGIONS[effective].label}（{effective}）。\n"
            "后续不带区服前缀的查询将优先使用该区服；发送「默认区服 清除」可恢复全局默认。"
        )
        eprefix = region_cmd_prefix(effective, default_region=effective)
        set_prompt = RichPrompt(
            plain_text=set_msg,
            markdown_text=escape_markdown(set_msg),
            buttons=(
                QQButton("绑定该服账号", "command", f"/{effective} 绑定 ", enter=False, style=1, button_id="bdon_bind_region"),
                QQButton("查资料", "command", f"/{eprefix}查资料", enter=True, style=0, button_id="bdon_profile"),
            ),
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
                    f"当前还没有绑定账号。发送「{prefix}绑定存档 资料ID」即可绑定。",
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
                    QQButton("添加/换绑", "command", f"/{prefix}绑定 ", enter=False, style=0, button_id="bdon_bind_id"),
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
        invite_url = await self._safe_invite_link() if actor.private else ""
        prompt = build_bind_status_prompt(
            rows,
            default_region=default_region,
            prefix=prefix,
            selected_region=selected or "",
            invite_url=invite_url,
            is_private=actor.private,
            has_cloud=True,
            notice=notice,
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
                target_row = matches[0] if matches else None
            if target_row is None or not isinstance(target_row.get("id"), int):
                not_found_msg = f"没有找到匹配的绑定账号；请先发送「{prefix}绑定列表」确认槽位或资料 ID。"
                not_found_prompt = RichPrompt(
                    plain_text=not_found_msg,
                    markdown_text=escape_markdown(not_found_msg),
                    buttons=(
                        QQButton("绑定列表", "command", "/绑定列表", enter=True, style=1, button_id="bdon_list_bindings"),
                        QQButton("用 ID 绑定", "command", f"/{prefix}绑定 ", enter=False, style=0, button_id="bdon_bind_id"),
                    ),
                )
                async for result in self._emit_prompt(event, not_found_prompt):
                    yield result
                return
            target_region = str(target_row.get("region") or region)
            updated = await cloud.set_primary_binding(
                target_row["id"], actor=actor, region=target_region
            )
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
            removed = False
            promoted_note = ""
            try:
                rows, default_region = await self._fetch_cloud_bindings(event, cloud, selected)
                targets: list[dict[str, Any]] = []
                if account_slot is not None:
                    row = self._select_cloud_binding_row(
                        rows,
                        selected,
                        slot=account_slot,
                        preferred_default_region=default_region or None,
                    )
                    if row is not None:
                        targets = [row]
                elif raw_target:
                    targets = [
                        row for row in rows
                        if str(row.get("profileId") or "") == raw_target
                        and (selected is None or row.get("region") == selected)
                    ]
                    if not targets:
                        yield event.plain_result(f"没有找到资料 ID 为 {raw_target} 的绑定记录。")
                        return
                else:
                    targets = [
                        row for row in rows
                        if row.get("region") in SAVE_SERVERS and (selected is None or row.get("region") == selected)
                    ]

                rows_by_id = {row.get("id"): row for row in rows if isinstance(row.get("id"), int)}
                for row in targets:
                    target = row.get("region")
                    bid = row.get("id")
                    if target in SAVE_SERVERS and type(bid) is int:
                        res = await cloud.delete_binding(bid, actor=actor, region=target)
                        removed = True
                        promoted_id = res.get("promotedBindingId") if isinstance(res, dict) else None
                        if isinstance(promoted_id, int) and promoted_id in rows_by_id:
                            prow = rows_by_id[promoted_id]
                            promoted_note = (
                                f" 原主号已解绑，已自动将{REGIONS[target].label}账号 "
                                f"{prow.get('profileId', '')} 递补为主号。"
                            )
            except BindingSlotError as exc:
                yield event.plain_result(str(exc))
                return
            except CloudError as exc:
                yield event.plain_result(self._cloud_error_text(exc))
                return
            if removed:
                unbind_msg = f"已解绑资料。{promoted_note}若需撤销平台上的存档授权，请在 bdon.moe 账号页操作。"
                unbind_prompt = RichPrompt(
                    plain_text=unbind_msg,
                    markdown_text=escape_markdown(unbind_msg),
                    buttons=(
                        QQButton("绑定列表", "command", "/绑定列表", enter=True, style=1, button_id="bdon_list_bindings"),
                        QQButton("绑定新账号", "command", f"/{prefix}绑定 ", enter=False, style=0, button_id="bdon_bind_id"),
                    ),
                )
                async for result in self._emit_prompt(event, unbind_prompt):
                    yield result
            else:
                yield event.plain_result("该范围内没有已绑定资料。")
            return

        tokens = tokenize_args(args)
        set_primary = False
        profile_tokens: list[str] = []
        for token in tokens:
            lowered = token.lower()
            if lowered in {"主号", "主號", "主", "primary", "main"}:
                set_primary = True
            else:
                profile_tokens.append(token.lstrip("#＃"))
        raw = profile_tokens[0] if profile_tokens else ""
        if not raw:
            invite_url = await self._safe_invite_link() if cloud is not None else ""
            if cloud is not None:
                selected = region if region_prefix else None
                try:
                    rows, default_region = await self._fetch_cloud_bindings(event, cloud, selected)
                except CloudError:
                    rows, default_region = [], ""
                notice = await self._legacy_migration_notice(actor, rows)
                if rows:
                    prompt = build_bind_status_prompt(
                        rows,
                        default_region=default_region,
                        prefix=prefix,
                        selected_region=selected or "",
                        invite_url=invite_url if actor.private else "",
                        is_private=actor.private,
                        has_cloud=True,
                        notice=notice,
                    )
                else:
                    prompt = build_bind_onboarding_prompt(
                        prefix=prefix,
                        invite_url=invite_url,
                        is_private=actor.private,
                        has_cloud=True,
                        notice=notice,
                    )
                async for result in self._emit_prompt(event, prompt):
                    yield result
                return

            local_rows: list[dict[str, Any]] = []
            try:
                for cand in ((region,) if region_prefix else ("tw", "jp", "en", "kr")):
                    item = await self.binding_store.get(actor, cand)
                    if item is not None:
                        local_rows.append(
                            {"id": 1, "region": cand, "profileId": item.profile_id, "slotOrder": 1, "isPrimary": True}
                        )
            except (OSError, ValueError):
                local_rows = []
            if local_rows:
                prompt = build_bind_status_prompt(
                    local_rows,
                    prefix=prefix,
                    selected_region=region if region_prefix else "",
                    is_private=actor.private,
                    has_cloud=False,
                )
            else:
                prompt = build_bind_onboarding_prompt(
                    prefix=prefix,
                    is_private=actor.private,
                    has_cloud=False,
                )
            async for result in self._emit_prompt(event, prompt):
                yield result
            return

        effective = region if region_prefix else (infer_profile_region(raw) or "jp")
        profile_id = validate_profile_id(effective, raw)
        if profile_id is None:
            fmt_prompt = build_bind_error_prompt(
                self._profile_id_format_text(effective, action="绑定"),
                prefix=prefix,
            )
            async for result in self._emit_prompt(event, fmt_prompt):
                yield result
            return

        display_name = ""
        slot_order: int | None = None
        is_primary: bool | None = None
        primary_row: dict[str, Any] | None = None
        default_region = ""
        notice = ""
        try:
            if cloud is not None:
                created = await cloud.create_binding(
                    actor.platform, actor.sender, effective, profile_id,
                    set_primary=set_primary, actor=actor,
                )
                if created.get("region") != effective or created.get("profileId") != profile_id:
                    raise CloudError("invalid binding response", code="protocol")
                display_name = str(created.get("displayName") or "").strip()
                raw_slot = created.get("slotOrder")
                slot_order = raw_slot if isinstance(raw_slot, int) and raw_slot > 0 else None
                raw_primary = created.get("isPrimary")
                is_primary = raw_primary if isinstance(raw_primary, bool) else None
                rows, default_region = await self._fetch_cloud_bindings(event, cloud)
                if is_primary is False:
                    region_rows = [row for row in rows if row.get("region") == effective]
                    primary_row = next((row for row in region_rows if row.get("isPrimary") is True), None)
                notice = await self._legacy_migration_notice(actor, rows)
            else:
                await self.binding_store.set(actor, SaveBinding(
                    effective, profile_id, SAVE_SERVERS[effective], datetime.now().isoformat(timespec="seconds")
                ))
        except CloudError as exc:
            if exc.not_found:
                not_found_msg = (
                    f"❌ 未在{REGIONS[effective].label}找到资料 ID {profile_id}（可能 ID 有误或未公开资料）。\n"
                    "请核对区服与 ID：繁中服(tw) 2 开头 11 位、国际服(en) 3 开头 11 位、韩服(kr) 4 开头 11 位；"
                    "日服请加 jp 前缀（如 jp 绑定 123456）。"
                )
                err_prompt = build_bind_error_prompt(not_found_msg, prefix=prefix, code="not_found")
            else:
                err_prompt = build_bind_error_prompt(
                    self._profile_error_text(exc), prefix=prefix, code=exc.code
                )
            async for result in self._emit_prompt(event, err_prompt):
                yield result
            return
        except (ValueError, OSError):
            yield event.plain_result("无法保存本地资料绑定，请稍后重试。")
            return

        invite_url = await self._safe_invite_link() if (actor.private and cloud is not None) else ""
        prompt = build_bind_success_prompt(
            region=effective,
            profile_id=profile_id,
            display_name=display_name,
            slot_order=slot_order,
            is_primary=is_primary,
            primary_row=primary_row,
            default_region=default_region,
            invite_url=invite_url,
            is_private=actor.private,
            has_cloud=cloud is not None,
            notice=notice,
        )
        async for result in self._emit_prompt(event, prompt):
            yield result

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
    ):
        client = self._get_online_client()
        if client is None:
            yield event.plain_result(self._missing_secret_text())
            return
        actor = actor_from_event(event)
        user_key = actor.storage_key if actor else self._gacha_user(event)
        query = self._first_arg(args)
        if kind == "song_progress" and (actor is None or not actor.private):
            yield event.plain_result("歌曲进度仅可在私聊查询；使用前需在 bdon.moe 账号页授权存档。")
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
            ):
                yield result
            return

        profile_id = query or (binding.profile_id if binding else "")
        if not profile_id:
            notice = await self._legacy_migration_notice(actor)
            async for result in self._emit_unbound_prompt(
                event,
                self._profile_usage_text(_display_prefix(region_prefix)) + notice,
                prefix=_display_prefix(region_prefix),
                actor=actor,
                cloud=self._get_cloud_client(),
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
                    f"{REGIONS[region].label} 数据暂不可用：{exc}"
                )
                return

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
    ):
        wait = self._profile_cooldown(user_key)
        if wait:
            yield event.plain_result(f"查询太频繁，请 {wait} 秒后再试。")
            return
        try:
            bundle = await self._fetch_profile_bundle(
                client, region, profile_id, dataset
            )
        except (ProfileError, CloudError) as exc:
            yield event.plain_result(self._profile_error_text(exc))
            return
        except Exception as exc:  # noqa: BLE001 - a bad payload must not kill the command
            logger.exception("[bdon] profile fetch failed")
            yield event.plain_result(f"读取玩家资料失败：{exc}")
            return

        summary: SaveSummary | None = None
        access: SaveAccess | None = None
        actor = actor_from_event(event)
        save_note = "当前显示公开资料；存档进度需在私聊查询并在 bdon.moe 账号页授权存档。"
        if actor and actor.private and binding and binding.region == region and binding.profile_id == profile_id:
            try:
                summary, access = await self._get_save_summary(
                    event, actor, client, binding, dataset, region, script,
                    cloud_binding_id=cloud_binding_id,
                )
            except SaveError as exc:
                save_note = str(exc)
            except CloudError as exc:
                save_note = self._save_profile_error_text(exc)
            except Exception:  # noqa: BLE001 - keep the profile page renderable
                logger.warning("[bdon] save summary unavailable")
                save_note = "存档进度暂不可用。"
            else:
                save_note = "；".join(summary.issues)

        background = await self._profile_background(client, region, profile_id)
        context = self._profile_context(
            region,
            script,
            dataset,
            bundle,
            summary,
            background,
            save_note,
        )
        profile_obj = getattr(bundle, "profile", None)
        total_card_pages = getattr(profile_obj, "profile_card_pages", 0)
        if isinstance(context, dict) and total_card_pages > 1:
            extra_cards = await self._profile_extra_cards(
                client, region, profile_id, total_card_pages
            )
            if extra_cards:
                cards = list(context.get("profile_cards") or [])
                cards.extend(extra_cards)
                context["profile_cards"] = cards
        try:
            if access is not None:
                current = await self._private_access(event, client, actor, access.binding_id, region)
                if current != access:
                    raise self._proof_required()
            path = await self.renderer.render(
                "profile.html", context, width=PROFILE_WIDTH, image_type="jpeg",
                quality=PROFILE_JPEG_QUALITY, scale="high",
                **({"cache_ttl": 0} if access is not None else {}),
            )
            if access is not None:
                current = await self._private_access(event, client, actor, access.binding_id, region)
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
        profile = await client.profile(region, profile_id)
        # ``players`` is the authoritative accountId -> playerId mapping; the
        # profile's own ``id`` is the fallback when the batch row is missing.
        player_id = profile.player_id
        level: int | None = None
        avatar_id: int | None = None
        try:
            players = await client.players(region, [profile_id])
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
        except (ProfileError, CloudError) as exc:
            complete = exc.not_found and complete
            logger.info("[bdon] level unavailable for %s/%s: %s", region, profile_id, exc)
        favorites: int | None = None
        try:
            favorites = await client.favorites(region, player_id)
        except (ProfileError, CloudError) as exc:
            complete = exc.not_found and complete
            logger.info("[bdon] favorites unavailable for %s/%s: %s", region, profile_id, exc)
        deck = None
        if event_id is not None:
            try:
                deck = await client.event_deck(region, event_id, player_id)
            except (ProfileError, CloudError) as exc:
                complete = exc.not_found and complete
                logger.info("[bdon] deck unavailable for %s/%s: %s", region, profile_id, exc)
        bundle = ProfileBundle(
            profile=profile,
            favorites=favorites,
            level=level,
            deck=deck,
            fetched_at=time.time(),
            avatar_id=avatar_id,
            event_id=event_id,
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
                    "[bdon] profile card unavailable for %s/%s: %s",
                    region,
                    profile_id,
                    exc,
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
        try:
            files = sorted(
                self.profile_card_dir.glob("*.png"),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return
        cutoff = time.time() - 7 * 24 * 3600
        for index, path in enumerate(files):
            try:
                if index >= 120 or path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                continue

    async def _character_rank_rows(
        self, region: str, script: str
    ) -> list[tuple[int, int]]:
        rows = self.manager.read_table(region, "MasterCharacterRank")
        if not rows:
            # Older installs synced before this table was listed as optional;
            # one forced sync fills it without another manual 同步数据.
            try:
                await self.manager.get_dataset(region, script, force_sync=True)
                rows = self.manager.read_table(region, "MasterCharacterRank")
            except Exception as exc:  # noqa: BLE001 - ranks are optional
                logger.info("[bdon] character rank table unavailable: %s", exc)
        return parse_rank_rows(rows)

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
    ) -> tuple[SaveSummary, SaveAccess]:
        if cloud_binding_id is None or client is not self._get_cloud_client():
            raise self._proof_required()
        access = await self._private_access(event, client, actor, cloud_binding_id, region)
        if access.profile_id != binding.profile_id:
            raise self._proof_required()
        if not access.snapshot_version:
            raise SaveError("已授权存档，但还没有当前存档，请先在私聊发送「导入存档」。")
        key = (id(client), actor, access, script)
        ttl = max(1, _as_int(self.config.get("save_cache_minutes"), 10)) * 60
        cached = self._save_summaries.get(key)
        if cached is not None and time.time() - cached.fetched_at < ttl:
            self._save_summaries.move_to_end(key)
            return cached, access

        progression = await client.save_progression(
            cloud_binding_id, refresh=False, auto_import=False, actor=actor, region=region,
        )
        if not access.matches(progression):
            raise self._proof_required()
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
                except (TypeError, ValueError):
                    level_value = float(difficulty.level)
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
        if deck is None:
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
        return {
            "name": deck.name or "活动编队",
            "total_power": deck.total_power,
            "slots": slots,
        }

    def _profile_context(
        self,
        region: str,
        script: str,
        dataset: Any,
        bundle: ProfileBundle,
        summary: SaveSummary | None,
        background: str,
        save_note: str,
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
        band_rows = build_band_rows(
            dataset, summary, self.manager.read_table, region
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
                value = float(level.get("level_value") or 0)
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
        overview = build_profile_overview(
            dataset, summary, deck.get("total_power") if deck else None
        )
        current_event = next((event for event in dataset.events if event.id == bundle.event_id), None)
        return {
            "region": region_profile,
            "page_title": f"{bundle.profile.name} · 玩家资料 · 汐见萤Bot",
            "background": background,
            "profile_cards": [{"page": 1, "src": background}] if background else [],
            "player": bundle.profile,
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
    ):
        prefix = _display_prefix(region_prefix)
        actor = actor_from_event(event)
        if actor is None or not actor.private or client is not self._get_cloud_client():
            yield event.plain_result("歌曲进度仅可在私聊查询；开放平台直连只支持公开查询，存档功能需要 ournotes-cloud。")
            return
        if binding is None:
            async for result in self._emit_unbound_prompt(
                event,
                f"还没有绑定存档。请先发送「{prefix}绑定存档 资料ID」，"
                "并在授权页选择要授权的存档。",
                prefix=prefix,
                actor=actor,
                cloud=self._get_cloud_client(),
            ):
                yield result
            return
        if query and query != binding.profile_id:
            yield event.plain_result(
                "查询目标和当前绑定不一致；"
                f"如需查询其他玩家，请先发送「{prefix}绑定存档 {query}」。"
            )
            return
        if binding.region != region:
            if region_prefix:
                yield event.plain_result(
                    f"该存档属于{REGIONS[binding.region].label}，"
                    f"请使用对应区服前缀查询。"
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
                    f"{REGIONS[region].label} 数据暂不可用：{exc}"
                )
                return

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

        songs = summarize_songs(summary.song_progress, self._song_charts(dataset))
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
            dt=now_label(REGIONS[region].timezone),
        )
        try:
            current = await self._private_access(event, client, actor, access.binding_id, region)
            if current != access:
                raise self._proof_required()
            path = await self.renderer.render(
                "song_progress.html", context, width=LIST_WIDTH, image_type="jpeg",
                quality=LIST_JPEG_QUALITY, scale=LIST_SCALE, cache_ttl=0,
            )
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

    # -- cloud save import / raw profile card / ranking / deck -----------------
    async def _handle_import_save(
        self, event: AstrMessageEvent, region: str, region_prefix: str,
        *, account_slot: int | None = None,
    ):
        actor = actor_from_event(event)
        if actor is None or not actor.private:
            yield event.plain_result("导入存档仅可在私聊操作，且需要 ournotes-cloud 与 bdon.moe 存档授权。")
            return
        cloud = self._get_cloud_client()
        if cloud is None:
            yield event.plain_result(self._missing_cloud_text())
            return
        prefix = _display_prefix(region_prefix)
        preferred_default = self._user_default_regions.get(actor.storage_key, "")
        try:
            row = await self._resolve_cloud_binding_slot(
                event, cloud, region if region_prefix else None,
                slot=account_slot, preferred_default_region=preferred_default or None,
            )
            if row is None or type(row.get("id")) is not int:
                notice = await self._legacy_migration_notice(actor)
                async for result in self._emit_unbound_prompt(
                    event,
                    f"请先发送「{prefix}绑定存档 资料ID」。{notice}",
                    prefix=prefix,
                    actor=actor,
                    cloud=cloud,
                ):
                    yield result
                return
            target = row["region"]
            bid = row["id"]
            before = await self._private_access(event, cloud, actor, bid, target)
            if before.profile_id != row.get("profileId"):
                raise self._proof_required()
            data = await cloud.import_save(bid, actor=actor, region=target)
            current = await self._private_access(event, cloud, actor, bid, target)
            if not before.same_binding(current) or not current.snapshot_version or not current.matches(data):
                raise self._proof_required()
        except BindingSlotError as exc:
            yield event.plain_result(str(exc))
            return
        except CloudError as exc:
            async for result in self._emit_save_error(event, exc, prefix=prefix, actor=actor):
                yield result
            return
        members = _as_int(data.get("memberCardCount"), 0)
        supports = _as_int(data.get("supportCardCount"), 0)
        slot_note = f"（u{account_slot}）" if account_slot is not None else ""
        yield event.plain_result(f"存档导入完成{slot_note}。成员卡：{members} 张 · 支援卡：{supports} 张。")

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
        tokens = tokenize_args(args)
        binding = None
        page = 1
        query = tokens[0].lstrip("#＃") if tokens else ""
        page_or_id = len(tokens) == 1 and tokens[0].isdigit() and int(tokens[0]) <= 50
        if len(tokens) >= 2 and tokens[-1].isdigit():
            page = max(1, min(50, int(tokens[-1])))
        elif not tokens or page_or_id:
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
                if not page_or_id:
                    yield event.plain_result(self._cloud_error_text(exc))
                    return
            if binding and page_or_id:
                page, query = max(1, int(tokens[0])), ""

        profile_id = query or (binding.profile_id if binding else "")
        if not profile_id:
            yield event.plain_result(
                f"用法：{prefix}名片原图 [资料ID] [页码]，或先发送「{prefix}绑定存档 资料ID」。"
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
        path = self.profile_card_dir / f"raw-{effective}-{normalised}-{page}.png"
        await asyncio.to_thread(_write_bytes_atomic, path, raw)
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
        if parse_event_selector(token) is None:
            event_id = parse_event_id(token)
            if event_id is None:
                return "", "活动 ID 必须是正整数，也可用当期/上期/下期。"
            return str(event_id), None
        try:
            calendar = await self._load_event_calendar(region, script)
            selected = resolve_event_selector(calendar, token, timezone_name=REGIONS[region].timezone)
        except EventSelectorError as exc:
            return "", self._event_selector_hint(exc, prefix)
        return str(selected.id), None

    async def _handle_cloud_query(
        self,
        event: AstrMessageEvent,
        region: str,
        region_prefix: str,
        kind: str,
        args: str,
        script: str = "cn",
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
                yield event.plain_result(self._cloud_error_text(exc))
            except ProfileError as exc:
                yield event.plain_result(self._profile_error_text(exc))
            return

        if cloud is None:
            yield event.plain_result(self._missing_cloud_text())
            return

        try:
            if kind == "ranking":
                if not tokens:
                    yield event.plain_result(
                        f"用法：{prefix}查榜 <活动ID|当期/上期/下期> [名次，如 1,10,100 / 1-10 / 1k] [5m|1h|1d]\n"
                        f"不填名次时显示常用档位（{len(DEFAULT_RANKS)} 档，最多 {MAX_RANKS} 个），"
                        f"曲线默认 1h 粒度。"
                    )
                    return
                event_id_raw, error = await self._resolve_event_arg(region, script, tokens[0], prefix)
                if error:
                    yield event.plain_result(error)
                    return
                rest = list(tokens[1:])
                step = "1h"
                if rest and rest[-1].lower() in {"5m", "1h", "1d"}:
                    step = rest.pop().lower()
                # Accepts space-separated ranks ("/榜线 100 1000") as well as "1-10,20,1k".
                try:
                    ranks = parse_rank_spec(" ".join(rest) if rest else None)
                except RankSpecError as exc:
                    yield event.plain_result(f"名次参数有误：{exc}")
                    return
                source, data = await _ranking_line_or_snapshot(
                    cloud, region, int(event_id_raw), format_rank_spec(ranks)
                )
                history_data: dict[str, Any] | None = None
                if source == "line" and callable(getattr(cloud, "ranking_history", None)):
                    history_ranks = _select_chart_ranks(ranks, limit=5)
                    if history_ranks:
                        try:
                            async with asyncio.timeout(1.5):
                                candidate = await cloud.ranking_history(
                                    region, int(event_id_raw), format_rank_spec(history_ranks), step
                                )
                            if isinstance(candidate, dict) and candidate.get("series"):
                                history_data = candidate
                        except Exception:  # noqa: BLE001 - best-effort chart enrichment
                            history_data = None
                # Image first, text fallback: a failed render must never hide
                # the data the cloud already returned.
                try:
                    context = self._ranking_context(
                        region, script, region_prefix, event_id_raw, data, source, history_data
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
                        self._format_ranking_line(region, event_id_raw, data)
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
        except Exception as exc:  # noqa: BLE001
            logger.exception("[bdon] cloud query %s failed", kind)
            yield event.plain_result(f"查询失败：{exc}")

    def _ranking_context(
        self,
        region: str,
        script: str,
        region_prefix: str,
        event_id: str,
        data: dict[str, Any],
        source: str,
        history_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build the bounded, identity-free-by-default ranking image context."""
        context = self._base_context(
            region,
            script,
            region_prefix,
            f"查榜 · 活动 {event_id}",
            KIND_ACCENTS["ranking"],
            page_width=LIST_WIDTH,
        )
        line = source == "line"
        tz = REGIONS[region].timezone
        show_names = not line and self.config.get("ranking_show_names") is True
        rows = _ordered_ranking_rows(data.get("tiers" if line else "ranking"))
        tiers: list[dict[str, Any]] = []
        previous: int | None = None
        previous_sample = False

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
            }
            if show_names and score is not None and isinstance(row.get("profile"), dict):
                name = row["profile"].get("name")
                if isinstance(name, str):
                    tier["name"] = name.strip()[:64]
            tiers.append(tier)

        # Bound formatted labels as well as rows; escaped user text contributes
        # to both the HTML and the serialized render request (A1).
        event_name = data.get("eventName")
        window_start = time_label(data.get("startAt"))
        window_end = time_label(data.get("endAt"))
        history_charts: list[dict[str, Any]] = []
        if isinstance(history_data, dict) and history_data.get("series"):
            history_view = _build_ranking_history_view(
                history_data,
                tz,
                str(history_data.get("step") or "1h"),
                max_curves=5,
                score_height=220,
                speed_height=200,
            )
            if history_view["score_chart"]["curves"] or history_view["speed_chart"]["curves"]:
                history_charts = [history_view["score_chart"], history_view["speed_chart"]]
        context.update(
            {
                "event_id": event_id,
                "event_name": event_name.strip()[:128] if isinstance(event_name, str) else "",
                "mode": source,
                "mode_label": "当前线" if line else "实时快照",
                "tiers": tiers,
                "tier_total": len(rows),
                "sampled_label": time_label(data.get("sampledAt") if line else data.get("snapshotObservedAt")),
                "supplemented": line and bool(data.get("snapshotObservedAt")),
                "stale": bool(data.get("stale")),
                "stale_seconds": max(0, _ranking_int(data.get("staleSeconds")) or 0),
                "window_label": f"{window_start} ~ {window_end}" if window_start and window_end else "",
                "show_names": show_names,
                "history_charts": history_charts,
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
    def _format_ranking_line(region: str, event_id: str, data: dict[str, Any]) -> str:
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
        for index, card in enumerate(deck.get("cards") or [], start=1):
            if not isinstance(card, dict):
                continue
            member = card.get("memberCard") or {}
            support = card.get("supportCard") or {}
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

    async def _wait_deck_job(
        self, cloud: CloudClient, job_id: str, seconds: int, *, actor: Actor, region: str,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + seconds
        data: dict[str, Any] = {}
        while time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            data = await cloud.get_deck_job(job_id, actor=actor, region=region)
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
        access = await self._private_access(event, cloud, actor, binding_id, target)
        if not access.snapshot_version or not access.matches(data, include_profile=False):
            raise self._proof_required()
        return access

    async def _prepare_deck_reply(
        self, event: AstrMessageEvent, cloud: CloudClient, actor: Actor,
        data: dict[str, Any], region: str | None, script: str,
    ) -> tuple[str, Any]:
        access = await self._deck_access(event, cloud, actor, data, region)
        reply = await self._deck_reply(data, script=script)
        if await self._private_access(event, cloud, actor, access.binding_id, access.region) != access:
            raise self._proof_required()
        return reply

    async def _deck_reply(
        self, data: dict[str, Any], *, script: str = "simplified"
    ) -> tuple[str, Any]:
        early = deck_early_text(data)
        if early:
            return "text", early
        region = str(data.get("region") or "tw")
        catalog = await self._deck_catalog(region)
        asset_base = str(self.config.get("asset_base") or DEFAULT_ASSET_BASE)
        view = build_deck_view(
            data,
            catalog,
            default_region=region,
            asset_base=asset_base,
            script=script,
        )
        if self._deck_image_enabled(self.config):
            width = max(
                720, min(1600, _as_int(self.config.get("deck_render_width"), DECK_WIDTH))
            )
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
                )
                if path:
                    return "image", path
            except Exception as exc:  # noqa: BLE001 - text fallback keeps deck usable
                logger.warning("[bdon] deck render failed; using text")
        return "text", format_deck_text(view)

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
        if kind not in {"deck_songs", "deck_events"} and (actor is None or not actor.private):
            yield event.plain_result("组卡与组卡结果仅可在私聊使用，且需要 ournotes-cloud 与 bdon.moe 存档授权。")
            return
        cloud = self._get_cloud_client()
        if cloud is None:
            yield event.plain_result(self._missing_cloud_text())
            return
        prefix = _display_prefix(region_prefix)

        try:
            if kind == "deck_result":
                job_id = self._first_arg(args)
                if not job_id:
                    yield event.plain_result(f"用法：{prefix}组卡结果 <任务ID>")
                    return
                requested = region if region_prefix else None
                data = await cloud.get_deck_job(job_id, actor=actor, region=requested)
                if data.get("id") != job_id:
                    raise self._proof_required()
                reply_kind, payload = await self._prepare_deck_reply(event, cloud, actor, data, requested, script)
                if reply_kind == "image":
                    yield event.image_result(str(payload))
                else:
                    yield event.plain_result(payload)
                return

            if kind == "deck_songs":
                catalog = await self._deck_catalog(region)
                songs = list((catalog.get("_musics") or {}).values())
                if not songs:
                    yield event.plain_result(
                        "组卡目录暂不可用；请确认云端已配置 HANEOKA_WORKER_URL。"
                    )
                    return
                keyword = " ".join(tokenize_args(args)).strip()
                matched = find_deck_songs(catalog, keyword) if keyword else songs
                if not matched:
                    yield event.plain_result(f"没有找到包含「{keyword}」的歌曲。")
                    return
                lines = [f"{REGIONS[region].label} 歌曲（{len(matched)} 首）"]
                for song in matched[:15]:
                    title = pick_deck_name(song.get("title")) or f"#{song.get('id')}"
                    phonetic = pick_deck_name(song.get("phonetic"))
                    difficulties = "/".join(
                        {"easy": "EZ", "normal": "NM", "hard": "HD", "expert": "EX"}.get(
                            str(value), str(value)
                        )
                        for value in song.get("difficulties") or []
                    )
                    suffix = f"  {phonetic}" if phonetic and phonetic != title else ""
                    lines.append(f"{song.get('id')}  {title}{suffix}  [{difficulties}]")
                if len(matched) > 15:
                    lines.append(f"…… 还有 {len(matched) - 15} 首，请输入更具体的关键词")
                lines.append("组卡：组卡 [活动] [歌曲] [难度] [类型] [条件]")
                yield event.plain_result("\n".join(lines))
                return

            if kind == "deck_events":
                catalog = await self._deck_catalog(region)
                events = catalog.get("events") or []
                if not events:
                    yield event.plain_result(
                        "组卡目录暂不可用；请确认云端已配置 HANEOKA_WORKER_URL。"
                    )
                    return
                lines = [f"{REGIONS[region].label} 活动（{len(events)}）"]
                # Only mark 当期 when the same calendar used by 组卡 is available.
                current_id = None
                if self.manager.has_required_data(region):
                    current, _ = await self._resolve_event_arg(region, script, "当期", prefix)
                    current_id = int(current) if current else None
                for item in events:
                    start = str(item.get("startAt") or "")[:10]
                    end = str(item.get("endAt") or "")[:10]
                    marker = " · 当期" if item.get("id") == current_id else ""
                    challenges = [
                        row
                        for row in catalog.get("challengeMusics") or []
                        if row.get("eventId") == item.get("id")
                    ]
                    challenge_text = ""
                    if challenges:
                        names = []
                        for row in challenges[:4]:
                            song = (catalog.get("_musics") or {}).get(row.get("musicId")) or {}
                            names.append(
                                f"{pick_deck_name(song.get('title')) or row.get('musicId')}"
                                f"({row.get('musicId')})"
                            )
                        challenge_text = " · 挑战曲 " + " / ".join(names)
                    lines.append(
                        f"活动 {item.get('id')} · 徽章 {item.get('itemId') or '-'} · {start} ~ {end}"
                        f"{marker}{challenge_text}"
                    )
                lines.append("组卡：组卡 [当前|活动ID] [歌曲] [难度] [类型] [条件]")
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
                async for result in self._emit_unbound_prompt(
                    event,
                    f"请先发送「{prefix}绑定存档 <资料ID>」并「{prefix}导入存档」。{notice}",
                    prefix=prefix,
                    actor=actor,
                    cloud=cloud,
                ):
                    yield result
                return
            target_region = str(row.get("region") or requested_region or region)
            if requested_region and requested_region != target_region:
                async for result in self._emit_unbound_prompt(
                    event,
                    f"请先发送「{requested_region} 绑定存档 <资料ID>」并导入该区服的存档。",
                    prefix=f"{requested_region} ",
                    actor=actor,
                    cloud=cloud,
                ):
                    yield result
                return
            access = await self._private_access(event, cloud, actor, row["id"], target_region)
            if access.profile_id != row.get("profileId"):
                raise self._proof_required()
            if not access.snapshot_version:
                need_import_msg = "已授权存档，请先在私聊导入当前存档再组卡。"
                import_prompt = RichPrompt(
                    plain_text=need_import_msg,
                    markdown_text=escape_markdown(need_import_msg),
                    buttons=(
                        QQButton("导入存档", "command", f"/{prefix}导入存档", enter=True, style=1, button_id="bdon_import_save"),
                    ),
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
                    "组卡目录暂不可用；请确认云端已配置 HANEOKA_WORKER_URL。"
                )
                return
            vip_rank = max(1, min(100, _as_int(self.config.get("deck_vip_rank"), 1)))
            default_goal = DECK_VARIANTS.get(kind)
            variant_usage = DECK_VARIANT_USAGE.get(kind, "")

            def _usage_error(exc: DeckUsageError) -> str:
                message = str(exc)
                return f"{message}\n\n{variant_usage}" if variant_usage else message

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
                yield event.plain_result(_usage_error(exc))
                return

            data = await cloud.create_deck_job(
                binding_id=row["id"],
                event_id=parsed["eventId"],
                song_id=parsed["songId"],
                difficulty=parsed["difficulty"],
                goal=parsed["goal"], actor=actor, region=target_region,
            )
            if not access.matches(data, include_profile=False):
                raise self._proof_required()
            status = str(data.get("status") or "")
            if status == "unavailable":
                await self._deck_access(event, cloud, actor, data, target_region)
                yield event.plain_result(
                    "组卡服务尚未配置（HANEOKA_WORKER_URL 为空）。\n"
                    "云后端已收到请求，但还没有接上 Haneoka worker。"
                )
                return

            job_id = str(data.get("id") or "")
            wait_seconds = self._deck_wait_seconds(self.config)
            if wait_seconds > 0 and status not in {"done", "failed"} and job_id:
                data = await self._wait_deck_job(cloud, job_id, wait_seconds, actor=actor, region=target_region) or data
                status = str(data.get("status") or "")

            if status == "done":
                reply_kind, payload = await self._prepare_deck_reply(
                    event, cloud, actor, data, target_region,
                    resolve_region(target_region)[1] if target_region != "tw" else script,
                )
                if reply_kind == "image":
                    yield event.image_result(str(payload))
                else:
                    yield event.plain_result(payload)
                return

            await self._deck_access(event, cloud, actor, data, target_region)
            early = deck_early_text(data)
            if early:
                yield event.plain_result(early)
                return

            event_prefix = f"活动 {parsed['eventId']} · " if parsed["eventId"] else ""
            label = parsed["label"]
            subject = parsed["subject"]
            tail = "" if label == subject else f" · {label}"
            consumption = parsed["goal"].get("consumption")
            goal_kind = parsed["goal"].get("kind")
            goal_metric = parsed["goal"].get("metric")
            if goal_kind == "challengeSkip" or (
                goal_kind == "challenge" and goal_metric in {"eventPoints", "eventItems"}
            ):
                extra = f" · 消耗 {consumption} CP" if consumption else ""
            else:
                extra = f" · 加成 {consumption}" if consumption else ""
            yield event.plain_result(
                f"已提交组卡任务：{job_id}\n"
                f"{event_prefix}{subject}{tail}{extra}\n"
                f"任务还在计算；发送「组卡结果 {job_id}」查看。"
            )
        except BindingSlotError as exc:
            yield event.plain_result(str(exc))
        except CloudError as exc:
            async for result in self._emit_save_error(event, exc, prefix=prefix, actor=actor):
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
    def _render_version(self, context: dict[str, Any]) -> int:
        region = getattr(context.get("region"), "key", "")
        return self.manager.render_generation(region)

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
        """The command guide, passing registry-driven help groups in context."""
        prefix = _display_prefix(region_prefix)
        context = self._base_context(
            region,
            script,
            region_prefix,
            "帮助",
            KIND_ACCENTS["help"],
            page_width=LIST_WIDTH,
        )
        context["help_groups"] = help_groups(prefix)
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
        context["stats"] = await asyncio.to_thread(catalog_stats, dataset)
        return await self.renderer.render(
            "catalog.html",
            context,
            width=LIST_WIDTH,
            image_type="jpeg",
            quality=LIST_JPEG_QUALITY,
            scale=LIST_SCALE,
        )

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
        items = unique_by_id(dataset.items_for(kind))
        if kind == "event" and list_label:
            resolved = cap_items(Resolved(mode="list", items=items, total=len(items)), LIST_ITEM_LIMIT)
            browse = None
        else:
            resolved, browse = self._resolve_query(region, items, kind, args, public=True)
        prefix = _display_prefix(region_prefix)
        command = f"{prefix}{KIND_COMMANDS[kind]}"
        label = KIND_LABELS[kind]
        no_data = f"{REGIONS[region].label}暂无{label}数据，请让管理员发送「同步数据」后重试。"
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
        id_overrides = public_id_overrides(items, rows)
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
    ) -> str | Path:
        resolved, browse = self._resolve_query(region, dataset.items_for(kind), kind, args)
        return await self._render_resolved_query(
            region, script, region_prefix, dataset, kind, resolved, browse=browse,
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
