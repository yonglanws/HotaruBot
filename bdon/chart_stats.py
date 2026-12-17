"""Our Notes chart expectation & skill efficiency calculations.

Uses MoeNotes' ``E[score] = P * (base + xbar * W)`` formulation from
``moenotes/src/lib/chart-data/ranking.ts`` (no PJSK leader+0.2*others myth).
Also handles async download & caching of MoeNotes' precomputed ``music-data.json``.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Any

import aiohttp

from .chart import DEFAULT_SKILL_WINDOW_MS, Score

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
    xbar = max(0.0, float(average_skill_bonus))
    if isinstance(music_data_chart, dict):
        sf = music_data_chart.get("scoreFactors")
        if isinstance(sf, dict):
            non_skill = float(sf.get("nonSkill") or 0.0)
            skill_notes_raw = sf.get("skillNotes")
            if isinstance(skill_notes_raw, list) and skill_notes_raw:
                slots = tuple(float(v or 0.0) for v in skill_notes_raw[:5])
                w_total = sum(slots)
                if non_skill > 0 or w_total > 0:
                    notes = int(music_data_chart.get("noteCount") or 0)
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


async def load_music_data(
    data_dir: Path,
    region: str,
    *,
    max_age_seconds: float = 6 * 3600.0,
    timeout_seconds: float = 45.0,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Fetch & cache MoeNotes ``music-data.json`` for the server line."""
    line = MUSIC_DATA_LINE_BY_REGION.get(region, "intl")
    url = MUSIC_DATA_URLS[line]
    path = music_data_cache_path(data_dir, region)
    if not force_refresh and path.is_file():
        try:
            age = time.time() - path.stat().st_mtime
            if age < max_age_seconds and path.stat().st_size > 1024:
                return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    timeout = aiohttp.ClientTimeout(total=float(timeout_seconds))
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"HTTP {resp.status}")
                raw = await resp.read()
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict) and isinstance(data.get("musics"), (list, dict)):
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            tmp.write_bytes(raw)
            tmp.replace(path)
            return data
    except Exception:
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        raise
    return {}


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
    musics = music_data.get("musics")
    rows: list[dict[str, Any]] = []
    entries = (
        list(musics.values())
        if isinstance(musics, dict)
        else (list(musics) if isinstance(musics, list) else [])
    )
    xbar = max(0.0, float(skill_bonus))
    diff_norm = difficulty_filter.strip().lower()
    for music in entries:
        if not isinstance(music, dict):
            continue
        mid = int(music.get("id") or 0)
        title = str(music.get("title") or f"#{mid}").strip()
        duration = float(music.get("lengthSeconds") or music.get("durationSeconds") or 0.0)
        charts = music.get("charts")
        if not isinstance(charts, list):
            continue
        for ch in charts:
            if not isinstance(ch, dict):
                continue
            diff = str(ch.get("difficulty") or "").strip().lower()
            if diff_norm and diff != diff_norm:
                continue
            level = float(ch.get("level") or ch.get("playLevel") or 0.0)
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
            non_skill = float(sf.get("nonSkill") or 0.0)
            sn = sf.get("skillNotes")
            w_total = sum(float(v or 0.0) for v in sn[:5]) if isinstance(sn, list) else 0.0
            score_factor = non_skill + xbar * w_total
            if score_factor <= 0:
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
                "level_label": str(ch.get("displayLevel") or int(level) if level.is_integer() else level),
                "duration": round(duration, 1),
                "note_count": int(ch.get("noteCount") or 0),
                "non_skill": round(non_skill, 4),
                "skill_weight": round(w_total, 4),
                "score_index": round(score_factor * 100.0, 2),
                "efficiency": round(efficiency, 3),
                "pt_index": round(pt_score * 100.0, 2),
            })

    sort_key = {
        "score": lambda r: (-r["score_index"], -r["level"], r["music_id"]),
        "pt": lambda r: (-r["pt_index"], -r["score_index"], r["music_id"]),
        "short": lambda r: (r["duration"] or 9999.0, -r["efficiency"], r["music_id"]),
    }.get(sort_by, lambda r: (-r["efficiency"], -r["score_index"], r["music_id"]))
    rows.sort(key=sort_key)
    return rows[: max(1, int(limit))]
