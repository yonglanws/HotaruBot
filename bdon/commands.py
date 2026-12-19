"""Declarative command registry (Single Source of Truth) and argument pre-parser."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CommandSpec:
    """Single source of truth for a bot command, its regex, and its help docs."""

    id: str
    kind: str
    primary: str
    aliases: tuple[str, ...] = ()
    category: str = "查询"
    label: str = ""
    usage: str = ""
    description: str = ""
    examples: tuple[str, ...] = ()
    help_body: str = ""
    requires_region_prefix: bool = False
    requires_region_prefix_words: tuple[str, ...] = ()
    requires_binding: bool = False
    supports_multi_account: bool = False
    is_art: bool = False
    is_admin_op: bool = False
    priority: int = 0
    icon: str = "•"
    wide: bool = False
    badge: str = ""
    include_in_kind_maps: bool = True

    @property
    def all_words(self) -> tuple[str, ...]:
        seen: set[str] = set()
        words: list[str] = []
        for word in (self.primary, *self.aliases):
            if word and word not in seen:
                seen.add(word)
                words.append(word)
        return tuple(words)

    def format_help(self) -> str:
        """Builds the plain-text per-command help body (with ``{prefix}`` placeholder)."""
        if self.help_body:
            return self.help_body
        title = self.label or self.primary
        lines = [f"【{self.primary}】{title}"]
        if self.usage:
            lines.append(f"用法：{self.usage}")
        if self.description:
            lines.append(self.description)
        for example in self.examples:
            lines.append(f"例：{example}")
        return "\n".join(lines)


EVENT_SELECTORS_HELP = (
    "当期按区服活动时间选择：优先进行中，其次最近将开始，否则最近结束；上期/下期也可写 -1/+1。"
)

_DECK_USAGE_TEXT = (
    "用法：{prefix}组卡 <歌曲名或ID | 挑战 | 综合力> [u1..uN] [条件]\n"
    "例：{prefix}组卡 迷星叫（可加「顶配」模拟全卡满练）\n"
    "默认主号（可用 u1..uN 指定槽位）、EX；有当期活动时按 PT，否则按得分。\n"
    "· {prefix}组卡 挑战 · 本期挑战曲\n"
    "· {prefix}组卡 综合力 · 综合力最高\n"
    "· {prefix}组卡结果 · 查看本人最近任务\n"
    "更多条件（场地/判定/时间/限制）：{prefix}组卡说明"
)


COMMAND_SPECS: tuple[CommandSpec, ...] = (
    # -- 资料查询 --------------------------------------------------------------
    CommandSpec(
        id="song",
        kind="song",
        primary="查歌",
        aliases=("查曲", "查歌曲", "歌曲", "song", "music", "看歌", "看歌曲", "查bpm"),
        category="资料查询",
        label="歌曲",
        usage="{prefix}查歌 [关键词 | #ID | 条件] [p页码]",
        description="支持空格组合筛（如属性、乐队、EX>=27）及 p2 翻页；不填关键词浏览最新 20 首。",
        examples=("{prefix}查歌 迷星叫", "{prefix}查歌 #100001"),
        help_body=(
            "【查歌】歌曲详情或搜索结果\n"
            "用法：{prefix}查歌 [关键词 | #ID | 条件] [p页码]\n"
            "不填关键词时浏览最新 20 首；支持空格多词筛选（如乐队、属性、EX>=27）与 p2 翻页，唯一命中直接打开详情（含实效与 ANVO）。\n"
            "例：{prefix}查歌 迷星叫\n"
            "例：{prefix}查歌 EX>=27"
        ),
        icon="♪",
    ),
    CommandSpec(
        id="card",
        kind="card",
        primary="查卡",
        aliases=("查牌", "查卡牌", "查卡面", "看卡", "看卡面", "卡牌列表", "cards", "card-list"),
        category="资料查询",
        label="卡牌",
        usage="{prefix}查卡 [关键词 | #ID | 条件] [p页码]",
        description="支持卡名、角色、乐队、属性、星级多词组合过滤及 p2 翻页。",
        examples=("{prefix}查卡 #64", "{prefix}查卡 高松灯 4星"),
        help_body=(
            "【查卡】成员卡详情或搜索结果\n"
            "用法：{prefix}查卡 [关键词 | #ID | 条件] [p页码]\n"
            "支持卡名、角色、乐队、属性、星级/稀有度空格组合筛选（如 MyGO 4星 红赤），结果过多可用 p2 翻页。\n"
            "例：{prefix}查卡 #64\n"
            "例：{prefix}查卡 高松灯 4星"
        ),
        icon="▣",
    ),
    CommandSpec(
        id="support",
        kind="support",
        primary="查支援卡",
        aliases=("查支援", "查snap", "看支援卡"),
        category="资料查询",
        label="支援卡",
        usage="{prefix}查支援卡 [关键词 | #ID]",
        examples=("{prefix}查支援卡 #51",),
        help_body=(
            "【查支援卡】支援卡详情或搜索结果\n"
            "用法：{prefix}查支援卡 [关键词 | #ID]\n"
            "例：{prefix}查支援卡 #51"
        ),
        icon="◆",
    ),
    CommandSpec(
        id="stamp",
        kind="stamp",
        primary="查贴纸",
        aliases=("查貼紙", "查貼圖", "查表情", "查表情包"),
        category="资料查询",
        label="贴纸",
        usage="{prefix}查贴纸 [关键词 | #ID]",
        description="唯一命中时直接发送贴纸图片，多个命中时返回列表。",
        examples=("{prefix}查贴纸 1",),
        help_body=(
            "【查贴纸】贴纸原图\n"
            "用法：{prefix}查贴纸 [关键词 | #ID]\n"
            "唯一命中时直接发送贴纸图片，多个命中时返回列表。\n"
            "例：{prefix}查贴纸 1"
        ),
        icon="☆",
    ),
    CommandSpec(
        id="comic",
        kind="comic",
        primary="查漫画",
        aliases=("查漫畫", "查四格", "查四格漫画", "查四格漫畫"),
        category="资料查询",
        label="漫画",
        usage="{prefix}查漫画 [关键词 | #ID]",
        examples=("{prefix}查漫画 1",),
        help_body=(
            "【查漫画】四格漫画原图\n"
            "用法：{prefix}查漫画 [关键词 | #ID]\n"
            "例：{prefix}查漫画 1"
        ),
        icon="▤",
    ),
    CommandSpec(
        id="event",
        kind="event",
        primary="查活动",
        aliases=("查活動", "活动", "活動", "event"),
        category="资料查询",
        label="活动",
        usage="{prefix}查活动 [关键词 | 活动ID | 当期/上期/下期]",
        description="不填参数相当于当期。" + EVENT_SELECTORS_HELP,
        examples=("{prefix}查活动 上期", "{prefix}查活动 4"),
        help_body=(
            "【查活动】活动详情\n"
            "用法：{prefix}查活动 [关键词 | 活动ID | 当期/上期/下期]\n"
            "不填参数相当于当期。" + EVENT_SELECTORS_HELP + "\n"
            "例：{prefix}查活动 上期\n"
            "例：{prefix}查活动 4"
        ),
        icon="★",
    ),
    CommandSpec(
        id="story_summary",
        kind="story_summary",
        primary="剧情总结",
        aliases=(
            "劇情總結",
            "AI剧情总结",
            "活动剧情",
            "活動劇情",
            "活动故事",
            "活動故事",
            "活动总结",
            "活動總結",
            "主线剧情",
            "主線劇情",
            "主线总结",
            "主線總結",
            "主线故事",
            "主線故事",
            "story-summary",
            "event-story",
            "main-story",
            "mainstory",
        ),
        category="资料查询",
        label="剧情总结",
        usage="{prefix}剧情总结 [活动ID | 当期/上期/下期 | 活动关键词 | 主线 [章节] | #ADV] [刷新]",
        description="AI 总结活动剧情、主线章节或单话 ADV；默认当期活动，加「刷新」重新生成。",
        examples=(
            "{prefix}剧情总结",
            "{prefix}剧情总结 上期",
            "{prefix}剧情总结 主线 1",
            "{prefix}主线剧情 1 刷新",
            "{prefix}剧情总结 #10998",
        ),
        help_body=(
            "【剧情总结】AI 剧情总结\n"
            "用法：{prefix}剧情总结 [活动ID | 当期/上期/下期 | 活动关键词 | 主线 [章节] | #ADV] [刷新]\n"
            "· 不填参数：总结当期活动全部剧情；也可写活动 ID、关键词或 当期/上期/下期\n"
            "· 写「主线」：列出主线章节；「主线 1」「第1章」「主线 迷途之星」总结指定章节\n"
            "· 写 #ADV（如 #10998）：总结单话剧情\n"
            "加「刷新」重新生成并更新缓存（AI 生成含剧透，仅供参考）。\n"
            "例：{prefix}剧情总结\n"
            "例：{prefix}剧情总结 主线 1\n"
            "例：{prefix}主线剧情 1 刷新"
        ),
        icon="◉",
    ),
    # -- 原图与谱面 ------------------------------------------------------------
    CommandSpec(
        id="jacket",
        kind="jacket",
        primary="查曲绘",
        aliases=("查曲繪", "曲绘", "曲繪"),
        category="原图与谱面",
        label="曲绘",
        usage="{prefix}查曲绘 歌曲名/ID",
        description="唯一命中时直接发送曲绘原图，多个命中时返回歌曲列表。",
        examples=("{prefix}查曲绘 迷星叫",),
        help_body=(
            "【查曲绘】歌曲曲绘原图\n"
            "用法：{prefix}查曲绘 歌曲名/ID\n"
            "唯一命中时直接发送曲绘原图，多个命中时返回歌曲列表。\n"
            "例：{prefix}查曲绘 迷星叫"
        ),
        icon="◎",
    ),
    CommandSpec(
        id="art_card",
        kind="card",
        primary="card",
        aliases=("卡面",),
        category="原图与谱面",
        label="卡牌",
        usage="{prefix}card <卡牌名 | #ID>",
        description="直接返回成员卡面原图，不渲染详情页。",
        examples=("{prefix}card 64",),
        is_art=True,
        icon="○",
        badge="原图直发",
    ),
    CommandSpec(
        id="art_support",
        kind="support",
        primary="scard",
        aliases=("支援卡面",),
        category="原图与谱面",
        label="支援卡",
        usage="{prefix}scard <支援卡名 | #ID>",
        description="直接返回支援卡原图，不渲染详情页。",
        examples=("{prefix}scard 1",),
        is_art=True,
        icon="○",
        badge="原图直发",
    ),
    CommandSpec(
        id="chart",
        kind="chart",
        primary="查谱面",
        aliases=(
            "查譜面", "查谱", "查譜", "谱面", "譜面",
            "谱面预览", "譜面預覽", "谱面查询", "譜面查詢",
            "铺面", "鋪面", "查铺面", "查鋪面",
            "铺面查询", "鋪面查詢", "铺面预览", "鋪面預覽",
        ),
        category="原图与谱面",
        label="谱面",
        usage="{prefix}查谱面 歌曲名/ID [EZ|NM|HD|EX 或 1-4]（默认 EX）",
        description="邦多利只有 EZ / NM / HD / EX 四个难度，没有 MASTER / APPEND。",
        examples=("{prefix}查谱面 迷星叫 ex", "{prefix}查谱面 #15 4"),
        help_body=(
            "【查谱面】2D 谱面预览\n"
            "用法：{prefix}查谱面 歌曲名/ID [EZ|NM|HD|EX 或 1-4]（默认 EX）\n"
            "邦多利只有 EZ / NM / HD / EX 四个难度，没有 MASTER / APPEND。\n"
            "例：{prefix}查谱面 迷星叫 ex\n"
            "例：{prefix}查谱面 #15 4"
        ),
        icon="♫",
        wide=True,
    ),
    # -- 招募与模拟 ------------------------------------------------------------
    CommandSpec(
        id="gacha",
        kind="gacha",
        primary="查卡池",
        aliases=("查轉蛋", "查转蛋", "查扭蛋", "卡池", "招募", "转蛋", "轉蛋", "gacha"),
        category="招募与模拟",
        label="卡池",
        usage="{prefix}查卡池 [关键词 | #ID]",
        description="不填关键词时打开当前卡池。",
        examples=("{prefix}查卡池 招募",),
        help_body=(
            "【查卡池】卡池详情或搜索\n"
            "用法：{prefix}查卡池 [关键词 | #ID]\n"
            "不填关键词时打开当前卡池。\n"
            "例：{prefix}查卡池 招募"
        ),
        icon="★",
    ),
    CommandSpec(
        id="gacha_sim",
        kind="gacha_sim",
        primary="模拟抽卡",
        aliases=(
            "模擬抽卡", "模拟招募", "模擬招募", "模拟十连", "模擬十連",
            "模拟单抽", "模擬單抽", "单抽", "單抽", "十连", "十連",
            "10连", "10連", "抽卡", "抽一次",
        ),
        category="招募与模拟",
        label="模拟抽卡",
        usage="{prefix}模拟抽卡 [卡池关键词 | #ID] [1|10|20|50|100|200]",
        description="按游戏概率与十连保底规则模拟抽卡（支持 1/10/20/50/100/200 连）；抽数会累计，发送「重置抽卡」清零。",
        examples=("{prefix}模拟抽卡 10", "{prefix}模拟抽卡 100", "{prefix}十连"),
        help_body=(
            "【模拟抽卡】按真实权重模拟招募\n"
            "用法：{prefix}模拟抽卡 [卡池关键词 | #ID] [1|10|20|50|100|200]\n"
            "10 连及以上自动应用十连保底；50/100/200 连展示高光 SSR/Pick Up 汇总。\n"
            "抽数会累计；发送「重置抽卡」清零。\n"
            "例：{prefix}模拟抽卡 10\n"
            "例：{prefix}模拟抽卡 100\n"
            "例：{prefix}十连"
        ),
        include_in_kind_maps=False,
        icon="☆",
    ),
    CommandSpec(
        id="gacha_reset",
        kind="gacha_reset",
        primary="重置抽卡",
        aliases=("重置抽数", "重置抽數", "重置招募", "清空抽卡", "清空抽数", "清空抽數"),
        category="招募与模拟",
        label="重置抽卡",
        usage="{prefix}重置抽卡 [卡池关键词 | #ID]",
        description="清空指定卡池（不填为当前卡池）的模拟抽卡计数。",
        examples=("{prefix}重置抽卡", "{prefix}重置抽卡 招募"),
        help_body=(
            "【重置抽卡】清空模拟抽卡计数\n"
            "用法：{prefix}重置抽卡 [卡池关键词 | #ID]\n"
            "不填卡池时清空当前卡池的累计抽数。\n"
            "例：{prefix}重置抽卡"
        ),
        include_in_kind_maps=False,
        icon="×",
    ),
    # -- 玩家资料与账号 --------------------------------------------------------
    CommandSpec(
        id="profile",
        kind="profile",
        primary="查资料",
        aliases=(
            "查資料", "查档", "查檔", "查名片", "个人资料", "個人資料",
            "查个人信息", "查個人信息", "查profile", "profile",
            "个人信息", "個人信息", "个人中心", "個人中心",
        ),
        category="玩家资料",
        label="玩家资料",
        usage="{prefix}查资料 [资料ID | u1..uN | @群友]",
        description="不填参数时使用当前区服主号；多账号可用 u1 / u2 指定槽位，群内可 @群友 查询其公开资料。",
        examples=("{prefix}查资料 21119987976", "{prefix}查资料 u2"),
        help_body=(
            "【查资料】玩家综合资料卡\n"
            "用法：{prefix}查资料 [资料ID | u1..uN | @群友]\n"
            "不填资料 ID 时使用已绑定的主号；多账号可用 u1 / u2 指定槽位，群内可 @群友 查询其公开资料（受对方隐私设置控制）。\n"
            "例：{prefix}查资料 21119987976\n"
            "例：{prefix}查资料 u2"
        ),
        supports_multi_account=True,
        icon="◉",
    ),
    CommandSpec(
        id="profile_card_raw",
        kind="profile_card_raw",
        primary="名片原图",
        aliases=("名片原圖", "资料卡图", "資料卡圖", "profilecard"),
        category="玩家资料",
        label="名片原图",
        usage="{prefix}名片原图 [资料ID | u1..uN | @群友] [页码]",
        examples=("{prefix}名片原图 21119987976 2", "{prefix}名片原图 u2 2"),
        help_body=(
            "【名片原图】玩家自制资料卡原图\n"
            "用法：{prefix}名片原图 [资料ID | u1..uN | @群友] [页码]\n"
            "例：{prefix}名片原图 21119987976 2\n"
            "例：{prefix}名片原图 u2 2"
        ),
        supports_multi_account=True,
        icon="▤",
        badge="原图直发",
    ),
    CommandSpec(
        id="bind_save",
        kind="bind_save",
        primary="绑定存档",
        aliases=("綁定存檔", "绑定", "綁定", "bind"),
        category="玩家资料",
        label="绑定存档",
        usage="私聊发送 {prefix}绑定",
        description="仅限私聊发送「绑定」获取 MoeNotes 一次性链接和六位验证码，网页选档确认后自动绑定并同步存档。不要转发链接或验证码。查看已有槽位用「绑定列表」。",
        examples=("绑定", "绑定 MoeNotes"),
        help_body=(
            "【绑定存档】私聊发链接配对并同步存档\n"
            "用法：私聊发送「绑定」（或「绑定 MoeNotes」）。\n"
            "5 分钟内打开一次性链接，在网页输入六位验证码，选择自己的存档并确认。云端自动绑定并同步存档，结果会发到原私聊。不要转发链接或验证码。\n"
            "查看已有槽位与存档状态请发送「绑定列表」；群内临时查公开资料请用「{prefix}查资料 资料ID」。"
        ),
        include_in_kind_maps=False,
        icon="▣",
    ),
    CommandSpec(
        id="unbind_save",
        kind="unbind_save",
        primary="解绑存档",
        aliases=("解綁存檔", "解绑", "解綁"),
        category="玩家资料",
        label="解绑存档",
        usage="{prefix}解绑存档 [u1..uN | 资料ID | 全部]",
        description="指定槽位或资料 ID 时仅解绑对应账号（若删主号自动递补）；不指定且有多账号时列出槽位供选择，「全部」解绑当前范围内所有绑定。",
        examples=("{prefix}解绑存档 u2", "{prefix}解绑存档 全部"),
        help_body=(
            "【解绑存档】解除当前账号的绑定\n"
            "用法：{prefix}解绑存档 [u1..uN | 资料ID | 全部]\n"
            "同时删除云端已导入的存档快照；删除主号时同区其余槽位自动递补。\n"
            "不指定槽位且有多个账号时会列出槽位供选择；发送「解绑存档 全部」才清空当前范围。"
        ),
        supports_multi_account=True,
        include_in_kind_maps=False,
        icon="▣",
    ),
    CommandSpec(
        id="list_bindings",
        kind="list_bindings",
        primary="绑定列表",
        aliases=("查看绑定", "账号列表", "帳號列表", "我的绑定", "我的綁定", "绑定一览", "綁定一覽", "bindings"),
        category="玩家资料",
        label="绑定列表",
        usage="{prefix}绑定列表",
        description="查看当前已绑定的多区服、多账号槽位（u1..uN）、主号状态与个人默认区服。",
        examples=("{prefix}绑定列表", "{prefix}jp 绑定列表"),
        help_body=(
            "【绑定列表】查看已绑定的账号槽位\n"
            "用法：{prefix}绑定列表\n"
            "显示各区服的 u1..uN 槽位、主号标记与当前默认区服。\n"
            "例：{prefix}绑定列表"
        ),
        icon="≡",
    ),
    CommandSpec(
        id="switch_binding",
        kind="switch_binding",
        primary="切换账号",
        aliases=(
            "切换绑定", "切換綁定", "切換帳號", "设为主号", "設為主號",
            "切换主号", "切換主號", "switch-binding",
        ),
        category="玩家资料",
        label="切换主号",
        usage="{prefix}切换账号 <u1..uN | 资料ID>",
        description="将指定槽位或资料 ID 设为该区服的主号（缺省查询默认读取主号）。",
        examples=("{prefix}切换账号 u2", "{prefix}jp 设为主号 u1"),
        help_body=(
            "【切换账号】切换同区服主号\n"
            "用法：{prefix}切换账号 <u1..uN | 资料ID>\n"
            "将指定槽位设为该区服的默认主账号。\n"
            "例：{prefix}切换账号 u2"
        ),
        requires_binding=True,
        supports_multi_account=True,
        icon="⇄",
    ),
    CommandSpec(
        id="default_region",
        kind="default_region",
        primary="默认区服",
        aliases=("默認區服", "默认服务器", "默認伺服器", "设置区服", "設置區服", "default-region"),
        category="玩家资料",
        label="默认区服",
        usage="{prefix}默认区服 [cn|tw|hk|jp|en|kr|清除]",
        description="查看或设置不带区服前缀时的默认区服与字体偏好（cn/tw/hk 均指向繁中服，分别显示简体/繁体）。",
        examples=("{prefix}默认区服 jp", "{prefix}默认区服 cn", "{prefix}默认区服 清除"),
        help_body=(
            "【默认区服】查看或设置个人默认区服\n"
            "用法：{prefix}默认区服 [cn|tw|hk|jp|en|kr|清除]\n"
            "不填参数查看当前设置；cn（台服简体）/ tw・hk（台服繁体）与其它区服会同时保存语言偏好。\n"
            "例：{prefix}默认区服 jp\n"
            "例：{prefix}默认区服 cn\n"
            "例：{prefix}默认区服 清除"
        ),
        icon="◎",
    ),
    CommandSpec(
        id="refresh_save",
        kind="refresh_save",
        primary="更新存档",
        aliases=("更新存檔", "刷新存档", "刷新存檔", "同步存档", "同步存檔", "refresh-save"),
        category="玩家资料",
        label="更新存档",
        usage="{prefix}更新存档 [u1..uN]",
        description="私聊检查云端存档是否有新版本，如有变更立即同步最新快照并刷新缓存。",
        examples=("{prefix}更新存档", "{prefix}更新存档 u2"),
        help_body=(
            "【更新存档】同步 MoeNotes 最新存档\n"
            "用法：{prefix}更新存档 [u1..uN]\n"
            "仅限私聊执行；检查当前或指定槽位是否有新上传的存档并立即重新导入。"
        ),
        requires_binding=True,
        supports_multi_account=True,
        icon="⇄",
    ),
    CommandSpec(
        id="privacy",
        kind="privacy",
        primary="隐私设置",
        aliases=(
            "隱私設置", "隐私", "隱私", "privacy",
            "隐藏id", "隱藏id", "显示id", "顯示id",
            "隐藏资料", "隱藏資料", "显示资料", "顯示資料",
            "隐藏sk", "隱藏sk", "显示sk", "顯示sk",
            "隐藏排行", "隱藏排行", "显示排行", "顯示排行",
            "隐藏全部", "隱藏全部", "显示全部", "顯示全部",
        ),
        category="玩家资料",
        label="隐私设置",
        usage="{prefix}隐私设置 | {prefix}隐藏id/显示id | {prefix}隐藏资料/显示资料 | {prefix}隐藏sk/显示sk",
        description="管理资料 ID 打码与他人 @ 查询限制（隐藏资料/排行/全部，或恢复显示）。",
        examples=("{prefix}隐私设置", "{prefix}隐藏id", "{prefix}隐藏资料", "{prefix}显示全部"),
        help_body=(
            "【隐私设置】个人隐私开关\n"
            "用法：{prefix}隐私设置（查看当前状态）\n"
            "开关指令：{prefix}隐藏id / {prefix}显示id · 资料卡上对资料 ID 打码\n"
            "{prefix}隐藏资料 / {prefix}显示资料 · 禁止他人通过 @ 查询你的资料卡与名片\n"
            "{prefix}隐藏sk / {prefix}显示sk（同 隐藏排行/显示排行）· 禁止他人 @ 查询你的激奏排行\n"
            "{prefix}隐藏全部 / {prefix}显示全部 · 一键开启或关闭全部限制"
        ),
        icon="◉",
    ),
    CommandSpec(
        id="song_progress",
        kind="song_progress",
        primary="查歌曲进度",
        aliases=("查歌曲進度", "歌曲进度", "歌曲進度", "打歌进度", "打歌進度", "打歌信息", "progress"),
        category="玩家资料",
        label="歌曲进度",
        usage="{prefix}查歌曲进度 [u1..uN]",
        description="读取存档并统计各难度通关 / FC / AP 与谱面等级明细；已授权但未导入时自动导入。",
        examples=("{prefix}查歌曲进度", "{prefix}查歌曲进度 u2"),
        help_body=(
            "【查歌曲进度】打歌进度统计\n"
            "用法：{prefix}查歌曲进度 [u1..uN]\n"
            "仅私聊可用；需先私聊发送「绑定」完成 MoeNotes 存档配对，查询时会自动导入当前存档，"
            "统计各难度通关 / FC / AP 与谱面等级明细。"
        ),
        requires_binding=True,
        supports_multi_account=True,
        icon="♬",
    ),
    # -- 榜线、公告与组卡 ------------------------------------------------------
    CommandSpec(
        id="ranking",
        kind="ranking",
        primary="查榜",
        aliases=(
            "榜线", "榜線", "查线", "查線", "sk线", "sk線", "skline", "ranking",
            "分数线", "分數線", "查分数线", "查分數線",
            "榜线历史", "榜線歷史", "查线历史", "查線歷史", "ranking-history",
        ),
        category="榜线与排行",
        label="活动榜线",
        usage="{prefix}查榜 [活动ID | 当期/上期/下期] [名次] [5m|1h|1d]",
        examples=("{prefix}查榜", "{prefix}查榜 1-10", "{prefix}查榜 4 1-10,20,1k", "{prefix}查榜 100 5m"),
        help_body=(
            "【查榜】活动榜线与时间轴曲线\n"
            "用法：{prefix}查榜 [活动ID | 当期/上期/下期] [名次] [5m|1h|1d]\n"
            "不填参数默认查询当期活动常用档位（{default_ranks} 档，最多 {max_ranks} 个）；也可直接接 #名次、1-10、1k、1w 或 5m/1h/1d。\n"
            "图片最多展示 40 档当前线，并在表下附带点数与时速平滑时间轴曲线（默认 1h 粒度，可写 5m / 1h / 1d 切换）。\n"
            "图片默认隐藏玩家名；渲染失败改发文本，最多 100 档。\n" + EVENT_SELECTORS_HELP + "\n"
            "例：{prefix}查榜\n"
            "例：{prefix}查榜 1-10\n"
            "例：{prefix}查榜 4 1-10,20,1k\n"
            "例：{prefix}查榜 #100 5m"
        ).replace("{default_ranks}", "34").replace("{max_ranks}", "100"),
        icon="♯",
    ),
    CommandSpec(
        id="ranking_speed",
        kind="ranking_speed",
        primary="时速",
        aliases=("時速", "sk时速", "sk時速", "查时速", "查時速"),
        category="榜线与排行",
        label="活动时速",
        usage="{prefix}时速 [活动ID | 当期/上期/下期] [名次] [5m|1h|1d]",
        description="查询当期或指定活动各档位近 1 小时增量与每小时时速，并优先展示时速变化曲线；不填参数默认查询当期常用档位。",
        examples=("{prefix}时速", "{prefix}时速 1-10", "{prefix}时速 #100 5m"),
        help_body=(
            "【时速】活动各档位时速与增量曲线\n"
            "用法：{prefix}时速 [活动ID | 当期/上期/下期] [名次] [5m|1h|1d]\n"
            "不填参数默认查询当期活动常用档位；也可直接写 1-10、#100、1k 或 5m/1h/1d。\n"
            "图表中会将时速变化曲线置顶展示，方便对比不同档位冲刺节奏。\n" + EVENT_SELECTORS_HELP + "\n"
            "例：{prefix}时速\n"
            "例：{prefix}时速 1-10\n"
            "例：{prefix}时速 #100 5m"
        ),
        icon="↑",
    ),
    CommandSpec(
        id="ranking_daily",
        kind="ranking_daily",
        primary="日速",
        aliases=("sk日速", "查日速"),
        category="榜线与排行",
        label="活动日速",
        usage="{prefix}日速 [活动ID | 当期/上期/下期] [名次]",
        description="以每日（1d）趋势粒度查询当期或指定活动各档位走势与近期增速；不填参数默认查询当期常用档位。",
        examples=("{prefix}日速", "{prefix}日速 1-10", "{prefix}日速 上期"),
        help_body=(
            "【日速】活动每日趋势与各档位增量\n"
            "用法：{prefix}日速 [活动ID | 当期/上期/下期] [名次]\n"
            "不填参数默认查询当期活动常用档位，默认使用 1d 曲线粒度。\n" + EVENT_SELECTORS_HELP + "\n"
            "例：{prefix}日速\n"
            "例：{prefix}日速 1-10\n"
            "例：{prefix}日速 上期"
        ),
        icon="◉",
    ),
    CommandSpec(
        id="song_ranking",
        kind="song_ranking",
        primary="查排位",
        aliases=("歌曲排位", "查歌曲排位", "music-ranking", "歌榜", "曲榜", "歌曲榜"),
        category="榜线与排行",
        label="歌曲排位",
        usage="{prefix}查排位 <歌曲名 | musicID>",
        description="公开歌曲分数榜单，歌曲名由本地 MasterData 选择；数字 musicID 可直接查询。按分数降序显示，同分并列并计算距第 1 名分差，图片最多展示 100 条（渲染失败回退文本），不展示玩家身份。",
        examples=("{prefix}查排位 迷星叫", "{prefix}查排位 100001"),
        help_body=(
            "【查排位】查询指定歌曲的公开分数榜单\n"
            "用法：{prefix}查排位 <歌曲名 | musicID>\n"
            "按歌曲名搜索本地 MasterData；musicID 可直接查询，名称匹配多首时会列出候选 ID。\n"
            "仅使用 ournotes-cloud；按分数降序显示，同分并列，图片优先、失败回退纯文本，最多 100 条，不展示玩家姓名。\n"
            "例：{prefix}查排位 迷星叫\n"
            "例：{prefix}查排位 100001"
        ),
        icon="♫",
    ),
    CommandSpec(
        id="challenge_ranking",
        kind="challenge_ranking",
        primary="挑战榜",
        aliases=("挑战曲榜", "挑战排位", "挑战总榜", "查挑战榜", "查挑战曲榜", "challenge-ranking"),
        category="榜线与排行",
        label="活动挑战榜",
        usage="{prefix}挑战榜 [活动ID | 当期/上期] [曲名 | #序号 | 总榜] [topN|all|分图]",
        description="默认一图四格总览展示该期全部挑战曲榜 + 挑战总榜（每榜前 10 名）；指定 #序号、曲名或「总榜」可看单榜详情（默认前 20 名，可加 top50/all 展开，最多 100 名），加「分图」可拆成多张图发送。",
        examples=("{prefix}挑战榜", "{prefix}挑战榜 7", "{prefix}挑战榜 7 #1", "{prefix}挑战榜 7 总榜", "{prefix}挑战榜 7 分图"),
        help_body=(
            "【挑战榜】活动挑战曲榜与挑战总榜（参考 MoeNotes 活动追踪器）\n"
            "用法：{prefix}挑战榜 [活动ID | 当期/上期] [曲名 | #序号 | 总榜] [topN|all|分图]\n"
            "• 不指定曲目时，默认一图总览同时展示该期全部挑战曲（通常 3 首）与挑战总榜（每榜前 10 名）；加「分图」可拆为多张单图发送。\n"
            "• 指定 #1/#2/#3、歌名或「总榜」时，展示单榜前 20 名；末尾加 top50 / all 可展开至最多 100 名。\n"
            "• 不写活动号默认查找最近一期挑战活动；总榜适用于 tw/en/kr 服，所有榜单默认隐藏玩家身份。\n"
            + EVENT_SELECTORS_HELP + "\n"
            "例：{prefix}挑战榜\n"
            "例：{prefix}挑战榜 7 #1\n"
            "例：{prefix}挑战榜 7 #1 all\n"
            "例：{prefix}挑战榜 7 总榜\n"
            "例：{prefix}挑战榜 7 分图"
        ),
        icon="★",
    ),
    CommandSpec(
        id="arena_ranking",
        kind="arena_ranking",
        primary="查激奏舞台排行",
        aliases=("激奏舞台排行", "查激奏排行", "arena-ranking", "激奏榜", "查激奏榜", "激奏总榜"),
        category="榜线与排行",
        label="激奏舞台排行",
        usage="{prefix}查激奏舞台排行 [seasonID] [rankingStart-rankingEnd] [乐队名 | bandId=N]",
        description="默认查询 MasterData 当前赛季前 10 名；可指定赛季、连续名次范围（最多 100 名）及乐队。缺少当期数据时请直接填写 seasonID；未选乐队时不传 bandId，显式 0 会保留。仅走 cloud，图片优先、渲染失败回退纯文本，默认隐藏玩家名；个人名次请用「查排行」。",
        examples=("{prefix}查激奏舞台排行", "{prefix}查激奏舞台排行 2 1-20", "{prefix}查激奏舞台排行 2 1-10 bandId=0"),
        help_body=(
            "【查激奏舞台排行】查询公开 Arena 榜单\n"
            "用法：{prefix}查激奏舞台排行 [seasonID] [rankingStart-rankingEnd] [乐队名 | bandId=N]\n"
            "默认按 MasterData 选择当前赛季并查询前 10 名；没有可用赛季时可直接指定 seasonID。\n"
            "名次范围最多 100 条；可按乐队名称或 bandId 筛选。省略乐队筛选与 bandId=0 含义不同。\n"
            "仅使用 ournotes-cloud，保留上游名次和点数；图片优先、失败回退纯文本，隐藏玩家名；个人名次请用「查排行」。\n"
            "例：{prefix}查激奏舞台排行\n"
            "例：{prefix}查激奏舞台排行 2 1-20\n"
            "例：{prefix}查激奏舞台排行 2 1-10 bandId=0"
        ),
        icon="♯",
    ),
    CommandSpec(
        id="personal_ranking",
        kind="personal_ranking",
        primary="查排行",
        aliases=("个人排行", "查我的排行", "my-ranking", "player-ranking", "个人激奏", "個人激奏", "我的激奏", "激奏个人排行"),
        category="榜线与排行",
        label="个人激奏排行",
        usage="{prefix}查排行 [区服] [激奏] [我|u1..uN|@群友|资料ID] [乐队名|bandId=N] [S赛季]",
        description="查询激奏舞台个人排名及附近名次（可省略「激奏」直接写「查排行 我」或「个人排行」）。默认用当前区服主号；支持 u1..uN 槽位、@群友、资料 ID、乐队名/bandId 和 S赛季。",
        examples=(
            "{prefix}查排行",
            "{prefix}查排行 tw 激奏 我",
            "{prefix}查排行 MyGO",
            "{prefix}查排行 tw 激奏 23209520068 bandId=1 S2",
        ),
        help_body=(
            "【查排行】查询激奏舞台个人排行与附近名次\n"
            "用法：{prefix}查排行 [区服] [激奏] [我|u1..uN|@群友|资料ID] [乐队名|bandId=N] [S赛季]\n"
            "可省略「激奏」，直接发送「{prefix}查排行」「{prefix}查排行 我」或「{prefix}查排行 MyGO」。\n"
            "区服可写在指令后（tw/hk/cn/jp/kr/en）；不写时用指令前缀或默认区服。\n"
            "目标支持：我（当前绑定主号）、u1..uN（绑定槽位）、@群友 或 直接填写资料 ID。\n"
            "乐队可写名称或 bandId=N；省略时优先按资料收藏成员所在乐队，无法确定时用 bandId=1。\n"
            "赛季可写 S2 / season=2；省略时按 MasterArenaSeason 选择当前赛季。\n"
            "仅使用 ournotes-cloud；展示个人名次、附近 11 名、头像、玩家 Rank、积分、分差与编队。\n"
            "例：{prefix}查排行\n"
            "例：{prefix}查排行 tw 激奏 我\n"
            "例：{prefix}查排行 激奏 我 MyGO\n"
            "例：{prefix}查排行 tw 激奏 23209520068 bandId=1 S2"
        ),
        supports_multi_account=True,
        icon="♯",
    ),
    CommandSpec(
        id="announcements",
        kind="announcements",
        primary="公告",
        aliases=("通知", "announcements"),
        category="图鉴与日程",
        label="游戏公告",
        usage="{prefix}公告 [ALL|OPENING_EVENTS|BUG]",
        examples=("{prefix}公告 BUG",),
        help_body=(
            "【公告】游戏公告\n"
            "用法：{prefix}公告 [ALL|OPENING_EVENTS|BUG]\n"
            "默认 ALL。\n"
            "例：{prefix}公告 BUG"
        ),
        icon="※",
    ),
    CommandSpec(
        id="event_deck",
        kind="event_deck",
        primary="查卡组",
        aliases=("查卡組", "活动卡组", "活動卡組", "event-deck"),
        category="榜线与排行",
        label="活动卡组",
        usage="{prefix}查卡组 <活动ID | 当期/上期/下期> <玩家ID>",
        examples=("{prefix}查卡组 下期 player1",),
        help_body=(
            "【查卡组】活动卡组\n"
            "用法：{prefix}查卡组 <活动ID | 当期/上期/下期> <玩家ID>\n"
            "玩家 ID 是资料里的 id，不是资料 ID。\n" + EVENT_SELECTORS_HELP + "\n"
            "例：{prefix}查卡组 下期 player1"
        ),
        icon="❖",
    ),
    CommandSpec(
        id="deck",
        kind="deck",
        primary="组卡",
        aliases=("組卡", "组队", "組隊", "deck"),
        category="组卡与效率",
        label="智能组卡",
        usage="{prefix}组卡 <歌名或ID> [条件]",
        description="默认主号、EX，有当期活动按 PT 否则按得分；支持加「顶配」模拟全卡满练。",
        examples=("{prefix}组卡 迷星叫", "{prefix}组卡 挑战", "{prefix}组卡 综合力"),
        help_body="【组卡】ournotes-deck 智能组卡\n" + _DECK_USAGE_TEXT,
        requires_binding=True,
        supports_multi_account=True,
        icon="★",
    ),
    CommandSpec(
        id="deck_challenge",
        kind="deck_challenge",
        primary="挑战组卡",
        aliases=("挑戰組卡", "挑战组队", "挑戰組隊", "deck-challenge"),
        category="组卡与效率",
        label="挑战组卡",
        usage="{prefix}组卡 挑战 [歌曲或条件]",
        description="按本期挑战曲组卡；若本期只有一首曲目会自动选择。",
        examples=("{prefix}组卡 挑战", "{prefix}组卡 挑战 迷星叫"),
        help_body=(
            "【挑战组卡】按本期挑战曲组队\n"
            "用法：{prefix}组卡 挑战 [歌曲或条件]\n"
            "若本期只有一首挑战曲会自动选择；也可直接发送「{prefix}挑战组卡」。"
        ),
        requires_binding=True,
        supports_multi_account=True,
        icon="★",
    ),
    CommandSpec(
        id="deck_power",
        kind="deck_power",
        primary="长草组卡",
        aliases=("長草組卡", "长草组队", "長草組隊", "综合力组卡", "綜合力組卡", "deck-power"),
        category="组卡与效率",
        label="长草组卡",
        usage="{prefix}组卡 综合力 [条件]",
        description="按最高综合力组队，无需歌曲。",
        examples=("{prefix}组卡 综合力", "{prefix}组卡 综合力 无支援"),
        help_body=(
            "【综合力组卡】按最高综合力组队\n"
            "用法：{prefix}组卡 综合力 [条件]\n"
            "不需要歌曲；也可发送「{prefix}长草组卡」。"
        ),
        requires_binding=True,
        supports_multi_account=True,
        icon="◆",
    ),
    CommandSpec(
        id="deck_songs",
        kind="deck_songs",
        primary="组卡歌曲",
        aliases=("組卡歌曲", "deck-songs"),
        category="组卡与效率",
        label="组卡歌曲",
        usage="{prefix}组卡歌曲 [关键词]",
        examples=("{prefix}组卡歌曲 迷星叫",),
        help_body=(
            "【组卡歌曲】查询可用于组卡的歌曲\n"
            "用法：{prefix}组卡歌曲 [关键词]\n"
            "例：{prefix}组卡歌曲 迷星叫"
        ),
        icon="♪",
    ),
    CommandSpec(
        id="deck_events",
        kind="deck_events",
        primary="组卡活动",
        aliases=("組卡活動", "deck-events"),
        category="组卡与效率",
        label="组卡活动",
        usage="{prefix}组卡活动",
        examples=("{prefix}组卡活动",),
        help_body=(
            "【组卡活动】查询可用于组卡的活动\n"
            "用法：{prefix}组卡活动"
        ),
        icon="♪",
    ),
    CommandSpec(
        id="effective_score",
        kind="effective_score",
        primary="实效",
        aliases=("查实效", "曲目实效", "歌曲实效", "技能实效", "efficiency-calc"),
        category="组卡与效率",
        label="曲目实效",
        usage="{prefix}实效 <歌曲名或ID> [EZ|NM|HD|EX] [技能增幅%]",
        description="按 Our Notes 5 技能窗口实算非技能基础分、各槽技能权重与期望得分倍率 E[score]。",
        examples=("{prefix}实效 迷星叫", "{prefix}实效 迷星叫 ex 100%"),
        help_body=(
            "【实效】Our Notes 曲目技能权重与期望倍率测算\n"
            "用法：{prefix}实效 <歌曲名或ID> [EZ|NM|HD|EX] [技能增幅%]\n"
            "基于谱面 5 个技能窗口实算非技能基础分 base、各技能窗占比及期望倍率 E[score] = P × (base + x̄ × W)。\n"
            "例：{prefix}实效 迷星叫\n"
            "例：{prefix}实效 迷星叫 ex 120%"
        ),
        icon="♯",
    ),
    # -- 玩家拓展、日程、社团与别名 ---------------------------------------------
    CommandSpec(
        id="card_box",
        kind="card_box",
        primary="查箱",
        aliases=("查卡箱", "卡箱", "box", "我的卡牌", "未持有"),
        category="玩家资料",
        label="我的卡箱",
        usage="{prefix}查箱 [u1..uN] [支援卡] [已持有|未持有|全部] [4星|属性|关键词]",
        description="查看已同步存档的成员卡/支援卡持有与缺口（支持星级、属性、综合力排序与未持有筛选）。",
        examples=("{prefix}查箱", "{prefix}查箱 未持有 4星", "{prefix}查箱 支援卡"),
        help_body=(
            "【查箱】个人卡牌持有与缺口图鉴\n"
            "用法：{prefix}查箱 [u1..uN] [支援卡] [已持有|未持有|全部] [星级/属性/关键词]\n"
            "需先私聊绑定 MoeNotes 存档；私聊或群内均可查看本人持有统计与缺卡图鉴。\n"
            "例：{prefix}查箱\n"
            "例：{prefix}查箱 未持有 4星"
        ),
        requires_binding=True,
        supports_multi_account=True,
        icon="▣",
    ),
    CommandSpec(
        id="reward_mining",
        kind="reward_mining",
        primary="歌曲奖励",
        aliases=("挖矿", "可挖星石", "剩余奖励", "打歌奖励", "未领奖励"),
        category="玩家资料",
        label="歌曲奖励",
        usage="{prefix}歌曲奖励 [u1..uN] [EZ|NM|HD|EX]",
        description="统计已绑账号在各曲目尚未拿满的 Clear / 连击 / 评级星石与道具奖励。",
        examples=("{prefix}歌曲奖励", "{prefix}歌曲奖励 ex"),
        help_body=(
            "【歌曲奖励】未领曲目星石与评级奖励测算\n"
            "用法：{prefix}歌曲奖励 [u1..uN] [EZ|NM|HD|EX]\n"
            "对比个人存档打歌进度、最高分与谱面奖励档位，列出最值得补打的歌曲。\n"
            "例：{prefix}歌曲奖励"
        ),
        requires_binding=True,
        supports_multi_account=True,
        icon="★",
    ),
    CommandSpec(
        id="character_info",
        kind="character_info",
        primary="查角色",
        aliases=("角色", "角色资料", "人物", "character"),
        category="图鉴与日程",
        label="角色档案",
        usage="{prefix}查角色 <角色名或别名>",
        description="查看角色生日、CV、担当、喜好、简介与已推出卡牌。",
        examples=("{prefix}查角色 高松灯", "{prefix}查角色 tomori"),
        help_body=(
            "【查角色】角色档案与卡牌一览\n"
            "用法：{prefix}查角色 <角色名、别名或ID>\n"
            "展示角色 CV、生日、乐队担当、简介、本人存档角色等级及代表卡牌。"
        ),
        icon="◉",
    ),
    CommandSpec(
        id="birthday",
        kind="birthday",
        primary="生日",
        aliases=("查生日", "角色生日", "近期生日", "birthday"),
        category="图鉴与日程",
        label="生日日历",
        usage="{prefix}生日",
        description="查看即将到来的角色生日倒计时与全年日历。",
        examples=("{prefix}生日",),
        help_body=(
            "【生日】角色生日倒计时\n"
            "用法：{prefix}生日\n"
            "按区服当前日期排序列出即将过生日的角色与日期。"
        ),
        icon="☆",
    ),
    CommandSpec(
        id="schedule",
        kind="schedule",
        primary="近期日程",
        aliases=("日程", "活动日历", "未来活动", "schedule"),
        category="图鉴与日程",
        label="近期日程",
        usage="{prefix}近期日程",
        description="总览当前与即将开启的活动、招募卡池及近期角色生日。",
        examples=("{prefix}近期日程",),
        help_body=(
            "【近期日程】活动、卡池与生日日程\n"
            "用法：{prefix}近期日程\n"
            "汇总进行中及待开启的活动、招募卡池和近期角色生日。"
        ),
        icon="≡",
    ),
    CommandSpec(
        id="band_items",
        kind="band_items",
        primary="乐队道具",
        aliases=("樂隊道具", "乐器道具", "区域道具", "band-items"),
        category="图鉴与日程",
        label="乐队道具",
        usage="{prefix}乐队道具 [乐队或道具关键词]",
        description="查看各乐队专用道具的满级与技能效果加成范围。",
        examples=("{prefix}乐队道具", "{prefix}乐队道具 MyGO"),
        help_body=(
            "【乐队道具】乐队加成道具图鉴\n"
            "用法：{prefix}乐队道具 [关键词]\n"
            "展示道具所属乐队、最高等级与效果范围。"
        ),
        icon="♪",
    ),
    CommandSpec(
        id="exchange",
        kind="exchange",
        primary="兑换所",
        aliases=("兌換所", "查道具", "道具", "商店", "exchange", "items"),
        category="图鉴与日程",
        label="兑换所与道具",
        usage="{prefix}兑换所 [商店或道具关键词]",
        description="查看兑换商店商品、兑换货币与限购次数，或检索游戏道具。",
        examples=("{prefix}兑换所", "{prefix}查道具 练习券"),
        help_body=(
            "【兑换所】商店目录与道具检索\n"
            "用法：{prefix}兑换所 [商店或道具关键词]\n"
            "「查道具 <关键词>」可同时检索道具说明与相关兑换商品。"
        ),
        icon="▤",
    ),
    CommandSpec(
        id="degree",
        kind="degree",
        primary="查称号",
        aliases=("稱號", "称号", "头衔", "頭銜", "degree"),
        category="图鉴与日程",
        label="称号图鉴",
        usage="{prefix}查称号 [关键词或角色]",
        description="检索游戏内称号与对应角色解锁条件。",
        examples=("{prefix}查称号 高松灯",),
        help_body=(
            "【查称号】称号列表与检索\n"
            "用法：{prefix}查称号 [关键词或角色]\n"
            "列出匹配称号及关联角色、获取说明。"
        ),
        icon="★",
    ),
    CommandSpec(
        id="song_efficiency",
        kind="song_efficiency",
        primary="歌曲排行",
        aliases=("曲目排行", "歌曲效率", "效率排行", "曲目效率", "chart-ranking"),
        category="组卡与效率",
        label="曲目效率榜",
        usage="{prefix}歌曲排行 [自由|激奏] [效率|得分|PT|短曲] [EZ|NM|HD|EX] [lv>=27|26-28]",
        description="基于 MoeNotes 谱面计算公式排序全曲效率、期望得分倍率与活动 PT 收益。",
        examples=("{prefix}歌曲排行", "{prefix}歌曲排行 激奏 ex>=27", "{prefix}歌曲排行 短曲"),
        help_body=(
            "【歌曲排行】谱面得分与效率排行榜\n"
            "用法：{prefix}歌曲排行 [自由|激奏] [效率|得分|PT|短曲] [难度/等级筛选]\n"
            "使用 MoeNotes 公开谱面系数计算 E[score] 与单位时间效率，自动缓存 6 小时。"
        ),
        icon="♬",
    ),
    CommandSpec(
        id="circle",
        kind="circle",
        primary="查社团",
        aliases=("查社團", "社团", "社團", "查公会", "公会", "circle", "club"),
        category="图鉴与日程",
        label="社团查询",
        usage="{prefix}查社团 <社团ID或名称关键词>",
        description="查询社团详情、排名、成员周贡献或按名称搜索社团。",
        examples=("{prefix}查社团 1001", "{prefix}查社团 MyGO"),
        help_body=(
            "【查社团】社团检索与详情面板\n"
            "用法：{prefix}查社团 <社团ID 或 社团名称>\n"
            "输入数字 ID 查看社团成员与周贡献排行；输入名称搜索社团列表。"
        ),
        icon="●",
    ),
    CommandSpec(
        id="arena_deck_trend",
        kind="arena_deck_trend",
        primary="激奏配队",
        aliases=("激奏配隊", "配队趋势", "配隊趨勢", "热门配队", "arena-deck-trend"),
        category="榜线与排行",
        label="激奏配队趋势",
        usage="{prefix}激奏配队 <歌曲名或ID> [S赛季]",
        description="查询当期或指定激奏赛季某首歌曲的热门队长、成员卡与支援卡趋势。",
        examples=("{prefix}激奏配队 迷星叫", "{prefix}激奏配队 迷星叫 S2"),
        help_body=(
            "【激奏配队】激奏舞台单曲热门构筑\n"
            "用法：{prefix}激奏配队 <歌曲名或ID> [S赛季]\n"
            "统计公开激奏舞台高分玩家的队长、成员与支援卡选用趋势。"
        ),
        icon="❖",
    ),
    CommandSpec(
        id="aliases",
        kind="aliases",
        primary="歌曲别名",
        aliases=(
            "查歌曲别名", "曲名别名", "角色别名", "查角色别名",
            "添加歌曲别名", "添加角色别名", "删除歌曲别名", "删除角色别名",
            "待审核别名", "同意别名", "通过别名", "拒绝别名",
        ),
        category="图鉴与日程",
        label="别名管理",
        usage="{prefix}歌曲别名 <歌> | 添加歌曲别名 <歌> <别名> | 角色别名 <角色>",
        description="查看或投稿歌曲/角色常用别名；普通成员投稿进入待审核队列，管理员可直接生效或审核。",
        examples=("{prefix}角色别名 高松灯", "{prefix}添加歌曲别名 迷星叫 迷星", "{prefix}待审核别名"),
        help_body=(
            "【别名管理】歌曲与角色搜索别名\n"
            "用法：\n"
            "· {prefix}歌曲别名 <歌曲> / {prefix}角色别名 <角色> · 查看已有别名\n"
            "· {prefix}添加歌曲别名 <歌曲> <别名> / {prefix}添加角色别名 <角色> <别名> · 投稿别名（管理员直接生效）\n"
            "· 管理员审核：{prefix}待审核别名 · {prefix}同意别名 <编号> · {prefix}拒绝别名 <编号> · {prefix}删除歌曲别名/删除角色别名"
        ),
        icon="※",
    ),
    CommandSpec(
        id="deck_guide",
        kind="deck_guide",
        primary="组卡说明",
        aliases=("組卡說明", "组卡帮助", "組卡幫助", "deck-guide"),
        category="组卡与效率",
        label="组卡说明",
        usage="{prefix}组卡说明",
        description="解释组卡目标、场地、演奏条件与「已证明最优 / 未证明」的结果判读。",
        examples=("{prefix}组卡说明",),
        help_body=(
            "【组卡说明】ournotes-deck 组卡怎么写、怎么看\n"
            "用法：{prefix}组卡说明\n"
            "说明目标、场地、演奏条件、卡牌限制与「已证明最优 / 当前最优（未证明）」的含义。\n"
            "例：{prefix}组卡说明"
        ),
        icon="?",
    ),
    CommandSpec(
        id="deck_result",
        kind="deck_result",
        primary="组卡结果",
        aliases=("組卡結果", "组卡查询", "組卡查詢", "deck-result"),
        category="组卡与效率",
        label="组卡结果",
        usage="{prefix}组卡结果 [任务ID]",
        examples=("{prefix}组卡结果", "{prefix}组卡结果 <任务ID>"),
        help_body=(
            "【组卡结果】查看本人最近一次组卡\n"
            "用法：{prefix}组卡结果 [任务ID]\n"
            "不填 ID 查看最近提交；区服前缀可限定区服。\n"
            "也可写：{prefix}组卡 结果"
        ),
        requires_binding=True,
        icon="♪",
    ),
    # -- 总览与帮助 ------------------------------------------------------------
    CommandSpec(
        id="catalog",
        kind="catalog",
        primary="查图鉴",
        aliases=("查圖鑑", "图鉴", "圖鑑"),
        category="总览与帮助",
        label="图鉴",
        usage="{prefix}查图鉴 [子类]",
        description="子类：歌曲 / 卡牌 / 支援卡 / 贴纸 / 漫画 / 活动 / 卡池；不填显示总览。单独「图鉴」需带区服前缀。",
        examples=("{prefix}查图鉴 卡池",),
        help_body=(
            "【查图鉴】数据统计与速查\n"
            "用法：{prefix}查图鉴 [子类]\n"
            "子类：歌曲 / 卡牌 / 支援卡 / 贴纸 / 漫画 / 活动 / 卡池；不填显示总览。\n"
            "例：{prefix}查图鉴 卡池"
        ),
        requires_region_prefix_words=("图鉴", "圖鑑"),
        icon="※",
    ),
    CommandSpec(
        id="event_list",
        kind="event_list",
        primary="活动一览",
        aliases=("活動一覽", "活动列表", "活動列表"),
        category="总览与帮助",
        label="活动一览",
        usage="{prefix}活动一览",
        description="按时间列出活动与状态。",
        examples=("{prefix}活动一览",),
        help_body=(
            "【活动一览】全部活动列表\n"
            "用法：{prefix}活动一览\n"
            "按时间列出活动与状态。"
        ),
        icon="☆",
    ),
    CommandSpec(
        id="help",
        kind="help",
        primary="帮助",
        aliases=("說明", "说明", "幫助", "help"),
        category="总览与帮助",
        label="帮助",
        usage="{prefix}帮助 [指令名 | 常用]",
        description="默认展示完整指令与别名图鉴；加「常用」看精简速查，加指令名看单条说明。",
        examples=("{prefix}帮助", "{prefix}帮助 组卡", "{prefix}帮助 常用"),
        help_body=(
            "【帮助】指令指南\n"
            "用法：{prefix}帮助 [指令名 | 常用]\n"
            "· {prefix}帮助 · 查看完整指令与别名图鉴（默认）\n"
            "· {prefix}帮助 常用 · 查看核心指令精简速查\n"
            "· {prefix}帮助 组卡 · 查看单条指令详细说明\n"
            "也可在任意指令后加「help」看文字用法；高级组卡条件见「{prefix}组卡说明」。"
        ),
        icon="?",
    ),
    # -- 管理员运维指令（不入 COMMAND_ALIASES / 用户帮助文档）--------------------
    CommandSpec(
        id="sync",
        kind="sync",
        primary="同步数据",
        aliases=("同步masterdata",),
        category="管理",
        label="同步数据",
        usage="同步数据",
        description="仅管理员可强制同步全部区服的 MasterData。",
        examples=("同步数据",),
        is_admin_op=True,
        include_in_kind_maps=False,
    ),
    CommandSpec(
        id="ranking_sync",
        kind="ranking_sync",
        primary="同步榜线活动",
        aliases=("同步榜線活動", "榜线同步", "榜線同步", "ranking-sync"),
        category="管理",
        label="同步榜线活动",
        usage="{prefix}同步榜线活动",
        description="仅管理员可导入活动日历；无区服前缀时同步全部区服。",
        examples=("同步榜线活动", "jp 同步榜线活动"),
        is_admin_op=True,
        include_in_kind_maps=False,
    ),
)

_KIND_PRIMARY_COMMAND_OVERRIDES: dict[str, str] = {}


def _build_derived_tables() -> tuple[
    dict[str, CommandSpec],
    dict[str, CommandSpec],
    dict[str, str],
    dict[str, str],
    dict[str, str],
    dict[str, str],
    tuple[str, ...],
    tuple[str, ...],
    dict[str, CommandSpec],
]:
    by_id: dict[str, CommandSpec] = {}
    by_kind: dict[str, CommandSpec] = {}
    command_aliases: dict[str, str] = {}
    art_commands: dict[str, str] = {}
    kind_labels: dict[str, str] = {}
    kind_commands: dict[str, str] = {}
    sync_commands: list[str] = []
    ranking_sync_commands: list[str] = []
    word_to_spec: dict[str, CommandSpec] = {}

    for spec in COMMAND_SPECS:
        if spec.id in by_id:
            raise ValueError(f"Duplicate CommandSpec id: {spec.id}")
        by_id[spec.id] = spec
        if not spec.is_art and not spec.is_admin_op:
            by_kind[spec.kind] = spec
            if spec.include_in_kind_maps:
                kind_labels[spec.kind] = spec.label or spec.primary
                kind_commands[spec.kind] = _KIND_PRIMARY_COMMAND_OVERRIDES.get(
                    spec.kind, spec.primary
                )
            for word in spec.all_words:
                command_aliases[word] = spec.kind
        elif spec.is_art:
            for word in spec.all_words:
                art_commands[word.lower()] = spec.kind
        elif spec.kind == "sync":
            sync_commands.extend(spec.all_words)
        elif spec.kind == "ranking_sync":
            ranking_sync_commands.extend(spec.all_words)

        for word in spec.all_words:
            lowered = word.lower()
            existing = word_to_spec.get(lowered)
            if existing is not None and existing is not spec:
                raise ValueError(f"Duplicate command trigger {word!r}: {existing.id} vs {spec.id}")
            word_to_spec[lowered] = spec

    return (
        by_id,
        by_kind,
        command_aliases,
        art_commands,
        kind_labels,
        kind_commands,
        tuple(sync_commands),
        tuple(ranking_sync_commands),
        word_to_spec,
    )


(
    COMMAND_SPECS_BY_ID,
    COMMAND_SPECS_BY_KIND,
    COMMAND_ALIASES,
    ART_COMMANDS,
    KIND_LABELS,
    KIND_COMMANDS,
    SYNC_COMMANDS,
    RANKING_SYNC_COMMANDS,
    _WORD_TO_SPEC,
) = _build_derived_tables()

_SYNC_WORD_SET = frozenset(word.lower() for word in SYNC_COMMANDS)
_RANKING_SYNC_WORD_SET = frozenset(word.lower() for word in RANKING_SYNC_COMMANDS)


def build_command_pattern(
    region_aliases: Mapping[str, str] | None = None,
    specs: tuple[CommandSpec, ...] = COMMAND_SPECS,
) -> re.Pattern[str]:
    """Compiles ``COMMAND_RE`` from ``specs``, sorted longest-first to avoid prefix preemption."""
    if region_aliases is None:
        from .constants import REGION_ALIASES as _region_aliases

        region_aliases = _region_aliases

    word_priority: dict[str, int] = {}
    for spec in specs:
        for word in spec.all_words:
            prev = word_priority.get(word)
            if prev is None or spec.priority > prev:
                word_priority[word] = spec.priority

    # Sort strictly by descending length first so a shorter prefix (e.g. 查卡)
    # can never preempt a longer command (e.g. 查卡池 / 查卡组), then priority.
    ordered_words = sorted(
        word_priority,
        key=lambda word: (-len(word), -word_priority[word], word),
    )
    command_parts = [
        rf"{re.escape(word)}(?![A-Za-z0-9_])"
        if word[-1].isascii() and word[-1].isalnum()
        else re.escape(word)
        for word in ordered_words
    ]
    regions = sorted(region_aliases, key=len, reverse=True)
    command_words = "|".join(command_parts)
    region_words = "|".join(re.escape(word) for word in regions)
    return re.compile(
        rf"(?i)^[/／!！]?\s*(?:(?P<region>{region_words})\s*)?"
        rf"(?P<cmd>{command_words})(?P<args>[\s\S]*)$",
        re.IGNORECASE,
    )


def resolve_command_spec(raw_command: str) -> CommandSpec | None:
    """Resolves a matched command token to its ``CommandSpec``."""
    return _WORD_TO_SPEC.get((raw_command or "").strip().lower())


def build_help_text_map(
    specs: tuple[CommandSpec, ...] = COMMAND_SPECS,
) -> dict[str, str]:
    """Builds the ``kind -> plain help text`` map directly from ``CommandSpec``."""
    result: dict[str, str] = {}
    for spec in specs:
        if spec.is_art or spec.is_admin_op:
            continue
        result[spec.kind] = spec.format_help()
    return result


HELP_GROUP_META: tuple[tuple[str, str, str], ...] = (
    ("资料查询", "关键词、别名、#ID 或空格组合筛选都能搜", "#0072C2"),
    ("原图与谱面", "单张原图直发或 2D 24 轨整谱渲染", "#4F51BE"),
    ("招募与模拟", "卡池概率、Pick Up 与 1–200 连模拟抽卡", "#8F57B6"),
    ("玩家资料", "资料卡、多账号槽位、存档同步、隐私开关与卡箱奖励", "#0072C2"),
    ("榜线与排行", "实时/历史榜线、时速日速、挑战榜、激奏排行与热门配队", "#006D38"),
    ("组卡与效率", "ournotes-deck 智能组卡（含顶配模拟）、曲目实效与效率榜", "#006D38"),
    ("图鉴与日程", "角色生日、近期日程、乐队道具、兑换所、称号、社团、公告与别名", "#4F51BE"),
    ("总览与帮助", "资料库统计、活动归档与帮助指南", "#0072C2"),
)


def build_help_groups(
    specs: tuple[CommandSpec, ...] = COMMAND_SPECS,
    *,
    prefix: str = "",
) -> list[dict[str, Any]]:
    """Builds structured help-page card groups directly from ``CommandSpec``."""
    by_category: dict[str, list[dict[str, Any]]] = {}
    for spec in specs:
        if spec.is_admin_op:
            continue
        desc = (spec.description or "").replace("{prefix}", prefix)
        if not desc and spec.help_body:
            lines = [
                line.strip()
                for line in spec.help_body.replace("{prefix}", prefix).splitlines()
                if line.strip() and not line.startswith("【") and not line.startswith("用法：") and not line.startswith("例：")
            ]
            desc = " ".join(lines)
        usage = spec.usage.replace("{prefix}", prefix)
        examples = [ex.replace("{prefix}", prefix) for ex in spec.examples]
        # Do not repeat the usage line as the only example in full help.
        examples = [ex for ex in examples if ex.strip() != usage.strip()]
        item: dict[str, Any] = {
            "id": spec.id,
            "kind": spec.kind,
            "icon": spec.icon,
            "command": spec.primary,
            "aliases": list(spec.aliases),
            "desc": desc,
            "usage": usage,
            "examples": examples,
            "wide": spec.wide,
        }
        if spec.badge:
            item["badge"] = spec.badge
        by_category.setdefault(spec.category, []).append(item)

    groups: list[dict[str, Any]] = []
    seen_categories: set[str] = set()
    for title, sub, accent in HELP_GROUP_META:
        items = by_category.get(title)
        if not items:
            continue
        seen_categories.add(title)
        groups.append({"title": title, "sub": sub, "accent": accent, "items": items})
    for title, items in by_category.items():
        if title not in seen_categories:
            groups.append({"title": title, "sub": "", "accent": "#0072C2", "items": items})
    return groups


class SlotArgumentError(ValueError):
    """Raised when account slot arguments (u1..uN) are malformed or duplicated."""


_SLOT_TOKEN_RE = re.compile(r"^(?<![A-Za-z0-9_])u([1-9]\d?)(?![A-Za-z0-9_])$", re.IGNORECASE)


def extract_account_slot(args: str) -> tuple[int | None, str]:
    """Extracts an optional ``u1``..``u99`` slot token from whitespace-separated args.

    Uses strict full-token boundaries after NFKC normalization so ordinary
    English words or IDs (e.g. ``yuri``, ``unit1``, ``u2024``) are never touched.
    """
    raw = (args or "").strip()
    if not raw:
        return None, ""
    tokens = [token for token in re.split(r"\s+", raw) if token]
    slot: int | None = None
    kept: list[str] = []
    for token in tokens:
        normalized = unicodedata.normalize("NFKC", token).strip()
        match = _SLOT_TOKEN_RE.match(normalized)
        if match:
            parsed = int(match.group(1))
            if slot is not None:
                raise SlotArgumentError("一次只能指定一个账号槽位（例如 u1 或 u2）。")
            slot = parsed
            continue
        kept.append(token)
    return slot, " ".join(kept).strip()


@dataclass(frozen=True)
class ParsedCommand:
    """Result of matching and pre-parsing an incoming chat message."""

    spec: CommandSpec
    raw_command: str
    region_prefix: str
    args: str
    raw_args: str
    account_slot: int | None = None
    is_help: bool = False

    @property
    def kind(self) -> str:
        return self.spec.kind

    @property
    def is_sync(self) -> bool:
        return self.raw_command.lower() in _SYNC_WORD_SET

    @property
    def is_ranking_sync(self) -> bool:
        return self.raw_command.lower() in _RANKING_SYNC_WORD_SET


def parse_command(
    text: str,
    *,
    pattern: re.Pattern[str] | None = None,
    help_checker: Callable[[str], bool] | None = None,
) -> ParsedCommand | None:
    """Matches ``text`` against ``COMMAND_RE`` and runs pre-parse slot/help extraction."""
    cleaned = (text or "").strip()
    match = (pattern or COMMAND_RE).match(cleaned)
    if not match:
        return None
    raw_command = match.group("cmd") or ""
    region_prefix = (match.group("region") or "").strip()
    raw_args = (match.group("args") or "").strip()
    spec = resolve_command_spec(raw_command)
    if spec is None:
        return None
    if (
        not region_prefix
        and spec.requires_region_prefix_words
        and raw_command.lower() in {word.lower() for word in spec.requires_region_prefix_words}
    ):
        return None
    if spec.requires_region_prefix and not region_prefix:
        return None

    is_help = bool(help_checker(raw_args)) if help_checker is not None else False
    if not is_help and spec.supports_multi_account:
        slot, stripped_args = extract_account_slot(raw_args)
        if help_checker is not None and help_checker(stripped_args):
            is_help = True
    else:
        slot, stripped_args = None, raw_args

    if spec.kind == "card_box" and raw_command == "未持有" and not is_help:
        stripped_args = "未持有" + (f" {stripped_args}" if stripped_args else "")

    if spec.kind == "deck":
        # Full-width spaces are common with CJK IMEs and must separate the
        # shortcut just like an ASCII space before the command is dispatched.
        normalized_args = unicodedata.normalize("NFKC", stripped_args).strip()
        shortcut, separator, remainder = normalized_args.partition(" ")
        shortcut = unicodedata.normalize("NFKC", shortcut).strip().lower()
        target = {
            "结果": "组卡结果", "結果": "组卡结果",
            "歌曲": "组卡歌曲",
            "活动": "组卡活动", "活動": "组卡活动",
            "说明": "组卡说明", "說明": "组卡说明",
        }.get(shortcut)
        if shortcut in {"活动", "活動"} and remainder.strip():
            target = None
        shortcut_spec = resolve_command_spec(target) if target else None
        if shortcut_spec is not None:
            spec = shortcut_spec
            stripped_args = remainder.strip() if separator else ""
            is_help = bool(help_checker(stripped_args)) if help_checker is not None else False

    return ParsedCommand(
        spec=spec,
        raw_command=raw_command,
        region_prefix=region_prefix,
        args=stripped_args,
        raw_args=raw_args,
        account_slot=slot,
        is_help=is_help,
    )


from .constants import REGION_ALIASES  # noqa: E402

COMMAND_RE: re.Pattern[str] = build_command_pattern(REGION_ALIASES, COMMAND_SPECS)
