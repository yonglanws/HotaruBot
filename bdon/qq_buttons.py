"""QQ 官方机器人（qq_official / qq_official_webhook）Markdown + 按钮适配与降级发送。

优先通过 ``astrbot_plugin_qqoffice_expand`` SDK v1 的 ``for_event(event).send_rich()``
发送，未安装或未就绪时回退到直接调用 ``botpy`` API（``post_group_message`` /
``post_c2c_message``）；当平台拒绝 Markdown、外链按钮或 Keyboard 时按级降级，最终
兜底为 AstrBot 原生 ``event.plain_result()``。
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from astrbot.api import logger

QQ_OFFICIAL_PLATFORMS = frozenset({"qq_official", "qq_official_webhook"})
QQOFFICE_PLUGIN_NAME = "astrbot_plugin_qqoffice_expand"

_GUILD_RAW_CLASS_NAMES = frozenset({"Message", "DirectMessage"})
_CAPABILITY_CACHE_TTL = 600.0
_MAX_LABEL_CHARS = 18
_MAX_ROWS = 5
_MAX_PER_ROW = 5

_MD_ESCAPE_CHARS = frozenset("\\*_~`[]()>#+-!|")


@dataclass(frozen=True, slots=True)
class QQButton:
    """单个 QQ 官机按钮描述（跳转链接或指令按钮）。"""

    label: str
    kind: Literal["command", "link"]
    data: str
    enter: bool = False
    style: int | None = None
    unsupport_tips: str = "当前 QQ 版本不支持按钮，请直接发送对应指令"
    button_id: str = ""


@dataclass(frozen=True, slots=True)
class RichPrompt:
    """同时携带纯文本兜底、Markdown 正文与按钮组的回复载体。"""

    plain_text: str
    markdown_text: str | None = None
    buttons: tuple[QQButton, ...] = ()
    rows: tuple[tuple[QQButton, ...], ...] | None = None
    per_row: int = 2


def escape_markdown(text: str) -> str:
    """转义普通文字中的 Markdown 元字符，防止昵称/符号破坏排版。"""
    if not text:
        return ""
    out: list[str] = []
    for ch in text:
        if ch in _MD_ESCAPE_CHARS:
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def is_guild_event(event: Any) -> bool:
    """判断是否为 QQ 频道或频道私信事件（频道不走群/C2C 键盘发送）。"""
    message_obj = getattr(event, "message_obj", None)
    raw = getattr(message_obj, "raw_message", None)
    if raw is None:
        return False
    if type(raw).__name__ in _GUILD_RAW_CLASS_NAMES:
        return True
    if getattr(raw, "scene", None) == "guild":
        return True
    guild_id = raw.get("guild_id") if isinstance(raw, dict) else getattr(raw, "guild_id", None)
    return bool(guild_id)


def is_qq_official_event(event: Any) -> bool:
    """判断事件是否来自可发送内联键盘的 QQ 官方群聊/单聊适配器。"""
    getter = getattr(event, "get_platform_name", None)
    if not callable(getter):
        return False
    try:
        platform = str(getter() or "").strip().lower()
    except Exception:  # noqa: BLE001
        return False
    if platform not in QQ_OFFICIAL_PLATFORMS:
        return False
    return not is_guild_event(event)


def resolve_c2c_openid(event: Any) -> str:
    """按优先级提取 C2C 原始 openid，兼容 qqofficial_bind 的 per_user_replace 替换。"""
    get_extra = getattr(event, "get_extra", None)
    if callable(get_extra):
        try:
            extra_openid = get_extra("mzkbot_openid")
            if extra_openid:
                return str(extra_openid).strip()
        except Exception:  # noqa: BLE001
            pass

    mo = getattr(event, "message_obj", None)
    sender = getattr(mo, "sender", None)
    original_openid = getattr(sender, "original_openid", None)
    if original_openid:
        return str(original_openid).strip()

    raw = getattr(mo, "raw_message", None)
    if raw is not None:
        raw_author = raw.get("author") if isinstance(raw, dict) else getattr(raw, "author", None)
        raw_openid = (
            (raw_author.get("user_openid") if isinstance(raw_author, dict) else getattr(raw_author, "user_openid", None))
            if raw_author is not None
            else None
        )
        if not raw_openid:
            raw_openid = raw.get("user_openid") if isinstance(raw, dict) else getattr(raw, "user_openid", None)
        if raw_openid:
            return str(raw_openid).strip()

    session_id = getattr(mo, "session_id", None)
    if session_id:
        return str(session_id).strip()

    get_sender = getattr(event, "get_sender_id", None)
    if callable(get_sender):
        try:
            return str(get_sender() or "").strip()
        except Exception:  # noqa: BLE001
            return ""
    return ""


def resolve_scene_and_target(event: Any) -> tuple[str, str]:
    """返回 ``("group", group_openid)``、``("c2c", user_openid)`` 或 ``("", "")``。"""
    if is_guild_event(event):
        return "", ""
    get_group = getattr(event, "get_group_id", None)
    if callable(get_group):
        try:
            group_id = str(get_group() or "").strip()
        except Exception:  # noqa: BLE001
            group_id = ""
        if group_id:
            return "group", group_id
    is_private = getattr(event, "is_private_chat", None)
    if callable(is_private):
        try:
            if is_private() is True:
                openid = resolve_c2c_openid(event)
                return ("c2c", openid) if openid else ("", "")
        except Exception:  # noqa: BLE001
            return "", ""
    get_type = getattr(event, "get_message_type", None)
    if callable(get_type):
        try:
            msg_type = get_type()
            value = getattr(msg_type, "value", msg_type)
            if value == "FriendMessage":
                openid = resolve_c2c_openid(event)
                return ("c2c", openid) if openid else ("", "")
        except Exception:  # noqa: BLE001
            pass
    return "", ""


def _valid_button(btn: QQButton) -> bool:
    label = (btn.label or "").strip()
    data = (btn.data or "").strip()
    if not label or not data:
        return False
    if btn.kind == "link":
        return data.startswith("https://") or data.startswith("http://")
    return True


def _button_payload(btn: QQButton, index: int) -> dict[str, Any]:
    label = btn.label.strip()[:_MAX_LABEL_CHARS]
    style = btn.style if btn.style is not None else (1 if btn.kind == "link" else 0)
    action_type = 0 if btn.kind == "link" else 2
    action: dict[str, Any] = {
        "type": action_type,
        "permission": {"type": 2},
        "data": btn.data if btn.kind == "command" else btn.data.strip(),
        "unsupport_tips": btn.unsupport_tips,
    }
    if btn.kind == "command":
        action["enter"] = bool(btn.enter)
        action["reply"] = False
    return {
        "id": btn.button_id or str(index),
        "render_data": {
            "label": label,
            "visited_label": label,
            "style": style,
        },
        "action": action,
    }


def build_keyboard(
    buttons: Sequence[QQButton],
    *,
    per_row: int = 2,
    max_rows: int = _MAX_ROWS,
    rows: Sequence[Sequence[QQButton]] | None = None,
) -> dict[str, Any] | None:
    """构造 QQ 官方内联键盘载荷（不含外层 ``keyboard`` 键）。"""
    step = max(1, min(_MAX_PER_ROW, int(per_row)))
    limit_rows = max(1, min(_MAX_ROWS, int(max_rows)))

    grouped: list[list[QQButton]] = []
    if rows is not None:
        for row in rows:
            valid = [btn for btn in row if _valid_button(btn)][:_MAX_PER_ROW]
            if valid:
                grouped.append(valid)
            if len(grouped) >= limit_rows:
                break
    else:
        valid_all = [btn for btn in buttons if _valid_button(btn)]
        for offset in range(0, len(valid_all), step):
            grouped.append(valid_all[offset : offset + step])
            if len(grouped) >= limit_rows:
                break

    if not grouped:
        return None

    built_rows: list[dict[str, Any]] = []
    idx = 1
    for group in grouped:
        btn_items: list[dict[str, Any]] = []
        for btn in group:
            btn_items.append(_button_payload(btn, idx))
            idx += 1
        built_rows.append({"buttons": btn_items})
    return {"content": {"rows": built_rows}}


def filter_link_buttons(
    prompt: RichPrompt,
) -> tuple[Sequence[QQButton], Sequence[Sequence[QQButton]] | None]:
    """剔除 link 按钮，仅保留 command 按钮（用于域名未加白时的降级重试）。"""
    cmds = tuple(btn for btn in prompt.buttons if btn.kind != "link")
    if prompt.rows is None:
        return cmds, None
    filtered_rows: list[tuple[QQButton, ...]] = []
    for row in prompt.rows:
        kept = tuple(btn for btn in row if btn.kind != "link")
        if kept:
            filtered_rows.append(kept)
    return cmds, tuple(filtered_rows)


def plain_text_with_links(plain_text: str, buttons: Sequence[QQButton]) -> str:
    """在纯文本兜底时附上尚未出现的跳转链接。"""
    base = (plain_text or "").rstrip()
    extras: list[str] = []
    for btn in buttons:
        if btn.kind != "link" or not _valid_button(btn):
            continue
        url = btn.data.strip()
        if url not in base:
            extras.append(f"{btn.label}：{url}")
    if not extras:
        return base
    if not base:
        return "\n".join(extras)
    return f"{base}\n" + "\n".join(extras)


def markdown_with_links(markdown_text: str, buttons: Sequence[QQButton]) -> str:
    """在跳链按钮被拒后，把链接附到 Markdown 正文中继续配合指令按钮发送。"""
    base = (markdown_text or "").rstrip()
    extras: list[str] = []
    for btn in buttons:
        if btn.kind != "link" or not _valid_button(btn):
            continue
        url = btn.data.strip()
        if url not in base:
            extras.append(f"{escape_markdown(btn.label)}：{url}")
    if not extras:
        return base
    if not base:
        return "\n".join(extras)
    return f"{base}\n\n" + "\n".join(extras)


def _is_permanent_rejection(exc: BaseException) -> bool:
    """判断错误是否属于 4xx 权限/格式拒绝（非 429 限流/超时/5xx）。"""
    status = getattr(exc, "status", None) or getattr(exc, "http_status", None) or getattr(exc, "code_http", None)
    if isinstance(status, int) and status > 0:
        return 400 <= status < 500 and status != 429
    text = str(exc).lower()
    if any(token in text for token in ("429", "rate limit", "timeout", "timed out", "500", "502", "503", "504")):
        return False
    return any(
        token in text
        for token in (
            "markdown",
            "keyboard",
            "url",
            "not allow",
            "permission",
            "forbidden",
            "400",
            "403",
            "304",
            "invalid",
            "不允许",
            "权限",
            "未开通",
        )
    )


def _bot_key(event: Any) -> tuple[str, str]:
    pid = ""
    sid = ""
    for attr, setter in (("get_platform_id", "pid"), ("get_self_id", "sid")):
        fn = getattr(event, attr, None)
        if callable(fn):
            try:
                val = str(fn() or "").strip()
            except Exception:  # noqa: BLE001
                val = ""
            if setter == "pid":
                pid = val
            else:
                sid = val
    return pid or "default", sid or "default"


class _CapabilityCache:
    """按机器人实例记录短期格式/权限拒绝状态，避免每次重复打 4xx。"""

    def __init__(self, ttl: float = _CAPABILITY_CACHE_TTL) -> None:
        self.ttl = ttl
        self._state: dict[tuple[str, str, str], float] = {}

    def is_blocked(self, bot_key: tuple[str, str], cap: str, now: float | None = None) -> bool:
        ts = self._state.get((bot_key[0], bot_key[1], cap))
        if ts is None:
            return False
        current = time.monotonic() if now is None else now
        if current >= ts:
            self._state.pop((bot_key[0], bot_key[1], cap), None)
            return False
        return True

    def mark_blocked(self, bot_key: tuple[str, str], cap: str, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        self._state[(bot_key[0], bot_key[1], cap)] = current + self.ttl

    def clear(self) -> None:
        self._state.clear()


class QQButtonSender:
    """向 QQ 官方机器人群聊/单聊发送带内联按钮的消息，支持自动降级。"""

    def __init__(self, *, timeout: float = 6.0, capability_ttl: float = _CAPABILITY_CACHE_TTL) -> None:
        self.timeout = timeout
        self._caps = _CapabilityCache(ttl=capability_ttl)

    def clear_cache(self) -> None:
        self._caps.clear()

    def _get_qqoffice_service(self, context: Any) -> Any | None:
        if context is None:
            return None
        getter_star = getattr(context, "get_registered_star", None)
        if not callable(getter_star):
            return None
        try:
            meta = getter_star(QQOFFICE_PLUGIN_NAME)
        except Exception:  # noqa: BLE001
            return None
        if not (meta and getattr(meta, "activated", False) and getattr(meta, "star_cls", None)):
            return None
        get_service = getattr(meta.star_cls, "get_service", None)
        if not callable(get_service):
            return None
        try:
            service = get_service(api_version=1)
            status = service.get_status()
            if not (isinstance(status, dict) and status.get("ready")):
                return None
            return service
        except Exception:  # noqa: BLE001
            return None

    async def send(self, context: Any, event: Any, prompt: RichPrompt) -> bool:
        """尝试以官机富消息（Markdown/文本 + Keyboard）发出；失败则返回 False 由调用方兜底纯文本。"""
        if not is_qq_official_event(event):
            return False
        if not prompt.buttons and prompt.rows is None:
            return False

        scene, target = resolve_scene_and_target(event)
        if not scene or not target:
            return False

        bot_key = _bot_key(event)
        if self._caps.is_blocked(bot_key, "buttons"):
            return False

        has_links = any(b.kind == "link" and _valid_button(b) for b in prompt.buttons)
        if not has_links and prompt.rows:
            has_links = any(b.kind == "link" and _valid_button(b) for row in prompt.rows for b in row)

        link_blocked = has_links and self._caps.is_blocked(bot_key, "link_buttons")
        md_blocked = self._caps.is_blocked(bot_key, "markdown")

        if link_blocked:
            active_buttons, active_rows = filter_link_buttons(prompt)
            active_plain = plain_text_with_links(prompt.plain_text, prompt.buttons)
            active_md = (
                markdown_with_links(prompt.markdown_text, prompt.buttons)
                if prompt.markdown_text
                else escape_markdown(active_plain)
            )
        else:
            active_buttons = prompt.buttons
            active_rows = prompt.rows
            active_plain = prompt.plain_text
            active_md = prompt.markdown_text or escape_markdown(prompt.plain_text)

        keyboard = build_keyboard(active_buttons, per_row=prompt.per_row, rows=active_rows)
        if keyboard is None:
            return False

        qqoffice = self._get_qqoffice_service(context)
        if qqoffice is not None:
            delivered = await self._send_via_qqoffice(
                qqoffice, event, prompt, bot_key,
                active_md=active_md,
                active_plain=active_plain,
                keyboard=keyboard,
                has_links=has_links and not link_blocked,
                md_blocked=md_blocked,
            )
            if delivered is not None:
                return delivered

        return await self._send_via_botpy(
            event, scene, target, prompt, bot_key,
            active_md=active_md,
            active_plain=active_plain,
            keyboard=keyboard,
            has_links=has_links and not link_blocked,
            md_blocked=md_blocked,
        )

    async def _send_via_qqoffice(
        self,
        qqoffice: Any,
        event: Any,
        prompt: RichPrompt,
        bot_key: tuple[str, str],
        *,
        active_md: str,
        active_plain: str,
        keyboard: dict[str, Any],
        has_links: bool,
        md_blocked: bool,
    ) -> bool | None:
        try:
            qq = qqoffice.for_event(event)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[bdon] qqoffice_expand for_event unavailable: %s", type(exc).__name__)
            return None

        # 1. Markdown + Keyboard
        if not md_blocked and active_md:
            try:
                await asyncio.wait_for(
                    qq.send_rich(markdown=qqoffice.md(active_md), keyboard={"keyboard": keyboard}),
                    timeout=self.timeout,
                )
                return True
            except Exception as exc:  # noqa: BLE001
                logger.debug("[bdon] qqoffice send_rich(md+kb) failed: %s", type(exc).__name__)
                if has_links and _is_permanent_rejection(exc):
                    cmd_buttons, cmd_rows = filter_link_buttons(prompt)
                    cmd_kb = build_keyboard(cmd_buttons, per_row=prompt.per_row, rows=cmd_rows)
                    if cmd_kb is not None:
                        try:
                            md_links = (
                                markdown_with_links(prompt.markdown_text, prompt.buttons)
                                if prompt.markdown_text
                                else escape_markdown(plain_text_with_links(prompt.plain_text, prompt.buttons))
                            )
                            await asyncio.wait_for(
                                qq.send_rich(markdown=qqoffice.md(md_links), keyboard={"keyboard": cmd_kb}),
                                timeout=self.timeout,
                            )
                            self._caps.mark_blocked(bot_key, "link_buttons")
                            return True
                        except Exception as exc2:  # noqa: BLE001
                            logger.debug("[bdon] qqoffice send_rich(md+cmd_kb) failed: %s", type(exc2).__name__)
                            keyboard = cmd_kb
                            active_plain = plain_text_with_links(prompt.plain_text, prompt.buttons)
                if _is_permanent_rejection(exc):
                    self._caps.mark_blocked(bot_key, "markdown")
                elif not isinstance(exc, asyncio.TimeoutError):
                    return False

        # 2. Plain content + Keyboard (msg_type=0 + keyboard)
        try:
            await asyncio.wait_for(
                qq.send_rich(content=active_plain, keyboard={"keyboard": keyboard}),
                timeout=self.timeout,
            )
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug("[bdon] qqoffice send_rich(text+kb) failed: %s", type(exc).__name__)
            if _is_permanent_rejection(exc):
                self._caps.mark_blocked(bot_key, "buttons")
            return False

    async def _send_via_botpy(
        self,
        event: Any,
        scene: str,
        target: str,
        prompt: RichPrompt,
        bot_key: tuple[str, str],
        *,
        active_md: str,
        active_plain: str,
        keyboard: dict[str, Any],
        has_links: bool,
        md_blocked: bool,
    ) -> bool:
        if scene == "group":
            api = getattr(getattr(event, "bot", None), "api", None)
            sender_fn = getattr(api, "post_group_message", None)
            id_key = "group_openid"
            always_seq = True
        else:
            sender_fn = getattr(event, "post_c2c_message", None)
            id_key = "openid"
            always_seq = False

        if not callable(sender_fn):
            return False

        msg_id = str(getattr(getattr(event, "message_obj", None), "message_id", "") or "")
        base_seq = random.randint(1, 9000)

        attempts: list[tuple[str, dict[str, Any], dict[str, Any], str]] = []
        cmd_kb: dict[str, Any] | None = None
        plain_links = active_plain
        if has_links:
            cmd_buttons, cmd_rows = filter_link_buttons(prompt)
            cmd_kb = build_keyboard(cmd_buttons, per_row=prompt.per_row, rows=cmd_rows)
            plain_links = plain_text_with_links(prompt.plain_text, prompt.buttons)

        if not md_blocked and active_md:
            attempts.append(("markdown", {"msg_type": 2, "markdown": {"content": active_md}}, keyboard, ""))
            if cmd_kb is not None:
                md_links = (
                    markdown_with_links(prompt.markdown_text, prompt.buttons)
                    if prompt.markdown_text
                    else escape_markdown(plain_links)
                )
                attempts.append(("markdown_cmd", {"msg_type": 2, "markdown": {"content": md_links}}, cmd_kb, "link_buttons"))
        attempts.append(("text", {"msg_type": 0, "content": active_plain}, keyboard, "markdown" if not md_blocked else ""))
        if cmd_kb is not None:
            attempts.append(("text_cmd", {"msg_type": 0, "content": plain_links}, cmd_kb, "link_buttons"))

        for index, (mode, extra, kb, mark_prev) in enumerate(attempts):
            payload: dict[str, Any] = {id_key: target, "keyboard": kb}
            if msg_id:
                payload["msg_id"] = msg_id
            if always_seq or msg_id:
                payload["msg_seq"] = base_seq + index
            try:
                result = await asyncio.wait_for(sender_fn(**payload, **extra), timeout=self.timeout)
                if not result:
                    raise RuntimeError("QQ API returned empty result")
                if mark_prev:
                    self._caps.mark_blocked(bot_key, mark_prev)
                return True
            except Exception as exc:  # noqa: BLE001
                logger.debug("[bdon] botpy %s(%s) failed: %s", scene, mode, type(exc).__name__)
                if not _is_permanent_rejection(exc):
                    return False

        self._caps.mark_blocked(bot_key, "buttons")
        return False
