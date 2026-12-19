"""Regression tests for the second audit round (data safety + UX fixes)."""

from __future__ import annotations

import asyncio
import base64
import gzip
import importlib
import io
import json
import types
from pathlib import Path
from typing import Any

import pytest

from test_cloud_and_deck import _FakeEvent, _sample_catalog, deck_mod, plugin_main, save_mod
from test_command_shortcuts import _DeckCloud, _plugin as _deck_plugin, _run as _run_deck
from test_owner import _run_async

profile_mod = importlib.import_module("astrbot_plugin_bdon.bdon.profile")
cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")
owner_mod = importlib.import_module("astrbot_plugin_bdon.bdon.owner")
bounded_mod = importlib.import_module("astrbot_plugin_bdon.bdon.bounded")
binding_ui = importlib.import_module("astrbot_plugin_bdon.bdon.binding_ui")
help_mod = importlib.import_module("astrbot_plugin_bdon.bdon.help")
commands = importlib.import_module("astrbot_plugin_bdon.bdon.commands")


async def _collect(gen):
    return [item async for item in gen]


def _cloud_plugin(monkeypatch, tmp_path, cloud, config=None):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _name: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False, **(config or {})})
    plugin._get_cloud_client = lambda: cloud  # type: ignore[method-assign]
    plugin._get_online_client = lambda: cloud  # type: ignore[method-assign]
    return plugin


# -- input validation / bounded responses ------------------------------------


def test_profile_ids_reject_huge_and_non_ascii_digits():
    assert profile_mod.validate_profile_id("jp", "9" * 5000) is None
    assert profile_mod.validate_profile_id("jp", "１２３") is None
    assert profile_mod.validate_profile_id("tw", "２１１１９９８７９７６") is None
    assert profile_mod.validate_profile_id("jp", "000123") == "123"
    assert profile_mod.validate_profile_id("tw", "21119987976") == "21119987976"
    assert profile_mod.infer_profile_region("9" * 5000) is None
    assert profile_mod.infer_profile_region("２１１１９９８７９７６") is None


def test_deck_spaced_event_and_huge_numbers_are_safe():
    catalog = _sample_catalog()
    parsed = deck_mod.parse_deck_args("活动 4 迷星叫", catalog, "tw")
    assert parsed["eventId"] == 4
    assert parsed["songId"] == 100001
    with pytest.raises(deck_mod.DeckUsageError):
        deck_mod.parse_deck_args("迷星叫 " + "9" * 5000, catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError):
        deck_mod.parse_deck_args("活动 " + "9" * 5000, catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError):
        deck_mod.parse_deck_args("迷星叫 ex 加成" + "9" * 5000, catalog, "tw")


def test_chart_parser_accepts_named_song_with_digit_difficulty():
    parse = plugin_main.BdonPlugin._parse_chart_args
    assert parse("迷星叫 1") == ("迷星叫", "easy")
    assert parse("迷星叫 3") == ("迷星叫", "hard")
    assert parse("3 4") == ("3", "expert")
    assert parse("#15 4") == ("15", "expert")
    assert parse("1 ex") == ("1", "expert")
    assert parse("迷星叫") == ("迷星叫", None)


@_run_async
async def test_chart_rejects_unavailable_requested_difficulty():
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    difficulty = types.SimpleNamespace(key="expert", chart_key="x/ex", label="EX")
    song = types.SimpleNamespace(
        id=1, display_id=1, title_for_search="迷星叫", difficulties=[difficulty]
    )
    dataset = types.SimpleNamespace(
        songs=[song], items_for=lambda kind: [song] if kind == "song" else []
    )
    replies = await _collect(
        plugin._handle_chart(_FakeEvent("查谱面 #1 1"), "tw", "cn", "", dataset, "#1 1")
    )
    assert replies and "没有 EZ 难度谱面" in replies[0][1]


@_run_async
async def test_event_deck_rejects_invalid_player_id(monkeypatch, tmp_path):
    class _Cloud:
        async def event_deck(self, *_args, **_kwargs):
            raise AssertionError("invalid player id must not reach upstream")

    plugin = _cloud_plugin(monkeypatch, tmp_path, _Cloud())
    replies = await _collect(
        plugin._handle_cloud_query(
            _FakeEvent("查卡组 4 bad/id"), "tw", "", "event_deck", "4 bad/id"
        )
    )
    assert replies and "玩家 ID 格式无效" in replies[0][1]


def test_save_extract_player_caps_decompressed_bomb(monkeypatch):
    monkeypatch.setattr(save_mod, "MAX_JSON_BYTES", 1024)
    raw = gzip.compress(b'{"_player":{"_x":"' + b"a" * 5000 + b'"}}')
    with pytest.raises(save_mod.SaveError, match="上限"):
        save_mod.extract_player(raw)


def test_save_high_scores_reads_nested_difficulty_rows():
    player = {
        "_liveMusicResults": [
            {
                "_mLiveMusicId": 100001,
                "_difficulties": [
                    {"_difficulty": 3, "_highScore": 900000},
                    {"_difficulty": 1, "_highScore": 500000},
                ],
            }
        ]
    }
    assert save_mod.extract_high_scores(player) == {100001: 900000}


def test_scoped_binding_store_drops_malformed_rows_and_validates_set(tmp_path):
    actor = owner_mod.Actor("fixture", "user", True)
    store = profile_mod.ScopedBindingStore(tmp_path / "v2.json", tmp_path / "legacy.json")
    store.path.write_text(
        json.dumps(
            {
                "version": 2,
                "bookmarks": {
                    actor.storage_key: {
                        "tw": {"profile_id": "21119987976", "bound_at": "x"},
                        "jp": {"profile_id": "not-a-number"},
                        "en": "broken",
                    },
                    "other": "broken",
                },
                "unbound": {actor.storage_key: ["kr", "bogus", 3], "bad": "x"},
                "legacyBookmarks": [{"region": "tw", "profile_id": "21119987976"}, "bad"],
            }
        ),
        encoding="utf-8",
    )
    binding = asyncio.run(store.get(actor, "tw"))
    assert binding is not None and binding.profile_id == "21119987976"
    assert asyncio.run(store.get(actor, "jp")) is None
    with pytest.raises(ValueError):
        asyncio.run(store.set(actor, profile_mod.SaveBinding("jp", "bad", "jp", "")))


def test_legacy_binding_store_write_failure_raises_and_keeps_memory(tmp_path, monkeypatch):
    store = profile_mod.BindingStore(tmp_path / "bindings.json")
    binding = profile_mod.SaveBinding("tw", "21119987976", "intl", "now")

    def fail_replace(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(profile_mod.os, "replace", fail_replace)
    with pytest.raises(OSError):
        asyncio.run(store.set("user", binding))
    monkeypatch.undo()
    assert asyncio.run(store.get("user")) is None
    assert not list(tmp_path.glob("*.part"))


class _TooLargeResponse:
    status = 200
    headers = {"Content-Length": str(10 * 1024 * 1024)}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


def test_cloud_and_profile_network_errors_hide_transport_details():
    import aiohttp

    leaked = "http://127.0.0.1:8081 secret-token internal traceback"

    class _FailingResponse:
        async def __aenter__(self):
            raise aiohttp.ClientError(leaked)

        async def __aexit__(self, *_args):
            return False

    class _FailingSession:
        closed = False

        def request(self, *_args, **_kwargs):
            return _FailingResponse()

        def get(self, *_args, **_kwargs):
            return _FailingResponse()

    cloud_client = cloud_mod.CloudClient("https://cloud.invalid", "k", session=_FailingSession())
    with pytest.raises(cloud_mod.CloudError) as cloud_info:
        asyncio.run(cloud_client.request("GET", "/v1/status"))
    assert cloud_info.value.code == "network"
    assert leaked not in str(cloud_info.value)

    profile_client = profile_mod.MoeNotesClient("secret", session=_FailingSession())
    profile_client._limiter.acquire = lambda: asyncio.sleep(0)  # type: ignore[method-assign]
    with pytest.raises(profile_mod.ProfileError) as profile_info:
        asyncio.run(profile_client._request("moenotes/tw/profile/21119987976"))
    assert profile_info.value.code == "network"
    assert leaked not in str(profile_info.value)


def test_client_error_mapping_bounds_untrusted_text():
    raw_html = b"<html>proxy internal-secret " + b"x" * 5000 + b"</html>"
    html_err = cloud_mod.CloudClient._error(502, raw_html, {"X-Request-Id": "req-1"})
    assert html_err.code == "http_502"
    assert "internal-secret" not in str(html_err)
    assert "<html>" not in str(html_err)
    assert len(str(html_err)) < 100

    huge = json.dumps(
        {
            "error": {"code": "c" * 1000, "message": "m" * 10000},
            "requestId": "r" * 500,
        }
    ).encode()
    cloud_err = cloud_mod.CloudClient._error(
        500, huge, {"Retry-After": "999999999999999999999"}
    )
    assert len(str(cloud_err)) <= 300
    assert len(cloud_err.code) <= 64
    assert len(cloud_err.request_id) <= 128
    assert cloud_err.retry_after == 86400

    capped = cloud_mod.CloudClient._error(429, b"{}", {"Retry-After": "999999999"})
    assert capped.retry_after == 86400

    profile_err = profile_mod.MoeNotesClient._error(500, huge, {"Retry-After": "999999999"})
    assert len(profile_err.code) <= 64
    assert len(str(profile_err)) <= 360
    assert profile_err.retry_after == 0  # non-429 errors do not keep Retry-After

    profile_limited = profile_mod.MoeNotesClient._error(
        429, b'{"error":{"message":"' + b"m" * 5000 + b'"}}', {"Retry-After": "999999999"}
    )
    assert profile_limited.retry_after == 86400
    assert len(str(profile_limited)) < 120


def test_cloud_and_openplatform_disable_redirects_and_cap_responses(monkeypatch):
    captured: list[dict[str, Any]] = []

    class _Session:
        closed = False

        def request(self, method, url, **options):
            captured.append(options)
            return _TooLargeResponse()

        def get(self, url, **options):
            captured.append(options)
            return _TooLargeResponse()

    monkeypatch.setattr(cloud_mod, "MAX_CLOUD_RESPONSE_BYTES", 1024)
    client = cloud_mod.CloudClient("https://cloud.invalid", "k", session=_Session())
    with pytest.raises(cloud_mod.CloudError) as info:
        asyncio.run(client.request("GET", "/v1/status"))
    assert info.value.code == "too_large"
    assert captured[-1]["allow_redirects"] is False

    monkeypatch.setattr(profile_mod, "MAX_PROFILE_RESPONSE_BYTES", 1024)
    profile_client = profile_mod.MoeNotesClient("secret", session=_Session())
    profile_client._limiter.acquire = lambda: asyncio.sleep(0)  # type: ignore[method-assign]
    with pytest.raises(profile_mod.ProfileError) as info2:
        asyncio.run(profile_client._request("moenotes/tw/profile/21119987976"))
    assert info2.value.code == "too_large"
    assert captured[-1]["allow_redirects"] is False


def test_download_image_bounds_response_and_refuses_redirects(monkeypatch):
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    options: list[dict[str, Any]] = []

    class _Response:
        status = 302
        headers: dict[str, str] = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def read(self):
            return b"x"

    class _Session:
        def get(self, url, **kwargs):
            options.append(kwargs)
            return _Response()

    plugin._get_http_session = lambda: _Session()  # type: ignore[method-assign]
    assert asyncio.run(plugin._download_image("https://assets.bdon.moe/a.png")) is None
    assert options and options[-1]["allow_redirects"] is False


# -- data safety: group reads, preferences, caches ---------------------------


class _GroupCloud:
    def __init__(self, *, snapshot: int = 1, stale: bool = False):
        self.snapshot = snapshot
        self.stale = stale
        self.progression_calls: list[bool] = []

    async def save_access(self, binding_id, *, actor=None, region=None):
        return owner_mod.SaveAccess(binding_id, region, "21119987976", 1, self.snapshot, "pv", self.stale)

    async def save_progression(self, binding_id, *, refresh=False, auto_import=True, actor=None, region=None):
        self.progression_calls.append(auto_import)
        return {
            "bindingId": binding_id,
            "region": region,
            "profileId": "21119987976",
            "generation": 1,
            "snapshotVersion": 2,
            "proofVersion": "pv",
            "stale": False,
        }


def _group_event():
    event = _FakeEvent("查资料")
    event.get_group_id = lambda: "room-1"  # type: ignore[method-assign]
    event.is_private_chat = lambda: False  # type: ignore[method-assign]
    return event


@_run_async
async def test_group_profile_reads_snapshot_without_auto_import(monkeypatch, tmp_path):
    cloud = _GroupCloud()
    plugin = _cloud_plugin(monkeypatch, tmp_path, cloud)
    actor = owner_mod.actor_from_event(_group_event())
    assert actor is not None and actor.group
    event = _group_event()

    async def fake_rank_rows(_region, _script):
        return []

    plugin._character_rank_rows = fake_rank_rows  # type: ignore[method-assign]
    dataset = types.SimpleNamespace(characters={})
    binding = profile_mod.SaveBinding("tw", "21119987976", "intl", "")
    summary, access = await plugin._get_save_summary(
        event, actor, cloud, binding, dataset, "tw", "cn",
        cloud_binding_id=7, allow_group=True,
    )
    assert summary is not None and access.snapshot_version == 2
    assert cloud.progression_calls == [False]

    cloud.snapshot = 0
    with pytest.raises(cloud_mod.CloudError) as info:
        await plugin._get_save_summary(
            event, actor, cloud, binding, dataset, "tw", "cn",
            cloud_binding_id=7, allow_group=True,
        )
    assert info.value.code == "group_save_refresh_required"
    assert "群聊仅显示" in plugin._save_profile_error_text(info.value)


@_run_async
async def test_default_region_failure_is_negatively_cached(monkeypatch, tmp_path):
    calls = 0

    class _Cloud:
        async def get_preferences(self, *_args, **_kwargs):
            nonlocal calls
            calls += 1
            raise cloud_mod.CloudError("down", status=503, code="down")

    plugin = _cloud_plugin(monkeypatch, tmp_path, _Cloud())
    event = _FakeEvent("查歌")
    assert await plugin._resolve_user_default_region(event) == ""
    assert await plugin._resolve_user_default_region(event) == ""
    assert calls == 1


@_run_async
async def test_default_region_script_preference_survives_restart(monkeypatch, tmp_path):
    class _PrefCloud:
        def __init__(self, region: str = ""):
            self.region = region

        async def set_preferences(self, _platform, _sender, target, *, actor=None):
            self.region = target
            return target

        async def get_preferences(self, _platform, _sender, *, actor=None):
            return self.region

    cloud = _PrefCloud()
    plugin = _cloud_plugin(monkeypatch, tmp_path, cloud)
    event = _FakeEvent("默认区服 tw")
    replies = await _collect(plugin._handle_default_region(event, "tw", "", "tw"))
    assert replies and "默认区服设为" in replies[0][1]
    assert (tmp_path / "default_scripts.json").is_file()

    restarted = _cloud_plugin(monkeypatch, tmp_path, _PrefCloud("tw"))
    assert await restarted._resolve_effective_region(_FakeEvent("查歌"), "") == ("tw", "traditional")


def test_binding_slot_error_mentions_other_regions():
    error = plugin_main.BindingSlotError("jp", 2, 0, other_regions=("tw",))
    text = str(error)
    assert "jp 绑定" in text and "繁中服" in text


@_run_async
async def test_bare_unbind_with_single_cloud_binding_asks_for_confirmation(monkeypatch, tmp_path):
    class _Cloud:
        base = "https://cloud.invalid"

        def __init__(self):
            self.deleted: list[int] = []

        async def list_bindings_with_preferences(self, *_args, **_kwargs):
            return ([{"id": 5, "region": "tw", "profileId": "21119987976", "slotOrder": 1, "isPrimary": True}], "")

        async def delete_binding(self, binding_id, *, actor, region):
            self.deleted.append(binding_id)
            return {}

    cloud = _Cloud()
    plugin = _cloud_plugin(monkeypatch, tmp_path, cloud)
    replies = await _collect(plugin._handle_binding(_FakeEvent("解绑存档"), "tw", "", "unbind_save", ""))
    assert replies and "请选择要解绑的账号槽位" in replies[0][1]
    assert cloud.deleted == []


@_run_async
async def test_private_id_binding_does_not_call_create_binding_or_set_preferences(monkeypatch, tmp_path):
    class _Cloud:
        base = "https://cloud.invalid"

        def __init__(self):
            self.set_calls = 0
            self.create_calls = 0

        async def create_binding(self, *_args, **_kwargs):
            self.create_calls += 1
            return {}

        async def set_preferences(self, *_args, **_kwargs):
            self.set_calls += 1
            return "jp"

    cloud = _Cloud()
    plugin = _cloud_plugin(monkeypatch, tmp_path, cloud)
    replies = await _collect(plugin._handle_binding(_FakeEvent("绑定存档 123456"), "jp", "jp ", "bind_save", "123456"))
    assert replies and "MoeNotes 链接" in replies[0][1]
    assert cloud.create_calls == 0
    assert cloud.set_calls == 0


# -- help / deck UX ----------------------------------------------------------


@_run_async
async def test_admin_help_does_not_execute_and_unknown_topic_is_explained(monkeypatch, tmp_path):
    plugin = _cloud_plugin(monkeypatch, tmp_path, object())
    sync_calls = 0

    async def fake_sync(*_args, **_kwargs):
        nonlocal sync_calls
        sync_calls += 1
        return {}

    plugin.manager.check_and_sync_changes = fake_sync  # type: ignore[method-assign]
    replies = await _collect(plugin.on_bdon_message(_FakeEvent("同步数据 help")))
    assert replies and replies[0][0] == "plain" and "同步数据" in replies[0][1]
    assert sync_calls == 0

    replies = await _collect(plugin.on_bdon_message(_FakeEvent("帮助 不存在的指令")))
    assert replies and "没有找到指令" in replies[0][1]

    replies = await _collect(plugin.on_bdon_message(_FakeEvent("幫助 查歌")))
    assert replies and replies[0][0] == "plain" and "查歌" in replies[0][1]


def test_quick_help_usage_is_not_a_duplicate_example():
    for group in help_mod.help_groups("jp "):
        for item in group["items"]:
            assert item["usage"] != item["examples"][0]


@_run_async
async def test_deck_watcher_capacity_reports_manual_query(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _deck_plugin(monkeypatch, tmp_path, cloud)
    plugin._start_deck_watcher = lambda *args, **kwargs: False  # type: ignore[method-assign]
    reply, = await _collect(plugin.on_bdon_message(_FakeEvent("组卡 迷星叫")))
    assert reply[0] == "plain"
    assert "组卡结果" in reply[1] and "自动发送结果" not in reply[1]


def test_deck_text_includes_empty_reason():
    view = {
        "eventId": 4,
        "subject": "迷星叫 [expert]",
        "goalLabel": "活动 PT",
        "proven": False,
        "exitReason": "timeLimit",
        "emptyReason": "达到时间上限，未找到合法队伍",
        "teams": [],
    }
    text = deck_mod.format_deck_text(view)
    assert "没有找到合法队伍" in text and "原因：达到时间上限" in text


def test_profile_template_handles_many_bands_and_hsr_classes():
    from astrbot_plugin_bdon.bdon.render import build_environment
    from test_profile import _profile_context

    context = _profile_context()
    band_rows = context["band_rows"] * 10
    context["band_rows"] = band_rows
    context["bands"] = context["bands"] * 10
    env = build_environment(Path(__file__).resolve().parents[1] / "bdon" / "templates")
    html = env.get_template("profile.html").render(**context)
    assert "band-table many" in html and "rank-grid many" in html
    assert ".band-hsr small.hsr-silver" in html
    assert "激奏舞台" in html and "{{" not in html


def test_shipped_font_subset_covers_rendered_symbols():
    from fontTools.ttLib import TTFont

    root = Path(__file__).resolve().parents[1]
    raw = base64.b64decode((root / "res" / "noto-subset.b64.txt").read_text(encoding="ascii").strip())
    cmap = TTFont(io.BytesIO(raw)).getBestCmap()
    icons = {spec.icon for spec in commands.COMMAND_SPECS}
    required = set("★☆♪♫♬♯◆▣▤◉○◎●※≡⇄→←↑↓❖⚠✓•·…–—−×÷≤≥") | icons
    missing = sorted(ch for ch in required if ch.strip() and ord(ch) not in cmap)
    assert missing == []
