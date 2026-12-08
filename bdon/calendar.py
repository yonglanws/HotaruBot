"""Event-calendar helpers: ranking import payloads and 当期/上期/下期 selectors."""

from __future__ import annotations

from datetime import datetime, timezone as dt_timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _region_tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def _aware(value: datetime | None, timezone: str | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=_region_tz(timezone))
    return value


def event_unix_seconds(event: Any) -> tuple[int, int, int] | None:
    """Returns ``(startAt, endAt, displayEndAt)`` in Unix seconds.

    MasterData stores event times as local strings; the plugin already parsed
    them with the region timezone. Events without a start or end are not
    importable — the ranking service requires a real window and must not treat
    0 as a sentinel.
    """
    tz_name = getattr(event, "timezone", None) or "UTC"
    start = _aware(getattr(event, "start_dt", None), tz_name)
    end = _aware(getattr(event, "end_dt", None), tz_name)
    if start is None or end is None:
        return None
    start_ts = int(start.timestamp())
    end_ts = int(end.timestamp())
    if start_ts <= 0 or end_ts <= start_ts:
        return None
    display = _aware(getattr(event, "display_end_dt", None), tz_name)
    display_ts = int(display.timestamp()) if display is not None else 0
    return start_ts, end_ts, display_ts


def build_ranking_events(events: list[Any]) -> tuple[list[dict[str, Any]], int]:
    """Builds the ``/v1/ranking/events/sync`` payload.

    Returns ``(payload, skipped)`` where ``skipped`` counts events without a
    usable start/end. Events are sorted by ID so repeated syncs are stable.
    """
    payload: list[dict[str, Any]] = []
    skipped = 0
    for event in events:
        window = event_unix_seconds(event)
        if window is None:
            skipped += 1
            continue
        start_ts, end_ts, display_ts = window
        payload.append(
            {
                "eventId": int(getattr(event, "id", 0) or 0),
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


# Selector words accepted wherever an event ID is expected (X-06). "current"
# is the ongoing event, "previous"/"next" are the nearest neighbours by start
# time; numeric offsets are relative to the current event in the same list.
EVENT_SELECTORS = {
    "当期": 0,
    "當期": 0,
    "当前": 0,
    "當前": 0,
    "本期": 0,
    "上期": -1,
    "前一期": -1,
    "下期": 1,
    "下一期": 1,
}


def parse_event_selector(token: str) -> int | None:
    """Maps a selector token to an offset from the current event.

    ``当期``/``当前``/``本期`` -> 0, ``上期`` -> -1, ``下期`` -> +1, and
    ``-1``/``+1``/``-2`` are accepted as explicit offsets. Returns ``None``
    when the token is not a selector (caller should treat it as an ID).
    """
    text = (token or "").strip().lower()
    if not text:
        return None
    if text in EVENT_SELECTORS:
        return EVENT_SELECTORS[text]
    if text.startswith(("+", "-")) and text[1:].isdigit():
        offset = int(text)
        if -99 <= offset <= 99:
            return offset
    return None


def ordered_events(events: list[Any]) -> list[Any]:
    """Sorts events by start time (oldest first), dropping undated ones."""
    dated = [
        event
        for event in events
        if getattr(event, "start_dt", None) is not None
    ]
    return sorted(
        dated,
        key=lambda event: (event.start_dt.replace(tzinfo=None), getattr(event, "id", 0)),
    )


def resolve_event_selector(
    events: list[Any],
    token: str,
    now: datetime | None = None,
) -> Any | None:
    """Resolves a selector token to an ``Event``; ``None`` when out of range.

    "Current" is the event whose ``[start, end]`` contains ``now``; if none is
    running, the nearest upcoming event, else the most recent ended one. The
    offset then walks that list by start time.
    """
    offset = parse_event_selector(token)
    if offset is None:
        return None
    ordered = ordered_events(events)
    if not ordered:
        return None
    current = now or datetime.now(dt_timezone.utc)
    index: int | None = None
    for position, event in enumerate(ordered):
        start = _aware(getattr(event, "start_dt", None), getattr(event, "timezone", None))
        end = _aware(getattr(event, "end_dt", None), getattr(event, "timezone", None))
        if start is not None and end is not None and start <= current <= end:
            index = position
            break
    if index is None:
        upcoming = [
            position
            for position, event in enumerate(ordered)
            if _aware(getattr(event, "start_dt", None), getattr(event, "timezone", None))
            and _aware(getattr(event, "start_dt", None), getattr(event, "timezone", None)) > current
        ]
        index = upcoming[0] if upcoming else len(ordered) - 1
    target = index + offset
    if target < 0 or target >= len(ordered):
        return None
    return ordered[target]
