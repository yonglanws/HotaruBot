"""Regression tests for Stage 1 fixes in astrbot_plugin_bdon."""

from __future__ import annotations

import asyncio
import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from test_binding_flow_and_buttons import _FakeQQEvent, _collect, cloud_mod, plugin_main
from test_binding_links import _Event, _command, _complete, _link, _result, bot  # noqa: F401
from test_owner import _run_async

render_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")


@_run_async
async def test_poll_binding_link_preserves_completed_even_if_clock_advances_after_resolve(bot, monkeypatch):  # noqa: F811
    plugin, cloud, _ = bot
    now = [0.0]
    monkeypatch.setattr(plugin_main, "time", SimpleNamespace(monotonic=lambda: now[0]))

    orig_is_current = plugin._binding_link_is_current

    def advance_right_after_resolve(*args, **kwargs):
        ok = orig_is_current(*args, **kwargs)
        if now[0] >= 6.0:
            now[0] = 999.0
        return ok

    async def fast_status(_ticket, *, actor):
        now[0] = 6.0
        return _complete(_result("imported", "20000000001", region="tw", slotOrder=1, isPrimary=True))

    cloud.binding_link_status = fast_status
    monkeypatch.setattr(plugin, "_binding_link_is_current", advance_right_after_resolve)
    event = _Event("绑定 MoeNotes")
    await _command(plugin, event)
    reply = await event.notification()
    assert "已绑定，存档已导入" in reply
    assert "超时" not in reply
    await plugin.terminate()


@_run_async
async def test_character_rank_rows_cooldown_prevents_repeated_force_sync():
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    sync_calls = 0

    class _Manager:
        def read_table(self, _region, _name):
            return []

        async def get_dataset(self, _region, _script, force_sync=False):
            nonlocal sync_calls
            if force_sync:
                sync_calls += 1

    plugin.manager = _Manager()  # type: ignore[assignment]
    first = await plugin._character_rank_rows("tw", "simplified")
    second = await plugin._character_rank_rows("tw", "simplified")
    assert first == [] and second == []
    assert sync_calls == 1


@_run_async
async def test_unbind_save_invalidates_cache_on_partial_failure():
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    event = _FakeQQEvent("解绑存档 全部")
    actor = plugin_main.actor_from_event(event)
    assert actor is not None

    access = plugin_main.SaveAccess(10, "tw", "20000000001", 1, 1, "proof-1")
    plugin._save_summaries[(10, actor, access, "summary")] = object()  # type: ignore[assignment]

    deleted: list[int] = []

    class _PartialCloud:
        configured = True
        base = "http://cloud.local"

        async def list_bindings(self, *, actor):
            return [
                {"id": 10, "region": "tw", "profileId": "20000000001", "slotOrder": 1, "isPrimary": True},
                {"id": 20, "region": "jp", "profileId": "100000000", "slotOrder": 1, "isPrimary": True},
            ]

        async def list_bindings_with_preferences(self, *args, actor=None, **kwargs):
            return await self.list_bindings(actor=actor), "tw"

        async def get_preferences(self, *, actor):
            return "tw"

        async def delete_binding(self, bid: int, *, actor, region):
            if bid == 10:
                deleted.append(bid)
                return {}
            raise cloud_mod.CloudError("后端暂时不可用", status=503, code="upstream")

    partial = _PartialCloud()
    plugin._binding_save_cache[(actor.storage_key, id(partial))] = (999999999.0, {10: "ok"}, "")
    plugin._cloud_client = partial  # type: ignore[assignment]
    plugin._get_cloud_client = lambda: partial  # type: ignore[method-assign]
    results = await _collect(plugin._handle_binding(event, "tw", "", "unbind_save", "全部"))
    assert deleted == [10]
    assert not any(key[0] == actor.storage_key for key in plugin._binding_save_cache)
    assert not any(key[1] == actor for key in plugin._save_summaries)
    assert results and "已解绑部分资料" in results[0][1]


def test_gacha_user_keys_by_actor_across_adapters():
    qq_ev = _FakeQQEvent("抽卡", platform_name="qq_official", platform_id="qq-bot-1", sender="12345")
    onebot_ev = _FakeQQEvent("抽卡", platform_name="aiocqhttp", platform_id="ob-bot-1", sender="12345")
    k1 = plugin_main.BdonPlugin._gacha_user(qq_ev)
    k2 = plugin_main.BdonPlugin._gacha_user(onebot_ev)
    # Numeric QQ senders share the canonical "qq" identity across adapters.
    assert k1 == k2 == plugin_main.actor_from_event(qq_ev).storage_key
    assert plugin_main.actor_from_event(qq_ev).platform == "qq"
    openid_ev = _FakeQQEvent("抽卡", platform_name="qq_official", platform_id="qq-bot-1", sender="OPENID_ABC")
    assert plugin_main.actor_from_event(openid_ev).platform.startswith("bot:")


def test_cleanup_helpers_tolerate_concurrent_unlink(tmp_path: Path, monkeypatch):
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.profile_card_dir = tmp_path
    kept = tmp_path / "keep.png"
    vanished = tmp_path / "vanished.png"
    kept.write_bytes(b"png")
    vanished.write_bytes(b"png")

    orig_stat = Path.stat

    def flaky_stat(self: Path, *args, **kwargs):
        if self.name == "vanished.png":
            raise FileNotFoundError("vanished")
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", flaky_stat)
    plugin._cleanup_profile_cards()
    assert kept.exists()

    rendered = render_mod._save_render(tmp_path, b"new", "image/png", 5)
    assert rendered.exists()


@_run_async
async def test_cloud_client_uses_extended_timeout_for_save_and_deck():
    client = cloud_mod.CloudClient("http://cloud.local", api_key="k", timeout=20)
    calls: list[tuple[str, float | None]] = []

    async def fake_request(method, path, **kwargs):
        calls.append((path, kwargs.get("timeout")))
        return {}

    client.request = fake_request  # type: ignore[method-assign]
    await client.import_save(1)
    await client.save_progression(1, auto_import=True)
    await client.save_progression(1, auto_import=False, refresh=False)
    await client.create_deck_job(binding_id=1, event_id=2, song_id=3, difficulty="expert", goal={"kind": "score"})

    assert calls == [
        ("/v1/saves/import", 105.0),
        ("/v1/saves/progression/1", 105.0),
        ("/v1/saves/progression/1", None),
        ("/v1/deck/jobs", 105.0),
    ]
