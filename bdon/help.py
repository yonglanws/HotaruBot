"""Per-command help text and structured help-page data, driven by bdon/commands.py.

``帮助`` renders the complete command registry by default; ``帮助 常用`` renders
a compact quick-start guide. ``<指令> help`` answers in plain text so it works
in any chat client and is cheap to read. Every command kind has an entry here —
the test suite asserts that, so a new kind cannot ship without help.
"""

from __future__ import annotations

from typing import Any

from .commands import (
    COMMAND_ALIASES,
    EVENT_SELECTORS_HELP,
    KIND_COMMANDS,
    KIND_LABELS,
    build_help_groups,
    build_help_text_map,
)

# Words that ask for a command's own help instead of running it.
HELP_ARGS: frozenset[str] = frozenset(
    {"help", "-h", "-help", "--help", "?", "？", "帮助", "說明", "说明"}
)

RANKING_SYNC_USAGE = (
    "用法：同步榜线活动（全部区服）；jp 同步榜线活动（只同步日服）。\n"
    "区服写在指令前，不接受其他参数。"
)

# kind -> help body. {prefix} is replaced with the region prefix in use.
HELP_TEXT: dict[str, str] = build_help_text_map()

# Kinds that exist as commands but have no help entry. Empty on purpose: every
# kind must be documented. The test suite fails if this is non-empty without a
# matching HELP_TEXT entry.
HELP_EXEMPT: frozenset[str] = frozenset()


def is_help_arg(args: str) -> bool:
    """True when the argument asks for this command's help."""
    return (args or "").strip().lower() in HELP_ARGS


def help_text(kind: str, prefix: str = "") -> str | None:
    """The help body for ``kind``, or None when it has none."""
    body = HELP_TEXT.get(kind)
    if body is None:
        return None
    return body.replace("{prefix}", prefix)


def help_groups(prefix: str = "", *, full: bool = False) -> list[dict[str, Any]]:
    """Return a quick start guide, or every registry entry when ``full`` is true."""
    groups = build_help_groups(prefix=prefix)
    if full:
        return groups

    by_id = {item["id"]: item for group in groups for item in group["items"]}

    def short_item(
        command_id: str, desc: str, args: str = "", *, command: str | None = None
    ) -> dict[str, Any]:
        item = by_id[command_id]
        word = command or item["command"]
        example = f"{prefix}{word}" + (f" {args}" if args else "")
        return {
            **item,
            "command": word,
            "aliases": [],
            "desc": desc,
            "usage": item["usage"],
            "examples": [example],
            "wide": False,
        }

    binding = by_id["bind_save"]
    bind_word = "绑定" if "绑定" in binding["aliases"] else binding["command"]
    deck_word = by_id["deck"]["command"]
    return [
        {
            "title": "我的账号",
            "sub": "私聊绑定后解锁存档功能",
            "accent": "#0072C2",
            "items": [
                short_item("bind_save", "私聊配对 MoeNotes 存档并自动导入。", command=bind_word),
                short_item("profile", "查本人、uN 槽位或 @群友 资料卡。"),
                short_item("card_box", "查看本人卡牌持有与未持有缺口。", "未持有"),
                short_item("song_progress", "私聊统计各难度通关 / FC / AP 进度。"),
            ],
        },
        {
            "title": "智能组卡",
            "sub": "使用已绑定的默认账号",
            "accent": "#006D38",
            "items": [
                short_item("deck", "为歌曲推荐队伍（可加「顶配」）。", "迷星叫"),
                short_item(
                    "deck_challenge", "按当期挑战曲自动配队。", command=f"{deck_word} 挑战"
                ),
                short_item(
                    "deck_power", "组出综合力最高的队伍。", command=f"{deck_word} 综合力"
                ),
                short_item("deck_result", "查看最近一次组卡结果。"),
            ],
        },
        {
            "title": "常用查询",
            "sub": "关键词、多词筛选或 #ID 均可",
            "accent": "#4F51BE",
            "items": [
                short_item("song", "搜歌曲详情、谱面与期望实效。", "迷星叫"),
                short_item("card", "搜角色卡牌与属性星级筛选。", "高松灯"),
                short_item("ranking", "查当期活动榜线与时速曲线。"),
                short_item("personal_ranking", "查激奏舞台个人排名与周边名次。"),
            ],
        },
    ]


def kinds_without_help() -> list[str]:
    """Command kinds that neither have help nor an explicit exemption."""
    kinds = set(COMMAND_ALIASES.values())
    return sorted(kinds - set(HELP_TEXT) - HELP_EXEMPT)


def kind_command(kind: str) -> str:
    """The canonical command word for a kind, for messages and tests."""
    return KIND_COMMANDS.get(kind, KIND_LABELS.get(kind, kind))
