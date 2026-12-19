"""用户绑定流程与 QQ 官机引导交互文案/按钮构建器。

仅支持私聊通过 MoeNotes 一次性配对链接绑定并自动同步存档：
- 私聊「绑定」/「绑定 MoeNotes」直接下发一次性网页选档确认链接，是唯一的绑定与存档配对入口；
- 群聊发送「绑定」一律引导前往私聊配对（群内查公开资料可使用「查资料 资料ID」）；
- 已绑定用户可通过「绑定列表」查看账号槽位与存档状态，并附带快捷操作按钮；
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
    for row in results[:20]:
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
    if len(results) > 20:
        lines.append(
            f"…… 其余 {len(results) - 20} 条未显示（共 {len(results)} 条结果）。"
        )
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
        parts.append(f"可发送「{prefix}查歌曲进度」「{prefix}查箱」或「{prefix}组卡」，更新游戏存档后可发「{prefix}更新存档」")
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
    save_times: dict[int, str] | None = None,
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
        for idx, row in enumerate(sort_region_bindings(reg_rows[:20]), start=1):
            mark = " ★主号" if row.get("isPrimary") else ""
            name = str(row.get("displayName") or "").strip()[:32]
            name_part = f"（{name}）" if name else ""
            bid = row.get("id")
            state = _save_state_label(
                save_states.get(bid) if isinstance(save_states, dict) and isinstance(bid, int) else None
            )
            time_text = (
                str(save_times.get(bid) or "").strip()[:32]
                if isinstance(save_times, dict) and isinstance(bid, int)
                else ""
            )
            state_part = f" · {state}" if state else ""
            if time_text:
                state_part = f"{state_part}（{time_text}）" if state_part else f" · {time_text}"
            profile_text = str(row.get('profileId', '?') or '?')[:64]
            lines.append(
                f"u{idx} [{REGIONS[reg].label}({reg})] {profile_text}{name_part}{mark}{state_part}"
            )
    return lines

def _format_binding_md_lines(
    rows: list[dict[str, Any]],
    *,
    save_states: dict[int, str] | None = None,
    save_times: dict[int, str] | None = None,
) -> list[str]:
    return [
        escape_markdown(line)
        for line in _format_binding_lines(rows, save_states=save_states, save_times=save_times)
    ]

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


def build_private_only_bind_prompt(
    *,
    prefix: str = "",
    has_cloud: bool = True,
    notice: str = "",
) -> RichPrompt:
    """群聊触发「绑定」时统一引导前往私聊获取配对链接。"""
    if has_cloud:
        plain = (
            "绑定仅限私聊：请私聊发送「绑定」获取 MoeNotes 一次性配对链接，选档确认后自动绑定并同步存档。\n"
            f"群内临时查询公开资料请发送「{prefix}查资料 资料ID」。{notice}"
        )
    else:
        plain = (
            "绑定仅限私聊，且需管理员配置 ournotes-cloud 后私聊发送「绑定」配对 MoeNotes 存档。\n"
            f"群内临时查询公开资料请发送「{prefix}查资料 资料ID」。{notice}"
        )
    return RichPrompt(plain_text=plain, markdown_text=escape_markdown(plain))


def build_bind_onboarding_prompt(
    *,
    prefix: str = "",
    invite_url: str = "",
    is_private: bool = False,
    has_cloud: bool = True,
    notice: str = "",
) -> RichPrompt:
    """未绑定用户发送无参数「绑定 / 绑定存档」时的简短引导。"""
    if not is_private:
        return build_private_only_bind_prompt(
            prefix=prefix, has_cloud=has_cloud, notice=notice
        )
    if has_cloud:
        plain = (
            "还没有绑定游戏账号。\n"
            f"请发送「{prefix}绑定」获取 MoeNotes 一次性配对链接，选档确认后自动绑定并同步存档。\n"
            f"临时查公开资料：发送「{prefix}查资料 资料ID」。{notice}"
        )
        buttons: tuple[QQButton, ...] = (_PAIR_BUTTON,)
    else:
        plain = (
            "当前仅支持通过 MoeNotes 链接配对绑定并同步存档，请先由管理员配置 ournotes-cloud 后端。\n"
            f"临时查公开资料：发送「{prefix}查资料 资料ID」。{notice}"
        )
        buttons = ()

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
    save_times: dict[int, str] | None = None,
    save_notice: str = "",
) -> RichPrompt:
    """已绑定用户的账号列表（Haruki 风格一行一个账号）。"""
    pref = _pref_label(default_region)
    if not rows:
        if has_cloud:
            plain = (
                "还没有绑定账号。请私聊发送「绑定」获取 MoeNotes 链接配对并同步存档；"
                f"临时查公开资料可发送「{prefix}查资料 资料ID」。{notice}"
            )
        else:
            plain = (
                "还没有绑定账号。绑定与同步存档需管理员配置 ournotes-cloud 后私聊发送「绑定」配对；"
                f"临时查公开资料可发送「{prefix}查资料 资料ID」。{notice}"
            )
        buttons = (_PAIR_BUTTON,) if (has_cloud and is_private) else ()
        return RichPrompt(
            plain_text=plain,
            markdown_text=escape_markdown(plain),
            buttons=buttons,
        )

    lines = _format_binding_lines(rows, save_states=save_states, save_times=save_times)
    plain_lines = [f"已绑定的游戏账号（默认区服：{pref}）：", *lines]
    save_hint = _save_state_hint(save_states, prefix)
    if save_hint:
        plain_lines.append(save_hint)
    if save_notice.strip():
        plain_lines.append(save_notice.strip())
    if has_cloud:
        footer = (
            "添加/同步账号：发送「绑定」配对 MoeNotes"
            if is_private
            else "添加/同步账号：请私聊发送「绑定」配对 MoeNotes"
        )
        plain_lines.append(footer)
    if notice.strip():
        plain_lines.append(notice.strip())
    plain = "\n".join(plain_lines)

    row1: list[QQButton] = [
        QQButton("查资料", "command", f"/{prefix}查资料", enter=True, style=1, button_id="bdon_profile"),
    ]
    if has_cloud and is_private:
        row1.append(_PAIR_BUTTON)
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
            QQButton("更新存档", "command", f"/{prefix}更新存档", enter=True, style=0, button_id="bdon_refresh_save"),
        )
        rows_list.append(row_save)
        all_buttons.extend(row_save)
    elif has_cloud and is_private:
        btn_refresh = QQButton("更新存档", "command", f"/{prefix}更新存档", enter=True, style=0, button_id="bdon_refresh_save")
        rows_list.append((btn_refresh,))
        all_buttons.append(btn_refresh)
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
        plain = f"还没有绑定账号。请私聊发送「绑定」获取 MoeNotes 链接配对并同步存档。"
        return RichPrompt(plain_text=plain, markdown_text=escape_markdown(plain))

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
    button_commands: dict[int, str] | None = None,
) -> RichPrompt:
    """无参数「解绑存档」且有多个槽位时，列出槽位与安全选择按钮。"""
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
        for idx, row in enumerate(reg_rows, start=1):
            bid = row.get("id")
            data = (
                button_commands.get(bid)
                if isinstance(button_commands, dict) and isinstance(bid, int)
                else None
            )
            if data:
                buttons.append(
                    QQButton(
                        f"选择{reg_short} u{idx}",
                        "command",
                        data,
                        enter=True,
                        style=0,
                        button_id=f"bdon_unbind_{reg}_{idx}",
                    )
                )
            elif button_commands is None:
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
    if len(rows) > 1 or not buttons:
        all_data = (
            button_commands.get(0)
            if isinstance(button_commands, dict)
            else None
        )
        if all_data:
            buttons.append(
                QQButton(
                    "解绑全部",
                    "command",
                    all_data,
                    enter=True,
                    style=0,
                    button_id="bdon_unbind_all",
                )
            )
        elif button_commands is None:
            buttons.append(
                QQButton(
                    "解绑全部",
                    "command",
                    f"/{ex_prefix}解绑存档 全部",
                    enter=False,
                    style=0,
                    button_id="bdon_unbind_all",
                )
            )
    return RichPrompt(
        plain_text=plain,
        markdown_text=escape_markdown(plain),
        buttons=tuple(buttons),
        per_row=2,
    )

def build_unbind_confirmation_prompt(
    rows: dict[str, Any] | list[dict[str, Any]],
    *,
    confirm_data: str,
    cancel_data: str,
) -> RichPrompt:
    """Explain the irreversible cloud deletion before exposing confirm/cancel."""
    targets = [rows] if isinstance(rows, dict) else list(rows)
    lines = ["请确认要解绑以下账号："]
    for row in targets:
        region = str(row.get("region") or "")
        profile_id = str(row.get("profileId") or "")
        display_id = (
            profile_id
            if region in REGIONS and validate_profile_id(region, profile_id) == profile_id
            else "（资料 ID 已隐藏）"
        )
        slot = row.get("slotOrder")
        slot_label = f" u{slot}" if type(slot) is int and slot > 0 else ""
        display_name = " ".join(str(row.get("displayName") or "").split())[:48]
        name_part = f"（{display_name}）" if display_name else ""
        region_label = REGIONS[region].label if region in REGIONS else region
        lines.append(f"{region_label}（{region}）{slot_label} · {display_id}{name_part}")
    lines.append("确认后会删除该绑定对应的云端存档快照（如有）和组卡任务历史，且无法恢复。")
    lines.append("此操作不会撤销 MoeNotes 平台授权。")
    plain = "\n".join(lines)
    return RichPrompt(
        plain_text=plain,
        markdown_text=escape_markdown(plain),
        buttons=(
            QQButton(
                "确认解绑",
                "command",
                confirm_data,
                enter=True,
                style=1,
                button_id="bdon_unbind_confirm",
            ),
            QQButton(
                "取消",
                "command",
                cancel_data,
                enter=True,
                style=0,
                button_id="bdon_unbind_cancel",
            ),
        ),
        per_row=2,
    )


def build_unbound_action_prompt(
    message: str,
    *,
    prefix: str = "",
    invite_url: str = "",
    is_private: bool = False,
    has_cloud: bool = True,
    allow_id_bind: bool = False,
) -> RichPrompt:
    """在查资料/进度/组卡提示未绑定时附带私聊配对按钮。"""
    row1: list[QQButton] = []
    if has_cloud and is_private:
        row1.append(_PAIR_BUTTON)
    if has_cloud and "配对" not in message:
        message = f"{message}\n{_PAIR_HINT}"
    return RichPrompt(
        plain_text=message,
        markdown_text=escape_markdown(message),
        buttons=tuple(row1),
        rows=(tuple(row1),) if row1 else None,
    )

def build_bind_error_prompt(
    message: str,
    *,
    prefix: str = "",
    code: str = "",
) -> RichPrompt:
    """绑定异常或提示仅支持链接配对时附带引导/列表按钮。"""
    if code == "binding_limit_exceeded":
        buttons: tuple[QQButton, ...] = (
            QQButton("绑定列表", "command", "/绑定列表", enter=True, style=1, button_id="bdon_list_bindings"),
            QQButton("解绑账号", "command", f"/{prefix}解绑存档 ", enter=False, style=0, button_id="bdon_unbind"),
        )
    else:
        buttons = (
            _PAIR_BUTTON,
            QQButton("绑定列表", "command", "/绑定列表", enter=True, style=0, button_id="bdon_list_bindings"),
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
