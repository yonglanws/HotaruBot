"""Normalises Our Notes masterdata tables into view models for the bot."""

from __future__ import annotations

import math
import re
import struct
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .aliases import character_aliases
from .assets import AssetBuilder
from .constants import (
    ATTRIBUTES,
    COMBO_TIERS,
    DIFFICULTIES,
    EVENT_TYPES,
    MEMBER_RARITIES,
    MUSIC_CATEGORY_FALLBACK,
    SCORE_GRADES,
    SCRIPT_TEXT_FIELDS,
    SUPPORT_RARITIES,
    RegionProfile,
)
from .icons import attribute_icon, rarity_icon
from .numeric import coerce_float, coerce_int
from .skills import (
    SkillTextContext,
    compact_description,
    format_description,
    group_effects_by_level,
)

# MasterItem._type -> Gacha category / draw option classification.
_ITEM_TYPE_TICKET = 2
_ITEM_TYPE_STAR = 12
_ITEM_TYPE_PAID_STAR = 13
_ITEM_TYPE_AD = 15
_ITEM_TYPE_PASS = 23
_ITEM_TYPE_BONUS = 24
_LIMIT_RESETS: dict[int, tuple[str, str]] = {
    2: ("daily", "每日"),
    3: ("weekly", "每周"),
    4: ("monthly", "每月"),
}

CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
TAG_RE = re.compile(
    r"</?(?:color|size|b|i|u|s|br|ruby|rt|rb|space|link|material|emoji|sprite|"
    r"font|align|indent|line-height|width|height)(?:=[^>]*)?>",
    re.IGNORECASE,
)
PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}")
DATE_FORMATS = ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d", "%Y-%m-%d")
# MasterLiveMusic _gekisouMission1..3: the mission type of each gekisou section.
GEKISOU_MISSION_LABELS = {1: "连击", 2: "幸运", 3: "Just 数"}


def rows(table: Any) -> list[dict[str, Any]]:
    if isinstance(table, list):
        return [row for row in table if isinstance(row, dict)]
    if isinstance(table, dict):
        data = table.get("_allData")
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)]
    return []


def _table_int(value: Any, default: int | None = None) -> int | None:
    """Parse an untrusted table cell, returning None for missing/malformed values."""
    if value is None:
        return default
    return coerce_int(value, None)  # type: ignore[arg-type]


def _table_list(value: Any) -> list[Any]:
    """Return a table cell as a list, treating malformed non-lists as empty."""
    return value if isinstance(value, list) else []


def _table_dict_list(value: Any) -> list[dict[str, Any]]:
    return [item for item in _table_list(value) if isinstance(item, dict)]


def _text_value(value: Any) -> str:
    """Return a MasterText cell as a string without calling .strip() on non-strings."""
    return value.strip() if isinstance(value, str) else ""


def clean_text(value: str) -> str:
    value = TAG_RE.sub("", value or "")
    # Skill descriptions nest their format arguments (``{effects[0].con[0][0]...}``);
    # strip the innermost placeholders first, then any braces left behind.
    for _ in range(4):
        updated = PLACEHOLDER_RE.sub("…", value)
        if updated == value:
            break
        value = updated
    value = value.replace("{", "").replace("}", "").replace("\r", "")
    value = re.sub(r"(?:…\s*)+", "…", value)
    # Placeholder-only lines are formatting scaffolding, not content.
    value = "\n".join(line for line in value.splitlines() if line.strip(" …\t"))
    value = re.sub(r"^…[\s，,。]*", "", value)
    return re.sub(r"[ \t]+\n", "\n", value).strip()


def parse_date(value: str) -> datetime | None:
    value = (value or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _region_tz(timezone: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(timezone or "UTC")
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def _now_in_tz(timezone: str | None) -> datetime:
    return datetime.now(_region_tz(timezone))


def _normalize_dt(dt: datetime | None, timezone: str | None) -> datetime | None:
    if dt is None:
        return None
    tz = _region_tz(timezone)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _countdown_label(
    state: str,
    start_dt: datetime | None,
    end_dt: datetime | None,
    current: datetime,
    timezone: str | None,
) -> str:
    if state == "permanent":
        return "常驻开放"
    if state == "ongoing" and end_dt:
        norm_end = _normalize_dt(end_dt, timezone)
        assert norm_end is not None
        seconds = max(0.0, (norm_end - current).total_seconds())
        hours = math.ceil(seconds / 3600)
        if hours <= 48:
            return "即将结束" if hours <= 0 else f"剩余 {hours} 小时"
        days = max(1, math.ceil(seconds / 86400))
        return f"剩余 {days} 天"
    if state == "upcoming" and start_dt:
        norm_start = _normalize_dt(start_dt, timezone)
        assert norm_start is not None
        seconds = max(0.0, (norm_start - current).total_seconds())
        hours = math.ceil(seconds / 3600)
        if hours <= 48:
            return f"{max(1, hours)} 小时后开始"
        days = max(1, math.ceil(seconds / 86400))
        return f"{days} 天后开始"
    return "已结束"


def format_date(value: str) -> str:
    parsed = parse_date(value)
    return parsed.strftime("%Y-%m-%d") if parsed else (value or "")


def format_level(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value or "-")
    return str(int(number)) if number.is_integer() else f"{number:.1f}"


def _percent(value: float) -> str:
    """Formats a bonus rate without trailing zeros: 30.0 -> "30"."""
    rounded = round(float(value), 1)
    return str(int(rounded)) if rounded.is_integer() else f"{rounded:.1f}"


@dataclass
class Band:
    id: int
    name: str
    color: str
    search_names: str = ""
    rank_up_items: dict[int, int] = field(default_factory=dict)


def _short_id(value: int) -> int:
    """The in-game number players see: songs are 100001+, stamps 1000000001+.

    The raw MasterData ID stays the query key; only the display shrinks.
    """
    if value >= 1_000_000_000:
        return value - 1_000_000_000
    if value >= 100_000:
        return value - 100_000
    return value


@dataclass
class Character:
    id: int
    name: str
    short_name: str
    band_id: int
    band_name: str
    color: str
    face_url: str
    face_fallback: str
    search_names: str = ""
    sub_color: str = "#FFFFFF"
    display_order: int = 0
    is_non_playable: bool = False
    birthday_month: int = 0
    birthday_day: int = 0
    part: str = ""
    voice_actor: str = ""
    catch_copy: str = ""
    bio: str = ""
    blood_type: str = ""
    height: str = ""
    constellation: str = ""
    school: str = ""
    school_class: str = ""
    favorite_food: str = ""
    hobby: str = ""


@dataclass
class Difficulty:
    key: str
    label: str
    color: str
    level: int
    display_level: str
    notes: int
    score_id: int = 0
    # MasterLiveMusicScore._musicScoreTextFileName, e.g. "0001/0001_03"; the
    # score JSON lives at Live/MusicScore/<chart_key>/<file>.json.
    chart_key: str = ""


@dataclass
class ScoreRank:
    """One row of the song's live score ladder (the D row is always 0 and dropped)."""

    label: str
    required: int
    battle: int
    reward: str = ""


@dataclass
class ComboTier:
    """One combo-share row of the song's combo ladder."""

    label: str
    combo: int
    reward: str = ""
    difficulty: str = ""
    difficulty_label: str = ""


@dataclass
class GekisouSegment:
    """One of the three Gekisou mission ranges on a song."""

    index: int
    mission: int
    mission_label: str


@dataclass
class MaterialCost:
    """One item or card copy required for an upgrade step or summary."""

    item_id: int
    name: str
    icon_url: str = ""
    icon_fallback: str = ""
    count: int = 0


@dataclass
class MaterialStep:
    """One upgrade step (from_step -> to_step) and its material costs."""

    from_step: int
    to_step: int
    costs: list[MaterialCost] = field(default_factory=list)


@dataclass
class MaterialGroup:
    """Grouped upgrade costs (training, awaken, skills, or limit break)."""

    kind: str
    label: str
    steps: list[MaterialStep] = field(default_factory=list)
    totals: list[MaterialCost] = field(default_factory=list)
    alternative: MaterialCost | None = None


@dataclass
class SkillLevel:
    level: int
    description: str


@dataclass
class Skill:
    label: str
    name: str
    description: str
    levels: list[SkillLevel] = field(default_factory=list)
    skill_id: int = 0
    icon_url: str = ""
    icon_fallback: str = ""


@dataclass
class CardGrowth:
    """The card at its maximum build: top level, training and awakening."""

    max_level: int
    max_awake: int
    max_rank: int
    leader_skill_level: int
    performance: int
    technic: int
    visual: int
    total_power: int


@dataclass
class SupportGrowth:
    max_level: int
    max_rank: int
    support_skill_level: int
    gekisou_skill_level: int
    support_skill02_level: int = 1
    gekisou_skill02_level: int = 1
    link_bonus_rate: float = 0.0
    link_bonus_values: list[float] = field(default_factory=list)
    link_bonus_label: str = ""
    duplicate_copies: int = 0
    performance: int = 0
    technic: int = 0
    visual: int = 0
    total_power: int = 0


@dataclass
class Song:
    id: int
    title: str
    title_ja: str
    phonetic: str
    band_id: int
    band_name: str
    band_color: str
    vocalists: list[Character]
    type_label: str
    type_color: str
    categories: list[str]
    tags: list[str]
    difficulties: list[Difficulty]
    jacket_url: str
    jacket_fallback: str
    composer: str
    lyricist: str
    arranger: str
    start_at: str
    start_dt: datetime | None
    sort_order: int
    search_text: str = ""
    timezone: str = "UTC"
    type_icon: str = ""
    type_id: int = 0
    ruby_title: str = ""
    has_mv: bool = False
    gekisou_missions: list[str] = field(default_factory=list)
    gekisou_mission_codes: list[int] = field(default_factory=list)
    gekisou_segments: list[GekisouSegment] = field(default_factory=list)
    score_ranks: list[ScoreRank] = field(default_factory=list)
    combo_tiers: list[ComboTier] = field(default_factory=list)
    combo_tiers_by_diff: dict[str, list[ComboTier]] = field(default_factory=dict)
    character_color: str = ""
    character_sub_color: str = ""
    bpm: float | None = None
    bpm_min: float | None = None
    bpm_max: float | None = None

    def is_new_at(self, now: datetime | None = None) -> bool:
        if not self.start_dt:
            return False
        current = _normalize_dt(now, self.timezone) if now is not None else _now_in_tz(self.timezone)
        start = _normalize_dt(self.start_dt, self.timezone)
        assert current is not None and start is not None
        return current - timedelta(days=30) <= start <= current + timedelta(days=30)

    @property
    def is_new(self) -> bool:
        return self.is_new_at()

    @property
    def title_for_search(self) -> str:
        return self.title

    @property
    def display_id(self) -> int:
        """Short in-game number shown in the UI; songs start at 100001."""
        return self.id - 100000 if self.id >= 100000 else self.id


@dataclass
class Card:
    id: int
    asset_id: int
    title: str
    character_name: str
    character_id: int
    band_id: int
    band_name: str
    band_color: str
    rarity: int
    rarity_label: str
    rarity_color: str
    type_label: str
    type_color: str
    performance: int
    technic: int
    visual: int
    total_power: int
    art_url: str
    art_fallback: str
    thumb_url: str
    thumb_fallback: str
    face_url: str
    face_fallback: str
    skills: list[Skill]
    start_at: str
    start_dt: datetime | None
    search_text: str = ""
    timezone: str = "UTC"
    rarity_icon: str = ""
    type_icon: str = ""
    type_id: int = 0
    growth: CardGrowth | None = None
    gacha_voice: str = ""
    best_music_tags: list[str] = field(default_factory=list)
    materials: list[MaterialGroup] = field(default_factory=list)
    character_color: str = ""
    character_sub_color: str = ""

    def is_new_at(self, now: datetime | None = None) -> bool:
        if not self.start_dt:
            return False
        current = _normalize_dt(now, self.timezone) if now is not None else _now_in_tz(self.timezone)
        start = _normalize_dt(self.start_dt, self.timezone)
        assert current is not None and start is not None
        return current - timedelta(days=30) <= start <= current + timedelta(days=30)

    @property
    def is_new(self) -> bool:
        return self.is_new_at()

    @property
    def title_for_search(self) -> str:
        return self.title

    @property
    def display_id(self) -> int:
        """Short in-game number shown in the UI."""
        return _short_id(self.id)


@dataclass
class SupportCard:
    id: int
    asset_id: int
    title: str
    name: str
    characters: list[Character]
    band_id: int
    band_name: str
    band_color: str
    rarity: int
    rarity_label: str
    rarity_color: str
    type_label: str
    type_color: str
    performance: int
    technic: int
    visual: int
    total_power: int
    art_url: str
    art_fallback: str
    thumb_url: str
    thumb_fallback: str
    skills: list[Skill]
    start_at: str
    start_dt: datetime | None
    search_text: str = ""
    timezone: str = "UTC"
    rarity_icon: str = ""
    type_icon: str = ""
    type_id: int = 0
    growth: SupportGrowth | None = None
    diary: str = ""
    is_special: bool = False
    materials: list[MaterialGroup] = field(default_factory=list)
    character_color: str = ""
    character_sub_color: str = ""

    def is_new_at(self, now: datetime | None = None) -> bool:
        if not self.start_dt:
            return False
        current = _normalize_dt(now, self.timezone) if now is not None else _now_in_tz(self.timezone)
        start = _normalize_dt(self.start_dt, self.timezone)
        assert current is not None and start is not None
        return current - timedelta(days=30) <= start <= current + timedelta(days=30)

    @property
    def is_new(self) -> bool:
        return self.is_new_at()

    @property
    def title_for_search(self) -> str:
        return self.title

    @property
    def display_id(self) -> int:
        """Short in-game number shown in the UI."""
        return _short_id(self.id)


@dataclass
class Stamp:
    id: int
    name: str
    characters: list[Character]
    band_id: int
    band_name: str
    band_color: str
    image_url: str
    image_fallback: str
    category: int
    start_at: str
    start_dt: datetime | None
    search_text: str = ""

    @property
    def title_for_search(self) -> str:
        return self.name

    @property
    def display_id(self) -> int:
        """Short in-game number shown in the UI."""
        return _short_id(self.id)


@dataclass
class Comic:
    id: int
    name: str
    characters: list[Character]
    band_id: int
    band_name: str
    band_color: str
    image_url: str
    image_fallback: str
    order: int
    start_at: str
    start_dt: datetime | None
    search_text: str = ""

    @property
    def title_for_search(self) -> str:
        return self.name

    @property
    def display_title(self) -> str:
        return f"四格漫画 #{self.id}"

    @property
    def display_id(self) -> int:
        """Short in-game number shown in the UI."""
        return _short_id(self.id)


@dataclass
class EventBonus:
    """One row of the event bonus table: a card, band, attribute, character or tag."""

    kind: str  # "member" | "support" | "band" | "attribute" | "character" | "tag"
    name: str
    sub: str
    values: list[float]
    color: str = "#0072C2"
    icon: str = ""
    image_url: str = ""
    image_fallback: str = ""
    detail_id: int = 0
    parameter_values: list[float] = field(default_factory=list)
    item_values: list[float] = field(default_factory=list)

    @staticmethod
    def _range_label(values: list[float]) -> str:
        if not values:
            return ""
        lo, hi = _percent(values[0]), _percent(values[-1])
        return f"+{lo}%" if lo == hi else f"+{lo}% → +{hi}%"

    @property
    def rate_label(self) -> str:
        """Rank 1 and max-awakening rates, e.g. ``+30% → +50%`` or ``+20%``."""
        return self._range_label(self.values)

    @property
    def parameter_label(self) -> str:
        return self._range_label(self.parameter_values)

    @property
    def item_label(self) -> str:
        return self._range_label(self.item_values)


@dataclass
class EventReward:
    """One cumulative point milestone."""

    point: int
    labels: list[str]
    icons: list[str]

    @property
    def point_label(self) -> str:
        return f"{self.point:,} pt"


@dataclass
class EventGradeReward:
    """One D–SS row of the live / challenge performance table."""

    label: str
    points: int
    item_name: str
    item_count: int


@dataclass
class EventStoryEpisode:
    """One episode of an event's story chapter."""

    episode_number: int
    title: str
    event_point: int = 0
    kind: str = "main"
    adv_id: int = 0
    banner_url: str = ""
    banner_fallback: str = ""


@dataclass
class StoryChapter:
    """One main/special story chapter that is not tied to an event."""

    id: int
    name: str
    description: str
    band_id: int
    band_name: str
    is_special: bool
    episodes: list[EventStoryEpisode] = field(default_factory=list)
    search_text: str = ""

    @property
    def title_for_search(self) -> str:
        return self.name

    @property
    def display_id(self) -> int:
        return self.id


@dataclass
class EventMission:
    """One event mission row."""

    id: int
    description: str
    rewards: list[str] = field(default_factory=list)
    reward_icons: list[str] = field(default_factory=list)


@dataclass
class EventBoxItem:
    """One item inside an event BOX gacha tier."""

    name: str
    icon: str
    count: int
    probability: float

    @property
    def rate_label(self) -> str:
        return f"{_percent(self.probability)}%"


@dataclass
class EventBoxTier:
    """One box (or loop box) in an event's BOX gacha."""

    tier: int
    cost: int
    items: list[EventBoxItem] = field(default_factory=list)


@dataclass
class EventBoxGacha:
    """An event's BOX gacha section."""

    item_name: str
    item_icon: str
    cost: int
    boxes: list[EventBoxTier] = field(default_factory=list)
    loop_box: EventBoxTier | None = None


@dataclass
class EventRankingTier:
    """One ranking reward tier."""

    rank_start: int
    rank_end: int
    rewards: list[str] = field(default_factory=list)
    reward_icons: list[str] = field(default_factory=list)

    @property
    def rank_label(self) -> str:
        if self.rank_start == self.rank_end:
            return f"第 {self.rank_start:,} 名"
        return f"第 {self.rank_start:,}–{self.rank_end:,} 名"


@dataclass
class EventChallengeBoost:
    """Challenge point spend multiplier."""

    challenge_point: int
    event_point_rate: int
    reward_rate: int


@dataclass
class EventChallengeSong:
    """One Challenge Live song with its gekisou missions and ranking rewards."""

    id: int
    song: Song | None
    music_type: int = 0
    type_label: str = ""
    type_icon: str = ""
    missions: list[str] = field(default_factory=list)
    ranking_rewards: list[EventRankingTier] = field(default_factory=list)


@dataclass
class EventRelatedGacha:
    """A gacha featuring the event's cards."""

    id: int
    name: str
    banner_url: str = ""
    banner_fallback: str = ""
    start_at: str = ""
    end_at: str = ""
    status: str = "unknown"
    status_label: str = ""

    @property
    def period_label(self) -> str:
        if self.start_at and self.end_at:
            return f"{self.start_at} – {self.end_at}"
        if self.end_at:
            return f"至 {self.end_at}"
        if self.start_at:
            return f"{self.start_at} 起"
        return "常驻开放"


@dataclass
class Event:
    id: int
    name: str
    event_type: int
    type_label: str
    start_at: str
    end_at: str
    display_end_at: str
    start_dt: datetime | None
    end_dt: datetime | None
    display_end_dt: datetime | None
    logo_url: str
    logo_fallback: str
    background_url: str
    background_fallback: str
    banner_url: str
    banner_fallback: str
    item_name: str
    item_icon: str
    song: Song | None
    story_name: str
    story_text: str
    member_bonuses: list[EventBonus]
    support_bonuses: list[EventBonus]
    rule_bonuses: list[EventBonus]
    point_rewards: list[EventReward]
    loop_label: str
    live_rewards: list[EventGradeReward]
    challenge_rewards: list[EventGradeReward]
    search_text: str = ""
    ranking_score: bool = True
    ranking_music: bool = True
    ranking_total_music: bool = True
    ranking_flags: list[dict[str, Any]] = field(default_factory=list)
    ranking_labels: list[str] = field(default_factory=list)
    characters: list[Character] = field(default_factory=list)
    event_cards: list[Card] = field(default_factory=list)
    event_supports: list[SupportCard] = field(default_factory=list)
    story_episodes: list[EventStoryEpisode] = field(default_factory=list)
    missions: list[EventMission] = field(default_factory=list)
    box_gacha: EventBoxGacha | None = None
    ranking_rewards: list[EventRankingTier] = field(default_factory=list)
    challenge_songs: list[EventChallengeSong] = field(default_factory=list)
    challenge_boosts: list[EventChallengeBoost] = field(default_factory=list)
    related_gachas: list[EventRelatedGacha] = field(default_factory=list)
    timezone: str = "UTC"

    @property
    def title_for_search(self) -> str:
        return self.name

    @property
    def display_id(self) -> int:
        return self.id

    @property
    def period_label(self) -> str:
        if self.start_at and self.end_at:
            return f"{self.start_at} – {self.end_at}"
        return self.start_at or self.end_at or "—"

    @property
    def display_end_label(self) -> str:
        return self.display_end_at or "—"

    def status_at(self, now: datetime | None = None) -> str:
        current = (
            _normalize_dt(now, self.timezone)
            if now is not None
            else _now_in_tz(self.timezone)
        )
        start = _normalize_dt(self.start_dt, self.timezone)
        end = _normalize_dt(self.end_dt, self.timezone)
        assert current is not None
        if start and current < start:
            return "upcoming"
        if end and current > end:
            return "ended"
        if start and end:
            return "ongoing"
        return "unknown"

    @property
    def status(self) -> str:
        return self.status_at()

    @property
    def status_label(self) -> str:
        return {
            "ongoing": "进行中",
            "upcoming": "未开始",
            "ended": "已结束",
        }.get(self.status, "活动")

    @property
    def status_class(self) -> str:
        return {
            "ongoing": "event-live",
            "upcoming": "event-soon",
            "ended": "event-over",
        }.get(self.status, "event-over")

    def days_label_at(self, now: datetime | None = None) -> str:
        current = (
            _normalize_dt(now, self.timezone)
            if now is not None
            else _now_in_tz(self.timezone)
        )
        assert current is not None
        state = self.status_at(current)
        return _countdown_label(state, self.start_dt, self.end_dt, current, self.timezone)

    @property
    def days_label(self) -> str:
        return self.days_label_at()


# -- 卡池 ---------------------------------------------------------------------
# MasterGachaLot._resourceTypeConstraint -> the kind of prize the bucket pays.
GACHA_RESOURCE_KINDS: dict[int, str] = {1: "item", 2: "member", 3: "support"}
GACHA_KIND_LABELS: dict[str, str] = {
    "member": "成员卡",
    "support": "支援卡",
    "item": "道具",
}
# MasterGachaProduct._itemType -> what the price is paid in.
GACHA_CURRENCY_LABELS: dict[int, str] = {
    2: "招募券",
    12: "星钻",
    13: "星钻（付费）",
    15: "每日免费",
    23: "免费招募券",
    24: "T.G.W",
}


def gacha_rarity_info(kind: str, rarity: int) -> tuple[str, str, str]:
    """``(label, colour, icon)`` for a pool's rarity bucket."""
    if kind == "member":
        label, color = MEMBER_RARITIES.get(rarity, (f"R{rarity}", "#7FA8C9"))
        return label, color, rarity_icon("card", rarity)
    if kind == "support":
        label, color = SUPPORT_RARITIES.get(rarity, (f"R{rarity}", "#7FA8C9"))
        return label, color, rarity_icon("support", rarity)
    # Items have no rarity tier; the kind label already says 道具.
    return "", "#7A8797", ""


@dataclass
class GachaPool:
    """One rarity bucket: ``rate`` is its share of a single pull, in percent."""

    kind: str
    rarity: int
    rate: float
    count: int
    pickup_count: int = 0
    pickup_share_pct: float = 0.0

    @property
    def kind_label(self) -> str:
        return GACHA_KIND_LABELS.get(self.kind, "道具")

    @property
    def rarity_label(self) -> str:
        return gacha_rarity_info(self.kind, self.rarity)[0]

    @property
    def rarity_color(self) -> str:
        return gacha_rarity_info(self.kind, self.rarity)[1]

    @property
    def rarity_icon(self) -> str:
        return gacha_rarity_info(self.kind, self.rarity)[2]

    @property
    def rate_label(self) -> str:
        return f"{self.rate:.1f}%"

    @property
    def pickup_label(self) -> str:
        return f"含 Pick Up {self.pickup_count}" if self.pickup_count else ""

    @property
    def pickup_share_label(self) -> str:
        if self.pickup_count <= 0:
            return ""
        if self.pickup_share_pct > 0:
            return f"Pick Up {self.pickup_count} 张，合计占该档 {_percent(self.pickup_share_pct)}%"
        return self.pickup_label


@dataclass
class GachaDraw:
    """One individual prize, with the weight the game's lot table gives it.

    Weights are in 1/10000 of a pull, so ``weight / 100`` is the percentage.
    """

    kind: str
    resource_id: int
    amount: int
    rarity: int
    weight: float
    pickup: bool
    card: Any | None = None
    item_name: str = ""
    item_icon: str = ""
    item_icon_fallback: str = ""

    @property
    def rate(self) -> float:
        return self.weight / 100.0

    @property
    def rate_label(self) -> str:
        return f"{self.rate:.2f}%"

    @property
    def kind_label(self) -> str:
        return GACHA_KIND_LABELS.get(self.kind, "道具")

    @property
    def rarity_label(self) -> str:
        return gacha_rarity_info(self.kind, self.rarity)[0]

    @property
    def rarity_color(self) -> str:
        return gacha_rarity_info(self.kind, self.rarity)[1]

    @property
    def rarity_icon(self) -> str:
        return gacha_rarity_info(self.kind, self.rarity)[2]

    @property
    def name(self) -> str:
        if self.card is not None:
            return getattr(self.card, "title", "") or getattr(
                self.card, "name", ""
            ) or f"卡牌 #{self.resource_id}"
        return self.item_name or f"道具 #{self.resource_id}"

    @property
    def subtitle(self) -> str:
        if self.card is not None:
            character = getattr(self.card, "character_name", "")
            if character:
                return character
            characters = getattr(self.card, "characters", None) or []
            return " / ".join(item.name for item in characters)
        return f"×{self.amount:,}" if self.amount > 1 else "道具"

    @property
    def image_url(self) -> str:
        if self.card is not None:
            return getattr(self.card, "thumb_url", "") or getattr(
                self.card, "art_url", ""
            )
        return self.item_icon

    @property
    def image_fallback(self) -> str:
        if self.card is not None:
            return getattr(self.card, "thumb_fallback", "") or getattr(
                self.card, "art_fallback", ""
            )
        return self.item_icon_fallback

    @property
    def art_url(self) -> str:
        return getattr(self.card, "art_url", "") or self.image_url

    @property
    def art_fallback(self) -> str:
        return getattr(self.card, "art_fallback", "") or self.image_fallback


@dataclass
class GachaOption:
    """One purchase option (paid/free single and ten-pull)."""

    slot: int
    label: str
    draw_count: int
    currency: str
    price: int
    first_time_price: int | None
    guarantee: str
    limit_label: str
    point: int
    guarantee_rarity: int = 0
    item_type: int = 0
    currency_icon: str = ""
    currency_icon_fallback: str = ""
    is_new_guarantee: bool = False
    limit_count: int = 0
    limit_reset: str = ""
    limit_reset_label: str = ""
    is_free: bool = False
    is_ad: bool = False
    is_pass: bool = False
    is_bonus: bool = False
    monthly_pass_ids: list[int] = field(default_factory=list)

    @property
    def price_label(self) -> str:
        return f"{self.price:,}" if self.price > 0 else "免费"

    @property
    def first_time_label(self) -> str:
        if self.first_time_price == 0:
            return "首次免费"
        if self.first_time_price is not None:
            return f"首次 {self.first_time_price:,}"
        return ""


@dataclass
class GachaBonus:
    """A bonus prize granted alongside a purchase."""

    label: str
    item_name: str
    item_icon: str
    count: int
    kind: str = "item"
    item_icon_fallback: str = ""
    rate: float = 0.0

    @property
    def count_label(self) -> str:
        return f"×{self.count:,}"

    @property
    def rate_label(self) -> str:
        return f"{self.rate:.1f}%" if self.rate > 0 else ""


@dataclass
class GachaStepUpStep:
    """One step in a step-up gacha chain."""

    step: int
    cost: int
    draw_count: int
    ensured_count: int = 0
    ensured_rarity: int = 0
    guarantee_label: str = ""

    @property
    def cost_label(self) -> str:
        return "免费" if self.cost <= 0 else f"{self.cost:,} 星钻"


@dataclass
class GachaStepUp:
    """Step-up chain metadata."""

    id: int
    name: str = ""
    steps: list[GachaStepUpStep] = field(default_factory=list)


@dataclass
class GachaGimmick:
    """Draw presentation weather rates."""

    id: int
    branch_name: str
    branch_entry: int
    normal_weight: int
    ssr_weight: int
    normal_rate_label: str = ""
    ssr_rate_label: str = ""


@dataclass
class Gacha:
    id: int
    name: str
    description: str
    banner_url: str
    banner_fallback: str
    logo_url: str
    logo_fallback: str
    start_at: str
    end_at: str
    start_dt: datetime | None
    end_dt: datetime | None
    is_limited: bool
    priority: int
    member_count: int
    support_count: int
    item_count: int
    pools: list[GachaPool]
    draws: list[GachaDraw]
    pickup_characters: list[Character]
    pickup_cards: list[Any]
    options: list[GachaOption]
    bonuses: list[GachaBonus]
    currency_label: str = ""
    search_text: str = ""
    gacha_types: list[str] = field(default_factory=list)
    gacha_type_label: str = ""
    view_label: str = ""
    step_up: GachaStepUp | None = None
    gimmicks: list[GachaGimmick] = field(default_factory=list)
    timezone: str = "UTC"

    @property
    def title_for_search(self) -> str:
        return self.name

    @property
    def display_id(self) -> int:
        return self.id

    @property
    def period_label(self) -> str:
        if self.start_at and self.end_at:
            return f"{self.start_at} – {self.end_at}"
        if self.end_at:
            return f"至 {self.end_at}"
        if self.start_at:
            return f"{self.start_at} 起"
        return "常驻开放"

    def status_at(self, now: datetime | None = None) -> str:
        current = (
            _normalize_dt(now, self.timezone)
            if now is not None
            else _now_in_tz(self.timezone)
        )
        start = _normalize_dt(self.start_dt, self.timezone)
        end = _normalize_dt(self.end_dt, self.timezone)
        assert current is not None
        if start and current < start:
            return "upcoming"
        if end and current > end:
            return "ended"
        if not start and not end:
            return "permanent"
        return "ongoing"

    @property
    def status(self) -> str:
        return self.status_at()

    @property
    def status_label(self) -> str:
        return {
            "ongoing": "进行中",
            "upcoming": "未开始",
            "ended": "已结束",
            "permanent": "常驻",
        }.get(self.status, "招募")

    @property
    def status_class(self) -> str:
        return {
            "ongoing": "event-live",
            "permanent": "event-live",
            "upcoming": "event-soon",
            "ended": "event-over",
        }.get(self.status, "event-over")

    def days_label_at(self, now: datetime | None = None) -> str:
        current = (
            _normalize_dt(now, self.timezone)
            if now is not None
            else _now_in_tz(self.timezone)
        )
        assert current is not None
        state = self.status_at(current)
        return _countdown_label(state, self.start_dt, self.end_dt, current, self.timezone)

    @property
    def days_label(self) -> str:
        return self.days_label_at()

    @property
    def max_pool_rate(self) -> float:
        return max((pool.rate for pool in self.pools), default=1.0) or 1.0

    @property
    def guarantee_label(self) -> str:
        return next(
            (
                option.guarantee
                for option in self.options
                if option.draw_count >= 10 and option.guarantee
            ),
            "",
        )

    @property
    def has_ten_guarantee(self) -> bool:
        """Whether this pool's ten-pull product guarantees a rarity."""
        return any(
            option.draw_count >= 10 and option.guarantee
            for option in self.options
        )

    @property
    def ten_guarantee_rarity(self) -> int:
        """The rarity a ten-pull guarantees, or 0 when there is no guarantee."""
        return next(
            (
                option.guarantee_rarity
                for option in self.options
                if option.draw_count >= 10 and option.guarantee
            ),
            0,
        )

    @property
    def has_ten_option(self) -> bool:
        """Whether the pool actually sells a ten-pull."""
        return any(option.draw_count >= 10 for option in self.options)

    @property
    def member_pools(self) -> list[GachaPool]:
        return [pool for pool in self.pools if pool.kind == "member"]

    @property
    def support_pools(self) -> list[GachaPool]:
        return [pool for pool in self.pools if pool.kind == "support"]

    @property
    def item_pools(self) -> list[GachaPool]:
        return [pool for pool in self.pools if pool.kind == "item"]


@dataclass
class Dataset:
    region: RegionProfile
    songs: list[Song]
    cards: list[Card]
    supports: list[SupportCard]
    stamps: list[Stamp]
    comics: list[Comic]
    events: list[Event]
    bands: dict[int, Band]
    characters: dict[int, Character]
    story_chapters: list[StoryChapter] = field(default_factory=list)
    script: str = "simplified"
    gachas: list[Gacha] = field(default_factory=list)
    perfect_timings: dict[int, tuple[float, float]] = field(default_factory=dict)
    just_types: set[int] = field(default_factory=set)
    # 乐队评级门槛 (rank, value)、高分评级段位 (bandId, grade, step, rating)
    # 与激奏舞台段位名称 / LP 门槛，供玩家资料卡使用。
    band_ranks: list[tuple[int, int]] = field(default_factory=list)
    band_high_score_ratings: list[tuple[int, int, int, int]] = field(
        default_factory=list
    )
    total_high_score_ratings: list[tuple[int, int, int]] = field(
        default_factory=list
    )
    arena_rank_names: dict[tuple[int, int, int], str] = field(default_factory=dict)
    arena_rank_lp: dict[tuple[int, int, int], int] = field(default_factory=dict)

    def items_for(self, kind: str) -> list[Any]:
        return {
            "song": self.songs,
            "card": self.cards,
            "support": self.supports,
            "stamp": self.stamps,
            "comic": self.comics,
            "event": self.events,
            "gacha": self.gachas,
        }[kind]


@dataclass
class _SkillDefinition:
    id: int
    name: str
    template: str
    fallback_description: str
    icon_url: str = ""
    icon_fallback: str = ""


@dataclass
class _SkillLibrary:
    """Skill definitions, their effect rows and the shared condition lookups."""

    definitions: dict[str, dict[int, _SkillDefinition]]
    effects: dict[str, dict[int, list[dict[str, Any]]]]
    context: SkillTextContext

    def build(self, label: str, kind: str, skill_id: Any) -> Skill | None:
        try:
            numeric = coerce_int(skill_id or 0)
        except (TypeError, ValueError):
            numeric = 0
        if numeric <= 0:
            return None
        definition = self.definitions.get(kind, {}).get(numeric)
        if definition is None:
            return None
        rows = self.effects.get(kind, {}).get(numeric, [])
        levels: list[SkillLevel] = []
        if rows:
            for level, level_rows in group_effects_by_level(rows):
                desc = compact_description(
                    format_description(definition.template, level_rows, self.context)
                )
                if desc:
                    levels.append(SkillLevel(level, desc))
        # The max level is what players compare; keep it as the summary. Without
        # effect tables (older/partial region data) or when formatting yields
        # empty lines, fall back to the cleaned template instead of showing "—".
        description = (
            levels[-1].description if levels else definition.fallback_description
        )
        return Skill(
            label=label,
            name=definition.name or f"技能 #{numeric}",
            description=description,
            levels=levels,
            skill_id=numeric,
            icon_url=definition.icon_url,
            icon_fallback=definition.icon_fallback,
        )


def _f32(value: float) -> float:
    return struct.unpack("f", struct.pack("f", value))[0]


def _scale_by_rate(maximum: int, rate: int) -> int:
    """The client's FloorToInt((float)(rate * max) / 1e4f)."""
    return math.floor(_f32(_f32(rate * maximum) / 10000))


def _scale_by_rate_factor(maximum: int, rate: int) -> int:
    """The client's awake term, which multiplies in the other order."""
    return math.floor(_f32(_f32(rate / 10000) * _f32(maximum)))


class DatasetBuilder:
    def __init__(
        self,
        region: RegionProfile,
        asset_base: str,
        script: str = "simplified",
    ) -> None:
        self.region = region
        self.script = script if script in SCRIPT_TEXT_FIELDS else "simplified"
        self.text_fields = SCRIPT_TEXT_FIELDS[self.script]
        self.assets = AssetBuilder(asset_base, region, self.script)

    def build(self, tables: dict[str, Any]) -> Dataset:
        text_rows = rows(tables.get("MasterText"))
        self.texts = {str(row.get("_id")): row for row in text_rows if row.get("_id")}

        self.bands = self._build_bands(rows(tables.get("MasterBand")))
        self.characters = self._build_characters(rows(tables.get("MasterCharacter")))
        scores = {
            coerce_int(row["_id"]): row
            for row in rows(tables.get("MasterLiveMusicScore"))
            if row.get("_id") is not None
        }
        categories = self._build_categories(rows(tables.get("MasterLiveMusicCategory")))
        tags = {
            coerce_int(row["_id"]): (
                self.text(str(row.get("_nameTextID") or "")),
                self.all_text(str(row.get("_nameTextID") or "")),
            )
            for row in rows(tables.get("MasterTag"))
            if row.get("_id") is not None
        }
        skill_icons = self._build_skill_icons(rows(tables.get("MasterSkillIcon")))
        skills = _SkillLibrary(
            definitions={
                "leader": self._build_skill_table(
                    rows(tables.get("MasterLeaderSkill")), skill_icons
                ),
                "live": self._build_skill_table(
                    rows(tables.get("MasterLiveSkill")), skill_icons
                ),
                "support": self._build_skill_table(
                    rows(tables.get("MasterSupportSkill")), skill_icons
                ),
                "gekisou": self._build_skill_table(
                    rows(tables.get("MasterGekisouSkill")), skill_icons
                ),
                "gekisou_support": self._build_skill_table(
                    rows(tables.get("MasterGekisouSupportSkill")), skill_icons
                ),
            },
            effects={
                "leader": self._effect_index(
                    rows(tables.get("MasterLeaderSkillEffect")), "_leaderSkillID"
                ),
                "live": self._effect_index(
                    rows(tables.get("MasterLiveSkillEffect")), "_liveSkillID"
                ),
                "support": self._effect_index(
                    rows(tables.get("MasterSupportSkillEffect")), "_supportSkillID"
                ),
                "gekisou": self._effect_index(
                    rows(tables.get("MasterGekisouSkillEffect")), "_gekisouSkillID"
                ),
                "gekisou_support": self._effect_index(
                    rows(tables.get("MasterGekisouSupportSkillEffect")),
                    "_gekisouSupportSkillID",
                ),
            },
            context=SkillTextContext(
                condition_sets=self._condition_sets(
                    rows(tables.get("MasterSkillConditionSet"))
                ),
                conditions=self._index(
                    rows(tables.get("MasterSkillCondition"))
                ),
                cumulative=self._index(
                    rows(tables.get("MasterSkillCumulativeCondition"))
                ),
                targets=self._index(rows(tables.get("MasterSkillTarget"))),
                band_names={band.id: band.name for band in self.bands.values()},
                character_names={
                    character.id: character.name
                    for character in self.characters.values()
                },
            ),
        )
        growth_tables = {
            "levels": rows(tables.get("MasterMemberCardLevel")),
            "level_limits": rows(tables.get("MasterMemberCardLevelLimit")),
            "awakes": rows(tables.get("MasterMemberCardAwake")),
            "awake_resources": rows(tables.get("MasterMemberCardAwakeResource")),
            "ranks": rows(tables.get("MasterMemberCardRank")),
            "skill_resources": rows(tables.get("MasterSkillLevelResource")),
            "support_levels": rows(tables.get("MasterSupportCardLevel")),
            "support_ranks": rows(tables.get("MasterSupportCardRank")),
            "items": rows(tables.get("MasterItem")),
        }

        cards = self._build_cards(
            rows(tables.get("MasterMemberCard")), skills, growth_tables, tags
        )
        supports = self._build_supports(
            rows(tables.get("MasterSupportCard")), skills, growth_tables
        )
        stamps = self._build_stamps(rows(tables.get("MasterStamp")))
        # Songs come after the reward sources: their live rules (score ranks,
        # score / combo rewards) resolve item names through the same tables.
        resolve_reward = self._make_reward_resolver(
            rows(tables.get("MasterItem")), cards, supports, stamps
        )
        songs = self._build_songs(
            rows(tables.get("MasterLiveMusic")),
            scores,
            categories,
            tags,
            resolve_reward,
            rows(tables.get("MasterLiveScoreRank")),
            rows(tables.get("MasterLiveMusicScoreReward")),
            rows(tables.get("MasterLiveMusicComboReward")),
        )
        comics = self._build_comics(rows(tables.get("MasterLoadingComics")))
        gachas = self._build_gachas(
            rows(tables.get("MasterGacha")),
            rows(tables.get("MasterGachaPrize")),
            rows(tables.get("MasterGachaLot")),
            rows(tables.get("MasterGachaProduct")),
            rows(tables.get("MasterGachaBonus")),
            rows(tables.get("MasterGachaBonusLot")),
            rows(tables.get("MasterItem")),
            cards,
            supports,
            resolve_reward,
            rows(tables.get("MasterGachaViewLabel")),
            rows(tables.get("MasterGachaStepUp")),
            rows(tables.get("MasterGachaGimmick")),
        )
        story_rows = rows(tables.get("MasterStoryChapter"))
        story_episode_rows = rows(tables.get("MasterStoryEpisode"))
        adv_rows = rows(tables.get("MasterAdv"))
        event_chapter_ids = {
            coerce_int(row.get("_storyChapterId") or 0)
            for row in rows(tables.get("MasterEvent"))
            if coerce_int(row.get("_storyChapterId") or 0) > 0
        }
        story_chapters = self._build_story_chapters(
            story_rows,
            story_episode_rows,
            adv_rows,
            event_chapter_ids,
        )
        events = self._build_events(
            rows(tables.get("MasterEvent")),
            rows(tables.get("MasterEventEffect")),
            rows(tables.get("MasterEventAchievementReward")),
            rows(tables.get("MasterEventAchievementLoopReward")),
            rows(tables.get("MasterReward")),
            rows(tables.get("MasterItem")),
            story_rows,
            rows(tables.get("MasterLiveEventPoint")),
            rows(tables.get("MasterLiveEventReward")),
            rows(tables.get("MasterChallengeLiveEventPoint")),
            rows(tables.get("MasterChallengeLiveEventReward")),
            resolve_reward,
            songs,
            cards,
            supports,
            tags=tags,
            pickup_cards=rows(tables.get("MasterEventPickUpCard")),
            episodes=story_episode_rows,
            advs=adv_rows,
            event_missions=rows(tables.get("MasterEventMission")),
            exchanges=rows(tables.get("MasterExchange")),
            box_gachas=rows(tables.get("MasterEventBoxGacha")),
            box_gacha_rewards=rows(tables.get("MasterEventBoxGachaReward")),
            ranking_rewards=rows(tables.get("MasterEventRankingReward")),
            challenge_music=rows(tables.get("MasterChallengeMusic")),
            challenge_boosts=rows(tables.get("MasterChallengeMusicBoostBonus")),
            challenge_ranking_rewards=rows(tables.get("MasterChallengeMusicRankingReward")),
            gachas=gachas,
            raw_gachas=rows(tables.get("MasterGacha")),
            gacha_lots=rows(tables.get("MasterGachaLot")),
            gacha_prizes=rows(tables.get("MasterGachaPrize")),
        )
        perfect_timings, just_types = self._build_judgement_timings(
            rows(tables.get("MasterLiveJudgementTiming"))
        )
        band_ranks: list[tuple[int, int]] = []
        for row in rows(tables.get("MasterBandRank")):
            rank = _table_int(row.get("_rank"))
            value = _table_int(row.get("_value"))
            if rank is None or value is None or rank <= 0:
                continue
            band_ranks.append((rank, value))
        band_ranks.sort()
        band_high_score_ratings: list[tuple[int, int, int, int]] = []
        for row in rows(tables.get("MasterLiveBandHighScoreRating")):
            band_id = _table_int(row.get("_bandId"))
            grade = _table_int(row.get("_grade"))
            step = _table_int(row.get("_step"))
            rating = _table_int(row.get("_rating"))
            if band_id is None or grade is None or step is None or rating is None:
                continue
            band_high_score_ratings.append((band_id, grade, step, rating))
        band_high_score_ratings.sort()
        total_high_score_ratings: list[tuple[int, int, int]] = []
        for row in rows(tables.get("MasterLiveTotalHighScoreRating")):
            grade = _table_int(row.get("_grade"))
            step = _table_int(row.get("_step"))
            rating = _table_int(row.get("_rating"))
            if grade is None or step is None or rating is None:
                continue
            total_high_score_ratings.append((grade, step, rating))
        total_high_score_ratings.sort()
        arena_rank_names: dict[tuple[int, int, int], str] = {}
        arena_rank_lp: dict[tuple[int, int, int], int] = {}
        for row in rows(tables.get("MasterArenaRank")):
            band_id = _table_int(row.get("_bandId"))
            rank = _table_int(row.get("_rank"))
            division = _table_int(row.get("_division"))
            lp = _table_int(row.get("_lp"))
            if (
                band_id is None or rank is None or division is None or lp is None
                or band_id <= 0 or rank <= 0 or division <= 0
            ):
                continue
            name = self.text(str(row.get("_nameTextId") or ""))
            if name:
                arena_rank_names[(band_id, rank, division)] = name
            arena_rank_lp[(band_id, rank, division)] = lp

        return Dataset(
            region=self.region,
            songs=songs,
            cards=cards,
            supports=supports,
            stamps=stamps,
            comics=comics,
            events=events,
            bands=self.bands,
            characters=self.characters,
            story_chapters=story_chapters,
            script=self.script,
            gachas=gachas,
            perfect_timings=perfect_timings,
            just_types=just_types,
            band_ranks=band_ranks,
            band_high_score_ratings=band_high_score_ratings,
            total_high_score_ratings=total_high_score_ratings,
            arena_rank_names=arena_rank_names,
            arena_rank_lp=arena_rank_lp,
        )

    # -- text ------------------------------------------------------------------
    def text(self, text_id: str) -> str:
        if not text_id:
            return ""
        row = self.texts.get(text_id)
        if not row:
            return text_id
        for field_name in self.text_fields:
            value = _text_value(row.get(field_name))
            if value and value != text_id:
                return clean_text(value)
        return text_id

    def opt_text(self, text_id: str) -> str:
        """Like ``text()``, but returns ``""`` when the key is missing from MasterText."""
        if not text_id or text_id not in self.texts:
            return ""
        resolved = self.text(text_id)
        return "" if resolved == text_id else resolved

    def raw_text(self, text_id: str, field_name: str) -> str:
        row = self.texts.get(text_id) or {}
        return clean_text(_text_value(row.get(field_name)))

    def template_text(self, text_id: str) -> str:
        """The untrimmed template, keeping the ``{effects[...]}`` placeholders."""
        if not text_id:
            return ""
        row = self.texts.get(text_id) or {}
        for field_name in self.text_fields:
            value = _text_value(row.get(field_name))
            if value and value != text_id:
                return value
        return ""

    def all_text(self, text_id: str) -> str:
        """Every language of a row, for cross-language search."""
        row = self.texts.get(text_id) or {}
        values = []
        for field_name in (
            "_japanese",
            "_english",
            "_simplifiedChinese",
            "_traditionalChinese",
            "_korean",
        ):
            value = clean_text(_text_value(row.get(field_name)))
            if value and value != text_id and value not in values:
                values.append(value)
        return " ".join(values)

    # -- lookups ---------------------------------------------------------------
    @staticmethod
    def _build_judgement_timings(
        data: Iterable[dict[str, Any]],
    ) -> tuple[dict[int, tuple[float, float]], set[int]]:
        perfect_timings: dict[int, tuple[float, float]] = {}
        just_types: set[int] = set()
        for row in data:
            jtype = coerce_int(row.get("_noteJudgementType") or 0)
            sim = coerce_int(row.get("_noteSimulateJudgement") or 0)
            assist = coerce_int(row.get("_assistLevel") or 0)
            if assist == 0 and sim == 5:
                perfect_timings[jtype] = (
                    coerce_float(row.get("_beforeMs"), 0.0),
                    coerce_float(row.get("_afterMs"), 0.0),
                )
            if sim == 6:
                just_types.add(jtype)
        return perfect_timings, just_types

    def _build_bands(self, data: Iterable[dict[str, Any]]) -> dict[int, Band]:
        result: dict[int, Band] = {}
        for row in data:
            band_id = coerce_int(row.get("_id") or 0)
            if not band_id:
                continue
            rank_up_items = {
                rarity: coerce_int(row.get(field_name) or 0)
                for rarity, field_name in (
                    (2, "_rankUpItemIdForRarityR"),
                    (3, "_rankUpItemIdForRaritySR"),
                    (4, "_rankUpItemIdForRaritySSR"),
                    (20, "_rankUpItemIdForRarityBD"),
                )
                if coerce_int(row.get(field_name) or 0) > 0
            }
            result[band_id] = Band(
                id=band_id,
                name=self.text(str(row.get("_nameTextID") or "")),
                color=(str(row.get("_mainColorCode") or "#0072C2")).strip() or "#0072C2",
                search_names=self.all_text(str(row.get("_nameTextID") or "")),
                rank_up_items=rank_up_items,
            )
        return result

    def _build_characters(
        self, data: Iterable[dict[str, Any]]
    ) -> dict[int, Character]:
        result: dict[int, Character] = {}
        for row in data:
            character_id = coerce_int(row.get("_id") or 0)
            if not character_id:
                continue
            band_id = coerce_int(row.get("_bandID") or 0)
            band = self.bands.get(band_id)
            face, face_fb = self.assets.derivative(
                f"Character/Image/{character_id}/character_face_icon"
            )
            name_text_id = str(row.get("_nameTextID") or "")
            short_text_id = str(row.get("_shortNameTextID") or "")
            result[character_id] = Character(
                id=character_id,
                name=self.text(name_text_id),
                short_name=self.text(short_text_id),
                band_id=band_id,
                band_name=band.name if band else "",
                color=(str(row.get("_mainColorCode") or "#0072C2")).strip() or "#0072C2",
                sub_color=(str(row.get("_subColorCode") or "#FFFFFF")).strip() or "#FFFFFF",
                face_url=face,
                face_fallback=face_fb,
                display_order=coerce_int(row.get("_displayOrder") or 0),
                is_non_playable=bool(row.get("_isNonPlayable")),
                search_names=(
                    f"{self.all_text(name_text_id)} {self.all_text(short_text_id)}"
                    f" {' '.join(character_aliases(character_id))}"
                ).strip(),
                birthday_month=coerce_int(row.get("_birthdayMonth") or 0),
                birthday_day=coerce_int(row.get("_birthdayDay") or 0),
                part=str(row.get("_bandPart") or "").strip(),
                voice_actor=self.opt_text(str(row.get("_voiceActorTextId") or "")),
                catch_copy=self.opt_text(str(row.get("_catchCopyTextId") or "")),
                bio=self.opt_text(str(row.get("_descriptionTextId") or "")),
                blood_type=self.opt_text(str(row.get("_bloodTypeTextId") or "")),
                height=self.opt_text(str(row.get("_heightTextId") or "")),
                constellation=self.opt_text(str(row.get("_constellationTextId") or "")),
                school=self.opt_text(str(row.get("_schoolTextId") or "")),
                school_class=self.opt_text(str(row.get("_schoolClassTextId") or "")),
                favorite_food=self.opt_text(str(row.get("_favoriteFoodTextId") or "")),
                hobby=self.opt_text(str(row.get("_hobbyTextId") or "")),
            )
        return result

    def _build_categories(
        self, data: Iterable[dict[str, Any]]
    ) -> dict[int, tuple[str, str]]:
        result: dict[int, tuple[str, str]] = {}
        for row in data:
            text_key = str(row.get("_textKey") or "")
            pair = (self.text(text_key), self.all_text(text_key))
            for category_id in _table_list(row.get("_musicCategories")):
                result[coerce_int(category_id)] = pair
        return result

    def _build_skill_icons(
        self, data: Iterable[dict[str, Any]]
    ) -> dict[int, tuple[str, str]]:
        return {
            coerce_int(row.get("_id") or 0): self.assets.skill_icon(
                str(row.get("_normalIconAssetName") or "")
            )
            for row in data
            if row.get("_id")
        }

    def _build_skill_table(
        self,
        data: Iterable[dict[str, Any]],
        icons: Mapping[int, tuple[str, str]],
    ) -> dict[int, _SkillDefinition]:
        result: dict[int, _SkillDefinition] = {}
        for row in data:
            skill_id = coerce_int(row.get("_id") or 0)
            if not skill_id:
                continue
            icon_url, icon_fallback = icons.get(
                coerce_int(row.get("_skillIconID") or 0), ("", "")
            )
            text_id = str(row.get("_descriptionTextFormatID") or "")
            result[skill_id] = _SkillDefinition(
                id=skill_id,
                name=self.text(str(row.get("_nameTextID") or "")),
                # Keep the placeholders: the formatter fills them per level.
                template=self.template_text(text_id),
                fallback_description=compact_description(self.text(text_id)),
                icon_url=icon_url,
                icon_fallback=icon_fallback,
            )
        return result

    @staticmethod
    def _index(data: Iterable[dict[str, Any]]) -> dict[int, dict[str, Any]]:
        return {
            coerce_int(row.get("_id") or 0): row
            for row in data
            if row.get("_id") is not None
        }

    @staticmethod
    def _effect_index(
        data: Iterable[dict[str, Any]], field_name: str
    ) -> dict[int, list[dict[str, Any]]]:
        result: dict[int, list[dict[str, Any]]] = {}
        for row in data:
            skill_id = coerce_int(row.get(field_name) or 0)
            if skill_id:
                result.setdefault(skill_id, []).append(row)
        return result

    @staticmethod
    def _condition_sets(
        data: Iterable[dict[str, Any]]
    ) -> dict[int, list[dict[str, Any]]]:
        result: dict[int, list[dict[str, Any]]] = {}
        for row in data:
            result.setdefault(coerce_int(row.get("_group") or 0), []).append(row)
        return result

    def _characters(self, ids: Iterable[int]) -> list[Character]:
        result = []
        for character_id in _table_list(ids):
            character = self.characters.get(coerce_int(character_id))
            if character:
                result.append(character)
        return result

    def _band(self, band_id: int) -> Band | None:
        return self.bands.get(band_id)

    # -- songs -----------------------------------------------------------------
    def _build_songs(
        self,
        data: Iterable[dict[str, Any]],
        scores: dict[int, dict[str, Any]],
        categories: dict[int, tuple[str, str]],
        tags: dict[int, tuple[str, str]],
        resolve_reward: Callable[[dict[str, Any]], tuple[str, str, int]],
        score_rank_rows: Iterable[dict[str, Any]],
        score_reward_rows: Iterable[dict[str, Any]],
        combo_rows: Iterable[dict[str, Any]],
    ) -> list[Song]:
        ranks_by_group: dict[int, list[dict[str, Any]]] = {}
        for entry in score_rank_rows:
            ranks_by_group.setdefault(coerce_int(entry.get("_group") or 0), []).append(entry)
        score_rewards_by_group: dict[int, dict[int, list[str]]] = {}
        for entry in score_reward_rows:
            name, _, count = resolve_reward(entry)
            score_rewards_by_group.setdefault(coerce_int(entry.get("_group") or 0), {}).setdefault(
                coerce_int(entry.get("_liveScoreRank") or 0), []
            ).append(f"{name} ×{count}" if name and count > 1 else name)
        combos_by_group: dict[int, dict[int, dict[int, list[dict[str, Any]]]]] = {}
        for entry in combo_rows:
            tier_value = entry.get("_comboRateType")
            tier = coerce_int(tier_value) if tier_value is not None else -1
            combos_by_group.setdefault(coerce_int(entry.get("_group") or 0), {}).setdefault(
                coerce_int(entry.get("_difficulty") or 0), {}
            ).setdefault(tier, []).append(entry)
        difficulty_index = {
            key: index for index, (key, _label, _field, _color) in enumerate(DIFFICULTIES)
        }
        result: list[Song] = []
        for row in data:
            song_id = coerce_int(row.get("_id") or 0)
            if not song_id:
                continue
            band_ids = [coerce_int(value) for value in _table_list(row.get("_bandIDs"))]
            band = self._band(band_ids[0]) if band_ids else None
            band_name = band.name if band else self.text(str(row.get("_bandNameTextID") or ""))
            jacket, jacket_fb = self.assets.jacket(str(row.get("_jacketAssetName") or ""))
            difficulties = []
            for key, label, field_name, color in DIFFICULTIES:
                score_id = coerce_int(row.get(field_name) or 0)
                score = scores.get(score_id)
                if not score:
                    continue
                difficulties.append(
                    Difficulty(
                        key=key,
                        label=label,
                        color=color,
                        level=coerce_int(score.get("_musicScoreLevel") or 0),
                        display_level=format_level(
                            score.get("_musicScoreDisplayLevel")
                            or score.get("_musicScoreLevel")
                        ),
                        notes=coerce_int(score.get("_fullComboCount") or 0),
                        score_id=score_id,
                        chart_key=str(score.get("_musicScoreTextFileName") or ""),
                    )
                )
            music_type = coerce_int(row.get("_musicType") or 0)
            type_label, _, type_color = ATTRIBUTES.get(
                music_type, ("", "", "#0072C2")
            )
            type_icon = attribute_icon(music_type)
            category_pairs = [
                categories.get(coerce_int(category_id))
                for category_id in _table_list(row.get("_musicCategories"))
            ]
            category_labels = [
                pair[0] if pair else MUSIC_CATEGORY_FALLBACK.get(coerce_int(category_id), "")
                for category_id, pair in zip(
                    _table_list(row.get("_musicCategories")), category_pairs
                )
            ]
            category_search = [pair[1] for pair in category_pairs if pair]
            tag_pairs = [
                tags.get(coerce_int(tag_id))
                for tag_id in _table_list(row.get("_bestMusicTagIDs"))
            ]
            tag_labels = [
                pair[0]
                for pair in tag_pairs
                if pair and pair[0] and pair[0] != band_name
            ]
            tag_search = [pair[1] for pair in tag_pairs if pair]
            vocalists = self._characters(_table_list(row.get("_vocalCharacterIDs")))
            title = self.text(str(row.get("_titleTextID") or ""))
            title_ja = self.raw_text(str(row.get("_titleTextID") or ""), "_japanese")
            phonetic = self.text(str(row.get("_phoneticTextID") or ""))
            start_at = str(row.get("_startAt") or "")
            start_dt = parse_date(start_at)
            composer = self.text(str(row.get("_composerTextID") or ""))
            lyricist = self.text(str(row.get("_lyricistTextID") or ""))
            arranger = self.text(str(row.get("_arrangerTextID") or ""))
            gekisou_mission_codes = [
                coerce_int(row.get(f"_gekisouMission{index}") or 0)
                for index in (1, 2, 3)
                if coerce_int(row.get(f"_gekisouMission{index}") or 0) in GEKISOU_MISSION_LABELS
            ]
            mission_counts: dict[int, int] = {}
            for mission in gekisou_mission_codes:
                mission_counts[mission] = mission_counts.get(mission, 0) + 1
            gekisou_missions = [
                GEKISOU_MISSION_LABELS[mission]
                + (f" ×{count}" if count > 1 else "")
                for mission, count in mission_counts.items()
            ]
            gekisou_segments = [
                GekisouSegment(
                    index=idx + 1,
                    mission=mission,
                    mission_label=GEKISOU_MISSION_LABELS[mission],
                )
                for idx, mission in enumerate(gekisou_mission_codes)
            ]
            score_ranks: list[ScoreRank] = []
            rewards = score_rewards_by_group.get(
                coerce_int(row.get("_scoreRankRewardGroup") or 0), {}
            )
            for entry in sorted(
                ranks_by_group.get(coerce_int(row.get("_liveScoreRankGroup") or 0), []),
                key=lambda entry: coerce_int(entry.get("_liveScoreRank") or 0),
            ):
                required = coerce_int(entry.get("_requiredScore") or 0)
                # The D row always requires 0 and pays nothing; the page hides it.
                if required <= 0:
                    continue
                rank_id = coerce_int(entry.get("_liveScoreRank") or 0)
                score_ranks.append(
                    ScoreRank(
                        label=SCORE_GRADES.get(rank_id, str(rank_id)),
                        required=required,
                        battle=coerce_int(entry.get("_battleLiveRequiredScore") or 0),
                        reward="、".join(_table_list(rewards.get(rank_id))),
                    )
                )
            combo_tiers_by_diff: dict[str, list[ComboTier]] = {}
            combo_group = combos_by_group.get(
                coerce_int(row.get("_comboRewardGroup") or 0), {}
            )
            for diff in difficulties:
                diff_tiers = combo_group.get(difficulty_index.get(diff.key, -1), {})
                tier_list: list[ComboTier] = []
                for tier_code, percent in COMBO_TIERS:
                    entries = _table_list(diff_tiers.get(tier_code))
                    if not entries:
                        continue
                    labels = []
                    for entry in entries:
                        name, _, count = resolve_reward(entry)
                        labels.append(
                            f"{name} ×{count}" if name and count > 1 else name
                        )
                    tier_list.append(
                        ComboTier(
                            label="全连" if percent >= 100 else f"{percent}%",
                            combo=math.ceil(diff.notes * percent / 100),
                            reward="、".join(labels),
                            difficulty=diff.key,
                            difficulty_label=diff.label,
                        )
                    )
                if tier_list:
                    combo_tiers_by_diff[diff.key] = tier_list
            combo_tiers: list[ComboTier] = (
                combo_tiers_by_diff.get(difficulties[-1].key, [])
                if difficulties
                else []
            )
            ruby_title = self.opt_text(str(row.get("_rubyTitleTextID") or ""))
            if ruby_title == title:
                ruby_title = ""
            has_mv = bool(row.get("_musicVideoIDs"))
            char_color = vocalists[0].color if vocalists else (band.color if band else "#0072C2")
            char_sub_color = vocalists[0].sub_color if vocalists else "#FFFFFF"
            search_parts = [
                title,
                title_ja,
                ruby_title,
                phonetic,
                self.all_text(str(row.get("_titleTextID") or "")),
                band_name,
                self.all_text(str(row.get("_bandNameTextID") or "")),
                band.search_names if band else "",
                str(song_id),
                composer,
                lyricist,
                arranger,
                *category_labels,
                *category_search,
                *tag_labels,
                *tag_search,
                *(character.name for character in vocalists),
                *(character.short_name for character in vocalists),
                *(character.search_names for character in vocalists),
            ]
            result.append(
                Song(
                    id=song_id,
                    title=title or f"#{song_id}",
                    title_ja=title_ja,
                    phonetic=phonetic,
                    band_id=band.id if band else (band_ids[0] if band_ids else 0),
                    band_name=band_name,
                    band_color=band.color if band else "#0072C2",
                    vocalists=vocalists,
                    type_label=type_label,
                    type_color=type_color,
                    type_icon=type_icon,
                    type_id=music_type,
                    ruby_title=ruby_title,
                    has_mv=has_mv,
                    categories=[value for value in category_labels if value],
                    tags=[value for value in tag_labels if value],
                    difficulties=difficulties,
                    jacket_url=jacket,
                    jacket_fallback=jacket_fb,
                    composer=composer,
                    lyricist=lyricist,
                    arranger=arranger,
                    start_at=format_date(start_at),
                    start_dt=start_dt,
                    sort_order=coerce_int(row.get("_sortOrder") or song_id),
                    search_text=" ".join(search_parts).lower(),
                    timezone=self.region.timezone,
                    gekisou_missions=gekisou_missions,
                    gekisou_mission_codes=gekisou_mission_codes,
                    gekisou_segments=gekisou_segments,
                    score_ranks=score_ranks,
                    combo_tiers=combo_tiers,
                    combo_tiers_by_diff=combo_tiers_by_diff,
                    character_color=char_color,
                    character_sub_color=char_sub_color,
                )
            )
        result.sort(key=lambda song: (song.sort_order, song.id))
        return result

    # -- member cards ----------------------------------------------------------
    def _build_cards(
        self,
        data: Iterable[dict[str, Any]],
        skills: _SkillLibrary,
        growth_tables: Mapping[str, list[dict[str, Any]]],
        tags: Mapping[int, tuple[str, str]] | None = None,
    ) -> list[Card]:
        item_by_id = {
            coerce_int(entry.get("_id") or 0): entry
            for entry in growth_tables.get("items", [])
            if entry.get("_id") is not None
        }
        tags = tags or {}
        result: list[Card] = []
        for row in data:
            card_id = coerce_int(row.get("_id") or 0)
            if not card_id:
                continue
            rarity = coerce_int(row.get("_rarity") or 0)
            if rarity not in MEMBER_RARITIES:
                continue
            character_id = coerce_int(row.get("_characterID") or 0)
            character = self.characters.get(character_id)
            band = self._band(character.band_id) if character else None
            rarity_label, rarity_color = MEMBER_RARITIES[rarity]
            card_type = coerce_int(row.get("_cardType") or 0)
            type_label, _, type_color = ATTRIBUTES.get(
                card_type, ("", "", "#0072C2")
            )
            type_icon = attribute_icon(card_type)
            title = self.text(str(row.get("_subtitleTextID") or ""))
            character_name = self.text(str(row.get("_nameTextID") or "")) or (
                character.name if character else ""
            )
            gacha_voice = self.opt_text(str(row.get("_gachaVoiceTextId") or ""))
            best_music_tags = [
                tags[coerce_int(tag_id)][0]
                for tag_id in _table_list(row.get("_bestMusicTagIDs"))
                if coerce_int(tag_id) in tags and tags[coerce_int(tag_id)][0]
            ]
            tag_search = [
                tags[coerce_int(tag_id)][1]
                for tag_id in _table_list(row.get("_bestMusicTagIDs"))
                if coerce_int(tag_id) in tags and tags[coerce_int(tag_id)][1]
            ]
            asset_id = coerce_int(row.get("_assetID") or card_id)
            art, art_fb = self.assets.card_full(asset_id)
            thumb, thumb_fb = self.assets.card_thumb(asset_id)
            face, face_fb = self.assets.character_face(character_id)
            card_skills = [
                skill
                for skill in (
                    skills.build("队长技能", "leader", row.get("_leaderSkillID")),
                    skills.build("Live 技能", "live", row.get("_liveSkillID")),
                    skills.build("激奏技能", "gekisou", row.get("_gekisouSkillID")),
                )
                if skill is not None
            ]
            performance = coerce_int(row.get("_performancePowerMax") or 0)
            technic = coerce_int(row.get("_technicPowerMax") or 0)
            visual = coerce_int(row.get("_visualPowerMax") or 0)
            growth = self._build_card_growth(
                row, performance, technic, visual, growth_tables
            )
            materials = self._build_card_materials(
                row, band, rarity, growth_tables, item_by_id
            )
            start_at = str(row.get("_startAt") or "")
            start_dt = parse_date(start_at)
            char_color = character.color if character else (band.color if band else "#0072C2")
            char_sub_color = character.sub_color if character else "#FFFFFF"
            search_parts = [
                title,
                self.all_text(str(row.get("_subtitleTextID") or "")),
                character_name,
                self.all_text(str(row.get("_nameTextID") or "")),
                character.name if character else "",
                character.short_name if character else "",
                character.search_names if character else "",
                band.name if band else "",
                band.search_names if band else "",
                rarity_label,
                type_label,
                *best_music_tags,
                *tag_search,
                str(card_id),
            ]
            result.append(
                Card(
                    id=card_id,
                    asset_id=asset_id,
                    title=title or f"卡牌 #{card_id}",
                    character_name=character_name,
                    character_id=character_id,
                    band_id=band.id if band else 0,
                    band_name=band.name if band else "",
                    band_color=band.color if band else "#0072C2",
                    rarity=rarity,
                    rarity_label=rarity_label,
                    rarity_color=rarity_color,
                    rarity_icon=rarity_icon("card", rarity),
                    type_label=type_label,
                    type_color=type_color,
                    type_icon=type_icon,
                    type_id=card_type,
                    performance=performance,
                    technic=technic,
                    visual=visual,
                    total_power=performance + technic + visual,
                    art_url=art,
                    art_fallback=art_fb,
                    thumb_url=thumb,
                    thumb_fallback=thumb_fb,
                    face_url=face,
                    face_fallback=face_fb,
                    skills=card_skills,
                    start_at=format_date(start_at),
                    start_dt=start_dt,
                    search_text=" ".join(search_parts).lower(),
                    timezone=self.region.timezone,
                    growth=growth,
                    gacha_voice=gacha_voice,
                    best_music_tags=best_music_tags,
                    materials=materials,
                    character_color=char_color,
                    character_sub_color=char_sub_color,
                )
            )
        # Release order, newest first: the list is a release timeline, not a
        # rarity ranking (the no-keyword browse already shows the newest 20).
        result.sort(
            key=lambda card: (card.start_dt or datetime.min, card.id), reverse=True
        )
        return result

    # -- support cards ---------------------------------------------------------
    def _build_supports(
        self,
        data: Iterable[dict[str, Any]],
        skills: _SkillLibrary,
        growth_tables: Mapping[str, list[dict[str, Any]]],
    ) -> list[SupportCard]:
        result: list[SupportCard] = []
        for row in data:
            support_id = coerce_int(row.get("_id") or 0)
            if not support_id:
                continue
            rarity = coerce_int(row.get("_rarity") or 0)
            if rarity not in SUPPORT_RARITIES:
                continue
            characters = self._characters(_table_list(row.get("_characterIDs")))
            band = self._band(characters[0].band_id) if characters else None
            rarity_label, rarity_color = SUPPORT_RARITIES[rarity]
            card_type = coerce_int(row.get("_cardType") or 0)
            type_label, _, type_color = ATTRIBUTES.get(
                card_type, ("", "", "#0072C2")
            )
            type_icon = attribute_icon(card_type)
            title = self.text(str(row.get("_descriptionTextID") or ""))
            name = self.text(str(row.get("_nameTextID") or ""))
            diary = self.text(str(row.get("_diaryTextID") or ""))
            if diary.strip().lower() in {"coming soon", "敬请期待", "敬請期待"}:
                diary = ""
            asset_id = coerce_int(row.get("_assetID") or support_id)
            art, art_fb = self.assets.support_full(asset_id)
            thumb, thumb_fb = self.assets.support_thumb(asset_id)
            support_card_skills = [
                skill
                for skill in (
                    skills.build("Live 支援技能 1", "support", row.get("_supportSkillId01")),
                    skills.build("Live 支援技能 2", "support", row.get("_supportSkillId02")),
                    skills.build(
                        "激奏支援技能 1",
                        "gekisou_support",
                        row.get("_gekisouSupportSkillId01"),
                    ),
                    skills.build(
                        "激奏支援技能 2",
                        "gekisou_support",
                        row.get("_gekisouSupportSkillId02"),
                    ),
                )
                if skill is not None
            ]
            raw_perf = coerce_int(row.get("_performancePowerMax") or 0)
            raw_tech = coerce_int(row.get("_technicPowerMax") or 0)
            raw_vis = coerce_int(row.get("_visualPowerMax") or 0)
            growth = self._build_support_growth(
                row, raw_perf, raw_tech, raw_vis, growth_tables
            )
            performance = growth.performance if growth and growth.total_power > 0 else raw_perf
            technic = growth.technic if growth and growth.total_power > 0 else raw_tech
            visual = growth.visual if growth and growth.total_power > 0 else raw_vis
            materials = self._build_support_materials(
                row,
                support_id,
                f"{name} · {title}" if name and title else (title or name),
                thumb,
                thumb_fb,
                growth_tables,
            )
            start_at = str(row.get("_startAt") or "")
            start_dt = parse_date(start_at)
            char_color = (
                characters[0].color
                if characters
                else (band.color if band else "#0072C2")
            )
            char_sub_color = characters[0].sub_color if characters else "#FFFFFF"
            search_parts = [
                title,
                self.all_text(str(row.get("_descriptionTextID") or "")),
                name,
                self.all_text(str(row.get("_nameTextID") or "")),
                *(character.name for character in characters),
                *(character.short_name for character in characters),
                *(character.search_names for character in characters),
                band.name if band else "",
                band.search_names if band else "",
                rarity_label,
                type_label,
                str(support_id),
            ]
            result.append(
                SupportCard(
                    id=support_id,
                    asset_id=asset_id,
                    title=title or f"支援卡 #{support_id}",
                    name=name,
                    characters=characters,
                    band_id=band.id if band else 0,
                    band_name=band.name if band else "",
                    band_color=band.color if band else "#0072C2",
                    rarity=rarity,
                    rarity_label=rarity_label,
                    rarity_color=rarity_color,
                    rarity_icon=rarity_icon("support", rarity),
                    type_label=type_label,
                    type_color=type_color,
                    type_icon=type_icon,
                    type_id=card_type,
                    performance=performance,
                    technic=technic,
                    visual=visual,
                    total_power=performance + technic + visual,
                    art_url=art,
                    art_fallback=art_fb,
                    thumb_url=thumb,
                    thumb_fallback=thumb_fb,
                    skills=support_card_skills,
                    start_at=format_date(start_at),
                    start_dt=start_dt,
                    search_text=" ".join(search_parts).lower(),
                    timezone=self.region.timezone,
                    growth=growth,
                    diary=diary,
                    is_special=(rarity == 10),
                    materials=materials,
                    character_color=char_color,
                    character_sub_color=char_sub_color,
                )
            )
        # Release order, newest first: the list is a release timeline, not a
        # rarity ranking (the no-keyword browse already shows the newest 20).
        result.sort(
            key=lambda card: (card.start_dt or datetime.min, card.id), reverse=True
        )
        return result

    # -- stamps ----------------------------------------------------------------
    def _build_stamps(self, data: Iterable[dict[str, Any]]) -> list[Stamp]:
        result: list[Stamp] = []
        for row in data:
            stamp_id = coerce_int(row.get("_id") or 0)
            if not stamp_id:
                continue
            characters = self._characters(_table_list(row.get("_characterIds")))
            band = self._band(characters[0].band_id) if characters else None
            name = self.text(str(row.get("_nameTextId") or ""))
            image, image_fb = self.assets.stamp(str(row.get("_stampAsset") or ""))
            start_at = str(row.get("_startAt") or "")
            search_parts = [
                name,
                self.all_text(str(row.get("_nameTextId") or "")),
                *(character.name for character in characters),
                *(character.short_name for character in characters),
                *(character.search_names for character in characters),
                band.name if band else "",
                band.search_names if band else "",
                str(stamp_id),
            ]
            result.append(
                Stamp(
                    id=stamp_id,
                    name=name or f"贴纸 #{stamp_id}",
                    characters=characters,
                    band_id=band.id if band else 0,
                    band_name=band.name if band else "",
                    band_color=band.color if band else "#0072C2",
                    image_url=image,
                    image_fallback=image_fb,
                    category=coerce_int(row.get("_stampCategory") or 0),
                    start_at=format_date(start_at),
                    start_dt=parse_date(start_at),
                    search_text=" ".join(search_parts).lower(),
                )
            )
        result.sort(key=lambda stamp: stamp.id)
        return result

    # -- loading comics --------------------------------------------------------
    def _build_comics(self, data: Iterable[dict[str, Any]]) -> list[Comic]:
        result: list[Comic] = []
        for row in data:
            comic_id = coerce_int(row.get("_id") or 0)
            if not comic_id:
                continue
            characters = self._characters(_table_list(row.get("_characterIds")))
            band = self._band(characters[0].band_id) if characters else None
            image, image_fb = self.assets.comic(str(row.get("_imageAsset") or ""))
            name = f"四格漫画 #{comic_id}"
            start_at = str(row.get("_startAt") or "")
            search_parts = [
                name,
                str(comic_id),
                *(character.name for character in characters),
                *(character.short_name for character in characters),
                *(character.search_names for character in characters),
                band.name if band else "",
                band.search_names if band else "",
            ]
            result.append(
                Comic(
                    id=comic_id,
                    name=name,
                    characters=characters,
                    band_id=band.id if band else 0,
                    band_name=band.name if band else "",
                    band_color=band.color if band else "#0072C2",
                    image_url=image,
                    image_fallback=image_fb,
                    order=coerce_int(row.get("_order") or comic_id),
                    start_at=format_date(start_at),
                    start_dt=parse_date(start_at),
                    search_text=" ".join(search_parts).lower(),
                )
            )
        result.sort(key=lambda comic: (comic.order, comic.id))
        return result

    # -- rewards ---------------------------------------------------------------
    def _make_reward_resolver(
        self,
        item_rows: Iterable[dict[str, Any]],
        cards: list[Card],
        supports: list[SupportCard],
        stamps: list[Stamp],
    ) -> Callable[[dict[str, Any]], tuple[str, str, int]]:
        """Resolves one MasterReward-shaped row into (name, icon, count).

        Shared by the event rewards and the song live rules (score / combo
        rewards), which carry the same ``_resourceType/_resourceId/_resourceCount``
        fields.
        """
        item_by_id = {
            coerce_int(row.get("_id") or 0): row
            for row in item_rows
            if row.get("_id") is not None
        }
        card_by_id = {card.id: card for card in cards}
        support_by_id = {card.id: card for card in supports}
        stamp_by_id = {stamp.id: stamp for stamp in stamps}

        def resolve(reward: dict[str, Any]) -> tuple[str, str, int]:
            resource_type = coerce_int(reward.get("_resourceType") or 0)
            resource_id = coerce_int(reward.get("_resourceId") or 0)
            count = coerce_int(reward.get("_resourceCount") or 0)
            name = ""
            icon = ""
            if resource_type == 1:
                item = item_by_id.get(resource_id)
                if item:
                    name = self.text(str(item.get("_nameTextId") or ""))
                    image_path = str(item.get("_imagePath") or "")
                    if image_path:
                        icon = self.assets.item(image_path)[0]
            elif resource_type == 2:
                card = card_by_id.get(resource_id)
                if card:
                    name = (
                        f"{card.character_name} · {card.title}"
                        if card.character_name
                        else card.title
                    )
                    icon = card.thumb_url
            elif resource_type == 3:
                card = support_by_id.get(resource_id)
                if card:
                    people = "、".join(
                        character.name for character in card.characters[:2]
                    )
                    name = f"{people} · {card.title}" if people else card.title
                    icon = card.thumb_url
            elif resource_type == 9:
                stamp = stamp_by_id.get(resource_id)
                if stamp:
                    name = stamp.name
                    icon = stamp.image_url
            if not name:
                name = f"奖励 #{resource_id}" if resource_id else "奖励"
            return name, icon, count

        return resolve

    # -- story chapters --------------------------------------------------------
    @staticmethod
    def _episode_kind_order(entry: Mapping[str, Any]) -> int:
        if entry.get("_isAnotherEpisode"):
            return 1
        if entry.get("_isExtraEpisode"):
            return 2
        return 0

    def _build_story_episodes(
        self,
        chapter_id: int,
        episodes_by_chapter: Mapping[int, list[dict[str, Any]]],
        adv_by_id: Mapping[int, dict[str, Any]],
    ) -> list[EventStoryEpisode]:
        result: list[EventStoryEpisode] = []
        for ep in sorted(
            episodes_by_chapter.get(chapter_id, []),
            key=lambda entry: (
                self._episode_kind_order(entry),
                coerce_int(entry.get("_episodeNumber") or 0),
                coerce_int(entry.get("_id") or 0),
            ),
        ):
            ep_id = _table_int(ep.get("_id"))
            ep_chapter = _table_int(ep.get("_chapterId"))
            ep_number = _table_int(ep.get("_episodeNumber"))
            if (
                ep_id is None or ep_id <= 0
                or ep_chapter is None or ep_chapter <= 0
                or ep_number is None
            ):
                continue
            adv = adv_by_id.get(coerce_int(ep.get("_advId") or 0)) or {}
            ep_title = (
                self.opt_text(str(adv.get("_titleTextId") or ""))
                or f"第 {ep_number} 话"
            )
            ep_banner = str(ep.get("_banner") or "")
            ep_banner_url, ep_banner_fb = (
                self.assets.pair(f"Story/Banner/Episode/{ep_banner}.png")
                if ep_banner
                else ("", "")
            )
            ep_kind = (
                "another"
                if ep.get("_isAnotherEpisode")
                else ("extra" if ep.get("_isExtraEpisode") else "main")
            )
            result.append(
                EventStoryEpisode(
                    episode_number=ep_number,
                    title=ep_title,
                    event_point=coerce_int(ep.get("_eventPoint") or 0),
                    kind=ep_kind,
                    adv_id=coerce_int(ep.get("_advId") or 0),
                    banner_url=ep_banner_url,
                    banner_fallback=ep_banner_fb,
                )
            )
        return result

    def _build_story_chapters(
        self,
        chapters: Iterable[dict[str, Any]],
        episodes: Iterable[dict[str, Any]],
        advs: Iterable[dict[str, Any]],
        event_chapter_ids: set[int],
    ) -> list[StoryChapter]:
        episodes_by_chapter: dict[int, list[dict[str, Any]]] = {}
        for row in episodes:
            chapter_id = _table_int(row.get("_chapterId"))
            if chapter_id is None or chapter_id <= 0:
                continue
            episodes_by_chapter.setdefault(chapter_id, []).append(row)
        adv_by_id = {
            coerce_int(row.get("_id") or 0): row
            for row in advs
            if row.get("_id") is not None
        }
        result: list[StoryChapter] = []
        for row in chapters:
            chapter_id = coerce_int(row.get("_id") or 0)
            if not chapter_id or chapter_id in event_chapter_ids:
                continue
            story_episodes = self._build_story_episodes(
                chapter_id, episodes_by_chapter, adv_by_id
            )
            if not story_episodes:
                continue
            name_id = str(row.get("_nameTextId") or "")
            description_id = str(row.get("_descriptionTextId") or "")
            name = self.opt_text(name_id) or f"主线章节 #{chapter_id}"
            description = self.opt_text(description_id)
            band_id = coerce_int(row.get("_bandId") or 0)
            band = self.bands.get(band_id)
            band_name = band.name if band is not None else ""
            is_special = bool(row.get("_isSpecialStory"))
            search_parts = [
                name,
                self.all_text(name_id),
                description,
                self.all_text(description_id),
                str(chapter_id),
                band_name,
                *(ep.title for ep in story_episodes),
            ]
            result.append(
                StoryChapter(
                    id=chapter_id,
                    name=name,
                    description=description,
                    band_id=band_id,
                    band_name=band_name,
                    is_special=is_special,
                    episodes=story_episodes,
                    search_text=" ".join(part for part in search_parts if part).lower(),
                )
            )
        result.sort(key=lambda chapter: (chapter.is_special, chapter.id))
        return result

    # -- events ----------------------------------------------------------------
    def _build_events(
        self,
        data: Iterable[dict[str, Any]],
        effects: Iterable[dict[str, Any]],
        achievements: Iterable[dict[str, Any]],
        loop_rewards: Iterable[dict[str, Any]],
        reward_table: Iterable[dict[str, Any]],
        item_rows: Iterable[dict[str, Any]],
        story_rows: Iterable[dict[str, Any]],
        live_points: Iterable[dict[str, Any]],
        live_rewards: Iterable[dict[str, Any]],
        challenge_points: Iterable[dict[str, Any]],
        challenge_rewards: Iterable[dict[str, Any]],
        resolve_reward: Callable[[dict[str, Any]], tuple[str, str, int]],
        songs: list[Song],
        cards: list[Card],
        supports: list[SupportCard],
        *,
        tags: Mapping[int, tuple[str, str]] | None = None,
        pickup_cards: Iterable[dict[str, Any]] = (),
        episodes: Iterable[dict[str, Any]] = (),
        advs: Iterable[dict[str, Any]] = (),
        event_missions: Iterable[dict[str, Any]] = (),
        exchanges: Iterable[dict[str, Any]] = (),
        box_gachas: Iterable[dict[str, Any]] = (),
        box_gacha_rewards: Iterable[dict[str, Any]] = (),
        ranking_rewards: Iterable[dict[str, Any]] = (),
        challenge_music: Iterable[dict[str, Any]] = (),
        challenge_boosts: Iterable[dict[str, Any]] = (),
        challenge_ranking_rewards: Iterable[dict[str, Any]] = (),
        gachas: list[Gacha] = (),  # type: ignore[assignment]
        raw_gachas: Iterable[dict[str, Any]] = (),
        gacha_lots: Iterable[dict[str, Any]] = (),
        gacha_prizes: Iterable[dict[str, Any]] = (),
    ) -> list[Event]:
        tags = tags or {}
        item_by_id = {
            coerce_int(row.get("_id") or 0): row
            for row in item_rows
            if row.get("_id") is not None
        }
        reward_by_id = {
            coerce_int(row.get("_id") or 0): row
            for row in reward_table
            if row.get("_id") is not None
        }
        story_by_id = {
            coerce_int(row.get("_id") or 0): row
            for row in story_rows
            if row.get("_id") is not None
        }
        song_by_id = {song.id: song for song in songs}
        card_by_id = {card.id: card for card in cards}
        support_by_id = {card.id: card for card in supports}
        adv_by_id = {
            coerce_int(row.get("_id") or 0): row
            for row in advs
            if row.get("_id") is not None
        }
        exchange_by_id = {
            coerce_int(row.get("_id") or 0): row
            for row in exchanges
            if row.get("_id") is not None
        }
        episode_by_id = {
            coerce_int(row.get("_id") or 0): row
            for row in episodes
            if row.get("_id") is not None
        }

        effects_by_event: dict[int, list[dict[str, Any]]] = {}
        for row in effects:
            effects_by_event.setdefault(coerce_int(row.get("_eventId") or 0), []).append(row)
        pickups_by_event: dict[int, list[dict[str, Any]]] = {}
        for row in pickup_cards:
            pickups_by_event.setdefault(coerce_int(row.get("_eventId") or 0), []).append(row)
        achievements_by_event: dict[int, list[dict[str, Any]]] = {}
        for row in achievements:
            achievements_by_event.setdefault(coerce_int(row.get("_eventId") or 0), []).append(row)
        loops_by_event: dict[int, list[dict[str, Any]]] = {}
        for row in loop_rewards:
            loops_by_event.setdefault(coerce_int(row.get("_eventId") or 0), []).append(row)
        episodes_by_chapter: dict[int, list[dict[str, Any]]] = {}
        for row in episodes:
            chapter_id = _table_int(row.get("_chapterId"))
            if chapter_id is None or chapter_id <= 0:
                continue
            episodes_by_chapter.setdefault(chapter_id, []).append(row)
        missions_by_event: dict[int, list[dict[str, Any]]] = {}
        for row in event_missions:
            missions_by_event.setdefault(
                coerce_int(row.get("_eventMissionGroupId") or 0), []
            ).append(row)
        box_gachas_by_event: dict[int, list[dict[str, Any]]] = {}
        for row in box_gachas:
            box_gachas_by_event.setdefault(coerce_int(row.get("_eventId") or 0), []).append(row)
        box_rewards_by_gacha: dict[int, list[dict[str, Any]]] = {}
        for row in box_gacha_rewards:
            box_rewards_by_gacha.setdefault(
                coerce_int(row.get("_eventBoxGachaId") or 0), []
            ).append(row)
        ranking_by_event: dict[int, list[dict[str, Any]]] = {}
        for row in ranking_rewards:
            ranking_by_event.setdefault(coerce_int(row.get("_eventId") or 0), []).append(row)
        challenge_by_event: dict[int, list[dict[str, Any]]] = {}
        for row in challenge_music:
            challenge_by_event.setdefault(coerce_int(row.get("_eventId") or 0), []).append(row)
        challenge_ranking_by_group: dict[int, list[dict[str, Any]]] = {}
        for row in challenge_ranking_rewards:
            challenge_ranking_by_group.setdefault(
                coerce_int(row.get("_group") or 0), []
            ).append(row)

        boost_list = [
            EventChallengeBoost(
                challenge_point=coerce_int(row.get("_consumedChallengePointCount") or 0),
                event_point_rate=coerce_int(row.get("_eventPointRate") or 0),
                reward_rate=coerce_int(row.get("_liveMusicRewardRate") or 0),
            )
            for row in sorted(
                challenge_boosts,
                key=lambda entry: (
                    coerce_int(entry.get("_consumedChallengePointCount") or 0),
                    coerce_int(entry.get("_id") or 0),
                ),
            )
            if coerce_int(row.get("_consumedChallengePointCount") or 0) > 0
        ]

        # Build gacha -> pickup card key index for related_gachas cross-referencing.
        gacha_by_id = {gacha.id: gacha for gacha in gachas}
        lot_to_prize_groups: dict[int, list[int]] = {}
        for lot in gacha_lots:
            lot_to_prize_groups.setdefault(
                coerce_int(lot.get("_lotGroupId") or 0), []
            ).append(coerce_int(lot.get("_prizeGroupId") or 0))
        pickup_keys_by_prize_group: dict[int, set[tuple[int, int]]] = {}
        for prize in gacha_prizes:
            if coerce_int(prize.get("_pickUpType") or 0) == 2:
                pickup_keys_by_prize_group.setdefault(
                    coerce_int(prize.get("_groupId") or 0), set()
                ).add((coerce_int(prize.get("_resourceType") or 0), coerce_int(prize.get("_resourceId") or 0)))
        gacha_pickup_keys: list[tuple[Gacha, set[tuple[int, int]]]] = []
        for raw_gacha in raw_gachas:
            gid = coerce_int(raw_gacha.get("_id") or 0)
            gacha_obj = gacha_by_id.get(gid)
            if gacha_obj is None:
                continue
            keys: set[tuple[int, int]] = set()
            for pgroup in lot_to_prize_groups.get(coerce_int(raw_gacha.get("_lotGroupId") or 0), []):
                keys |= pickup_keys_by_prize_group.get(pgroup, set())
            if not keys:
                for pcard in gacha_obj.pickup_cards:
                    rtype = 2 if isinstance(pcard, Card) else 3
                    keys.add((rtype, pcard.id))
            if keys:
                gacha_pickup_keys.append((gacha_obj, keys))

        def reward_text(reward: dict[str, Any]) -> str:
            name, _, count = resolve_reward(reward)
            return f"{name} ×{count}" if count > 1 else name

        def resolve_reward_ids(ids: Iterable[Any]) -> tuple[list[str], list[str]]:
            labels: list[str] = []
            icons: list[str] = []
            for rid in _table_list(ids):
                reward = reward_by_id.get(coerce_int(rid))
                if not reward:
                    continue
                rname, ricon, rcount = resolve_reward(reward)
                labels.append(f"{rname} ×{rcount}" if rcount > 1 else rname)
                if ricon:
                    icons.append(ricon)
            return labels, icons

        def build_ranking_tiers(rows_in: Iterable[dict[str, Any]]) -> list[EventRankingTier]:
            ordered = sorted(
                rows_in,
                key=lambda r: (
                    coerce_int(r.get("_rankStart") or 0),
                    coerce_int(r.get("_rankEnd") or 0),
                    coerce_int(r.get("_id") or 0),
                ),
            )
            tiers: list[EventRankingTier] = []
            for row_item in ordered:
                labels, icons = resolve_reward_ids(_table_list(row_item.get("_rewardIds")))
                if not labels:
                    continue
                tiers.append(
                    EventRankingTier(
                        rank_start=coerce_int(row_item.get("_rankStart") or 0),
                        rank_end=coerce_int(row_item.get("_rankEnd") or 0),
                        rewards=labels,
                        reward_icons=icons,
                    )
                )
            return tiers

        def describe_mission(mission: Mapping[str, Any]) -> str:
            tmpl = self.text(str(mission.get("_descriptionTextId") or ""))
            if not tmpl:
                return ""
            ep_id = coerce_int(mission.get("_episodeId") or 0)
            ep_row = episode_by_id.get(ep_id) or {}
            adv_row = adv_by_id.get(coerce_int(ep_row.get("_advId") or 0)) or {}
            ex_row = exchange_by_id.get(coerce_int(mission.get("_exchangeId") or 0)) or {}
            ch_row = story_by_id.get(coerce_int(mission.get("_storyChapterId") or 0)) or {}
            band_obj = self.bands.get(coerce_int(mission.get("_bandId") or 0))
            char_obj = self.characters.get(coerce_int(mission.get("_characterId") or 0))
            song_obj = song_by_id.get(coerce_int(mission.get("_musicId") or 0))
            diff_val = coerce_int(mission.get("_musicDifficulty") or 0)
            diff_label = (
                DIFFICULTIES[diff_val - 1][1]
                if 1 <= diff_val <= len(DIFFICULTIES)
                else ""
            )
            attr_id = coerce_int(mission.get("_cardType") or 0)
            values_map = {
                "AchievementCount": f"{coerce_int(mission.get('_achievementCount') or 0):,}",
                "Value": str(coerce_int(mission.get("_value") or 0)),
                "ExchangeId": self.opt_text(str(ex_row.get("_nameTextId") or "")),
                "StoryChapterId": self.opt_text(str(ch_row.get("_nameTextId") or "")),
                "EpisodeId": self.opt_text(str(adv_row.get("_titleTextId") or "")),
                "EpisodeId.Value": (
                    str(coerce_int(ep_row.get("_episodeNumber") or 0)) if ep_row else ""
                ),
                "BandId": band_obj.name if band_obj else "",
                "CharacterId": char_obj.name if char_obj else "",
                "MusicId": song_obj.title if song_obj else "",
                "MusicDifficulty": diff_label,
                "ScoreRank": SCORE_GRADES.get(coerce_int(mission.get("_scoreRank") or 0), ""),
                "CardType": ATTRIBUTES.get(attr_id, ("",))[0],
            }
            # Restore original template without clean_text stripping `{...}` if possible:
            raw_tmpl = self.template_text(str(mission.get("_descriptionTextId") or "")) or tmpl
            filled = re.sub(
                r"\{([^}]+)\}",
                lambda m: values_map.get(m.group(1), ""),
                raw_tmpl,
            )
            return re.sub(r"[ \t]{2,}", " ", clean_text(filled)).strip()

        def grade_rows(
            point_rows: Iterable[dict[str, Any]],
            reward_rows: Iterable[dict[str, Any]],
            group: int,
            reward_group: int,
        ) -> list[EventGradeReward]:
            points = {
                coerce_int(row.get("_scoreRank") or 0): coerce_int(row.get("_value") or 0)
                for row in point_rows
                if coerce_int(row.get("_group") or 0) == group
            }
            rewards: dict[int, tuple[str, int]] = {}
            for row in reward_rows:
                if coerce_int(row.get("_eventGroup") or 0) != reward_group:
                    continue
                rank = coerce_int(row.get("_scoreRank") or 0)
                name, _, count = resolve_reward(row)
                rewards[rank] = (name, count)
            return [
                EventGradeReward(
                    label=SCORE_GRADES.get(rank, str(rank)),
                    points=points[rank],
                    item_name=rewards.get(rank, ("", 0))[0],
                    item_count=rewards.get(rank, ("", 0))[1],
                )
                for rank in sorted(points)
            ]

        result: list[Event] = []
        for row in data:
            event_id = coerce_int(row.get("_id") or 0)
            if not event_id:
                continue

            name_id = str(row.get("_nameTextId") or "")
            name = self.text(name_id) or f"活动 #{event_id}"
            event_type = coerce_int(row.get("_eventType") or 0)
            type_label = EVENT_TYPES.get(event_type, "活动")

            start_at = str(row.get("_startAt") or "")
            end_at = str(row.get("_endAt") or "")
            display_end_at = str(row.get("_displayEndAt") or "")
            start_dt = parse_date(start_at)
            end_dt = parse_date(end_at)
            display_end_dt = parse_date(display_end_at)

            logo, logo_fb = self.assets.event_logo(str(row.get("_logoAsset") or ""))
            background, background_fb = self.assets.event_background(
                str(row.get("_backgroundAsset") or "")
            )
            banner, banner_fb = self.assets.event_banner(
                str(row.get("_bannerAsset") or "")
            )
            if not banner:
                banner, banner_fb = background, background_fb

            event_item = item_by_id.get(coerce_int(row.get("_eventItemId") or 0)) or {}
            item_name = self.text(str(event_item.get("_nameTextId") or ""))
            item_icon = self.assets.item(str(event_item.get("_imagePath") or ""))[0]

            song = song_by_id.get(coerce_int(row.get("_musicId") or 0))

            chapter_id = coerce_int(row.get("_storyChapterId") or 0)
            story = story_by_id.get(chapter_id) or {}
            story_name_id = str(story.get("_nameTextId") or "")
            story_name = self.text(story_name_id)
            story_text = self.text(str(story.get("_descriptionTextId") or ""))
            # Some chapters repeat the title as the first description line.
            if story_name and story_text.startswith(story_name):
                story_text = story_text[len(story_name) :].lstrip(" \n")

            story_episodes = self._build_story_episodes(
                chapter_id, episodes_by_chapter, adv_by_id
            )

            # Event's own cards (MasterEventPickUpCard).
            event_cards: list[Card] = []
            event_supports: list[SupportCard] = []
            target_card_keys: set[tuple[int, int]] = set()
            for p_row in pickups_by_event.get(event_id, []):
                rtype = coerce_int(p_row.get("_resourceType") or 0)
                rid = coerce_int(p_row.get("_resourceId") or 0)
                if rtype == 2 and rid in card_by_id:
                    event_cards.append(card_by_id[rid])
                    target_card_keys.add((2, rid))
                elif rtype == 3 and rid in support_by_id:
                    event_supports.append(support_by_id[rid])
                    target_card_keys.add((3, rid))

            # Group bonuses by target so 能力值 and 活动道具 rates sit side by side.
            member_bonus_map: dict[int, EventBonus] = {}
            support_bonus_map: dict[int, EventBonus] = {}
            rule_bonus_map: dict[tuple[str, int], EventBonus] = {}
            for effect in sorted(
                effects_by_event.get(event_id, []),
                key=lambda entry: coerce_int(entry.get("_id") or 0),
            ):
                values = [
                    round(coerce_int(effect.get(f"_rank{rank}EffectValue") or 0) / 100, 1)
                    for rank in range(1, 6)
                ]
                if not any(values):
                    continue
                is_item_bonus = coerce_int(effect.get("_eventBonusType") or 0) == 2
                member_id = coerce_int(effect.get("_memberCardId") or 0)
                support_id = coerce_int(effect.get("_supportCardId") or 0)
                character_id = coerce_int(effect.get("_characterId") or 0)
                band_id = coerce_int(effect.get("_bandId") or 0)
                card_type = coerce_int(effect.get("_cardType") or 0)
                tag_id = coerce_int(effect.get("_tagId") or 0)

                def _apply_bonus(bonus_obj: EventBonus) -> None:
                    if is_item_bonus:
                        bonus_obj.item_values = values
                    else:
                        bonus_obj.parameter_values = values
                    bonus_obj.values = bonus_obj.parameter_values or bonus_obj.item_values

                if member_id:
                    target_card_keys.add((2, member_id))
                    existing = member_bonus_map.get(member_id)
                    if existing is None:
                        card = card_by_id.get(member_id)
                        if card:
                            sub = " · ".join(
                                part
                                for part in (card.character_name, card.band_name)
                                if part
                            )
                            existing = EventBonus(
                                kind="member",
                                name=card.title,
                                sub=sub,
                                values=values,
                                color=card.band_color,
                                icon=card.type_icon,
                                image_url=card.thumb_url,
                                image_fallback=card.thumb_fallback,
                                detail_id=card.id,
                            )
                        else:
                            existing = EventBonus(
                                kind="member",
                                name=f"成员卡 #{member_id}",
                                sub="成员",
                                values=values,
                                detail_id=member_id,
                            )
                        member_bonus_map[member_id] = existing
                    _apply_bonus(existing)
                elif support_id:
                    target_card_keys.add((3, support_id))
                    existing = support_bonus_map.get(support_id)
                    if existing is None:
                        card = support_by_id.get(support_id)
                        if card:
                            people = "、".join(
                                character.name for character in card.characters[:2]
                            )
                            sub = " · ".join(
                                part for part in (people, card.band_name) if part
                            )
                            existing = EventBonus(
                                kind="support",
                                name=card.title,
                                sub=sub,
                                values=values,
                                color=card.band_color,
                                icon=card.type_icon,
                                image_url=card.thumb_url,
                                image_fallback=card.thumb_fallback,
                                detail_id=card.id,
                            )
                        else:
                            existing = EventBonus(
                                kind="support",
                                name=f"支援卡 #{support_id}",
                                sub="支援",
                                values=values,
                                detail_id=support_id,
                            )
                        support_bonus_map[support_id] = existing
                    _apply_bonus(existing)
                elif character_id:
                    key = ("character", character_id)
                    existing = rule_bonus_map.get(key)
                    if existing is None:
                        char_obj = self.characters.get(character_id)
                        existing = EventBonus(
                            kind="character",
                            name=char_obj.name if char_obj else f"角色 #{character_id}",
                            sub="角色加成",
                            values=values,
                            color=char_obj.color if char_obj else "#0072C2",
                            image_url=char_obj.face_url if char_obj else "",
                            image_fallback=char_obj.face_fallback if char_obj else "",
                            detail_id=character_id,
                        )
                        rule_bonus_map[key] = existing
                    _apply_bonus(existing)
                elif band_id:
                    key = ("band", band_id)
                    existing = rule_bonus_map.get(key)
                    if existing is None:
                        band = self.bands.get(band_id)
                        existing = EventBonus(
                            kind="band",
                            name=band.name if band else f"乐队 #{band_id}",
                            sub="乐队加成",
                            values=values,
                            color=band.color if band else "#0072C2",
                            detail_id=band_id,
                        )
                        rule_bonus_map[key] = existing
                    _apply_bonus(existing)
                elif card_type:
                    key = ("attribute", card_type)
                    existing = rule_bonus_map.get(key)
                    if existing is None:
                        attribute = ATTRIBUTES.get(card_type)
                        existing = EventBonus(
                            kind="attribute",
                            name=attribute[0] if attribute else f"属性 {card_type}",
                            sub="属性加成",
                            values=values,
                            color=attribute[2] if attribute else "#0072C2",
                            icon=attribute_icon(card_type),
                            detail_id=card_type,
                        )
                        rule_bonus_map[key] = existing
                    _apply_bonus(existing)
                elif tag_id:
                    key = ("tag", tag_id)
                    existing = rule_bonus_map.get(key)
                    if existing is None:
                        tag_name = tags.get(tag_id, ("", ""))[0] or f"标签 #{tag_id}"
                        existing = EventBonus(
                            kind="tag",
                            name=tag_name,
                            sub="标签加成",
                            values=values,
                            detail_id=tag_id,
                        )
                        rule_bonus_map[key] = existing
                    _apply_bonus(existing)

            member_bonuses = list(member_bonus_map.values())
            support_bonuses = list(support_bonus_map.values())
            rule_bonuses = list(rule_bonus_map.values())

            # Collect bonus / event characters for avatar stacks on event_list.
            event_characters: list[Character] = []
            seen_chars: set[int] = set()

            def _add_char(cid: int) -> None:
                if cid and cid not in seen_chars and cid in self.characters:
                    seen_chars.add(cid)
                    event_characters.append(self.characters[cid])

            for bonus in rule_bonuses:
                if bonus.kind == "character":
                    _add_char(bonus.detail_id)
            for card in event_cards:
                _add_char(card.character_id)
            for bonus in member_bonuses:
                c = card_by_id.get(bonus.detail_id)
                if c:
                    _add_char(c.character_id)
            for sc in event_supports:
                for ch in sc.characters:
                    _add_char(ch.id)
            for bonus in support_bonuses:
                sc = support_by_id.get(bonus.detail_id)
                if sc:
                    for ch in sc.characters:
                        _add_char(ch.id)

            point_rewards: list[EventReward] = []
            for achievement in sorted(
                achievements_by_event.get(event_id, []),
                key=lambda entry: coerce_int(entry.get("_eventPoint") or 0),
            ):
                labels, icons = resolve_reward_ids(_table_list(achievement.get("_rewardIds")))
                if labels:
                    point_rewards.append(
                        EventReward(
                            point=coerce_int(achievement.get("_eventPoint") or 0),
                            labels=labels,
                            icons=icons,
                        )
                    )

            loop_label = ""
            for loop in loops_by_event.get(event_id, []):
                parts = [
                    reward_text(reward_by_id[coerce_int(reward_id)])
                    for reward_id in _table_list(loop.get("_rewardIds"))
                    if coerce_int(reward_id) in reward_by_id
                ]
                if not parts:
                    continue
                start = coerce_int(loop.get("_loopStartEventPoint") or 0)
                step = coerce_int(loop.get("_loopEventPoint") or 0)
                loop_label = f"{start:,} pt 后每 {step:,} pt：{'、'.join(parts)}"
                break

            # Missions (MasterEventMission).
            missions_list: list[EventMission] = []
            for m_row in sorted(
                missions_by_event.get(event_id, []),
                key=lambda entry: (
                    coerce_int(entry.get("_priority") or 0),
                    coerce_int(entry.get("_id") or 0),
                ),
            ):
                desc = describe_mission(m_row)
                if not desc:
                    continue
                m_labels, m_icons = resolve_reward_ids(
                    _table_list(m_row.get("_missionRewardIds"))
                )
                missions_list.append(
                    EventMission(
                        id=coerce_int(m_row.get("_id") or 0),
                        description=desc,
                        rewards=m_labels,
                        reward_icons=m_icons,
                    )
                )

            # BOX Gacha (MasterEventBoxGacha*).
            box_gacha_obj: EventBoxGacha | None = None
            raw_boxes = sorted(
                box_gachas_by_event.get(event_id, []),
                key=lambda entry: (
                    coerce_int(entry.get("_eventBoxGachaType") or 0),
                    coerce_int(entry.get("_id") or 0),
                ),
            )
            if raw_boxes:
                boxes: list[EventBoxTier] = []
                loop_box: EventBoxTier | None = None
                box_cost = 0
                for b_row in raw_boxes:
                    b_id = coerce_int(b_row.get("_id") or 0)
                    b_cost = coerce_int(b_row.get("_eventItemCost") or 0)
                    if not box_cost and b_cost:
                        box_cost = b_cost
                    b_items: list[EventBoxItem] = []
                    for br in sorted(
                        box_rewards_by_gacha.get(b_id, []),
                        key=lambda entry: coerce_int(entry.get("_eventBoxGachaTier") or 0),
                    ):
                        cnt = coerce_int(br.get("_eventBoxGachaRewardCount") or 0)
                        prob = coerce_float(br.get("_eventBoxGachaRewardProbability"), 0.0) / 100.0
                        if cnt <= 0 or prob <= 0:
                            continue
                        for rid in _table_list(br.get("_rewardIds")):
                            reward = reward_by_id.get(coerce_int(rid))
                            if not reward:
                                continue
                            rname, ricon, _ = resolve_reward(reward)
                            b_items.append(
                                EventBoxItem(
                                    name=rname,
                                    icon=ricon,
                                    count=cnt,
                                    probability=prob,
                                )
                            )
                    if not b_items:
                        continue
                    if coerce_int(b_row.get("_eventBoxGachaType") or 0) == 1:
                        if loop_box is None:
                            loop_box = EventBoxTier(
                                tier=len(boxes) + 1, cost=b_cost, items=[]
                            )
                        loop_box.items.extend(b_items)
                    else:
                        boxes.append(
                            EventBoxTier(
                                tier=len(boxes) + 1, cost=b_cost, items=b_items
                            )
                        )
                if boxes or loop_box is not None:
                    box_gacha_obj = EventBoxGacha(
                        item_name=item_name,
                        item_icon=item_icon,
                        cost=box_cost,
                        boxes=boxes,
                        loop_box=loop_box,
                    )

            # Ranking rewards (MasterEventRankingReward).
            ranking_rewards_list = build_ranking_tiers(
                ranking_by_event.get(event_id, [])
            )

            # Challenge Live songs & boosts.
            challenge_songs_list: list[EventChallengeSong] = []
            for cm_row in sorted(
                challenge_by_event.get(event_id, []),
                key=lambda entry: coerce_int(entry.get("_id") or 0),
            ):
                cm_song = song_by_id.get(coerce_int(cm_row.get("_liveMusicId") or 0))
                cm_type = coerce_int(cm_row.get("_musicType") or 0)
                cm_attr = ATTRIBUTES.get(cm_type)
                cm_missions = [
                    GEKISOU_MISSION_LABELS[coerce_int(cm_row.get(f"_gekisouMission{i}") or 0)]
                    for i in (1, 2, 3)
                    if coerce_int(cm_row.get(f"_gekisouMission{i}") or 0) in GEKISOU_MISSION_LABELS
                ]
                cm_ranking = build_ranking_tiers(
                    challenge_ranking_by_group.get(
                        coerce_int(cm_row.get("_rankingRewardGroup") or 0), []
                    )
                )
                challenge_songs_list.append(
                    EventChallengeSong(
                        id=coerce_int(cm_row.get("_id") or 0),
                        song=cm_song,
                        music_type=cm_type,
                        type_label=cm_attr[0] if cm_attr else "",
                        type_icon=attribute_icon(cm_type),
                        missions=cm_missions,
                        ranking_rewards=cm_ranking,
                    )
                )
            event_boosts = boost_list if challenge_songs_list else []

            # Related gachas featuring event's pickup/bonus cards.
            related_gachas_list: list[EventRelatedGacha] = []
            if target_card_keys:
                matched_gachas = [
                    g_obj
                    for g_obj, g_keys in gacha_pickup_keys
                    if target_card_keys & g_keys
                ]
                matched_gachas.sort(key=lambda g: g.id, reverse=True)
                for g_obj in matched_gachas:
                    related_gachas_list.append(
                        EventRelatedGacha(
                            id=g_obj.id,
                            name=g_obj.name,
                            banner_url=g_obj.banner_url,
                            banner_fallback=g_obj.banner_fallback,
                            start_at=g_obj.start_at,
                            end_at=g_obj.end_at,
                            status=g_obj.status,
                            status_label=g_obj.status_label,
                        )
                    )

            ranking_score = not bool(row.get("_isRankingDisabled"))
            ranking_music = not bool(row.get("_isMusicRankingDisabled"))
            ranking_total_music = not bool(row.get("_isTotalMusicRankingDisabled"))
            ranking_flags = [
                {"key": "score", "label": "分数排名", "enabled": ranking_score},
                {"key": "music", "label": "乐曲排名", "enabled": ranking_music},
                {"key": "total_music", "label": "乐曲总排名", "enabled": ranking_total_music},
            ]
            ranking_labels = [
                flag["label"] for flag in ranking_flags if flag["enabled"]
            ]

            search_parts = [
                name,
                self.all_text(name_id),
                str(event_id),
                type_label,
                item_name,
                self.all_text(str(event_item.get("_nameTextId") or "")),
                story_name,
                self.all_text(story_name_id),
                story_text,
                start_at,
                end_at,
                *(bonus.name for bonus in member_bonuses),
                *(bonus.sub for bonus in member_bonuses),
                *(bonus.name for bonus in support_bonuses),
                *(bonus.sub for bonus in support_bonuses),
                *(bonus.name for bonus in rule_bonuses),
            ]
            if song:
                search_parts.extend((song.title, song.search_text))

            result.append(
                Event(
                    id=event_id,
                    name=name,
                    event_type=event_type,
                    type_label=type_label,
                    start_at=format_date(start_at),
                    end_at=format_date(end_at),
                    display_end_at=format_date(display_end_at),
                    start_dt=start_dt,
                    end_dt=end_dt,
                    display_end_dt=display_end_dt,
                    logo_url=logo,
                    logo_fallback=logo_fb,
                    background_url=background,
                    background_fallback=background_fb,
                    banner_url=banner,
                    banner_fallback=banner_fb,
                    item_name=item_name,
                    item_icon=item_icon,
                    song=song,
                    story_name=story_name,
                    story_text=story_text,
                    member_bonuses=member_bonuses,
                    support_bonuses=support_bonuses,
                    rule_bonuses=rule_bonuses,
                    point_rewards=point_rewards,
                    loop_label=loop_label,
                    live_rewards=grade_rows(
                        live_points,
                        live_rewards,
                        coerce_int(row.get("_liveEventPointGroup") or 0),
                        coerce_int(row.get("_liveEventRewardGroup") or 0),
                    ),
                    challenge_rewards=grade_rows(
                        challenge_points,
                        challenge_rewards,
                        coerce_int(row.get("_challengeLiveEventPointGroup") or 0),
                        coerce_int(row.get("_challengeLiveEventRewardGroup") or 0),
                    ),
                    search_text=" ".join(search_parts).lower(),
                    ranking_score=ranking_score,
                    ranking_music=ranking_music,
                    ranking_total_music=ranking_total_music,
                    ranking_flags=ranking_flags,
                    ranking_labels=ranking_labels,
                    characters=event_characters,
                    event_cards=event_cards,
                    event_supports=event_supports,
                    story_episodes=story_episodes,
                    missions=missions_list,
                    box_gacha=box_gacha_obj,
                    ranking_rewards=ranking_rewards_list,
                    challenge_songs=challenge_songs_list,
                    challenge_boosts=event_boosts,
                    related_gachas=related_gachas_list,
                    timezone=self.region.timezone,
                )
            )

        result.sort(
            key=lambda event: (event.start_dt or datetime.min, event.id),
            reverse=True,
        )
        return result

    def _build_card_growth(
        self,
        row: Mapping[str, Any],
        performance: int,
        technic: int,
        visual: int,
        tables: Mapping[str, list[dict[str, Any]]],
    ) -> CardGrowth | None:
        """Max level / training / awakening and the resulting parameters."""
        level_group = coerce_int(row.get("_memberCardLevelGroup") or 0)
        curve: dict[int, tuple[int, int, int]] = {
            coerce_int(entry.get("_level") or 0): (
                coerce_int(entry.get("_performanceRate") or 0),
                coerce_int(entry.get("_technicRate") or 0),
                coerce_int(entry.get("_visualRate") or 0),
            )
            for entry in tables.get("levels", [])
            if coerce_int(entry.get("_group") or 0) == level_group
        }
        if not curve:
            return None
        curve_max = max(curve)

        awake_group = coerce_int(row.get("_memberCardAwakeGroup") or 0)
        awake_rows = sorted(
            (
                entry
                for entry in tables.get("awakes", [])
                if coerce_int(entry.get("_group") or 0) == awake_group
            ),
            key=lambda entry: coerce_int(entry.get("_awakeCount") or 0),
        )
        if awake_rows:
            last_awake = awake_rows[-1]
            max_awake = coerce_int(last_awake.get("_awakeCount") or 0)
            awake_rates = (
                coerce_int(last_awake.get("_performanceRate") or 0),
                coerce_int(last_awake.get("_technicRate") or 0),
                coerce_int(last_awake.get("_visualRate") or 0),
            )
            limit = next(
                (
                    coerce_int(entry.get("_limitLevel") or 0)
                    for entry in tables.get("level_limits", [])
                    if coerce_int(entry.get("_rarity") or 0) == coerce_int(row.get("_rarity") or 0)
                    and coerce_int(entry.get("_awakeCount") or 0) == max_awake
                ),
                curve_max,
            )
            max_level = min(limit or curve_max, curve_max)
        else:
            max_awake = 0
            max_level = curve_max
            awake_rates = (0, 0, 0)

        rank_group = coerce_int(row.get("_memberCardRankGroup") or 0)
        rank_rows = sorted(
            (
                entry
                for entry in tables.get("ranks", [])
                if coerce_int(entry.get("_group") or 0) == rank_group
            ),
            key=lambda entry: coerce_int(entry.get("_rank") or 0),
        )
        if rank_rows:
            last_rank = rank_rows[-1]
            max_rank = coerce_int(last_rank.get("_rank") or 0)
            leader_skill_level = coerce_int(last_rank.get("_leaderSkillLevel") or 1)
            rank_rates = (
                coerce_int(last_rank.get("_performanceRate") or 0),
                coerce_int(last_rank.get("_technicRate") or 0),
                coerce_int(last_rank.get("_visualRate") or 0),
            )
        else:
            max_rank = 0
            leader_skill_level = 1
            rank_rates = (0, 0, 0)

        level_rates = curve.get(max_level) or curve[curve_max]
        base = (performance, technic, visual)
        final = tuple(
            _scale_by_rate(base[index], level_rates[index])
            + _scale_by_rate_factor(base[index], awake_rates[index])
            + _scale_by_rate(base[index], rank_rates[index])
            for index in range(3)
        )
        return CardGrowth(
            max_level=max_level,
            max_awake=max_awake,
            max_rank=max_rank,
            leader_skill_level=leader_skill_level,
            performance=final[0],
            technic=final[1],
            visual=final[2],
            total_power=sum(final),
        )

    def _item_cost(
        self,
        item_by_id: Mapping[int, Mapping[str, Any]],
        item_id: int,
        count: int,
    ) -> MaterialCost:
        item = item_by_id.get(item_id) or {}
        name = self.opt_text(str(item.get("_nameTextId") or "")) or f"道具 #{item_id}"
        icon_url, icon_fb = self.assets.item(str(item.get("_imagePath") or ""))
        return MaterialCost(
            item_id=item_id,
            name=name,
            icon_url=icon_url,
            icon_fallback=icon_fb,
            count=count,
        )

    @staticmethod
    def _aggregate_material_totals(steps: list[MaterialStep]) -> list[MaterialCost]:
        totals: dict[int, MaterialCost] = {}
        for step in steps:
            for cost in step.costs:
                existing = totals.get(cost.item_id)
                if existing is None:
                    totals[cost.item_id] = MaterialCost(
                        item_id=cost.item_id,
                        name=cost.name,
                        icon_url=cost.icon_url,
                        icon_fallback=cost.icon_fallback,
                        count=cost.count,
                    )
                else:
                    existing.count += cost.count
        return list(totals.values())

    def _build_card_materials(
        self,
        row: Mapping[str, Any],
        band: Band | None,
        rarity: int,
        tables: Mapping[str, list[dict[str, Any]]],
        item_by_id: Mapping[int, Mapping[str, Any]],
    ) -> list[MaterialGroup]:
        def build_steps(
            rows_in: Iterable[Mapping[str, Any]],
            step_key: str,
            item_getter: Callable[[Mapping[str, Any]], int],
            count_key: str,
        ) -> list[MaterialStep]:
            by_step: dict[int, list[MaterialCost]] = {}
            for entry in rows_in:
                step_val = coerce_int(entry.get(step_key) or 0)
                item_id = item_getter(entry)
                count = coerce_int(entry.get(count_key) or 0)
                if step_val <= 0 or item_id <= 0 or count <= 0:
                    continue
                by_step.setdefault(step_val, []).append(
                    self._item_cost(item_by_id, item_id, count)
                )
            return [
                MaterialStep(from_step=to_step - 1, to_step=to_step, costs=costs)
                for to_step, costs in sorted(by_step.items())
            ]

        groups: list[MaterialGroup] = []
        awake_res_group = coerce_int(row.get("_memberCardAwakeResourceGroup") or 0)
        if awake_res_group:
            steps = build_steps(
                (
                    entry
                    for entry in tables.get("awake_resources", [])
                    if coerce_int(entry.get("_group") or 0) == awake_res_group
                ),
                "_awakeCount",
                lambda entry: coerce_int(entry.get("_itemId") or 0),
                "_count",
            )
            if steps:
                groups.append(
                    MaterialGroup(
                        kind="training",
                        label="特训",
                        steps=steps,
                        totals=self._aggregate_material_totals(steps),
                    )
                )

        rank_group = coerce_int(row.get("_memberCardRankGroup") or 0)
        rank_up_item = coerce_int(row.get("_rankUpItemID") or 0)
        if rank_group and rank_up_item > 0:
            steps = build_steps(
                (
                    entry
                    for entry in tables.get("ranks", [])
                    if coerce_int(entry.get("_group") or 0) == rank_group
                ),
                "_rank",
                lambda _entry: rank_up_item,
                "_requiredRankUpItemCount",
            )
            if steps:
                totals = self._aggregate_material_totals(steps)
                total_count = sum(cost.count for cost in totals)
                band_item_id = (
                    band.rank_up_items.get(rarity, 0) if band else 0
                )
                alt = (
                    self._item_cost(item_by_id, band_item_id, total_count)
                    if band_item_id > 0 and band_item_id != rank_up_item and total_count > 0
                    else None
                )
                groups.append(
                    MaterialGroup(
                        kind="awaken",
                        label="觉醒",
                        steps=steps,
                        totals=totals,
                        alternative=alt,
                    )
                )

        for kind, label, group_key in (
            ("live_skill", "Live 技能", "_liveSkillLevelResourceGroup"),
            ("gekisou_skill", "激奏技能", "_gekisouSkillLevelResourceGroup"),
        ):
            skill_group = coerce_int(row.get(group_key) or 0)
            if skill_group:
                steps = build_steps(
                    (
                        entry
                        for entry in tables.get("skill_resources", [])
                        if coerce_int(entry.get("_group") or 0) == skill_group
                    ),
                    "_level",
                    lambda entry: coerce_int(entry.get("_itemID") or entry.get("_itemId") or 0),
                    "_count",
                )
                if steps:
                    groups.append(
                        MaterialGroup(
                            kind=kind,
                            label=label,
                            steps=steps,
                            totals=self._aggregate_material_totals(steps),
                        )
                    )
        return groups

    @staticmethod
    def _build_support_materials(
        row: Mapping[str, Any],
        support_id: int,
        card_name: str,
        thumb_url: str,
        thumb_fallback: str,
        tables: Mapping[str, list[dict[str, Any]]],
    ) -> list[MaterialGroup]:
        rank_group = coerce_int(row.get("_supportCardRankGroup") or 0)
        if not rank_group:
            return []
        steps: list[MaterialStep] = []
        total_copies = 0
        for entry in sorted(
            (
                entry
                for entry in tables.get("support_ranks", [])
                if coerce_int(entry.get("_group") or 0) == rank_group
            ),
            key=lambda item: coerce_int(item.get("_rank") or 0),
        ):
            rank = coerce_int(entry.get("_rank") or 0)
            count = coerce_int(entry.get("_requiredRankUpItemCount") or 0)
            if rank <= 0 or count <= 0:
                continue
            total_copies += count
            steps.append(
                MaterialStep(
                    from_step=rank - 1,
                    to_step=rank,
                    costs=[
                        MaterialCost(
                            item_id=support_id,
                            name=card_name or f"同名支援卡 #{support_id}",
                            icon_url=thumb_url,
                            icon_fallback=thumb_fallback,
                            count=count,
                        )
                    ],
                )
            )
        if not steps:
            return []
        return [
            MaterialGroup(
                kind="limit_break",
                label="上限解锁",
                steps=steps,
                totals=[
                    MaterialCost(
                        item_id=support_id,
                        name=card_name or f"同名支援卡 #{support_id}",
                        icon_url=thumb_url,
                        icon_fallback=thumb_fallback,
                        count=total_copies,
                    )
                ],
            )
        ]

    @staticmethod
    def _build_support_growth(
        row: Mapping[str, Any],
        performance: int,
        technic: int,
        visual: int,
        tables: Mapping[str, list[dict[str, Any]]],
    ) -> SupportGrowth | None:
        level_group = coerce_int(row.get("_supportCardLevelGroup") or 0)
        curve: dict[int, tuple[int, int, int]] = {
            coerce_int(entry.get("_level") or 0): (
                coerce_int(entry.get("_performanceRate") or 0),
                coerce_int(entry.get("_technicRate") or 0),
                coerce_int(entry.get("_visualRate") or 0),
            )
            for entry in tables.get("support_levels", [])
            if coerce_int(entry.get("_group") or 0) == level_group and entry.get("_level")
        }
        rank_group = coerce_int(row.get("_supportCardRankGroup") or 0)
        rank_rows = sorted(
            (
                entry
                for entry in tables.get("support_ranks", [])
                if coerce_int(entry.get("_group") or 0) == rank_group
            ),
            key=lambda entry: coerce_int(entry.get("_rank") or 0),
        )
        if not curve and not rank_rows:
            return None
        curve_max = max(curve) if curve else 0
        if not rank_rows:
            level_rates = curve.get(curve_max, (10000, 10000, 10000))
            scaled = (
                _scale_by_rate(performance, level_rates[0]),
                _scale_by_rate(technic, level_rates[1]),
                _scale_by_rate(visual, level_rates[2]),
            )
            return SupportGrowth(
                max_level=curve_max,
                max_rank=0,
                support_skill_level=1,
                gekisou_skill_level=1,
                performance=scaled[0],
                technic=scaled[1],
                visual=scaled[2],
                total_power=sum(scaled),
            )
        last_rank = rank_rows[-1]
        limit_level = coerce_int(last_rank.get("_limitLevel") or curve_max)
        max_level = min(limit_level, curve_max) if curve_max else limit_level
        if curve:
            level_rates = curve.get(max_level) or curve[curve_max]
            scaled = (
                _scale_by_rate(performance, level_rates[0]),
                _scale_by_rate(technic, level_rates[1]),
                _scale_by_rate(visual, level_rates[2]),
            )
        else:
            scaled = (performance, technic, visual)

        link_values = [
            round(coerce_int(entry.get("_cardTypeLinkBonusRate") or 0) / 100, 1)
            for entry in rank_rows
        ]
        max_link = link_values[-1] if link_values else 0.0
        min_link = link_values[0] if link_values else 0.0
        if max_link > 0:
            if min_link > 0 and min_link != max_link:
                link_label = f"+{_percent(min_link)}% → +{_percent(max_link)}%"
            else:
                link_label = f"+{_percent(max_link)}%"
        else:
            link_label = ""
        duplicates = sum(
            max(0, coerce_int(entry.get("_requiredRankUpItemCount") or 0))
            for entry in rank_rows
        )
        return SupportGrowth(
            max_level=max_level,
            max_rank=coerce_int(last_rank.get("_rank") or 0),
            support_skill_level=coerce_int(last_rank.get("_supportSkill01Level") or 1),
            gekisou_skill_level=coerce_int(last_rank.get("_gekisouSupportSkill01Level") or 1),
            support_skill02_level=coerce_int(last_rank.get("_supportSkill02Level") or 1),
            gekisou_skill02_level=coerce_int(last_rank.get("_gekisouSupportSkill02Level") or 1),
            link_bonus_rate=max_link,
            link_bonus_values=link_values,
            link_bonus_label=link_label,
            duplicate_copies=duplicates,
            performance=scaled[0],
            technic=scaled[1],
            visual=scaled[2],
            total_power=sum(scaled),
        )

    # -- 卡池 ------------------------------------------------------------------
    @staticmethod
    def _gacha_is_pickup(prize: Mapping[str, Any]) -> bool:
        return coerce_int(prize.get("_pickUpType") or 0) == 2

    @staticmethod
    def _gacha_prize_weights(
        group: list[dict[str, Any]], lot_weight: float
    ) -> list[tuple[dict[str, Any], float]]:
        """Splits one rarity bucket's weight across its prizes.

        A pickup row's ``_pickUpFixedRate`` is the whole bucket share reserved
        for the pickup cards (50 = half the bucket, 100 = all of it), not a
        per-card percentage: two 50-rate pickups take 25% each. The rest of the
        bucket is split evenly between the non-pickup prizes.
        """
        pickups = [prize for prize in group if DatasetBuilder._gacha_is_pickup(prize)]
        others = [prize for prize in group if not DatasetBuilder._gacha_is_pickup(prize)]
        fixed = max(
            (coerce_int(prize.get("_pickUpFixedRate") or 0) for prize in pickups), default=0
        )
        weights: list[tuple[dict[str, Any], float]] = []
        if pickups and fixed > 0:
            share = lot_weight * min(100, fixed) / 100.0
            each = share / len(pickups)
            weights.extend((prize, each) for prize in pickups)
            remaining = max(0.0, lot_weight - share)
            if others and remaining > 0:
                each_other = remaining / len(others)
                weights.extend((prize, each_other) for prize in others)
        else:
            each = lot_weight / len(group)
            weights.extend((prize, each) for prize in group)
        return weights

    def _gacha_lots(
        self,
        lots: list[dict[str, Any]],
        prizes_by_group: Mapping[int, list[dict[str, Any]]],
        cards_by_id: Mapping[int, Card],
        supports_by_id: Mapping[int, SupportCard],
        items: Mapping[int, dict[str, Any]],
    ) -> tuple[list[GachaPool], list[GachaDraw]]:
        total_weight = sum(max(0, coerce_int(lot.get("_weight") or 0)) for lot in lots)
        if total_weight <= 0:
            return [], []
        pools: list[GachaPool] = []
        draws: list[GachaDraw] = []
        for lot in lots:
            weight = max(0, coerce_int(lot.get("_weight") or 0))
            group = prizes_by_group.get(coerce_int(lot.get("_prizeGroupId") or 0), [])
            if weight <= 0 or not group:
                continue
            lot_kind = GACHA_RESOURCE_KINDS.get(
                coerce_int(lot.get("_resourceTypeConstraint") or 0), "item"
            )
            rarity = coerce_int(lot.get("_rarityConstraint") or 0)
            pickups = [prize for prize in group if self._gacha_is_pickup(prize)]
            fixed_share = max(
                (coerce_int(prize.get("_pickUpFixedRate") or 0) for prize in pickups),
                default=0,
            )
            pickup_share_pct = float(min(100, fixed_share)) if pickups else 0.0
            if pickups and pickup_share_pct <= 0 and len(group) > 0:
                pickup_share_pct = round(len(pickups) / len(group) * 100, 1)
            pools.append(
                GachaPool(
                    kind=lot_kind,
                    rarity=rarity,
                    rate=weight / total_weight * 100,
                    count=len(group),
                    pickup_count=len(pickups),
                    pickup_share_pct=pickup_share_pct,
                )
            )
            for prize, prize_weight in self._gacha_prize_weights(group, weight):
                if prize_weight <= 0:
                    continue
                resource_id = coerce_int(prize.get("_resourceId") or 0)
                prize_kind = GACHA_RESOURCE_KINDS.get(
                    coerce_int(prize.get("_resourceType") or 0), lot_kind
                )
                card = None
                item_name = ""
                item_icon = ""
                item_icon_fallback = ""
                if prize_kind == "member":
                    card = cards_by_id.get(resource_id)
                elif prize_kind == "support":
                    card = supports_by_id.get(resource_id)
                else:
                    item = items.get(resource_id) or {}
                    item_name = self.text(
                        str(item.get("_nameTextId") or "")
                    ) or f"道具 #{resource_id}"
                    item_icon, item_icon_fallback = self.assets.item(
                        str(item.get("_imagePath") or "")
                    )
                draws.append(
                    GachaDraw(
                        kind=prize_kind,
                        resource_id=resource_id,
                        amount=coerce_int(prize.get("_amount") or 1),
                        rarity=rarity,
                        weight=prize_weight,
                        pickup=self._gacha_is_pickup(prize),
                        card=card,
                        item_name=item_name,
                        item_icon=item_icon,
                        item_icon_fallback=item_icon_fallback,
                    )
                )
        return pools, draws

    def _gacha_option(
        self,
        slot: int,
        product: dict[str, Any] | None,
        currency_by_type: Mapping[int, dict[str, Any]],
        ticket_item: Mapping[str, Any] | None,
    ) -> GachaOption | None:
        if not product:
            return None
        draw_count = coerce_int(product.get("_drawCount") or 1)
        item_type = coerce_int(product.get("_itemType") or 0)
        raw_label = self.opt_text(str(product.get("_ratesLabelTextId") or ""))
        clean_label = raw_label.strip("「」『』\"“” ").strip() if raw_label else ""
        label = clean_label or (
            f"招募{draw_count}次" + ("（付费）" if item_type == _ITEM_TYPE_PAID_STAR else "")
        )
        first_raw = coerce_int(product.get("_firstTimePrice") or 0)
        first_time = 0 if first_raw < 0 else (first_raw or None)
        ensured_count = coerce_int(product.get("_ensuredCount") or 0)
        ensured_rarity = coerce_int(product.get("_ensuredRarity") or 0)
        guarantee = ""
        if ensured_count > 0 and ensured_rarity > 0:
            rarity = MEMBER_RARITIES.get(ensured_rarity) or SUPPORT_RARITIES.get(
                ensured_rarity
            )
            if rarity:
                guarantee = f"保底 {ensured_count} 张 {rarity[0]} 以上"
        limit = coerce_int(product.get("_limitConsumeCount") or 0)
        reset_type = coerce_int(product.get("_resetType") or 0)
        limit_reset, reset_prefix = _LIMIT_RESETS.get(reset_type, ("", ""))
        limit_reset_label = ""
        if limit > 0:
            if reset_prefix:
                limit_reset_label = f"{reset_prefix} {limit} 次"
            else:
                limit_reset_label = f"限 {limit} 次"
        currency_item = (
            ticket_item
            if item_type == _ITEM_TYPE_TICKET and ticket_item
            else currency_by_type.get(item_type)
        )
        currency_name = (
            self.opt_text(str(currency_item.get("_nameTextId") or ""))
            if currency_item
            else ""
        ) or GACHA_CURRENCY_LABELS.get(item_type, "招募券")
        currency_icon, currency_icon_fb = (
            self.assets.item(str(currency_item.get("_imagePath") or ""))
            if currency_item
            else ("", "")
        )
        price = coerce_int(product.get("_price") or 0)
        monthly_pass_ids = [
            coerce_int(pid) for pid in (_table_list(product.get("_monthlyPassIds"))) if coerce_int(pid or 0) > 0
        ]
        return GachaOption(
            slot=slot,
            label=label,
            draw_count=draw_count,
            currency=currency_name,
            price=price,
            first_time_price=first_time,
            guarantee=guarantee,
            limit_label=limit_reset_label,
            point=coerce_int(product.get("_gachaPoint") or 0),
            guarantee_rarity=ensured_rarity if guarantee else 0,
            item_type=item_type,
            currency_icon=currency_icon,
            currency_icon_fallback=currency_icon_fb,
            is_new_guarantee=bool(product.get("_isEnsuredNew")),
            limit_count=limit,
            limit_reset=limit_reset,
            limit_reset_label=limit_reset_label,
            is_free=(price == 0 and item_type != _ITEM_TYPE_AD),
            is_ad=(item_type == _ITEM_TYPE_AD),
            is_pass=(item_type == _ITEM_TYPE_PASS or bool(monthly_pass_ids)),
            is_bonus=(item_type == _ITEM_TYPE_BONUS),
            monthly_pass_ids=monthly_pass_ids,
        )

    @staticmethod
    def _gacha_currency(options: list[GachaOption]) -> str:
        currencies = {option.currency for option in options}
        if "星钻" in currencies:
            return "星钻"
        if "星钻（付费）" in currencies:
            return "付费星钻"
        return " / ".join(sorted(currencies)) or "—"

    @staticmethod
    def _gacha_types(
        options: list[GachaOption], has_ticket: bool
    ) -> tuple[list[str], str]:
        types: list[str] = []
        item_types = {option.item_type for option in options}
        has_pass = any(option.is_pass for option in options)
        if _ITEM_TYPE_STAR in item_types or _ITEM_TYPE_PAID_STAR in item_types:
            types.append("星钻")
        if _ITEM_TYPE_TICKET in item_types or (not options and has_ticket):
            types.append("招募券")
        if _ITEM_TYPE_AD in item_types:
            types.append("广告")
        if has_pass:
            types.append("月卡")
        if _ITEM_TYPE_BONUS in item_types:
            types.append("T.G.W 加成")
        if not types:
            types.append("其他")
        # Primary category matches moenotes gachaCategory priority.
        if _ITEM_TYPE_TICKET in item_types or (not options and has_ticket):
            primary = "招募券"
        elif _ITEM_TYPE_AD in item_types:
            primary = "广告"
        elif _ITEM_TYPE_BONUS in item_types:
            primary = "T.G.W 加成"
        elif _ITEM_TYPE_STAR in item_types or _ITEM_TYPE_PAID_STAR in item_types:
            primary = "星钻"
        elif has_pass:
            primary = "月卡"
        else:
            primary = "其他"
        return types, primary

    def _gacha_bonuses(
        self,
        row: Mapping[str, Any],
        bonuses: Mapping[int, dict[str, Any]],
        bonus_lots: Mapping[int, list[dict[str, Any]]],
        resolve_reward: Callable[[dict[str, Any]], tuple[str, str, int]],
        slot_draws: Mapping[int, int],
    ) -> list[GachaBonus]:
        result: list[GachaBonus] = []
        seen: set[tuple[str, str, int]] = set()
        for slot in range(1, 5):
            draw_count = coerce_int(slot_draws.get(slot) or 0)
            for bonus_id in _table_list(row.get(f"_gachaBonusIds{slot}")):
                bonus = bonuses.get(coerce_int(bonus_id))
                if not bonus:
                    continue
                required = coerce_int(bonus.get("_requiredGachaDrawCount") or 1)
                if draw_count:
                    label = f"招募{draw_count}次附赠"
                elif required <= 1:
                    label = "每次招募附赠"
                else:
                    label = f"每 {required} 次招募附赠"
                lots = bonus_lots.get(coerce_int(bonus_id), [])
                total_weight = sum(max(0, coerce_int(l.get("_weight") or 0)) for l in lots)
                for lot in lots:
                    prize_type = coerce_int(lot.get("_bonusPrizeType") or 0)
                    prize_id = coerce_int(lot.get("_bonusPrizeId") or 0)
                    count = coerce_int(lot.get("_bonusPrizeCount") or 0)
                    name, icon, resolved_count = resolve_reward(
                        {
                            "_resourceType": prize_type,
                            "_resourceId": prize_id,
                            "_resourceCount": count,
                        }
                    )
                    kind = GACHA_RESOURCE_KINDS.get(prize_type, "item")
                    weight = max(0, coerce_int(lot.get("_weight") or 0))
                    rate = (weight / total_weight * 100.0) if total_weight > 0 else 0.0
                    key = (label, name, resolved_count)
                    if key in seen:
                        continue
                    seen.add(key)
                    result.append(
                        GachaBonus(
                            label=label,
                            item_name=name,
                            item_icon=icon,
                            count=resolved_count,
                            kind=kind,
                            rate=rate,
                        )
                    )
        return result

    def _build_gachas(
        self,
        data: Iterable[dict[str, Any]],
        prize_rows: Iterable[dict[str, Any]],
        lot_rows: Iterable[dict[str, Any]],
        product_rows: Iterable[dict[str, Any]],
        bonus_rows: Iterable[dict[str, Any]],
        bonus_lot_rows: Iterable[dict[str, Any]],
        item_rows: Iterable[dict[str, Any]],
        cards: list[Card],
        supports: list[SupportCard],
        resolve_reward: Callable[[dict[str, Any]], tuple[str, str, int]],
        view_label_rows: Iterable[dict[str, Any]] = (),
        step_up_rows: Iterable[dict[str, Any]] = (),
        gimmick_rows: Iterable[dict[str, Any]] = (),
    ) -> list[Gacha]:
        prizes_by_group: dict[int, list[dict[str, Any]]] = {}
        for prize in prize_rows:
            prizes_by_group.setdefault(
                coerce_int(prize.get("_groupId") or 0), []
            ).append(prize)
        lots_by_group: dict[int, list[dict[str, Any]]] = {}
        for lot in lot_rows:
            lots_by_group.setdefault(
                coerce_int(lot.get("_lotGroupId") or 0), []
            ).append(lot)
        products = {coerce_int(row.get("_id") or 0): row for row in product_rows}
        bonuses = {coerce_int(row.get("_id") or 0): row for row in bonus_rows}
        bonus_lots: dict[int, list[dict[str, Any]]] = {}
        for lot in bonus_lot_rows:
            bonus_lots.setdefault(
                coerce_int(lot.get("_gachaBonusId") or 0), []
            ).append(lot)
        items = {coerce_int(row.get("_id") or 0): row for row in item_rows}
        currency_by_type: dict[int, dict[str, Any]] = {}
        for item in sorted(item_rows, key=lambda entry: coerce_int(entry.get("_id") or 0)):
            itype = coerce_int(item.get("_type") or 0)
            if itype and itype not in currency_by_type:
                currency_by_type[itype] = item
        view_labels = {
            coerce_int(row.get("_id") or 0): row
            for row in view_label_rows
            if row.get("_id") is not None
        }
        step_ups = {
            coerce_int(row.get("_id") or 0): row
            for row in step_up_rows
            if row.get("_id") is not None
        }
        gimmicks_by_group: dict[int, list[dict[str, Any]]] = {}
        for row in gimmick_rows:
            gimmicks_by_group.setdefault(coerce_int(row.get("_groupId") or 0), []).append(row)

        cards_by_id = {card.id: card for card in cards}
        supports_by_id = {support.id: support for support in supports}

        result: list[Gacha] = []
        for row in data:
            gacha_id = coerce_int(row.get("_id") or 0)
            if not gacha_id:
                continue
            pools, draws = self._gacha_lots(
                lots_by_group.get(coerce_int(row.get("_lotGroupId") or 0), []),
                prizes_by_group,
                cards_by_id,
                supports_by_id,
                items,
            )
            if not draws:
                continue
            banner, banner_fallback = self.assets.gacha_banner(
                str(row.get("_bannerAssetName") or "")
            )
            logo, logo_fallback = self.assets.gacha_logo(
                str(row.get("_logoAssetName") or "")
            )
            name_text_id = str(row.get("_nameTextId") or "")
            description_text_id = str(row.get("_descriptionTextId") or "")
            name = self.text(name_text_id) or f"卡池 #{gacha_id}"
            description = self.text(description_text_id)
            ticket_id = coerce_int(row.get("_gachaTicketItemId") or 0)
            ticket_item = items.get(ticket_id) if ticket_id else None
            products_by_slot: dict[int, dict[str, Any] | None] = {
                slot: products.get(coerce_int(row.get(f"_productId{slot}") or 0))
                for slot in range(1, 5)
            }
            slot_draws = {
                slot: coerce_int((product or {}).get("_drawCount") or 0)
                for slot, product in products_by_slot.items()
            }
            options = [
                self._gacha_option(slot, product, currency_by_type, ticket_item)
                for slot, product in products_by_slot.items()
            ]
            valid_options = [option for option in options if option is not None]
            gacha_types, gacha_type_label = self._gacha_types(
                valid_options, ticket_item is not None
            )
            start_raw = str(row.get("_startAt") or "")
            end_raw = str(row.get("_endAt") or "")
            start_dt = parse_date(start_raw)
            end_dt = parse_date(end_raw)

            # View label (MasterGachaViewLabel).
            vl_row = view_labels.get(coerce_int(row.get("_viewLabelId") or 0)) or {}
            view_label = self.opt_text(
                str(vl_row.get("_labelTextId") or vl_row.get("_nameTextId") or "")
            )

            # Step-up chain (MasterGachaStepUp).
            step_up_obj: GachaStepUp | None = None
            su_id = coerce_int(row.get("_stepUpId") or 0)
            su_row = step_ups.get(su_id)
            if su_row:
                steps_out: list[GachaStepUpStep] = []
                for s in sorted(
                    _table_dict_list(su_row.get("_steps")),
                    key=lambda entry: coerce_int(entry.get("_step") or 0),
                ):
                    step_num = coerce_int(s.get("_step") or 0)
                    if step_num <= 0:
                        continue
                    ec = coerce_int(s.get("_ensuredCount") or 0)
                    er = coerce_int(s.get("_ensuredRarity") or 0)
                    g_label = ""
                    if ec > 0 and er > 0:
                        r_info = MEMBER_RARITIES.get(er) or SUPPORT_RARITIES.get(er)
                        if r_info:
                            g_label = f"保底 {ec} 张 {r_info[0]} 以上"
                    steps_out.append(
                        GachaStepUpStep(
                            step=step_num,
                            cost=max(0, coerce_int(s.get("_cost") or 0)),
                            draw_count=max(0, coerce_int(s.get("_drawCount") or 0)),
                            ensured_count=ec,
                            ensured_rarity=er,
                            guarantee_label=g_label,
                        )
                    )
                if steps_out:
                    step_up_obj = GachaStepUp(
                        id=su_id,
                        name=self.opt_text(str(su_row.get("_nameTextId") or "")),
                        steps=steps_out,
                    )

            # Gimmicks (MasterGachaGimmick).
            raw_gimmicks = gimmicks_by_group.get(coerce_int(row.get("_gimmickGroupId") or 0), [])
            total_norm = sum(max(0, coerce_int(g.get("_normalWeight") or 0)) for g in raw_gimmicks)
            total_ssr = sum(max(0, coerce_int(g.get("_ssrWeight") or 0)) for g in raw_gimmicks)
            gimmick_list = [
                GachaGimmick(
                    id=coerce_int(g.get("_id") or 0),
                    branch_name=str(g.get("_branchName") or ""),
                    branch_entry=coerce_int(g.get("_branchEntry") or 0),
                    normal_weight=max(0, coerce_int(g.get("_normalWeight") or 0)),
                    ssr_weight=max(0, coerce_int(g.get("_ssrWeight") or 0)),
                    normal_rate_label=(
                        f"{max(0, coerce_int(g.get('_normalWeight') or 0)) / total_norm * 100:.1f}%"
                        if total_norm > 0
                        else "—"
                    ),
                    ssr_rate_label=(
                        f"{max(0, coerce_int(g.get('_ssrWeight') or 0)) / total_ssr * 100:.1f}%"
                        if total_ssr > 0
                        else "—"
                    ),
                )
                for g in raw_gimmicks
            ]

            pickup_cards: list[Any] = []
            seen_cards: set[tuple[str, int]] = set()
            for draw in draws:
                if not draw.pickup or draw.card is None:
                    continue
                key = (draw.kind, draw.resource_id)
                if key in seen_cards:
                    continue
                seen_cards.add(key)
                pickup_cards.append(draw.card)
            pickup_characters: list[Character] = []
            seen_characters: set[int] = set()
            for card in pickup_cards:
                if isinstance(card, Card):
                    candidates = [self.characters.get(card.character_id)]
                else:
                    candidates = list(card.characters)
                for character in candidates:
                    if character is None or character.id in seen_characters:
                        continue
                    seen_characters.add(character.id)
                    pickup_characters.append(character)

            search_parts = [
                name,
                self.all_text(name_text_id),
                description,
                self.all_text(description_text_id),
                *gacha_types,
                *(character.name for character in pickup_characters),
                *(character.search_names for character in pickup_characters),
                *(character.band_name for character in pickup_characters),
                *(getattr(card, "title", "") for card in pickup_cards),
                str(gacha_id),
            ]
            result.append(
                Gacha(
                    id=gacha_id,
                    name=name,
                    description=description,
                    banner_url=banner,
                    banner_fallback=banner_fallback,
                    logo_url=logo,
                    logo_fallback=logo_fallback,
                    start_at=(
                        start_dt.strftime("%Y/%m/%d %H:%M")
                        if start_dt
                        else start_raw
                    ),
                    end_at=(
                        end_dt.strftime("%Y/%m/%d %H:%M") if end_dt else end_raw
                    ),
                    start_dt=start_dt,
                    end_dt=end_dt,
                    is_limited=bool(row.get("_isLimited")),
                    priority=coerce_int(row.get("_priority") or 0),
                    member_count=sum(
                        pool.count for pool in pools if pool.kind == "member"
                    ),
                    support_count=sum(
                        pool.count for pool in pools if pool.kind == "support"
                    ),
                    item_count=sum(
                        pool.count for pool in pools if pool.kind == "item"
                    ),
                    pools=pools,
                    draws=draws,
                    pickup_characters=pickup_characters,
                    pickup_cards=pickup_cards,
                    options=valid_options,
                    bonuses=self._gacha_bonuses(
                        row, bonuses, bonus_lots, resolve_reward, slot_draws
                    ),
                    currency_label=self._gacha_currency(valid_options),
                    search_text=" ".join(search_parts).lower(),
                    gacha_types=gacha_types,
                    gacha_type_label=gacha_type_label,
                    view_label=view_label,
                    step_up=step_up_obj,
                    gimmicks=gimmick_list,
                    timezone=self.region.timezone,
                )
            )
        # Current pools first, then permanent ones, then upcoming and ended.
        # Within a group the newest ID (the newest pool) comes first.
        order = {"ongoing": 0, "permanent": 1, "upcoming": 2, "ended": 3}
        result.sort(key=lambda gacha: gacha.id, reverse=True)
        result.sort(key=lambda gacha: order.get(gacha.status, 4))
        return result


def catalog_stats(dataset: Dataset) -> dict[str, Any]:
    """Aggregates for the 查图鉴 landing page."""
    bands = []
    for band in sorted(dataset.bands.values(), key=lambda value: value.id):
        bands.append(
            {
                "id": band.id,
                "name": band.name,
                "color": band.color,
                "songs": sum(1 for song in dataset.songs if song.band_id == band.id),
                "cards": sum(1 for card in dataset.cards if card.band_id == band.id),
                "supports": sum(
                    1 for card in dataset.supports if card.band_id == band.id
                ),
                "stamps": sum(1 for stamp in dataset.stamps if stamp.band_id == band.id),
                "comics": sum(1 for comic in dataset.comics if comic.band_id == band.id),
            }
        )
    max_songs = max((band["songs"] for band in bands), default=1) or 1
    for band in bands:
        band["song_ratio"] = round(band["songs"] / max_songs * 100, 1)

    member_rarities = []
    for rarity, (label, color) in MEMBER_RARITIES.items():
        member_rarities.append(
            {
                "label": label,
                "color": color,
                "count": sum(1 for card in dataset.cards if card.rarity == rarity),
            }
        )
    support_rarities = []
    for rarity, (label, color) in SUPPORT_RARITIES.items():
        support_rarities.append(
            {
                "label": label,
                "color": color,
                "count": sum(1 for card in dataset.supports if card.rarity == rarity),
            }
        )

    attribute_breakdown = []
    for attr_id, (label, _, color) in ATTRIBUTES.items():
        attribute_breakdown.append(
            {
                "id": attr_id,
                "label": label,
                "color": color,
                "icon": attribute_icon(attr_id),
                "songs": sum(1 for song in dataset.songs if song.type_id == attr_id),
                "cards": sum(1 for card in dataset.cards if card.type_id == attr_id),
                "supports": sum(
                    1 for card in dataset.supports if card.type_id == attr_id
                ),
            }
        )

    dated_songs = [song for song in dataset.songs if song.start_dt]
    dated_cards = [card for card in dataset.cards if card.start_dt]
    latest_songs = sorted(dated_songs, key=lambda song: song.start_dt, reverse=True)[:6]
    latest_cards = sorted(dated_cards, key=lambda card: card.start_dt, reverse=True)[:6]
    latest_events = sorted(
        dataset.events,
        key=lambda event: (event.start_dt or datetime.min, event.id),
        reverse=True,
    )[:6]
    latest_gachas = sorted(
        dataset.gachas,
        key=lambda gacha: (gacha.start_dt or datetime.min, gacha.id),
        reverse=True,
    )[:6]

    return {
        "counts": {
            "songs": len(dataset.songs),
            "cards": len(dataset.cards),
            "supports": len(dataset.supports),
            "stamps": len(dataset.stamps),
            "comics": len(dataset.comics),
            "characters": len(dataset.characters),
            "bands": len(dataset.bands),
            "events": len(dataset.events),
            "gachas": len(dataset.gachas),
        },
        "events_count": len(dataset.events),
        "gachas_count": len(dataset.gachas),
        "bands": bands,
        "member_rarities": member_rarities,
        "support_rarities": support_rarities,
        "attribute_breakdown": attribute_breakdown,
        "latest_songs": latest_songs,
        "latest_cards": latest_cards,
        "latest_stamps": sorted(
            [stamp for stamp in dataset.stamps if stamp.start_dt],
            key=lambda stamp: stamp.start_dt,
            reverse=True,
        )[:6],
        "latest_comics": sorted(
            [comic for comic in dataset.comics if comic.start_dt],
            key=lambda comic: comic.start_dt,
            reverse=True,
        )[:6],
        "latest_events": latest_events,
        "latest_gachas": latest_gachas,
    }
