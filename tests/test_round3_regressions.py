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
        return base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )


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

    event = _FakeEvent("名片原图 u2 21119987976")
    replies = await _collect(
        plugin._handle_profile_card_raw(event, "tw", "", "21119987976", account_slot=2)
    )
    assert replies and "用法冲突" in replies[0][1]
    assert client.calls == []

    binding = types.SimpleNamespace(region="tw", profile_id="21119987976")

    async def resolve(*_args, **_kwargs):
        return binding, 11

    plugin._resolve_user_binding = resolve  # type: ignore[method-assign]
    event = _FakeEvent("名片原图 u2 2")
    replies = await _collect(
        plugin._handle_profile_card_raw(event, "tw", "", "2", account_slot=2)
    )
    assert replies and replies[0][0] == "image"
    assert client.calls == [("tw", "21119987976", 2)]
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


# -- player-perspective UX, privacy and rendering guards ----------------------


def test_profile_hide_id_also_masks_fallback_name(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {})
    plugin.manager = types.SimpleNamespace(
        asset_base="https://example.invalid", read_table=lambda *_: []
    )
    plugin._profile_bands = lambda *_: []
    plugin._profile_deck = lambda *_: None
    plugin._song_charts = lambda *_: []
    dataset = types.SimpleNamespace(cards=[], characters={}, events=[], bands={})
    cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")
    player = cloud_mod.parse_cloud_profile({}, "tw", "21119987976")
    assert player.name == "玩家 21119987976"
    bundle = plugin_main.ProfileBundle(player, 0, None, None, 10)
    context = plugin._profile_context(
        "tw", "cn", dataset, bundle, None, "", "",
        display_profile_id="*******7976",
    )
    assert context["player"].name == "玩家 *******7976"
    assert "21119987976" not in context["player"].name
    assert "21119987976" not in context["page_title"]
    assert "*******7976" in context["page_title"]


def test_group_binding_list_does_not_render_cached_save_versions(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False, "qq_official_buttons": False})
    plugin._binding_save_versions[7] = "快照 v9"

    class _Cloud:
        configured = True

        async def list_bindings_with_preferences(self, *_args, **_kwargs):
            return ([{
                "id": 7, "region": "tw", "profileId": "21119987976",
                "displayName": "Fixture", "slotOrder": 1, "isPrimary": True,
            }], "")

    plugin._get_cloud_client = lambda: _Cloud()  # type: ignore[method-assign]
    event = _FakeEvent("绑定列表", sender="123456")
    event.is_private_chat = lambda: False  # type: ignore[method-assign]
    event.get_group_id = lambda: "group-1"  # type: ignore[method-assign]
    event.unified_msg_origin = "qq:GroupMessage:group-1"
    results = asyncio.run(_collect(plugin._handle_list_bindings(event, "tw", "tw")))
    text = "\n".join(item[1] for item in results if isinstance(item, tuple) and len(item) > 1)
    assert "21119987976" in text
    assert "快照 v9" not in text and "刚刚同步" not in text


def test_direct_and_fallback_t2i_paths_escape_jinja_delimiters():
    received: list[str] = []

    class _Fallback:
        async def render(self, html, **kwargs):
            received.append(html)
            return "fallback-output"

    async def builtin(tmpl, data, **kwargs):
        received.append(tmpl)
        return "builtin-output"

    hostile = "<p>{{ x }} {% y %} {# z #} {{{7*7}}}</p>"
    direct = render_mod.AstrBotRenderService(builtin, fallback=_Fallback(), prefer_direct=True)
    assert asyncio.run(direct.render(hostile)) == "fallback-output"
    assert received and "{{" not in received[-1] and "{%" not in received[-1] and "{#" not in received[-1]
    assert "{7*7}" in received[-1]

    received.clear()
    fallback_only = render_mod.AstrBotRenderService(None, fallback=_Fallback())
    assert asyncio.run(fallback_only.render(hostile)) == "fallback-output"
    assert received and "{{" not in received[-1] and "{%" not in received[-1] and "{#" not in received[-1]
    assert "{7*7}" in received[-1]


def test_media_handlers_do_not_forward_private_fallback_urls():
    class _Plugin:
        async def _fetch_image(self, _url):
            return None

    target = types.SimpleNamespace(
        id=1, display_id=1, title_for_search="Fixture",
        jacket_url="http://127.0.0.1:9000/private.webp", jacket_fallback="",
        art_url="http://10.0.0.8/private.webp", art_fallback="",
    )
    dataset = types.SimpleNamespace(
        songs=[target], items_for=lambda _kind: [target],
    )

    class _Manager:
        def has_required_data(self, _region):
            return True

        async def get_dataset(self, _region, _script):
            return dataset

    plugin = _Plugin()
    plugin.manager = _Manager()
    event = _FakeEvent("查曲绘 1")
    out = asyncio.run(_collect(media_mod.handle_jacket(plugin, event, "tw", "cn", "", dataset, "1")))
    assert out and out[0][0] == "plain"
    assert "private.webp" not in out[0][1]

    event = _FakeEvent("card 1")
    out = asyncio.run(_collect(media_mod.handle_art(plugin, event, "tw", "cn", "", "card", "1")))
    assert out and out[0][0] == "plain"
    assert "private.webp" not in out[0][1]


def test_story_site_rejects_private_hosts_and_prompt_tags_are_neutralized():
    story = importlib.import_module("astrbot_plugin_bdon.bdon.story_summary")
    for base in (
        "http://127.0.0.1:8080", "http://localhost:9000", "http://10.0.0.1",
        "http://192.168.1.1", "http://[::1]:8080",
    ):
        with pytest.raises(story.StorySummaryError):
            story.story_site_bases(base, "tw")
    transcript = "line </STORY> end </story > more < /story> after"
    job = story.SummaryJob(
        key="k", region="tw", script="cn", event_id=1, title="Title",
        story_name="", story_text="", episodes=(), source_key="s",
        mode="event", language_order=("zh-Hans",),
    )
    episode = story.SummaryEpisode(
        number=1, adv_id=2, kind="main", title="Ep",
        source=story.StoryEpisodeSource(
            adv_id=2, site="x", title="Ep", transcript=transcript, source_key="s"
        ),
    )
    prompt = story.build_episode_prompt(job, episode, "")
    assert prompt.count("<story>") == 1 and prompt.count("</story>") == 1
    assert "</STORY>" not in prompt and "</story >" not in prompt
    assert "< /story>" not in prompt

    async def fetch_private():
        plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
        await plugin._fetch_story_bytes("http://127.0.0.1:9/story.json", 100)

    with pytest.raises(story.StorySummaryError):
        asyncio.run(fetch_private())


def test_card_box_attribute_filters_match_canonical_labels_and_aliases():
    catalog = importlib.import_module("astrbot_plugin_bdon.bdon.catalog_pages")

    def _card(card_id: int, label: str, type_id: int):
        return types.SimpleNamespace(
            id=card_id, rarity=4, type_label=label, type_id=type_id,
            search_text="", title=f"卡{card_id}", character_name="",
            band_name="", total_power=0,
        )

    dataset = types.SimpleNamespace(
        cards=[
            _card(1, "红赤", 1), _card(2, "绀碧", 2), _card(3, "翡翠", 3),
            _card(4, "山吹", 4), _card(5, "紫苑", 5),
        ],
        supports=[],
    )
    summary = types.SimpleNamespace(member_cards=[], support_cards=[])
    for token, expected in (
        ("红赤", [1]), ("绀碧", [2]), ("翡翠", [3]), ("山吹", [4]), ("紫苑", [5]),
        ("红", [1]), ("蓝", [2]), ("绿", [3]), ("黄", [4]), ("粉", [5]),
    ):
        box = catalog.build_card_box_context(dataset, summary, f"全部 {token}")
        assert [item["card"].id for item in box["items"]] == expected, token


def test_song_progress_template_uses_short_difficulty_labels():
    from astrbot_plugin_bdon.bdon.render import build_environment

    env = build_environment(ROOT / "bdon" / "templates")
    summary = {
        "by_difficulty": {
            key: {"total": 1, "cleared": 1, "full_combo": 0, "all_perfect": 0}
            for key in ("easy", "normal", "hard", "expert")
        },
        "levels": [],
        "total": 4,
        "cleared": 4,
        "full_combo": 0,
        "all_perfect": 0,
    }
    html = env.get_template("song_progress.html").render(
        region=types.SimpleNamespace(label="繁中服"),
        player_name="玩家",
        profile_id="21119987976",
        summary=summary,
        dt="2026-12-19 02:00",
        difficulty_short={"easy": "EZ", "normal": "NM", "hard": "HD", "expert": "EX"},
    )
    for label in ("<b>EZ</b>", "<b>NM</b>", "<b>HD</b>", "<b>EX</b>"):
        assert label in html
    for label in ("<b>EASY</b>", "<b>NORMAL</b>", "<b>HARD</b>", "<b>EXPERT</b>"):
        assert label not in html


def test_arena_templates_render_ended_without_distance_prefix():
    from astrbot_plugin_bdon.bdon.render import build_environment

    env = build_environment(ROOT / "bdon" / "templates")
    base = {
        "page_title": "激奏舞台",
        "page_width": 1080,
        "accent": "#3388BB",
        "region": types.SimpleNamespace(label="繁中服"),
    }
    ranking = env.get_template("arena_ranking.html").render(
        **base,
        band_color="#3388BB",
        band_label="全部乐队",
        band_name="",
        remaining_label="已结束",
        season_id=2,
        ranking_start=1,
        ranking_end=10,
        band_id=None,
        window_label="",
        top_point_label="1,000",
        total=0,
        region_prefix="",
        max_rank=None,
        auto_band_note="",
        rows=[],
        overflow=False,
    )
    assert "已结束" in ranking and "距结束" not in ranking
    future_ranking = env.get_template("arena_ranking.html").render(
        **base,
        band_color="#3388BB",
        band_label="全部乐队",
        band_name="",
        remaining_label="2 天 1 小时",
        season_id=2,
        ranking_start=1,
        ranking_end=10,
        band_id=None,
        window_label="",
        top_point_label="1,000",
        total=0,
        region_prefix="",
        max_rank=None,
        auto_band_note="",
        rows=[],
        overflow=False,
    )
    assert "距结束 2 天 1 小时" in future_ranking
    player = env.get_template("arena_player.html").render(
        **base,
        band_color="#3388BB",
        band_name="MyGO!!!!!",
        season_id=2,
        remaining_label="已结束",
        rank_label="10",
        point_label="500",
        window_start=5,
        window_end=15,
        max_rank_label="20",
        observed_at_label="2026-12-19 02:00",
        rows=[],
    )
    assert "已结束" in player and "距结束" not in player


def test_catalog_templates_distinguish_query_miss_from_no_data():
    from astrbot_plugin_bdon.bdon.render import build_environment

    env = build_environment(ROOT / "bdon" / "templates")
    base = {"page_title": "图鉴", "page_width": 1080, "accent": "#0072C2"}
    cases = [
        ("degree_list.html", "deg", {"query": "不存在", "total": 0, "degrees": []}),
        ("band_items.html", "bi", {"query": "不存在", "total": 0, "items": []}),
        ("exchange_list.html", "ex", {"query": "不存在", "shops": [], "items": []}),
    ]
    for template, variable, data in cases:
        miss = env.get_template(template).render(**base, **{variable: data})
        assert "没有找到匹配" in miss, template
        assert "暂无" not in miss, template
        empty = env.get_template(template).render(
            **base, **{variable: {**data, "query": ""}}
        )
        assert "暂无" in empty, template
        assert "没有找到匹配" not in empty, template


def test_card_detail_uses_correct_gekisou_wording():
    text = (ROOT / "bdon" / "templates" / "card_detail.html").read_text(encoding="utf-8")
    assert "激奏" in text and "击奏" not in text


def test_first_time_art_sends_progress_and_still_returns_image():
    class _Event:
        def __init__(self):
            self.sent = []

        async def send(self, message):
            self.sent.append(message)

        def plain_result(self, text):
            return ("plain", text)

        def image_result(self, path):
            return ("image", path)

    target = types.SimpleNamespace(
        id=1, display_id=1, title_for_search="Fixture", art_url="https://assets.invalid/card.webp",
        art_fallback="",
    )
    dataset = types.SimpleNamespace(items_for=lambda _kind: [target])

    class _Manager:
        def has_required_data(self, _region):
            return False

        async def get_dataset(self, _region, _script):
            return dataset

    class _Plugin:
        manager = _Manager()

        async def _fetch_image(self, _url):
            return "out/card.webp"

    event = _Event()
    results = asyncio.run(
        _collect(media_mod.handle_art(_Plugin(), event, "tw", "simplified", "", "card", "1"))
    )
    assert event.sent and event.sent[0][0] == "plain"
    assert "正在同步 MasterData" in event.sent[0][1]
    assert results == [("image", "out/card.webp")]


def test_reward_mining_counts_star_diamond_rewards():
    from astrbot_plugin_bdon.bdon import catalog_pages

    assert catalog_pages._extract_reward_amount("星钻 ×30") == (30, 0)
    assert catalog_pages._extract_reward_amount("星鑽 ×25") == (25, 0)
    assert catalog_pages._extract_reward_amount("星石 ×50") == (50, 0)
    assert catalog_pages._extract_reward_amount("LIVE BOOST ×1") == (0, 1)

    diff = types.SimpleNamespace(key="expert", label="EX")
    tier = types.SimpleNamespace(label="全连", reward="星鑽 ×25")
    song = types.SimpleNamespace(
        id=1, display_id=1, title="Fixture", band_name="",
        difficulties=[diff],
        combo_tiers_by_diff={"expert": [tier]},
        score_ranks=[types.SimpleNamespace(label="S", required=500000, reward="星钻 ×30")],
    )
    context = catalog_pages.build_reward_mining_context(
        types.SimpleNamespace(songs=[song]),
        types.SimpleNamespace(song_progress={}, high_scores={1: 0}),
    )
    assert context["remaining_stars"] == 55
    assert context["songs"][0]["stars"] == 55


def test_prepare_deck_reply_compares_cached_bundle_deck():
    profile_mod = importlib.import_module("astrbot_plugin_bdon.bdon.profile")

    access = types.SimpleNamespace(binding_id=7, region="tw", profile_id="21119987976")
    captured = {}

    class _Plugin(plugin_main.BdonPlugin):
        async def _deck_reply(self, _data, *, script="simplified", current_deck=None):
            captured["current_deck"] = current_deck
            return "text", "ok"

    plugin = _Plugin(None, {"auto_sync": False})

    async def fake_deck_access(*_args, **_kwargs):
        return access

    async def fake_private_access(*_args, **_kwargs):
        return access

    plugin._deck_access = fake_deck_access
    plugin._private_access = fake_private_access
    deck = types.SimpleNamespace(slots=[], total_power=12345)
    plugin._profile_bundles[("tw", "21119987976", 4)] = profile_mod.ProfileBundle(
        profile=None, favorites=None, level=None, deck=deck, fetched_at=0.0
    )

    cloud = types.SimpleNamespace()

    async def profile(*_args, **_kwargs):
        raise AssertionError("cached bundle deck should be used without cloud.profile")

    cloud.profile = profile
    reply = asyncio.run(
        plugin._prepare_deck_reply(types.SimpleNamespace(), cloud, types.SimpleNamespace(), {"region": "tw"}, "tw", "simplified")
    )
    assert reply == ("text", "ok")
    assert captured["current_deck"] is deck


def test_cleanup_profile_cards_includes_raw_jpeg(tmp_path):
    import os
    import time

    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.profile_card_dir = tmp_path
    now = time.time()
    for index in range(85):
        name = f"raw-{index}.jpg" if index % 2 == 0 else f"normal-{index}.png"
        path = tmp_path / name
        path.write_bytes(b"x")
        stamp = now - index
        os.utime(path, (stamp, stamp))
    old_jpg = tmp_path / "raw-old.jpg"
    old_jpg.write_bytes(b"x")
    old_stamp = now - 25 * 3600
    os.utime(old_jpg, (old_stamp, old_stamp))

    plugin._cleanup_profile_cards()
    remaining = list(tmp_path.iterdir())
    assert not old_jpg.exists()
    assert len(remaining) == 80
    assert any(path.suffix == ".jpg" for path in remaining)


def test_legacy_migration_notice_masks_ids_in_group(tmp_path):
    owner_mod = importlib.import_module("astrbot_plugin_bdon.bdon.owner")
    profile_mod = importlib.import_module("astrbot_plugin_bdon.bdon.profile")

    class _Store:
        def __init__(self, path):
            self.path = path

        async def peek_actor_bookmarks(self, _actor):
            return [profile_mod.SaveBinding("tw", "21119987976", "intl", "")]

    async def scenario():
        plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
        plugin._get_cloud_client = lambda: object()
        legacy = tmp_path / "profile_bindings_v2.json"
        legacy.write_text("{}", encoding="utf-8")
        plugin.binding_store = _Store(legacy)
        group_actor = owner_mod.Actor(platform="qq", sender="123", private=False, group=True)
        group_notice = await plugin._legacy_migration_notice(group_actor)
        assert "21119987976" not in group_notice
        assert "1 条" in group_notice

        private_plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
        private_plugin._get_cloud_client = lambda: object()
        private_plugin.binding_store = _Store(legacy)
        private_actor = owner_mod.Actor(platform="qq", sender="456", private=True)
        private_notice = await private_plugin._legacy_migration_notice(private_actor)
        assert "21119987976" in private_notice

    asyncio.run(scenario())


def test_media_fuzzy_multi_match_sends_notice_and_still_yields_image():
    items = [
        types.SimpleNamespace(
            id=1, display_id=1, title_for_search="星一",
            art_url="https://assets.invalid/1.webp", art_fallback="",
        ),
        types.SimpleNamespace(
            id=2, display_id=2, title_for_search="星二",
            art_url="https://assets.invalid/2.webp", art_fallback="",
        ),
    ]
    dataset = types.SimpleNamespace(items_for=lambda _kind: items)

    class _Manager:
        def has_required_data(self, _region):
            return True

        async def get_dataset(self, _region, _script):
            return dataset

    class _Plugin:
        manager = _Manager()

        async def _fetch_image(self, _url):
            return "out/card.webp"

    event = _FakeEvent("card 星")
    event.stopped = True

    async def consume():
        results = []
        gen = media_mod.handle_art(
            _Plugin(), event, "tw", "simplified", "", "card", "星"
        )
        try:
            async for item in gen:
                results.append(item)
                if event.stopped:
                    break
        finally:
            await gen.aclose()
        return results

    results = asyncio.run(consume())
    assert event.sent and event.sent[0][0] == "plain"
    assert "匹配到 2 个" in event.sent[0][1]
    assert results == [("image", "out/card.webp")]


def test_reward_mining_skips_unreleased_future_songs():
    from datetime import datetime, timedelta, timezone
    from astrbot_plugin_bdon.bdon import catalog_pages

    now = datetime.now(timezone.utc)
    diff = types.SimpleNamespace(key="expert", label="EX")
    tier = types.SimpleNamespace(label="全连", reward="星石 ×50")

    def make_song(song_id, start):
        return types.SimpleNamespace(
            id=song_id,
            display_id=song_id,
            title=f"Song {song_id}",
            band_name="",
            difficulties=[diff],
            combo_tiers_by_diff={"expert": [tier]},
            score_ranks=[
                types.SimpleNamespace(label="S", required=100, reward="星石 ×30")
            ],
            start_dt=start,
            timezone="UTC",
        )

    released = make_song(1, now - timedelta(days=1))
    future = make_song(2, now + timedelta(days=30))
    context = catalog_pages.build_reward_mining_context(
        types.SimpleNamespace(songs=[released, future]),
        types.SimpleNamespace(song_progress={}, high_scores={}),
    )
    assert context["total_charts"] == 1
    assert context["songs_total"] == 1
    assert context["remaining_stars"] == 80
    assert [row["id"] for row in context["songs"]] == [1]


def test_user_facing_text_has_no_internal_rollout_reference():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "PR #7" not in source
    assert "1.0.3 协议" not in source
