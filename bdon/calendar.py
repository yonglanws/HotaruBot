"""Event-calendar helpers: ranking import payloads and 当期/上期/下期 selectors."""

from __future__ import annotations

import unicodedata
from datetime import datetime, timezone as dt_timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import parse_date
from .numeric import parse_digits


def _region_tz(name: str | None) -> tzinfo:
    try:
        return ZoneInfo(name or "UTC")
    except ZoneInfoNotFoundError:
        return dt_timezone.utc


def _aware(value: datetime | None, timezone: str | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=_region_tz(timezone))
    return value


def _catalog_date(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    # Older worker catalogs also accept minute precision; MasterData and the
    # worker both use the game's local wall time rather than Unix timestamps.
    text = value.strip()
    if " " in text and text.count(":") == 1:
        text += ":00"
    return parse_date(text)


def event_unix_seconds(
    event: Any, *, timezone_name: str | None = None,
) -> tuple[int, int, int] | None:
    """Return an event's valid ``(startAt, endAt, displayEndAt)`` in Unix seconds."""
    if isinstance(event, dict):
        start, end, display = (_catalog_date(event.get(key)) for key in ("startAt", "endAt", "displayEndAt"))
    else:
        timezone_name = timezone_name or getattr(event, "timezone", None)
        start = getattr(event, "start_dt", None)
        end = getattr(event, "end_dt", None)
        display = getattr(event, "display_end_dt", None)
    start = _aware(start, timezone_name)
    end = _aware(end, timezone_name)
    if start is None or end is None:
        return None
    start_ts, end_ts = int(start.timestamp()), int(end.timestamp())
    if start_ts <= 0 or end_ts <= start_ts:
        return None
    display = _aware(display, timezone_name)
    display_ts = int(display.timestamp()) if display is not None else 0
    return start_ts, end_ts, display_ts


def build_ranking_events(events: list[Any]) -> tuple[list[dict[str, Any]], int]:
    """Builds the ``/v1/ranking/events/sync`` payload.

    Returns ``(payload, skipped)`` where ``skipped`` counts events without a
    usable ID and start/end. Events are sorted by ID so repeated syncs are stable.
    """
    payload: list[dict[str, Any]] = []
    skipped = 0
    for event in events:
        event_id = getattr(event, "id", None)
        window = event_unix_seconds(event)
        if type(event_id) is not int or event_id <= 0 or window is None:
            skipped += 1
            continue
        start_ts, end_ts, display_ts = window
        payload.append(
            {
                "eventId": event_id,
                "name": str(getattr(event, "name", "") or ""),
                "eventType": int(getattr(event, "event_type", 0) or 0),
                "startAt": start_ts,
                "endAt": end_ts,
                "displayEndAt": display_ts,
                # _isRankingDisabled is inverted into Event.ranking_score when
                # MasterData is parsed; the import must carry it explicitly so
                # the sampler never polls a no-ranking event.
                "rankingEnabled": bool(getattr(event, "ranking_score", True)),
            }
        )
    payload.sort(key=lambda item: item["eventId"])
    return payload, skipped


# Shared by all commands that accept relative event selectors.
EVENT_SELECTORS = {
    "当期": 0,
    "當期": 0,
    "当前": 0,
    "當前": 0,
    "本期": 0,
    "这期": 0,
    "這期": 0,
    "current": 0,
    "上期": -1,
    "前一期": -1,
    "下期": 1,
    "下一期": 1,
}


class EventSelectorError(ValueError):
    """A missing calendar or a selector outside the available range."""


def parse_event_selector(token: str) -> int | None:
    """Recognize selector words and signed offsets, not bare event IDs."""
    text = unicodedata.normalize("NFKC", token).strip().lower()
    if text in EVENT_SELECTORS:
        return EVENT_SELECTORS[text]
    digits = text[1:]
    if text.startswith(("+", "-")) and digits.isdecimal():
        parsed = parse_digits(text, max_digits=9, signed=True)
        if parsed is None:
            return -100 if text[0] == "-" else 100
        return parsed
    return None


def parse_event_id(token: str) -> int | None:
    """Recognize a positive int64 ID with an optional (full-width) hash."""
    text = unicodedata.normalize("NFKC", token).strip().lstrip("#")
    if not text.isdecimal():
        return None
    event_id = parse_digits(text, max_digits=19)
    return event_id if event_id is not None and 0 < event_id <= 2**63 - 1 else None


def current_arena_season(
    seasons: list[dict[str, Any]],
    *,
    timezone_name: str = "UTC",
    now: datetime | None = None,
) -> int | None:
    """Select only a currently valid MasterArenaSeason in the server's timezone."""
    current = _aware(now if now is not None else _utc_now(), timezone_name)
    assert current is not None
    current_ts = int(current.timestamp())
    candidates: list[tuple[int, int]] = []
    for season in seasons:
        if not isinstance(season, dict):
            continue
        season_id = parse_event_id(str(season.get("_id") or ""))
        window = event_unix_seconds(
            {"startAt": season.get("_startAt"), "endAt": season.get("_endAt")},
            timezone_name=timezone_name,
        )
        if season_id is not None and window is not None:
            start, end, _ = window
            if start <= current_ts <= end:
                candidates.append((start, season_id))
    return max(candidates)[1] if candidates else None


def _utc_now() -> datetime:
    return datetime.now(dt_timezone.utc)


def resolve_event_selector(
    events: list[Any],
    token: str,
    now: datetime | None = None,
    *,
    timezone_name: str | None = None,
) -> Any:
    """Resolve from valid start/end windows in ascending (start, event ID) order.

    The anchor is the first ongoing event (end second inclusive), else the
    nearest upcoming event, else the most recently ended by end time. Offsets
    walk that same sorted calendar; displayEndAt never affects the selection.
    """
    offset = parse_event_selector(token)
    if offset is None:
        raise ValueError("not an event selector")
    outside = f"没有找到「{token[:16]}」对应的活动：超出活动日历范围。"
    if abs(offset) > 99:
        raise EventSelectorError(outside)
    windows: list[tuple[int, int, int, Any]] = []
    for event in events:
        event_id = event.get("id") if isinstance(event, dict) else getattr(event, "id", None)
        window = event_unix_seconds(event, timezone_name=timezone_name)
        if window is not None and type(event_id) is int and event_id > 0:
            start, end, _ = window
            windows.append((start, event_id, end, event))
    if not windows:
        raise EventSelectorError("活动日历不可用（没有带有效日期的活动）。")
    windows.sort(key=lambda item: (item[0], item[1]))
    current = _aware(now if now is not None else _utc_now(), timezone_name)
    assert current is not None
    current_ts = int(current.timestamp())
    index = next(
        (i for i, (start, _, end, _) in enumerate(windows) if start <= current_ts <= end),
        None,
    )
    if index is None:
        index = next((i for i, row in enumerate(windows) if row[0] > current_ts), None)
    if index is None:
        index = max(range(len(windows)), key=lambda i: (windows[i][2], i))
    target = index + offset
    if not 0 <= target < len(windows):
        raise EventSelectorError(outside)
    return windows[target][3]
