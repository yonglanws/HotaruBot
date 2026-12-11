"""Tests for optimized user binding UX and QQ Official button adaptation."""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from test_cloud_and_deck import _ensure_astrbot_stubs  # noqa: E402

_ensure_astrbot_stubs()

plugin_main = importlib.import_module("astrbot_plugin_bdon.main")
qq_buttons = importlib.import_module("astrbot_plugin_bdon.bdon.qq_buttons")
binding_ui = importlib.import_module("astrbot_plugin_bdon.bdon.binding_ui")
cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")


def _run(coro):
    return asyncio.run(coro)


async def _collect(gen):
    return [item async for item in gen]


class _FakeQQEvent:
    def __init__(
        self,
        text: str,
        *,
        platform_name: str = "qq_official",
        platform_id: str = "qq-bot-1",
        self_id: str = "bot-appid-1",
        sender: str = "10001",
        group_id: str = "",
        private: bool = True,
        message_id: str = "msg-1",
        extras: dict[str, Any] | None = None,
        raw_message: Any = None,
        original_openid: str = "",
        session_id: str = "",
        api: Any = None,
        post_c2c_message: Any = None,
    ) -> None:
        self.text = text
        self._platform_name = platform_name
        self._platform_id = platform_id
        self._self_id = self_id
        self._sender = sender
        self._group_id = group_id
        self._private = private
        self._extras = dict(extras or {})
        self.stopped = False
        self.bot = SimpleNamespace(api=api) if api is not None else None
        if post_c2c_message is not None:
            self.post_c2c_message = post_c2c_message
        sender_obj = SimpleNamespace(user_id=sender, original_openid=original_openid or None)
        self.message_obj = SimpleNamespace(
            message_id=message_id,
            sender=sender_obj,
            raw_message=raw_message,
            session_id=session_id or None,
        )

    def get_platform_name(self) -> str:
        return self._platform_name

    def get_platform_id(self) -> str:
        return self._platform_id

    def get_self_id(self) -> str:
        return self._self_id

    def get_sender_id(self) -> str:
        return self._sender

    def get_group_id(self) -> str:
        return self._group_id

    def is_private_chat(self) -> bool:
        return self._private

    def get_message_str(self) -> str:
        return self.text

    def get_extra(self, key: str, default: Any = None) -> Any:
        return self._extras.get(key, default)

    def stop_event(self) -> None:
        self.stopped = True

    def plain_result(self, text: str):
        return ("plain", text)

    def image_result(self, path: str):
        return ("image", path)


class _StubError(RuntimeError):
    def __init__(self, message: str, *, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


def test_keyboard_builder_and_helpers() -> None:
    b1 = qq_buttons.QQButton("授权存档页", "link", "https://bdon.moe/account?invite=app_1")
    b2 = qq_buttons.QQButton("用 ID 绑定", "command", "/绑定 ", enter=False)
    b3 = qq_buttons.QQButton("默认区服", "command", "/默认区服", enter=True)
    b_bad = qq_buttons.QQButton("bad", "link", "javascript:alert(1)")

    kb = qq_buttons.build_keyboard([b1, b2, b3, b_bad], per_row=2)
    assert kb is not None
    rows = kb["content"]["rows"]
    assert len(rows) == 2
    assert len(rows[0]["buttons"]) == 2
    assert len(rows[1]["buttons"]) == 1

    btn_link = rows[0]["buttons"][0]
    assert btn_link["action"]["type"] == 0
    assert btn_link["render_data"]["style"] == 1
    assert btn_link["action"]["data"] == "https://bdon.moe/account?invite=app_1"

    btn_cmd = rows[0]["buttons"][1]
    assert btn_cmd["action"]["type"] == 2
    assert btn_cmd["action"]["enter"] is False
    assert btn_cmd["render_data"]["style"] == 0
    assert btn_cmd["action"]["data"] == "/绑定 "

    btn_exec = rows[1]["buttons"][0]
    assert btn_exec["action"]["enter"] is True

    assert qq_buttons.escape_markdown("a*b_[1]") == r"a\*b\_\[1\]"
    plain = qq_buttons.plain_text_with_links("请先绑定", [b1, b2])
    assert "授权存档页：https://bdon.moe/account?invite=app_1" in plain
    # Already present URL is not duplicated.
    assert qq_buttons.plain_text_with_links(plain, [b1]).count("https://bdon.moe/account?invite=app_1") == 1


def test_platform_guild_and_c2c_openid_resolution() -> None:
    assert qq_buttons.is_qq_official_event(_FakeQQEvent("hi", platform_name="qq_official"))
    assert qq_buttons.is_qq_official_event(_FakeQQEvent("hi", platform_name="qq_official_webhook"))
    assert not qq_buttons.is_qq_official_event(_FakeQQEvent("hi", platform_name="aiocqhttp"))

    class Message:
        pass

    guild_ev = _FakeQQEvent("hi", group_id="ch-1", private=False, raw_message=Message())
    assert qq_buttons.is_guild_event(guild_ev)
    assert not qq_buttons.is_qq_official_event(guild_ev)
    assert qq_buttons.resolve_scene_and_target(guild_ev) == ("", "")

    c2c_ev = _FakeQQEvent(
        "hi",
        sender="123456789",  # replaced by qqofficial_bind
        extras={"mzkbot_openid": "OPENID_FROM_EXTRA"},
        original_openid="OPENID_ORIG",
    )
    assert qq_buttons.resolve_scene_and_target(c2c_ev) == ("c2c", "OPENID_FROM_EXTRA")

    c2c_orig = _FakeQQEvent("hi", sender="123456789", original_openid="OPENID_ORIG")
    assert qq_buttons.resolve_scene_and_target(c2c_orig) == ("c2c", "OPENID_ORIG")

    grp_ev = _FakeQQEvent("hi", group_id="GRP_OPENID_1", private=False)
    assert qq_buttons.resolve_scene_and_target(grp_ev) == ("group", "GRP_OPENID_1")


def test_qqoffice_expand_delivery_and_fallback_cascade() -> None:
    sent_calls: list[dict[str, Any]] = []
    behavior = {"mode": "ok"}

    class _BoundView:
        async def send_rich(self, **kwargs):
            sent_calls.append(kwargs)
            if behavior["mode"] == "reject_link" and "keyboard" in kwargs:
                rows = kwargs["keyboard"]["keyboard"]["content"]["rows"]
                for r in rows:
                    for b in r["buttons"]:
                        if b["action"]["type"] == 0:
                            raise _StubError("url not allowed", status=400)
            if behavior["mode"] == "reject_md" and "markdown" in kwargs:
                raise _StubError("markdown disabled", status=403)
            if behavior["mode"] == "reject_all":
                raise _StubError("keyboard forbidden", status=403)
            if behavior["mode"] == "rate_limit":
                raise _StubError("too many requests", status=429)
            return {"id": "sent-1"}

    class _Service:
        def get_status(self):
            return {"ready": True}

        def md(self, content: str):
            return {"markdown": {"content": content}}

        def for_event(self, _event):
            return _BoundView()

    ctx = SimpleNamespace(
        get_registered_star=lambda name: SimpleNamespace(
            activated=True,
            star_cls=SimpleNamespace(get_service=lambda api_version=1: _Service()),
        )
        if name == "astrbot_plugin_qqoffice_expand"
        else None
    )

    prompt = qq_buttons.RichPrompt(
        plain_text="引导正文",
        markdown_text="**引导正文**",
        buttons=(
            qq_buttons.QQButton("授权", "link", "https://bdon.moe/account?invite=app_1"),
            qq_buttons.QQButton("用 ID 绑定", "command", "/绑定 ", enter=False),
        ),
    )

    sender = qq_buttons.QQButtonSender()
    ev = _FakeQQEvent("绑定")

    # 1. Full Markdown + Keyboard succeeds on first try.
    assert _run(sender.send(ctx, ev, prompt)) is True
    assert len(sent_calls) == 1
    assert "markdown" in sent_calls[0]
    assert len(sent_calls[0]["keyboard"]["keyboard"]["content"]["rows"][0]["buttons"]) == 2

    # 2. Link rejected -> retries command-only keyboard with URL in markdown, and remembers!
    sent_calls.clear()
    sender.clear_cache()
    behavior["mode"] = "reject_link"
    assert _run(sender.send(ctx, ev, prompt)) is True
    assert len(sent_calls) == 2
    second_btns = sent_calls[1]["keyboard"]["keyboard"]["content"]["rows"][0]["buttons"]
    assert len(second_btns) == 1 and second_btns[0]["action"]["type"] == 2
    assert "https://bdon.moe/account?invite=app_1" in sent_calls[1]["markdown"]["markdown"]["content"]

    # Cached link_buttons block skips straight to 1 call next time.
    sent_calls.clear()
    assert _run(sender.send(ctx, ev, prompt)) is True
    assert len(sent_calls) == 1

    # 3. Markdown rejected -> falls back to content + keyboard (msg_type=0).
    sent_calls.clear()
    sender.clear_cache()
    behavior["mode"] = "reject_md"
    assert _run(sender.send(ctx, ev, prompt)) is True
    assert "content" in sent_calls[-1] and "keyboard" in sent_calls[-1]

    # 4. 429 rate limit falls back to False WITHOUT poisoning capability cache.
    sent_calls.clear()
    sender.clear_cache()
    behavior["mode"] = "rate_limit"
    assert _run(sender.send(ctx, ev, prompt)) is False
    behavior["mode"] = "ok"
    assert _run(sender.send(ctx, ev, prompt)) is True

    # 5. Permanent keyboard rejection returns False and caches buttons block.
    sent_calls.clear()
    sender.clear_cache()
    behavior["mode"] = "reject_all"
    assert _run(sender.send(ctx, ev, prompt)) is False
    assert _run(sender.send(ctx, ev, prompt)) is False
    # Second call short-circuited before calling send_rich.
    assert len(sent_calls) == 3


def test_direct_botpy_fallback_when_qqoffice_missing() -> None:
    c2c_calls: list[dict[str, Any]] = []
    group_calls: list[dict[str, Any]] = []

    async def post_c2c(**kwargs):
        c2c_calls.append(kwargs)
        if kwargs.get("msg_type") == 2:
            raise _StubError("markdown rejected", status=400)
        return {"id": "c2c-ok"}

    async def post_group(**kwargs):
        group_calls.append(kwargs)
        return {"id": "grp-ok"}

    prompt = qq_buttons.RichPrompt(
        plain_text="正文",
        markdown_text="**正文**",
        buttons=(qq_buttons.QQButton("用 ID 绑定", "command", "/绑定 ", enter=False),),
    )

    sender = qq_buttons.QQButtonSender()
    c2c_ev = _FakeQQEvent(
        "绑定",
        sender="99887766",
        extras={"mzkbot_openid": "REAL_C2C_OPENID"},
        post_c2c_message=post_c2c,
    )
    assert _run(sender.send(None, c2c_ev, prompt)) is True
    assert len(c2c_calls) == 2
    assert c2c_calls[1]["openid"] == "REAL_C2C_OPENID"
    assert c2c_calls[1]["msg_type"] == 0
    assert c2c_calls[1]["keyboard"]["content"]["rows"][0]["buttons"][0]["action"]["data"] == "/绑定 "

    sender.clear_cache()
    grp_ev = _FakeQQEvent(
        "绑定",
        group_id="GRP_1",
        private=False,
        api=SimpleNamespace(post_group_message=post_group),
    )
    assert _run(sender.send(None, grp_ev, prompt)) is True
    assert len(group_calls) == 1
    assert group_calls[0]["group_openid"] == "GRP_1"
    assert group_calls[0]["msg_type"] == 2


def test_end_to_end_binding_flow_with_qq_buttons_and_fallbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _plugin_name: tmp_path)
    sent_rich_calls: list[dict[str, Any]] = []

    class _BoundView:
        async def send_rich(self, **kwargs):
            sent_rich_calls.append(kwargs)
            return {"id": "rich-1"}

    class _Service:
        def get_status(self):
            return {"ready": True}

        def md(self, content: str):
            return {"markdown": {"content": content}}

        def for_event(self, _event):
            return _BoundView()

    ctx = SimpleNamespace(
        get_registered_star=lambda name: SimpleNamespace(
            activated=True,
            star_cls=SimpleNamespace(get_service=lambda api_version=1: _Service()),
        )
        if name == "astrbot_plugin_qqoffice_expand"
        else None
    )

    class _Cloud:
        configured = True

        def __init__(self):
            self.default_region = ""
            self.bindings: list[dict[str, Any]] = []
            self._next_id = 1

        async def close(self):
            return None

        async def openplatform_invite(self):
            return "https://bdon.moe/account?invite=app_demo"

        async def get_preferences(self, *_args, **_kwargs):
            return self.default_region

        async def set_preferences(self, _p, _u, region, **_kwargs):
            self.default_region = region
            return region

        async def list_bindings_with_preferences(self, _p, _u, *, region=None, **_kwargs):
            rows = [dict(r) for r in self.bindings if region is None or r["region"] == region]
            return rows, self.default_region

        async def list_bindings(self, _p, _u, *, region=None, **_kwargs):
            rows, _ = await self.list_bindings_with_preferences(_p, _u, region=region)
            return rows

        async def create_binding(self, _p, _u, region, profile_id, *, set_primary=False, **_kwargs):
            if profile_id == "999999999":
                raise cloud_mod.CloudError("not found", status=404, code="not_found")
            same_region = [r for r in self.bindings if r["region"] == region]
            is_primary = set_primary or not same_region
            if is_primary:
                for r in same_region:
                    r["isPrimary"] = False
            row = {
                "id": self._next_id,
                "region": region,
                "profileId": profile_id,
                "displayName": f"Player_{profile_id[-3:]}",
                "slotOrder": len(same_region) + 1,
                "isPrimary": is_primary,
            }
            self._next_id += 1
            self.bindings.append(row)
            return dict(row)

        async def save_access(self, binding_id: int, *, actor, region):
            if binding_id == 1:
                raise cloud_mod.CloudError("proof required", status=403, code="proof_required", request_id="abcd1234")
            return plugin_main.SaveAccess(binding_id, region, "22222222222", 1, 0, "ok")

    plugin = plugin_main.BdonPlugin(
        ctx,
        {"cloud_base": "http://127.0.0.1:8081", "cloud_api_key": "k", "qq_official_buttons": True},
    )
    plugin.data_dir = tmp_path
    cloud = _Cloud()
    plugin._cloud_client = cloud
    plugin._cloud_client_key = ("http://127.0.0.1:8081", "k")
    plugin.manager.has_required_data = lambda _region: True

    async def _fake_dataset(_region: str, _script: str):
        return SimpleNamespace(characters={})

    plugin.manager.get_dataset = _fake_dataset

    async def scenario():
        # 1. Bare "绑定" when unbound on QQ Official sends onboarding buttons and yields nothing extra.
        ev_qq_bind = _FakeQQEvent("绑定", platform_name="qq_official", private=True)
        out = await _collect(plugin.on_bdon_message(ev_qq_bind))
        assert out == []
        assert len(sent_rich_calls) == 1
        md = sent_rich_calls[0]["markdown"]["markdown"]["content"]
        assert "绑定 Our Notes 账号" in md
        kb_rows = sent_rich_calls[0]["keyboard"]["keyboard"]["content"]["rows"]
        assert kb_rows[0]["buttons"][0]["action"]["data"] == "https://bdon.moe/account?invite=app_demo"
        assert kb_rows[0]["buttons"][1]["action"]["data"] == "/绑定 "
        assert kb_rows[0]["buttons"][1]["action"]["enter"] is False

        # 2. Same bare "绑定" on OneBot yields plain text with link appended.
        ev_ob_bind = _FakeQQEvent("绑定", platform_name="aiocqhttp", private=True)
        out_ob = await _collect(plugin.on_bdon_message(ev_ob_bind))
        assert len(out_ob) == 1 and out_ob[0][0] == "plain"
        assert "绑定账号引导" in out_ob[0][1]
        assert "https://bdon.moe/account?invite=app_demo" in out_ob[0][1]

        # 3. Unbound "查资料" on QQ Official sends button prompt.
        sent_rich_calls.clear()
        out = await _collect(plugin.on_bdon_message(_FakeQQEvent("查资料", platform_name="qq_official")))
        assert out == []
        assert len(sent_rich_calls) == 1
        assert sent_rich_calls[0]["keyboard"]["keyboard"]["content"]["rows"][0]["buttons"][0]["action"]["data"] == "/绑定 "

        # 4. Invalid format & 404 on "绑定" give bind-specific message + retry button.
        out_fmt = await _collect(plugin.on_bdon_message(_FakeQQEvent("绑定 abc", platform_name="aiocqhttp")))
        assert "绑定" in out_fmt[0][1] and "查资料" not in out_fmt[0][1]

        out_404 = await _collect(plugin.on_bdon_message(_FakeQQEvent("jp 绑定 999999999", platform_name="aiocqhttp")))
        assert "未在日服找到资料 ID 999999999" in out_404[0][1]

        # 5. Bind first TW account -> u1 primary, then second TW account -> u2 non-primary notices primary.
        sent_rich_calls.clear()
        out1 = await _collect(plugin.on_bdon_message(_FakeQQEvent("绑定 21111111111", platform_name="aiocqhttp")))
        assert "已绑定繁中服公开资料 21111111111（Player_111） · 槽位 u1（主号）" in out1[0][1]

        out2 = await _collect(plugin.on_bdon_message(_FakeQQEvent("绑定 22222222222", platform_name="qq_official")))
        assert out2 == []
        md2 = sent_rich_calls[-1]["markdown"]["markdown"]["content"]
        assert "槽位：`u2`（非主号）" in md2
        assert "21111111111" in md2
        btns2 = [b for r in sent_rich_calls[-1]["keyboard"]["keyboard"]["content"]["rows"] for b in r["buttons"]]
        assert any(b["action"]["data"] == "/查资料 u2" for b in btns2)
        assert any(b["action"]["data"] == "/切换账号 u2" for b in btns2)

        # 6. Bound user sending bare "绑定" shows status & quick switch button.
        sent_rich_calls.clear()
        out_status = await _collect(plugin.on_bdon_message(_FakeQQEvent("绑定", platform_name="qq_official")))
        assert out_status == []
        btns_st = [b for r in sent_rich_calls[-1]["keyboard"]["keyboard"]["content"]["rows"] for b in r["buttons"]]
        assert any(b["action"]["data"] == "/切换账号 u2" for b in btns_st)

        # 7. Set default_region tw, then bind jp -> warns about default_region override and offers switch button.
        cloud.default_region = "tw"
        sent_rich_calls.clear()
        out_jp = await _collect(plugin.on_bdon_message(_FakeQQEvent("jp 绑定 123456", platform_name="qq_official")))
        assert out_jp == []
        md_jp = sent_rich_calls[-1]["markdown"]["markdown"]["content"]
        assert "默认区服当前为繁中服（tw）" in md_jp
        btns_jp = [b for r in sent_rich_calls[-1]["keyboard"]["keyboard"]["content"]["rows"] for b in r["buttons"]]
        assert any(b["action"]["data"] == "/默认区服 jp" for b in btns_jp)

        # 8. Bare "默认区服" on QQ Official sends 4 region buttons + clear button.
        sent_rich_calls.clear()
        out_dr = await _collect(plugin.on_bdon_message(_FakeQQEvent("默认区服", platform_name="qq_official")))
        assert out_dr == []
        btns_dr = [b for r in sent_rich_calls[-1]["keyboard"]["keyboard"]["content"]["rows"] for b in r["buttons"]]
        assert [b["action"]["data"] for b in btns_dr] == [
            "/默认区服 tw", "/默认区服 jp", "/默认区服 en", "/默认区服 kr", "/默认区服 清除"
        ]

        # 9. Bare "切换账号" lists slots and non-primary quick switch buttons.
        sent_rich_calls.clear()
        out_sw = await _collect(plugin.on_bdon_message(_FakeQQEvent("切换账号", platform_name="qq_official")))
        assert out_sw == []
        btns_sw = [b for r in sent_rich_calls[-1]["keyboard"]["keyboard"]["content"]["rows"] for b in r["buttons"]]
        assert any(b["action"]["data"] == "/切换账号 u2" for b in btns_sw)

        # 10. proof_required in private chat attaches auth link + re-import buttons; snapshotVersion==0 deck attaches import button.
        sent_rich_calls.clear()
        out_pr = await _collect(plugin.on_bdon_message(_FakeQQEvent("导入存档 u1", platform_name="qq_official", private=True)))
        assert out_pr == []
        btns_pr = [b for r in sent_rich_calls[-1]["keyboard"]["keyboard"]["content"]["rows"] for b in r["buttons"]]
        assert any(b["action"]["data"] == "https://bdon.moe/account?invite=app_demo" for b in btns_pr)
        assert any(b["action"]["data"] == "/导入存档" for b in btns_pr)

        sent_rich_calls.clear()
        out_dk = await _collect(plugin.on_bdon_message(_FakeQQEvent("组卡 u2", platform_name="qq_official", private=True)))
        assert out_dk == []
        btns_dk = [b for r in sent_rich_calls[-1]["keyboard"]["keyboard"]["content"]["rows"] for b in r["buttons"]]
        assert any(b["action"]["data"] == "/导入存档" for b in btns_dk)

        # 11. Config qq_official_buttons=False disables rich sending even on qq_official.
        plugin.config["qq_official_buttons"] = False
        sent_rich_calls.clear()
        out_off = await _collect(plugin.on_bdon_message(_FakeQQEvent("默认区服", platform_name="qq_official")))
        assert sent_rich_calls == []
        assert len(out_off) == 1 and out_off[0][0] == "plain"
        await plugin.terminate()

    _run(scenario())
