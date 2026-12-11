"""用户绑定流程与 QQ 官机引导交互文案/按钮构建器。

参考 StarMoe-org/moebot-sekai 的绑定引导设计：
- 无参数「绑定 / 绑定存档」按当前绑定状态分流：未绑定给出分步引导与「用 ID 绑定」/
  「授权存档页」按钮；已绑定直接展示账号槽位与快捷操作按钮；
- 绑定成功后提示槽位、主号状态、默认区服覆盖关系及下一步查询/导入按钮；
- 「绑定列表」「切换账号」「默认区服」「解绑」及各功能未绑定/未授权提示统一附带
  可点击指令/跳转按钮，在非官机或未开通权限的机器人上自动回退为纯文本。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .constants import REGIONS
from .qq_buttons import QQButton, RichPrompt, escape_markdown

_REGION_ORDER = ("tw", "jp", "en", "kr")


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
    return "未设置（默认 cn / 繁中服简体）"


def _format_binding_lines(rows: list[dict[str, Any]], *, show_slot_hint: bool = True) -> list[str]:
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
        lines.append(f"[{REGIONS[reg].label} / {reg}]")
        for idx, row in enumerate(sort_region_bindings(reg_rows), start=1):
            mark = " [主号]" if row.get("isPrimary") else ""
            name = str(row.get("displayName") or "").strip()
            name_part = f"（{name}）" if name else ""
            lines.append(f"  u{idx}{mark}  {row.get('profileId', '?')}{name_part}")
    if show_slot_hint and lines:
        lines.append("查询指定槽位：查资料 u2 / 组卡 u2 ...；切换主号：切换账号 u2")
    return lines


def _format_binding_md_lines(rows: list[dict[str, Any]]) -> list[str]:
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
        lines.append(f"**{escape_markdown(REGIONS[reg].label)} ({reg})**")
        for idx, row in enumerate(sort_region_bindings(reg_rows), start=1):
            mark = " ★主号" if row.get("isPrimary") else ""
            name = str(row.get("displayName") or "").strip()
            name_part = f"（{escape_markdown(name)}）" if name else ""
            pid = escape_markdown(str(row.get("profileId", "?")))
            lines.append(f"- `u{idx}`{mark} `{pid}`{name_part}")
    return lines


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
    """未绑定用户发送无参数「绑定 / 绑定存档」时的分步引导提示。"""
    cmd_hint = f"/{prefix}绑定 "
    plain_lines = [
        "【绑定账号引导】",
        f"1. 用资料 ID 绑定（群聊/私聊均可）：发送「{prefix}绑定 你的资料ID」，同区支持多账号槽位，末尾加「主号」可设为主号。",
        "   · 繁中服（tw）：2 开头 11 位数字（自动识别）",
        "   · 国际服（en）：3 开头 11 位数字（自动识别）",
        "   · 韩服（kr）：4 开头 11 位数字（自动识别）",
        "   · 日服（jp）：纯数字 ID（如 jp 绑定 123456）",
    ]
    if has_cloud:
        plain_lines.append(
            "2. 使用私有存档与组卡（仅私聊）：请先用同一 StarMoe 通行证在 bdon.moe/account 授权存档（saves:read），再私聊发送「导入存档」。"
        )
        if is_private and invite_url:
            plain_lines.append(f"授权存档页：{invite_url}")
    plain = "\n".join(plain_lines) + notice

    md_lines = [
        "**绑定 Our Notes 账号**",
        f"发送 `{prefix}绑定 资料ID` 即可绑定公开资料书签（加 `主号` 可直接设为该区服主号）：",
        "- **繁中服 (tw)**：`2` 开头 11 位数字（自动识别）",
        "- **国际服 (en)**：`3` 开头 11 位数字（自动识别）",
        "- **韩服 (kr)**：`4` 开头 11 位数字（自动识别）",
        "- **日服 (jp)**：纯数字 ID（建议加 `jp ` 前缀，如 `jp 绑定 123456`）",
    ]
    if has_cloud:
        md_lines.append(
            "\n**使用存档进度与智能组卡（仅限私聊）**\n"
            "请先用同一 StarMoe 通行证在授权页开启存档授权（`saves:read`），再私聊发送 `导入存档`。"
        )
    if notice.strip():
        md_lines.append("\n" + escape_markdown(notice.strip()))

    row1: list[QQButton] = []
    if has_cloud and invite_url:
        row1.append(QQButton("授权存档页", "link", invite_url, style=1, button_id="bdon_auth_link"))
        row1.append(
            QQButton(
                "用 ID 绑定",
                "command",
                cmd_hint,
                enter=False,
                style=0,
                unsupport_tips=f"请发送 {prefix}绑定 你的资料ID",
                button_id="bdon_bind_id",
            )
        )
    else:
        row1.append(
            QQButton(
                "用 ID 绑定",
                "command",
                cmd_hint,
                enter=False,
                style=1,
                unsupport_tips=f"请发送 {prefix}绑定 你的资料ID",
                button_id="bdon_bind_id",
            )
        )
    row2 = [
        QQButton("默认区服", "command", "/默认区服", enter=True, style=0, button_id="bdon_default_region"),
        QQButton("查看帮助", "command", "/帮助", enter=True, style=0, button_id="bdon_help"),
    ]
    return RichPrompt(
        plain_text=plain,
        markdown_text="\n".join(md_lines),
        buttons=(*row1, *row2),
        rows=(tuple(row1), tuple(row2)),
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
) -> RichPrompt:
    """已绑定用户发送无参数「绑定 / 绑定存档」或「绑定列表」时的账号面板。"""
    pref = _pref_label(default_region)
    if not rows:
        plain = (
            f"当前在{'该区服' if selected_region else '云端'}还没有绑定任何账号。\n"
            f"个人默认区服：{pref}\n"
            f"发送「{prefix}绑定存档 资料ID」即可绑定。{notice}"
        )
        md = (
            f"**尚未绑定账号**\n"
            f"个人默认区服：{escape_markdown(pref)}\n"
            f"点击下方按钮填入 `{prefix}绑定 ` 并补上游戏资料 ID 发送即可完成绑定。"
        )
        if notice.strip():
            md += "\n\n" + escape_markdown(notice.strip())
        row1 = [
            QQButton("用 ID 绑定", "command", f"/{prefix}绑定 ", enter=False, style=1, button_id="bdon_bind_id"),
            QQButton("默认区服", "command", "/默认区服", enter=True, style=0, button_id="bdon_default_region"),
        ]
        buttons: list[QQButton] = list(row1)
        row_list: list[tuple[QQButton, ...]] = [tuple(row1)]
        if has_cloud and is_private and invite_url:
            row2 = (QQButton("授权存档页", "link", invite_url, style=1, button_id="bdon_auth_link"),)
            row_list.append(row2)
            buttons.extend(row2)
        return RichPrompt(
            plain_text=plain,
            markdown_text=md,
            buttons=tuple(buttons),
            rows=tuple(row_list),
        )

    body_lines = _format_binding_lines(rows, show_slot_hint=True)
    plain = f"当前云端绑定（默认区服：{pref}）：\n" + "\n".join(body_lines) + notice

    md_lines = [f"**当前已绑定账号**（默认区服：{escape_markdown(pref)}）"]
    md_lines.extend(_format_binding_md_lines(rows))
    md_lines.append("\n可继续发送 `绑定 资料ID [主号]` 添加槽位，或点击下方快捷操作。")
    if notice.strip():
        md_lines.append("\n" + escape_markdown(notice.strip()))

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
    else:
        row2.append(QQButton("默认区服", "command", "/默认区服", enter=True, style=0, button_id="bdon_default_region"))

    if has_cloud and is_private:
        row2.append(QQButton("导入存档", "command", f"/{prefix}导入存档", enter=True, style=0, button_id="bdon_import"))
    elif switchable is not None:
        row2.append(QQButton("默认区服", "command", "/默认区服", enter=True, style=0, button_id="bdon_default_region"))

    row_list = [tuple(row1), tuple(row2)]
    all_buttons = [*row1, *row2]
    if has_cloud and is_private and invite_url:
        row3 = (QQButton("授权存档页", "link", invite_url, style=1, button_id="bdon_auth_link"),)
        row_list.append(row3)
        all_buttons.extend(row3)

    return RichPrompt(
        plain_text=plain,
        markdown_text="\n".join(md_lines),
        buttons=tuple(all_buttons),
        rows=tuple(row_list),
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
) -> RichPrompt:
    """「绑定存档 <ID>」成功后的反馈、主号/区服提醒与下一步按钮。"""
    label = REGIONS[region].label if region in REGIONS else region
    name_note = f"（{display_name}）" if display_name else ""
    slot_note = f" · 槽位 u{slot_order}" if isinstance(slot_order, int) and slot_order > 0 else ""
    if is_primary is True:
        slot_note += "（主号）"

    eprefix = region_cmd_prefix(region, default_region=default_region)
    slot_arg = f" u{slot_order}" if isinstance(slot_order, int) and slot_order > 0 and is_primary is False else ""

    extra_notes: list[str] = []
    if is_primary is False and isinstance(slot_order, int) and slot_order > 0:
        if primary_row is not None:
            pid_main = str(primary_row.get("profileId") or "").strip()
            pname_main = str(primary_row.get("displayName") or "").strip()
            main_desc = f"{pid_main}（{pname_main}）" if pname_main else pid_main
            extra_notes.append(
                f"当前{label}默认查询仍使用主号 {main_desc}；"
                f"发送「{eprefix}切换账号 u{slot_order}」可改为主号，或发送「{eprefix}查资料 u{slot_order}」单独查询。"
            )
        else:
            extra_notes.append(
                f"当前槽位不是主号；发送「{eprefix}切换账号 u{slot_order}」可设为主号。"
            )

    if default_region in REGIONS and default_region != region:
        def_label = REGIONS[default_region].label
        extra_notes.append(
            f"提示：你的个人默认区服当前为{def_label}（{default_region}），"
            f"不带区服前缀的指令仍会优先查{def_label}；如需默认查{label}，可发送「默认区服 {region}」。"
        )

    note = (
        "绑定只保存公开书签，不代表已授权存档；使用存档请用同一 StarMoe 通行证"
        "在 bdon.moe 账号页授权。"
    )
    if is_private and has_cloud and invite_url:
        note += f" 平台授权页：{invite_url}"

    plain_parts = [f"已绑定{label}公开资料 {profile_id}{name_note}{slot_note}。"]
    plain_parts.extend(extra_notes)
    plain_parts.append(note)
    plain_text = " ".join(plain_parts[:1]) + ("\n" + "\n".join(plain_parts[1:]) if len(plain_parts) > 1 else "") + notice

    md_lines = [
        f"**✅ 已绑定 {escape_markdown(label)}公开资料**",
        f"- 资料 ID：`{escape_markdown(profile_id)}`{escape_markdown(name_note)}",
    ]
    if isinstance(slot_order, int) and slot_order > 0:
        primary_tag = " ★主号" if is_primary else "（非主号）"
        md_lines.append(f"- 槽位：`u{slot_order}`{primary_tag}")
    for item in extra_notes:
        md_lines.append(f"- {escape_markdown(item)}")
    md_lines.append(
        "\n绑定仅保存公开资料书签；若需查询打歌进度或组卡，请先在授权页开启存档授权，并在私聊发送 `导入存档`。"
    )
    if notice.strip():
        md_lines.append("\n" + escape_markdown(notice.strip()))

    row1 = [
        QQButton("查资料", "command", f"/{eprefix}查资料{slot_arg}", enter=True, style=1, button_id="bdon_query_profile"),
    ]
    if is_primary is False and isinstance(slot_order, int) and slot_order > 0:
        row1.append(
            QQButton("设为主号", "command", f"/{eprefix}切换账号 u{slot_order}", enter=True, style=0, button_id="bdon_set_primary")
        )
    else:
        row1.append(QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings"))

    row2: list[QQButton] = []
    if default_region in REGIONS and default_region != region:
        row2.append(
            QQButton(f"默认切{label[:2]}", "command", f"/默认区服 {region}", enter=True, style=0, button_id="bdon_switch_default")
        )
    if has_cloud and is_private:
        row2.append(
            QQButton("导入存档", "command", f"/{eprefix}导入存档{slot_arg}", enter=True, style=0, button_id="bdon_import_save")
        )
        if invite_url:
            row2.append(QQButton("授权存档页", "link", invite_url, style=1, button_id="bdon_auth_link"))
    elif not row2 and is_primary is False:
        row2.append(QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings"))

    row_list: list[tuple[QQButton, ...]] = [tuple(row1)]
    all_buttons = list(row1)
    if row2:
        row_list.append(tuple(row2))
        all_buttons.extend(row2)

    return RichPrompt(
        plain_text=plain_text,
        markdown_text="\n".join(md_lines),
        buttons=tuple(all_buttons),
        rows=tuple(row_list),
    )


def build_default_region_prompt(
    *,
    current: str = "",
    rows: list[dict[str, Any]] | None = None,
) -> RichPrompt:
    """无参数「默认区服」展示当前设置与一键切换按钮。"""
    current_text = _pref_label(current) if current in REGIONS else "未设置（使用插件全局默认 cn / 繁中服简体）"
    extra_hint = ""
    if not current and rows:
        regions = []
        for row in rows:
            reg = str(row.get("region") or "")
            if reg in REGIONS and reg not in regions:
                regions.append(reg)
        if len(regions) == 1 and regions[0] != "tw":
            only = regions[0]
            extra_hint = f"\n提示：你目前只绑定了{REGIONS[only].label}（{only}）账号，可点击下方按钮设为默认区服。"

    plain = (
        f"当前个人默认区服：{current_text}{extra_hint}\n"
        "修改用法：默认区服 <tw|jp|en|kr> 或「默认区服 清除」"
    )
    md = (
        f"**个人默认区服设置**\n"
        f"当前：{escape_markdown(current_text)}"
        f"{escape_markdown(extra_hint)}\n\n"
        f"点击下方按钮即可切换不带区服前缀时的默认服务器："
    )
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
        markdown_text=md,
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
        plain = f"当前还没有绑定任何账号；请先发送「{prefix}绑定存档 资料ID」绑定。"
        md = f"**尚未绑定账号**\n请先发送 `{prefix}绑定 资料ID` 绑定账号后再切换主号。"
        btn = QQButton("用 ID 绑定", "command", f"/{prefix}绑定 ", enter=False, style=1, button_id="bdon_bind_id")
        return RichPrompt(plain_text=plain, markdown_text=md, buttons=(btn,), rows=((btn,),))

    body_lines = _format_binding_lines(rows, show_slot_hint=False)
    plain = (
        f"用法：{prefix}切换账号 <u1..uN | 资料ID>\n"
        + "\n".join(body_lines)
    )
    md_lines = ["**选择要设为主号的账号**"]
    md_lines.extend(_format_binding_md_lines(rows))
    md_lines.append(f"\n也可发送 `{prefix}切换账号 u2` 或资料 ID 指定。")

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        reg = str(row.get("region") or "")
        if reg in REGIONS:
            grouped.setdefault(reg, []).append(row)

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
        switch_buttons.append(QQButton("添加账号", "command", f"/{prefix}绑定 ", enter=False, style=0, button_id="bdon_add_bind"))
    return RichPrompt(
        plain_text=plain,
        markdown_text="\n".join(md_lines),
        buttons=tuple(switch_buttons),
        per_row=2,
    )


def build_unbound_action_prompt(
    message: str,
    *,
    prefix: str = "",
    invite_url: str = "",
    is_private: bool = False,
    has_cloud: bool = True,
) -> RichPrompt:
    """在查资料/进度/导入/组卡提示未绑定时附带「用 ID 绑定」等按钮。"""
    row1: list[QQButton] = [
        QQButton("用 ID 绑定", "command", f"/{prefix}绑定 ", enter=False, style=1, button_id="bdon_bind_id"),
        QQButton("绑定引导", "command", f"/{prefix}绑定", enter=True, style=0, button_id="bdon_bind_guide"),
    ]
    all_buttons = list(row1)
    row_list: list[tuple[QQButton, ...]] = [tuple(row1)]
    if has_cloud and is_private and invite_url:
        row2 = (QQButton("授权存档页", "link", invite_url, style=1, button_id="bdon_auth_link"),)
        row_list.append(row2)
        all_buttons.extend(row2)
    return RichPrompt(
        plain_text=message,
        markdown_text=escape_markdown(message),
        buttons=tuple(all_buttons),
        rows=tuple(row_list),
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
    if code in {"proof_required", "binding_scope_required"} and is_private:
        buttons: list[QQButton] = []
        if invite_url:
            buttons.append(QQButton("授权存档页", "link", invite_url, style=1, button_id="bdon_auth_link"))
        buttons.append(QQButton("重新导入存档", "command", f"/{prefix}导入存档", enter=True, style=0, button_id="bdon_import"))
        return RichPrompt(
            plain_text=message,
            markdown_text=escape_markdown(message),
            buttons=tuple(buttons),
            per_row=2,
        )
    if code == "binding_limit_exceeded":
        return build_bind_error_prompt(message, prefix=prefix, code=code)
    return RichPrompt(plain_text=message)
