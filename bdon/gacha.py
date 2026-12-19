"""Simulated 卡池 pulls and the per-user counters behind them.

The pool itself is built in :mod:`bdon.models`; this module only turns its
weighted prize list into draws. A ten-pull reserves its last draw for SR or
above, matching the game's ``_ensuredCount`` / ``_ensuredRarity`` product rule
and bdon.moe's simulator.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import time
import unicodedata
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import (
    GACHA_KIND_LABELS,
    Gacha,
    GachaDraw,
    gacha_rarity_info,
)
from .numeric import coerce_float, coerce_int

TEN_PULL = 10
MAX_PULLS = 200
MIN_PULLS = 1
ALLOWED_BATCH_COUNTS = frozenset({1, 10, 20, 50, 100, 200})
# MasterGachaProduct._ensuredRarity on the ten-pull products: SR.
GUARANTEE_RARITY = 3

COUNT_WORDS: dict[str, int] = {
    "单抽": 1,
    "單抽": 1,
    "单": 1,
    "單": 1,
    "一抽": 1,
    "十连": 10,
    "十連": 10,
    "十抽": 10,
    "十次": 10,
    "10连": 10,
    "10連": 10,
    "二十连": 20,
    "二十連": 20,
    "20连": 20,
    "20連": 20,
    "五十连": 50,
    "五十連": 50,
    "50连": 50,
    "50連": 50,
    "百连": 100,
    "百連": 100,
    "一百连": 100,
    "一百連": 100,
    "100连": 100,
    "100連": 100,
    "两百连": 200,
    "兩百連": 200,
    "二百连": 200,
    "二百連": 200,
    "200连": 200,
    "200連": 200,
}


def parse_sim_args(
    args: str, default_count: int = 1
) -> tuple[str, int]:
    """Splits ``[卡池关键词] [1|10|20|50|100|200]`` into ``(query, count)``.

    A trailing batch size (1/10/20/50/100/200) is a pull count, while any other
    number is a pool ID or a word of the pool name. ``#ID`` forces the ID
    interpretation for ambiguous values, and a count word (``十连``/``百连``) works anywhere.
    """
    tokens = [
        token
        for token in re.split(r"\s+", unicodedata.normalize("NFKC", args or "").strip())
        if token
    ]
    count = default_count
    query: list[str] = []
    for index, token in enumerate(tokens):
        lowered = token.lower()
        if lowered in COUNT_WORDS:
            count = COUNT_WORDS[lowered]
            continue
        if token.startswith(("#", "＃")):
            query.append(token.lstrip("#＃"))
            continue
        if token.isascii() and token.isdigit():
            if len(token) > 18:
                query.append(token)
                continue
            value = int(token)
            if index == len(tokens) - 1 and value in ALLOWED_BATCH_COUNTS:
                count = value
            else:
                query.append(token)
            continue
        query.append(token)
    return " ".join(query).strip(), max(MIN_PULLS, min(MAX_PULLS, count))


def default_gacha(
    gachas: Iterable[Gacha], now: datetime | None = None
) -> Gacha | None:
    """The pool a bare ``模拟抽卡`` should use: current, then newest."""
    items = list(gachas)
    if not items:
        return None
    ongoing = [gacha for gacha in items if gacha.status_at(now) == "ongoing"]
    if ongoing:
        return max(ongoing, key=lambda gacha: (gacha.priority, gacha.id))
    upcoming = sorted(
        (
            gacha
            for gacha in items
            if gacha.status_at(now) == "upcoming" and gacha.start_dt
        ),
        key=lambda gacha: gacha.start_dt,
    )
    if upcoming:
        return upcoming[0]
    permanent = [gacha for gacha in items if gacha.status_at(now) == "permanent"]
    if permanent:
        return max(permanent, key=lambda gacha: gacha.id)
    return max(items, key=lambda gacha: (gacha.priority, gacha.id))


def _weighted_choice(
    draws: list[GachaDraw], rng: Any = random
) -> GachaDraw:
    total = sum(max(0.0, draw.weight) for draw in draws)
    if total <= 0:
        return draws[0]
    roll = rng.random() * total
    upto = 0.0
    for draw in draws:
        upto += max(0.0, draw.weight)
        if roll < upto:
            return draw
    return draws[-1]


@dataclass
class DrawResult:
    """One card/item in a pull."""

    draw: GachaDraw
    index: int
    guaranteed: bool = False

    @property
    def name(self) -> str:
        return self.draw.name

    @property
    def subtitle(self) -> str:
        return self.draw.subtitle

    @property
    def kind_label(self) -> str:
        return self.draw.kind_label

    @property
    def rarity_label(self) -> str:
        return self.draw.rarity_label

    @property
    def rarity_color(self) -> str:
        return self.draw.rarity_color

    @property
    def rarity_icon(self) -> str:
        return self.draw.rarity_icon

    @property
    def pickup(self) -> bool:
        return self.draw.pickup

    @property
    def image_url(self) -> str:
        return self.draw.image_url

    @property
    def image_fallback(self) -> str:
        return self.draw.image_fallback

    @property
    def art_url(self) -> str:
        return self.draw.art_url

    @property
    def art_fallback(self) -> str:
        return self.draw.art_fallback

    @property
    def amount(self) -> int:
        return self.draw.amount

    @property
    def kind(self) -> str:
        return self.draw.kind

    @property
    def resource_id(self) -> int:
        return self.draw.resource_id

    @property
    def display_id(self) -> int:
        return getattr(self.draw.card, "display_id", self.draw.resource_id)

    @property
    def rarity(self) -> int:
        return self.draw.rarity

    @property
    def rarity_mark(self) -> str:
        return self.draw.rarity_label

    @property
    def attribute_icon(self) -> str:
        return getattr(self.draw.card, "type_icon", "")

    @property
    def type_icon(self) -> str:
        return getattr(self.draw.card, "type_icon", "")

    @property
    def type_label(self) -> str:
        return getattr(self.draw.card, "type_label", "")

    @property
    def is_card(self) -> bool:
        return self.draw.card is not None


GachaResult = DrawResult


def perform_draw(
    gacha: Gacha, count: int, rng: Any = random
) -> list[DrawResult]:
    """Draws ``count`` prizes; every 10th pull reserves SR or above."""
    count = max(MIN_PULLS, min(MAX_PULLS, int(count)))
    pool = [draw for draw in gacha.draws if draw.weight > 0]
    if not pool:
        return []
    guarantee_rarity = gacha.ten_guarantee_rarity or GUARANTEE_RARITY
    guarantee_pool = [
        draw
        for draw in pool
        if draw.kind != "item" and draw.rarity >= guarantee_rarity
    ]
    has_ten = bool(count >= TEN_PULL and guarantee_pool and gacha.has_ten_guarantee)
    results: list[DrawResult] = []
    for index in range(count):
        guaranteed = bool(has_ten and ((index + 1) % TEN_PULL == 0))
        candidates = guarantee_pool if guaranteed else pool
        results.append(
            DrawResult(
                draw=_weighted_choice(candidates, rng),
                index=index + 1,
                guaranteed=guaranteed,
            )
        )
    return results


def summarize_batch_draws(
    results: list[DrawResult], *, max_display: int = 25
) -> dict[str, Any]:
    """Summarize multi-pull batches (e.g. 50/100/200) into compact highlights."""
    ssr = [r for r in results if r.kind != "item" and r.rarity >= 4]
    sr = [r for r in results if r.kind != "item" and r.rarity == 3]
    low = [r for r in results if r.kind != "item" and r.rarity <= 2]
    pickups = [r for r in results if r.pickup]
    # Keep all SSRs and pickups (falling back to top SR rows if zero SSRs)
    # capped so mega-batches render fast without 200 card thumbnails.
    highlighted = [r for r in results if r.kind != "item" and (r.rarity >= 4 or r.pickup)]
    if not highlighted:
        highlighted = sr[:10] or results[:10]
    overflow = max(0, len(highlighted) - max_display)
    return {
        "batch_ssr": len(ssr),
        "batch_sr": len(sr),
        "batch_r": len(low),
        "batch_pickup": len(pickups),
        "display_results": highlighted[:max_display],
        "highlight_overflow": overflow,
    }


MAX_LIVE_RATE_ROWS = 200
MAX_RATE_TEXT = 32
MAX_GACHA_STATE_BYTES = 4 * 1024 * 1024
_RATE_TEXT_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?%?")
_IDENTIFIER_TEXT_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")


def _bounded_rate(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    text = str(value).strip()
    if not text or len(text) > MAX_RATE_TEXT or _RATE_TEXT_RE.fullmatch(text) is None:
        return ""
    return text


def _bounded_identifier(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    text = str(value).strip()
    if len(text) > MAX_RATE_TEXT or _IDENTIFIER_TEXT_RE.fullmatch(text) is None:
        return ""
    return text


def parse_live_gacha_rates(
    gacha: Gacha, payload: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Normalize ``/v1/gacha/{region}/{gachaId}/rates`` payload for detail rendering."""
    if not isinstance(payload, dict) or not payload:
        return None
    lot_rows = payload.get("lot") if isinstance(payload.get("lot"), list) else []
    prize_rows = payload.get("prize") if isinstance(payload.get("prize"), list) else []
    if not lot_rows and not prize_rows:
        return None
    prize_by_id: dict[str, str] = {}
    for row in prize_rows[:MAX_LIVE_RATE_ROWS]:
        if isinstance(row, dict):
            pid = _bounded_identifier(row.get("prizeId"))
            pct = _bounded_rate(row.get("probabilityPercent"))
            if pid and pct:
                prize_by_id[pid] = pct
    draw_by_card_id: dict[int, str] = {}
    for draw in gacha.draws:
        pct = ""
        pid = getattr(draw, "prize_id", None)
        if pid is not None and str(pid) in prize_by_id:
            pct = prize_by_id[str(pid)]
        if pct and draw.resource_id:
            draw_by_card_id[int(draw.resource_id)] = pct
    lot_summaries: list[dict[str, str]] = []
    for row in lot_rows[:MAX_LIVE_RATE_ROWS]:
        if isinstance(row, dict):
            pct = _bounded_rate(row.get("probabilityPercent"))
            lid = _bounded_identifier(row.get("lotId"))
            if lid and pct:
                lot_summaries.append({"lot_id": lid, "percent": f"{pct.rstrip('%')}%"})
    pickup_rates = []
    for card in gacha.pickup_cards:
        cid = int(getattr(card, "id", 0) or 0)
        if cid in draw_by_card_id:
            raw_pct = draw_by_card_id[cid].rstrip("%")
            pickup_rates.append({
                "id": cid,
                "title": getattr(card, "title", "") or f"#{cid}",
                "percent": f"{raw_pct}%",
            })
    return {
        "has_live": True,
        "lot_count": len(lot_summaries),
        "lots": lot_summaries[:8],
        "pickup_rates": pickup_rates[:12],
    }


def _to_int(value: Any, default: int = 0) -> int:
    """Lenient integer parsing for the on-disk counter file."""
    return max(0, coerce_int(value, default))


def _to_float(value: Any, default: float = 0.0) -> float:
    return coerce_float(value, default)


@dataclass
class GachaStats:
    """A user's cumulative pulls for one pool."""

    pulls: int = 0
    counts: dict[str, int] = field(default_factory=dict)
    pickups: int = 0
    updated: float = 0.0

    def record(self, results: Iterable[DrawResult]) -> None:
        for result in results:
            draw = result.draw
            key = f"{draw.kind}:{draw.rarity}"
            self.counts[key] = self.counts.get(key, 0) + 1
            self.pulls += 1
            if draw.pickup:
                self.pickups += 1
        self.updated = time.time()

    @property
    def ssr_count(self) -> int:
        """SSR-tier pulls; the 生日 rarity is the member-card premium tier."""
        return (
            self.counts.get("member:4", 0)
            + self.counts.get("member:20", 0)
            + self.counts.get("support:4", 0)
        )

    @property
    def sr_count(self) -> int:
        return self.counts.get("member:3", 0) + self.counts.get("support:3", 0)

    @property
    def r_count(self) -> int:
        return self.counts.get("member:2", 0) + self.counts.get("support:2", 0)

    @property
    def other_count(self) -> int:
        return max(0, self.pulls - self.ssr_count - self.sr_count - self.r_count)

    @staticmethod
    def _rate_label(value: int, total: int) -> str:
        return f"{value / total * 100:.1f}%" if total else "—"

    @property
    def ssr_rate_label(self) -> str:
        return self._rate_label(self.ssr_count, self.pulls)

    @property
    def sr_rate_label(self) -> str:
        return self._rate_label(self.sr_count, self.pulls)

    @property
    def r_rate_label(self) -> str:
        return self._rate_label(self.r_count, self.pulls)

    @property
    def other_rate_label(self) -> str:
        return self._rate_label(self.other_count, self.pulls)

    def rarity_rows(self) -> list[dict[str, Any]]:
        """Non-zero rarity buckets, member first, premium tiers on top."""
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _append_bucket(kind: str, rarity: int, count: int) -> None:
            label, color, icon = gacha_rarity_info(kind, rarity)
            if not label and kind != "item":
                label = f"R{rarity}"
            elif not label and rarity:
                label = f"R{rarity}"
            rows.append(
                {
                    "label": label,
                    "kind_label": GACHA_KIND_LABELS.get(kind, "道具"),
                    "color": color,
                    "icon": icon,
                    "count": count,
                }
            )

        for kind in ("member", "support", "item"):
            for rarity in (20, 10, 4, 3, 2, 0):
                key = f"{kind}:{rarity}"
                seen.add(key)
                count = self.counts.get(key, 0)
                if not count:
                    continue
                _append_bucket(kind, rarity, count)

        for key in sorted(self.counts):
            if key in seen:
                continue
            count = self.counts.get(key, 0)
            if not count:
                continue
            kind, _, rarity_raw = key.partition(":")
            try:
                rarity = int(rarity_raw)
            except ValueError:
                rarity = 0
            _append_bucket(kind, rarity, count)
        return rows

    def to_dict(self) -> dict[str, Any]:
        return {
            "pulls": self.pulls,
            "counts": dict(self.counts),
            "pickups": self.pickups,
            "updated": self.updated,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> GachaStats:
        if not isinstance(raw, dict):
            return cls()
        counts = raw.get("counts")
        if not isinstance(counts, dict):
            counts = {}
        return cls(
            pulls=_to_int(raw.get("pulls")),
            counts={
                str(key): _to_int(value)
                for key, value in counts.items()
            },
            pickups=_to_int(raw.get("pickups")),
            updated=_to_float(raw.get("updated")),
        )


class GachaStateStore:
    """JSON-backed pull counters, one bucket per ``(user, gacha)``.

    The file lives in the plugin data directory, so a bot restart keeps the
    counts. Writes are atomic (``.part`` + ``os.replace``) and serialised by one
    asyncio lock; the store is small enough to keep in memory after the first
    read.
    """

    def __init__(self, path: Path, keep_users: int = 500) -> None:
        self.path = Path(path)
        self.keep_users = max(50, int(keep_users))
        self._users: dict[str, dict[str, dict[str, Any]]] | None = None
        self._lock = asyncio.Lock()

    def _load_sync(self) -> dict[str, dict[str, dict[str, Any]]]:
        try:
            if self.path.stat().st_size > MAX_GACHA_STATE_BYTES:
                return {}
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        users = payload.get("users") if isinstance(payload, dict) else None
        if not isinstance(users, dict):
            return {}
        return {
            str(user): {
                str(gacha_id): value
                for gacha_id, value in bucket.items()
                if isinstance(value, dict)
            }
            for user, bucket in users.items()
            if isinstance(bucket, dict)
        }

    def _save_sync(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(
            f"{self.path.name}.{os.getpid()}.{uuid.uuid4().hex}.part"
        )
        payload = {"version": 1, "users": self._users or {}}
        try:
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
        except OSError:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise

    async def _ensure_loaded(self) -> dict[str, dict[str, dict[str, Any]]]:
        if self._users is None:
            self._users = await asyncio.to_thread(self._load_sync)
        return self._users

    def _prune(self) -> None:
        if not self._users or len(self._users) <= self.keep_users:
            return
        ranked = sorted(
            self._users.items(),
            key=lambda pair: max(
                (
                    _to_float(value.get("updated"))
                    for value in pair[1].values()
                    if isinstance(value, dict)
                ),
                default=0.0,
            ),
            reverse=True,
        )
        self._users = dict(ranked[: self.keep_users])

    async def record(
        self, user: str, gacha_id: int, results: list[DrawResult]
    ) -> GachaStats:
        async with self._lock:
            users = await self._ensure_loaded()
            previous = self._users
            next_users = dict(users)
            bucket = dict(next_users.get(str(user), {}))
            stats = GachaStats.from_dict(bucket.get(str(gacha_id)))
            stats.record(results)
            bucket[str(gacha_id)] = stats.to_dict()
            next_users[str(user)] = bucket
            self._users = next_users
            try:
                self._prune()
                await asyncio.to_thread(self._save_sync)
            except Exception:
                self._users = previous
                raise
            return stats

    async def stats(self, user: str, gacha_id: int) -> GachaStats:
        async with self._lock:
            users = await self._ensure_loaded()
            return GachaStats.from_dict(
                users.get(str(user), {}).get(str(gacha_id))
            )

    async def reset(self, user: str, gacha_id: int) -> bool:
        async with self._lock:
            users = await self._ensure_loaded()
            bucket = users.get(str(user))
            if not bucket or str(gacha_id) not in bucket:
                return False
            previous = self._users
            next_users = dict(users)
            next_bucket = dict(bucket)
            next_bucket.pop(str(gacha_id), None)
            if next_bucket:
                next_users[str(user)] = next_bucket
            else:
                next_users.pop(str(user), None)
            self._users = next_users
            try:
                await asyncio.to_thread(self._save_sync)
            except Exception:
                self._users = previous
                raise
            return True
