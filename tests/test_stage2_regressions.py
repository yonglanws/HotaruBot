"""Regression tests for Stage 2 structural optimizations in astrbot_plugin_bdon."""

from __future__ import annotations

import asyncio
import importlib

from test_binding_flow_and_buttons import _FakeQQEvent, _collect, plugin_main
from test_owner import _run_async

bounded_mod = importlib.import_module("astrbot_plugin_bdon.bdon.bounded")


def test_bounded_collections_evict_lru_and_expire_ttl():
    clock = [10.0]
    cache = bounded_mod.BoundedTTLDict(maxsize=2, ttl=5.0, clock=lambda: clock[0])
    cache["a"] = 1
    cache["b"] = 2
    assert cache["a"] == 1  # refreshes "a", so "b" is LRU
    cache["c"] = 3
    assert "b" not in cache and cache.get("a") == 1 and cache.get("c") == 3

    clock[0] = 16.0
    assert cache.get("a") is None and cache.get("c") is None

    seen = bounded_mod.BoundedSet(maxsize=2)
    seen.add("x")
    seen.add("y")
    seen.add("z")
    assert list(seen) == ["y", "z"]


@_run_async
async def test_chart_jacket_and_art_reject_missing_hash_id_without_fuzzy_fallback():
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})

    class _Song:
        id = 101
        display_id = 101
        title = "999998 Song"
        title_for_search = "999998 Song"
        band_name = "MyGO!!!!!"
        jacket_url = ""
        jacket_fallback = ""
        search_text = "999998 song"
        difficulties = []

    class _Card:
        id = 201
        display_id = 201
        title_for_search = "999998 Card"
        search_text = "999998 card"
        art_url = ""
        art_fallback = ""

    class _Dataset:
        songs = [_Song()]

        def items_for(self, kind: str):
            if kind == "song":
                return self.songs
            if kind == "card":
                return [_Card()]
            return []

    async def _fake_dataset(*_args, **_kwargs):
        return _Dataset()

    plugin.manager.has_required_data = lambda _region: True  # type: ignore[method-assign]
    plugin.manager.get_dataset = _fake_dataset  # type: ignore[method-assign]

    ev = _FakeQQEvent("查谱面 #999999 ex")
    chart_res = await _collect(plugin._handle_chart(ev, "tw", "simplified", "", _Dataset(), "#999999 ex"))
    assert chart_res and "没有找到" in chart_res[0][1]

    jacket_res = await _collect(plugin._handle_jacket(ev, "tw", "simplified", "", _Dataset(), "#999999"))
    assert jacket_res and "没有找到" in jacket_res[0][1]

    art_res = await _collect(plugin._handle_art(ev, "tw", "simplified", "", "card", "#999999"))
    assert art_res and "没有找到" in art_res[0][1]


@_run_async
async def test_profile_rejects_conflicting_slot_and_explicit_id():
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin._get_online_client = lambda: object()  # type: ignore[method-assign]
    ev = _FakeQQEvent("查资料 u2 20000000001")
    res = await _collect(
        plugin._handle_profile_command(ev, "tw", "simplified", "", object(), "profile", "20000000001", account_slot=2)
    )
    assert res and "用法冲突" in res[0][1]


@_run_async
async def test_default_region_tw_preserves_traditional_script():
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    stored_region = ""

    class _PrefCloud:
        async def set_preferences(self, _platform, _sender, target, *, actor=None):
            nonlocal stored_region
            stored_region = target
            return target

        async def get_preferences(self, _platform, _sender, *, actor=None):
            return stored_region

    plugin._get_cloud_client = lambda: _PrefCloud()  # type: ignore[method-assign]
    ev_tw = _FakeQQEvent("默认区服 tw")
    await _collect(plugin._handle_default_region(ev_tw, "tw", "", "tw"))
    assert await plugin._resolve_effective_region(_FakeQQEvent("查歌"), "") == ("tw", "traditional")

    ev_cn = _FakeQQEvent("默认区服 cn")
    await _collect(plugin._handle_default_region(ev_cn, "tw", "", "cn"))
    assert await plugin._resolve_effective_region(_FakeQQEvent("查歌"), "") == ("tw", "simplified")


@_run_async
async def test_ranking_defaults_to_current_event_when_first_arg_is_rank_spec():
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    seen: list[tuple[str, int, str]] = []

    class _Cloud:
        async def ranking_line(self, region: str, event_id: int, ranks: str):
            seen.append((region, event_id, ranks))
            return {"region": region, "eventId": event_id, "tiers": [], "sampledAt": 0}

    class _FailRenderer:
        async def render(self, *args, **kwargs):
            raise RuntimeError("fallback text")

    plugin._get_cloud_client = lambda: _Cloud()  # type: ignore[method-assign]
    plugin.renderer = _FailRenderer()  # type: ignore[assignment]

    async def fake_resolve(_region, _script, selector, _prefix):
        assert selector == "当期"
        return "42", ""

    plugin._resolve_event_arg = fake_resolve  # type: ignore[method-assign]
    res = await _collect(plugin._handle_cloud_query(_FakeQQEvent("查榜 1-3,1k"), "tw", "", "ranking", "1-3,1k", script="simplified"))
    assert seen == [("tw", 42, "1,2,3,1000")]
    assert res and "活动 42" in res[0][1]
