"""Round 13 plugin fixes: precision, bounds, off-loop work and persistence guards."""

from __future__ import annotations

import asyncio
import builtins
import copy
import gzip
import importlib
import io
import json
import math
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from test_cloud_and_deck import _FakeEvent, plugin_main
from test_round10_plugin import _plugin
from test_deck_variants import _sample_catalog
from test_privacy_and_mentions import _FakeEvent as _PrivacyEvent
from test_ranking_history import _FailingRenderer, _FakeCloud

aliases_mod = importlib.import_module("astrbot_plugin_bdon.bdon.aliases")
binding_ui = importlib.import_module("astrbot_plugin_bdon.bdon.binding_ui")
catalog_pages = importlib.import_module("astrbot_plugin_bdon.bdon.catalog_pages")
chart_stats = importlib.import_module("astrbot_plugin_bdon.bdon.chart_stats")
cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")
deck_mod = importlib.import_module("astrbot_plugin_bdon.bdon.deck")
gacha_mod = importlib.import_module("astrbot_plugin_bdon.bdon.gacha")
imaging = importlib.import_module("astrbot_plugin_bdon.bdon.imaging")
models_mod = importlib.import_module("astrbot_plugin_bdon.bdon.models")
numeric = importlib.import_module("astrbot_plugin_bdon.bdon.numeric")
save_mod = importlib.import_module("astrbot_plugin_bdon.bdon.save")
story_mod = importlib.import_module("astrbot_plugin_bdon.bdon.story_summary")
constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")
media_mod = importlib.import_module("astrbot_plugin_bdon.bdon.handlers.media")
search_mod = importlib.import_module("astrbot_plugin_bdon.bdon.search")


async def _collect(generator):
    return [item async for item in generator]


def test_coerce_int_preserves_out_of_float_precision_and_bounds() -> None:
    assert numeric.coerce_int("9007199254740993") == 9007199254740993
    assert numeric.coerce_int("9223372036854775807") == 2**63 - 1
    assert numeric.coerce_int("-9223372036854775808") == -(2**63)
    assert numeric.coerce_int("9223372036854775808", 7) == 7
    assert numeric.coerce_int("-9223372036854775809", 7) == 7
    assert numeric.coerce_int("1e3") == 1000
    assert numeric.coerce_int("1.5") == 1
    assert numeric.coerce_int("1e400") == 0
    assert numeric.coerce_int(" 42 ") == 42


def test_bounded_text_rejects_containers_and_preserves_scalar_zero_false() -> None:
    assert numeric.bounded_text(0, 8) == "0"
    assert numeric.bounded_text(False, 8) == "False"
    assert numeric.bounded_text(None, 8) == ""
    assert numeric.bounded_text("  hello  ", 4) == "hell"
    assert numeric.bounded_text(["x" * 10000], 16) == ""
    assert numeric.bounded_text({"x": "y"}, 16) == ""
    assert numeric.bounded_text(10**5000, 16) == ""
    huge = "x" * 1_000_000
    err = cloud_mod.CloudClient._error(
        400,
        json.dumps({"error": {"code": ["bad"], "message": {"huge": huge}}}).encode(),
        {},
    )
    assert "400" in str(err)
    assert "huge" not in str(err)


def test_builder_text_and_required_int_fields_guard_malformed_values() -> None:
    builder = models_mod.DatasetBuilder(
        constants.REGIONS["tw"], "https://assets.invalid", "traditional"
    )
    tables = {
        "MasterText": [
            {
                "_id": "malformed",
                "_traditionalChinese": ["not", "a", "string"],
                "_simplifiedChinese": {"x": 1},
            },
            {"_id": "ok", "_traditionalChinese": "  正常文本  "},
        ],
        "MasterBandRank": [
            {"_rank": 1},
            {"_rank": 2, "_value": 100},
        ],
        "MasterLiveBandHighScoreRating": [
            {"_grade": 1, "_step": 1, "_rating": 5},
            {"_bandId": 1, "_grade": 1, "_step": 1, "_rating": 100},
        ],
        "MasterLiveTotalHighScoreRating": [
            {"_step": 1, "_rating": 10},
            {"_grade": 1, "_step": 1, "_rating": 20},
        ],
        "MasterArenaRank": [
            {"_bandId": 1, "_rank": 1, "_division": 1},
            {"_bandId": 1, "_rank": 2, "_division": 1, "_lp": 30},
        ],
        "MasterStoryChapter": [
            {"_id": 1, "_nameTextId": "ok", "_bandId": 1},
        ],
        "MasterStoryEpisode": [
            {"_id": 101, "_chapterId": 1, "_advId": 0},
            {"_id": 102, "_chapterId": 1, "_episodeNumber": 2, "_advId": 0},
        ],
    }
    dataset = builder.build(tables)
    assert builder.text("malformed") == "malformed"
    assert builder.raw_text("malformed", "_traditionalChinese") == ""
    assert builder.template_text("malformed") == ""
    assert builder.all_text("malformed") == ""
    assert builder.text("ok") == "正常文本"
    assert dataset.band_ranks == [(2, 100)]
    assert dataset.band_high_score_ratings == [(1, 1, 1, 100)]
    assert dataset.total_high_score_ratings == [(1, 1, 20)]
    assert dataset.arena_rank_lp == {(1, 2, 1): 30}
    assert [ep.episode_number for ep in dataset.story_chapters[0].episodes] == [2]


def test_save_rejects_scalar_deck_ids_nonfinite_and_deep_json() -> None:
    assert save_mod._valid_deck_row(
        {"_memberCardIDs": 12345, "_supportCardIDs": "abc"}, {}, "main"
    ) is None
    valid = save_mod._valid_deck_row(
        {"_memberCardIDs": [64, 65], "_supportCardIDs": 99}, {}, "main"
    )
    assert valid is not None and valid.member_card_ids == (64, 65, 0, 0, 0)
    assert valid.support_card_ids == (0, 0, 0, 0, 0)

    def gzip_raw(text: str) -> bytes:
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb") as stream:
            stream.write(text.encode("utf-8"))
        return buf.getvalue()

    with pytest.raises(save_mod.SaveError):
        save_mod.extract_player(gzip_raw('{"_player":{"x":NaN}}'))
    with pytest.raises(save_mod.SaveError):
        save_mod.extract_player(gzip_raw('{"_player":{"x":1e400}}'))
    deep = '{"_player":{"_deep":' + "[" * 4000 + "]" * 4000 + "}}"
    with pytest.raises(save_mod.SaveError):
        save_mod.extract_player(gzip_raw(deep))


def test_media_resolution_runs_off_loop_and_reuses_resolved_result(monkeypatch) -> None:
    plugin = _plugin(monkeypatch, Path("."))
    main_tid = threading.get_ident()
    seen: list[int] = []
    captured: dict[str, object] = {}

    song = types.SimpleNamespace(
        id=1, display_id=1, title="迷星叫", title_for_search="迷星叫",
        band_name="", jacket_url="", jacket_fallback="", search_text="迷星叫",
    )
    two_songs = types.SimpleNamespace(songs=[song, song])

    def slow_resolve(*args, **kwargs):
        seen.append(threading.get_ident())
        time.sleep(0.08)
        return search_mod.Resolved(mode="list", items=[song], total=1)

    async def fake_render_query(*args, **kwargs):
        captured.update(kwargs)
        return "out.jpg"

    monkeypatch.setattr(media_mod, "resolve", slow_resolve)
    plugin._render_query = fake_render_query

    async def scenario():
        ticks = 0
        stop = False

        async def heartbeat():
            nonlocal ticks
            while not stop:
                await asyncio.sleep(0.005)
                ticks += 1

        task = asyncio.create_task(heartbeat())
        try:
            out = await _collect(
                media_mod.handle_jacket(
                    plugin, _FakeEvent("查曲绘 迷星叫"), "tw", "simplified", "", two_songs, "迷星叫"
                )
            )
        finally:
            stop = True
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return out, ticks

    out, ticks = asyncio.run(scenario())
    assert out == [("image", "out.jpg")]
    assert seen and seen[0] != main_tid
    assert ticks >= 2
    assert isinstance(captured.get("resolved"), search_mod.Resolved)
    assert captured["resolved"].items == [song]


def test_privacy_store_oserror_is_reported_without_details(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path)
    store = plugin.privacy_store

    def fail_write(_data):
        raise OSError("secret disk path")

    monkeypatch.setattr(store, "_write", fail_write)
    event = _PrivacyEvent("隐藏全部", sender_id="55555", private=True)
    out = asyncio.run(_collect(plugin._handle_privacy(event, "", "隐藏全部", "")))
    assert out and out[0][0] == "plain"
    assert "暂不可用" in out[0][1]
    assert "secret disk path" not in out[0][1]


def test_arena_and_personal_ranking_overflow_metadata_and_self_scan() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})

    arena_rows = [{"rank": str(i + 1), "point": str(1000 - i)} for i in range(101)]
    parsed_arena = plugin_main._parse_arena_ranking_rows({"ranking": arena_rows})
    assert len(parsed_arena) == plugin_main.MAX_RANKS
    assert parsed_arena.total_count == 101
    text = plugin_main._format_arena_ranking("tw", "T", {"ranking": arena_rows})
    assert "共 101 条" in text
    ctx = plugin._arena_ranking_context("tw", "simplified", "", 2, 1, 101, 1, {"ranking": arena_rows})
    assert ctx["total"] == 101 and ctx["overflow"] is True

    rows = []
    for index in range(150):
        profile_id = "21119987976" if index == 145 else f"2111998{index:04d}"
        rows.append({
            "rank": index + 1,
            "point": 100000 - index,
            "isSelf": index == 145,
            "profile": {
                "profileId": profile_id,
                "name": "名" * 500,
                "favoriteMemberCard": {"cardId": 1},
                "rankExp": 100,
            },
            "deck": {"name": "d" * 500, "cards": [{"memberCard": {"cardId": 1}}] * 100},
        })
    parsed = plugin_main._parse_personal_ranking_response(
        {
            "rank": 146,
            "point": 99855,
            "maxRank": 100000,
            "windowStart": 1,
            "windowEnd": 100000,
            "profileId": "21119987976",
            "observedAt": 123,
            "ranking": rows,
        },
        "tw", 2, 1, "21119987976",
    )
    assert len(parsed["rows"]) <= plugin_main.MAX_RANKS
    self_rows = [row for row in parsed["rows"] if row["is_self"]]
    assert len(self_rows) == 1 and self_rows[0]["rank"] == 146
    assert len(self_rows[0]["name"]) <= 64


def test_ranking_history_bounds_and_off_loop(monkeypatch) -> None:
    points = [{"t": 1_790_000_000 + i * 60, "score": i} for i in range(5000)]
    data = {
        "series": [{"rank": i + 1, "points": points} for i in range(80)],
        "gaps": [{"from": 1_790_000_000 + i, "to": 1_790_000_000 + i + 1} for i in range(5000)],
    }
    view = plugin_main._build_ranking_history_view(data, "Asia/Shanghai", "1h")
    assert view["row_total"] <= plugin_main._HISTORY_MAX_SERIES
    assert view["rows"][0]["point_count"] <= plugin_main._HISTORY_MAX_POINTS_PER_RANK

    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.renderer = _FailingRenderer()  # type: ignore[assignment]
    line = {"tiers": [{"rank": 1, "score": 1000}]}
    history = {"series": [{"rank": 1, "points": [{"t": 1_790_000_000, "score": 1}]}]}
    cloud = _FakeCloud(line=line, history=history)
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    main_tid = threading.get_ident()
    seen: list[int] = []

    def slow_history(*args, **kwargs):
        seen.append(threading.get_ident())
        time.sleep(0.08)
        return {"score_chart": {"curves": []}, "speed_chart": {"curves": []}, "rows": []}

    monkeypatch.setattr(plugin_main, "_build_ranking_history_view", slow_history)

    async def scenario():
        ticks = 0
        stop = False

        async def heartbeat():
            nonlocal ticks
            while not stop:
                await asyncio.sleep(0.005)
                ticks += 1

        task = asyncio.create_task(heartbeat())
        try:
            out = await _collect(
                plugin._handle_cloud_query(_FakeEvent("查线 42 100 1h"), "tw", "", "ranking", "42 100 1h")
            )
        finally:
            stop = True
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return out, ticks

    out, ticks = asyncio.run(scenario())
    assert out and out[0][0] == "plain"
    assert seen and seen[0] != main_tid and ticks >= 2


def test_deck_malformed_catalog_and_worker_result_guards() -> None:
    malformed = deck_mod.index_catalog(
        {"musics": 5, "memberCards": "bad", "supportCards": None, "characters": [], "bands": {}}
    )
    assert malformed["_musics"] == {} and malformed["_memberCards"] == {}
    assert deck_mod.current_event({"events": 5}, "tw") is None
    with pytest.raises(deck_mod.DeckUsageError):
        deck_mod.resolve_event({"events": 5}, "1", "tw")

    catalog = copy.deepcopy(_sample_catalog())
    catalog["events"] = 5
    catalog["challengeMusics"] = "bad"
    parsed = deck_mod.parse_deck_args("100001", catalog, "tw")
    assert parsed["songId"] == 100001

    envelope = {
        "result": {
            "status": "ok",
            "result": {
                "cards": 5,
                "teams": [{"leader": "bad", "layout": "bad", "members": 5, "snaps": 5}],
            },
        }
    }
    view = deck_mod.build_deck_view(envelope, catalog)
    assert len(view["teams"]) == 1 and view["teams"][0]["members"] == []
    with pytest.raises(deck_mod.DeckUsageError):
        deck_mod.build_deck_view({"result": None}, catalog)


def test_chart_stats_cache_write_failure_and_bad_url(monkeypatch, tmp_path: Path) -> None:
    async def fake_fetch(_url, _timeout):
        return {"musics": [{"id": 1}]}, b'{"musics":[{"id":1}]}'

    def fail_write(_path, _raw):
        raise OSError("disk full")

    monkeypatch.setattr(chart_stats, "_fetch_music_data_with_retry", fake_fetch)
    monkeypatch.setattr(chart_stats, "_write_music_data_cache", fail_write)
    data = asyncio.run(chart_stats.load_music_data(tmp_path, "tw", force_refresh=True))
    assert data == {"musics": [{"id": 1}]}

    monkeypatch.setattr(chart_stats, "MUSIC_DATA_URLS", {"intl": "ftp://invalid.invalid/music.json", "jp": "ftp://invalid.invalid/x"})
    monkeypatch.setattr(chart_stats, "_write_music_data_cache", lambda *_a: None)
    with pytest.raises(RuntimeError, match="invalid music-data URL"):
        asyncio.run(chart_stats._download_music_data("ftp://invalid.invalid/music.json", 1.0))


def test_aliases_surrogate_cleans_part_file(tmp_path: Path) -> None:
    store = aliases_mod.CommunityAliasStore(tmp_path / "aliases.json")
    with pytest.raises(UnicodeError):
        store.add_alias("song", 100001, "\ud800")
    assert list(tmp_path.glob("*.part")) == []


def test_gacha_rates_and_state_limits(tmp_path: Path) -> None:
    gacha = types.SimpleNamespace(draws=[], pickup_cards=[])
    payload = {
        "lot": [
            {"lotId": "1", "probabilityPercent": "3.00"},
            {"lotId": "x" * 10000, "probabilityPercent": "1"},
            {"lotId": "2", "probabilityPercent": "9" * 10000},
        ]
        + [{"lotId": str(i), "probabilityPercent": "1.0"} for i in range(500)],
        "prize": [],
    }
    live = gacha_mod.parse_live_gacha_rates(gacha, payload)
    assert live is not None and live["lot_count"] <= gacha_mod.MAX_LIVE_RATE_ROWS
    assert len(live["lots"]) <= 8
    assert all(len(lot["lot_id"]) <= 32 and len(lot["percent"]) <= 33 for lot in live["lots"])

    path = tmp_path / "state.json"
    path.write_text(
        '{"users":{}}' + " " * (gacha_mod.MAX_GACHA_STATE_BYTES + 1), encoding="utf-8"
    )
    store = gacha_mod.GachaStateStore(path)
    loaded = asyncio.run(store.stats("user", 1))
    assert loaded.pulls == 0


def test_story_summary_bounds_and_surrogate_cleanup(tmp_path: Path) -> None:
    transcript = story_mod.extract_transcript(
        {
            "commands": [
                {
                    "cmd": "Talk",
                    "TargetName": "A",
                    "TargetTextIDs": ["missing"] * 5000,
                    "lines": {"zh-Hans": "hello"},
                }
            ]
        },
        ["zh-Hans"],
    )
    assert "hello" in transcript and len(transcript) < 500

    entry = {
        "title": "t",
        "summary": "s",
        "episodes": [
            {"number": i, "title": "e", "summary": "x", "available": True}
            for i in range(1, 500)
        ],
    }
    text = story_mod.format_summary_text(entry)
    assert text.count("【第") <= story_mod.MAX_EPISODES_PER_REQUEST or text.count("【") <= story_mod.MAX_EPISODES_PER_REQUEST + 5
    assert "第 65 话" not in text

    store = story_mod.StorySummaryStore(tmp_path / "summary.json")
    with pytest.raises(UnicodeError):
        store._save_sync({"k": {"summary": {"title": "\ud800"}}})
    assert list(tmp_path.glob("*.part")) == []


def test_binding_ui_caps_displayed_results() -> None:
    results = [
        {
            "region": "tw",
            "profileId": f"211199{index:05d}",
            "status": "bound",
            "slotOrder": 1,
        }
        for index in range(1000)
    ]
    text = binding_ui.format_binding_results(results)
    assert "共 1000 条" in text
    assert len(text.splitlines()) <= 30


def test_catalog_pages_caps_circle_and_trend_work() -> None:
    players = [
        {
            "profile": {"name": "名" * 1000},
            "auth": 1,
            "weeklyTotalPoint": i,
            "point": i,
        }
        for i in range(1000)
    ]
    detail = {
        "id": "1",
        "name": "社" * 1000,
        "description": "说" * 100000,
        "players": players,
    }
    view = catalog_pages.build_circle_context("tw", {"circle": detail}, "1")
    assert len(view["members"]) <= 30
    assert len(view["name"]) <= 128 and len(view["description"]) <= 512
    assert all(len(member["name"]) <= 128 for member in view["members"])

    search_payload = {
        "circles": [
            {"id": str(i), "name": "社" * 1000, "memberCount": 1}
            for i in range(1000)
        ]
    }
    search = catalog_pages.build_circle_context("tw", search_payload, "社", is_search=True)
    assert len(search["results"]) <= 20
    assert search["total"] == 1000
    assert all(len(row["name"]) <= 128 for row in search["results"])

    dataset = types.SimpleNamespace(cards=[], supports=[])
    trend = catalog_pages.build_arena_deck_trend_context(
        "tw",
        1,
        types.SimpleNamespace(title="t", display_id=1),
        dataset,
        {"leaders": [{"memberCardId": i} for i in range(1000)]},
    )
    assert len(trend["leaders"]) <= 15


def test_imaging_rejects_bomb_header_when_pillow_missing(monkeypatch) -> None:
    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("Pillow unavailable")
        return real_import(name, globals, locals, fromlist, level)

    signature = bytes([0x89]) + b"PNG" + bytes([0x0D, 0x0A, 0x1A, 0x0A])
    bomb = (
        signature
        + (13).to_bytes(4, "big")
        + b"IHDR"
        + (50000).to_bytes(4, "big")
        + (50000).to_bytes(4, "big")
        + bytes([8, 2, 0, 0, 0])
        + b"\x00\x00\x00\x00"
    )
    tiny = (
        signature
        + (13).to_bytes(4, "big")
        + b"IHDR"
        + (1).to_bytes(4, "big")
        + (1).to_bytes(4, "big")
        + bytes([8, 2, 0, 0, 0])
        + b"\x00\x00\x00\x00"
    )
    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert imaging.image_header_within_pixel_limit(bomb) is False
    assert imaging.image_payload_is_safe(bomb) is False
    assert imaging.image_header_within_pixel_limit(tiny) is True
    assert imaging.image_payload_is_safe(b"not an image") is False
