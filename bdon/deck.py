"""ournotes-deck recommendation argument parsing, view building, and text formatting."""

from __future__ import annotations

import math
import re
import time
import unicodedata
from typing import Any
from urllib.parse import quote

from .calendar import EventSelectorError, parse_event_selector, resolve_event_selector
from .commands import COMMAND_SPECS_BY_KIND
from .constants import (
    ATTRIBUTES,
    MEMBER_RARITIES,
    REGIONS,
    SUPPORT_RARITIES,
    UNSUPPORTED_DIFFICULTY_TEXT,
    UNSUPPORTED_DIFFICULTY_WORDS,
)
from .icons import attribute_icon, frame_icon, rank_icon, rarity_icon
from .numeric import coerce_float, coerce_int

DECK_DIFFICULTIES = {
    "easy": "easy",
    "ez": "easy",
    "normal": "normal",
    "nm": "normal",
    "hard": "hard",
    "hd": "hard",
    "expert": "expert",
    "ex": "expert",
}

# A token describes what to optimize (goal) and/or where to play (venue).
# Goals and venues are kept separate so `撃奏 pt` and `pt 撃奏` mean the same
# thing, matching MoeNotes' goal / venue model.
DECK_TOKEN_ALIASES: dict[str, tuple[str | None, str | None, bool]] = {
    # goal tokens
    "pt": ("eventPoints", None, False),
    "点数": ("eventPoints", None, False),
    "点數": ("eventPoints", None, False),
    "活动pt": ("eventPoints", None, False),
    "活動pt": ("eventPoints", None, False),
    "活动点数": ("eventPoints", None, False),
    "活動點數": ("eventPoints", None, False),
    "eventpoints": ("eventPoints", None, False),
    "徽章": ("eventItems", None, False),
    "活动徽章": ("eventItems", None, False),
    "活動徽章": ("eventItems", None, False),
    "items": ("eventItems", None, False),
    "item": ("eventItems", None, False),
    "eventitems": ("eventItems", None, False),
    "cp": ("challengePoints", None, False),
    "挑战点": ("challengePoints", None, False),
    "挑戰點": ("challengePoints", None, False),
    "挑战点数": ("challengePoints", None, False),
    "挑戰點數": ("challengePoints", None, False),
    "challengepoints": ("challengePoints", None, False),
    "得分": ("score", None, False),
    "score": ("score", None, False),
    "综合力": ("power", "power", False),
    "綜合力": ("power", "power", False),
    "power": ("power", "power", False),
    # venue tokens
    "自由": (None, "freeLive", False),
    "free": (None, "freeLive", False),
    "自由live": (None, "freeLive", False),
    "自由演出": (None, "freeLive", False),
    "freelive": (None, "freeLive", False),
    "撃奏": (None, "battleLive", False),
    "激奏": (None, "battleLive", False),
    "撃奏live": (None, "battleLive", False),
    "激奏live": (None, "battleLive", False),
    "battle": (None, "battleLive", False),
    "battlelive": (None, "battleLive", False),
    "单人": (None, "missionLive", False),
    "單人": (None, "missionLive", False),
    "单人live": (None, "missionLive", False),
    "单人mission": (None, "missionLive", False),
    "任务": (None, "missionLive", False),
    "任務": (None, "missionLive", False),
    "mission": (None, "missionLive", False),
    "missionlive": (None, "missionLive", False),
    "挑战": (None, "challengeLive", False),
    "挑戰": (None, "challengeLive", False),
    "挑战live": (None, "challengeLive", False),
    "挑战曲": (None, "challengeLive", False),
    "挑战曲冲榜": (None, "challengeLive", False),
    "挑戰曲衝榜": (None, "challengeLive", False),
    "挑战冲榜": (None, "challengeLive", False),
    "challenge": (None, "challengeLive", False),
    "challengelive": (None, "challengeLive", False),
    "跳过": (None, "skip", False),
    "跳過": (None, "skip", False),
    "skip": (None, "skip", False),
    "skip分数": (None, "skip", False),
    "skip分數": (None, "skip", False),
    "跳过分": (None, "skip", False),
    "跳過分": (None, "skip", False),
    "skipscore": (None, "skip", False),
    # combined legacy tokens
    "跳过pt": ("eventPoints", "skip", False),
    "跳過pt": ("eventPoints", "skip", False),
    "skippt": ("eventPoints", "skip", False),
    "eventpointsskip": ("eventPoints", "skip", False),
    "挑战跳过": ("eventPoints", "skip", True),
    "挑戰跳過": ("eventPoints", "skip", True),
    "挑战skip": ("eventPoints", "skip", True),
    "challengeskip": ("eventPoints", "skip", True),
}

DECK_USAGE = COMMAND_SPECS_BY_KIND["deck"].help_body.split("\n", 1)[1].replace("{prefix}", "")

DECK_GUIDE_TEXT = (
    "【组卡说明】ournotes-deck 组卡怎么写、怎么看\n"
    "1. 目标（优化什么）\n"
    "   · 活动 PT：每局活动点数；活动徽章：按最终评级结算；cp：每局新增挑战点数（挑战 Live 消耗 CP，不获得 CP）。\n"
    "   · 得分：自由 Live 分数；综合力：队伍综合力（不需要歌曲）。\n"
    "   · 不写目标时：有当期活动默认活动 PT，否则按得分。\n"
    "2. 场地（在哪打）\n"
    "   · 自由（默认）/ 激奏 / 单人 Mission / 挑战 / 跳过；目标与场地可任意顺序写。\n"
    "   · 例：{prefix}组卡 当前 迷星叫 ex 激奏 活动pt 加成3\n"
    "   · 例：{prefix}组卡 当前 迷星叫 ex 跳过 徽章\n"
    "   · 例：{prefix}组卡 当前 100109 ex 挑战 活动pt 消耗800\n"
    "   · 挑战组卡 = 挑战曲冲榜；长草组卡 = 综合力；跳过pt / 挑战跳过为常用简写。\n"
    "3. 演奏与搜索条件\n"
    "   · 平均（默认）按 120 种技能顺序取平均；最高 / 理论最高取最佳顺序。\n"
    "   · 最佳时序 / 最差时序 / 名义时序：配合「最高」用于自由 Live / 挑战 Live 的累计留影时序。\n"
    "   · great5 / just95（仅激奏场地）/ good / bad / miss：判定百分比，总和不能超过 100%；每10miss：每 N 个判定音符固定 Miss。\n"
    "   · 60hz / 帧率60：30/60/90/120 Hz；30s / 60s / 120s：最长计算时间（最多 120 秒）。\n"
    "   · 加成N：演出加成 0–10；挑战场景用 消耗800 / cp800（200/400/800/1600）。\n"
    "   · 名次1 / 第1名；房间5人；队友均分900000；solo / 协力。\n"
    "4. 卡牌限制\n"
    "   · 队长#卡ID；#卡ID 必选；-#卡ID 排除；#s支援ID 必选支援；-#s支援ID 排除支援；无支援。\n"
    "   · 阵容切换：顶配 / 满练 / 满破（假设已持有卡全部满级/满觉/满破/满技能测试上限）。\n"
    "   · 这些限制只影响本次组卡，不改变已导入的存档。\n"
    "5. 结果判读\n"
    "   · 已证明最优：在合法候选与声明条件下，返回的队伍就是前 5 名。\n"
    "   · 当前最优（未证明）：到达时间上限或引擎提前结束；会给出「当前最好 / 最优不超过」与差距，真正最优落在两者之间。\n"
    "   · 覆盖：已覆盖歌曲 / 总歌曲；存档未覆盖全部持有卡时会提示结果可能偏差。\n"
    "   · 技能发动顺序：平均表现列出最低/中位/最高；理论最高列出最佳顺序。\n"
    "   · 多曲：对比 歌1 歌2 [均分]；均分表示寻找一套共用编队最大化平均分。\n"
    "6. 使用范围\n"
    "   · 组卡与组卡结果可在私聊或群聊使用；群聊中结果图/文本对群成员可见，存档授权/自动导入与歌曲进度仍需在私聊完成。\n"
    "7. 相关指令\n"
    "   · 组卡歌曲 <关键词>；组卡活动；组卡完成后会自动发送结果，也可用 组卡结果 [任务ID] 手动查询（省略 ID 查看最近提交）。\n"
    "   · 组卡 help 查看简明用法；本说明也可用「组卡 说明」打开。"
)

DECK_KIND_LABELS = {
    "eventPoints": "活动PT",
    "eventItems": "活动徽章",
    "score": "得分",
    "skipScore": "跳过得分",
    "eventPointsSkip": "跳过PT",
    "power": "综合力",
    "battle": "激奏得分",
    "mission": "单人 Mission",
    "challenge": "挑战曲冲榜",
    "challengePoints": "挑战点数",
    "challengeSkip": "挑战 Skip",
}

DECK_GOAL_LABELS = {
    "eventPoints": "活动 PT",
    "eventItems": "活动徽章",
    "score": "自由 Live 得分",
    "freeLive": "自由 Live",
    "skip": "Skip",
    "skipScore": "Skip 分数",
    "eventPointsSkip": "活动 PT Skip",
    "power": "综合力",
    "battle": "激奏 Live 得分",
    "mission": "单人 Mission",
    "challenge": "挑战曲冲榜",
    "challengePoints": "挑战点数",
    "challengeSkip": "挑战 Skip",
}

# Command kinds that differ from plain 组卡 only by their default goal. The
# value is applied when the user did not name a goal explicitly, so
# 「挑战组卡 100109 ex」 behaves like 「组卡 100109 ex 挑战」.
DECK_VARIANTS: dict[str, str] = {
    "deck_challenge": "challenge",
    "deck_power": "power",
}

DECK_VARIANT_USAGE: dict[str, str] = {
    kind: COMMAND_SPECS_BY_KIND[kind].help_body.split("\n", 1)[1].replace("{prefix}", "")
    for kind in DECK_VARIANTS
}

DECK_ACCURACY_RE = re.compile(r"^(great|good|bad|miss|just|g|j)(\d{1,3})%?$")
DECK_TIME_RE = re.compile(r"^(\d{1,3})(s|秒|m|分)$")
DECK_BOOST_RE = re.compile(r"^(?:加成|boost|b)(\d{1,2})$")
DECK_CP_COST_RE = re.compile(r"^(?:消耗|cp消耗|cp)(\d{3,4})$")
DECK_CONSTRAINT_RE = re.compile(r"^(-?)#(s)?(\d+)$")
DECK_LEADER_RE = re.compile(r"^(?:队长|隊長)#?(\d+)$")
DECK_ROOM_RE = re.compile(r"^(?:房间|房間)(\d)人$")
DECK_OTHERS_RE = re.compile(r"^(?:队友|隊友)(?:均分|平均)(\d+)$")
DECK_RANK_RE = re.compile(r"^(?:名次|第)(\d)(?:名)?$")
DECK_MISS_EVERY_RE = re.compile(r"^每(\d+)(?:个)?miss$")
DECK_FRAME_RE = re.compile(r"^(?:(?:帧率|幀率)(\d{2,3})|(\d{2,3})(?:hz|fps|帧|幀))$")
_MALFORMED_FLAG_RE = re.compile(
    r"^(?:(?:great|good|bad|miss|just|boost|加成|消耗|cp|房间|房間|队友|隊友|名次|帧率|幀率|队长|隊長|roster)(?:[=:：]|\d|%|[-+].*)|[-+].*|.*%$|.*[=：].*)$",
    re.IGNORECASE,
)
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

DECK_ATTRIBUTION = "Deck search by ournotes-deck — https://github.com/StarMoe-org/ournotes-deck"
# Backwards-compatible alias for callers importing the old name.
HANEOKA_ATTRIBUTION = DECK_ATTRIBUTION


def _deck_attribution(value: Any) -> str:
    credit = str(value or "").strip()
    if "ournotes-deck" in credit or "haneoka.org" in credit:
        return credit
    return f"{credit} · {DECK_ATTRIBUTION}" if credit else DECK_ATTRIBUTION


class DeckUsageError(RuntimeError):
    """A user-facing 组卡 syntax/resolution error; the message is sent as-is."""


def tokenize(args: str) -> list[str]:
    return [
        token
        for token in re.split(r"\s+", unicodedata.normalize("NFKC", args or "").strip())
        if token
    ]


def pick_name(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("zh-Hans", "zh-Hant", "ja", "en", "ko"):
            name = value.get(key)
            if name:
                return str(name)
    return ""


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _as_dict_list(value: Any) -> list[dict[str, Any]]:
    return [item for item in _as_list(value) if isinstance(item, dict)]


def _catalog_map(catalog: Any, key: str) -> dict[Any, Any]:
    value = _as_dict(catalog).get(key)
    return value if isinstance(value, dict) else {}


def _catalog_item(catalog: Any, key: str, item_id: Any) -> dict[str, Any]:
    mapping = _catalog_map(catalog, key)
    try:
        value = mapping.get(item_id)
    except TypeError:
        return {}
    return value if isinstance(value, dict) else {}


def index_catalog(data: dict[str, Any]) -> dict[str, Any]:
    """Attaches fast integer-ID lookup maps to a worker catalog payload."""
    if not isinstance(data, dict):
        return {}

    def index(key: str) -> dict[int, dict[str, Any]]:
        result: dict[int, dict[str, Any]] = {}
        for row in _as_list(data.get(key)):
            if isinstance(row, dict) and type(row.get("id")) is int:
                result[row["id"]] = row
        return result

    data["_musics"] = index("musics")
    data["_memberCards"] = index("memberCards")
    data["_supportCards"] = index("supportCards")
    data["_characters"] = index("characters")
    data["_bands"] = index("bands")
    return data


def deck_region(tokens: list[str]) -> str | None:
    """The last explicit worker-region token wins, as in the argument parser."""
    return next((token.lower() for token in reversed(tokens) if token.lower() in REGIONS), None)


def current_event(catalog: dict[str, Any], region: str) -> dict[str, Any] | None:
    try:
        return resolve_event_selector(
            _as_dict_list(_as_dict(catalog).get("events")),
            "当期",
            timezone_name=REGIONS[region].timezone,
        )
    except (EventSelectorError, KeyError, TypeError):
        return None


def resolve_event(
    catalog: dict[str, Any], value: Any, region: str,
    *, event_calendar: list[Any] | None = None,
) -> dict[str, Any]:
    events = {
        row["id"]: row
        for row in _as_dict_list(_as_dict(catalog).get("events"))
        if type(row.get("id")) is int
    }
    if isinstance(value, str) and parse_event_selector(value) is not None:
        try:
            selected = resolve_event_selector(
                list(events.values()) if event_calendar is None else event_calendar,
                value,
                timezone_name=REGIONS[region].timezone,
            )
        except EventSelectorError as exc:
            raise DeckUsageError(f"{exc} 请用「组卡活动」查看活动 ID。") from exc
        value = selected["id"] if isinstance(selected, dict) else selected.id
    try:
        event_id = int(value)
    except (TypeError, ValueError):
        raise DeckUsageError(f"无法识别活动：{value}") from None
    event = events.get(event_id)
    if event is None:
        raise DeckUsageError(f"活动 {event_id} 不在当前组卡数据集中；用「组卡活动」查看。")
    return event


def _song_text(song: dict[str, Any]) -> str:
    title = song.get("title") or {}
    phonetic = song.get("phonetic") or {}
    ruby = song.get("ruby") or {}
    parts: list[str] = []
    for value in (title, phonetic, ruby):
        if isinstance(value, dict):
            parts.extend(str(item) for item in value.values() if item)
    return " ".join(parts).lower()


def find_songs(catalog: dict[str, Any], keyword: str) -> list[dict[str, Any]]:
    keyword = unicodedata.normalize("NFKC", keyword).strip().lower()
    if not keyword:
        return []
    songs = [song for song in _catalog_map(catalog, "_musics").values() if isinstance(song, dict)]
    if keyword.isascii() and keyword.isdigit():
        if len(keyword) > 12:
            return []
        exact = _catalog_item(catalog, "_musics", int(keyword))
        return [exact] if exact else []
    matched = [
        song
        for song in songs
        if keyword in _song_text(song) or keyword in pick_name(song.get("title")).lower()
    ]
    matched.sort(key=lambda song: coerce_int(song.get("id"), 0))
    return matched


def song_label(song: dict[str, Any]) -> str:
    title = pick_name(song.get("title")) or f"歌曲 {song.get('id')}"
    difficulties = "/".join(
        {"easy": "EZ", "normal": "NM", "hard": "HD", "expert": "EX"}.get(
            str(value), str(value)
        )
        for value in song.get("difficulties") or []
    )
    return f"{song.get('id')} {title}" + (f" [{difficulties}]" if difficulties else "")


def resolve_song(
    catalog: dict[str, Any],
    value: Any,
    difficulty: str,
) -> tuple[dict[str, Any], str]:
    numeric_id = isinstance(value, int) or (
        isinstance(value, str)
        and value.isascii()
        and value.isdigit()
        and len(value) <= 12
    )
    if numeric_id:
        song = _catalog_item(catalog, "_musics", int(value))
        if not song:
            raise DeckUsageError(f"歌曲 {value} 不在当前数据集中；用「组卡歌曲 <关键词>」查询。")
    else:
        matches = find_songs(catalog, str(value))
        if not matches:
            raise DeckUsageError(f"没有找到包含「{value}」的歌曲。")
        if len(matches) > 1:
            lines = ["找到多首歌曲，请用 ID 指定："]
            lines.extend(song_label(song) for song in matches[:10])
            raise DeckUsageError("\n".join(lines))
        song = matches[0]
    available = song.get("difficulties") or []
    if difficulty not in available:
        names = " / ".join(available) or "无"
        raise DeckUsageError(f"歌曲 {song.get('id')} 没有 {difficulty} 难度；可用：{names}")
    return song, difficulty


def challenge_rows(catalog: dict[str, Any], event_id: int | None) -> list[dict[str, Any]]:
    return [
        row
        for row in _as_dict_list(_as_dict(catalog).get("challengeMusics"))
        if event_id is None or row.get("eventId") == event_id
    ]


def challenge_label(catalog: dict[str, Any], row: dict[str, Any]) -> str:
    song = _catalog_item(catalog, "_musics", row.get("musicId"))
    return f"挑战曲 {row.get('id')} · {song_label(song)}"


def resolve_challenge(
    catalog: dict[str, Any],
    event_id: int | None,
    song_id: int | None,
) -> dict[str, Any]:
    rows = challenge_rows(catalog, event_id)
    if song_id is not None:
        for row in rows:
            if row.get("musicId") == song_id:
                return row
        if rows:
            lines = ["该歌曲不是本期挑战曲；可用："]
            lines.extend(challenge_label(catalog, row) for row in rows[:10])
            raise DeckUsageError("\n".join(lines))
        raise DeckUsageError("当前活动没有挑战曲。")
    if len(rows) == 1:
        return rows[0]
    if not rows:
        raise DeckUsageError("当前活动没有挑战曲。")
    lines = ["本期有多首挑战曲，请指定歌曲："]
    lines.extend(challenge_label(catalog, row) for row in rows[:10])
    raise DeckUsageError("\n".join(lines))


def goal_label(kind: str, metric: str | None) -> str:
    if kind in {"battle", "mission", "challenge", "skip"} and metric in {
        "eventPoints",
        "eventItems",
        "challengePoints",
    }:
        venue = {
            "battle": "激奏",
            "mission": "单人 Mission",
            "challenge": "挑战",
            "skip": "Skip",
        }.get(kind, kind)
        return f"{venue} · {DECK_KIND_LABELS.get(metric, metric)}"
    return DECK_GOAL_LABELS.get(kind, kind)


def _safe_int(text: str, *, label: str = "数字") -> int:
    if len(text) > 12:
        raise DeckUsageError(f"{label}过长，请检查输入。")
    try:
        return int(text)
    except (TypeError, ValueError):
        raise DeckUsageError(f"无法识别{label}：{text}") from None


def parse_deck_args(
    args: str,
    catalog: dict[str, Any],
    default_region: str,
    vip_rank: int = 1,
    default_goal: str | None = None,
    *,
    event_calendar: list[Any] | None = None,
) -> dict[str, Any]:
    tokens = tokenize(args)
    if not tokens and not default_goal:
        raise DeckUsageError(DECK_USAGE)

    region = deck_region(tokens) or (default_region if default_region in REGIONS else "tw")
    event_value: int | str | None = None

    def set_event(value: int | str) -> None:
        nonlocal event_value
        if event_value is not None:
            raise DeckUsageError("请只指定一个活动（活动ID 或当期/上期/下期）。")
        event_value = value

    numbers: list[int] = []
    text_tokens: list[str] = []
    difficulty = "expert"
    goal_choice: str | None = None
    venue_choice: str | None = None
    challenge_skip = False
    consumption = 0
    cp_cost: int | None = None
    time_limit = 30_000
    aggregation = "expected"
    cumulative_timing = "nominal"
    play: dict[str, Any] = {}
    constraints: dict[str, Any] = {}
    room: dict[str, Any] | None = None
    rank: int | None = None
    multi_song = "individual"
    compare = False
    roster_preset: str | None = None

    def set_goal(value: str, token: str) -> None:
        nonlocal goal_choice
        if goal_choice is not None and goal_choice != value:
            raise DeckUsageError(f"目标冲突：「{token}」与已选择的目标不一致。")
        goal_choice = value

    def set_venue(value: str, token: str) -> None:
        nonlocal venue_choice
        if venue_choice is not None and venue_choice != value:
            raise DeckUsageError(f"场地冲突：「{token}」与已选择的场地不一致。")
        venue_choice = value

    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        low = token.lower()
        if low in REGIONS:
            continue
        if parse_event_selector(token) is not None:
            set_event(token)
            continue
        if low in {"活动", "活動", "event"} and index < len(tokens):
            following = tokens[index]
            if following.isascii() and following.isdigit():
                set_event(_safe_int(following, label="活动 ID"))
                index += 1
                continue
        if low.startswith(("活动", "活動")) and low[2:].isdecimal():
            set_event(_safe_int(low[2:], label="活动 ID"))
            continue
        if low.startswith("event") and low[5:].isdecimal():
            set_event(_safe_int(low[5:], label="活动 ID"))
            continue
        if low in {"对比", "對比", "比较", "比較", "歌曲比较", "对比歌曲"}:
            compare = True
            continue
        if low in {"均分", "平均分"}:
            multi_song = "mean"
            continue
        if low in {"平均", "期望", "expected"}:
            aggregation = "expected"
            continue
        if low in {"最高", "理论最高", "理論最高", "maximum"}:
            aggregation = "maximum"
            continue
        if low in {"名义时序", "名義時序", "名义", "名義", "nominal"}:
            cumulative_timing = "nominal"
            continue
        if low in {"最佳时序", "最佳時序", "最优时序", "最優時序", "best"}:
            cumulative_timing = "best"
            continue
        if low in {"最差时序", "最差時序", "worst"}:
            cumulative_timing = "worst"
            continue
        if low in {"无支援", "無支援", "nosnap", "no-snap"}:
            constraints["noSnaps"] = True
            continue
        if low in {"顶配", "頂配", "满练", "滿練", "满破", "滿破", "ownedmax", "owned-max"}:
            roster_preset = "ownedMax"
            continue
        if low in {"solo", "单人房间", "單人房間"}:
            room = {**(room or {}), "mode": "solo"}
            continue
        if low in {"协力", "協力", "协力房间", "協力房間"}:
            room = {**(room or {}), "mode": "battle"}
            continue
        m = DECK_CONSTRAINT_RE.fullmatch(token)
        if m:
            exclude = m.group(1) == "-"
            snap = bool(m.group(2))
            value = _safe_int(m.group(3), label="卡牌 ID")
            key = (
                ("excludeSnaps" if snap else "excludeMembers")
                if exclude
                else ("includeSnaps" if snap else "includeMembers")
            )
            constraints.setdefault(key, []).append(value)
            continue
        m = DECK_LEADER_RE.fullmatch(token)
        if m:
            constraints["leader"] = _safe_int(m.group(1), label="队长卡牌 ID")
            continue
        m = DECK_ROOM_RE.fullmatch(token)
        if m:
            players = _safe_int(m.group(1), label="人数")
            if players < 1 or players > 5:
                raise DeckUsageError("协力房间人数支持 1–5 人（例如 房间5人）。")
            room = {**(room or {}), "mode": "battle", "players": players}
            continue
        m = DECK_OTHERS_RE.fullmatch(token)
        if m:
            room = {**(room or {}), "othersAverageScore": _safe_int(m.group(1), label="分数")}
            continue
        m = DECK_RANK_RE.fullmatch(token)
        if m:
            rank_num = _safe_int(m.group(1), label="排名")
            if rank_num < 1 or rank_num > 5:
                raise DeckUsageError("房间名次支持 1–5（例如 名次1）。")
            rank = rank_num
            continue
        m = DECK_CP_COST_RE.fullmatch(low)
        if m:
            cp_val = _safe_int(m.group(1), label="CP")
            if cp_val not in {200, 400, 800, 1600}:
                raise DeckUsageError("挑战消耗 CP 仅支持 200 / 400 / 800 / 1600（例如 消耗800）。")
            cp_cost = cp_val
            continue
        m = DECK_BOOST_RE.fullmatch(low)
        if m:
            boost_val = _safe_int(m.group(1), label="加成")
            if boost_val < 0 or boost_val > 10:
                raise DeckUsageError("演出加成支持 0–10（例如 加成3）。")
            consumption = boost_val
            continue
        m = DECK_TIME_RE.fullmatch(low)
        if m:
            value = _safe_int(m.group(1), label="时间")
            milliseconds = value * 1000 if m.group(2) in {"s", "秒"} else value * 60_000
            if milliseconds < 1_000 or milliseconds > 120_000:
                raise DeckUsageError("最长计算时间支持 1–120 秒（例如 30s / 60s / 120s）。")
            time_limit = milliseconds
            continue
        if low in {"不限", "无限", "無限", "none", "无限制", "無限制"}:
            raise DeckUsageError("最长计算时间最多 120 秒；请写 30s / 60s / 120s。")
        m = DECK_MISS_EVERY_RE.fullmatch(low)
        if m:
            play["missEvery"] = _safe_int(m.group(1), label="Miss 间隔")
            continue
        m = DECK_FRAME_RE.fullmatch(low)
        if m:
            frame = _safe_int(m.group(1) or m.group(2), label="帧率")
            if frame not in {30, 60, 90, 120}:
                raise DeckUsageError("帧率只支持 30/60/90/120 Hz。")
            play["frameRate"] = frame
            continue
        m = DECK_ACCURACY_RE.fullmatch(low)
        if m:
            percent = _safe_int(m.group(2), label="判定比例")
            if percent > 100:
                raise DeckUsageError("判定比例应在 0–100 之间。")
            key = {
                "great": "greatFraction",
                "g": "greatFraction",
                "good": "goodFraction",
                "bad": "badFraction",
                "miss": "missFraction",
                "just": "justFraction",
                "j": "justFraction",
            }[m.group(1)]
            play[key] = percent / 100.0
            continue
        if low in DECK_TOKEN_ALIASES:
            token_goal, token_venue, token_challenge_skip = DECK_TOKEN_ALIASES[low]
            if token_goal is not None:
                set_goal(token_goal, token)
            if token_venue is not None:
                set_venue(token_venue, token)
            if token_challenge_skip:
                challenge_skip = True
            continue
        if low in UNSUPPORTED_DIFFICULTY_WORDS:
            raise DeckUsageError(
                f"难度 {UNSUPPORTED_DIFFICULTY_WORDS[low]}：" + UNSUPPORTED_DIFFICULTY_TEXT
            )
        if low in DECK_DIFFICULTIES:
            difficulty = DECK_DIFFICULTIES[low]
            continue
        m = re.fullmatch(r"(\d+)(ma|master|apd|append)", low)
        if m:
            raise DeckUsageError(
                f"难度 {UNSUPPORTED_DIFFICULTY_WORDS[m.group(2)]}："
                + UNSUPPORTED_DIFFICULTY_TEXT
            )
        m = re.fullmatch(r"(\d+)(ez|nm|hd|ex|easy|normal|hard|expert)", low)
        if m:
            numbers.append(_safe_int(m.group(1), label="歌曲 ID"))
            difficulty = DECK_DIFFICULTIES[m.group(2)]
            continue
        if token.isascii() and token.isdigit():
            numbers.append(_safe_int(token, label="歌曲 ID"))
            continue
        if _MALFORMED_FLAG_RE.fullmatch(low):
            raise DeckUsageError(f"无法识别的参数或格式有误：「{token}」。发送「组卡说明」查看支持条件。")
        text_tokens.append(token)

    event: dict[str, Any] | None = None
    if event_value is not None:
        event = resolve_event(catalog, event_value, region, event_calendar=event_calendar)
    event_id = int(event["id"]) if event else None

    event_ids = {
        int(item["id"])
        for item in _as_dict_list(_as_dict(catalog).get("events"))
        if type(item.get("id")) is int
    }
    music_ids = set(_catalog_map(catalog, "_musics").keys())
    songs: list[int] = []
    if event_id is None:
        if compare:
            songs = list(numbers)
        elif len(numbers) >= 2 and numbers[0] in event_ids and numbers[1] in music_ids:
            event_id = numbers[0]
            songs = numbers[1:]
        elif len(numbers) >= 2 and numbers[1] in event_ids and numbers[0] in music_ids:
            event_id = numbers[1]
            songs = [numbers[0], *numbers[2:]]
        elif len(numbers) == 1:
            if numbers[0] in event_ids and numbers[0] not in music_ids:
                event_id = numbers[0]
            elif numbers[0] in music_ids:
                songs = [numbers[0]]
            else:
                raise DeckUsageError(f"{numbers[0]} 既不是活动 ID 也不是歌曲 ID。")
        elif len(numbers) > 1:
            if numbers[0] in event_ids:
                event_id = numbers[0]
                songs = numbers[1:]
            else:
                songs = list(numbers)
    else:
        songs = list(numbers)

    if event_id is not None and event is None:
        event = resolve_event(catalog, event_id, region)

    if text_tokens:
        if compare:
            for text in text_tokens:
                matches = find_songs(catalog, text)
                if len(matches) != 1:
                    raise DeckUsageError(f"无法唯一确定歌曲「{text}」。")
                songs.append(int(matches[0]["id"]))
        elif not songs:
            matches = find_songs(catalog, " ".join(text_tokens))
            if len(matches) > 1:
                lines = ["找到多首歌曲，请用 ID 指定："]
                lines.extend(song_label(song) for song in matches[:10])
                raise DeckUsageError("\n".join(lines))
            if not matches:
                raise DeckUsageError(f"没有找到包含「{' '.join(text_tokens)}」的歌曲。")
            songs = [int(matches[0]["id"])]

    if compare and len(songs) < 2:
        raise DeckUsageError("对比至少需要两首歌曲。")
    if compare and len(songs) > 5:
        raise DeckUsageError("对比最多 5 首歌曲。")
    if len(songs) > 1 and not compare:
        raise DeckUsageError("多首歌曲请用「对比 歌1 歌2」；单曲组卡请只保留一个歌曲 ID。")
    if compare:
        if venue_choice == "challengeLive":
            raise DeckUsageError("多曲对比不支持挑战 Live。")
        if goal_choice in {"eventPoints", "eventItems", "challengePoints"}:
            if venue_choice is not None:
                raise DeckUsageError("多曲对比只比较分数，不能叠加活动奖励目标。")
            goal_choice = "score"
        if goal_choice is None:
            goal_choice = "score"
        if venue_choice is None:
            venue_choice = "freeLive"

    # A variant command (挑战组卡 / 长草组卡) only supplies the default goal; an
    # explicit goal or venue token from the user still wins, and multi-song
    # comparison has already forced "score" above.
    if goal_choice is None and venue_choice is None and default_goal:
        if default_goal == "challenge":
            venue_choice = "challengeLive"
        elif default_goal == "power":
            goal_choice = "power"
            venue_choice = "power"
    # 累计留影时序只属于普通分数目标；未写目标时不要被活动默认值带到 PT。
    if cumulative_timing != "nominal" and goal_choice is None and venue_choice is None:
        goal_choice = "score"
        venue_choice = "freeLive"

    # Resolve the separate goal / venue choices into the engine goal kind and
    # optional metric, preserving the existing plugin goal payload shape.
    if goal_choice == "power" or venue_choice == "power":
        if venue_choice not in (None, "power") or goal_choice not in (None, "power"):
            raise DeckUsageError("综合力目标不需要指定场地。")
        goal: str | None = "power"
        metric: str | None = None
    elif venue_choice == "skip":
        if challenge_skip:
            if goal_choice not in (None, "eventPoints"):
                raise DeckUsageError("挑战 Skip 只计算活动 PT，不能改成徽章或 CP。")
            goal, metric = "challengeSkip", None
        elif goal_choice == "eventPoints":
            goal, metric = "eventPointsSkip", None
        elif goal_choice in (None, "score"):
            goal, metric = "skipScore", None
        else:
            goal, metric = "skip", goal_choice
    elif venue_choice == "challengeLive":
        if goal_choice == "challengePoints":
            raise DeckUsageError("挑战 Live 消耗 CP，不获得 CP；CP 目标请用普通 Live。")
        goal = "challenge"
        metric = goal_choice if goal_choice in {"eventPoints", "eventItems"} else "score"
    elif venue_choice == "battleLive":
        goal, metric = "battle", goal_choice or "score"
    elif venue_choice == "missionLive":
        goal, metric = "mission", goal_choice or "score"
    elif goal_choice is None and venue_choice is None:
        goal, metric = None, None
    else:
        goal, metric = goal_choice or "score", None

    event_metrics = {"eventPoints", "eventItems", "challengePoints"}
    requires_event = (
        goal
        in {
            "eventPoints",
            "eventItems",
            "eventPointsSkip",
            "challenge",
            "challengePoints",
            "challengeSkip",
        }
        or metric in event_metrics
    )
    if event_id is None and goal in {"challenge", "challengeSkip"} and songs:
        matches = [
            row
            for row in _as_dict_list(_as_dict(catalog).get("challengeMusics"))
            if row.get("musicId") == songs[0]
        ]
        if len(matches) == 1:
            event_id = int(matches[0]["eventId"])
            event = resolve_event(catalog, event_id, region)
    if event_id is None and requires_event:
        current = current_event(catalog, region)
        if current is None:
            raise DeckUsageError("当前没有可用活动；请用「组卡活动」查看活动 ID。")
        event = current
        event_id = int(current["id"])
    if goal is None:
        if event_id is None:
            current = current_event(catalog, region)
            if current is not None:
                event = current
                event_id = int(current["id"])
        goal = "eventPoints" if event_id is not None else "score"

    challenge_row: dict[str, Any] | None = None
    if goal in {"challenge", "challengeSkip"}:
        challenge_row = resolve_challenge(catalog, event_id, songs[0] if songs else None)
        event_id = int(challenge_row["eventId"])
        songs = [int(challenge_row["musicId"])]
    if (goal == "challengePoints" or metric == "challengePoints") and event_id is None:
        raise DeckUsageError("cp 目标需要活动 ID。")

    if not songs and goal != "power":
        if event_id is not None:
            rows = challenge_rows(catalog, event_id)
            if rows:
                lines = ["请指定歌曲；本期挑战曲："]
                lines.extend(challenge_label(catalog, row) for row in rows[:10])
                raise DeckUsageError("\n".join(lines))
        raise DeckUsageError("请提供歌曲 ID 或标题。\n" + DECK_USAGE)

    resolved_songs: list[dict[str, Any]] = []
    for song_id in songs:
        song, difficulty = resolve_song(catalog, song_id, difficulty)
        resolved_songs.append(song)

    kind = goal
    if kind == "score" and metric in {"eventPoints", "eventItems", "challengePoints"}:
        kind = {
            "eventPoints": "eventPoints",
            "eventItems": "eventItems",
            "challengePoints": "challengePoints",
        }[metric]
        metric = None
    if kind == "skipScore" and metric == "eventPoints":
        kind = "eventPointsSkip"
        metric = None
    if kind in {"battle", "mission", "challenge"}:
        metric = metric or "score"
    elif kind in {
        "score",
        "skipScore",
        "eventPoints",
        "eventItems",
        "eventPointsSkip",
        "power",
        "challengePoints",
        "challengeSkip",
    }:
        metric = None

    if cumulative_timing != "nominal":
        if aggregation != "maximum":
            raise DeckUsageError("累计留影时序需要配合「最高」目标使用。")
        if kind not in {"score", "challenge"} or metric not in {None, "score"}:
            raise DeckUsageError("累计留影时序仅适用于自由 Live / 挑战 Live 的分数目标。")
        play["cumulativeTiming"] = cumulative_timing

    if kind == "challengeSkip":
        if cp_cost is not None:
            consumption = cp_cost
        if consumption not in {200, 400, 800, 1600}:
            consumption = 200
    elif kind == "challengePoints":
        if cp_cost is not None:
            raise DeckUsageError("cp 目标用「加成N」表示 Boost；CP 消耗只用于挑战 Skip。")
        consumption = max(0, min(10, consumption))
    elif kind == "challenge":
        if metric in {"eventPoints", "eventItems"}:
            if cp_cost is not None:
                consumption = cp_cost
            if consumption not in {200, 400, 800, 1600}:
                consumption = 200
        else:
            consumption = 0
    else:
        consumption = max(0, min(10, consumption))

    if play:
        gekisou = kind in {"battle", "mission"}
        fractions = ("greatFraction", "goodFraction", "badFraction", "missFraction")
        total = sum(play.get(key, 0.0) for key in fractions)
        explicit_just = play.get("justFraction")
        if gekisou:
            if any(play.get(key, 0.0) > 0 for key in fractions[1:]):
                raise DeckUsageError(
                    "激奏 Live / 单人 Mission 只支持 great 与 just 判定比例，不能使用 good / bad / miss。"
                )
            if explicit_just is not None and total + explicit_just > 1.0 + 1e-9:
                raise DeckUsageError("判定比例总和不能超过 100%（great / just）。")
            if total > 1.0 + 1e-9:
                raise DeckUsageError("判定比例总和不能超过 100%。")
            play.setdefault("justFraction", max(0.0, 1.0 - total))
        else:
            if explicit_just is not None:
                raise DeckUsageError(
                    "Just 判定仅适用于激奏 Live / 单人 Mission；自由 Live 或挑战请使用 great / good / bad / miss。"
                )
            if total > 1.0 + 1e-9:
                raise DeckUsageError(
                    "判定比例总和不能超过 100%（great + good + bad + miss）。"
                )
            play.pop("justFraction", None)

    member_ids = set(_catalog_map(catalog, "_memberCards").keys())
    support_ids = set(_catalog_map(catalog, "_supportCards").keys())
    for key in ("includeMembers", "excludeMembers"):
        for value in constraints.get(key) or []:
            if member_ids and value not in member_ids:
                raise DeckUsageError(f"成员卡 {value} 不在当前数据集中。")
    for key in ("includeSnaps", "excludeSnaps"):
        for value in constraints.get(key) or []:
            if support_ids and value not in support_ids:
                raise DeckUsageError(f"支援卡 {value} 不在当前数据集中。")
    leader = constraints.get("leader")
    if isinstance(leader, int) and member_ids and leader not in member_ids:
        raise DeckUsageError(f"成员卡 {leader} 不在当前数据集中。")
    if constraints.get("noSnaps") and constraints.get("includeSnaps"):
        raise DeckUsageError("「无支援」不能和固定支援卡同时使用。")
    for include_key, exclude_key in (
        ("includeMembers", "excludeMembers"),
        ("includeSnaps", "excludeSnaps"),
    ):
        overlap = set(constraints.get(include_key) or []) & set(
            constraints.get(exclude_key) or []
        )
        if overlap:
            raise DeckUsageError(
                f"同一张卡不能同时固定和排除：{', '.join(str(value) for value in sorted(overlap))}"
            )

    goal_payload: dict[str, Any] = {
        "kind": kind,
        "consumption": consumption,
        "k": 5,
        "timeLimitMs": max(1_000, min(120_000, int(time_limit))),
        "vipRank": max(1, min(100, int(vip_rank or 1))),
        "aggregation": aggregation,
    }
    if metric:
        goal_payload["metric"] = metric
    if play:
        goal_payload["play"] = play
    for key in (
        "leader",
        "includeMembers",
        "excludeMembers",
        "includeSnaps",
        "excludeSnaps",
        "noSnaps",
    ):
        if key in constraints:
            goal_payload[key] = constraints[key]
    if challenge_row is not None:
        goal_payload["challengeMusicId"] = int(challenge_row["id"])
    if len(songs) > 1:
        goal_payload["musicIds"] = songs
        goal_payload["multiSong"] = multi_song
    if room:
        room.setdefault("mode", "battle")
        room.setdefault("players", 5)
        goal_payload["room"] = room
    if rank is not None:
        goal_payload["rank"] = max(1, min(5, rank))
    if roster_preset:
        goal_payload["rosterPreset"] = roster_preset

    if compare:
        subject = f"对比 {len(songs)} 首"
    elif resolved_songs:
        song = resolved_songs[0]
        title = pick_name(song.get("title")) or f"歌曲 {song.get('id')}"
        subject = f"{title} [{difficulty}]"
    else:
        subject = "综合力"

    return {
        "region": region,
        "eventId": event_id or 0,
        "songId": songs[0] if len(songs) == 1 else 0,
        "difficulty": difficulty,
        "goal": goal_payload,
        "label": goal_label(kind, metric),
        "subject": subject,
        "compare": compare,
    }


def _finite_number(value: Any) -> int | float | None:
    """Return a bounded finite int/float, or None for invalid/huge values."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, int):
        return value if -(2**63) <= value <= 2**63 - 1 else None
    return value if math.isfinite(value) else None


def _format_int(value: Any) -> str:
    number = _finite_number(value)
    if number is None:
        return "-"
    if isinstance(number, int):
        return f"{number:,}"
    return f"{number:,.0f}"


def _format_number(value: Any) -> str:
    number = _finite_number(value)
    if number is None:
        return "-"
    if isinstance(number, int):
        return f"{number:,}"
    if abs(number) < 1e15 and abs(number - round(number)) < 0.05:
        return f"{round(number):,}"
    return f"{number:,.1f}"


def _num(value: Any) -> float | None:
    try:
        number = float(str(value).replace(",", "").replace("−", "-"))
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _behind_text(best_value: Any, value: Any) -> str:
    best = _num(best_value)
    current = _num(value)
    if best is None or current is None:
        return ""
    behind = best - current
    if behind <= 0:
        return ""
    decimals = 1 if ("." in str(best_value) or "." in str(value)) else 0
    return f"−{behind:,.{decimals}f}"


def _safe_color(value: Any, fallback: str = "#0072c2") -> str:
    return value if isinstance(value, str) and _COLOR_RE.match(value) else fallback


def _asset_prefix(region: str, script: str = "simplified") -> str:
    if region == "tw":
        return "zh-Hans" if script == "simplified" else "zh-Hant"
    profile = REGIONS.get(region)
    if profile is None:
        return "zh-Hans"
    if profile.asset_prefix:
        return f"{profile.asset_prefix}/{profile.asset_language}"
    return profile.asset_language


def _asset_url(
    asset_base: str, region: str, kind: str, card_id: Any, script: str = "simplified"
) -> str | None:
    if not isinstance(card_id, int) or card_id <= 0:
        return None
    base = (asset_base or "https://assets.bdon.moe").rstrip("/")
    prefix = _asset_prefix(region, script)
    if kind == "member":
        return f"{base}/{prefix}/MemberCard/{card_id}/member_thumbnail/member_thumbnail.webp"
    return f"{base}/{prefix}/SupportCard/{card_id}/snap_thumbnail/snap_thumbnail.webp"


def _asset_alternate(
    asset_base: str, region: str, kind: str, card_id: Any, script: str = "simplified"
) -> str | None:
    if region != "tw" or not isinstance(card_id, int) or card_id <= 0:
        return None
    base = (asset_base or "https://assets.bdon.moe").rstrip("/")
    other = "zh-Hant" if script == "simplified" else "zh-Hans"
    if kind == "member":
        return f"{base}/{other}/MemberCard/{card_id}/member_thumbnail/member_thumbnail.webp"
    return f"{base}/{other}/SupportCard/{card_id}/snap_thumbnail/snap_thumbnail.webp"


def _jacket_url(
    asset_base: str, region: str, asset_name: Any, script: str = "simplified"
) -> tuple[str | None, str | None]:
    if not isinstance(asset_name, str):
        return None, None
    name = asset_name.strip().strip("/")
    if not name or "/" in name or "\\" in name or ".." in name:
        return None, None
    base = (asset_base or "https://assets.bdon.moe").rstrip("/")
    prefix = _asset_prefix(region, script)
    safe = quote(name, safe="")
    webp = f"{base}/{prefix}/Image/Jacket/{safe}/{safe}.webp"
    fallback = None
    if region == "tw":
        other = "zh-Hant" if script == "simplified" else "zh-Hans"
        fallback = f"{base}/{other}/Image/Jacket/{safe}/{safe}.webp"
    return webp, fallback


def _card_meta(cards: dict[str, Any], kind: str, card_id: Any) -> dict[str, Any]:
    if not isinstance(card_id, int):
        return {}
    cards = _as_dict(cards)
    bucket = _as_dict(cards.get("members" if kind == "member" else "supports"))
    value = bucket.get(str(card_id)) or bucket.get(card_id)
    return value if isinstance(value, dict) else {}


def _member_view(
    catalog: dict[str, Any],
    card_id: Any,
    leader: bool,
    cards: dict[str, Any],
    region: str,
    asset_base: str,
    script: str,
) -> dict[str, Any]:
    card = _catalog_item(catalog, "_memberCards", card_id)
    character = _catalog_item(catalog, "_characters", card.get("characterId"))
    meta = _card_meta(cards, "member", card_id)
    level = meta.get("level") if isinstance(meta.get("level"), int) else None
    rank = meta.get("rank") if isinstance(meta.get("rank"), int) else None
    skill = (
        meta.get("liveSkillLevel")
        if isinstance(meta.get("liveSkillLevel"), int)
        else None
    )
    awake = meta.get("awakeCount") if isinstance(meta.get("awakeCount"), int) else None
    parts = []
    if level is not None:
        parts.append(f"Lv.{level}")
    if rank is not None:
        parts.append(f"R{rank}")
    if skill is not None:
        parts.append(f"Sk{skill}")
    name = pick_name(character.get("name")) or f"卡 {card_id}"
    card_type = card.get("cardType") if isinstance(card.get("cardType"), int) else None
    rarity = card.get("rarity") if isinstance(card.get("rarity"), int) else None
    display_id = card.get("displayId") or card_id
    return {
        "id": card_id,
        "displayId": display_id,
        "name": name,
        "initial": (name[:1] or "?"),
        "shortName": pick_name(character.get("shortName")) or name,
        "subtitle": "",
        "typeIcon": attribute_icon(card_type) if card_type is not None else "",
        "typeLabel": (
            (ATTRIBUTES.get(card_type) or ("",))[0] if card_type is not None else ""
        ),
        "typeColor": (
            (ATTRIBUTES.get(card_type) or ("", "", ""))[2]
            if card_type is not None
            else ""
        ),
        "rarity": rarity,
        "rarityIcon": rarity_icon("card", rarity) if rarity is not None else "",
        "rarityLabel": (
            (MEMBER_RARITIES.get(rarity) or ("",))[0] if rarity is not None else ""
        ),
        "frameIcon": (
            frame_icon("card", "portrait", rarity) if rarity is not None else ""
        ),
        "meta": " · ".join(parts) or f"#{display_id}",
        "level": level,
        "rank": rank,
        "rankIcon": rank_icon("card", rank) if rank is not None else "",
        "skill": skill,
        "awake": awake,
        "color": character.get("color"),
        "art": _asset_url(asset_base, region, "member", card_id, script),
        "artFallback": _asset_alternate(asset_base, region, "member", card_id, script),
        "leader": leader,
    }


def _snap_view(
    catalog: dict[str, Any],
    card_id: Any,
    cards: dict[str, Any],
    region: str,
    asset_base: str,
    script: str,
) -> dict[str, Any]:
    if not isinstance(card_id, int):
        return {"id": None, "name": "无支援", "meta": "", "color": None, "art": None}
    card = _catalog_item(catalog, "_supportCards", card_id)
    character_ids = [
        value for value in _as_list(card.get("characterIds")) if isinstance(value, int)
    ]
    names = []
    for character_id in character_ids[:2]:
        character = _catalog_item(catalog, "_characters", character_id)
        name = pick_name(character.get("name"))
        if name:
            names.append(name)
    color = None
    if character_ids:
        color = _catalog_item(catalog, "_characters", character_ids[0]).get("color")
    meta = _card_meta(cards, "support", card_id)
    level = meta.get("level") if isinstance(meta.get("level"), int) else None
    rank = meta.get("rank") if isinstance(meta.get("rank"), int) else None
    skill = None
    for skill_key in ("supportSkillLevel", "skillLevel", "liveSkillLevel"):
        if isinstance(meta.get(skill_key), int):
            skill = meta[skill_key]
            break
    parts = []
    if level is not None:
        parts.append(f"Lv.{level}")
    if rank is not None:
        parts.append(f"R{rank}")
    if skill is not None:
        parts.append(f"Sk{skill}")
    card_type = card.get("cardType") if isinstance(card.get("cardType"), int) else None
    rarity = card.get("rarity") if isinstance(card.get("rarity"), int) else None
    display_id = card.get("displayId") or card_id
    return {
        "id": card_id,
        "displayId": display_id,
        "name": " / ".join(names) or f"支援 {card_id}",
        "typeIcon": attribute_icon(card_type) if card_type is not None else "",
        "typeLabel": (
            (ATTRIBUTES.get(card_type) or ("",))[0] if card_type is not None else ""
        ),
        "typeColor": (
            (ATTRIBUTES.get(card_type) or ("", "", ""))[2]
            if card_type is not None
            else ""
        ),
        "rarity": rarity,
        "rarityIcon": rarity_icon("support", rarity) if rarity is not None else "",
        "rarityLabel": (
            (SUPPORT_RARITIES.get(rarity) or ("",))[0] if rarity is not None else ""
        ),
        "frameIcon": (
            frame_icon("support", "wide", rarity) if rarity is not None else ""
        ),
        "meta": " · ".join(parts) or f"#{display_id}",
        "level": level,
        "rank": rank,
        "rankIcon": rank_icon("support", rank) if rank is not None else "",
        "skill": skill,
        "color": color,
        "art": _asset_url(asset_base, region, "support", card_id, script),
        "artFallback": _asset_alternate(asset_base, region, "support", card_id, script),
    }


def deck_early_text(data: dict[str, Any]) -> str | None:
    status = str(data.get("status") or "")
    if status in {"queued", "running"}:
        return "还在组卡，完成后会自动发送结果。"
    if status == "unavailable":
        return "组卡服务暂不可用，请稍后重试。"
    if status == "failed":
        return "这次组卡失败了，请重新组卡；仍失败可缩短计算时间或减少限制。"
    envelope = data.get("result")
    if not isinstance(envelope, dict):
        return "暂时没有组卡结果，请稍后查询或重新组卡。"
    inner = envelope.get("result")
    if envelope.get("status") != "ok" or not isinstance(inner, dict):
        if envelope.get("missing"):
            return "存档数据不完整，请重新上传 MoeNotes 存档后再组卡。"
        return "未能生成队伍，请调整组卡条件后重试。"
    return None


def _metric_value_text(value: Any, metric_kind: str | None) -> str:
    number = _finite_number(value)
    if number is None:
        return "-"
    if metric_kind in {"eventPoints", "challengePoints", "eventItems"}:
        if isinstance(number, int):
            return f"{number:,}"
        text = f"{number:,.2f}".rstrip("0").rstrip(".")
        return text or "0"
    if isinstance(number, int):
        return f"{number:,}"
    return f"{number:,.0f}"


def _interval_endpoint(value: Any) -> float | None:
    number = _finite_number(value)
    if number is not None:
        return float(number)
    if isinstance(value, dict):
        numerator = coerce_float(value.get("numerator"), math.nan)
        denominator = coerce_float(value.get("denominator"), math.nan)
        if not math.isfinite(numerator) or not math.isfinite(denominator) or denominator == 0:
            return None
        result = numerator / denominator
        return result if math.isfinite(result) else None
    return None


def _interval_text(interval: Any, metric_kind: str | None) -> str:
    if not isinstance(interval, dict):
        return ""
    lower = _interval_endpoint(interval.get("lower"))
    upper = _interval_endpoint(interval.get("upper"))
    if lower is None or upper is None:
        return ""
    span = upper - lower
    if not math.isfinite(span) or span < 0.5:
        return ""
    return f"{_metric_value_text(lower, metric_kind)} – {_metric_value_text(upper, metric_kind)}"


def _percent_text(value: Any) -> str:
    number = _finite_number(value)
    if number is None:
        return ""
    scaled = number * 100
    if not math.isfinite(scaled):
        return ""
    percent = round(scaled, 2)
    if not math.isfinite(percent):
        return ""
    return f"{percent:g}%"


def _play_texts(play: Any, venue: str) -> tuple[str, str]:
    if not isinstance(play, dict):
        return "", ""
    summary = ""
    judged = play.get("judged")
    misses = play.get("misses")
    if isinstance(judged, int) and isinstance(misses, int):
        summary = f"指定演奏：{judged} 个判定音符 · {misses} 个 Miss"
    parts: list[str] = []
    miss_every = play.get("missEvery")
    if isinstance(miss_every, int) and miss_every > 0:
        parts.append(f"每 {miss_every} 个判定音符 Miss")
    elif play.get("kind") == "pattern" and miss_every == 0:
        parts.append("无 Miss")
    frame_rate = play.get("frameRate")
    if isinstance(frame_rate, int) and frame_rate != 60:
        parts.append(f"帧率 {frame_rate} Hz")
    timing = play.get("cumulativeTiming")
    if timing in {"best", "worst"}:
        parts.append("累计时序 最佳" if timing == "best" else "累计时序 最差")
    great = play.get("greatFraction")
    if isinstance(great, (int, float)) and great > 0:
        parts.append(f"Great {_percent_text(great)}")
    good = play.get("goodFraction")
    if isinstance(good, (int, float)) and good > 0:
        parts.append(f"Good {_percent_text(good)}")
    bad = play.get("badFraction")
    if isinstance(bad, (int, float)) and bad > 0:
        parts.append(f"Bad {_percent_text(bad)}")
    miss = play.get("missFraction")
    if isinstance(miss, (int, float)) and miss > 0:
        parts.append(f"Miss {_percent_text(miss)}")
    if venue in {"battleLive", "missionLive", "arenaLive"}:
        just = play.get("justFraction")
        if isinstance(just, (int, float)) and just < 0.999:
            parts.append(f"Just {_percent_text(just)}")
    note = f"演奏条件：{' · '.join(parts)}" if parts else ""
    return summary, note


def _reward_texts(inner: dict[str, Any]) -> tuple[str, str]:
    levels = inner.get("levels")
    if not isinstance(levels, list) or not levels or not isinstance(levels[0], list):
        return "", ""
    labels = {"eventPoints": "PT", "challengePoints": "CP", "eventItems": "徽章"}
    first = [term for term in levels[0] if isinstance(term, dict)]
    if not first:
        return "", ""
    base_weight = coerce_float(first[0].get("weight") or 1, 1.0)
    if base_weight <= 0:
        base_weight = 1.0
    terms = []
    for term in first:
        label = labels.get(str(term.get("kind")), str(term.get("kind") or "收益"))
        rate = coerce_float(term.get("weight") or 1, 1.0) / base_weight
        if not math.isfinite(rate) or rate <= 0:
            rate = 1.0
        terms.append(f"{label} ×{rate:g}")
    formula = f"排序依据：{' + '.join(terms)}" if len(terms) > 1 or first[0].get("weight") != base_weight else ""
    ties = []
    for level in levels[1:]:
        if isinstance(level, list):
            kinds = [
                labels.get(str(term.get("kind")), str(term.get("kind") or ""))
                for term in level
                if isinstance(term, dict)
            ]
            if kinds:
                ties.append(" + ".join(kinds))
    tie_text = f"同分再比：{' → '.join(ties)}" if ties else ""
    return formula, tie_text


def _order_names(order: Any, catalog: dict[str, Any]) -> str:
    if not isinstance(order, list):
        return ""
    names: list[str] = []
    for card_id in order:
        card = _catalog_item(catalog, "_memberCards", card_id)
        character = _catalog_item(catalog, "_characters", card.get("characterId"))
        names.append(pick_name(character.get("name")) or f"#{card_id}")
    return " → ".join(names)


def build_deck_view(
    data: dict[str, Any],
    catalog: dict[str, Any],
    *,
    default_region: str = "tw",
    asset_base: str = "https://assets.bdon.moe",
    script: str = "simplified",
) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise DeckUsageError("组卡结果无效，请重新组卡。")
    envelope = _as_dict(data.get("result"))
    inner = _as_dict(envelope.get("result"))
    if not envelope or not inner:
        raise DeckUsageError("组卡结果无效，请重新组卡。")
    region = str(data.get("region") or default_region)
    cards = _as_dict(inner.get("cards"))
    song_id = data.get("songId")
    event_id = data.get("eventId") or 0
    music = _catalog_item(catalog, "_musics", song_id) if song_id else {}
    title = pick_name(music.get("title")) or (
        f"歌曲 {song_id}" if song_id else "综合力组卡"
    )
    difficulty = str(data.get("difficulty") or "expert").lower()
    band_ids = _as_list(music.get("bandIds"))
    band = {}
    if band_ids:
        band = _catalog_item(catalog, "_bands", band_ids[0])
    band_name = pick_name(band.get("name"))
    band_color = _safe_color(band.get("mainColor"), "#0072c2") if band else ""
    goal = _as_dict(data.get("goal"))
    request_goal_kind = str(goal.get("kind") or "")
    venue = str(inner.get("goalKind") or "")
    goal_kind = request_goal_kind or venue
    metric_kind = _as_dict(inner.get("metric")).get("kind")
    if not metric_kind and goal_kind == "power":
        metric_kind = "power"
    metric_kind = str(metric_kind or "score")
    is_power = goal_kind == "power" or venue == "power" or metric_kind == "power"
    deterministic = (
        venue in {"skip", "power"}
        or goal_kind in {"skipScore", "eventPointsSkip", "challengeSkip", "power"}
        or metric_kind == "power"
    )
    metric_label = (
        "综合力"
        if is_power
        else {
            "eventPoints": "PT",
            "eventItems": "徽章",
            "challengePoints": "CP",
            "score": "得分",
        }.get(metric_kind, "收益")
    )
    aggregation = str(inner.get("aggregation") or goal.get("aggregation") or "expected")
    aggregation_label = "理论最高" if aggregation == "maximum" else "平均表现"
    if is_power:
        value_label = "综合力"
    elif deterministic:
        value_label = {
            "eventPoints": "每局 PT",
            "eventItems": "每局徽章",
            "challengePoints": "每局新增 CP",
            "score": "分数",
        }.get(metric_kind, "分数")
    elif aggregation == "maximum":
        value_label = {
            "eventPoints": "最佳顺序平均 PT",
            "eventItems": "最佳顺序平均徽章",
            "challengePoints": "最佳顺序平均新增 CP",
            "score": "最佳顺序平均分数",
        }.get(metric_kind, "最佳顺序平均分数")
    else:
        value_label = {
            "eventPoints": "每局期望 PT",
            "eventItems": "每局期望徽章",
            "challengePoints": "每局期望新增 CP",
            "score": "期望分数",
        }.get(metric_kind, "期望分数")

    goal_text = goal_label(goal_kind, metric_kind)
    if goal_text == goal_kind:
        goal_text = {
            "freeLive": "自由 Live",
            "battleLive": "激奏 Live 得分",
            "missionLive": "单人 Mission",
            "challengeLive": "挑战曲冲榜",
            "skip": "Skip",
            "power": "综合力",
        }.get(venue, goal_text)
    music_ids = goal.get("musicIds") if isinstance(goal.get("musicIds"), list) else []
    compare = len(music_ids) > 1 and not song_id
    if compare:
        title = f"对比 {len(music_ids)} 首"
    consumption = goal.get("consumption") if isinstance(goal.get("consumption"), int) else 0
    if goal_kind == "challengeSkip" or (
        goal_kind == "challenge" and metric_kind in {"eventPoints", "eventItems"}
    ):
        consumption_text = f"{consumption} CP"
    elif consumption:
        consumption_text = f"{consumption} 加成"
    else:
        consumption_text = ""

    room = goal.get("room") if isinstance(goal.get("room"), dict) else {}
    room_label = ""
    if room.get("mode") == "solo":
        room_label = "单人 Live"
    elif room:
        players = room.get("players")
        room_label = f"多人 Live {players} 人" if isinstance(players, int) else "多人 Live"
    settings = [
        part
        for part in (
            f"技能顺序 {aggregation_label}",
            room_label,
            consumption_text,
            "所持顶配（满级/满觉/满破）"
            if goal.get("rosterPreset") == "ownedMax" or inner.get("rosterPreset") == "ownedMax"
            else "",
        )
        if part
    ]

    if is_power:
        mode_label = "综合力组卡"
    elif compare:
        mode_label = "多曲对比"
    elif venue == "skip" or goal_kind in {"skipScore", "eventPointsSkip", "challengeSkip"}:
        mode_label = "Skip 组卡"
    elif venue == "challengeLive" or goal_kind in {"challenge", "challengePoints", "challengeSkip"}:
        mode_label = "挑战 Live 组卡"
    elif venue == "battleLive" or goal_kind == "battle":
        mode_label = "激奏 Live 组卡"
    elif venue == "missionLive" or goal_kind == "mission":
        mode_label = "单人 Mission 组卡"
    elif event_id:
        mode_label = f"活动 #{event_id} 组卡"
    else:
        mode_label = "歌曲组卡"

    play_summary, play_note = _play_texts(inner.get("play"), venue)
    reward_formula, reward_tie = _reward_texts(inner)

    teams: list[dict[str, Any]] = []
    raw_layouts: list[tuple[list[Any], list[Any]]] = []
    for team in _as_list(inner.get("teams"))[:5]:
        if not isinstance(team, dict):
            continue
        leader = _as_dict(team.get("leader")).get("member")
        layout = _as_dict(team.get("layout"))
        member_ids = _as_list(layout.get("members")) or _as_list(team.get("members"))
        snap_ids = _as_list(layout.get("snaps")) or _as_list(team.get("snaps"))
        raw_layouts.append((list(member_ids[:5]), list(snap_ids[:5])))
        members = [
            _member_view(
                catalog, card_id, card_id == leader, cards, region, asset_base, script
            )
            for card_id in member_ids[:5]
        ]
        snaps = [
            _snap_view(catalog, card_id, cards, region, asset_base, script)
            for card_id in snap_ids[:5]
        ]
        while len(snaps) < len(members):
            snaps.append({"id": None, "name": "无支援", "meta": "", "color": None, "art": None})
        team_view: dict[str, Any] = {
            "rank": team.get("rank"),
            "rankText": f"#{team.get('rank')}" if isinstance(team.get("rank"), int) else "—",
            "rankBadge": (
                f"#{team.get('rank')}"
                if team.get("rankCertified") is True
                else f"候选#{team.get('rank')}"
            ),
            "power": team.get("power"),
            "powerText": _format_int(team.get("power")),
            "scoreText": _format_int(team.get("score"))
            if team.get("score") is not None
            else "-",
            "payoffText": _format_number(team.get("payoff"))
            if team.get("payoff") is not None
            else "-",
            "bonusText": f"{_format_number(team.get('bonusPercent'))}%"
            if team.get("bonusPercent") is not None
            else "-",
            "certified": team.get("rankCertified") is True,
            "members": members,
            "snaps": snaps,
            "slots": list(zip(members, snaps)),
            "songLabel": "",
            "intervalText": "",
            "changedCount": 0,
            "changedText": "",
            "bestOrderText": "",
            "orderSummary": "",
            "orderRows": [],
            "aggregateRows": [],
            "rewardBreakdownText": "",
        }
        if is_power:
            team_view["metricText"] = team_view["powerText"]
        elif (
            metric_kind in {"eventPoints", "eventItems", "challengePoints"}
            and team_view["payoffText"] != "-"
        ):
            team_view["metricText"] = team_view["payoffText"]
        else:
            team_view["metricText"] = team_view["scoreText"]
        interval = team.get("payoffInterval") if metric_kind != "score" else team.get("interval")
        team_view["intervalText"] = _interval_text(interval, metric_kind)
        team_song = team.get("song") if isinstance(team.get("song"), dict) else None
        if team_song:
            song_meta = _catalog_item(catalog, "_musics", team_song.get("musicId"))
            song_title = pick_name(song_meta.get("title")) or f"歌曲 {team_song.get('musicId')}"
            team_difficulty = str(team_song.get("difficulty") or "").upper()
            team_view["songLabel"] = (
                f"{song_title} · {team_difficulty}" if team_difficulty else song_title
            )
        best_order = team.get("bestOrder")
        if isinstance(best_order, dict) and best_order.get("order"):
            order_text = _order_names(best_order.get("order"), catalog)
            score_text = _format_int(best_order.get("score"))
            team_view["bestOrderText"] = (
                f"{order_text}（{score_text}）" if order_text else ""
            )
        orders = team.get("orders")
        if isinstance(orders, dict):
            rows = []
            for key, label in (("min", "最低"), ("median", "中位"), ("max", "最高")):
                stat = orders.get(key)
                if not isinstance(stat, dict):
                    continue
                order_text = _order_names(stat.get("order"), catalog)
                rows.append(
                    {
                        "key": key,
                        "label": label,
                        "scoreText": _format_int(stat.get("score")),
                        "orderText": order_text,
                    }
                )
            if rows:
                team_view["orderRows"] = rows
                count = orders.get("count")
                team_view["orderSummary"] = (
                    f"{count} 种顺序 · 最低 {rows[0]['scoreText']} / "
                    f"中位 {rows[1]['scoreText'] if len(rows) > 1 else '-'} / "
                    f"最高 {rows[-1]['scoreText']}"
                )
        aggregate = team.get("aggregate")
        if isinstance(aggregate, dict) and isinstance(aggregate.get("songs"), list):
            rows = []
            for entry in aggregate["songs"]:
                if not isinstance(entry, dict):
                    continue
                entry_song = _as_dict(entry.get("song"))
                entry_meta = _catalog_item(catalog, "_musics", entry_song.get("musicId"))
                entry_title = pick_name(entry_meta.get("title")) or f"歌曲 {entry_song.get('musicId')}"
                rows.append(
                    {
                        "title": entry_title,
                        "difficulty": str(entry_song.get("difficulty") or "").upper(),
                        "powerText": _format_int(entry.get("power")),
                        "meanText": _format_int(entry.get("mean")),
                        "rangeText": f"{_format_int(entry.get('min'))} – {_format_int(entry.get('max'))}",
                    }
                )
            team_view["aggregateRows"] = rows
        team_levels = team.get("levels")
        if isinstance(team_levels, list) and team_levels and isinstance(team_levels[0], dict):
            terms = team_levels[0].get("terms")
            level_defs = inner.get("levels")
            if isinstance(terms, list) and isinstance(level_defs, list) and level_defs:
                labels = {"eventPoints": "PT", "challengePoints": "CP", "eventItems": "徽章"}
                parts = []
                for index, value in enumerate(terms):
                    definition = (
                        level_defs[0][index]
                        if isinstance(level_defs[0], list) and index < len(level_defs[0])
                        else {}
                    )
                    kind = str(definition.get("kind") or "收益") if isinstance(definition, dict) else "收益"
                    parts.append(f"{labels.get(kind, kind)} {_format_number(value)}")
                if len(parts) > 1:
                    team_view["rewardBreakdownText"] = "构成：" + " · ".join(parts)
        teams.append(team_view)

    top = teams[0] if teams else {}
    others = teams[1:]
    if raw_layouts:
        top_pairs = {
            (member_id, snap_id)
            for member_id, snap_id in zip(raw_layouts[0][0], raw_layouts[0][1])
        }
        for index, candidate in enumerate(others, start=1):
            if index >= len(raw_layouts):
                continue
            member_ids, snap_ids = raw_layouts[index]
            pairs = list(zip(member_ids, snap_ids))
            changed = sum(1 for pair in pairs if pair not in top_pairs)
            candidate["changedCount"] = changed
            candidate["changedText"] = f"与第 1 名有 {changed} 处不同" if changed else ""
    for candidate in others:
        candidate["behindText"] = _behind_text(top.get("metricText"), candidate.get("metricText"))

    metric_value = top.get("metricText", "-")
    power_value = top.get("powerText", "-")
    if is_power:
        power_value = ""
    top_member: dict[str, Any] = {}
    for member in top.get("members") or []:
        if member.get("leader"):
            top_member = member
            break
    if not top_member and top.get("members"):
        top_member = top["members"][0]
    accent = _safe_color(band_color or top_member.get("color"), "#0072c2")
    jacket_webp, jacket_png = _jacket_url(
        asset_base, region, (music or {}).get("jacket"), script
    )

    show_power = not is_power and any(
        team.get("powerText") not in (None, "-") for team in others
    )
    show_score = metric_label != "得分" and any(
        team.get("scoreText") not in (None, "-") for team in others
    )
    cand_columns = "44px 130px minmax(0,1fr) 92px"
    if show_power:
        cand_columns += " 170px"
    if show_score:
        cand_columns += " 170px"

    top_stats: list[tuple[str, str]] = []
    if top.get("bonusText") not in (None, "-"):
        top_stats.append(("加成", str(top.get("bonusText"))))
    if not is_power and top.get("powerText") not in (None, "-"):
        top_stats.append(("综合力", str(top.get("powerText"))))
    if metric_label != "得分" and top.get("scoreText") not in (None, "-"):
        top_stats.append(("得分", str(top.get("scoreText"))))
    if top.get("intervalText"):
        top_stats.append(("目标值区间", str(top.get("intervalText"))))

    coverage = inner.get("coverage")
    coverage_text = ""
    if isinstance(coverage, dict) and coverage.get("total"):
        coverage_text = (
            f"覆盖 {coverage.get('covered', 0)}/{coverage.get('total')} 首"
            f"（已证明 {coverage.get('proven', 0)}）"
        )
    elapsed_ms = _finite_number(inner.get("elapsedMs"))
    elapsed_text = f"{elapsed_ms / 1000:.1f}s" if elapsed_ms is not None else ""
    proven = inner.get("proven") is True
    exit_reason = str(inner.get("exitReason") or "")
    if proven:
        proof_badge = "已证明最优"
    elif exit_reason == "timeLimit":
        proof_badge = "已到时间上限 · 当前最优（未证明）"
    else:
        proof_badge = "当前最优（未证明）"
    lower_bound = _finite_number(inner.get("lowerBound"))
    upper_bound = _finite_number(inner.get("upperBound"))
    bounds_text = ""
    gap_text = ""
    if not proven and lower_bound is not None and upper_bound is not None:
        bounds_text = (
            f"当前最好 {_metric_value_text(lower_bound, metric_kind)}，"
            f"最优不超过 {_metric_value_text(upper_bound, metric_kind)}"
        )
        if lower_bound > 0 and upper_bound >= lower_bound:
            try:
                gap = (float(upper_bound) - float(lower_bound)) / float(lower_bound) * 100
            except (OverflowError, ZeroDivisionError):
                gap = math.nan
            if math.isfinite(gap) and gap >= 0:
                gap_text = f"差距 {gap:.2f}".rstrip("0").rstrip(".") + "%"
    empty_reason = {
        "timeLimit": "达到时间上限，未找到合法队伍",
        "complete": "搜索完成，没有合法队伍",
        "noLegalTeam": "没有满足条件的编成",
        "infeasible": "没有满足条件的编成",
    }.get(exit_reason, exit_reason or "没有可用的候选组合")

    dataset_sha = str((envelope.get("dataset") or {}).get("sha256") or "")[:12]
    engine_commit = str((envelope.get("engine") or {}).get("commit") or "")[:12]
    meta_parts = []
    if elapsed_text:
        meta_parts.append(f"耗时 {elapsed_text}")
    if coverage_text:
        meta_parts.append(coverage_text)
    if dataset_sha:
        meta_parts.append(f"dataset {dataset_sha}")
    if engine_commit:
        meta_parts.append(f"commit {engine_commit}")

    notes: list[dict[str, Any]] = []
    covers_all = (inner.get("account") or {}).get("coversAllOwnedCards") is not False
    if not covers_all:
        notes.append({"text": "存档未覆盖全部持有卡，结果可能偏差。", "warn": True})
    if exit_reason == "timeLimit":
        notes.append(
            {
                "text": "达到时间上限，当前结果未证明最优"
                + (f"（{bounds_text}）" if bounds_text else "")
                + "。",
                "warn": False,
            }
        )
    elif not proven and bounds_text:
        notes.append({"text": f"{bounds_text}。", "warn": False})

    return {
        "title": title,
        "subject": f"{title} [{difficulty}]" if song_id else title,
        "songSummary": f"{title} · {difficulty.upper()}" if song_id else title,
        "difficulty": difficulty if difficulty in {"easy", "normal", "hard", "expert"} else "",
        "difficultyUpper": difficulty.upper() if song_id else "LIVE",
        "eventId": event_id,
        "eventLabel": f"活动 #{event_id}" if event_id else "",
        "modeLabel": mode_label,
        "pageSub": " · ".join(p for p in (f"活动 #{event_id}" if event_id else mode_label, band_name) if p),
        "bandName": band_name,
        "bandColor": band_color or "#0072c2",
        "accent": accent,
        "jacket": jacket_webp,
        "jacketFallback": jacket_png,
        "goalKind": goal_kind,
        "venue": venue,
        "goalLabel": goal_text,
        "goalSub": (
            "5 人合计"
            if goal_text == metric_label and metric_label == "综合力"
            else ("" if goal_text == metric_label else goal_text)
        ),
        "metricLabel": metric_label,
        "valueLabel": value_label,
        "metricValue": metric_value or "-",
        "powerLabel": "综合力",
        "powerValue": power_value,
        "consumption": consumption,
        "consumptionText": consumption_text,
        "aggregationLabel": aggregation_label,
        "roomLabel": room_label,
        "settings": settings,
        "playSummary": play_summary,
        "playNote": play_note,
        "rewardFormula": reward_formula,
        "rewardTie": reward_tie,
        "teamCount": len(teams),
        "teams": teams,
        "top": top,
        "others": others,
        "topStats": top_stats,
        "showPower": show_power,
        "showScore": show_score,
        "candColumns": cand_columns,
        "proven": proven,
        "proofBadge": proof_badge,
        "boundsText": bounds_text,
        "gapText": gap_text,
        "exitReason": exit_reason,
        "emptyReason": empty_reason,
        "elapsedMs": elapsed_ms,
        "elapsedText": elapsed_text,
        "coverage": coverage,
        "coverageText": coverage_text,
        "coversAllOwnedCards": covers_all,
        "notes": notes,
        "footerMeta": " · ".join(meta_parts),
        "dt": time.strftime("%Y-%m-%d %H:%M"),
        "dataset": (envelope.get("dataset") or {}).get("sha256"),
        "commit": (envelope.get("engine") or {}).get("commit"),
        "attribution": _deck_attribution(envelope.get("attribution")),
    }


def compare_deck_with_save(
    view: dict[str, Any],
    current_deck: Any,
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Compare the Top 1 recommended deck with the user's current equipped deck."""
    top = view.get("top") if isinstance(view, dict) else None
    if not isinstance(top, dict) or not top.get("members"):
        return None
    if not current_deck:
        return None
    raw_slots = getattr(current_deck, "slots", None)
    if raw_slots is None and isinstance(current_deck, dict):
        raw_slots = current_deck.get("slots") or current_deck.get("members") or []
    current_ids: list[int] = []
    for slot in raw_slots or ():
        cid = (
            getattr(slot, "card_id", None)
            or getattr(slot, "member_card_id", None)
            if not isinstance(slot, dict)
            else slot.get("card_id") or slot.get("member_card_id") or slot.get("id")
        )
        if isinstance(cid, int) and cid > 0:
            current_ids.append(cid)
    if not current_ids:
        return None
    top_ids = [
        int(m["id"]) for m in top.get("members") or [] if isinstance(m.get("id"), int)
    ]
    current_set = set(current_ids)
    top_set = set(top_ids)
    added = [cid for cid in top_ids if cid not in current_set]
    removed = [cid for cid in current_ids if cid not in top_set]
    current_power = getattr(current_deck, "total_power", None)
    if current_power is None and isinstance(current_deck, dict):
        current_power = current_deck.get("total_power")
    top_power = _finite_number(top.get("power"))
    power_delta_text = ""
    if isinstance(current_power, int) and current_power > 0 and top_power is not None:
        try:
            delta = int(round(top_power)) - current_power
        except (OverflowError, ValueError):
            delta = None
        if delta is not None:
            sign = "+" if delta > 0 else ""
            power_delta_text = f"综合力 {sign}{delta:,}"
    if not added and not removed:
        summary = "与当前主编制成员完全一致"
    else:
        add_tags = " ".join(f"#{cid}" for cid in added[:5])
        rem_tags = " ".join(f"#{cid}" for cid in removed[:5])
        summary = f"对比当前编制需替换 {len(added)} 张（换下 {rem_tags or '-'} → 换入 {add_tags or '-'}）"
    if power_delta_text:
        summary += f" · {power_delta_text}"
    return {
        "changed_count": len(added),
        "added_ids": added,
        "removed_ids": removed,
        "power_delta_text": power_delta_text,
        "summary": summary,
    }


def format_deck_text(view: dict[str, Any]) -> str:
    prefix = f"活动 {view.get('eventId')} · " if view.get("eventId") else ""
    lines = [f"组卡结果 · {prefix}{view.get('subject')} · {view.get('goalLabel')}"]
    exit_reason = str(view.get("exitReason") or "")
    done = bool(
        view.get("proven")
        or exit_reason in {"complete", "timeLimit", "cancelled", "noSolution", "noLegalTeam", "infeasible"}
        or view.get("teams")
    )
    state = "已完成" if done else "搜索中"
    if view.get("proven"):
        state += " · 已证明最优"
    elif view.get("exitReason") == "timeLimit":
        state += " · 已到时间上限，未证明最优"
    elif view.get("teams"):
        state += " · 当前最优（未证明）"
    if view.get("elapsedText"):
        state += f" · {view['elapsedText']}"
    lines.append(f"状态：{state}")
    if view.get("settings"):
        lines.append(f"条件：{' · '.join(str(s) for s in view['settings'] if s)}")
    if view.get("boundsText"):
        bounds = view["boundsText"]
        if view.get("gapText"):
            bounds += f"（{view['gapText']}）"
        lines.append(f"边界：{bounds}")
    if view.get("consumptionText"):
        lines.append(f"消耗：{view['consumptionText']}")
    if view.get("playSummary"):
        lines.append(view["playSummary"])
    if view.get("playNote"):
        lines.append(view["playNote"])
    if view.get("rewardFormula"):
        lines.append(view["rewardFormula"])
    if view.get("rewardTie"):
        lines.append(view["rewardTie"])
    compare_info = view.get("currentDeckCompare")
    if isinstance(compare_info, dict) and compare_info.get("summary"):
        lines.append(compare_info["summary"])
    coverage = view.get("coverage")
    if isinstance(coverage, dict) and coverage.get("total"):
        lines.append(
            f"覆盖：{coverage.get('covered', 0)}/{coverage.get('total')}"
            f" 首（已证明 {coverage.get('proven', 0)} 首）"
        )
    if view.get("coversAllOwnedCards") is False:
        lines.append("注意：存档未覆盖全部持有卡，结果可能偏差。")

    teams = view.get("teams") or []
    if not teams:
        lines.append("没有找到合法队伍。")
        reason = str(view.get("emptyReason") or "").strip()
        if reason:
            lines.append(f"原因：{reason}")
    for index, team in enumerate(teams):
        parts = [
            f"{team.get('rankBadge') or team.get('rank')}. "
            f"{view.get('valueLabel') or view.get('metricLabel')} {team.get('metricText', '-')}"
        ]
        if team.get("behindText"):
            parts.append(f"差第1 {team['behindText']}")
        if view.get("metricLabel") != "综合力" and team.get("powerText") != "-":
            parts.append(f"综合力 {team.get('powerText')}")
        if view.get("metricLabel") != "得分" and team.get("scoreText") != "-":
            parts.append(f"得分 {team.get('scoreText')}")
        if team.get("bonusText") != "-":
            parts.append(f"加成 {team.get('bonusText')}")
        if team.get("intervalText"):
            parts.append(f"区间 {team.get('intervalText')}")
        if team.get("songLabel"):
            parts.append(team.get("songLabel"))
        if team.get("changedText"):
            parts.append(team.get("changedText"))
        lines.append(" · ".join(parts))
        members = team.get("members") or []
        snaps = team.get("snaps") or []
        lines.append(
            "   成员："
            + " / ".join(
                f"{member.get('name')} #{member.get('id')}"
                + (f"（{member.get('meta')}）" if member.get('meta') else "")
                + ("（队长）" if member.get("leader") else "")
                for member in members
            )
        )
        lines.append(
            "   支援："
            + " / ".join(
                f"{snap.get('name')} #{snap.get('id')}"
                + (f"（{snap.get('meta')}）" if snap.get('meta') else "")
                if snap.get("id")
                else "-"
                for snap in snaps
            )
        )
        if index == 0 and team.get("bestOrderText"):
            lines.append(f"   最佳技能发动顺序：{team.get('bestOrderText')}")
        if index == 0 and team.get("orderRows"):
            lines.append(f"   技能发动顺序：{team.get('orderSummary')}")
            for row in team.get("orderRows") or []:
                lines.append(
                    f"     {row.get('label')} {row.get('scoreText')}：{row.get('orderText')}"
                )
        if index == 0 and team.get("aggregateRows"):
            lines.append("   多曲共用编队各曲得分：")
            for row in team.get("aggregateRows") or []:
                lines.append(
                    f"     {row.get('title')} {row.get('difficulty')}：均分 {row.get('meanText')}"
                    f"（{row.get('rangeText')}）综合力 {row.get('powerText')}"
                )
        if index == 0 and team.get("rewardBreakdownText"):
            lines.append(f"   {team.get('rewardBreakdownText')}")
    lines.append(_deck_attribution(view.get("attribution")))
    return "\n".join(lines)
