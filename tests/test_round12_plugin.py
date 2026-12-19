"""Round 12 plugin fixes: off-loop CPU/search, malformed data bounds and store errors."""

from __future__ import annotations

import asyncio
import importlib
import threading
import time
import types
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from test_cloud_and_deck import _FakeEvent, plugin_main
from test_round10_plugin import _plugin
from test_ranking_history import _collect

aliases_mod = importlib.import_module("astrbot_plugin_bdon.bdon.aliases")
assets_mod = importlib.import_module("astrbot_plugin_bdon.bdon.assets")
deck_history_mod = importlib.import_module("astrbot_plugin_bdon.bdon.deck_history")
gacha_mod = importlib.import_module("astrbot_plugin_bdon.bdon.gacha")
models_mod = importlib.import_module("astrbot_plugin_bdon.bdon.models")
numeric = importlib.import_module("astrbot_plugin_bdon.bdon.numeric")
progression_mod = importlib.import_module("astrbot_plugin_bdon.bdon.progression")
save_mod = importlib.import_module("astrbot_plugin_bdon.bdon.save")
search_mod = importlib.import_module("astrbot_plugin_bdon.bdon.search")
constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")


class _AdminEvent(_FakeEvent):
    def __init__(self, text: str, *, admin: bool = True):
        super().__init__(text)
        self.admin = admin

    def is_admin(self) -> bool:
        return self.admin


def test_strict_json_loads_rejects_overflow_exponent() -> None:
    for raw in ('{"x": 1e400}', '{"x": -1e400}', '{"x": 1e308, "y": 1e309}'):
        with pytest.raises(ValueError):
            numeric.strict_json_loads(raw)
    assert numeric.strict_json_loads('{"x": 1.5e3, "i": 3}') == {"x": 1500.0, "i": 3}


def test_save_int_and_progression_tolerate_infinite_values() -> None:
    assert save_mod._int(float("inf")) == 0
    assert save_mod._int(float("-inf")) == 0
    assert save_mod._int(float("nan")) == 0
    assert save_mod._int("1e400") == 0
    summary = save_mod.summary_from_progression(
        {
            "characterExps": {1: float("inf")},
            "highScores": {"1001": "nan"},
            "songProgress": [{"musicId": float("inf"), "difficulty": "expert", "status": "1e400"}],
            "memberCards": [{"masterId": 64, "exp": "1e400", "awake": float("inf"), "rank": "nan"}],
            "supportCards": [{"masterId": 65, "exp": [], "rank": {}}],
            "deck": {
                "memberCardIds": [64, float("inf")],
                "supportCardIds": [float("nan")],
                "leaderMemberCardId": "1e400",
                "name": "deck",
            },
        },
        (),
        (),
    )
    assert summary.character_exps.get(1, 0) == 0
    assert summary.song_progress == {}
    assert summary.member_cards and summary.member_cards[0].exp == 0
    assert summary.support_cards and summary.support_cards[0].exp == 0
    assert summary.deck is not None and summary.deck.member_card_ids[0] == 64


def test_progression_band_rows_tolerate_malformed_masterdata() -> None:
    band = types.SimpleNamespace(id=1, name="Band", color="#fff")
    card = types.SimpleNamespace(id=64, band_id=1)
    dataset = types.SimpleNamespace(
        bands={1: band},
        cards=[card],
        supports=[],
        songs=[],
        band_ranks=[],
        band_high_score_ratings=[],
        total_high_score_ratings=[],
        arena_rank_names={},
        arena_rank_lp={},
    )
    summary = save_mod.SaveSummary(
        character_exps={},
        character_ranks={},
        song_progress={},
        member_cards=[save_mod.OwnedCard(master_id=64, exp=100, awake=1, rank=1)],
    )
    tables = {
        "MasterMemberCard": [
            {
                "_id": 64,
                "_memberCardLevelGroup": [1],
                "_memberCardAwakeGroup": "bad",
                "_memberCardRankGroup": {},
                "_performancePowerMax": "abc",
                "_technicPowerMax": [1],
                "_visualPowerMax": "nan",
            }
        ],
        "MasterMemberCardLevel": [
            {"_group": [1], "_level": [], "_exp": "nan", "_performanceRate": [1]},
            {"_group": 1, "_level": "1", "_exp": "nan", "_performanceRate": "1000"},
        ],
        "MasterMemberCardAwake": [{"_group": "x", "_awakeCount": [], "_performanceRate": "bad"}],
        "MasterMemberCardRank": [{"_group": 1, "_rank": [], "_performanceRate": {}}],
    }
    rows = progression_mod.build_band_rows(
        dataset, summary, lambda _region, table: tables.get(table, []), "tw"
    )
    assert len(rows) == 1 and rows[0]["id"] == 1 and isinstance(rows[0]["rating"], int)


def test_dataset_builder_skips_malformed_ranking_and_story_rows() -> None:
    builder = models_mod.DatasetBuilder(
        constants.REGIONS["tw"], "https://assets.invalid", "traditional"
    )
    tables = {
        "MasterText": [{"_id": "n", "_simplifiedChinese": "青铜"}],
        "MasterArenaRank": [
            {"_bandId": [1], "_rank": "x", "_division": {}, "_nameTextId": [], "_lp": "nan"},
            {"_bandId": 1, "_rank": 1, "_division": 1, "_nameTextId": "n", "_lp": "250"},
        ],
        "MasterLiveBandHighScoreRating": [
            {"_bandId": [], "_grade": {}, "_step": [], "_rating": "1e400"},
            {"_bandId": 1, "_grade": 0, "_step": 1, "_rating": 1000},
        ],
        "MasterLiveTotalHighScoreRating": [
            {"_grade": {}, "_step": [], "_rating": "1e400"},
            {"_grade": 0, "_step": 2, "_rating": 2000},
        ],
        "MasterStoryChapter": [
            {"_id": [], "_nameTextId": {}, "_bandId": []},
            {"_id": 1, "_nameTextId": "ch", "_descriptionTextId": "", "_bandId": 1},
        ],
        "MasterStoryEpisode": [
            {"_id": [], "_chapterId": 1, "_episodeNumber": [], "_advId": {}, "_eventPoint": "inf"},
            {"_id": 101, "_chapterId": 1, "_episodeNumber": 2, "_advId": 0, "_eventPoint": 10},
        ],
    }
    dataset = builder.build(tables)
    assert dataset.arena_rank_lp == {(1, 1, 1): 250}
    assert (1, 0, 1, 1000) in dataset.band_high_score_ratings
    assert all(row[0] == 1 and row[3] == 1000 for row in dataset.band_high_score_ratings)
    assert (0, 2, 2000) in dataset.total_high_score_ratings
    assert all(len(row) == 3 for row in dataset.total_high_score_ratings)
    assert len(dataset.story_chapters) == 1
    assert [ep.episode_number for ep in dataset.story_chapters[0].episodes] == [2]


def test_asset_url_rejects_multicast_and_site_local_literals() -> None:
    blocked = [
        "https://224.0.0.1/x",
        "https://[ff02::1]/x",
        "https://[fec0::1]/x",
        "https://[::ffff:224.0.0.1]/x",
    ]
    for url in blocked:
        assert not assets_mod.is_public_http_url(url), url
    assert assets_mod.is_public_http_url("https://[2606:4700:4700::1111]/x")
    assert assets_mod.is_public_http_url("https://8.8.8.8/x")


def test_gacha_stats_tolerate_infinite_saved_values(tmp_path: Path) -> None:
    stats = gacha_mod.GachaStats.from_dict(
        {
            "pulls": float("inf"),
            "counts": {"member:4": "1e400", "x": float("nan")},
            "pickups": "nan",
            "updated": "inf",
        }
    )
    assert stats.pulls == 0 and stats.pickups == 0 and stats.updated == 0.0
    assert all(value == 0 for value in stats.counts.values())
    path = tmp_path / "gacha.json"
    path.write_text(
        '{"users":{"u":{"1":{"pulls":1e400,"counts":{"member:4":1e400},"pickups":1e400,"updated":1e400}}}}',
        encoding="utf-8",
    )
    store = gacha_mod.GachaStateStore(path)
    loaded = asyncio.run(store.stats("u", 1))
    assert loaded.pulls == 0 and loaded.pickups == 0


def test_binding_link_result_falls_back_when_event_send_fails(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path)
    delivered: list[tuple[str, object]] = []

    async def proactive(origin, result):
        delivered.append((origin, result))

    plugin.context = types.SimpleNamespace(send_message=proactive)
    monkeypatch.setattr(plugin, "_binding_link_is_current", lambda *args: True)

    class FailSendEvent:
        def plain_result(self, text):
            return ("plain", text)

        async def send(self, _result):
            raise RuntimeError("transport down")

    asyncio.run(
        plugin._send_binding_link_result(
            None, FailSendEvent(), None, None, "origin", 1, "绑定结果"
        )
    )
    assert delivered == [("origin", ("plain", "绑定结果"))]


def test_ranking_sync_handles_non_finite_upserted(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path)

    async def get_dataset(*_args, **_kwargs):
        return types.SimpleNamespace(items_for=lambda _kind: [])

    plugin.manager = types.SimpleNamespace(get_dataset=get_dataset)
    monkeypatch.setattr(
        plugin_main,
        "build_ranking_events",
        lambda _events: ([{"eventId": 1}], 0),
    )
    cases = [
        (float("inf"), "已提交"),
        (float("nan"), "已提交"),
        ("bad", "已提交"),
        (2, "2 个已写入"),
        (0, "0 个已写入"),
    ]
    for value, expected in cases:
        cloud = types.SimpleNamespace(
            sync_ranking_events=AsyncMock(return_value={"upserted": value})
        )
        monkeypatch.setattr(plugin, "_get_cloud_client", lambda c=cloud: c)
        out = asyncio.run(
            _collect(plugin._handle_ranking_sync(_AdminEvent("同步榜线"), "tw", ""))
        )
        assert out and expected in out[0][1], (value, out)


def test_ranking_parsers_cap_rows_cards_and_strings() -> None:
    cap = plugin_main.MAX_RANKS
    players = {"players": [{"score": i} for i in range(5000)]}
    song_rows = plugin_main._parse_song_ranking_rows(players)
    assert len(song_rows) <= cap * 10
    assert song_rows[0]["score"] == 999
    text = plugin_main._format_song_score_ranking("tw", "T", players)
    assert len(text.splitlines()) <= cap + 5

    arena = {"ranking": [{"rank": str(i + 1), "point": str(100000 - i)} for i in range(5000)]}
    arena_rows = plugin_main._parse_arena_ranking_rows(arena)
    assert len(arena_rows) <= cap
    arena_text = plugin_main._format_arena_ranking("tw", "T", arena)
    assert len(arena_text.splitlines()) <= cap + 10

    huge_cards = [{"slot": i, "memberCard": {"cardId": i}} for i in range(5000)]
    ranking = []
    for i in range(300):
        profile = {
            "profileId": "21119987976" if i == 2 else f"2111998{i:04d}",
            "name": "名" * 500,
            "favoriteMemberCard": {"cardId": 1},
            "rankExp": "100",
        }
        row = {
            "rank": i + 1,
            "point": 100000 - i,
            "profile": profile,
            "deck": {"name": "d" * 500, "totalPower": 100, "cards": huge_cards if i == 2 else []},
        }
        if i == 2:
            row["isSelf"] = True
        ranking.append(row)
    parsed = plugin_main._parse_personal_ranking_response(
        {
            "rank": 3,
            "point": 99998,
            "maxRank": 1000,
            "windowStart": 1,
            "windowEnd": 1000,
            "profileId": "21119987976",
            "observedAt": 123,
            "ranking": ranking,
        },
        "tw", 2, 1, "21119987976",
    )
    rows = parsed["rows"]
    assert len(rows) <= cap
    assert all(
        len(row["name"]) <= 64 and len(row["deck_name"]) <= 64 and len(row["profile_id"]) <= 128
        for row in rows
    )
    self_row = next(row for row in rows if row["is_self"])
    assert len(self_row["deck_card_ids"]) <= 5


def test_resolution_and_bpm_work_run_off_event_loop(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path)
    main_tid = threading.get_ident()
    seen: list[int] = []

    def fake_resolve(items, query, **kwargs):
        seen.append(threading.get_ident())
        time.sleep(0.08)
        return search_mod.Resolved(mode="list", query=query, items=[], total=0)

    monkeypatch.setattr(plugin_main, "resolve", fake_resolve)
    dataset = types.SimpleNamespace(
        items_for=lambda kind: [types.SimpleNamespace(id=1, display_id=1, title_for_search="x")]
        if kind == "song"
        else []
    )

    async def run_search():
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
                plugin._handle_public_search(
                    _FakeEvent("查歌 x"), "tw", "simplified", "", dataset, "song", "x"
                )
            )
        finally:
            stop = True
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return out, ticks

    out, ticks = asyncio.run(run_search())
    assert out and seen and seen[0] != main_tid and ticks >= 2

    seen.clear()

    async def fake_music_data(*_args, **_kwargs):
        return {"musics": []}

    monkeypatch.setattr(plugin_main, "load_music_data", fake_music_data)

    def fake_bpm(_data):
        seen.append(threading.get_ident())
        return {1: (120.0, 120.0, 120.0)}

    monkeypatch.setattr(plugin, "_bpm_by_song_id", fake_bpm)
    song = types.SimpleNamespace(id=1)
    attached = asyncio.run(plugin._attach_song_bpm("tw", [song]))
    assert attached and song.bpm == 120.0 and seen and seen[-1] != main_tid


def test_alias_commands_report_save_errors_without_losing_state(
    monkeypatch, tmp_path: Path
) -> None:
    try:
        plugin = _plugin(monkeypatch, tmp_path)
        store = plugin.alias_store
        assert store.add_alias("song", 100101, "旧别名")
        ok, _reason, pending_id = store.submit_pending("song", 100101, "迷星叫", "待审核", "u")
        assert ok
        aliases_mod.clear_cache()
        song = types.SimpleNamespace(
            id=100101,
            display_id=101,
            title="迷星叫",
            title_for_search="迷星叫",
            search_text="迷星叫",
            difficulties=[],
        )
        dataset = types.SimpleNamespace(
            items_for=lambda kind: [song] if kind == "song" else [],
            characters={},
            songs=[song],
        )

        def fail_save(_state):
            raise OSError("disk full")

        store._save = fail_save  # type: ignore[method-assign]

        async def run(cmd: str, args: str, *, admin: bool) -> str:
            out = await _collect(
                plugin._handle_catalog_extension(
                    _AdminEvent(f"{cmd} {args}", admin=admin),
                    "tw", "simplified", "", dataset, "aliases", cmd, args,
                )
            )
            return out[0][1] if out else ""

        async def scenario() -> None:
            assert "别名保存失败" in await run("添加歌曲别名", "迷星叫 新别名", admin=True)
            assert "别名保存失败" in await run("添加歌曲别名", "迷星叫 投稿别名", admin=False)
            assert "别名保存失败" in await run("删除歌曲别名", "迷星叫 旧别名", admin=True)
            assert "别名保存失败" in await run("拒绝别名", str(pending_id), admin=True)
            assert "别名保存失败" in await run("同意别名", str(pending_id), admin=True)

        asyncio.run(scenario())
        assert store.get_song_aliases(100101) == ("旧别名",)
        assert len(store.list_pending()) == 1
    finally:
        aliases_mod.set_community_store(None)
        aliases_mod.clear_cache()


def test_deck_history_record_keeps_memory_after_save_failure(tmp_path: Path) -> None:
    store = deck_history_mod.DeckHistoryStore(tmp_path / "recent.json")
    asyncio.run(store.record("scope", "tw", "job-1"))
    original_save = store._save_sync

    def fail_save():
        raise OSError("disk full")

    store._save_sync = fail_save  # type: ignore[method-assign]
    with pytest.raises(OSError):
        asyncio.run(store.record("scope", "tw", "job-2"))
    assert asyncio.run(store.latest("scope", "tw")) == ("tw", "job-1")
    reopened = deck_history_mod.DeckHistoryStore(tmp_path / "recent.json")
    assert asyncio.run(reopened.latest("scope", "tw")) == ("tw", "job-1")
    store._save_sync = original_save  # type: ignore[method-assign]
    asyncio.run(store.record("scope", "tw", "job-3"))
    assert asyncio.run(store.latest("scope", "tw")) == ("tw", "job-3")
