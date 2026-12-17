"""Tests for Step 2: deck parser hardening, gacha batches & rates, search filters, /实效."""

from __future__ import annotations

from datetime import datetime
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
    api.logger = logging.getLogger("test.bdon.step2")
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
deck_mod = importlib.import_module("astrbot_plugin_bdon.bdon.deck")
gacha_mod = importlib.import_module("astrbot_plugin_bdon.bdon.gacha")
search_mod = importlib.import_module("astrbot_plugin_bdon.bdon.search")
chart_mod = importlib.import_module("astrbot_plugin_bdon.bdon.chart")
chart_stats_mod = importlib.import_module("astrbot_plugin_bdon.bdon.chart_stats")
models_mod = importlib.import_module("astrbot_plugin_bdon.bdon.models")


def _sample_catalog() -> dict[str, Any]:
    return deck_mod.index_catalog({
        "events": [{"id": 10, "name": {"zh-Hans": "Event 10"}, "startAt": "2026-10-01T00:00:00Z", "endAt": "2026-10-10T00:00:00Z"}],
        "musics": [
            {
                "id": 100101,
                "title": {"zh-Hans": "迷星叫"},
                "difficulties": ["easy", "normal", "hard", "expert"],
                "bandIds": [1],
            }
        ],
        "bands": [{"id": 1, "name": {"zh-Hans": "MyGO!!!!!"}, "mainColor": "#3388BB"}],
        "memberCards": [{"id": 11001, "name": {"zh-Hans": "高松灯"}}],
        "supportCards": [],
        "challengeMusics": [],
    })


def test_deck_parser_owned_max_and_strict_validation() -> None:
    catalog = _sample_catalog()
    parsed = deck_mod.parse_deck_args("迷星叫 ex 得分 顶配", catalog, "tw")
    assert parsed["goal"]["rosterPreset"] == "ownedMax"

    with pytest.raises(deck_mod.DeckUsageError):
        deck_mod.parse_deck_args("迷星叫 加成15", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError):
        deck_mod.parse_deck_args("迷星叫 名次8", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError):
        deck_mod.parse_deck_args("迷星叫 消耗500 挑战", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError):
        deck_mod.parse_deck_args("迷星叫 great105", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError):
        deck_mod.parse_deck_args("迷星叫 roster=invalid", catalog, "tw")


def test_deck_text_completed_status_behind_and_compare() -> None:
    catalog = _sample_catalog()
    envelope = {
        "region": "tw",
        "eventId": 0,
        "songId": 100101,
        "difficulty": "expert",
        "goal": {"kind": "score", "rosterPreset": "ownedMax"},
        "result": {
            "result": {
                "proven": False,
                "exitReason": "timeLimit",
                "elapsedMs": 30000,
                "goalKind": "freeLive",
                "metric": {"kind": "score"},
                "teams": [
                    {"rank": 1, "power": 250000, "score": 1200000, "members": [11001, 11002, 11003, 11004, 11005], "snaps": []},
                    {"rank": 2, "power": 240000, "score": 1100000, "members": [11001, 11002, 11003, 11004, 11006], "snaps": []},
                ],
            }
        },
    }
    view = deck_mod.build_deck_view(envelope, catalog)
    current = SimpleNamespace(slots=[SimpleNamespace(card_id=11001), SimpleNamespace(card_id=11099)], total_power=210000)
    comp = deck_mod.compare_deck_with_save(view, current, catalog)
    assert comp is not None and comp["changed_count"] == 4
    view["currentDeckCompare"] = comp
    text = deck_mod.format_deck_text(view)
    assert "状态：已完成" in text
    assert "搜索中" not in text
    assert "所持顶配" in text
    assert "差第1" in text
    assert "换入" in text


def test_gacha_batch_draws_and_live_rates() -> None:
    assert gacha_mod.parse_sim_args("15") == ("15", 1)
    assert gacha_mod.parse_sim_args("100") == ("", 100)
    assert gacha_mod.parse_sim_args("星光 200") == ("星光", 200)
    assert gacha_mod.parse_sim_args("五十连") == ("", 50)

    draws = [
        gacha_mod.GachaDraw("card", 101, 1, 4, 300.0, True, card=SimpleNamespace(id=101, display_id=101, title="LampSSR")),
        gacha_mod.GachaDraw("card", 102, 1, 3, 1200.0, False, card=SimpleNamespace(id=102, display_id=102, title="AnonSR")),
        gacha_mod.GachaDraw("card", 103, 1, 2, 8500.0, False, card=SimpleNamespace(id=103, display_id=103, title="SoyoR")),
    ]
    gacha = SimpleNamespace(
        id=55,
        draws=draws,
        ten_guarantee_rarity=3,
        has_ten_guarantee=True,
        pickup_cards=[SimpleNamespace(id=101, title="LampSSR")],
    )
    res = gacha_mod.perform_draw(gacha, 100)
    assert len(res) == 100
    assert sum(1 for r in res if r.guaranteed) == 10
    assert all(r.rarity >= 3 for r in res if r.guaranteed)
    summary = gacha_mod.summarize_batch_draws(res)
    assert summary["batch_ssr"] + summary["batch_sr"] + summary["batch_r"] == 100

    live = gacha_mod.parse_live_gacha_rates(
        gacha,
        {
            "lot": [{"lotId": "1", "probabilityPercent": "3.00"}],
            "prize": [{"prizeId": "9001", "probabilityPercent": "0.50"}],
        },
    )
    assert live is not None and live["lot_count"] == 1


def test_search_multi_token_filters() -> None:
    cards = [
        SimpleNamespace(id=101, title_for_search="灯火", search_text="高松灯 MyGO!!!!! 限定", rarity=4, type_label="Powerful", start_dt=datetime(2025, 6, 1)),
        SimpleNamespace(id=102, title_for_search="笑颜", search_text="千早爱音 MyGO!!!!!", rarity=3, type_label="Pure", start_dt=datetime(2024, 3, 1)),
        SimpleNamespace(id=103, title_for_search="鼓声", search_text="高松灯 MyGO!!!!!", rarity=4, type_label="Cool", start_dt=datetime(2026, 2, 1)),
    ]
    r1 = search_mod.resolve(cards, "4星 powerful 高松灯", kind="card", public=True)
    assert r1.mode == "detail" and r1.item.id == 101
    r2 = search_mod.resolve(cards, "4星 2026", kind="card", public=True)
    assert r2.mode == "detail" and r2.item.id == 103
    r3 = search_mod.resolve(cards, "限定", kind="card", public=True)
    assert r3.mode == "detail" and r3.item.id == 101

    songs = [
        SimpleNamespace(id=100001, display_id=1, title_for_search="迷星叫", search_text="MyGO", categories=["原创"], difficulties=[SimpleNamespace(key="expert", level=28), SimpleNamespace(key="hard", level=21)]),
        SimpleNamespace(id=100002, display_id=2, title_for_search="碧天伴走", search_text="MyGO", categories=["原创"], difficulties=[SimpleNamespace(key="expert", level=25)]),
        SimpleNamespace(id=100003, display_id=3, title_for_search="春日影", search_text="MyGO", categories=["翻唱"], difficulties=[SimpleNamespace(key="expert", level=27)]),
    ]
    rs1 = search_mod.resolve(songs, "ex>=27", kind="song", public=True)
    assert rs1.total == 2 and {s.id for s in rs1.items} == {100001, 100003}
    rs2 = search_mod.resolve(songs, "翻唱", kind="song", public=True)
    assert rs2.mode == "detail" and rs2.item.id == 100003
    assert search_mod.parse_page("迷星叫 p2") == ("迷星叫", 2)


def test_chart_skill_effect_and_arena_unit_rank() -> None:
    eff = chart_stats_mod.compute_chart_skill_effect(
        music_id=100101,
        difficulty_key="expert",
        difficulty_label="EX",
        level_label="28",
        music_data_chart={"noteCount": 1000, "scoreFactors": {"nonSkill": 0.6, "skillNotes": [0.08, 0.08, 0.08, 0.08, 0.08]}},
        average_skill_bonus=1.0,
    )
    assert eff is not None
    assert eff.total_skill_weight == pytest.approx(0.4)
    assert eff.expected_score_index == pytest.approx(100.0)
    txt = chart_stats_mod.format_skill_effect_text("迷星叫", eff)
    assert "E[score]" in txt and "0.600" in txt

    parsed = plugin_main._parse_arena_ranking_args(["42", "1k-1010", "bandId=1"])
    assert (parsed.season_id, parsed.ranking_start, parsed.ranking_end, parsed.band_id if hasattr(parsed, "band_id") else parsed.band_query) == (42, 1000, 1010, "1")
