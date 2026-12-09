"""Per-command help text.

``帮助`` renders the full guide as an image; ``<指令> help`` answers in plain
text so it works in any chat client and is cheap to read. Every command kind
has an entry here — the test suite asserts that, so a new kind cannot ship
without help.
"""

from __future__ import annotations

from .constants import KIND_COMMANDS, KIND_LABELS
from .deck import DECK_USAGE, DECK_VARIANT_USAGE

# Words that ask for a command's own help instead of running it.
HELP_ARGS: frozenset[str] = frozenset(
    {"help", "-h", "-help", "--help", "?", "？", "帮助", "說明", "说明"}
)

# Shared wording for the relative event parameters used by these commands.
EVENT_SELECTORS_HELP = "当期按区服活动时间选择：优先进行中，其次最近将开始，否则最近结束；上期/下期也可写 -1/+1。"

RANKING_SYNC_USAGE = (
    "用法：同步榜线活动（全部区服）；jp 同步榜线活动（只同步日服）。\n"
    "区服写在指令前，不接受其他参数。"
)

# kind -> help body. {prefix} is replaced with the region prefix in use.
HELP_TEXT: dict[str, str] = {
    "song": (
        "【查歌】歌曲详情或搜索结果\n"
        "用法：{prefix}查歌 [关键词 | #ID]\n"
        "不填关键词时浏览最新 20 首；填关键词时搜索全表，唯一命中直接打开详情。\n"
        "例：{prefix}查歌 迷星叫\n"
        "例：{prefix}查歌 #100001"
    ),
    "card": (
        "【查卡】成员卡详情或搜索结果\n"
        "用法：{prefix}查卡 [关键词 | #ID]\n"
        "关键词可以是卡名、角色、乐队、稀有度或卡牌 ID。\n"
        "例：{prefix}查卡 #64\n"
        "例：{prefix}查卡 高松灯"
    ),
    "support": (
        "【查支援卡】支援卡详情或搜索结果\n"
        "用法：{prefix}查支援卡 [关键词 | #ID]\n"
        "例：{prefix}查支援卡 #51"
    ),
    "stamp": (
        "【查贴纸】贴纸原图\n"
        "用法：{prefix}查贴纸 [关键词 | #ID]\n"
        "唯一命中时直接发送贴纸图片，多个命中时返回列表。\n"
        "例：{prefix}查贴纸 1"
    ),
    "comic": (
        "【查漫画】四格漫画原图\n"
        "用法：{prefix}查漫画 [关键词 | #ID]\n"
        "例：{prefix}查漫画 1"
    ),
    "chart": (
        "【查谱面】2D 谱面预览\n"
        "用法：{prefix}查谱面 歌曲名/ID [EZ|NM|HD|EX 或 1-4]（默认 EX）\n"
        "邦多利只有 EZ / NM / HD / EX 四个难度，没有 MASTER / APPEND。\n"
        "例：{prefix}查谱面 迷星叫 ex\n"
        "例：{prefix}查谱面 #15 4"
    ),
    "event": (
        "【查活动】活动详情\n"
        "用法：{prefix}查活动 [关键词 | 活动ID | 当期/上期/下期]\n"
        "不填参数相当于当期。" + EVENT_SELECTORS_HELP + "\n"
        "例：{prefix}查活动 上期\n"
        "例：{prefix}查活动 4"
    ),
    "event_list": (
        "【活动一览】全部活动列表\n"
        "用法：{prefix}活动一览\n"
        "按时间列出活动与状态。"
    ),
    "catalog": (
        "【查图鉴】数据统计与速查\n"
        "用法：{prefix}查图鉴 [子类]\n"
        "子类：歌曲 / 卡牌 / 支援卡 / 贴纸 / 漫画 / 活动 / 卡池；不填显示总览。\n"
        "例：{prefix}查图鉴 卡池"
    ),
    "gacha": (
        "【查卡池】卡池详情或搜索\n"
        "用法：{prefix}查卡池 [关键词 | #ID]\n"
        "不填关键词时打开当前卡池。\n"
        "例：{prefix}查卡池 招募"
    ),
    "gacha_sim": (
        "【模拟抽卡】按真实权重模拟招募\n"
        "用法：{prefix}模拟抽卡 [卡池关键词 | #ID] [1|10]\n"
        "抽数会累计；发送「重置抽卡」清零。\n"
        "例：{prefix}模拟抽卡 10\n"
        "例：{prefix}十连"
    ),
    "gacha_reset": (
        "【重置抽卡】清空模拟抽卡计数\n"
        "用法：{prefix}重置抽卡"
    ),
    "jacket": (
        "【查曲绘】歌曲曲绘原图\n"
        "用法：{prefix}查曲绘 歌曲名/ID\n"
        "唯一命中时直接发送曲绘原图，多个命中时返回歌曲列表。\n"
        "例：{prefix}查曲绘 迷星叫"
    ),
    "profile": (
        "【查资料】玩家综合资料卡\n"
        "用法：{prefix}查资料 [资料ID]\n"
        "不填资料 ID 时使用已绑定的存档。\n"
        "例：{prefix}查资料 21119987976"
    ),
    "profile_card_raw": (
        "【名片原图】玩家自制资料卡原图\n"
        "用法：{prefix}名片原图 [资料ID] [页码]\n"
        "例：{prefix}名片原图 21119987976 2"
    ),
    "bind_save": (
        "【绑定存档】把资料 ID 绑定到当前账号\n"
        "用法：{prefix}绑定存档 <资料ID>\n"
        "区服按 ID 自动判断；绑定只记录资料 ID 与区服，不保存存档内容。\n"
        "例：{prefix}绑定存档 21119987976"
    ),
    "unbind_save": (
        "【解绑存档】解除当前账号的绑定\n"
        "用法：{prefix}解绑存档\n"
        "同时删除云端已导入的存档快照。"
    ),
    "import_save": (
        "【导入存档】从授权页拉取并解析存档\n"
        "用法：{prefix}导入存档\n"
        "仅可在私聊操作；须由云端独立核验存档归属，平台授权不等于核验。"
    ),
    "song_progress": (
        "【查歌曲进度】打歌进度统计\n"
        "用法：{prefix}查歌曲进度\n"
        "读取已导入的存档，统计各难度通关 / FC / AP 与谱面等级明细。"
    ),
    "ranking": (
        "【查榜】活动榜线\n"
        "用法：{prefix}查榜 <活动ID | 当期/上期/下期> [名次]\n"
        "名次写法：1,10,100 / 1-10 / 1k / 1w / #1，可混用；最多 100 个，不填显示常用档位。\n"
        "图片最多 40 档，超出请指定更少的名次；图片失败改发文本，最多 100 档。\n"
        "图片默认隐藏玩家名；文本不显示玩家名。\n" + EVENT_SELECTORS_HELP + "\n"
        "例：{prefix}查榜 当期 1-10\n"
        "例：{prefix}查榜 4 1-10,20,1k"
    ),
    "ranking_history": (
        "【榜线历史】活动榜线曲线摘要\n"
        "用法：{prefix}榜线历史 <活动ID | 当期/上期/下期> [名次] [5m|1h|1d]\n"
        "名次写法同查榜；不填名次显示常用档位，不填粒度默认 1h。\n"
        "输出覆盖率、采样断档、首末点数与变化；没有历史服务时会提示改用查榜。\n"
        + EVENT_SELECTORS_HELP + "\n"
        "例：{prefix}榜线历史 上期 100 1h\n"
        "例：{prefix}榜线历史 42 1-10 5m"
    ),
    "announcements": (
        "【公告】游戏公告\n"
        "用法：{prefix}公告 [ALL|OPENING_EVENTS|BUG]\n"
        "默认 ALL。\n"
        "例：{prefix}公告 BUG"
    ),
    "event_deck": (
        "【查卡组】活动卡组\n"
        "用法：{prefix}查卡组 <活动ID | 当期/上期/下期> <玩家ID>\n"
        "玩家 ID 是资料里的 id，不是资料 ID。\n" + EVENT_SELECTORS_HELP + "\n"
        "例：{prefix}查卡组 下期 player1"
    ),
    "deck": "【组卡】Haneoka 智能组卡\n" + DECK_USAGE + "\n" + EVENT_SELECTORS_HELP,
    "deck_challenge": "【挑战组卡】默认按挑战曲冲榜\n" + DECK_VARIANT_USAGE["deck_challenge"],
    "deck_power": "【长草组卡】默认按综合力最高组卡\n" + DECK_VARIANT_USAGE["deck_power"],
    "deck_songs": (
        "【组卡歌曲】查询可用于组卡的歌曲\n"
        "用法：{prefix}组卡歌曲 [关键词]\n"
        "例：{prefix}组卡歌曲 迷星叫"
    ),
    "deck_events": (
        "【组卡活动】查询可用于组卡的活动\n"
        "用法：{prefix}组卡活动"
    ),
    "deck_result": (
        "【组卡结果】在私聊查询通过归属核验的任务\n"
        "用法：{prefix}组卡结果 <任务ID>"
    ),
    "help": (
        "【帮助】指令指南\n"
        "用法：{prefix}帮助\n"
        "发送完整指令图；「<指令> help」返回该指令的文字说明。\n"
        "例：{prefix}查榜 help"
    ),
}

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


def kinds_without_help() -> list[str]:
    """Command kinds that neither have help nor an explicit exemption."""
    from .constants import COMMAND_ALIASES

    kinds = set(COMMAND_ALIASES.values())
    return sorted(kinds - set(HELP_TEXT) - HELP_EXEMPT)


def kind_command(kind: str) -> str:
    """The canonical command word for a kind, for messages and tests."""
    return KIND_COMMANDS.get(kind, KIND_LABELS.get(kind, kind))
