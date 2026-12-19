"""Tests for privacy toggles, @member cross-queries, save refresh, and UI prompts."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import importlib
import logging
from pathlib import Path
import sys
import types
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.star" in sys.modules:
        return
    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon.privacy")
    api.AstrBotConfig = dict
    event_module = types.ModuleType("astrbot.api.event")
    event_module.AstrMessageEvent = type("AstrMessageEvent", (), {})
    event_module.filter = types.SimpleNamespace(regex=lambda pattern: lambda function: function)
    star_module = types.ModuleType("astrbot.api.star")

    class Star:
        def __init__(self, context, config=None):
            self.context = context

    star_module.Star = Star
    star_module.Context = type("Context", (), {})
    sys.modules.update({
        "astrbot": astrbot,
        "astrbot.api": api,
        "astrbot.api.event": event_module,
        "astrbot.api.star": star_module,
    })


_ensure_astrbot_stubs()
plugin_main = importlib.import_module("astrbot_plugin_bdon.main")
binding_ui = importlib.import_module("astrbot_plugin_bdon.bdon.binding_ui")
owner_mod = importlib.import_module("astrbot_plugin_bdon.bdon.owner")
prefs_mod = importlib.import_module("astrbot_plugin_bdon.bdon.preferences")


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


@dataclass
class At:
    qq: str
    name: str = ""


class _FakeEvent:
    def __init__(
        self,
        text: str,
        *,
        sender_id: str = "10001",
        group_id: str = "20001",
        self_id: str = "99999",
        private: bool = False,
        platform_name: str = "aiocqhttp",
        segments: list[Any] | None = None,
    ) -> None:
        self._text = text
        self._sender_id = sender_id
        self._group_id = "" if private else group_id
        self._self_id = self_id
        self._private = private
        self._platform_name = platform_name
        self.message_obj = SimpleNamespace(
            self_id=self_id,
            message=list(segments or []),
        )
        self.stopped = False

    def get_platform_name(self) -> str:
        return self._platform_name

    def get_platform_id(self) -> str:
        return "qq-main"

    def get_self_id(self) -> str:
        return self._self_id

    def get_sender_id(self) -> str:
        return self._sender_id

    def get_group_id(self) -> str:
        return self._group_id

    def is_private_chat(self) -> bool:
        return self._private

    def is_admin(self) -> bool:
        return False

    def stop_event(self) -> None:
        self.stopped = True

    def plain_result(self, text: str) -> tuple[str, str]:
        return ("plain", text)

    def image_result(self, path: str) -> tuple[str, str]:
        return ("image", path)


def test_script_preference_drop_cache_vs_clear_all(tmp_path: Path) -> None:
    store = prefs_mod.ScriptPreferenceStore(tmp_path / "scripts.json")
    store.set("user-a", "simplified")
    store.drop_cache()
    reloaded = prefs_mod.ScriptPreferenceStore(tmp_path / "scripts.json")
    assert reloaded.get("user-a") == "simplified"
    reloaded.clear_all()
    assert prefs_mod.ScriptPreferenceStore(tmp_path / "scripts.json").get("user-a") == ""


def test_user_privacy_store_and_mask() -> None:
    assert prefs_mod.mask_profile_id("21119987976") == "*******7976"
    assert prefs_mod.mask_profile_id("1234") == "****"


def test_extract_at_targets_ignores_bot_and_all() -> None:
    ev = _FakeEvent(
        "查资料 @Friend",
        sender_id="10001",
        self_id="99999",
        segments=[At("99999", "Bot"), At("all", "All"), At("55555", "Friend")],
    )
    assert owner_mod.extract_at_targets(ev) == ("55555",)
    assert owner_mod.actor_for_target(ev, "55555") == owner_mod.Actor("qq", "55555", private=False, group=True)


def test_privacy_commands_and_mention_gates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _name: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})

    async def scenario() -> None:
        caller = _FakeEvent("隐藏全部", sender_id="55555", private=True)
        out = [item async for item in plugin._handle_privacy(caller, "", "隐藏全部", "")]
        assert out and out[0][0] == "plain" and "已开启" in out[0][1]

        target_actor = owner_mod.actor_for_target(caller, "55555")
        assert target_actor is not None
        assert plugin.privacy_store.get(target_actor.storage_key).hide_id is True
        assert plugin.privacy_store.get(target_actor.storage_key).hide_profile is True
        assert plugin.privacy_store.get(target_actor.storage_key).hide_ranking is True

        class _Cloud:
            configured = True

            async def close(self) -> None:
                return None

            async def list_bindings_with_preferences(self, platform: str, user: str, **_kwargs: Any):
                if user == "55555":
                    return ([{"id": 9, "region": "tw", "profileId": "21119987976", "isPrimary": True}], "tw")
                return ([], "tw")

        cloud = _Cloud()
        plugin._get_online_client = lambda: cloud  # type: ignore[method-assign]
        plugin._get_cloud_client = lambda: cloud  # type: ignore[method-assign]

        mention_event = _FakeEvent(
            "查资料 @Friend",
            sender_id="10001",
            segments=[At("55555", "Friend")],
        )
        res = [
            item
            async for item in plugin._handle_profile_command(
                mention_event, "tw", "cn", "", SimpleNamespace(), "profile", "@Friend"
            )
        ]
        assert res and "隐藏资料" in res[0][1]

        rank_event = _FakeEvent(
            "查排行 @Friend",
            sender_id="10001",
            segments=[At("55555", "Friend")],
        )
        res_rank = [
            item
            async for item in plugin._handle_personal_ranking(
                rank_event, "tw", "cn", "", "@Friend", cloud
            )
        ]
        assert res_rank and "隐藏排行" in res_rank[0][1]

        show_ev = _FakeEvent("显示全部", sender_id="55555", private=True)
        res_show = [item async for item in plugin._handle_privacy(show_ev, "", "显示全部", "")]
        assert res_show and "已关闭" in res_show[0][1]
        assert plugin.privacy_store.get(target_actor.storage_key) == prefs_mod.PrivacySettings()

    _run(scenario())


def test_refresh_save_command_syncs_and_clears_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _name: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})

    class _Cloud:
        configured = True

        def __init__(self) -> None:
            self.imported = False

        async def close(self) -> None:
            return None

        async def list_bindings_with_preferences(self, *_args: Any, **_kwargs: Any):
            return ([{"id": 11, "region": "tw", "profileId": "21119987976", "isPrimary": True}], "tw")

        async def save_access(self, binding_id: int, *, actor: Any, region: str):
            return owner_mod.SaveAccess(
                binding_id=binding_id,
                region=region,
                profile_id="21119987976",
                generation=1,
                snapshot_version=2 if self.imported else 1,
                proof_version="pv1",
                stale=not self.imported,
                save_version="sv2",
            )

        async def import_save(self, binding_id: int, *, actor: Any, region: str):
            self.imported = True
            return {
                "bindingId": binding_id,
                "region": region,
                "profileId": "21119987976",
                "generation": 1,
                "snapshotVersion": 2,
                "proofVersion": "pv1",
            }

    cloud = _Cloud()
    plugin._get_cloud_client = lambda: cloud  # type: ignore[method-assign]

    async def scenario() -> None:
        private_ev = _FakeEvent("更新存档", sender_id="10001", private=True)
        out = [item async for item in plugin._handle_refresh_save(private_ev, "tw", "")]
        assert cloud.imported is True
        assert out and "已同步" in out[0][1] and "v2" in out[0][1]

        out_again = [item async for item in plugin._handle_refresh_save(private_ev, "tw", "")]
        assert out_again and "已是最新版本" in out_again[0][1]

    _run(scenario())


def test_binding_prompts_include_refresh_and_unbind_all_buttons() -> None:
    rows = [
        {"id": 11, "region": "tw", "profileId": "21111111111", "displayName": "Alpha", "isPrimary": True},
        {"id": 12, "region": "tw", "profileId": "22222222222", "displayName": "Beta", "isPrimary": False},
    ]
    status = binding_ui.build_bind_status_prompt(
        rows,
        default_region="tw",
        is_private=True,
        has_cloud=True,
        save_states={11: binding_ui.SAVE_STATE_IMPORTED},
        save_times={11: "快照 v3"},
    )
    assert "快照 v3" in status.plain_text
    assert any(btn.data == "/更新存档" for btn in status.buttons)
    unbind = binding_ui.build_unbind_prompt(rows, default_region="tw")
    all_btn = [btn for btn in unbind.buttons if btn.label == "解绑全部"]
    assert all_btn and all_btn[0].enter is False and all_btn[0].data == "/解绑存档 全部"


def test_unresolved_at_target_does_not_fall_back_to_self(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _name: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})

    class _ForbiddenCloud:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"cloud should not be used for unresolved @: {name}")

    cloud = _ForbiddenCloud()
    plugin._get_online_client = lambda: cloud  # type: ignore[method-assign]
    plugin._get_cloud_client = lambda: cloud  # type: ignore[method-assign]
    event = _FakeEvent(
        "查资料 @Mystery",
        sender_id="10001",
        private=True,
        segments=[At("default", "Mystery")],
    )

    async def scenario() -> None:
        expected = [("plain", "无法识别被 @ 的用户，请确认对方是有效账号后再试。")]
        results = [
            item
            async for item in plugin._handle_profile_command(
                event, "tw", "cn", "", SimpleNamespace(), "profile", "@Mystery"
            )
        ]
        assert results == expected
        card = [
            item async for item in plugin._handle_profile_card_raw(
                event, "tw", "", "@Mystery"
            )
        ]
        assert card == expected
        ranking = [
            item async for item in plugin._handle_personal_ranking(
                event, "tw", "cn", "", "@Mystery", cloud
            )
        ]
        assert ranking == expected

    asyncio.run(scenario())
