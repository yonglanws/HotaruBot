"""Regression tests for the seventh audit round (plugin)."""

from __future__ import annotations

import asyncio
import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_cloud_and_deck import _FakeEvent, plugin_main

search_mod = importlib.import_module("astrbot_plugin_bdon.bdon.search")
save_mod = importlib.import_module("astrbot_plugin_bdon.bdon.save")


async def _collect(gen):
    return [item async for item in gen]


def test_song_detail_render_populates_another_vocals(monkeypatch, tmp_path):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})

    class _Manager:
        def read_table(self, _region: str, name: str):
            if name == "MasterText":
                return [{"_id": "av_1", "_simplifiedChinese": "灯 Solo Ver."}]
            if name == "MasterLiveMusicAnotherVocal":
                return [{
                    "_id": 1, "_liveMusicId": 100101,
                    "_nameTextId": "av_1", "_characterIds": [1],
                }]
            return []

    plugin.manager = _Manager()
    captured = []

    class _Renderer:
        async def render(self, template, context, **_kwargs):
            captured.append((template, context))
            return tmp_path / "song.webp"

    plugin.renderer = _Renderer()
    song = SimpleNamespace(
        id=100101, display_id=101, title="迷星叫", title_for_search="迷星叫",
        band_color="#3388BB", difficulties=[], vocalists=[], categories=[],
        tags=[], type_label="", type_color="", type_icon="", is_new=False,
        has_mv=False, jacket_url="", jacket_fallback="", composer="",
        lyricist="", arranger="", start_at="", score_ranks=[],
        combo_tiers_by_diff={},
    )
    dataset = SimpleNamespace(
        songs=[song],
        characters={1: SimpleNamespace(id=1, short_name="灯", name="高松灯")},
    )
    resolved = SimpleNamespace(mode="detail", item=song, query="", total=1)

    result = asyncio.run(
        plugin._render_resolved_query("tw", "simplified", "", dataset, "song", resolved)
    )
    assert result == tmp_path / "song.webp"
    assert captured and captured[-1][0] == "song_detail.html"
    assert captured[-1][1]["another_vocals"] == [
        {"label": "灯 Solo Ver.", "vocalist_names": "灯"}
    ]


@pytest.mark.parametrize(("label", "tokens"), [
    ("红赤", ("红赤", "红", "red")),
    ("绀碧", ("绀碧", "蓝", "blue")),
    ("翡翠", ("翡翠", "绿", "green")),
    ("山吹", ("山吹", "黄", "yellow")),
    ("紫苑", ("紫苑", "紫", "purple", "粉")),
])
def test_card_attribute_filters_match_canonical_labels(label, tokens):
    for token in tokens:
        card = SimpleNamespace(
            id=101, title_for_search="测试", search_text=label,
            rarity=4, type_label=label,
        )
        resolved = search_mod.resolve(
            [card], f"4星 {token}", kind="card", public=True
        )
        assert resolved.mode == "detail" and resolved.item.id == 101, (label, token)


def test_bpm_search_filter_uses_primary_bpm():
    songs = [
        SimpleNamespace(
            id=1, display_id=1, title_for_search="A", title="A",
            categories=[], difficulties=[], bpm=190.0, bpm_min=146.73, bpm_max=190.0,
        ),
        SimpleNamespace(
            id=2, display_id=2, title_for_search="B", title="B",
            categories=[], difficulties=[], bpm=120.0, bpm_min=120.0, bpm_max=120.0,
        ),
        SimpleNamespace(
            id=3, display_id=3, title_for_search="C", title="C",
            categories=[], difficulties=[], bpm=150.0, bpm_min=114.0, bpm_max=159.0,
        ),
    ]
    def ids(query: str) -> set[int]:
        resolved = search_mod.resolve(songs, query, kind="song", public=True)
        if resolved.mode == "detail" and resolved.item is not None:
            return {resolved.item.id}
        return {song.id for song in resolved.items}

    assert search_mod.has_bpm_filter("bpm>=180") is True
    assert search_mod.has_bpm_filter("迷星叫 p2") is False
    assert ids("bpm>=180") == {1}
    assert ids("bpm120") == {2}
    assert ids("bpm140-160") == {3}


def test_attach_song_bpm_reads_music_data_and_reports_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    payload = {
        "songs": [
            {
                "id": 100001,
                "charts": [{
                    "difficulty": "expert",
                    "bpm": {"main": 190.0, "min": 146.73, "max": 190.0},
                }],
            },
            {
                "id": 100002,
                "charts": [{"difficulty": "hard", "bpm": {"main": 120}}],
            },
        ]
    }

    async def fake_load(*_args, **_kwargs):
        return payload

    monkeypatch.setattr(plugin_main, "load_music_data", fake_load)
    items = [SimpleNamespace(id=100001), SimpleNamespace(id=100002), SimpleNamespace(id=100003)]
    assert asyncio.run(plugin._attach_song_bpm("tw", items)) is True
    assert (items[0].bpm, items[0].bpm_min, items[0].bpm_max) == (190.0, 146.73, 190.0)
    assert (items[1].bpm, items[1].bpm_min, items[1].bpm_max) == (120.0, 120.0, 120.0)
    assert not hasattr(items[2], "bpm")

    async def no_bpm(_region, _items):
        return False

    plugin._attach_song_bpm = no_bpm
    song = SimpleNamespace(
        id=100001, display_id=1, title="迷星叫", title_for_search="迷星叫",
        categories=[], difficulties=[], search_text="",
    )
    dataset = SimpleNamespace(
        songs=[song], items_for=lambda kind: [song] if kind == "song" else []
    )
    out = asyncio.run(_collect(plugin._handle_public_search(
        _FakeEvent("查歌 bpm>=180"), "tw", "simplified", "", dataset, "song", "bpm>=180"
    )))
    assert out and out[0][0] == "plain" and "BPM 数据" in out[0][1]


def test_plugin_default_region_selected_when_cloud_preference_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False, "default_region": "jp"})
    rows = [
        {"id": 1, "region": "tw", "profileId": "21119987976", "isPrimary": True, "slotOrder": 1},
        {"id": 2, "region": "jp", "profileId": "123456", "isPrimary": True, "slotOrder": 1},
    ]

    class _Cloud:
        def __init__(self, default_region: str):
            self.default_region = default_region

        async def list_bindings_with_preferences(
            self, _platform, _sender, *, actor=None, region=None
        ):
            return [dict(row) for row in rows], self.default_region

    event = _FakeEvent("查资料")

    async def scenario():
        row = await plugin._resolve_cloud_binding_slot(event, _Cloud(""), None)
        assert row and row["region"] == "jp"
        row = await plugin._resolve_cloud_binding_slot(event, _Cloud("tw"), None)
        assert row and row["region"] == "tw"
        row = await plugin._resolve_cloud_binding_slot(event, _Cloud(""), "tw")
        assert row and row["region"] == "tw"

    asyncio.run(scenario())


def test_save_progress_detects_one_based_numeric_difficulties():
    player = {
        "_liveResults": [{
            "_musicId": 100001,
            "_results": [
                {"_liveDifficulty": 1, "_clearCount": 1},
                {"_liveDifficulty": 2, "_comboRank": 1},
                {"_liveDifficulty": 3, "_highScore": 100},
                {"_liveDifficulty": 4, "_isAllPerfect": True},
            ],
        }]
    }
    progress = save_mod.extract_song_progress(player)
    assert progress[(100001, "easy")] == 1
    assert progress[(100001, "normal")] == 2
    assert progress[(100001, "hard")] == 1
    assert progress[(100001, "expert")] == 3

    zero_based = {
        "_liveResults": [{
            "_musicId": 100002,
            "_results": [
                {"_liveDifficulty": 0, "_clearCount": 1},
                {"_liveDifficulty": 1, "_comboRank": 1},
                {"_liveDifficulty": 2, "_highScore": 100},
                {"_liveDifficulty": 3, "_isAllPerfect": True},
            ],
        }]
    }
    progress0 = save_mod.extract_song_progress(zero_based)
    assert progress0[(100002, "easy")] == 1
    assert progress0[(100002, "normal")] == 2
    assert progress0[(100002, "hard")] == 1
    assert progress0[(100002, "expert")] == 3


def test_chart_raw_selector_parses_and_dispatches(monkeypatch, tmp_path):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    parse = plugin_main.BdonPlugin._parse_chart_args
    assert parse("#raw:100001") == ("raw:100001", None)
    assert parse("＃raw:100001 ex") == ("raw:100001", "expert")

    song_a = SimpleNamespace(
        id=100001, display_id=1, title="A", title_for_search="A", difficulties=[]
    )
    song_b = SimpleNamespace(
        id=200001, display_id=1, title="B", title_for_search="B", difficulties=[]
    )
    dataset = SimpleNamespace(
        songs=[song_a, song_b],
        items_for=lambda kind: [song_a, song_b] if kind == "song" else [],
    )
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})

    out = asyncio.run(_collect(plugin._handle_chart(
        _FakeEvent("查谱面 #raw:100001"), "tw", "simplified", "", dataset, "#raw:100001"
    )))
    assert out and out[0][0] == "plain"
    assert "「A」" in out[0][1] and "暂无谱面数据" in out[0][1]
    out = asyncio.run(_collect(plugin._handle_chart(
        _FakeEvent("查谱面 #raw:200001"), "tw", "simplified", "", dataset, "#raw:200001"
    )))
    assert out and out[0][0] == "plain"
    assert "「B」" in out[0][1] and "暂无谱面数据" in out[0][1]

def test_save_progress_partial_one_based_lists_keep_one_based_mapping():
    player = {
        "_liveResults": [{
            "_musicId": 100003,
            "_results": [
                {"_liveDifficulty": 1, "_clearCount": 1},
                {"_liveDifficulty": 2, "_comboRank": 1},
                {"_liveDifficulty": 3, "_highScore": 100},
            ],
        }]
    }
    progress = save_mod.extract_song_progress(player)
    assert progress[(100003, "easy")] == 1
    assert progress[(100003, "normal")] == 2
    assert progress[(100003, "hard")] == 1
    assert (100003, "expert") not in progress

    single = {
        "_liveResults": [{
            "_musicId": 100004,
            "_results": [{"_liveDifficulty": 1, "_clearCount": 1}],
        }]
    }
    single_progress = save_mod.extract_song_progress(single)
    assert single_progress == {(100004, "easy"): 1}

    legacy_zero_based = {
        "_liveMusics": [{
            "_liveMusicId": 100005,
            "_difficulties": [
                {"_difficulty": 3, "_isCleared": True},
                {"_difficulty": 2, "_highScore": 1000},
            ],
        }]
    }
    legacy_progress = save_mod.extract_song_progress(legacy_zero_based)
    assert legacy_progress[(100005, "expert")] == 1
    assert legacy_progress[(100005, "hard")] == 1

    sparse_legacy = {
        "_liveMusics": [
            {
                "_liveMusicId": 100006,
                "_difficulties": [{"_difficulty": 1, "_clearCount": 1}],
            },
            {
                "_liveMusicId": 100007,
                "_difficulties": [
                    {"_difficulty": 1, "_clearCount": 1},
                    {"_difficulty": 2, "_highScore": 1000},
                ],
            },
        ]
    }
    sparse_progress = save_mod.extract_song_progress(sparse_legacy)
    assert sparse_progress[(100006, "normal")] == 1
    assert (100006, "easy") not in sparse_progress
    assert sparse_progress[(100007, "normal")] == 1
    assert sparse_progress[(100007, "hard")] == 1
    assert (100007, "easy") not in sparse_progress


def test_bpm_by_song_id_reads_legacy_musics_payload():
    data = {
        "musics": [{
            "id": 100001,
            "charts": [{"bpm": {"main": 180, "min": 170, "max": 190}}],
        }]
    }
    assert plugin_main.BdonPlugin._bpm_by_song_id(data) == {100001: (180.0, 170.0, 190.0)}
    assert plugin_main.BdonPlugin._bpm_by_song_id({}) == {}
