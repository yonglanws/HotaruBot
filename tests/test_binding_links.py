"""Offline contract and private-chat lifecycle for one-time MoeNotes pairing."""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from test_binding_flow_and_buttons import _FakeQQEvent, _collect, binding_ui, cloud_mod, plugin_main
from test_owner import _run_async

Actor = plugin_main.Actor
CloudError = cloud_mod.CloudError
LEGACY_INVITE = "https://bdon.moe/account?invite=demo"


def _link(index=1):
    # Synthetic, generated locally. Never parametrize a test with a credential.
    ticket = f"{index:043d}"
    return {"ticket": ticket, "code": f"{index:06d}", "expiresIn": 300,
            "invite": f"{LEGACY_INVITE}#bind={ticket}"}


def _result(status="imported", profile="42", **kwargs):
    return {"region": "jp", "profileId": profile, "status": status, **kwargs}


def _complete(*results):
    return {"state": "completed", "results": list(results)}


class _Event(_FakeQQEvent):
    def __init__(self, text="绑定", **kwargs):
        super().__init__(text, **kwargs)
        self.unified_msg_origin = f"{self.get_platform_id()}:FriendMessage:{self.get_sender_id()}"
        self.sent = []
        self.notified = asyncio.Event()

    async def send(self, chain):
        self.sent.append(chain[1])
        self.notified.set()

    async def notification(self):
        await asyncio.wait_for(self.notified.wait(), timeout=1)
        assert len(self.sent) == 1
        return self.sent[0]


class _Cloud(cloud_mod.CloudClient):
    def __init__(self):
        super().__init__("https://cloud.invalid")
        self.rows = []
        self.link_count = self.invites = 0
        self.polls = []
        self.statuses = [{"state": "expired"}]
        self.create_error = None

    async def get_preferences(self, *args, **kwargs):
        return ""

    async def list_bindings_with_preferences(self, *args, **kwargs):
        return self.rows, ""

    async def openplatform_invite(self):
        self.invites += 1
        return LEGACY_INVITE

    async def save_access(self, *args, **kwargs):
        raise CloudError("unverified", status=403, code="proof_required")

    async def request(self, method, path, *, json_body=None, actor=None, region=None, **kwargs):
        assert actor.private and not actor.group and region is None
        assert method == "POST"
        if path == "/v1/binding-links":
            self.link_count += 1
            if self.create_error:
                raise self.create_error
            return _link(self.link_count)
        assert path == "/v1/binding-links/status"
        self.polls.append((actor, json_body["ticket"]))
        response = self.statuses.pop(0) if self.statuses else {"state": "pending"}
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def bot(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(SimpleNamespace(), {"qq_official_buttons": False})
    plugin._cloud_client = _Cloud()
    monkeypatch.setattr(plugin, "_get_cloud_client", lambda: plugin._cloud_client)
    real_sleep = asyncio.sleep
    waits = []
    clock = [0.0]
    monkeypatch.setattr(plugin_main, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    async def tick(delay):
        waits.append(delay)
        clock[0] += delay
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", tick)
    return plugin, plugin._cloud_client, waits


async def _command(plugin, event):
    out = await _collect(plugin.on_bdon_message(event))
    assert event.stopped
    return "\n".join(item[1] for item in out)


@_run_async
async def test_link_http_contract_is_private_actor_post_without_region():
    actor = Actor("fixture", "user", True)
    calls = []

    class Response:
        headers = {"content-type": "application/json"}
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def read(self):
            return json.dumps(_link() if len(calls) == 1 else {"state": "pending"}).encode()

    def request(method, url, **options):
        calls.append((method, url, options))
        return Response()

    base = "https://cloud.invalid"
    client = cloud_mod.CloudClient(base, session=SimpleNamespace(request=request, closed=False))
    link = await client.create_binding_link(actor=actor)
    await client.binding_link_status(link["ticket"], actor=actor)
    assert [c[:2] for c in calls] == [("POST", base + "/v1/binding-links"),
                                    ("POST", base + "/v1/binding-links/status")]
    assert calls[0][2]["json"] == {}
    assert calls[1][2]["json"] == {"ticket": link["ticket"]}
    for _, _, opts in calls:
        assert opts["params"] is None and opts["allow_redirects"] is False
        assert {k: v for k, v in opts["headers"].items() if k.startswith("X-BDON-")} == actor.headers()
    for other in (Actor("fixture", "user", False, True), Actor("fixture", "user", False)):
        with pytest.raises(CloudError):
            await client.create_binding_link(actor=other)
        with pytest.raises(CloudError):
            await client.binding_link_status(link["ticket"], actor=other)
    assert len(calls) == 2


@pytest.mark.parametrize("command", ["绑定", "绑定存档", "绑定 mOeNoTeS"])
@_run_async
async def test_private_pair_confirm_notifies_exact_results_once(bot, command):
    plugin, cloud, waits = bot
    event = _Event(command)
    cloud.statuses = [{"state": "pending"}, _complete(
        _result(slotOrder=2, isPrimary=True), _result("bound", "43"),
        _result("limit", "44"), _result("denied", "45"), _result("error", "46"),
    )]
    text = await _command(plugin, event)
    assert cloud.link_count == 1 and not cloud.invites
    assert _link()["invite"] in text and _link()["code"] in text
    assert "仅限本人" in text and "确认" in text and "不要" in text
    assert "5 分钟" in text and "已绑定" not in text
    assert not event.sent
    reply = await event.notification()
    assert len(waits) == 2 and all(4 <= t <= 10 for t in waits)
    assert cloud.polls == [(plugin_main.actor_from_event(event), _link()["ticket"])] * 2
    assert "存档已导入" in reply and "日服" in reply and "u2" in reply and "主号" in reply
    assert "43" in reply and "自动导入失败" in reply
    assert reply.count("未绑定") == 3 and "上限" in reply and "拒绝" in reply
    assert _link()["code"] not in reply and _link()["ticket"] not in reply
    await plugin.terminate()


@_run_async
async def test_bookmarks_keep_status_and_offer_explicit_private_pairing(bot):
    plugin, cloud, _ = bot
    cloud.rows = [{"id": 1, "region": "jp", "profileId": "42", "isPrimary": True}]
    prompts = []

    async def capture(context, event, prompt):
        prompts.append(prompt)
        return True

    plugin.config["qq_official_buttons"] = True
    plugin._qq_buttons.send = capture
    for command in ("绑定列表",):
        await _command(plugin, _Event(command))
        assert "u1" in prompts[-1].plain_text and "存档未配对" in prompts[-1].plain_text
    for code in ("proof_required", "binding_scope_required"):
        ev = _Event()
        await _collect(plugin._emit_save_error(ev, CloudError("denied", status=403, code=code),
                                               actor=plugin_main.actor_from_event(ev)))
    # A cloud bearer/auth failure is an admin configuration problem, not a
    # reason to tell the user to pair again.
    ev = _Event()
    await _collect(plugin._emit_save_error(
        ev, CloudError("unauthorized", status=401, code="unauthorized"),
        actor=plugin_main.actor_from_event(ev),
    ))
    admin_prompt = prompts.pop()
    assert "cloud_api_key" in admin_prompt.plain_text
    assert "/绑定 MoeNotes" not in [b.data for b in admin_prompt.buttons]
    prompts.append(binding_ui.build_bind_success_prompt(region="jp", profile_id="42", is_private=True,
                                                       save_state=binding_ui.SAVE_STATE_UNAUTHORIZED))
    prompts.append(binding_ui.build_unbound_action_prompt("未绑定", is_private=True))
    for prompt in prompts:
        assert "绑定" in prompt.plain_text and "绑定" in prompt.markdown_text
        assert any(b.data == "/绑定 MoeNotes" and b.enter for b in prompt.buttons)
    assert not cloud.link_count
    ev = _Event("绑定")
    await _command(plugin, ev)
    assert cloud.link_count == 1
    assert _link()["code"] in prompts[-1].markdown_text
    assert any(b.kind == "link" and b.data == _link()["invite"] for b in prompts[-1].buttons)
    assert "过期" in await ev.notification()
    await plugin.terminate()


@pytest.mark.parametrize("command", ["绑定", "绑定存档", "绑定 MoeNotes", "绑定 21111111111", "jp 绑定存档 123456"])
@_run_async
async def test_group_never_creates_fetches_or_sends_links(bot, command):
    plugin, cloud, _ = bot
    event = _Event(command, group_id="room", private=False)
    text = await _command(plugin, event)
    assert not cloud.link_count and not cloud.polls and not cloud.invites
    assert "绑定仅限私聊" in text and "MoeNotes" in text and "资料ID" in text
    assert "?invite" not in text and "#bind=" not in text
    prompt = binding_ui.build_bind_onboarding_prompt(is_private=False, invite_url=LEGACY_INVITE)
    assert all(b.kind != "link" for b in prompt.buttons)
    assert not event.sent
    await plugin.terminate()


@pytest.mark.parametrize(("status", "code"), [(404, "not_found"), (405, "method"),
                                             (503, "binding_links_disabled"), (503, "owner_verifier_unavailable")])
@_run_async
async def test_disabled_or_old_cloud_keeps_manual_and_legacy_invitation(bot, status, code):
    plugin, cloud, _ = bot
    cloud.create_error = CloudError("do-not-echo", status=status, code=code)
    for command in ("绑定", "绑定 MoeNotes"):
        event = _Event(command)
        text = await _command(plugin, event)
        expected = "未启用" if code == "binding_links_disabled" else "暂不可用"
        assert "资料ID" in text and expected in text
        if code == "binding_links_disabled":
            assert "配对服务暂不可用" not in text
        assert LEGACY_INVITE not in text and "旧版" not in text and "#bind=" not in text
        assert "do-not-echo" not in text and "已绑定" not in text
        assert not event.sent
    assert not cloud.polls
    await plugin.terminate()


@pytest.mark.parametrize("field", ["invite", "code", "ticket", "expiresIn"])
@_run_async
async def test_malformed_link_never_sent_or_polled(bot, field):
    plugin, cloud, _ = bot
    invalid = {"invite": "https://example.invalid/", "code": "12345", "ticket": "short", "expiresIn": 0}
    cloud.request = AsyncMock(return_value={**_link(), field: invalid[field]})
    text = await _command(plugin, _Event("绑定 MoeNotes"))
    assert "资料ID" in text and "暂不可用" in text and "#bind=" not in text
    assert "example.invalid" not in text and _link()["code"] not in text
    assert cloud.request.await_count == 1
    await plugin.terminate()


@pytest.mark.parametrize("outcome", ["expired", "pending", "empty", "error", "invalid"])
@_run_async
async def test_terminal_expiry_bounded_wait_and_errors_never_claim_success(bot, outcome, caplog):
    plugin, cloud, waits = bot
    cloud.statuses = {
        "expired": [{"state": "expired"}], "pending": [], "empty": [_complete()],
        "error": [CloudError("do-not-echo", status=403)],
        "invalid": [_complete(_result(profile="do-not-echo"))],
    }[outcome]
    event = _Event()
    await _command(plugin, event)
    assert cloud.link_count == 1
    reply = await event.notification()
    assert "已绑定" not in reply and "已导入" not in reply
    assert "绑定" in reply and "do-not-echo" not in reply + caplog.text
    if outcome == "expired":
        assert "过期" in reply
    if outcome == "pending":
        assert 290 <= sum(waits) <= 300 and 1 <= len(cloud.polls) <= 60
    await plugin.terminate()


@_run_async
async def test_pending_backs_off_and_transient_errors_respect_retry_after(bot):
    plugin, cloud, waits = bot
    cloud.statuses = [CloudError("network", code="network"), CloudError("busy", status=502),
                      CloudError("limit", status=429, retry_after=23),
                      *([{"state": "pending"}] * 4), _complete(_result())]
    event = _Event()
    await _command(plugin, event)
    assert cloud.link_count == 1
    assert "存档已导入" in await event.notification()
    assert waits[0] == 4 and waits[3] == 23 and waits[-1] == 30
    await plugin.terminate()


@_run_async
async def test_retry_after_cannot_outlive_expiry(bot):
    plugin, cloud, waits = bot
    cloud.statuses = [CloudError("limit", status=429, retry_after=450), _complete(_result())]
    event = _Event()
    await _command(plugin, event)
    assert cloud.link_count == 1
    assert "已导入" not in await event.notification()
    assert len(cloud.polls) == 1 and sum(waits) <= 300
    await plugin.terminate()


@_run_async
async def test_protocol_status_error_stops_polling_immediately(bot):
    plugin, cloud, waits = bot
    cloud.create_binding_link = AsyncMock(return_value=_link())
    calls = 0

    async def invalid_status(ticket, *, actor):
        nonlocal calls
        calls += 1
        raise CloudError("bad status payload", code="protocol")

    cloud.binding_link_status = invalid_status
    event = _Event()
    await _command(plugin, event)
    assert binding_ui.PAIR_UNCONFIRMED in await event.notification()
    assert calls == 1
    assert len(waits) <= 2
    await plugin.terminate()


@pytest.mark.parametrize("change", ["sender", "group", "origin", "cloud", "unbind", "terminate"])
@_run_async
async def test_stale_poll_cannot_notify_after_scope_or_lifecycle_change(bot, change):
    plugin, cloud, _ = bot
    entered = asyncio.Event()
    release = asyncio.Event()
    cancelled = asyncio.Event()
    old = _Event("绑定 MoeNotes")

    async def delayed(ticket, *, actor):
        if ticket != _link()["ticket"]:
            return {"state": "expired"}
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return _complete(_result())

    cloud.binding_link_status = delayed
    await _command(plugin, old)
    assert cloud.link_count == 1
    await asyncio.wait_for(entered.wait(), 1)
    if change == "sender":
        old._sender = "other"
    elif change == "group":
        old._group_id = "room"
    elif change == "origin":
        old.unified_msg_origin = "another:GroupMessage:room"
    elif change == "cloud":
        plugin._cloud_client = _Cloud()
    elif change == "unbind":
        await _command(plugin, _Event("解绑"))
    else:
        await plugin.terminate()
    if change in {"unbind", "terminate"}:
        await asyncio.wait_for(cancelled.wait(), 1)
    release.set()
    for _ in range(6):
        await asyncio.sleep(0)
    assert not old.sent
    await plugin.terminate()


@pytest.mark.parametrize("change", ["sender", "group", "origin", "cloud", "unbind", "terminate"])
@_run_async
async def test_late_creation_cannot_reveal_link_or_start_poll(bot, change):
    plugin, cloud, _ = bot
    event = _Event("绑定 MoeNotes")
    creating, release = asyncio.Event(), asyncio.Event()

    async def create(*, actor):
        if creating.is_set():
            return _link(2)
        creating.set()
        await release.wait()
        return _link()

    cloud.create_binding_link = create
    initial = asyncio.create_task(_command(plugin, event))
    await asyncio.wait_for(creating.wait(), 1)
    if change == "group":
        event._group_id = "room"
    elif change == "sender":
        event._sender = "someone-else"
    elif change == "origin":
        event.unified_msg_origin = "wrong:GroupMessage:room"
    elif change == "cloud":
        plugin._cloud_client = _Cloud()
    elif change == "unbind":
        await _command(plugin, _Event("解绑"))
    else:
        await plugin.terminate()
    release.set()
    assert not await initial
    assert not event.sent and all(ticket != _link()["ticket"] for _, ticket in cloud.polls)
    await plugin.terminate()


@_run_async
async def test_duplicate_pairing_reuses_active_prompt(bot):
    plugin, cloud, _ = bot
    first = _Event("绑定 MoeNotes")
    first_text = await _command(plugin, first)
    second = _Event("绑定 MoeNotes")
    second_text = await _command(plugin, second)
    assert cloud.link_count == 1
    assert _link()["invite"] in first_text and _link()["invite"] in second_text
    assert _link()["code"] in second_text
    assert not second.sent
    await plugin.terminate()


@_run_async
async def test_concurrent_duplicate_pairing_waits_for_first_link(bot):
    plugin, cloud, _ = bot
    creating, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def create(*, actor):
        nonlocal calls
        calls += 1
        creating.set()
        await release.wait()
        return _link()

    cloud.create_binding_link = create
    first, second = _Event("绑定 MoeNotes"), _Event("绑定 MoeNotes")
    t1 = asyncio.create_task(_command(plugin, first))
    await asyncio.wait_for(creating.wait(), 1)
    t2 = asyncio.create_task(_command(plugin, second))
    for _ in range(5):
        await asyncio.sleep(0)
    assert not t2.done()
    release.set()
    text1, text2 = await asyncio.wait_for(asyncio.gather(t1, t2), 1)
    assert calls == 1
    assert _link()["invite"] in text1 and _link()["invite"] in text2
    assert _link()["code"] in text2
    await plugin.terminate()


@_run_async
async def test_rate_limited_pairing_start_shows_wait_without_echo(bot):
    plugin, cloud, _ = bot
    cloud.create_error = CloudError(
        "do-not-echo", status=429, code="binding_link_rate_limited", retry_after=27
    )
    text = await _command(plugin, _Event("绑定 MoeNotes"))
    assert "27 秒" in text and "频繁" in text
    assert "do-not-echo" not in text and "尚未开始配对" not in text
    assert cloud.link_count == 1
    await plugin.terminate()


def test_validate_binding_link_uses_configured_invite_base():
    ticket = "1" * 43
    message = {"ticket": ticket, "code": "012345", "expiresIn": 300}
    custom = {
        **message,
        "invite": f"https://notes.example/account?invite=app_demo#bind={ticket}",
    }
    assert cloud_mod.validate_binding_link(
        custom, invite_base="https://notes.example/account"
    ) == custom
    with pytest.raises(CloudError):
        cloud_mod.validate_binding_link(custom)
    for bad in (
        f"http://notes.example/account?invite=app_demo#bind={ticket}",
        f"https://user@notes.example/account?invite=app_demo#bind={ticket}",
        f"https://notes.example/account?invite=app_demo&extra=1#bind={ticket}",
        f"https://notes.example/account?invite=app_demo#bind={'2' * 43}",
        f"https://notes.example/other?invite=app_demo#bind={ticket}",
        f"https://other.example/account?invite=app_demo#bind={ticket}",
    ):
        with pytest.raises(CloudError):
            cloud_mod.validate_binding_link(
                {**message, "invite": bad}, invite_base="https://notes.example/account"
            )


@_run_async
async def test_binding_list_caches_save_state_briefly_and_invalidates(bot):
    plugin, cloud, _ = bot
    cloud.rows = [{"id": 1, "region": "jp", "profileId": "42", "slotOrder": 1, "isPrimary": True}]
    calls = 0

    async def save_access(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise CloudError("unverified", status=403, code="proof_required")

    async def delete_binding(*args, **kwargs):
        return {"deleted": True}

    cloud.save_access = save_access
    cloud.delete_binding = delete_binding
    await _command(plugin, _Event("绑定列表"))
    await _command(plugin, _Event("绑定列表"))
    assert calls == 1
    await _command(plugin, _Event("解绑存档 u1"))
    await _command(plugin, _Event("绑定列表"))
    assert calls == 2
    await plugin.terminate()


@_run_async
async def test_private_fallback_checks_destination_again_after_qq_failure(bot):
    plugin, cloud, _ = bot
    plugin.config["qq_official_buttons"] = True
    event = _Event()

    async def failed_send(*args):
        event._group_id = "room"
        return False

    plugin._qq_buttons.send = failed_send
    assert not await _command(plugin, event)
    assert not event.sent and not cloud.polls
    await plugin.terminate()


@_run_async
async def test_bare_bind_starts_pairing_even_when_binding_list_fails(bot):
    plugin, cloud, _ = bot
    cloud.list_bindings_with_preferences = AsyncMock(side_effect=CloudError("network", code="network"))
    text = await _command(plugin, _Event())
    assert cloud.link_count == 1
    assert _link()["invite"] in text and _link()["code"] in text
    await plugin.terminate()


@_run_async
async def test_explicit_pairing_without_cloud_requires_cloud_and_offers_lookup(bot):
    plugin, _, _ = bot
    plugin._cloud_client = None
    for command in ("绑定", "绑定 MoeNotes", "绑定 21111111111"):
        text = await _command(plugin, _Event(command))
        assert "ournotes-cloud" in text and "查资料 资料ID" in text and "#bind=" not in text
    await plugin.terminate()


@_run_async
async def test_private_id_binding_rejects_bookmark_and_guides_to_link(bot):
    plugin, cloud, _ = bot
    cloud.create_binding = AsyncMock()
    text = await _command(plugin, _Event("绑定 21111111111"))
    assert "MoeNotes 链接" in text and "查资料 资料ID" in text
    assert cloud.link_count == 0
    cloud.create_binding.assert_not_awaited()
    await plugin.terminate()


@_run_async
async def test_short_expiration_counts_time_spent_in_network(bot, monkeypatch):
    plugin, cloud, waits = bot
    clock = [0]
    monkeypatch.setattr(plugin_main, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    cloud.create_binding_link = AsyncMock(return_value={**_link(), "expiresIn": 12})

    async def slow_response(*args, **kwargs):
        clock[0] = 14
        return _complete(_result())

    cloud.binding_link_status = slow_response
    event = _Event()
    await _command(plugin, event)
    reply = await event.notification()
    assert "已导入" not in reply and waits == [4]
    await plugin.terminate()


@_run_async
async def test_private_notification_refuses_group_or_mismatched_proactive_origin(bot):
    plugin, _, _ = bot
    plugin.context.send_message = AsyncMock()
    for origin in ("qq-bot-1:GroupMessage:room", "other:FriendMessage:10001", "qq-bot-1:FriendMessage:someone-else"):
        event = _Event()
        event.send = None
        event.unified_msg_origin = origin
        await _command(plugin, event)
        for _ in range(5):
            await asyncio.sleep(0)
    plugin.context.send_message.assert_not_awaited()
    await plugin.terminate()


@_run_async
async def test_different_actors_and_private_astrbot_context_target(bot):
    plugin, cloud, _ = bot
    one, two = _Event(sender="first"), _Event(sender="second")
    two.send = None
    plugin.context.send_message = AsyncMock(return_value=True)
    cloud.statuses = [{"state": "expired"}] * 2
    await _command(plugin, one)
    await _command(plugin, two)
    assert cloud.link_count == 2
    assert "过期" in await one.notification()
    for _ in range(6):
        await asyncio.sleep(0)
    plugin.context.send_message.assert_awaited_once()
    assert plugin.context.send_message.await_args.args[0] == two.unified_msg_origin
    assert {actor.sender for actor, _ in cloud.polls} == {"first", "second"}
    await plugin.terminate()


@_run_async
async def test_qq_rejection_does_not_log_payload_and_keeps_plain_fallback(bot, caplog):
    plugin, cloud, _ = bot
    caplog.set_level(logging.DEBUG)
    plugin.config["qq_official_buttons"] = True
    event = _Event(post_c2c_message=AsyncMock(side_effect=RuntimeError("do-not-log")))
    text = await _command(plugin, event)
    assert "do-not-log" not in caplog.text
    assert _link()["invite"] in text and _link()["code"] in text
    await plugin.terminate()


@_run_async
async def test_binding_help_explains_both_methods_without_starting_pairing(bot):
    plugin, cloud, _ = bot
    text = await _command(plugin, _Event("绑定 help"))
    assert "绑定 MoeNotes" in text and "私聊" in text and "资料ID" in text and "不要" in text
    assert not cloud.link_count and not cloud.invites
    await plugin.terminate()


def test_result_text_keeps_confirmed_rows_when_a_denied_row_has_no_target():
    text = binding_ui.format_binding_results([
        _result("imported", "20000000001", region="tw", slotOrder=1, isPrimary=True),
        {"status": "denied"},
    ])
    assert "繁中服 20000000001 u1（主号） · 已绑定，存档已导入" in text
    assert "未绑定，授权被拒绝" in text
    assert "暂时无法确认" not in text
    # Imported/limit rows still require a valid target; denied rows never echo raw fields.
    assert binding_ui.format_binding_results([{"status": "imported"}]) == binding_ui.PAIR_UNCONFIRMED
    assert "raw-value" not in binding_ui.format_binding_results([{"region": "xx", "profileId": "raw-value", "status": "denied"}])


def test_profile_not_found_keeps_the_grant_explanation_separate_from_denial():
    text = binding_ui.format_binding_results([
        {"region": "en", "profileId": "30000000009", "status": "profile_not_found"},
        _result("imported", "20000000001", region="tw", slotOrder=1, isPrimary=True),
    ])
    assert "国际服 30000000009 · 未绑定，未找到公开资料" in text
    assert "授权仍保留在 MoeNotes" in text
    assert "已绑定，存档已导入" in text
    assert "授权被拒绝" not in text
    assert "未绑定，未找到公开资料" in binding_ui.format_binding_results([{"status": "profile_not_found"}])


@_run_async
@pytest.mark.parametrize(
    "identity",
    [
        {"extras": {"mzkbot_openid": "OPENID_ORIGINAL"}},
        {"original_openid": "OPENID_ORIGINAL"},
    ],
)
async def test_private_binding_accepts_identity_replaced_sender(bot, identity):
    """qqofficial_bind may replace sender.user_id with QQ; origin still uses openid."""
    plugin, cloud, _ = bot
    event = _Event("绑定 MoeNotes", sender="2155762216", **identity)
    event.unified_msg_origin = "qq-bot-1:FriendMessage:OPENID_ORIGINAL"
    cloud.statuses = [{"state": "expired"}]
    text = await _command(plugin, event)
    assert cloud.link_count == 1
    assert _link()["invite"] in text and _link()["code"] in text
    for _ in range(5):
        await asyncio.sleep(0)
    assert cloud.polls and cloud.polls[0][0].sender == "2155762216"
    await plugin.terminate()


@_run_async
async def test_private_binding_rejects_origin_sender_not_matching_original_identity(bot):
    plugin, cloud, _ = bot
    event = _Event(
        "绑定 MoeNotes",
        sender="2155762216",
        original_openid="OPENID_ORIGINAL",
        extras={"mzkbot_openid": "OPENID_ORIGINAL"},
    )
    event.unified_msg_origin = "qq-bot-1:FriendMessage:SOMEONE_ELSE"
    text = await _command(plugin, event)
    assert cloud.link_count == 0
    assert text == ""
    await plugin.terminate()
