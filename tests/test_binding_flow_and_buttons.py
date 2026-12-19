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
            row = next(r for r in self.bindings if r["id"] == binding_id)
            return plugin_main.SaveAccess(binding_id, region, row["profileId"], 1, 0, "ok")

        async def import_save(self, binding_id: int, *, actor=None, region=None):
            raise cloud_mod.CloudError(
                "save not uploaded", status=404, code="save_unavailable", request_id="save40400"
            )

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
        # 1. Bare "绑定" when unbound on QQ Official reaches pairing; this mock
        # cloud has no binding-link endpoint so it reports the safe failure prompt.
        ev_qq_bind = _FakeQQEvent("绑定", platform_name="qq_official", private=True)
        out = await _collect(plugin.on_bdon_message(ev_qq_bind))
        assert out == []
        assert len(sent_rich_calls) == 1
        md = sent_rich_calls[0]["markdown"]["markdown"]["content"]
        assert "未启用" in md and "查资料" in md
        assert "配对服务暂不可用" not in md
        assert "bdon.moe/account" not in md
        kb_rows = sent_rich_calls[0]["keyboard"]["keyboard"]["content"]["rows"]
        assert kb_rows[0]["buttons"][0]["action"]["data"] == "/绑定 MoeNotes"
        assert kb_rows[0]["buttons"][0]["action"]["enter"] is True

        # 2. Same bare "绑定" on OneBot yields plain text with the safe failure.
        ev_ob_bind = _FakeQQEvent("绑定", platform_name="aiocqhttp", private=True)
        out_ob = await _collect(plugin.on_bdon_message(ev_ob_bind))
        assert len(out_ob) == 1 and out_ob[0][0] == "plain"
        assert "未启用" in out_ob[0][1] and "查资料" in out_ob[0][1]
        assert "配对服务暂不可用" not in out_ob[0][1]
        assert "bdon.moe/account" not in out_ob[0][1]

        # 3. Unbound "查资料" on QQ Official sends button prompt (no ID-bind button).
        sent_rich_calls.clear()
        out = await _collect(plugin.on_bdon_message(_FakeQQEvent("查资料", platform_name="qq_official", private=True)))
        assert out == []
        assert len(sent_rich_calls) == 1
        bind_buttons = sent_rich_calls[0]["keyboard"]["keyboard"]["content"]["rows"][0]["buttons"]
        assert any(b["action"]["data"] == "/绑定 MoeNotes" for b in bind_buttons)
        assert not any(b["action"]["data"] == "/绑定 " for b in bind_buttons)

        # 4. Group binding (even with a profile ID) is rejected with private-link guidance;
        # private ID binding also rejects bookmark-only input and offers pairing button.
        sent_rich_calls.clear()
        out_grp = await _collect(plugin.on_bdon_message(_FakeQQEvent("绑定 21111111111", platform_name="aiocqhttp", private=False)))
        assert out_grp and "绑定仅限私聊" in out_grp[0][1]
        assert cloud.bindings == []

        out_priv_id = await _collect(plugin.on_bdon_message(_FakeQQEvent("绑定 21111111111", platform_name="qq_official", private=True)))
        assert out_priv_id == []
        md_priv_id = sent_rich_calls[-1]["markdown"]["markdown"]["content"]
        assert "MoeNotes 链接" in md_priv_id
        assert cloud.bindings == []

        # 5. Seed paired bindings (as produced by MoeNotes link confirmation):
        # u1 (unauthorized bookmark) and u2 (paired, snapshot pending).
        await cloud.create_binding("qq", "123456", "tw", "21111111111")
        await cloud.create_binding("qq", "123456", "tw", "22222222222")
        await cloud.create_binding("qq", "123456", "jp", "123456")

        # 6. Bound user sending "绑定列表" shows status, save-state tags & quick switch button.
        sent_rich_calls.clear()
        out_status = await _collect(plugin.on_bdon_message(_FakeQQEvent("绑定列表", platform_name="qq_official", private=True)))
        assert out_status == []
        md_st = sent_rich_calls[-1]["markdown"]["markdown"]["content"]
        assert "存档未配对" in md_st and ("已配对·待导入" in md_st or "存档已导入" in md_st)
        btns_st = [b for r in sent_rich_calls[-1]["keyboard"]["keyboard"]["content"]["rows"] for b in r["buttons"]]
        assert any(b["action"]["data"] == "/切换账号 u2" for b in btns_st)
        assert not any(b["action"]["data"] == "/绑定 " for b in btns_st)

        # 7. Default region command on QQ Official in private chat includes MoeNotes pair button.
        cloud.default_region = "tw"
        sent_rich_calls.clear()
        out_set_dr = await _collect(plugin.on_bdon_message(_FakeQQEvent("默认区服 jp", platform_name="qq_official", private=True)))
        assert out_set_dr == []
        btns_set_dr = [b for r in sent_rich_calls[-1]["keyboard"]["keyboard"]["content"]["rows"] for b in r["buttons"]]
        assert any(b["action"]["data"] == "/绑定 MoeNotes" for b in btns_set_dr)
        cloud.default_region = "tw"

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

        # 10. proof_required offers MoeNotes pairing + binding list; auto-import failure reports save unavailable.
        sent_rich_calls.clear()
        out_pr = await _collect(
            plugin.on_bdon_message(
                _FakeQQEvent("组卡 u1 活动4 迷星叫 ex pt 加成3", platform_name="qq_official", private=True)
            )
        )
        assert out_pr == []
        btns_pr = [b for r in sent_rich_calls[-1]["keyboard"]["keyboard"]["content"]["rows"] for b in r["buttons"]]
        assert any(b["action"]["data"] == "/绑定 MoeNotes" for b in btns_pr)
        assert any(b["action"]["data"] == "/绑定列表" for b in btns_pr)
        assert not any(b["action"]["data"] == "/导入存档" for b in btns_pr)
        assert not any("bdon.moe/account" in str(b["action"]["data"]) for b in btns_pr)

        sent_rich_calls.clear()
        out_dk = await _collect(
            plugin.on_bdon_message(
                _FakeQQEvent("组卡 u2 活动4 迷星叫 ex pt 加成3", platform_name="qq_official", private=True)
            )
        )
        assert len(out_dk) == 1 and out_dk[0][0] == "plain"
        assert "暂未取得可用存档" in out_dk[0][1]

        # 11. Config qq_official_buttons=False disables rich sending even on qq_official.
        plugin.config["qq_official_buttons"] = False
        sent_rich_calls.clear()
        out_off = await _collect(plugin.on_bdon_message(_FakeQQEvent("默认区服", platform_name="qq_official")))
        assert sent_rich_calls == []
        assert len(out_off) == 1 and out_off[0][0] == "plain"
        await plugin.terminate()

    _run(scenario())


def test_cloud_binding_save_states_unbind_chooser_and_import_followups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _plugin_name: tmp_path)

    class _Cloud:
        configured = True

        def __init__(self):
            self.default_region = ""
            self.bindings = [
                    {"id": 11, "region": "tw", "profileId": "21111111111", "displayName": "Alpha", "slotOrder": 1, "isPrimary": True, "generation": 1},
                    {"id": 12, "region": "tw", "profileId": "22222222222", "displayName": "Beta", "slotOrder": 2, "isPrimary": False, "generation": 1},
                    {"id": 13, "region": "jp", "profileId": "21111111111", "displayName": "Gamma", "slotOrder": 1, "isPrimary": True, "generation": 1},

            ]
            self.snapshots = {11: 0, 12: 2, 13: 0}
            self.unauthorized = {13}
            self.unavailable = False
            self.fail_import_ids: set[int] = set()
            self.deleted: list[int] = []
            self.set_primary_calls: list[int] = []
            self.import_calls: list[int] = []

        async def close(self):
            return None

        async def openplatform_invite(self):
            return "https://bdon.moe/account?invite=app_demo"

        async def get_preferences(self, *_args, **_kwargs):
            return self.default_region

        async def list_bindings_with_preferences(self, _p, _u, *, region=None, **_kwargs):
            rows = [dict(row) for row in self.bindings if region is None or row["region"] == region]
            return rows, self.default_region

        async def save_access(self, binding_id: int, *, actor, region):
            if self.unavailable:
                raise cloud_mod.CloudError("unavailable", status=503, code="owner_verifier_unavailable")
            if binding_id in self.unauthorized:
                raise cloud_mod.CloudError("proof required", status=403, code="proof_required")
            row = next(item for item in self.bindings if item["id"] == binding_id)
            return plugin_main.SaveAccess(
                binding_id, region, row["profileId"], 1, self.snapshots.get(binding_id, 0), "pv"
            )

        async def delete_binding(self, binding_id: int, *, actor=None, region=None):
            self.deleted.append(binding_id)
            self.bindings = [item for item in self.bindings if item["id"] != binding_id]
            return {"deleted": True}

        async def set_primary_binding(self, binding_id: int, *, actor=None, region=None):
            self.set_primary_calls.append(binding_id)
            row = next(item for item in self.bindings if item["id"] == binding_id)
            for item in self.bindings:
                if item["region"] == row["region"]:
                    item["isPrimary"] = item["id"] == binding_id
            return dict(row)

        async def import_save(self, binding_id: int, *, actor=None, region=None):
            self.import_calls.append(binding_id)
            if binding_id in self.fail_import_ids:
                raise cloud_mod.CloudError("save not uploaded", status=404, code="save_unavailable")
            self.snapshots[binding_id] = 2
            row = next(item for item in self.bindings if item["id"] == binding_id)
            return {
                "bindingId": binding_id,
                "region": region,
                "profileId": row["profileId"],
                "generation": 1,
                "snapshotVersion": 2,
                "proofVersion": "pv",
                "memberCardCount": 27,
                "supportCardCount": 9,
            }

        async def save_progression(
            self, binding_id: int, *, refresh=False, auto_import=True, actor=None, region=None
        ):
            row = next(item for item in self.bindings if item["id"] == binding_id)
            if auto_import and self.snapshots.get(binding_id, 0) == 0:
                await self.import_save(binding_id, actor=actor, region=region)
            return {
                "bindingId": binding_id,
                "region": region,
                "profileId": row["profileId"],
                "generation": 1,
                "snapshotVersion": self.snapshots.get(binding_id, 0),
                "proofVersion": "pv",
                "characterExps": {},
                "songProgress": [],
                "highScores": {},
                "topHighScoreRatings": {},
                "songHighScoreRatings": {},
                "memberCards": [],
                "supportCards": [],
                "arenaRanks": {},
                "arenaLp": {},
                "arenaPresent": False,
                "missionStageCounts": {},
            }

    plugin = plugin_main.BdonPlugin(
        None,
        {"cloud_base": "http://127.0.0.1:8081", "cloud_api_key": "k", "qq_official_buttons": False},
    )
    plugin.data_dir = tmp_path
    cloud = _Cloud()
    plugin._cloud_client = cloud
    plugin._cloud_client_key = ("http://127.0.0.1:8081", "k")
    plugin.manager.has_required_data = lambda _region: True

    async def _fake_dataset(_region: str, _script: str):
        return SimpleNamespace(characters={}, songs=[])

    plugin.manager.get_dataset = _fake_dataset

    async def _ranks(*_args, **_kwargs):
        return []

    plugin._character_rank_rows = _ranks  # type: ignore[method-assign]

    async def _render_page(*_args, **_kwargs):
        return tmp_path / "rendered.png"

    plugin.renderer.render = _render_page  # type: ignore[method-assign]

    async def scenario():
        out = await _collect(plugin.on_bdon_message(_FakeQQEvent("绑定列表", platform_name="aiocqhttp", private=True)))
        text = out[0][1]
        assert "存档已导入" in text and "存档未配对" in text
        assert "私聊发送「绑定」配对存档" in text
        assert cloud.import_calls == [11]

        plugin._binding_save_cache.clear()
        cloud.snapshots[11] = 0
        cloud.fail_import_ids = {11}
        out_fail = await _collect(
            plugin.on_bdon_message(_FakeQQEvent("绑定列表", platform_name="aiocqhttp", private=True))
        )
        assert "已配对·待导入" in out_fail[0][1]
        assert "尚未上传存档" in out_fail[0][1]
        cloud.fail_import_ids = set()

        plugin._binding_save_cache.clear()
        cloud.unavailable = True
        out_un = await _collect(plugin.on_bdon_message(_FakeQQEvent("绑定列表", platform_name="aiocqhttp", private=True)))
        assert "存档核验暂不可用" in out_un[0][1]
        assert "存档核验不可用" in out_un[0][1]
        cloud.unavailable = False
        plugin._binding_save_cache.clear()

        out_choose = await _collect(plugin.on_bdon_message(_FakeQQEvent("解绑存档", platform_name="aiocqhttp", private=True)))
        assert "请选择要解绑的账号槽位" in out_choose[0][1]
        assert cloud.deleted == []

        out_amb = await _collect(
            plugin.on_bdon_message(_FakeQQEvent("切换账号 21111111111", platform_name="aiocqhttp", private=True))
        )
        assert "在多个区服都有绑定" in out_amb[0][1]
        assert cloud.set_primary_calls == []

        out_unbind_amb = await _collect(
            plugin.on_bdon_message(_FakeQQEvent("解绑存档 21111111111", platform_name="aiocqhttp", private=True))
        )
        assert "在多个区服都有绑定" in out_unbind_amb[0][1]
        assert cloud.deleted == []
        out_unbind_jp = await _collect(
            plugin.on_bdon_message(_FakeQQEvent("jp 解绑存档 21111111111", platform_name="aiocqhttp", private=True))
        )
        assert "已解绑" in out_unbind_jp[0][1]
        assert cloud.deleted == [13]

        # First save-dependent command auto-imports the authorized slot, then renders.
        assert cloud.snapshots[11] == 0
        out_sp = await _collect(
            plugin.on_bdon_message(_FakeQQEvent("查歌曲进度", platform_name="aiocqhttp", private=True))
        )
        assert out_sp and out_sp[0][0] == "image"
        assert cloud.snapshots[11] == 2
        assert cloud.import_calls[-1] == 11

        out_u1 = await _collect(plugin.on_bdon_message(_FakeQQEvent("解绑存档 u1", platform_name="aiocqhttp", private=True)))
        assert "已解绑" in out_u1[0][1]
        assert cloud.deleted == [13, 11]

        out_all = await _collect(plugin.on_bdon_message(_FakeQQEvent("解绑存档 全部", platform_name="aiocqhttp", private=True)))
        assert "已解绑" in out_all[0][1]
        assert sorted(cloud.deleted) == [11, 12, 13]
        await plugin.terminate()

    _run(scenario())


def test_binding_prompt_builders_save_states_unbind_and_auto_import() -> None:
    rows = [
        {"id": 1, "region": "tw", "profileId": "21111111111", "displayName": "A", "slotOrder": 1, "isPrimary": True},
        {"id": 2, "region": "tw", "profileId": "22222222222", "displayName": "B", "slotOrder": 2, "isPrimary": False},
        {"id": 3, "region": "jp", "profileId": "123456", "displayName": "C", "slotOrder": 1, "isPrimary": True},
    ]
    status = binding_ui.build_bind_status_prompt(
        rows,
        default_region="tw",
        save_states={1: binding_ui.SAVE_STATE_IMPORTED, 2: binding_ui.SAVE_STATE_AUTHORIZED},
        is_private=True,
        has_cloud=True,
        invite_url="https://bdon.moe/account?invite=app_demo",
    )
    assert "存档已导入" in status.plain_text and "确认已上传存档后" in status.plain_text
    status_data = [btn.data for btn in status.buttons]
    assert "/查歌曲进度" in status_data and "/组卡" in status_data
    assert "/绑定 MoeNotes" in status_data
    assert not any(data.startswith("/导入存档") for data in status_data)
    assert "https://bdon.moe/account?invite=app_demo" not in status_data

    unbind = binding_ui.build_unbind_prompt(
        rows,
        default_region="tw",
        button_commands={
            1: "/解绑存档 __select_a",
            2: "/解绑存档 __select_b",
            3: "/jp 解绑存档 __select_c",
            0: "/解绑存档 __select_all",
        },
    )
    assert "请选择要解绑的账号槽位" in unbind.plain_text
    assert [btn.label for btn in unbind.buttons] == [
        "选择繁中 u1", "选择繁中 u2", "选择日服 u1", "解绑全部"
    ]
    unbind_data = [btn.data for btn in unbind.buttons]
    assert all("__select_" in data for data in unbind_data)

    success = binding_ui.build_bind_success_prompt(
        region="tw",
        profile_id="21111111111",
        slot_order=2,
        is_primary=False,
        save_state=binding_ui.SAVE_STATE_IMPORTED,
        is_private=True,
        has_cloud=True,
    )
    assert "存档已导入" in success.plain_text
    success_data = [btn.data for btn in success.buttons]
    assert "/查歌曲进度 u2" in success_data and "/组卡 u2" in success_data
    assert not any(data.startswith("/导入存档") for data in success_data)


class _FakeUnbindCloud:
    configured = True

    def __init__(self) -> None:
        self.default_region = "tw"
        self.bindings = [
            {
                "id": 11, "region": "tw", "profileId": "21111111111",
                "displayName": "Alpha", "slotOrder": 1, "isPrimary": True,
                "generation": 3,
            },
            {
                "id": 12, "region": "tw", "profileId": "22222222222",
                "displayName": "Beta", "slotOrder": 2, "isPrimary": False,
                "generation": 7,
            },
            {
                "id": 13, "region": "jp", "profileId": "21111111111",
                "displayName": "Gamma", "slotOrder": 1, "isPrimary": True,
                "generation": 2,
            },
        ]
        self.deleted: list[tuple[int, str]] = []

    async def close(self):
        return None

    async def list_bindings_with_preferences(self, _platform, _sender, *, region=None, **_kwargs):
        rows = [dict(row) for row in self.bindings if region is None or row["region"] == region]
        return rows, self.default_region

    async def delete_binding(self, binding_id: int, *, actor=None, region=None):
        self.deleted.append((binding_id, region or ""))
        self.bindings = [row for row in self.bindings if row["id"] != binding_id]
        return {"deleted": True}


def _unbind_event(text: str, *, sender: str = "10001", origin: str = "qq-bot-1:FriendMessage:10001"):
    event = _FakeQQEvent(
        text,
        platform_name="qq_official",
        platform_id="qq-bot-1",
        self_id="bot-appid-1",
        sender=sender,
        private=True,
    )
    event.unified_msg_origin = origin
    return event


def _unbind_test_plugin(tmp_path: Path):
    plugin = plugin_main.BdonPlugin(
        None,
        {"cloud_base": "http://127.0.0.1:8081", "cloud_api_key": "test-key", "qq_official_buttons": True},
    )
    plugin.data_dir = tmp_path
    cloud = _FakeUnbindCloud()
    plugin._cloud_client = cloud
    plugin._cloud_client_key = ("http://127.0.0.1:8081", "test-key")
    prompts: list[qq_buttons.RichPrompt] = []

    async def capture(_context, _event, prompt):
        prompts.append(prompt)
        return True

    plugin._qq_buttons.send = capture
    return plugin, cloud, prompts


def _click_data(prompt: qq_buttons.RichPrompt, text: str) -> str:
    return next(button.data for button in prompt.buttons if text in button.label)


def test_unbind_button_confirms_captured_binding_after_slot_order_changes(tmp_path: Path) -> None:
    plugin, cloud, prompts = _unbind_test_plugin(tmp_path)

    async def scenario():
        await _collect(plugin.on_bdon_message(_unbind_event("解绑存档")))
        chooser = prompts[-1]
        select_command = _click_data(chooser, "u2")
        assert "__bdon_unbind_select__" in select_command

        await _collect(plugin.on_bdon_message(_unbind_event(select_command)))
        assert cloud.deleted == []
        confirmation = prompts[-1]
        assert "Beta" in confirmation.plain_text
        assert "繁中服（tw）" in confirmation.plain_text
        assert "存档快照" in confirmation.plain_text
        assert "组卡任务历史" in confirmation.plain_text
        confirm_command = _click_data(confirmation, "确认解绑")

        # The earlier slot disappears while the confirmation is pending. The
        # selected binding moves from u2 to u1, but its immutable ID is unchanged.
        cloud.bindings = [row for row in cloud.bindings if row["id"] != 11]
        cloud.bindings[0]["slotOrder"] = 1
        await _collect(plugin.on_bdon_message(_unbind_event(confirm_command)))
        assert cloud.deleted == [(12, "tw")]

        # Replaying a consumed confirm button cannot delete whatever now occupies u1.
        await _collect(plugin.on_bdon_message(_unbind_event(confirm_command)))
        assert cloud.deleted == [(12, "tw")]
        await plugin.terminate()

    _run(scenario())


def test_ambiguous_region_button_confirms_before_deleting(tmp_path: Path) -> None:
    plugin, cloud, prompts = _unbind_test_plugin(tmp_path)

    async def scenario():
        await _collect(plugin.on_bdon_message(_unbind_event("解绑存档 21111111111")))
        ambiguous = prompts[-1]
        jp_command = _click_data(ambiguous, "解绑日服")
        await _collect(plugin.on_bdon_message(_unbind_event(jp_command)))
        assert cloud.deleted == []
        confirmation = prompts[-1]
        assert "日服（jp）" in confirmation.plain_text
        assert "21111111111" in confirmation.plain_text
        await _collect(
            plugin.on_bdon_message(_unbind_event(_click_data(confirmation, "确认解绑")))
        )
        assert cloud.deleted == [(13, "jp")]
        await plugin.terminate()

    _run(scenario())


def test_unbind_confirmation_cancel_wrong_context_and_stale_generation_are_safe(tmp_path: Path) -> None:
    plugin, cloud, prompts = _unbind_test_plugin(tmp_path)

    async def scenario():
        await _collect(plugin.on_bdon_message(_unbind_event("解绑存档")))
        select_command = _click_data(prompts[-1], "u2")
        await _collect(plugin.on_bdon_message(_unbind_event(select_command)))
        confirmation = prompts[-1]
        confirm_command = _click_data(confirmation, "确认解绑")
        cancel_command = _click_data(confirmation, "取消")

        # Another actor and another private session cannot consume or use the token.
        await _collect(plugin.on_bdon_message(_unbind_event(confirm_command, sender="20002")))
        await _collect(
            plugin.on_bdon_message(
                _unbind_event(confirm_command, origin="other-bot:FriendMessage:10001")
            )
        )
        assert cloud.deleted == []

        await _collect(plugin.on_bdon_message(_unbind_event(cancel_command)))
        assert cloud.deleted == []
        await _collect(plugin.on_bdon_message(_unbind_event(confirm_command)))
        assert cloud.deleted == []

        # A fresh button action still checks the captured generation before delete.
        await _collect(plugin.on_bdon_message(_unbind_event("解绑存档")))
        select_command = _click_data(prompts[-1], "u2")
        await _collect(plugin.on_bdon_message(_unbind_event(select_command)))
        confirm_command = _click_data(prompts[-1], "确认解绑")
        next(row for row in cloud.bindings if row["id"] == 12)["generation"] = 8
        await _collect(plugin.on_bdon_message(_unbind_event(confirm_command)))
        assert cloud.deleted == []
        await plugin.terminate()

    _run(scenario())


@pytest.mark.parametrize("invalidate", ["expired", "cloud_replaced", "target_missing"])
def test_unbind_confirmation_rejects_expiry_cloud_change_or_missing_target(
    tmp_path: Path, invalidate: str
) -> None:
    plugin, cloud, prompts = _unbind_test_plugin(tmp_path)
    now = [10.0]
    states = getattr(plugin, "_unbind_button_states", None)
    if states is not None:
        states._clock = lambda: now[0]

    async def scenario():
        await _collect(plugin.on_bdon_message(_unbind_event("解绑存档")))
        select_command = _click_data(prompts[-1], "u2")
        await _collect(plugin.on_bdon_message(_unbind_event(select_command)))
        confirm_command = _click_data(prompts[-1], "确认解绑")

        if invalidate == "expired":
            states = plugin._unbind_button_states
            assert 0 < states.ttl <= 120 and states.maxsize <= 512
            now[0] += states.ttl + 1
        elif invalidate == "cloud_replaced":
            plugin._cloud_client = _FakeUnbindCloud()
        else:
            cloud.bindings = [row for row in cloud.bindings if row["id"] != 12]

        await _collect(plugin.on_bdon_message(_unbind_event(confirm_command)))
        assert cloud.deleted == []
        await plugin.terminate()

    _run(scenario())
