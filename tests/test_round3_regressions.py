"""Regression tests for the third audit round (plugin)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib
import io
import json
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from test_binding_links import _Cloud, _Event, _link
from test_cloud_and_deck import _FakeEvent, plugin_main
from test_owner import _run_async

deck_mod = importlib.import_module("astrbot_plugin_bdon.bdon.deck")
masterdata_mod = importlib.import_module("astrbot_plugin_bdon.bdon.masterdata")
gacha_mod = importlib.import_module("astrbot_plugin_bdon.bdon.gacha")
render_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")
media_mod = importlib.import_module("astrbot_plugin_bdon.bdon.handlers.media")
chart_mod = importlib.import_module("astrbot_plugin_bdon.bdon.chart")
ROOT = Path(__file__).resolve().parents[1]


async def _collect(gen):
    return [item async for item in gen]


# -- binding link prompt reuse race ------------------------------------------


@_run_async
async def test_binding_link_cached_prompt_rechecks_identity_after_lock_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(types.SimpleNamespace(), {"qq_official_buttons": False})
    cloud = _Cloud()
    plugin._cloud_client = cloud
    monkeypatch.setattr(plugin, "_get_cloud_client", lambda: plugin._cloud_client)
    event = _Event("绑定")
    actor = plugin_main.actor_from_event(event)
    key = actor.storage_key
    lock = asyncio.Lock()
    plugin._binding_link_locks[key] = lock
    await lock.acquire()
    link = _link()
    dummy = asyncio.create_task(asyncio.sleep(30))
    plugin._binding_link_tasks[key] = dummy
    plugin._binding_link_prompts[key] = (
        link["invite"], link["code"], time.monotonic() + 300,
        event.unified_msg_origin, cloud,
    )
    task = asyncio.create_task(plugin._begin_binding_link(event, actor, cloud))
    await asyncio.sleep(0)
    event.unified_msg_origin = "fixture-adapter:FriendMessage:someone-else"
    lock.release()
    assert await asyncio.wait_for(task, timeout=1) is None
    assert cloud.link_count == 0
    dummy.cancel()
    await asyncio.gather(dummy, return_exceptions=True)
    await plugin.terminate()


# -- deck asset URL shape ----------------------------------------------------


def test_deck_asset_urls_include_region_and_language_segments():
    base = "https://assets.bdon.moe"
    assert deck_mod._asset_url(base, "jp", "member", 7, "simplified") == (
        f"{base}/jp/ja/MemberCard/7/member_thumbnail/member_thumbnail.webp"
    )
    assert deck_mod._asset_url(base, "en", "member", 7, "simplified") == (
        f"{base}/en/en/MemberCard/7/member_thumbnail/member_thumbnail.webp"
    )
    assert deck_mod._asset_url(base, "kr", "support", 8, "simplified") == (
        f"{base}/kr/ko/SupportCard/8/snap_thumbnail/snap_thumbnail.webp"
    )
    assert deck_mod._asset_url(base, "tw", "member", 7, "simplified") == (
        f"{base}/zh-Hans/MemberCard/7/member_thumbnail/member_thumbnail.webp"
    )
    assert deck_mod._asset_alternate(base, "tw", "member", 7, "simplified") == (
        f"{base}/zh-Hant/MemberCard/7/member_thumbnail/member_thumbnail.webp"
    )
    assert deck_mod._asset_alternate(base, "en", "member", 7, "simplified") is None
    jacket, fallback = deck_mod._jacket_url(base, "en", "jacket_1", "simplified")
    assert jacket == f"{base}/en/en/Image/Jacket/jacket_1/jacket_1.webp"
    assert fallback is None
    jacket, fallback = deck_mod._jacket_url(base, "tw", "jacket_1", "simplified")
    assert jacket == f"{base}/zh-Hans/Image/Jacket/jacket_1/jacket_1.webp"
    assert fallback == f"{base}/zh-Hant/Image/Jacket/jacket_1/jacket_1.webp"


# -- MasterData filesystem races ---------------------------------------------


def test_masterdata_atomic_write_is_safe_under_concurrency(tmp_path):
    target = tmp_path / "meta.json"

    def write(index: int) -> None:
        masterdata_mod._write_json_atomic(target, {"index": index})

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(40)))
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert isinstance(payload, dict) and "index" in payload
    assert not list(tmp_path.glob("*.part"))


@_run_async
async def test_check_and_sync_does_not_cleanup_staging_outside_lock(tmp_path):
    manager = masterdata_mod.MasterDataManager(
        tmp_path, "https://assets.bdon.moe", sources=["https://example.com"]
    )

    async def forbidden_cleanup(*_args, **_kwargs):
        raise AssertionError("staging cleanup ran outside the region lock")

    async def fake_sync(region, force, **_kwargs):
        assert manager._sync_locks[region].locked()
        return False, []

    manager.cleanup_staging = forbidden_cleanup  # type: ignore[method-assign]
    manager._has_active_github_api = lambda: False  # type: ignore[method-assign]
    manager._sync_region_locked_detail = fake_sync  # type: ignore[method-assign]
    result = await manager.check_and_sync_changes(["tw"])
    assert result["results"]["tw"] == (True, "已是最新")


# -- font subset coverage ----------------------------------------------------


def test_font_subset_covers_template_and_handler_glyphs():
    from fontTools.ttLib import TTFont

    raw = base64.b64decode((ROOT / "res" / "noto-subset.b64.txt").read_text(encoding="ascii").strip())
    cmap = TTFont(io.BytesIO(raw)).getBestCmap()
    for glyph in "碑梯→":
        assert ord(glyph) in cmap, glyph
    assert "↳" not in (ROOT / "bdon" / "chartsheet.py").read_text(encoding="utf-8")


# -- safe user-facing errors -------------------------------------------------


@_run_async
async def test_render_service_error_does_not_echo_response_body_or_endpoint(tmp_path):
    class _Content:
        def __init__(self, body: bytes):
            self._body = body

        async def read(self, _size: int) -> bytes:
            body, self._body = self._body, b""
            return body

    class _Response:
        status = 500
        headers = {}

        def __init__(self):
            self.content = _Content(b"PRIVATE_RENDER_BODY")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class _Session:
        closed = False

        def post(self, *_args, **_kwargs):
            return _Response()

    service = render_mod.RenderService("http://render.invalid", tmp_path)
    service._get_session = lambda: _Session()  # type: ignore[method-assign]
    with pytest.raises(render_mod.RenderError) as caught:
        await service._post({"html": "x"})
    message = str(caught.value)
    assert "PRIVATE_RENDER_BODY" not in message
    assert "render.invalid" not in message


@_run_async
async def test_media_handler_masterdata_error_is_safe():
    class _Manager:
        def has_required_data(self, _region):
            return True

        async def get_dataset(self, *_args, **_kwargs):
            raise RuntimeError("PRIVATE_SOURCE_URL")

    plugin = types.SimpleNamespace(manager=_Manager())
    event = _FakeEvent("查卡 1")
    replies = await _collect(
        media_mod.handle_art(plugin, event, "tw", "simplified", "", "card", "1")
    )
    assert replies and "数据暂不可用" in replies[0][1]
    assert "PRIVATE_SOURCE_URL" not in replies[0][1]


# -- profile handler cleanup -------------------------------------------------


@_run_async
async def test_profile_context_failure_replies_safely_and_awaits_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cancelled = asyncio.Event()

    async def background(*_args, **_kwargs):
        return "bg"

    async def extra_cards(*_args, **_kwargs):
        try:
            await asyncio.sleep(30)
        finally:
            cancelled.set()

    async def fetch_bundle(*_args, **_kwargs):
        return types.SimpleNamespace(profile=types.SimpleNamespace(profile_card_pages=2))

    def broken_context(*_args, **_kwargs):
        raise RuntimeError("PRIVATE_CONTEXT_FAILURE")

    plugin._profile_background = background  # type: ignore[method-assign]
    plugin._profile_extra_cards = extra_cards  # type: ignore[method-assign]
    plugin._fetch_profile_bundle = fetch_bundle  # type: ignore[method-assign]
    plugin._profile_context = broken_context  # type: ignore[method-assign]
    event = _FakeEvent("查资料 21111111111")
    replies = await _collect(
        plugin._handle_profile(
            event, object(), "user-key", None, None,
            "tw", "simplified", "", types.SimpleNamespace(), "21111111111",
            cooldown_checked=True,
        )
    )
    assert replies and "读取玩家资料失败" in replies[0][1]
    assert "PRIVATE_CONTEXT_FAILURE" not in replies[0][1]
    assert cancelled.is_set(), "background task was not cancelled and awaited"
    await plugin.terminate()


# -- raw profile card routing ------------------------------------------------


class _CardClient:
    def __init__(self):
        self.calls = []

    async def card(self, region: str, profile_id: str, page: int = 1) -> bytes:
        self.calls.append((region, profile_id, page))
        return b"\x89PNG\r\n\x1a\n"


@_run_async
async def test_card_raw_with_region_prefix_treats_number_as_profile_id(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    client = _CardClient()
    plugin._get_online_client = lambda: client  # type: ignore[method-assign]

    async def unexpected_binding(*_args, **_kwargs):
        raise AssertionError("explicit region-prefixed profile id must not resolve a binding")

    plugin._resolve_user_binding = unexpected_binding  # type: ignore[method-assign]
    event = _FakeEvent("jp 名片原图 42")
    replies = await _collect(
        plugin._handle_profile_card_raw(event, "jp", "jp", "42")
    )
    assert replies and replies[0][0] == "image"
    assert client.calls == [("jp", "42", 1)]
    await plugin.terminate()


@_run_async
async def test_card_raw_slot_conflict_and_slot_page(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    client = _CardClient()
    plugin._get_online_client = lambda: client  # type: ignore[method-assign]

    event = _FakeEvent("名片原图 u2 21111111111")
    replies = await _collect(
        plugin._handle_profile_card_raw(event, "tw", "", "21111111111", account_slot=2)
    )
    assert replies and "用法冲突" in replies[0][1]
    assert client.calls == []

    binding = types.SimpleNamespace(region="tw", profile_id="21111111111")

    async def resolve(*_args, **_kwargs):
        return binding, 11

    plugin._resolve_user_binding = resolve  # type: ignore[method-assign]
    event = _FakeEvent("名片原图 u2 2")
    replies = await _collect(
        plugin._handle_profile_card_raw(event, "tw", "", "2", account_slot=2)
    )
    assert replies and replies[0][0] == "image"
    assert client.calls == [("tw", "21111111111", 2)]
    await plugin.terminate()


# -- chart JSON accept/cache -------------------------------------------------


@_run_async
async def test_chart_json_uses_json_accept_and_discards_invalid_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.chart_dir = tmp_path / "charts"
    plugin.chart_dir.mkdir(exist_ok=True)
    valid = (ROOT / "tests" / ".data" / "charts" / "chart_0001_0001_03.json").read_bytes()
    calls = []

    async def fake_download(url, timeout=None, *, accept=None):
        calls.append((url, accept))
        return valid

    plugin._download_image = fake_download  # type: ignore[method-assign]
    score = await plugin._load_chart_score("tw", "simplified", "0001/0001/03")
    assert score.notes
    assert calls and calls[0][1] == "application/json,*/*"

    # A malformed cached payload is removed instead of poisoning every request.
    plugin2 = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin2.chart_dir = tmp_path / "charts2"
    plugin2.chart_dir.mkdir(exist_ok=True)
    builder = plugin2.manager and importlib.import_module("astrbot_plugin_bdon.bdon.assets").AssetBuilder(
        plugin2.manager.asset_base, plugin_main.REGIONS["tw"], "simplified"
    )
    url = builder.url("Live/MusicScore/0001/0001/03", "03.json")
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
    cached = plugin2.chart_dir / f"{digest}.json"
    cached.write_text("{not-json", encoding="utf-8")

    async def bad_download(url, timeout=None, *, accept=None):
        return b"{not-json"

    plugin2._download_image = bad_download  # type: ignore[method-assign]
    with pytest.raises(chart_mod.ChartError):
        await plugin2._load_chart_score("tw", "simplified", "0001/0001/03")
    assert not cached.exists()
    await plugin.terminate()
    await plugin2.terminate()


# -- gacha state validation --------------------------------------------------


@_run_async
async def test_gacha_state_ignores_malformed_buckets_when_pruning(tmp_path):
    path = tmp_path / "gacha_state.json"
    users = {f"user-{i}": {"1": "not-a-dict"} for i in range(60)}
    path.write_text(json.dumps({"version": 1, "users": users}), encoding="utf-8")
    store = gacha_mod.GachaStateStore(path, keep_users=50)
    stats = await store.record("new-user", 1, [])
    assert stats.pulls == 0
    assert store._users is not None and len(store._users) <= 50
