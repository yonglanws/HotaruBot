"""Static tables shared by the Our Notes query plugin."""

from __future__ import annotations

from dataclasses import dataclass

PLUGIN_NAME = "astrbot_plugin_bdon"
# cn is the default prefix: it reads the same hk-tw-mo tables as tw/hk but shows
# Simplified Chinese text, which is what most of the bot's users read.
DEFAULT_PREFIX = "cn"

# Every list renders as one image: pagination was explicitly not wanted.
# Pick the canvas before capture so it matches the requested viewport.
LIST_PAGE_SIZE = 10_000
# Hard cap on the rows one page may draw. The render service rejects bodies
# over 32 MiB and a 2000-row grid reached 70 MiB, so a broad keyword is
# truncated here and the page says how many rows were dropped.
LIST_ITEM_LIMIT = 40
LIST_WIDTH = 1080
DETAIL_WIDTH = 1080
# Event pages are denser than a card detail; a narrower canvas gives the same
# text a larger on-screen size when the chat client scales the image to fit.
EVENT_WIDTH = 900
# The sticker list keeps its original dense seven-column canvas.
STAMP_LIST_WIDTH = 900
LIST_SCALE = "normal"
LIST_JPEG_QUALITY = 90
# The player profile is one fixed card. 1160×688 keeps the game's 1224×688
# background cover-cropped and leaves room for the compact right panel.
PROFILE_WIDTH = 1160
PROFILE_HEIGHT = 688
PROFILE_JPEG_QUALITY = 92
DECK_WIDTH = 1200
DECK_SCALE = "high"

# Cards and songs number in the dozens; a no-keyword browse shows only the
# newest entries instead of a page several screens tall. Searching still covers
# the whole table.
BROWSE_LIMIT = 20
BROWSE_KINDS = {"song", "card", "support"}
# A gacha search draws only the matches, but a generic keyword ("招募") can hit
# every pool; cap the grid so the image stays bounded as the pool table grows.
GACHA_SEARCH_LIMIT = 12


def list_columns(kind: str, count: int) -> int:
    """Columns for the visible result grid, with a cap of four."""
    if count <= 0:
        return 1
    if kind == "event":
        return min(2, max(1, count))
    if kind in {"support", "comic"}:
        return min(4, max(1, count))
    if count <= 3:
        return count
    if count <= 6:
        return 3
    return 4


def list_width(kind: str, columns: int) -> int:
    """Canvas and viewport width for visible list columns.

    Events use the visible item count instead, to distinguish a lone feature
    card from the regular activity index (including the empty state).
    """
    if kind == "event":
        return 560 if columns == 1 else EVENT_WIDTH
    if kind == "stamp":
        return STAMP_LIST_WIDTH
    if columns <= 2:
        return 560
    return 820 if columns == 3 else LIST_WIDTH


# cn shows Simplified Chinese. tw/hk/kr/en show Traditional Chinese from the
# same MasterText rows; jp's rows only carry Japanese, so that prefix naturally
# falls through to Japanese. Switching script never needs another download.
SCRIPT_TEXT_FIELDS: dict[str, tuple[str, ...]] = {
    "simplified": (
        "_simplifiedChinese",
        "_traditionalChinese",
        "_japanese",
        "_english",
        "_korean",
    ),
    "traditional": (
        "_traditionalChinese",
        "_simplifiedChinese",
        "_japanese",
        "_english",
        "_korean",
    ),
}
SCRIPT_LABELS: dict[str, str] = {"simplified": "简体", "traditional": "繁体"}


@dataclass(frozen=True)
class RegionProfile:
    """One game server: where its data lives and how its assets are addressed."""

    key: str
    data_region: str
    prefixes: tuple[str, ...]
    label: str
    asset_prefix: str
    asset_language: str
    timezone: str = "UTC"


REGIONS: dict[str, RegionProfile] = {
    "tw": RegionProfile(
        key="tw",
        data_region="hk-tw-mo",
        prefixes=("cn", "tw", "hk", "港台", "繁中", "繁中服", "港台服", "台服", "港服", "港澳台"),
        label="繁中服",
        asset_prefix="",
        asset_language="zh-Hant",
        timezone="Asia/Shanghai",
    ),
    "jp": RegionProfile(
        key="jp",
        data_region="jp",
        prefixes=("jp", "日服", "日"),
        label="日服",
        asset_prefix="jp",
        asset_language="ja",
        timezone="Asia/Tokyo",
    ),
    "kr": RegionProfile(
        key="kr",
        data_region="kr",
        prefixes=("kr", "韩服", "韓服", "韩", "韓"),
        label="韩服",
        asset_prefix="kr",
        asset_language="ko",
        timezone="Asia/Seoul",
    ),
    "en": RegionProfile(
        key="en",
        data_region="en",
        prefixes=("en", "国际服", "國際服", "全球服", "global"),
        label="国际服",
        asset_prefix="en",
        asset_language="en",
        timezone="UTC",
    ),
}

REGION_ALIASES: dict[str, str] = {
    alias.lower(): key for key, profile in REGIONS.items() for alias in profile.prefixes
}
# cn is the only prefix that selects Simplified Chinese; tw/hk are the same
# server with its native Traditional Chinese text.
PREFIX_SCRIPTS: dict[str, str] = {
    alias: ("simplified" if alias == DEFAULT_PREFIX else "traditional")
    for alias in REGION_ALIASES
}


def resolve_region(prefix: str | None) -> tuple[str, str]:
    """Maps a command prefix to ``(server key, script)``.

    An empty or unknown prefix falls back to cn, i.e. the 繁中服 tables rendered
    in Simplified Chinese.
    """
    key = (prefix or DEFAULT_PREFIX).strip().lower()
    if key not in REGION_ALIASES:
        key = DEFAULT_PREFIX
    return REGION_ALIASES[key], PREFIX_SCRIPTS[key]


def display_prefix(prefix: str | None) -> str:
    """The prefix shown in command hints (cn omits prefix; others get trailing space)."""
    value = (prefix or "").strip().lower()
    if not value or value == DEFAULT_PREFIX:
        return ""
    return f"{value} "


# Attribute (card type / music type) labels and accents used by the game's UI.
ATTRIBUTES: dict[int, tuple[str, str, str]] = {
    1: ("红赤", "Red", "#E05A6B"),
    2: ("绀碧", "Blue", "#3D82D6"),
    3: ("翡翠", "Green", "#2FA46B"),
    4: ("山吹", "Yellow", "#D9A21B"),
    5: ("紫苑", "Purple", "#8E6BD6"),
}

MEMBER_RARITIES: dict[int, tuple[str, str]] = {
    2: ("R", "#7FA8C9"),
    3: ("SR", "#D9A441"),
    4: ("SSR", "#B86BD8"),
    20: ("生日", "#E05A7A"),
}

SUPPORT_RARITIES: dict[int, tuple[str, str]] = {
    2: ("R", "#7FA8C9"),
    3: ("SR", "#D9A441"),
    4: ("SSR", "#B86BD8"),
    10: ("特殊", "#3DBFA0"),
}

DIFFICULTIES: tuple[tuple[str, str, str, str], ...] = (
    ("easy", "EZ", "_easyID", "#2AA9C9"),
    ("normal", "NM", "_normalID", "#2FA46B"),
    ("hard", "HD", "_hardID", "#D9A21B"),
    ("expert", "EX", "_expertID", "#D9536F"),
)

# Project Sekai difficulties that BanG Dream! Our Notes does not have. Haruki
# users type them out of habit, so they get an explicit "no such chart" answer
# instead of silently falling back to expert.
UNSUPPORTED_DIFFICULTY_WORDS: dict[str, str] = {
    "ma": "MASTER",
    "master": "MASTER",
    "apd": "APPEND",
    "append": "APPEND",
}
UNSUPPORTED_DIFFICULTY_TEXT = (
    "邦多利只有 EZ / NM / HD / EX 四个难度，没有 MASTER / APPEND。"
)

# MasterLiveMusicComboReward._comboRateType: the combo share each tier pays on,
# in display order. A tier's combo count is ceil(chart notes × share).
COMBO_TIERS: tuple[tuple[int, int], ...] = ((0, 25), (1, 50), (2, 75), (3, 100))

# Tokens accepted as the difficulty argument of 查谱面. Stand-alone digits 1-4
# work too ("查谱面 1 ex" and "查谱面 ex 1" both pick expert).
CHART_DIFFICULTY_WORDS: dict[str, str] = {
    "ez": "easy", "easy": "easy", "简单": "easy", "簡單": "easy",
    "nm": "normal", "normal": "normal", "普通": "normal",
    "hd": "hard", "hard": "hard", "困难": "hard", "困難": "hard",
    "ex": "expert", "expert": "expert", "专家": "expert", "專家": "expert",
    "1": "easy", "2": "normal", "3": "hard", "4": "expert",
    # PJSK-only difficulties resolve to "unsupported", never to expert: a player
    # asking for MASTER must be told the game has no such chart.
    **{word: "unsupported" for word in UNSUPPORTED_DIFFICULTY_WORDS},
}
DIFFICULTY_NAMES: dict[str, str] = {
    "easy": "简单 EASY", "normal": "普通 NORMAL", "hard": "困难 HARD",
    "expert": "专家 EXPERT",
}
# The literal value every unsupported difficulty maps to.
UNSUPPORTED_DIFFICULTY = "unsupported"

MUSIC_CATEGORY_FALLBACK: dict[int, str] = {
    1: "原创曲",
    2: "翻唱曲",
    3: "虚拟歌手",
    4: "其他",
}

# MasterEvent._eventType. Only the challenge-live format ships today.
EVENT_TYPES: dict[int, str] = {1: "挑战演出"}

# MasterLiveEvent*/MasterChallengeLiveEvent* score buckets.
SCORE_GRADES: dict[int, str] = {
    2: "D",
    3: "C",
    4: "B",
    5: "A",
    6: "S",
    7: "SS",
}

# Tables the plugin needs. Missing optional tables only remove detail fields.
REQUIRED_TABLES: tuple[str, ...] = (
    "MasterText",
    "MasterLiveMusic",
    "MasterLiveMusicScore",
    "MasterMemberCard",
    "MasterSupportCard",
    "MasterStamp",
    "MasterLoadingComics",
    "MasterCharacter",
    "MasterBand",
    "MasterEvent",
)

OPTIONAL_TABLES: tuple[str, ...] = (
    "MasterTag",
    # Character rank thresholds: read on demand by the profile command, not by
    # the dataset builder.
    "MasterCharacterRank",
    # Player rank thresholds: read on demand by the personal Arena page.
    "MasterPlayerRank",
    "MasterLiveMusicCategory",
    "MasterLeaderSkill",
    "MasterLiveSkill",
    "MasterSupportSkill",
    "MasterGekisouSkill",
    "MasterGekisouSupportSkill",
    # Skill level tables: descriptions carry placeholders that the effect rows
    # fill in, so all five levels can be shown with their real values.
    "MasterLeaderSkillEffect",
    "MasterLiveSkillEffect",
    "MasterGekisouSkillEffect",
    "MasterSupportSkillEffect",
    "MasterGekisouSupportSkillEffect",
    "MasterSkillIcon",
    "MasterSkillConditionSet",
    "MasterSkillCondition",
    "MasterSkillCumulativeCondition",
    "MasterSkillTarget",
    # Card growth: level caps, training (awake) and awakening (rank) rates,
    # plus support-card limit-break steps and their skill levels, and upgrade materials.
    "MasterMemberCardLevel",
    "MasterMemberCardLevelLimit",
    "MasterMemberCardAwake",
    "MasterMemberCardAwakeResource",
    "MasterMemberCardRank",
    "MasterSkillLevelResource",
    "MasterSupportCardLevel",
    "MasterSupportCardRank",
    "MasterEventEffect",
    "MasterEventPickUpCard",
    "MasterEventAchievementReward",
    "MasterEventAchievementLoopReward",
    "MasterEventMission",
    "MasterEventBoxGacha",
    "MasterEventBoxGachaReward",
    "MasterEventRankingReward",
    "MasterChallengeMusic",
    "MasterChallengeMusicBoostBonus",
    "MasterChallengeMusicRankingReward",
    "MasterReward",
    "MasterItem",
    "MasterExchange",
    "MasterStoryChapter",
    "MasterStoryEpisode",
    "MasterAdv",
    "MasterLiveEventPoint",
    "MasterLiveEventReward",
    "MasterChallengeLiveEventPoint",
    "MasterChallengeLiveEventReward",
    # Song live rules: the per-song score-rank thresholds plus the shared
    # score / combo reward ladders and judgement timings the song row points at.
    "MasterLiveScoreRank",
    "MasterLiveMusicScoreReward",
    "MasterLiveMusicComboReward",
    "MasterLiveJudgementTiming",
    # 卡池: the pool row, its prize pool, the weighted rarity buckets, the
    # purchase options, per-draw bonus items, step-ups, gimmicks and view labels.
    "MasterGacha",
    "MasterGachaPrize",
    "MasterGachaLot",
    "MasterGachaProduct",
    "MasterGachaBonus",
    "MasterGachaBonusLot",
    "MasterGachaViewLabel",
    "MasterGachaStepUp",
    "MasterGachaGimmick",
    # 玩家资料卡：乐队评级门槛、高分评级段位、激奏舞台段位名称与任务舞台。
    "MasterBandRank",
    "MasterLiveBandHighScoreRating",
    "MasterLiveTotalHighScoreRating",
    "MasterArenaRank",
    "MasterMissionLiveStage",
    # Current season selector for the public Gekisou leaderboard.
    "MasterArenaSeason",
    # Band items, titles (degrees), backgrounds, exchange catalog & ANVO.
    "MasterBandItem",
    "MasterBandItemLevel",
    "MasterBandItemSkillEffect",
    "MasterDegree",
    "MasterBackground",
    "MasterExchangeCategory",
    "MasterExchangeProduct",
    "MasterLiveMusicAnotherVocal",
)

ALL_TABLES: tuple[str, ...] = REQUIRED_TABLES + OPTIONAL_TABLES

# Command registries are single-sourced in bdon/commands.py and re-exported here
# for backwards compatibility across callers and tests.
from .commands import (  # noqa: E402
    ART_COMMANDS,
    COMMAND_ALIASES,
    KIND_COMMANDS,
    KIND_LABELS,
    RANKING_SYNC_COMMANDS,
    SYNC_COMMANDS,
)

MASTERDATA_REPO = "StarMoe-org/moenotes-masterdata"
MASTERDATA_REF = "main"

# GitHub is read through three transports, tried in this order: the contents API
# always serves the newest commit, raw.githubusercontent is the direct fallback
# (and the one without a small hourly quota), and the jsDelivr mirrors absorb
# blocked or rate-limited networks.
DEFAULT_DATA_SOURCES: tuple[str, ...] = (
    f"https://api.github.com/repos/{MASTERDATA_REPO}",
    f"https://raw.githubusercontent.com/{MASTERDATA_REPO}/{MASTERDATA_REF}",
    f"https://cdn.jsdelivr.net/gh/{MASTERDATA_REPO}@{MASTERDATA_REF}",
    f"https://gcore.jsdelivr.net/gh/{MASTERDATA_REPO}@{MASTERDATA_REF}",
    f"https://fastly.jsdelivr.net/gh/{MASTERDATA_REPO}@{MASTERDATA_REF}",
)

# Earlier releases shipped this list as the config default. AstrBot persists
# defaults into the user's config, so an upgraded install would keep the old
# order forever unless an untouched list is recognised and replaced.
LEGACY_DATA_SOURCES: tuple[str, ...] = (
    "https://cdn.jsdelivr.net/gh/StarMoe-org/moenotes-masterdata@main",
    "https://gcore.jsdelivr.net/gh/StarMoe-org/moenotes-masterdata@main",
    "https://fastly.jsdelivr.net/gh/StarMoe-org/moenotes-masterdata@main",
    "https://raw.githubusercontent.com/StarMoe-org/moenotes-masterdata/main",
)

DEFAULT_ASSET_BASE = "https://assets.bdon.moe"
