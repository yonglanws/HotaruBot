"""Round 11 plugin fixes: loop offload, bounded parsing, cloud identity and stores."""

from __future__ import annotations

import asyncio
import base64
import importlib
import os
import threading
import time
import types
from pathlib import Path

import pytest

from test_cloud_and_deck import _FakeEvent, plugin_main
from test_ranking_history import _collect
from test_round10_plugin import TINY_PNG, _plugin

chart_stats = importlib.import_module("astrbot_plugin_bdon.bdon.chart_stats")
catalog_pages = importlib.import_module("astrbot_plugin_bdon.bdon.catalog_pages")
cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")
profile_mod = importlib.import_module("astrbot_plugin_bdon.bdon.profile")
prefs_mod = importlib.import_module("astrbot_plugin_bdon.bdon.preferences")
aliases_mod = importlib.import_module("astrbot_plugin_bdon.bdon.aliases")
gacha_mod = importlib.import_module("astrbot_plugin_bdon.bdon.gacha")
render_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")
numeric = importlib.import_module("astrbot_plugin_bdon.bdon.numeric")
search_mod = importlib.import_module("astrbot_plugin_bdon.bdon.search")


def test_numeric_helpers_reject_huge_and_non_finite() -> None:
    assert numeric.parse_digits("123") == 123
    assert numeric.parse_digits("9" * 5000) is None
    assert numeric.parse_digits("-12", signed=True) == -12
    assert numeric.coerce_int(float("nan"), 7) == 7
    assert numeric.coerce_int(float("inf"), 7) == 7
    assert numeric.coerce_int("9" * 5000, 7) == 7
    assert numeric.coerce_int(2**70, 7) == 7
    assert numeric.coerce_float("nan", 1.0) == 1.0
    assert numeric.coerce_float("1e500", 1.0) == 1.0
    assert numeric.coerce_float("2.5", 0.0) == 2.5
    assert numeric.bounded_text("  abcd  ", 3) == "abc"
    with pytest.raises(ValueError):
        numeric.strict_json_loads('{"x": NaN}')


def test_huge_user_digits_do_not_crash_parsers(monkeypatch, tmp_path: Path) -> None:
    huge = "9" * 5000
    assert search_mod.parse_page(f"x -p{huge}") == ("x", 1)
    with pytest.raises(ValueError):
        plugin_main._parse_arena_ranking_args([huge])
    assert plugin_main._parse_arena_ranking_args([f"S{huge}"]).band_query
    with pytest.raises(ValueError):
        plugin_main._resolve_arena_band_id(huge, None)
    with pytest.raises(ValueError):
        plugin_main._parse_personal_ranking_args([f"S{huge}"], "tw")
    with pytest.raises(ValueError):
        plugin_main._parse_personal_ranking_args([f"season={huge}"], "tw")
    with pytest.raises(ValueError):
        plugin_main._parse_personal_ranking_args([huge], "tw")
    plugin = _plugin(monkeypatch, tmp_path)
    plain = asyncio.run(
        _collect(plugin._handle_song_ranking(_FakeEvent("查排位 " + huge), "tw", "simplified", "", huge, None))
    )
    assert plain and "musicID" in plain[0][1]
    dataset = types.SimpleNamespace(characters={})
    assert catalog_pages.resolve_character(dataset, huge) == (None, [])
    calendar = importlib.import_module("astrbot_plugin_bdon.bdon.calendar")
    assert calendar.parse_event_selector("+" + huge) == 100
    assert calendar.parse_event_id(huge) is None
    plugin._get_cloud_client = lambda: object()  # type: ignore[method-assign]
    season_reply = asyncio.run(
        _collect(
            plugin._handle_extended_cloud_feature(
                _FakeEvent("激奏配队 x S" + huge), "tw", "simplified", "", "arena_deck_trend",
                "迷星叫 S" + huge,
            )
        )
    )
    assert season_reply and "赛季" in season_reply[0][1]


def test_chart_parsing_and_metrics_run_off_event_loop(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path)
    main_tid = threading.get_ident()
    seen: list[int] = []

    def fake_load_score(data):
        seen.append(threading.get_ident())
        return types.SimpleNamespace(notes=[])

    async def fake_fetch(url, timeout=None):
        return b"{}"

    monkeypatch.setattr(plugin_main, "load_score", fake_load_score)
    plugin._fetch_chart_json = fake_fetch  # type: ignore[method-assign]
    score = asyncio.run(plugin._load_chart_score("tw", "simplified", "100101/expert"))
    assert score is not None and seen and seen[-1] != main_tid

    def fake_metrics(*args, **kwargs):
        seen.append(threading.get_ident())
        return {"bpm": 1}

    async def fake_load_chart(*args, **kwargs):
        return types.SimpleNamespace(notes=[])

    monkeypatch.setattr(plugin_main, "song_chart_metrics", fake_metrics)
    plugin._load_chart_score = fake_load_chart  # type: ignore[method-assign]
    song = types.SimpleNamespace(
        id=100101,
        difficulties=[types.SimpleNamespace(chart_key="100101/expert")],
    )
    result = asyncio.run(plugin._song_metrics(song, "tw", "simplified"))
    assert result == {"bpm": 1} and seen[-1] != main_tid


def test_chart_stats_old_schema_malformed_values_are_safe() -> None:
    payload = {
        "musics": [
            {
                "id": ["bad"],
                "lengthSeconds": "nan",
                "charts": [{"difficulty": "expert", "level": [], "scoreFactors": {"nonSkill": float("inf"), "skillNotes": [10**100, "x"]}}],
            },
            {
                "id": "1",
                "title": "ok",
                "lengthSeconds": "inf",
                "charts": [
                    {
                        "difficulty": "expert",
                        "level": "28.0",
                        "scoreFactors": {"nonSkill": "0.5", "skillNotes": ["0.1", "0.2", [], {}]},
                    }
                ],
            },
        ]
    }
    rows = chart_stats.rank_charts_from_music_data(payload, limit=5)
    assert rows and rows[0]["music_id"] == 1 and rows[0]["level"] == 28.0
    new_schema = {
        "deck": {"model": {"power": "300000"}, "kinds": [{"id": 0, "effectType": 2000, "durationMs": 5000}]},
        "songs": [
            {
                "id": "2",
                "charts": [
                    {
                        "difficulty": "expert",
                        "level": "27",
                        "noteCount": [],
                        "scoreFactors": {"nonSkill": "0.5", "skillNotes": ["0.2"]},
                    }
                ],
            }
        ],
    }
    new_rows = chart_stats.rank_charts_from_music_data(new_schema, limit=5)
    assert new_rows and new_rows[0]["music_id"] == 2 and new_rows[0]["note_count"] == 0
    effect = chart_stats.compute_chart_skill_effect(
        music_id=1,
        difficulty_key="expert",
        difficulty_label="EX",
        level_label="28",
        music_data_chart={"noteCount": [], "scoreFactors": {"nonSkill": "0.5", "skillNotes": ["0.1"]}},
        average_skill_bonus=float("nan"),
    )
    assert effect is not None and effect.total_notes == 0


def test_catalog_builders_tolerate_malformed_rows() -> None:
    tables = {
        "MasterText": [],
        "MasterBandItem": [{"_id": [], "_bandId": {}, "_displayOrder": None}],
        "MasterBandItemLevel": [{"_bandItemId": [], "_level": "x"}],
        "MasterBandItemSkillEffect": [{"_bandItemId": [], "_level": [], "_effectValue": "nan"}],
        "MasterExchange": [{"_id": [], "_paymentResourceType": "x", "_paymentResourceId": []}],
        "MasterExchangeProduct": [
            {"_exchangeId": [], "_resourceId": {}, "_resourceCount": [], "_limitCount": "inf"}
        ],
        "MasterItem": [{"_id": [], "_nameTextId": {}}],
        "MasterDegree": [
            {"_id": [], "_orderNum": {}, "_characterIds": [[], {}, "x"], "_degreeType": "nan"}
        ],
    }
    dataset = types.SimpleNamespace(bands={}, characters={}, cards=[], supports=[], songs=[])
    band = catalog_pages.build_band_items_context(None, "tw", "simplified", dataset, "", tables=tables)
    assert band["total"] == 0
    exchange = catalog_pages.build_exchange_context(None, "tw", "simplified", "", tables=tables)
    assert exchange["shop_total"] == 0 and exchange["items"] == []
    degree = catalog_pages.build_degree_context(None, "tw", "simplified", dataset, "", tables=tables)
    assert degree["total"] == 0
    malformed = {
        "detail": {
            "id": "1",
            "name": "c",
            "memberCount": [],
            "currentRank": "nan",
            "joinRule": {},
            "masterLastLoginAt": "9" * 5000,
        },
        "players": [{"auth": [], "weeklyTotalPoint": "inf", "point": {}, "profile": {"name": "p"}}],
    }
    circle = catalog_pages.build_circle_context("tw", malformed, "c")
    assert circle["member_count"] == 1 and circle["current_rank"] == 0
    trend = catalog_pages.build_arena_deck_trend_context(
        "tw",
        1,
        types.SimpleNamespace(title="s", display_id=1),
        types.SimpleNamespace(cards=[], supports=[]),
        {"leaders": [{"memberCardId": []}], "members": [{"memberCardId": "x"}], "supports": []},
    )
    assert trend["leaders"] == [] and trend["members"] == []


def test_cloud_json_rejects_non_finite_and_profile_identity_mismatch() -> None:
    with pytest.raises(ValueError):
        numeric.strict_json_loads('{"x": Infinity}')
    base = {"region": "tw", "profileId": "21119987976", "name": "n" * 500, "playerId": "p" * 500}
    card = {"name": "c" * 500}
    profile = cloud_mod.parse_cloud_profile(base | {"profileCard": card}, "tw", "21119987976")
    assert profile.name == "n" * 64 and profile.player_id == "p" * 128
    assert profile.profile_card_name == "c" * 64
    assert profile.rank_exp == 0
    with pytest.raises(cloud_mod.CloudError) as wrong_region:
        cloud_mod.parse_cloud_profile({"region": "jp", "profileId": "21119987976"}, "tw", "21119987976")
    assert wrong_region.value.code == "protocol"
    with pytest.raises(cloud_mod.CloudError):
        cloud_mod.parse_cloud_profile({"region": "tw", "profileId": "29999999999"}, "tw", "21119987976")
    assert cloud_mod.parse_cloud_profile({"rankExp": float("nan")}, "tw", "21119987976").rank_exp == 0
    with pytest.raises(profile_mod.ProfileError):
        profile_mod.parse_profile({"region": "jp", "profileId": "21119987976"}, "tw", "21119987976")
    with pytest.raises(profile_mod.ProfileError):
        profile_mod.parse_profile({"profileId": "29999999999"}, "tw", "21119987976")
    parsed = profile_mod.parse_profile(
        {"name": "x" * 500, "profileId": "21119987976", "profileCard": {"name": "y" * 500}},
        "tw",
        "21119987976",
    )
    assert parsed.name == "x" * 64 and parsed.profile_card_name == "y" * 64


def test_fetch_image_rejects_invalid_bytes_and_caches_valid_png(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path)
    url = "https://assets.bdon.moe/a/test.png"
    image_dir = plugin.image_dir
    image_dir.mkdir(parents=True, exist_ok=True)

    async def bad_download(_url):
        return b"not an image"

    plugin._download_image = bad_download  # type: ignore[method-assign]
    assert asyncio.run(plugin._fetch_image(url)) is None
    assert list(image_dir.glob("*")) == []

    async def good_download(_url):
        return TINY_PNG

    plugin._download_image = good_download  # type: ignore[method-assign]
    path = asyncio.run(plugin._fetch_image(url))
    assert path is not None and Path(path).is_file() and Path(path).read_bytes()[:8] == TINY_PNG[:8]


def test_private_render_idle_cleanup_removes_expired_files(tmp_path: Path) -> None:
    private_dir = tmp_path / "renders" / "private"
    private_dir.mkdir(parents=True)
    old = private_dir / "bdon-old.png"
    recent = private_dir / "bdon-recent.png"
    old.write_bytes(TINY_PNG)
    recent.write_bytes(TINY_PNG)
    old_time = time.time() - 31 * 60
    os.utime(old, (old_time, old_time))
    removed = render_mod.cleanup_private_renders(tmp_path / "renders")
    assert removed == 1 and not old.exists() and recent.exists()
    # Public render saves also prune expired private files.
    old.write_bytes(TINY_PNG)
    os.utime(old, (old_time, old_time))
    render_mod._save_render(tmp_path / "renders", TINY_PNG, "image/png", 200)
    assert not old.exists() and recent.exists()


def test_cloud_binding_listing_and_ui_are_bounded() -> None:
    client = object.__new__(cloud_mod.CloudClient)

    async def fake_request(*args, **kwargs):
        return {
            "bindings": [
                {"id": index, "region": "tw", "profileId": "2" * 500, "displayName": "名" * 500}
                for index in range(1, 1001)
            ],
            "defaultRegion": "tw",
        }

    client.request = fake_request  # type: ignore[method-assign]
    rows, default = asyncio.run(client.list_bindings_with_preferences("qq", "u"))
    assert len(rows) == cloud_mod.MAX_CLOUD_BINDING_ROWS == 20 and default == "tw"
    ui = importlib.import_module("astrbot_plugin_bdon.bdon.binding_ui")
    lines = ui._format_binding_lines(rows)
    assert len(lines) == 20 and all(len(line) < 200 for line in lines)
    huge_lines = ui._format_binding_lines(
        [{"id": 1, "region": "tw", "profileId": "2" * 500, "displayName": "名" * 500}] * 100
    )
    assert len(huge_lines) == 20 and all(len(line) < 200 for line in huge_lines)


def test_gacha_record_and_reset_roll_back_on_save_failure(tmp_path: Path) -> None:
    store = gacha_mod.GachaStateStore(tmp_path / "gacha.json")
    draw = types.SimpleNamespace(
        id=1,
        name="card",
        kind="member",
        rarity=4,
        rarity_label="4★",
        kind_label="成员",
        subtitle="",
        pickup=False,
        image_url="",
        weight=1.0,
    )
    result = gacha_mod.DrawResult(draw=draw, index=0)
    asyncio.run(store.record("u", 1, [result]))
    before = asyncio.run(store.stats("u", 1)).pulls
    original_save = store._save_sync

    def failing_save():
        raise OSError("disk full")

    store._save_sync = failing_save  # type: ignore[method-assign]
    with pytest.raises(OSError):
        asyncio.run(store.record("u", 1, [result]))
    after = asyncio.run(store.stats("u", 1)).pulls
    assert after == before
    with pytest.raises(OSError):
        asyncio.run(store.reset("u", 1))
    assert asyncio.run(store.stats("u", 1)).pulls == before
    store._save_sync = original_save  # type: ignore[method-assign]


def test_alias_approve_respects_per_target_cap(tmp_path: Path) -> None:
    store = aliases_mod.CommunityAliasStore(tmp_path / "aliases.json")
    for index in range(store.MAX_PER_TARGET):
        assert store.add_alias("song", 7, f"alias-{index}")
    ok, _reason, pending_id = store.submit_pending("song", 7, "song", "overflow", "user")
    assert ok
    assert store.approve_pending(pending_id) is None
    assert len(store.get_song_aliases(7)) == store.MAX_PER_TARGET
    assert any(row["id"] == pending_id for row in store.list_pending())

    malformed = tmp_path / "malformed_aliases.json"
    malformed.write_text(
        '{"next_id": "' + "9" * 500 + '", "songs": {"x": ["a"]}, "pending": [{"id": [], "kind": "song", "alias": "a", "target_id": 1}]}',
        encoding="utf-8",
    )
    broken = aliases_mod.CommunityAliasStore(malformed)
    assert broken.list_pending() == []
    ok, _reason, new_id = broken.submit_pending("song", 1, "song", "new-alias", "user")
    assert ok and new_id == 1


def test_privacy_store_io_runs_off_event_loop(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path)
    main_tid = threading.get_ident()
    seen: list[int] = []

    class RecordingStore:
        def get(self, key):
            seen.append(threading.get_ident())
            return prefs_mod.PrivacySettings()

        def update(self, key, **fields):
            seen.append(threading.get_ident())
            return prefs_mod.PrivacySettings(**fields)

        def set_all(self, key, enabled):
            seen.append(threading.get_ident())
            return prefs_mod.PrivacySettings(
                hide_id=bool(enabled), hide_profile=bool(enabled), hide_ranking=bool(enabled)
            )

    plugin.privacy_store = RecordingStore()  # type: ignore[assignment]
    replies = asyncio.run(
        _collect(plugin._handle_privacy(_FakeEvent("隐藏id"), "", "隐藏id", ""))
    )
    assert replies and seen and all(tid != main_tid for tid in seen)
    replies = asyncio.run(
        _collect(plugin._handle_privacy(_FakeEvent("隐私设置"), "", "隐私设置", ""))
    )
    assert replies and all(tid != main_tid for tid in seen)
