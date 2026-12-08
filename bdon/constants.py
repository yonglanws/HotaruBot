"""Static tables shared by the Our Notes query plugin."""

from __future__ import annotations

from dataclasses import dataclass

PLUGIN_NAME = "astrbot_plugin_bdon"
# cn is the default prefix: it reads the same hk-tw-mo tables as tw/hk but shows
# Simplified Chinese text, which is what most of the bot's users read.
DEFAULT_PREFIX = "cn"

# Every list renders as one image: pagination was explicitly not wanted. The
# canvas is fixed so rows line up exactly and no page can grow wider than the
# viewport (which used to leave a band of blank background on the right).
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
    """Columns for a result grid.

    Four columns is the cap for songs/cards: at 1080px that keeps each card
    around 250px wide, which leaves room for the larger chat-readable type.
    Support/comic art is 16:9 or square with more internal detail, so it caps
    at four as well. Small result sets use fewer columns, which keeps the cards
    the same physical size instead of stretching two results across the full
    canvas. Events are wide hero cards, so they use at most two columns.
    """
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
)

ALL_TABLES: tuple[str, ...] = REQUIRED_TABLES + OPTIONAL_TABLES

# Game command aliases. The first entry is the canonical name used in the UI.
COMMAND_ALIASES: dict[str, str] = {
    "查歌": "song",
    "查曲": "song",
    "查歌曲": "song",
    "歌曲": "song",
    "song": "song",
    "music": "song",
    "看歌": "song",
    "看歌曲": "song",
    # Haruki's /查bpm reads the song detail page, which already shows the BPM.
    "查bpm": "song",
    "查卡": "card",
    "查牌": "card",
    "查卡牌": "card",
    "查卡面": "card",
    "看卡": "card",
    "看卡面": "card",
    # Haruki's /卡牌列表: the same card page, opened without a keyword it
    # browses the newest cards instead of showing one detail.
    "卡牌列表": "card",
    "cards": "card",
    "card-list": "card",
    "查支援卡": "support",
    "查支援": "support",
    "查snap": "support",
    "看支援卡": "support",
    "查活动": "event",
    "查活動": "event",
    "活动": "event",
    "活動": "event",
    "event": "event",
    "活动一览": "event_list",
    "活動一覽": "event_list",
    "活动列表": "event_list",
    "活動列表": "event_list",
    "查贴纸": "stamp",
    "查貼紙": "stamp",
    "查貼圖": "stamp",
    "查表情": "stamp",
    "查表情包": "stamp",
    "查漫画": "comic",
    "查漫畫": "comic",
    "查四格": "comic",
    "查四格漫画": "comic",
    "查四格漫畫": "comic",
    "查曲绘": "jacket",
    "查曲繪": "jacket",
    "曲绘": "jacket",
    "曲繪": "jacket",
    "查谱面": "chart",
    "查譜面": "chart",
    "查谱": "chart",
    "查譜": "chart",
    "谱面": "chart",
    "譜面": "chart",
    "谱面预览": "chart",
    "譜面預覽": "chart",
    "谱面查询": "chart",
    "譜面查詢": "chart",
    # 铺 is the common typo of 谱; accept it so mistyped queries still work.
    "铺面": "chart",
    "鋪面": "chart",
    "查铺面": "chart",
    "查鋪面": "chart",
    "铺面查询": "chart",
    "鋪面查詢": "chart",
    "铺面预览": "chart",
    "鋪面預覽": "chart",
    "查图鉴": "catalog",
    "查圖鑑": "catalog",
    "图鉴": "catalog",
    "圖鑑": "catalog",
    # 卡池 lookups. 招募 is the Simplified term the CN masterdata uses, so it
    # reads as the pool name rather than as the simulation command.
    "查卡池": "gacha",
    "查轉蛋": "gacha",
    "查转蛋": "gacha",
    "查扭蛋": "gacha",
    "卡池": "gacha",
    "招募": "gacha",
    "转蛋": "gacha",
    "轉蛋": "gacha",
    "gacha": "gacha",
    # Simulation commands. They are routed separately from the lookups because
    # each call also mutates the caller's pull counter.
    "模拟抽卡": "gacha_sim",
    "模擬抽卡": "gacha_sim",
    "模拟招募": "gacha_sim",
    "模擬招募": "gacha_sim",
    "模拟十连": "gacha_sim",
    "模擬十連": "gacha_sim",
    "模拟单抽": "gacha_sim",
    "模擬單抽": "gacha_sim",
    "单抽": "gacha_sim",
    "單抽": "gacha_sim",
    "十连": "gacha_sim",
    "十連": "gacha_sim",
    "10连": "gacha_sim",
    "10連": "gacha_sim",
    "抽卡": "gacha_sim",
    "抽一次": "gacha_sim",
    "重置抽卡": "gacha_reset",
    "重置抽数": "gacha_reset",
    "重置抽數": "gacha_reset",
    "重置招募": "gacha_reset",
    "清空抽卡": "gacha_reset",
    "清空抽数": "gacha_reset",
    "清空抽數": "gacha_reset",
    # Player profile: one public profile card. 查名片 is the same page, named
    # after the card players usually mean.
    "查资料": "profile",
    "查資料": "profile",
    "查档": "profile",
    "查檔": "profile",
    "查名片": "profile",
    "个人资料": "profile",
    "個人資料": "profile",
    "查个人信息": "profile",
    "查個人信息": "profile",
    "查profile": "profile",
    "profile": "profile",
    # Haruki's /个人信息: the profile card, registered without the 查 prefix too.
    "个人信息": "profile",
    "個人信息": "profile",
    "个人中心": "profile",
    "個人中心": "profile",
    # Raw public profile card PNG from Open Platform / Gateway.
    "名片原图": "profile_card_raw",
    "名片原圖": "profile_card_raw",
    "资料卡图": "profile_card_raw",
    "資料卡圖": "profile_card_raw",
    "profilecard": "profile_card_raw",
    # Save authorisation: the profile id doubles as the save's account id.
    "绑定存档": "bind_save",
    "綁定存檔": "bind_save",
    "绑定": "bind_save",
    "綁定": "bind_save",
    "bind": "bind_save",
    "解绑存档": "unbind_save",
    "解綁存檔": "unbind_save",
    "解绑": "unbind_save",
    "解綁": "unbind_save",
    "导入存档": "import_save",
    "導入存檔": "import_save",
    "导入卡池": "import_save",
    "導入卡池": "import_save",
    "import-save": "import_save",
    "查歌曲进度": "song_progress",
    "查歌曲進度": "song_progress",
    "歌曲进度": "song_progress",
    "歌曲進度": "song_progress",
    # Haruki's /打歌进度: the same per-song progression page.
    "打歌进度": "song_progress",
    "打歌進度": "song_progress",
    "打歌信息": "song_progress",
    "progress": "song_progress",
    # Cloud online queries (ranking, announcements, event deck) and Haneoka deck builder.
    "查榜": "ranking",
    "榜线": "ranking",
    "榜線": "ranking",
    "查线": "ranking",
    "查線": "ranking",
    # Haruki's /sk线. Only the full word is registered: a bare "sk" would swallow
    # ordinary chat, and Haruki itself does not accept it either.
    "sk线": "ranking",
    "sk線": "ranking",
    "ranking": "ranking",
    # History curves: same event/rank syntax plus an optional 5m/1h/1d step.
    "榜线历史": "ranking_history",
    "榜線歷史": "ranking_history",
    "查线历史": "ranking_history",
    "查線歷史": "ranking_history",
    "ranking-history": "ranking_history",
    "公告": "announcements",
    "通知": "announcements",
    "announcements": "announcements",
    "查卡组": "event_deck",
    "查卡組": "event_deck",
    "活动卡组": "event_deck",
    "活動卡組": "event_deck",
    "event-deck": "event_deck",
    "组卡": "deck",
    "組卡": "deck",
    "组队": "deck",
    "組隊": "deck",
    "deck": "deck",
    # Haruki's /挑战组卡 and /长草组卡: same handler, different default goal
    # (bdon/deck.py: DECK_VARIANTS).
    "挑战组卡": "deck_challenge",
    "挑戰組卡": "deck_challenge",
    "挑战组队": "deck_challenge",
    "挑戰組隊": "deck_challenge",
    "deck-challenge": "deck_challenge",
    "长草组卡": "deck_power",
    "長草組卡": "deck_power",
    "长草组队": "deck_power",
    "長草組隊": "deck_power",
    "综合力组卡": "deck_power",
    "綜合力組卡": "deck_power",
    "deck-power": "deck_power",
    "组卡歌曲": "deck_songs",
    "組卡歌曲": "deck_songs",
    "deck-songs": "deck_songs",
    "组卡活动": "deck_events",
    "組卡活動": "deck_events",
    "deck-events": "deck_events",
    "组卡结果": "deck_result",
    "組卡結果": "deck_result",
    "组卡查询": "deck_result",
    "組卡查詢": "deck_result",
    "deck-result": "deck_result",
    "帮助": "help",
    "說明": "help",
    "说明": "help",
    "help": "help",
}

# Commands that return the raw card art instead of a rendered page. The value
# is the dataset kind the command reads from.
ART_COMMANDS: dict[str, str] = {
    "card": "card",
    "scard": "support",
    "卡面": "card",
    "支援卡面": "support",
}

KIND_LABELS: dict[str, str] = {
    "song": "歌曲",
    "card": "卡牌",
    "support": "支援卡",
    "stamp": "贴纸",
    "comic": "漫画",
    "chart": "谱面",
    "event": "活动",
    "event_list": "活动一览",
    "catalog": "图鉴",
    "gacha": "卡池",
    "profile": "玩家资料",
    "profile_card_raw": "名片原图",
    "import_save": "导入存档",
    "song_progress": "歌曲进度",
    "ranking": "活动榜线",
    "ranking_history": "榜线历史",
    "announcements": "游戏公告",
    "event_deck": "活动卡组",
    "deck": "智能组卡",
    "deck_challenge": "挑战组卡",
    "deck_power": "长草组卡",
    "deck_songs": "组卡歌曲",
    "deck_events": "组卡活动",
    "deck_result": "组卡结果",
    "help": "帮助",
}

KIND_COMMANDS: dict[str, str] = {
    "song": "查歌",
    "card": "查卡",
    "support": "查支援卡",
    "stamp": "查贴纸",
    "comic": "查漫画",
    "chart": "查谱面",
    "event": "查活动",
    "event_list": "活动一览",
    "catalog": "查图鉴",
    "gacha": "查卡池",
    "profile": "查资料",
    "profile_card_raw": "名片原图",
    "import_save": "导入存档",
    "song_progress": "查歌曲进度",
    "ranking": "查榜",
    "ranking_history": "查线历史",
    "announcements": "公告",
    "event_deck": "查卡组",
    "deck": "组卡",
    "deck_challenge": "挑战组卡",
    "deck_power": "长草组卡",
    "deck_songs": "组卡歌曲",
    "deck_events": "组卡活动",
    "deck_result": "组卡结果",
    "help": "帮助",
}

SYNC_COMMANDS: tuple[str, ...] = ("同步数据", "同步masterdata")

# Admin-only calendar import for the ranking service (X-05). Kept out of
# COMMAND_ALIASES so it does not become a user-facing "kind": it is an
# operation, not a query, and needs no help page of its own.
RANKING_SYNC_COMMANDS: tuple[str, ...] = (
    "同步榜线活动",
    "同步榜線活動",
    "榜线同步",
    "榜線同步",
    "ranking-sync",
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
