"""Haneoka deck-recommendation argument parsing, view building, and text formatting."""

from __future__ import annotations

import re
import time
import unicodedata
from typing import Any
from urllib.parse import quote

from .calendar import EventSelectorError, parse_event_selector, resolve_event_selector
from .constants import (
    ATTRIBUTES,
    MEMBER_RARITIES,
    REGIONS,
    SUPPORT_RARITIES,
    UNSUPPORTED_DIFFICULTY_TEXT,
    UNSUPPORTED_DIFFICULTY_WORDS,
)
from .icons import attribute_icon, frame_icon, rank_icon, rarity_icon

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

DECK_KINDS = {
    "pt": "eventPoints",
    "点数": "eventPoints",
    "点數": "eventPoints",
    "活动pt": "eventPoints",
    "活動pt": "eventPoints",
    "eventpoints": "eventPoints",
    "徽章": "eventItems",
    "items": "eventItems",
    "item": "eventItems",
    "得分": "score",
    "score": "score",
    "自由": "score",
    "free": "score",
    "跳过": "skipScore",
    "跳過": "skipScore",
    "skip": "skipScore",
    "跳过pt": "eventPointsSkip",
    "跳過pt": "eventPointsSkip",
    "skippt": "eventPointsSkip",
    "综合力": "power",
    "綜合力": "power",
    "power": "power",
    "撃奏": "battle",
    "激奏": "battle",
    "battle": "battle",
    "mission": "mission",
    "单人": "mission",
    "單人": "mission",
    "任务": "mission",
    "任務": "mission",
    "挑战": "challenge",
    "挑戰": "challenge",
    "challenge": "challenge",
    "cp": "challengePoints",
    "挑战点": "challengePoints",
    "挑戰點": "challengePoints",
    "challengepoints": "challengePoints",
    "挑战跳过": "challengeSkip",
    "挑戰跳過": "challengeSkip",
    "challengeskip": "challengeSkip",
}

DECK_METRICS = {
    "pt": "eventPoints",
    "点数": "eventPoints",
    "点數": "eventPoints",
    "徽章": "eventItems",
    "items": "eventItems",
    "得分": "score",
    "score": "score",
    "cp": "challengePoints",
    "挑战点": "challengePoints",
    "挑戰點": "challengePoints",
}

DECK_USAGE = (
    "用法：组卡 [活动] [歌曲] [难度] [类型] [条件]\n"
    "活动：当前 / 当期 / 上期 / 下期 / 活动4 / 4（-1、+1 也可）；歌曲：ID 或标题；难度：ez/nm/hd/ex\n"
    "类型：pt（默认）/ 徽章 / 得分 / 跳过 / 跳过pt / 综合力 / 撃奏 / 单人 / 挑战 / cp / 挑战跳过\n"
    "条件：加成3 / 30s / 最高 / great5 just95 / #卡ID / -#卡ID / #s支援ID / 无支援 / 名次1 / 房间5人 / 对比 歌1 歌2\n"
    "例：组卡 当前 迷星叫 ex pt 加成3\n"
    "例：组卡 100109 ex 挑战 60s\n"
    "查歌曲：组卡歌曲 <关键词>；查活动：组卡活动"
)

DECK_KIND_LABELS = {
    "eventPoints": "活动PT",
    "eventItems": "活动徽章",
    "score": "得分",
    "skipScore": "跳过得分",
    "eventPointsSkip": "跳过PT",
    "power": "综合力",
    "battle": "撃奏得分",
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
    "battle": "撃奏 Live 得分",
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
    "deck_challenge": (
        "用法：挑战组卡 [活动] [歌曲] [难度] [条件]\n"
        "默认按挑战曲冲榜（goal.kind=challenge）；不写歌曲时，本期只有一首挑战曲会自动选中。\n"
        "例：挑战组卡 当前\n"
        "例：挑战组卡 100109 ex 60s"
    ),
    "deck_power": (
        "用法：长草组卡 [活动] [歌曲] [难度] [条件]\n"
        "默认按综合力最高组卡（goal.kind=power）；不需要歌曲。\n"
        "例：长草组卡\n"
        "例：长草组卡 无支援"
    ),
}

DECK_ACCURACY_RE = re.compile(r"^(great|good|bad|miss|just|g|j)(\d{1,3})$")
DECK_TIME_RE = re.compile(r"^(\d{1,3})(s|秒|m|分)$")
DECK_BOOST_RE = re.compile(r"^(?:加成|boost|b)(\d{1,2})$")
DECK_CP_COST_RE = re.compile(r"^(?:消耗|cp消耗)(\d{3,4})$")
DECK_CONSTRAINT_RE = re.compile(r"^(-?)#(s)?(\d+)$")
DECK_LEADER_RE = re.compile(r"^(?:队长|隊長)#?(\d+)$")
DECK_ROOM_RE = re.compile(r"^(?:房间|房間)(\d)人$")
DECK_OTHERS_RE = re.compile(r"^(?:队友|隊友)(?:均分|平均)(\d+)$")
DECK_RANK_RE = re.compile(r"^(?:名次|第)(\d)(?:名)?$")
DECK_MISS_EVERY_RE = re.compile(r"^每(\d+)miss$")
DECK_FRAME_RE = re.compile(r"^(\d{2,3})hz$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

HANEOKA_ATTRIBUTION = "Team-building algorithm from Haneoka — https://haneoka.org"


def _deck_attribution(value: Any) -> str:
    credit = str(value or "").strip()
    if HANEOKA_ATTRIBUTION in credit:
        return credit
    return f"{credit} · {HANEOKA_ATTRIBUTION}" if credit else HANEOKA_ATTRIBUTION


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


def index_catalog(data: dict[str, Any]) -> dict[str, Any]:
    """Attaches fast integer-ID lookup maps to a worker catalog payload."""
    if not isinstance(data, dict):
        return {}

    def index(key: str) -> dict[int, dict[str, Any]]:
        result: dict[int, dict[str, Any]] = {}
        for row in data.get(key) or []:
            if isinstance(row, dict) and isinstance(row.get("id"), int):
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
            catalog.get("events") or [], "当期", timezone_name=REGIONS[region].timezone
        )
    except EventSelectorError:
        return None


def resolve_event(
    catalog: dict[str, Any], value: Any, region: str,
    *, event_calendar: list[Any] | None = None,
) -> dict[str, Any]:
    events = {
        row["id"]: row
        for row in catalog.get("events") or []
        if isinstance(row, dict) and type(row.get("id")) is int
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
    songs = list((catalog.get("_musics") or {}).values())
    if keyword.isdigit():
        exact = (catalog.get("_musics") or {}).get(int(keyword))
        return [exact] if exact else []
    matched = [
        song
        for song in songs
        if keyword in _song_text(song) or keyword in pick_name(song.get("title")).lower()
    ]
    matched.sort(key=lambda song: int(song.get("id") or 0))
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
    if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
        song = (catalog.get("_musics") or {}).get(int(value))
        if song is None:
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
        for row in catalog.get("challengeMusics") or []
        if isinstance(row, dict) and (event_id is None or row.get("eventId") == event_id)
    ]


def challenge_label(catalog: dict[str, Any], row: dict[str, Any]) -> str:
    song = (catalog.get("_musics") or {}).get(row.get("musicId")) or {}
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
    if kind in {"battle", "mission", "challenge"} and metric in {
        "eventPoints",
        "eventItems",
        "challengePoints",
    }:
        venue = {"battle": "撃奏", "mission": "单人 Mission", "challenge": "挑战"}.get(
            kind, kind
        )
        return f"{venue} · {DECK_KIND_LABELS.get(metric, metric)}"
    return DECK_GOAL_LABELS.get(kind, kind)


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
    goal: str | None = None
    metric: str | None = None
    consumption = 0
    cp_cost: int | None = None
    time_limit = 30_000
    aggregation = "expected"
    play: dict[str, Any] = {}
    constraints: dict[str, Any] = {}
    room: dict[str, Any] | None = None
    rank: int | None = None
    multi_song = "individual"
    compare = False

    for token in tokens:
        low = token.lower()
        if low in REGIONS:
            continue
        if parse_event_selector(token) is not None:
            set_event(token)
            continue
        if low.startswith(("活动", "活動")) and low[2:].isdecimal():
            set_event(int(low[2:]))
            continue
        if low.startswith("event") and low[5:].isdecimal():
            set_event(int(low[5:]))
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
        if low in {"无支援", "無支援", "nosnap", "no-snap"}:
            constraints["noSnaps"] = True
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
            value = int(m.group(3))
            key = (
                ("excludeSnaps" if snap else "excludeMembers")
                if exclude
                else ("includeSnaps" if snap else "includeMembers")
            )
            constraints.setdefault(key, []).append(value)
            continue
        m = DECK_LEADER_RE.fullmatch(token)
        if m:
            constraints["leader"] = int(m.group(1))
            continue
        m = DECK_ROOM_RE.fullmatch(token)
        if m:
            room = {**(room or {}), "mode": "battle", "players": int(m.group(1))}
            continue
        m = DECK_OTHERS_RE.fullmatch(token)
        if m:
            room = {**(room or {}), "othersAverageScore": int(m.group(1))}
            continue
        m = DECK_RANK_RE.fullmatch(token)
        if m:
            rank = int(m.group(1))
            continue
        m = DECK_CP_COST_RE.fullmatch(low)
        if m:
            cp_cost = int(m.group(1))
            continue
        m = DECK_BOOST_RE.fullmatch(low)
        if m:
            consumption = int(m.group(1))
            continue
        m = DECK_TIME_RE.fullmatch(low)
        if m:
            value = int(m.group(1))
            time_limit = value * 1000 if m.group(2) in {"s", "秒"} else value * 60_000
            continue
        m = DECK_MISS_EVERY_RE.fullmatch(low)
        if m:
            play["missEvery"] = int(m.group(1))
            continue
        m = DECK_FRAME_RE.fullmatch(low)
        if m:
            frame = int(m.group(1))
            if frame not in {30, 60, 90, 120}:
                raise DeckUsageError("帧率只支持 30/60/90/120 Hz。")
            play["frameRate"] = frame
            continue
        m = DECK_ACCURACY_RE.fullmatch(low)
        if m:
            key = {
                "great": "greatFraction",
                "g": "greatFraction",
                "good": "goodFraction",
                "bad": "badFraction",
                "miss": "missFraction",
                "just": "justFraction",
                "j": "justFraction",
            }[m.group(1)]
            play[key] = int(m.group(2)) / 100.0
            continue
        if low in UNSUPPORTED_DIFFICULTY_WORDS:
            raise DeckUsageError(
                f"难度 {UNSUPPORTED_DIFFICULTY_WORDS[low]}：" + UNSUPPORTED_DIFFICULTY_TEXT
            )
        if low in DECK_DIFFICULTIES:
            difficulty = DECK_DIFFICULTIES[low]
            continue
        if low in DECK_METRICS:
            token_metric = DECK_METRICS[low]
            if goal == "challenge":
                if token_metric == "challengePoints":
                    raise DeckUsageError("挑战 Live 消耗 CP，不获得 CP；CP 目标请用普通 Live。")
                metric = token_metric
            elif goal == "challengeSkip":
                if token_metric != "eventPoints":
                    raise DeckUsageError("挑战 Skip 只计算活动 PT，不能改成徽章或 CP。")
            elif goal in {"challengePoints", "power"}:
                continue
            elif goal in {"battle", "mission", "score", "skipScore", "free"}:
                metric = token_metric
            else:
                goal = token_metric
            continue
        if low in DECK_KINDS:
            goal = DECK_KINDS[low]
            continue
        m = re.fullmatch(r"(\d+)(ma|master|apd|append)", low)
        if m:
            raise DeckUsageError(
                f"难度 {UNSUPPORTED_DIFFICULTY_WORDS[m.group(2)]}："
                + UNSUPPORTED_DIFFICULTY_TEXT
            )
        m = re.fullmatch(r"(\d+)(ez|nm|hd|ex|easy|normal|hard|expert)", low)
        if m:
            numbers.append(int(m.group(1)))
            difficulty = DECK_DIFFICULTIES[m.group(2)]
            continue
        if token.isdigit():
            numbers.append(int(token))
            continue
        text_tokens.append(token)

    event: dict[str, Any] | None = None
    if event_value is not None:
        event = resolve_event(catalog, event_value, region, event_calendar=event_calendar)
    event_id = int(event["id"]) if event else None

    event_ids = {
        int(item["id"])
        for item in catalog.get("events") or []
        if isinstance(item.get("id"), int)
    }
    music_ids = set((catalog.get("_musics") or {}).keys())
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
    if compare and (
        goal is None
        or goal
        in {
            "eventPoints",
            "eventItems",
            "eventPointsSkip",
            "challengePoints",
            "challengeSkip",
        }
    ):
        goal = "score"
    if compare and metric in {"eventPoints", "eventItems", "challengePoints"}:
        raise DeckUsageError("多曲对比只比较分数，不能叠加活动奖励目标。")

    # A variant command (挑战组卡 / 长草组卡) only supplies the default goal; an
    # explicit goal token from the user still wins, and multi-song comparison
    # has already forced "score" above.
    if goal is None and default_goal:
        goal = default_goal

    requires_event = goal in {
        "eventPoints",
        "eventItems",
        "eventPointsSkip",
        "challenge",
        "challengePoints",
        "challengeSkip",
    }
    if event_id is None and goal in {"challenge", "challengeSkip"} and songs:
        matches = [
            row
            for row in catalog.get("challengeMusics") or []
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
    if goal == "challengePoints" and event_id is None:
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
        total = sum(
            play.get(key, 0.0)
            for key in ("greatFraction", "goodFraction", "badFraction", "missFraction")
        )
        play.setdefault("justFraction", max(0.0, 1.0 - total))

    member_ids = set((catalog.get("_memberCards") or {}).keys())
    support_ids = set((catalog.get("_supportCards") or {}).keys())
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


def _format_int(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value:,.0f}"
    return "-"


def _format_number(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return "-"
    if abs(value - round(value)) < 0.05:
        return f"{round(value):,}"
    return f"{value:,.1f}"


def _num(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", "").replace("−", "-"))
    except (TypeError, ValueError):
        return None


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
    return {"jp": "jp/ja", "en": "en", "kr": "ko"}.get(region, "zh-Hans")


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
    png = f"{base}/{prefix}/Image/Jacket/{safe}/{safe}.png"
    return webp, png


def _card_meta(cards: dict[str, Any], kind: str, card_id: Any) -> dict[str, Any]:
    if not isinstance(card_id, int):
        return {}
    bucket = cards.get("members" if kind == "member" else "supports") or {}
    return bucket.get(str(card_id)) or bucket.get(card_id) or {}


def _member_view(
    catalog: dict[str, Any],
    card_id: Any,
    leader: bool,
    cards: dict[str, Any],
    region: str,
    asset_base: str,
    script: str,
) -> dict[str, Any]:
    card = (catalog.get("_memberCards") or {}).get(card_id) or {}
    character = (catalog.get("_characters") or {}).get(card.get("characterId")) or {}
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
    card = (catalog.get("_supportCards") or {}).get(card_id) or {}
    character_ids = [
        value for value in (card.get("characterIds") or []) if isinstance(value, int)
    ]
    names = []
    for character_id in character_ids[:2]:
        character = (catalog.get("_characters") or {}).get(character_id) or {}
        name = pick_name(character.get("name"))
        if name:
            names.append(name)
    color = None
    if character_ids:
        color = ((catalog.get("_characters") or {}).get(character_ids[0]) or {}).get("color")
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
    }


def deck_early_text(data: dict[str, Any]) -> str | None:
    status = str(data.get("status") or "")
    job_id = data.get("id")
    if status in {"queued", "running"}:
        return f"组卡任务 {job_id} 还在计算（{status}），请稍后再发「组卡结果 {job_id}」。"
    if status == "unavailable":
        return "组卡服务尚未配置（HANEOKA_WORKER_URL 为空）。"
    if status == "failed":
        return f"组卡任务 {job_id} 失败：{data.get('error') or '未知错误'}"
    envelope = data.get("result")
    if not isinstance(envelope, dict):
        return f"组卡任务 {job_id}：{status or '未知状态'}"
    inner = envelope.get("result")
    if envelope.get("status") != "ok" or not isinstance(inner, dict):
        errors = envelope.get("errors") or []
        missing = envelope.get("missing") or []
        detail = ""
        if errors and isinstance(errors[0], dict):
            detail = str(errors[0].get("message") or errors[0].get("code") or "")
        elif missing and isinstance(missing[0], dict):
            detail = f"存档缺少 {missing[0].get('path')}"
        return f"组卡失败：{detail or envelope.get('status') or '未知错误'}"
    return None


def build_deck_view(
    data: dict[str, Any],
    catalog: dict[str, Any],
    *,
    default_region: str = "tw",
    asset_base: str = "https://assets.bdon.moe",
    script: str = "simplified",
) -> dict[str, Any]:
    envelope = data["result"]
    inner = envelope["result"]
    region = str(data.get("region") or default_region)
    cards = inner.get("cards") if isinstance(inner.get("cards"), dict) else {}
    song_id = data.get("songId")
    event_id = data.get("eventId") or 0
    music = (catalog.get("_musics") or {}).get(song_id) if song_id else None
    title = pick_name((music or {}).get("title")) or (
        f"歌曲 {song_id}" if song_id else "综合力组卡"
    )
    difficulty = str(data.get("difficulty") or "expert").lower()
    band_ids = (music or {}).get("bandIds")
    band = None
    if isinstance(band_ids, list) and band_ids:
        band = (catalog.get("_bands") or {}).get(band_ids[0])
    band_name = pick_name((band or {}).get("name"))
    band_color = _safe_color((band or {}).get("mainColor"), "#0072c2") if band else ""
    metric = (inner.get("metric") or {}).get("kind")
    metric_label = {
        "eventPoints": "PT",
        "eventItems": "徽章",
        "challengePoints": "CP",
        "score": "得分",
    }.get(str(metric), "收益")
    goal = data.get("goal") if isinstance(data.get("goal"), dict) else {}
    goal_kind = str(goal.get("kind") or inner.get("goalKind") or "")
    goal_text = goal_label(goal_kind, metric)
    music_ids = goal.get("musicIds") if isinstance(goal.get("musicIds"), list) else []
    compare = len(music_ids) > 1 and not song_id
    if compare:
        title = f"对比 {len(music_ids)} 首"
    consumption = goal.get("consumption") if isinstance(goal.get("consumption"), int) else 0
    if goal_kind == "challengeSkip" or (
        goal_kind == "challenge" and metric in {"eventPoints", "eventItems"}
    ):
        consumption_text = f"{consumption} CP"
    elif consumption:
        consumption_text = f"{consumption} 加成"
    else:
        consumption_text = ""

    aggregation = str(inner.get("aggregation") or goal.get("aggregation") or "expected")
    aggregation_label = "最高" if aggregation == "maximum" else "平均"
    room = goal.get("room") if isinstance(goal.get("room"), dict) else {}
    room_label = ""
    if room.get("mode") == "solo":
        room_label = "单人 Live"
    elif room:
        players = room.get("players")
        room_label = f"多人 Live {players} 人" if isinstance(players, int) else "多人 Live"
    settings = [
        part
        for part in (f"技能顺序 {aggregation_label}", room_label, consumption_text)
        if part
    ]

    if goal_kind == "power":
        mode_label = "综合力组卡"
    elif compare:
        mode_label = "多曲对比"
    elif event_id:
        mode_label = f"活动 #{event_id} 组卡"
    elif goal_kind in {"challenge", "challengePoints", "challengeSkip"}:
        mode_label = "挑战 Live 组卡"
    elif goal_kind == "battle":
        mode_label = "撃奏 Live 组卡"
    elif goal_kind == "mission":
        mode_label = "单人 Mission 组卡"
    else:
        mode_label = "歌曲组卡"

    teams: list[dict[str, Any]] = []
    for team in (inner.get("teams") or [])[:5]:
        if not isinstance(team, dict):
            continue
        leader = (team.get("leader") or {}).get("member")
        layout = team.get("layout") or {}
        member_ids = layout.get("members") or team.get("members") or []
        snap_ids = layout.get("snaps") or team.get("snaps") or []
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
        }
        if goal_kind == "power":
            team_view["metricText"] = team_view["powerText"]
        elif (
            metric in {"eventPoints", "eventItems", "challengePoints"}
            and team_view["payoffText"] != "-"
        ):
            team_view["metricText"] = team_view["payoffText"]
        else:
            team_view["metricText"] = team_view["scoreText"]
        teams.append(team_view)

    top = teams[0] if teams else {}
    others = teams[1:]
    for candidate in others:
        candidate["behindText"] = _behind_text(top.get("metricText"), candidate.get("metricText"))

    metric_value = top.get("metricText", "-")
    power_value = top.get("powerText", "-")
    if goal_kind == "power":
        metric_label = "综合力"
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

    show_power = metric_label != "综合力" and any(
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
    if metric_label != "综合力" and top.get("powerText") not in (None, "-"):
        top_stats.append(("综合力", str(top.get("powerText"))))
    if metric_label != "得分" and top.get("scoreText") not in (None, "-"):
        top_stats.append(("得分", str(top.get("scoreText"))))

    coverage = inner.get("coverage")
    coverage_text = ""
    if isinstance(coverage, dict) and coverage.get("total"):
        coverage_text = (
            f"覆盖 {coverage.get('covered', 0)}/{coverage.get('total')} 首"
            f"（已证明 {coverage.get('proven', 0)}）"
        )
    elapsed_ms = inner.get("elapsedMs")
    elapsed_text = f"{elapsed_ms / 1000:.1f}s" if isinstance(elapsed_ms, (int, float)) else ""
    proven = inner.get("proven") is True
    exit_reason = str(inner.get("exitReason") or "")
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
        notes.append({"text": "达到时间上限，未证明最优。", "warn": False})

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
        "goalLabel": goal_text,
        "goalSub": (
            "5 人合计"
            if goal_text == metric_label and metric_label == "综合力"
            else ("" if goal_text == metric_label else goal_text)
        ),
        "metricLabel": metric_label,
        "metricValue": metric_value or "-",
        "powerLabel": "综合力",
        "powerValue": power_value,
        "consumption": consumption,
        "consumptionText": consumption_text,
        "aggregationLabel": aggregation_label,
        "roomLabel": room_label,
        "settings": settings,
        "teamCount": len(teams),
        "teams": teams,
        "top": top,
        "others": others,
        "topStats": top_stats,
        "showPower": show_power,
        "showScore": show_score,
        "candColumns": cand_columns,
        "proven": proven,
        "proofBadge": "已证明最优" if proven else "未证明",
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


def format_deck_text(view: dict[str, Any]) -> str:
    prefix = f"活动 {view.get('eventId')} · " if view.get("eventId") else ""
    lines = [f"组卡结果 · {prefix}{view.get('subject')} · {view.get('goalLabel')}"]
    state = "已完成" if view.get("proven") or view.get("exitReason") == "complete" else "搜索中"
    if view.get("proven"):
        state += " · 已证明最优"
    elif view.get("exitReason") == "timeLimit":
        state += " · 达到时间上限，未证明最优"
    if view.get("elapsedText"):
        state += f" · {view['elapsedText']}"
    lines.append(f"状态：{state}")
    if view.get("consumptionText"):
        lines.append(f"消耗：{view['consumptionText']}")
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
    for team in teams:
        parts = [f"{team.get('rankBadge') or team.get('rank')}. 综合力 {team.get('powerText')}"]
        if team.get("scoreText") != "-":
            parts.append(f"得分 {team.get('scoreText')}")
        if team.get("payoffText") != "-":
            parts.append(f"{view.get('metricLabel')} {team.get('payoffText')}")
        if team.get("bonusText") != "-":
            parts.append(f"加成 {team.get('bonusText')}")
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
    lines.append(_deck_attribution(view.get("attribution")))
    return "\n".join(lines)
