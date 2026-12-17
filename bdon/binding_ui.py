"""用户绑定流程与 QQ 官机引导交互文案/按钮构建器。

参考 StarMoe-org/moebot-sekai 的绑定引导设计：
- 私聊「绑定」/「绑定 MoeNotes」直接引导网页选档确认，这是存档进度/组卡的唯一配对入口；
- 「绑定 资料ID」只保存公开资料书签，群聊/私聊均可使用；
- 已绑定用户直接展示账号槽位与快捷操作按钮；
- 绑定成功后提示槽位、主号状态、默认区服覆盖关系及下一步查询/导入按钮；
- 「绑定列表」「切换账号」「默认区服」「解绑」及各功能未绑定/未配对提示统一附带
  可点击指令/跳转按钮，在非官机或未开通权限的机器人上自动回退为纯文本。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .constants import REGIONS
from .profile import validate_profile_id
from .qq_buttons import QQButton, RichPrompt, escape_markdown

_REGION_ORDER = ("tw", "jp", "en", "kr")
_PAIR_HINT = "私聊发送「绑定」配对 MoeNotes 存档。"
_PAIR_BUTTON = QQButton("绑定 MoeNotes", "command", "/绑定 MoeNotes", enter=True, style=1, button_id="bdon_pair")


def build_binding_link_prompt(invite: str, code: str, seconds: int, *, prefix: str = "", notice: str = "") -> RichPrompt:
    """Only the private opening prompt contains the one-time URL and separate code."""
    duration = f"{seconds // 60} 分钟" if seconds % 60 == 0 else f"{seconds} 秒"
    title = f"MoeNotes 存档配对（{duration}内有效）"
    tail = f"打开链接选择存档并确认，验证码：{code}\n链接和验证码仅限本人，不要转发。{notice}"
    return RichPrompt(
        plain_text=f"{title}\n{invite}\n{tail}",
        markdown_text=f"**{title}**\n{escape_markdown(invite)}\n{escape_markdown(tail)}",
        buttons=(QQButton("打开 MoeNotes", "link", invite, style=1, button_id="bdon_pair_link"),),
    )

PAIR_UNCONFIRMED = "暂时无法确认绑定结果。请查看「绑定列表」，或稍后私聊发送「绑定」重试。"


def format_binding_results(results: Any) -> str:
    """Report only confirmed cloud outcomes. Never print raw fields from malformed rows."""
    labels = {
        "imported": "已绑定，存档已导入",
        "bound": "已绑定，存档自动导入失败",
        "limit": "未绑定，该区服槽位已达上限",
        "profile_not_found": "未绑定，未找到公开资料",
        "denied": "未绑定，授权被拒绝",
        "error": "未绑定，处理失败",
    }
    if not isinstance(results, list) or not results:
        return PAIR_UNCONFIRMED
    lines = ["MoeNotes 绑定结果"]
    outcomes = set()
    for row in results:
        if not isinstance(row, dict):
            return PAIR_UNCONFIRMED
        region, profile, status = row.get("region"), row.get("profileId"), row.get("status")
        if not isinstance(status, str) or status not in labels:
            return PAIR_UNCONFIRMED
        valid_target = (
            isinstance(region, str) and region in REGIONS
            and isinstance(profile, str) and len(profile) <= 19 and profile.isascii()
            and validate_profile_id(region, profile) == profile
        )
        if not valid_target:
            # A selected save that cannot be mapped to a region is denied without
            # echoing an unvalidated target; keep the other confirmed outcomes.
            if status in {"denied", "error", "profile_not_found"}:
                outcomes.add(status)
                lines.append(labels[status])
                continue
            return PAIR_UNCONFIRMED
        outcomes.add(status)
        slot = row.get("slotOrder")
        tag = ""
        if status in {"imported", "bound"}:
            if type(slot) is int and slot > 0:
                tag += f" u{slot}"
            if row.get("isPrimary") is True:
                tag += "（主号）"
        lines.append(f"{REGIONS[region].label} {profile}{tag} · {labels[status]}")
    if "imported" in outcomes:
        lines.append("可直接查歌曲进度或组卡。")
    if "bound" in outcomes:
        lines.append("确认已上传存档后，查歌曲进度或组卡会自动重试导入。")
    if "limit" in outcomes:
        lines.append("该区服槽位已满，请先解绑。")
    if outcomes & {"denied", "error"}:
        lines.append("请确认存档归属后重试。")
    if "profile_not_found" in outcomes:
        lines.append("请确认资料 ID 已公开；授权仍保留在 MoeNotes。")
    return "\n".join(lines)

# 绑定槽位的存档状态（仅私聊可探测）：对应 moebot-sekai 账号列表里的「已验证/未验证」标签。
SAVE_STATE_IMPORTED = "imported"
SAVE_STATE_AUTHORIZED = "authorized"
SAVE_STATE_UNAUTHORIZED = "unauthorized"
SAVE_STATE_UNAVAILABLE = "unavailable"
SAVE_STATE_ERROR = "error"

_SAVE_STATE_LABELS = {
    SAVE_STATE_IMPORTED: "存档已导入",
    SAVE_STATE_AUTHORIZED: "已配对·待导入",
    SAVE_STATE_UNAUTHORIZED: "存档未配对",
    SAVE_STATE_UNAVAILABLE: "存档核验不可用",
    SAVE_STATE_ERROR: "存档状态未知",
}


def _save_state_label(state: str | None) -> str:
    if not state:
        return ""
    return _SAVE_STATE_LABELS.get(state, "")


def _save_state_hint(save_states: dict[int, str] | None, prefix: str = "") -> str:
    """根据各槽位存档状态生成一行下一步提示；没有状态时不输出。"""
    if not save_states:
        return ""
    values = set(save_states.values())
    if SAVE_STATE_UNAVAILABLE in values:
        return "存档核验暂不可用，请联系管理员。"
    parts: list[str] = []
    if SAVE_STATE_IMPORTED in values:
        parts.append(f"可发送「{prefix}查歌曲进度」或「{prefix}组卡」")
    if SAVE_STATE_AUTHORIZED in values:
        parts.append("确认已上传存档后，查询进度或组卡会自动导入")
    if SAVE_STATE_UNAUTHORIZED in values:
        parts.append(f"私聊发送「{prefix}绑定」配对存档")
    if SAVE_STATE_ERROR in values:
        parts.append("部分槽位存档状态暂不可确认")
    return "；".join(parts) + "。" if parts else ""


def sort_region_bindings(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 ``slotOrder``、``id`` 稳定排序同一区服下的绑定槽位。"""

    def sort_key(item: tuple[int, dict[str, Any]]) -> tuple[int, int, int]:
        idx, row = item
        slot_order = row.get("slotOrder")
        bid = row.get("id")
        return (
            slot_order if isinstance(slot_order, int) and slot_order > 0 else idx + 1,
            bid if isinstance(bid, int) and bid > 0 else idx + 1,
            idx,
        )

    return [row for _, row in sorted(enumerate(rows), key=sort_key)]


def region_cmd_prefix(region: str, *, default_region: str = "") -> str:
    """生成用于可执行指令按钮的区服前缀（与当前默认区服一致时省略）。"""
    effective_default = default_region if default_region in REGIONS else "tw"
    if not region or region == effective_default:
        return ""
    return f"{region} "


def _pref_label(default_region: str) -> str:
    if default_region in REGIONS:
        return f"{REGIONS[default_region].label}（{default_region}）"
    return "未设置（跟随全局默认）"


def _format_binding_lines(
    rows: list[dict[str, Any]],
    *,
    show_slot_hint: bool = False,
    save_states: dict[int, str] | None = None,
) -> list[str]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        reg = str(row.get("region") or "")
        if reg in REGIONS:
            grouped.setdefault(reg, []).append(row)

    lines: list[str] = []
    for reg in _REGION_ORDER:
        reg_rows = grouped.get(reg)
        if not reg_rows:
            continue
        for idx, row in enumerate(sort_region_bindings(reg_rows), start=1):
            mark = " ★主号" if row.get("isPrimary") else ""
            name = str(row.get("displayName") or "").strip()
            name_part = f"（{name}）" if name else ""
            bid = row.get("id")
            state = _save_state_label(
                save_states.get(bid) if isinstance(save_states, dict) and isinstance(bid, int) else None
            )
            state_part = f" · {state}" if state else ""
            lines.append(
                f"u{idx} [{REGIONS[reg].label}({reg})] {row.get('profileId', '?')}{name_part}{mark}{state_part}"
            )
    return lines

def _format_binding_md_lines(
    rows: list[dict[str, Any]],
    *,
    save_states: dict[int, str] | None = None,
) -> list[str]:
    return [escape_markdown(line) for line in _format_binding_lines(rows, save_states=save_states)]

def _first_switchable_slot(
    rows: list[dict[str, Any]],
    *,
    default_region: str = "",
) -> tuple[str, int] | None:
    """找出第一个非主号槽位 ``(region, slot_number)``，用于生成快捷切换按钮。"""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        reg = str(row.get("region") or "")
        if reg in REGIONS:
            grouped.setdefault(reg, []).append(row)
    order: list[str] = []
    for cand in (default_region, *_REGION_ORDER):
        if cand in REGIONS and cand not in order:
            order.append(cand)
    for reg in order:
        reg_rows = sort_region_bindings(grouped.get(reg, ()))
        for idx, row in enumerate(reg_rows, start=1):
            if not row.get("isPrimary"):
                return reg, idx
    return None


def build_bind_onboarding_prompt(
    *,
    prefix: str = "",
    invite_url: str = "",
    is_private: bool = False,
    has_cloud: bool = True,
    notice: str = "",
) -> RichPrompt:
    """未绑定用户发送无参数「绑定 / 绑定存档」时的简短引导。"""
    if has_cloud and is_private:
        plain = (
            "还没有绑定游戏账号。\n"
            f"私聊发送「{prefix}绑定」配对 MoeNotes 存档（自动绑定并导入）。\n"
            f"只查公开资料：发送「{prefix}绑定 资料ID」。{notice}"
        )
    elif has_cloud:
        plain = (
            "还没有绑定游戏账号。\n"
            f"发送「{prefix}绑定 资料ID」绑定公开资料；\n"
            f"存档进度与组卡需私聊发送「{prefix}绑定」配对 MoeNotes。{notice}"
        )
    else:
        plain = f"还没有绑定游戏账号。\n发送「{prefix}绑定 资料ID」绑定公开资料。{notice}"

    id_button = QQButton(
        "用 ID 绑定",
        "command",
        f"/{prefix}绑定 ",
        enter=False,
        style=0 if (has_cloud and is_private) else 1,
        unsupport_tips=f"请发送 {prefix}绑定 你的资料ID",
        button_id="bdon_bind_id",
    )
    buttons = (_PAIR_BUTTON, id_button) if (has_cloud and is_private) else (id_button,)
    return RichPrompt(
        plain_text=plain,
        markdown_text=escape_markdown(plain),
        buttons=buttons,
    )

def build_bind_status_prompt(
    rows: list[dict[str, Any]],
    *,
    default_region: str = "",
    prefix: str = "",
    selected_region: str = "",
    invite_url: str = "",
    is_private: bool = False,
    has_cloud: bool = True,
    notice: str = "",
    save_states: dict[int, str] | None = None,
    save_notice: str = "",
) -> RichPrompt:
    """已绑定用户的账号列表（Haruki 风格一行一个账号）。"""
    pref = _pref_label(default_region)
    if not rows:
        plain = (
            f"还没有绑定账号。发送「{prefix}绑定 资料ID」绑定公开资料"
            + ("，或私聊发送「绑定」配对 MoeNotes 存档。" if has_cloud and is_private else "。")
            + notice
        )
        id_button = QQButton(
            "用 ID 绑定", "command", f"/{prefix}绑定 ", enter=False, style=1, button_id="bdon_bind_id"
        )
        buttons = (_PAIR_BUTTON, id_button) if (has_cloud and is_private) else (id_button,)
        return RichPrompt(
            plain_text=plain,
            markdown_text=escape_markdown(plain),
            buttons=buttons,
        )

    lines = _format_binding_lines(rows, save_states=save_states)
    plain_lines = [f"已绑定的游戏账号（默认区服：{pref}）：", *lines]
    save_hint = _save_state_hint(save_states, prefix)
    if save_hint:
        plain_lines.append(save_hint)
    if save_notice.strip():
        plain_lines.append(save_notice.strip())
    footer = f"添加账号：{prefix}绑定 资料ID"
    if has_cloud and is_private:
        footer += f"；配对存档：{prefix}绑定"
    plain_lines.append(footer)
    if notice.strip():
        plain_lines.append(notice.strip())
    plain = "\n".join(plain_lines)

    row1 = [
        QQButton("查资料", "command", f"/{prefix}查资料", enter=True, style=1, button_id="bdon_profile"),
        QQButton("添加账号", "command", f"/{prefix}绑定 ", enter=False, style=0, button_id="bdon_add_bind"),
    ]
    row2: list[QQButton] = []
    switchable = _first_switchable_slot(rows, default_region=default_region)
    if switchable is not None:
        sw_region, sw_slot = switchable
        sw_prefix = region_cmd_prefix(sw_region, default_region=default_region)
        row2.append(
            QQButton(
                f"切u{sw_slot}为主号",
                "command",
                f"/{sw_prefix}切换账号 u{sw_slot}",
                enter=True,
                style=0,
                button_id="bdon_switch_primary",
            )
        )
    if has_cloud and is_private:
        row2.append(_PAIR_BUTTON)
    rows_list = [tuple(row1)]
    if row2:
        rows_list.append(tuple(row2))
    all_buttons = [*row1, *row2]
    if (
        has_cloud
        and is_private
        and save_states
        and any(
            state in {SAVE_STATE_IMPORTED, SAVE_STATE_AUTHORIZED}
            for state in save_states.values()
        )
    ):
        row_save = (
            QQButton("查歌曲进度", "command", f"/{prefix}查歌曲进度", enter=True, style=0, button_id="bdon_song_progress"),
            QQButton("组卡", "command", f"/{prefix}组卡", enter=True, style=0, button_id="bdon_deck"),
        )
        rows_list.append(row_save)
        all_buttons.extend(row_save)
    return RichPrompt(
        plain_text=plain,
        markdown_text=escape_markdown(plain),
        buttons=tuple(all_buttons),
        rows=tuple(rows_list),
    )

def build_bind_success_prompt(
    *,
    region: str,
    profile_id: str,
    display_name: str = "",
    slot_order: int | None = None,
    is_primary: bool | None = None,
    primary_row: dict[str, Any] | None = None,
    default_region: str = "",
    invite_url: str = "",
    is_private: bool = False,
    has_cloud: bool = True,
    notice: str = "",
    save_state: str = "",
    save_notice: str = "",
) -> RichPrompt:
    """「绑定 资料ID」成功后的简短回执。"""
    label = REGIONS[region].label if region in REGIONS else region
    name_note = f"（{display_name}）" if display_name else ""
    slot_note = ""
    if isinstance(slot_order, int) and slot_order > 0:
        slot_note = f" · u{slot_order}" + ("（主号）" if is_primary is True else "")
    eprefix = region_cmd_prefix(region, default_region=default_region)

    lines = [f"已绑定 [{label}({region})] {profile_id}{name_note}{slot_note}"]
    if is_primary is False and isinstance(slot_order, int) and slot_order > 0:
        if primary_row is not None:
            pid_main = str(primary_row.get("profileId") or "").strip()
            pname_main = str(primary_row.get("displayName") or "").strip()
            main_desc = f"{pid_main}（{pname_main}）" if pname_main else pid_main
            lines.append(f"当前主号：{main_desc}；发送「{eprefix}切换账号 u{slot_order}」可设为主号。")
        else:
            lines.append(f"发送「{eprefix}切换账号 u{slot_order}」可设为主号。")
    if default_region in REGIONS and default_region != region:
        def_label = REGIONS[default_region].label
        lines.append(f"默认区服为{def_label}；可发送「默认区服 {region}」切换。")
    if save_state == SAVE_STATE_IMPORTED:
        lines.append("存档已导入。")
    elif save_state == SAVE_STATE_AUTHORIZED:
        lines.append("已配对，存档待导入。")
    elif save_state == SAVE_STATE_UNAUTHORIZED:
        lines.append("仅公开资料；存档进度/组卡请私聊发送「绑定」。")
    elif save_state == SAVE_STATE_ERROR:
        lines.append("存档状态暂不可确认。")
    if save_notice.strip():
        lines.append(save_notice.strip())
    if notice.strip():
        lines.append(notice.strip())
    plain = "\n".join(lines)

    slot_arg = (
        f" u{slot_order}"
        if is_primary is False and isinstance(slot_order, int) and slot_order > 0
        else ""
    )
    row1 = [
        QQButton(
            "查资料",
            "command",
            f"/{eprefix}查资料{slot_arg}",
            enter=True,
            style=1,
            button_id="bdon_query_profile",
        ),
    ]
    if slot_arg:
        row1.append(
            QQButton(
                "设为主号",
                "command",
                f"/{eprefix}切换账号{slot_arg}",
                enter=True,
                style=0,
                button_id="bdon_set_primary",
            )
        )
    row2: list[QQButton] = []
    if default_region in REGIONS and default_region != region:
        row2.append(
            QQButton(
                f"默认切{label[:2]}",
                "command",
                f"/默认区服 {region}",
                enter=True,
                style=0,
                button_id="bdon_switch_default",
            )
        )
    if has_cloud and is_private and save_state != SAVE_STATE_IMPORTED:
        row2.append(_PAIR_BUTTON)
    rows_list = [tuple(row1)]
    if row2:
        rows_list.append(tuple(row2))
    all_buttons = [*row1, *row2]
    if save_state in {SAVE_STATE_IMPORTED, SAVE_STATE_AUTHORIZED} and has_cloud and is_private:
        row3 = (
            QQButton("查歌曲进度", "command", f"/{eprefix}查歌曲进度{slot_arg}", enter=True, style=0, button_id="bdon_song_progress"),
            QQButton("组卡", "command", f"/{eprefix}组卡{slot_arg}", enter=True, style=0, button_id="bdon_deck"),
        )
        rows_list.append(row3)
        all_buttons.extend(row3)
    return RichPrompt(
        plain_text=plain,
        markdown_text=escape_markdown(plain),
        buttons=tuple(all_buttons),
        rows=tuple(rows_list),
    )

def build_default_region_prompt(
    *,
    current: str = "",
    rows: list[dict[str, Any]] | None = None,
    default_label: str = "",
) -> RichPrompt:
    """无参数「默认区服」展示当前设置与一键切换按钮。"""
    fallback = default_label or "未设置（默认繁中服）"
    current_text = _pref_label(current) if current in REGIONS else fallback
    plain = f"当前默认区服：{current_text}\n发送「默认区服 <tw|jp|en|kr>」或「默认区服 清除」修改。"
    row1 = (
        QQButton("繁中服 (tw)", "command", "/默认区服 tw", enter=True, style=1 if current == "tw" else 0, button_id="bdon_reg_tw"),
        QQButton("日服 (jp)", "command", "/默认区服 jp", enter=True, style=1 if current == "jp" else 0, button_id="bdon_reg_jp"),
    )
    row2 = (
        QQButton("国际服 (en)", "command", "/默认区服 en", enter=True, style=1 if current == "en" else 0, button_id="bdon_reg_en"),
        QQButton("韩服 (kr)", "command", "/默认区服 kr", enter=True, style=1 if current == "kr" else 0, button_id="bdon_reg_kr"),
    )
    rows_tuple: list[tuple[QQButton, ...]] = [row1, row2]
    all_buttons: list[QQButton] = [*row1, *row2]
    if current in REGIONS:
        row3 = (QQButton("清除默认区服", "command", "/默认区服 清除", enter=True, style=0, button_id="bdon_reg_clear"),)
        rows_tuple.append(row3)
        all_buttons.extend(row3)
    return RichPrompt(
        plain_text=plain,
        markdown_text=escape_markdown(plain),
        buttons=tuple(all_buttons),
        rows=tuple(rows_tuple),
    )

def build_switch_binding_prompt(
    rows: list[dict[str, Any]],
    *,
    prefix: str = "",
    default_region: str = "",
) -> RichPrompt:
    """无参数「切换账号」展示当前槽位并附带一键设为主号按钮。"""
    if not rows:
        plain = f"还没有绑定账号。发送「{prefix}绑定 资料ID」绑定公开资料。"
        btn = QQButton("用 ID 绑定", "command", f"/{prefix}绑定 ", enter=False, style=1, button_id="bdon_bind_id")
        return RichPrompt(plain_text=plain, markdown_text=escape_markdown(plain), buttons=(btn,), rows=((btn,),))

    lines = _format_binding_lines(rows)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        reg = str(row.get("region") or "")
        if reg in REGIONS:
            grouped.setdefault(reg, []).append(row)
    example_slot: tuple[str, int] | None = None
    for reg in _REGION_ORDER:
        reg_rows = sort_region_bindings(grouped.get(reg, ()))
        for idx, row in enumerate(reg_rows, start=1):
            if not row.get("isPrimary"):
                example_slot = (reg, idx)
                break
        if example_slot is not None:
            break
    if example_slot is None:
        first_region = next((reg for reg in _REGION_ORDER if grouped.get(reg)), "")
        if first_region:
            example_slot = (first_region, 1)
    if example_slot is not None:
        ex_prefix = region_cmd_prefix(example_slot[0], default_region=default_region)
        example = f"{ex_prefix}切换账号 u{example_slot[1]}"
    else:
        example = f"{prefix}切换账号 u1"
    plain = (
        "选择要设为主号的账号：\n"
        + "\n".join(lines)
        + f"\n发送「{example}」指定。"
    )

    switch_buttons: list[QQButton] = []
    for reg in _REGION_ORDER:
        reg_rows = sort_region_bindings(grouped.get(reg, ()))
        eprefix = region_cmd_prefix(reg, default_region=default_region)
        reg_short = REGIONS[reg].label[:2]
        for idx, row in enumerate(reg_rows, start=1):
            if not row.get("isPrimary"):
                switch_buttons.append(
                    QQButton(
                        f"设{reg_short} u{idx}为主号",
                        "command",
                        f"/{eprefix}切换账号 u{idx}",
                        enter=True,
                        style=0,
                        button_id=f"bdon_sw_{reg}_{idx}",
                    )
                )
    if not switch_buttons:
        switch_buttons.append(QQButton("查资料", "command", f"/{prefix}查资料", enter=True, style=1, button_id="bdon_profile"))
    return RichPrompt(
        plain_text=plain,
        markdown_text=escape_markdown(plain),
        buttons=tuple(switch_buttons),
        per_row=2,
    )

def build_unbind_prompt(
    rows: list[dict[str, Any]],
    *,
    prefix: str = "",
    default_region: str = "",
) -> RichPrompt:
    """无参数「解绑存档」且有多个槽位时，列出槽位与一键解绑按钮。"""
    lines = _format_binding_lines(rows)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        reg = str(row.get("region") or "")
        if reg in REGIONS:
            grouped.setdefault(reg, []).append(row)
    first_region = next((reg for reg in _REGION_ORDER if grouped.get(reg)), "")
    ex_prefix = (
        region_cmd_prefix(first_region, default_region=default_region)
        if first_region
        else prefix
    )
    plain = (
        "请选择要解绑的账号槽位（不撤销 MoeNotes 授权）：\n"
        + "\n".join(lines)
        + f"\n发送「{ex_prefix}解绑存档 u1」或「{ex_prefix}解绑存档 全部」。"
    )
    buttons: list[QQButton] = []
    for reg in _REGION_ORDER:
        reg_rows = sort_region_bindings(grouped.get(reg, ()))
        eprefix = region_cmd_prefix(reg, default_region=default_region)
        reg_short = REGIONS[reg].label[:2]
        for idx, _row in enumerate(reg_rows, start=1):
            buttons.append(
                QQButton(
                    f"解绑{reg_short} u{idx}",
                    "command",
                    f"/{eprefix}解绑存档 u{idx}",
                    enter=True,
                    style=0,
                    button_id=f"bdon_unbind_{reg}_{idx}",
                )
            )
    if not buttons:
        buttons.append(QQButton("绑定列表", "command", "/绑定列表", enter=True, style=1, button_id="bdon_list_bindings"))
    return RichPrompt(
        plain_text=plain,
        markdown_text=escape_markdown(plain),
        buttons=tuple(buttons),
        per_row=2,
    )

def build_unbound_action_prompt(
    message: str,
    *,
    prefix: str = "",
    invite_url: str = "",
    is_private: bool = False,
    has_cloud: bool = True,
    allow_id_bind: bool = True,
) -> RichPrompt:
    """在查资料/进度/组卡提示未绑定时附带「用 ID 绑定」等按钮。"""
    row1: list[QQButton] = []
    if has_cloud and is_private:
        row1.append(_PAIR_BUTTON)
    if allow_id_bind:
        row1.append(
            QQButton(
                "用 ID 绑定",
                "command",
                f"/{prefix}绑定 ",
                enter=False,
                style=0 if (has_cloud and is_private) else 1,
                button_id="bdon_bind_id",
            )
        )
    if not row1:
        row1.append(
            QQButton(
                "绑定列表",
                "command",
                "/绑定列表",
                enter=True,
                style=0,
                button_id="bdon_list_bindings",
            )
        )
    if has_cloud and "配对" not in message:
        message = f"{message}\n{_PAIR_HINT}"
    return RichPrompt(
        plain_text=message,
        markdown_text=escape_markdown(message),
        buttons=tuple(row1),
        rows=(tuple(row1),),
    )

def build_bind_error_prompt(
    message: str,
    *,
    prefix: str = "",
    code: str = "",
) -> RichPrompt:
    """绑定格式/不存在/上限报错时附带重试或列表解绑按钮。"""
    if code == "binding_limit_exceeded":
        buttons = (
            QQButton("绑定列表", "command", "/绑定列表", enter=True, style=1, button_id="bdon_list_bindings"),
            QQButton("解绑账号", "command", f"/{prefix}解绑存档 ", enter=False, style=0, button_id="bdon_unbind"),
        )
    else:
        buttons = (
            QQButton("重新输入 ID", "command", f"/{prefix}绑定 ", enter=False, style=1, button_id="bdon_retry_bind"),
            QQButton("绑定引导", "command", f"/{prefix}绑定", enter=True, style=0, button_id="bdon_bind_guide"),
        )
    return RichPrompt(
        plain_text=message,
        markdown_text=escape_markdown(message),
        buttons=buttons,
        per_row=2,
    )


def build_save_error_prompt(
    message: str,
    *,
    code: str = "",
    prefix: str = "",
    invite_url: str = "",
    is_private: bool = False,
) -> RichPrompt:
    """存档授权/限额类报错提示，按错误码附带对应修复按钮。"""
    if code in {"proof_required", "binding_scope_required"}:
        message += "\n" + _PAIR_HINT
        if not is_private:
            return RichPrompt(plain_text=message)
        buttons: list[QQButton] = [_PAIR_BUTTON]
        buttons.append(QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings"))
        return RichPrompt(
            plain_text=message,
            markdown_text=escape_markdown(message),
            buttons=tuple(buttons),
            per_row=2,
        )
    if code == "binding_limit_exceeded":
        return build_bind_error_prompt(message, prefix=prefix, code=code)
    return RichPrompt(plain_text=message)
