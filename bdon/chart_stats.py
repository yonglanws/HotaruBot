"""Our Notes chart expectation & skill efficiency calculations.

Uses MoeNotes' ``E[score] = P * (base + xbar * W)`` formulation from
``moenotes/src/lib/chart-data/ranking.ts`` (no PJSK leader+0.2*others myth).
Also handles async download & caching of MoeNotes' precomputed ``music-data.json``.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import asyncio
import json
import logging
import math
import os
from pathlib import Path
import threading
import time
from typing import Any
from urllib.parse import urljoin
import uuid
import weakref

import aiohttp

from .assets import is_public_http_url
from .bounded import read_limited
from .chart import DEFAULT_SKILL_WINDOW_MS, Score
from .numeric import coerce_float, coerce_int

logger = logging.getLogger(__name__)

MUSIC_DATA_URLS: dict[str, str] = {
    "jp": "https://storage.bdon.moe/moenotes/jp/music-data/music-data.json",
    "intl": "https://storage.bdon.moe/moenotes/music-data/music-data.json",
}

MUSIC_DATA_LINE_BY_REGION: dict[str, str] = {
    "jp": "jp",
    "tw": "intl",
    "en": "intl",
    "kr": "intl",
}

MAX_MUSIC_DATA_BYTES = 64 * 1024 * 1024
MUSIC_DATA_RETRY_ATTEMPTS = 2
MUSIC_DATA_RETRY_DELAY_SECONDS = 1.0
MUSIC_DATA_REFRESH_COOLDOWN_SECONDS = 300.0
# Refresh bookkeeping is per event loop: asyncio tasks/locks belong to the loop
# that created them, and tests create a fresh loop per asyncio.run.
_MUSIC_DATA_REFRESH_TASKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[str, asyncio.Task]
] = weakref.WeakKeyDictionary()
_MUSIC_DATA_REFRESH_LAST_ATTEMPT: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[str, float]
] = weakref.WeakKeyDictionary()
# Parsed music-data is large (up to 64 MiB) and read by many commands; keep a
# tiny process-wide cache validated by (mtime_ns, size) so a fresh cache file
# is not decoded from disk on every command. Only the intl/jp lines exist, so
# two entries cover all regions.
MUSIC_DATA_MEMORY_CACHE_ENTRIES = 2
_MUSIC_DATA_MEMORY_LOCK = threading.Lock()
_MUSIC_DATA_MEMORY_CACHE: OrderedDict[
    str, tuple[int, int, dict[str, Any]]
] = OrderedDict()
# Cold-load singleflight locks are per event loop so the module remains safe
# across tests and multiple AstrBot runtimes that each create their own loop.
_MUSIC_DATA_LOAD_LOCKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, weakref.WeakValueDictionary[str, asyncio.Lock]
] = weakref.WeakKeyDictionary()


@dataclass(frozen=True)
class ChartSkillEffect:
    music_id: int
    difficulty_key: str
    difficulty_label: str
    level_label: str
    total_notes: int
    covered_notes: int
    skill_coverage_pct: float
    base_weight: float
    total_skill_weight: float
    slot_weights: tuple[float, ...]
    slot_note_counts: tuple[int, ...]
    expected_score_index: float
    average_skill_bonus: float
    source: str  # "music_data" | "chart_score"


def compute_chart_skill_effect(
    *,
    music_id: int,
    difficulty_key: str,
    difficulty_label: str,
    level_label: str,
    score: Score | None = None,
    music_data_chart: dict[str, Any] | None = None,
    average_skill_bonus: float = 1.0,
) -> ChartSkillEffect | None:
    """Compute Our Notes' honest 5-slot skill expectation metrics for one chart."""
    xbar = max(0.0, coerce_float(average_skill_bonus, 1.0))
    if isinstance(music_data_chart, dict):
        sf = music_data_chart.get("scoreFactors")
        if isinstance(sf, dict):
            non_skill = coerce_float(sf.get("nonSkill") or 0.0, 0.0)
            skill_notes_raw = sf.get("skillNotes")
            if isinstance(skill_notes_raw, list) and skill_notes_raw:
                slots = tuple(coerce_float(v, 0.0) for v in skill_notes_raw[:5])
                w_total = sum(slots)
                if non_skill > 0 or w_total > 0:
                    notes = coerce_int(music_data_chart.get("noteCount"), 0)
                    e_idx = (non_skill + xbar * w_total) * 100.0
                    cov_pct = (
                        w_total / (non_skill + w_total) * 100.0
                        if (non_skill + w_total) > 0
                        else 0.0
                    )
                    return ChartSkillEffect(
                        music_id=music_id,
                        difficulty_key=difficulty_key,
                        difficulty_label=difficulty_label,
                        level_label=level_label,
                        total_notes=notes,
                        covered_notes=round(notes * cov_pct / 100.0) if notes else 0,
                        skill_coverage_pct=round(cov_pct, 1),
                        base_weight=round(non_skill, 4),
                        total_skill_weight=round(w_total, 4),
                        slot_weights=tuple(round(v, 4) for v in slots),
                        slot_note_counts=(),
                        expected_score_index=round(e_idx, 2),
                        average_skill_bonus=xbar,
                        source="music_data",
                    )

    if score is None:
        return None
    timings = score.judged_note_timings()
    total_notes = len(timings)
    if total_notes <= 0:
        return None
    skill_ticks = list(score.skill or ())[:5]
    windows = [
        (score.position(tick)[2], score.position(tick)[2] + DEFAULT_SKILL_WINDOW_MS)
        for tick in skill_ticks
    ]
    slot_counts = [0] * len(windows)
    covered = 0
    for _idx, ms, _jtype in timings:
        hit_slots = [
            s_idx for s_idx, (lo, hi) in enumerate(windows) if lo <= ms <= hi
        ]
        if hit_slots:
            covered += 1
            slot_counts[hit_slots[0]] += 1
    non_skill_frac = max(0.0, (total_notes - covered) / total_notes)
    slot_weights = tuple(round(count / total_notes, 4) for count in slot_counts)
    w_total = sum(slot_weights)
    e_idx = (non_skill_frac + xbar * w_total) * 100.0
    return ChartSkillEffect(
        music_id=music_id,
        difficulty_key=difficulty_key,
        difficulty_label=difficulty_label,
        level_label=level_label,
        total_notes=total_notes,
        covered_notes=covered,
        skill_coverage_pct=round(covered / total_notes * 100.0, 1),
        base_weight=round(non_skill_frac, 4),
        total_skill_weight=round(w_total, 4),
        slot_weights=slot_weights,
        slot_note_counts=tuple(slot_counts),
        expected_score_index=round(e_idx, 2),
        average_skill_bonus=xbar,
        source="chart_score",
    )


def format_skill_effect_text(
    song_title: str,
    effect: ChartSkillEffect,
    *,
    prefix: str = "",
) -> str:
    """Format crisp Our Notes chart efficiency text (E[score] = P * (base + xbar * W))."""
    bonus_pct = int(round(effect.average_skill_bonus * 100))
    lines = [
        f"曲目实效 · {song_title} [{effect.difficulty_label} {effect.level_label}]",
        f"公式：E[score] = P × (非技能基础分 + 平均技能倍率 x̄ × 技能总权重)",
        f"· 总音符数：{effect.total_notes or '-'} · 技能覆盖音符：{effect.covered_notes}（{effect.skill_coverage_pct:.1f}%）",
        f"· 非技能权重 base：{effect.base_weight:.3f} · 技能总权重 W：{effect.total_skill_weight:.3f}",
        f"· 若全队平均技能增幅 +{bonus_pct}%（x̄={effect.average_skill_bonus:.2f}）：相对无技能倍率 {effect.expected_score_index:.1f}%",
    ]
    if effect.slot_weights:
        slot_parts = []
        for idx, w in enumerate(effect.slot_weights, start=1):
            extra = (
                f"/{effect.slot_note_counts[idx - 1]}n"
                if idx - 1 < len(effect.slot_note_counts)
                else ""
            )
            slot_parts.append(f"#{idx} {w*100:.1f}%{extra}")
        lines.append("· 5 个技能窗占比：" + " | ".join(slot_parts))
    lines.append(f"注：Our Notes 以个人 5 次技能窗口触发计算（不同于 PJSK 队长+0.2副卡机制）。查排行榜可用「{prefix}歌曲排行」。")
    return "\n".join(lines)


def music_data_cache_path(data_dir: Path, region: str) -> Path:
    line = MUSIC_DATA_LINE_BY_REGION.get(region, "intl")
    return Path(data_dir) / "music_data" / f"{line}.json"


def _valid_music_data_payload(data: Any) -> bool:
    return isinstance(data, dict) and (
        isinstance(data.get("musics"), (list, dict))
        or isinstance(data.get("songs"), (list, dict))
    )


def _read_cached_music_data(path: Path) -> tuple[dict[str, Any], float] | None:
    try:
        stat = path.stat()
        if stat.st_size <= 1024 or stat.st_size > MAX_MUSIC_DATA_BYTES:
            return None
    except OSError:
        return None
    key = str(path)
    with _MUSIC_DATA_MEMORY_LOCK:
        cached = _MUSIC_DATA_MEMORY_CACHE.get(key)
        if cached is not None and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
            _MUSIC_DATA_MEMORY_CACHE.move_to_end(key)
            return cached[2], time.time() - stat.st_mtime
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not _valid_music_data_payload(data):
        return None
    with _MUSIC_DATA_MEMORY_LOCK:
        _MUSIC_DATA_MEMORY_CACHE[key] = (stat.st_mtime_ns, stat.st_size, data)
        _MUSIC_DATA_MEMORY_CACHE.move_to_end(key)
        while len(_MUSIC_DATA_MEMORY_CACHE) > max(1, int(MUSIC_DATA_MEMORY_CACHE_ENTRIES)):
            _MUSIC_DATA_MEMORY_CACHE.popitem(last=False)
    return data, time.time() - stat.st_mtime


def read_cached_music_data(path: Path) -> tuple[dict[str, Any], float] | None:
    """Read a bounded local music-data cache entry (call from a worker thread)."""
    return _read_cached_music_data(path)


def _write_music_data_cache(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.part")
    try:
        tmp.write_bytes(raw)
        tmp.replace(path)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
        with _MUSIC_DATA_MEMORY_LOCK:
            _MUSIC_DATA_MEMORY_CACHE.pop(str(path), None)


def _music_data_load_lock(path: Path) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    locks = _MUSIC_DATA_LOAD_LOCKS.get(loop)
    if locks is None:
        locks = weakref.WeakValueDictionary()
        _MUSIC_DATA_LOAD_LOCKS[loop] = locks
    key = str(path)
    lock = locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        locks[key] = lock
    return lock


def _decode_music_data_payload(raw: bytes) -> dict[str, Any]:
    data = json.loads(raw.decode("utf-8"))
    if not _valid_music_data_payload(data):
        raise ValueError("invalid music-data payload")
    return data


async def _download_music_data(url: str, timeout_seconds: float) -> tuple[dict[str, Any], bytes]:
    current = str(url or "")
    if not is_public_http_url(current):
        raise RuntimeError("invalid music-data URL")
    timeout = aiohttp.ClientTimeout(total=float(timeout_seconds))
    async with aiohttp.ClientSession(timeout=timeout) as session:
        raw: bytes | None = None
        for hop in range(6):
            if not is_public_http_url(current):
                raise RuntimeError("invalid music-data URL")
            try:
                request = session.get(current, allow_redirects=False)
            except TypeError:
                # Test fakes and minimal session wrappers may accept only the URL.
                request = session.get(current)
            async with request as resp:
                final_url = getattr(resp, "url", None)
                if final_url is not None and not is_public_http_url(str(final_url)):
                    raise RuntimeError("invalid music-data URL")
                if resp.status in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("Location")
                    if not location or hop >= 5:
                        raise RuntimeError("invalid music-data redirect")
                    current = urljoin(current, location)
                    continue
                if resp.status != 200:
                    raise RuntimeError(f"HTTP {resp.status}")
                raw = await read_limited(resp, MAX_MUSIC_DATA_BYTES)
                break
        if raw is None:
            raise RuntimeError("too many music-data redirects")
    data = await asyncio.to_thread(_decode_music_data_payload, raw)
    return data, raw


def _music_data_error_retryable(exc: Exception) -> bool:
    if isinstance(exc, (aiohttp.ClientError, asyncio.TimeoutError, OSError)):
        return True
    if isinstance(exc, RuntimeError):
        message = str(exc)
        return message == "HTTP 429" or message.startswith("HTTP 5")
    return False


async def _fetch_music_data_with_retry(
    url: str, timeout_seconds: float
) -> tuple[dict[str, Any], bytes]:
    attempts = max(1, int(MUSIC_DATA_RETRY_ATTEMPTS))
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            return await _download_music_data(url, timeout_seconds)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt + 1 >= attempts or not _music_data_error_retryable(exc):
                raise
            await asyncio.sleep(float(MUSIC_DATA_RETRY_DELAY_SECONDS))
    assert last_exc is not None
    raise last_exc


def _refresh_tasks_for_loop(loop: asyncio.AbstractEventLoop) -> dict[str, asyncio.Task]:
    tasks = _MUSIC_DATA_REFRESH_TASKS.get(loop)
    if tasks is None:
        tasks = {}
        _MUSIC_DATA_REFRESH_TASKS[loop] = tasks
    return tasks


def _refresh_attempts_for_loop(loop: asyncio.AbstractEventLoop) -> dict[str, float]:
    attempts = _MUSIC_DATA_REFRESH_LAST_ATTEMPT.get(loop)
    if attempts is None:
        attempts = {}
        _MUSIC_DATA_REFRESH_LAST_ATTEMPT[loop] = attempts
    return attempts


def cancel_music_data_refresh_tasks() -> None:
    """Cancel background refreshes owned by the current loop (plugin terminate)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    tasks = _MUSIC_DATA_REFRESH_TASKS.pop(loop, {})
    _MUSIC_DATA_REFRESH_LAST_ATTEMPT.pop(loop, None)
    for task in tasks.values():
        if not task.done():
            task.cancel()


def _music_data_file_stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def _schedule_music_data_refresh(path: Path, url: str, timeout_seconds: float) -> None:
    key = str(path)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    tasks = _refresh_tasks_for_loop(loop)
    running = tasks.get(key)
    if running is not None and not running.done():
        return
    attempts = _refresh_attempts_for_loop(loop)
    now = time.monotonic()
    last = attempts.get(key, 0.0)
    if last and now - last < float(MUSIC_DATA_REFRESH_COOLDOWN_SECONDS):
        return
    attempts[key] = now
    # Capture the snapshot when the refresh is requested, not when the task
    # first runs, so a force_refresh completed before the task starts still
    # wins over this background update.
    initial_stamp = _music_data_file_stamp(path)

    async def refresh() -> None:
        try:
            _data, raw = await _fetch_music_data_with_retry(url, timeout_seconds)
            lock = _music_data_load_lock(path)
            async with lock:
                # Do not overwrite a newer cache file written by a concurrent
                # force_refresh while this background download was in flight.
                current_stamp = await asyncio.to_thread(_music_data_file_stamp, path)
                if current_stamp != initial_stamp:
                    return
                try:
                    await asyncio.to_thread(_write_music_data_cache, path, raw)
                except OSError as exc:
                    logger.warning(
                        "[bdon] music data cache write failed: %s", type(exc).__name__
                    )
        except Exception:  # noqa: BLE001
            return

    task = loop.create_task(refresh())
    tasks[key] = task

    def _done(done: asyncio.Task) -> None:
        if tasks.get(key) is done:
            tasks.pop(key, None)

    task.add_done_callback(_done)


async def load_music_data(
    data_dir: Path,
    region: str,
    *,
    max_age_seconds: float = 6 * 3600.0,
    timeout_seconds: float = 45.0,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Load MoeNotes ``music-data.json`` for the server line.

    Fresh cache files are served directly. Stale cache files are returned
    immediately while a single background refresh runs, so a slow or flaky
    storage.bdon.moe connection never blocks commands. Only a cold cache
    (or ``force_refresh``) downloads synchronously, with one retry for
    transient network failures.
    """
    line = MUSIC_DATA_LINE_BY_REGION.get(region, "intl")
    url = MUSIC_DATA_URLS[line]
    path = music_data_cache_path(data_dir, region)
    cached = (
        None
        if force_refresh
        else await asyncio.to_thread(read_cached_music_data, path)
    )
    if cached is not None:
        data, age = cached
        if age < max_age_seconds:
            return data
        _schedule_music_data_refresh(path, url, timeout_seconds)
        return data
    lock = _music_data_load_lock(path)
    async with lock:
        if not force_refresh:
            # Another command may have populated the cache while this one
            # waited for the cold-load lock; re-read before downloading.
            cached = await asyncio.to_thread(read_cached_music_data, path)
            if cached is not None:
                data, age = cached
                if age < max_age_seconds:
                    return data
                _schedule_music_data_refresh(path, url, timeout_seconds)
                return data
        try:
            data, raw = await _fetch_music_data_with_retry(url, timeout_seconds)
        except Exception:
            fallback = await asyncio.to_thread(read_cached_music_data, path)
            if fallback is not None:
                return fallback[0]
            raise
        try:
            await asyncio.to_thread(_write_music_data_cache, path, raw)
        except OSError as exc:
            logger.warning("[bdon] music data cache write failed: %s", type(exc).__name__)
        return data


async def load_music_data_cached_or_refresh(
    data_dir: Path,
    region: str,
    *,
    max_age_seconds: float = 6 * 3600.0,
    timeout_seconds: float = 15.0,
) -> dict[str, Any]:
    """Honor the cache TTL: fresh data returns, stale data refreshes.

    Stale files are still returned immediately while a single background
    refresh runs; a cold cache downloads synchronously within the timeout.
    """
    return await load_music_data(
        data_dir,
        region,
        max_age_seconds=max_age_seconds,
        timeout_seconds=timeout_seconds,
    )


def _localized_text(value: Any, *, language: str = "zh-Hans") -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in (language, "zh-Hans", "zh-Hant", "ja", "en", "ko"):
            text = value.get(key)
            if isinstance(text, str) and text.strip():
                return text.strip()
        for text in value.values():
            if isinstance(text, str) and text.strip():
                return text.strip()
    return ""


def _finite_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, str) and len(value) > 64:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _estimate_center(value: Any) -> float:
    """MoeNotes music-data/2 estimates are ``[center, halfWidth]`` pairs."""
    if isinstance(value, list) and value:
        return _finite_float(value[0])
    return _finite_float(value)


def _level_label(display: Any, level: float) -> str:
    if isinstance(display, str) and display.strip():
        return display.strip()
    raw = display if display is not None else level
    number = _finite_float(raw, 0.0)
    if number.is_integer():
        return str(int(number))
    return f"{number:g}"


def _plain_kind(music_data: dict[str, Any]) -> int | None:
    """Index of the plain score-up kind (MoeNotes ``plainKind``)."""
    deck = music_data.get("deck")
    kinds = deck.get("kinds") if isinstance(deck, dict) else None
    if not isinstance(kinds, list):
        return None
    for idx, kind in enumerate(kinds):
        if not isinstance(kind, dict) or kind.get("effectType") != 2000:
            continue
        targets = kind.get("skillTargetIds")
        if isinstance(targets, list) and targets:
            continue
        if kind.get("skillConditionGroup") or kind.get("skillReleaseConditionGroup"):
            continue
        if kind.get("effectLimitCount") or kind.get("effectExecuteLimitCount"):
            continue
        duration = kind.get("durationMs", 5000)
        if duration is not None and _finite_float(duration, 5000.0) != 5000.0:
            continue
        kind_id = kind.get("id", idx)
        if isinstance(kind_id, (int, float)) and not isinstance(kind_id, bool):
            return int(kind_id)
        return idx
    return None


def _deck_model_power(music_data: dict[str, Any]) -> float:
    deck = music_data.get("deck")
    model = deck.get("model") if isinstance(deck, dict) else None
    power = _finite_float(model.get("power"), 0.0) if isinstance(model, dict) else 0.0
    return power if power > 0 else 300000.0


def _seed_figures(seeds: Any, kind: int) -> tuple[float, list[float]] | None:
    if not isinstance(seeds, list) or not seeds:
        return None
    scores: list[float] = []
    weight_rows: list[list[float]] = []
    for seed in seeds:
        if not isinstance(seed, dict):
            continue
        weights = seed.get("weights")
        row = weights[kind] if isinstance(weights, list) and kind < len(weights) else None
        if not isinstance(row, list):
            continue
        scores.append(_finite_float(seed.get("score")))
        weight_rows.append([_finite_float(value) for value in row[:5]])
    if not scores or not weight_rows:
        return None
    width = min(len(row) for row in weight_rows)
    averaged = [
        sum(row[index] for row in weight_rows) / len(weight_rows)
        for index in range(width)
    ]
    return sum(scores) / len(scores), averaged


def chart_score_factors(
    music_data: dict[str, Any], chart: dict[str, Any], *, mode: str = "battle"
) -> dict[str, Any] | None:
    """Return an old-style ``scoreFactors`` view for either music-data schema.

    The live ``nnnotes.music-data/2`` file stores deck statistics under
    ``chart.deck`` (``expectation`` for battle and ``offSeeds`` for free), while
    older files used ``chart.scoreFactors`` directly. The plugin's ranking code
    consumes the normalized ``nonSkill`` / ``skillNotes`` shape.
    """
    if not isinstance(chart, dict):
        return None
    if isinstance(chart.get("scoreFactors"), dict):
        return chart
    deck = chart.get("deck")
    if not isinstance(deck, dict):
        return None
    kind = _plain_kind(music_data)
    if kind is None:
        return None
    power = _deck_model_power(music_data)
    base: float | None = None
    weights: list[float] | None = None
    if mode == "free":
        figures = _seed_figures(deck.get("offSeeds"), kind)
        if figures is not None:
            score, weights = figures
            base = score / power
        elif isinstance(deck.get("expectation"), dict):
            expectation = deck["expectation"]
            base = _estimate_center(expectation.get("score")) / power
            rows = expectation.get("weights")
            row = rows[kind] if isinstance(rows, list) and kind < len(rows) else None
            if isinstance(row, list):
                weights = [_estimate_center(value) for value in row[:5]]
    else:
        if deck.get("unplayable"):
            return None
        expectation = deck.get("expectation")
        if isinstance(expectation, dict):
            base = _estimate_center(expectation.get("score")) / power
            rows = expectation.get("weights")
            row = rows[kind] if isinstance(rows, list) and kind < len(rows) else None
            if isinstance(row, list):
                weights = [_estimate_center(value) for value in row[:5]]
        else:
            figures = _seed_figures(deck.get("seeds"), kind)
            if figures is not None:
                score, weights = figures
                base = score / power
    if base is None or weights is None:
        return None
    notes = chart.get("notes")
    note_count = 0
    if isinstance(notes, dict):
        note_count = int(_finite_float(notes.get("judged") or notes.get("total"), 0.0))
    elif notes is not None:
        note_count = int(_finite_float(notes, 0.0))
    if note_count <= 0:
        note_count = int(_finite_float(chart.get("noteCount"), 0.0))
    return {
        "noteCount": note_count,
        "scoreFactors": {"nonSkill": base, "skillNotes": weights},
    }


def _new_schema_entries(music_data: dict[str, Any]) -> list[Any]:
    songs = music_data.get("songs")
    if isinstance(songs, dict):
        return list(songs.values())
    if isinstance(songs, list):
        return list(songs)
    return []


def _rank_new_schema_charts(
    music_data: dict[str, Any],
    *,
    mode: str,
    difficulty_filter: str,
    min_level: float | None,
    max_level: float | None,
    xbar: float,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    diff_norm = difficulty_filter.strip().lower()
    for song in _new_schema_entries(music_data):
        if not isinstance(song, dict):
            continue
        mid = int(_finite_float(song.get("id"), 0.0))
        title = _localized_text(song.get("title")) or f"#{mid}"
        bgm = song.get("bgm")
        bgm_length = bgm.get("length") if isinstance(bgm, dict) else None
        duration = 0.0
        if isinstance(bgm_length, dict):
            duration = _finite_float(
                bgm_length.get("durationMs") or bgm_length.get("lengthMs"), 0.0
            ) / 1000.0
        charts = song.get("charts")
        if not isinstance(charts, list):
            continue
        for chart in charts:
            if not isinstance(chart, dict):
                continue
            diff = str(chart.get("difficulty") or "").strip().lower()
            if diff_norm and diff != diff_norm:
                continue
            level = _finite_float(chart.get("level") or chart.get("playLevel"), 0.0)
            if min_level is not None and level < min_level:
                continue
            if max_level is not None and level > max_level:
                continue
            factors = chart_score_factors(music_data, chart, mode=mode)
            if factors is None:
                continue
            sf = factors.get("scoreFactors") or {}
            non_skill = _finite_float(sf.get("nonSkill"), 0.0)
            sn = sf.get("skillNotes")
            w_total = sum(_finite_float(v) for v in sn[:5]) if isinstance(sn, list) else 0.0
            score_factor = non_skill + xbar * w_total
            if score_factor <= 0:
                continue
            chart_duration = duration
            if chart_duration <= 0:
                chart_duration = _finite_float(chart.get("musicLengthMs"), 0.0) / 1000.0
            effective_secs = max(1.0, (chart_duration or 90.0) + 18.0)
            efficiency = score_factor / effective_secs * 100.0
            pt_score = score_factor * (1.2 if mode == "battle" else 1.0)
            rows.append({
                "music_id": mid,
                "title": title,
                "difficulty": diff,
                "difficulty_label": {"easy": "EZ", "normal": "NM", "hard": "HD", "expert": "EX"}.get(diff, diff.upper()),
                "level": level,
                "level_label": _level_label(chart.get("displayLevel"), level),
                "duration": round(chart_duration, 1),
                "note_count": coerce_int(factors.get("noteCount"), 0),
                "non_skill": round(non_skill, 4),
                "skill_weight": round(w_total, 4),
                "score_index": round(score_factor * 100.0, 2),
                "efficiency": round(efficiency, 3),
                "pt_index": round(pt_score * 100.0, 2),
            })
    return rows


def rank_charts_from_music_data(
    music_data: dict[str, Any],
    *,
    mode: str = "free",
    sort_by: str = "efficiency",
    difficulty_filter: str = "",
    min_level: float | None = None,
    max_level: float | None = None,
    skill_bonus: float = 1.0,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Compute chart ranking rows following MoeNotes ``ranking.ts`` expectations."""
    xbar = max(0.0, float(skill_bonus))
    diff_norm = difficulty_filter.strip().lower()
    rows: list[dict[str, Any]] = []
    musics = music_data.get("musics")
    if musics is None and isinstance(music_data.get("songs"), (list, dict)):
        rows = _rank_new_schema_charts(
            music_data,
            mode=mode,
            difficulty_filter=difficulty_filter,
            min_level=min_level,
            max_level=max_level,
            xbar=xbar,
        )
        return _sort_and_cap_chart_rows(rows, sort_by=sort_by, limit=limit)
    entries = (
        list(musics.values())
        if isinstance(musics, dict)
        else (list(musics) if isinstance(musics, list) else [])
    )
    for music in entries:
        if not isinstance(music, dict):
            continue
        mid = coerce_int(music.get("id"), 0)
        if mid <= 0:
            continue
        title = str(music.get("title") or f"#{mid}").strip()
        duration = coerce_float(
            music.get("lengthSeconds") or music.get("durationSeconds") or 0.0, 0.0
        )
        duration = duration if math.isfinite(duration) and duration > 0 else 0.0
        charts = music.get("charts")
        if not isinstance(charts, list):
            continue
        for ch in charts:
            if not isinstance(ch, dict):
                continue
            diff = str(ch.get("difficulty") or "").strip().lower()
            if diff_norm and diff != diff_norm:
                continue
            level = coerce_float(ch.get("level") or ch.get("playLevel") or 0.0, 0.0)
            if min_level is not None and level < min_level:
                continue
            if max_level is not None and level > max_level:
                continue
            modes_map = ch.get("modes") if isinstance(ch.get("modes"), dict) else {}
            mode_data = modes_map.get(mode) or modes_map.get("free") or ch
            sf = (
                mode_data.get("scoreFactors")
                if isinstance(mode_data, dict) and isinstance(mode_data.get("scoreFactors"), dict)
                else ch.get("scoreFactors")
            )
            if not isinstance(sf, dict):
                continue
            non_skill = coerce_float(sf.get("nonSkill") or 0.0, 0.0)
            sn = sf.get("skillNotes")
            w_total = (
                sum(coerce_float(v, 0.0) for v in sn[:5]) if isinstance(sn, list) else 0.0
            )
            score_factor = non_skill + xbar * w_total
            if not math.isfinite(score_factor) or score_factor <= 0:
                continue
            effective_secs = max(1.0, (duration or 90.0) + 18.0)
            efficiency = score_factor / effective_secs * 100.0
            pt_score = score_factor * (1.2 if mode == "battle" else 1.0)
            rows.append({
                "music_id": mid,
                "title": title,
                "difficulty": diff,
                "difficulty_label": {"easy": "EZ", "normal": "NM", "hard": "HD", "expert": "EX"}.get(diff, diff.upper()),
                "level": level,
                "level_label": _level_label(ch.get("displayLevel"), level),
                "duration": round(duration, 1),
                "note_count": coerce_int(ch.get("noteCount"), 0),
                "non_skill": round(non_skill, 4),
                "skill_weight": round(w_total, 4),
                "score_index": round(score_factor * 100.0, 2),
                "efficiency": round(efficiency, 3),
                "pt_index": round(pt_score * 100.0, 2),
            })

    return _sort_and_cap_chart_rows(rows, sort_by=sort_by, limit=limit)


def _sort_and_cap_chart_rows(
    rows: list[dict[str, Any]], *, sort_by: str, limit: int
) -> list[dict[str, Any]]:
    sort_key = {
        "score": lambda r: (-r["score_index"], -r["level"], r["music_id"]),
        "pt": lambda r: (-r["pt_index"], -r["score_index"], r["music_id"]),
        "short": lambda r: (r["duration"] or 9999.0, -r["efficiency"], r["music_id"]),
    }.get(sort_by, lambda r: (-r["efficiency"], -r["score_index"], r["music_id"]))
    rows.sort(key=sort_key)
    return rows[: max(1, int(limit))]
