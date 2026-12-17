"""Tests for Steps 3 & 4: community aliases, catalog extensions, box, circle, trend, mining, efficiency, and Jinja templates."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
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
    api.logger = logging.getLogger("test.bdon.steps34")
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
aliases_mod = importlib.import_module("astrbot_plugin_bdon.bdon.aliases")
catalog_pages = importlib.import_module("astrbot_plugin_bdon.bdon.catalog_pages")
help_mod = importlib.import_module("astrbot_plugin_bdon.bdon.help")
render_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")
search_mod = importlib.import_module("astrbot_plugin_bdon.bdon.search")


def _sample_dataset() -> Any:
    char1 = SimpleNamespace(
        id=1, name="高松灯", short_name="灯", band_id=1, band_name="MyGO!!!!!",
        color="#77BBDD", face_url="https://example.invalid/face1.webp", face_fallback="",
        search_names="tomori", is_non_playable=False, display_order=1,
        birthday_month=11, birthday_day=22, part="Vo.", voice_actor="羊宫妃那",
        catch_copy="迷失也没关系", bio="MyGO!!!!!主唱", blood_type="A", height="155cm",
        constellation="射手座", school="羽丘", school_class="1-A", favorite_food="团子", hobby="收集石头",
    )
    diff_ex = SimpleNamespace(key="expert", label="EX", color="#f43f5e", level=28, display_level="28", notes=800, chart_key="0001/0001_04")
    song1 = SimpleNamespace(
        id=100101, display_id=101, title="迷星叫", title_for_search="迷星叫", title_ja="迷星叫",
        band_id=1, band_name="MyGO!!!!!", band_color="#3388BB",
        jacket_url="https://example.invalid/j1.webp", jacket_fallback="",
        difficulties=[diff_ex], categories=["原创"], tags=[],
        score_ranks=[SimpleNamespace(label="S", required=500000, battle=0, reward="星石 ×50")],
        combo_tiers_by_diff={"expert": [SimpleNamespace(label="全连", combo=800, reward="星石 ×50", difficulty="expert", difficulty_label="EX")]},
    )
    card1 = SimpleNamespace(
        id=11001, display_id=101, title="迷茫的日常", title_for_search="迷茫的日常",
        character_id=1, character_name="高松灯", band_name="MyGO!!!!!",
        rarity=4, rarity_label="SSR", rarity_color="#f59e0b", rarity_icon="",
        type_label="Powerful", type_icon="", frame_icon="",
        thumb_url="", thumb_fallback="", art_url="", art_fallback="", total_power=32000, search_text="高松灯",
    )
    sup1 = SimpleNamespace(
        id=21001, display_id=101, title="排练室之后", name="高松灯", title_for_search="排练室之后",
        band_name="MyGO!!!!!", rarity=4, rarity_label="SSR", rarity_color="#f59e0b", rarity_icon="",
        type_label="Powerful", type_icon="", frame_icon="",
        thumb_url="", thumb_fallback="", art_url="", art_fallback="", total_power=18000, search_text="高松灯",
    )
    ev1 = SimpleNamespace(
        id=10, name="春日的迷宫", start_dt=datetime(2026, 12, 10, tzinfo=timezone.utc),
        period_label="12/10 ~ 12/20", status_at=lambda _now: "ongoing", days_label_at=lambda _now: "剩余 3 天",
    )
    gacha1 = SimpleNamespace(
        id=20, name="星光招募", start_dt=datetime(2026, 12, 10, tzinfo=timezone.utc),
        period_label="12/10 ~ 12/20", status_at=lambda _now: "ongoing", days_label_at=lambda _now: "剩余 3 天",
    )
    return SimpleNamespace(
        bands={1: SimpleNamespace(id=1, name="MyGO!!!!!", color="#3388BB")},
        characters={1: char1},
        songs=[song1],
        cards=[card1],
        supports=[sup1],
        events=[ev1],
        gachas=[gacha1],
    )


def test_community_aliases_workflow_and_live_search(tmp_path: Path) -> None:
    store = aliases_mod.CommunityAliasStore(tmp_path / "aliases.json")
    aliases_mod.set_community_store(store)
    try:
        ok, _msg, pid = store.submit_pending("song", 100101, "迷星叫", "小灯战歌", "10001")
        assert ok and pid == 1
        assert len(store.list_pending()) == 1
        approved = store.approve_pending(1)
        assert approved is not None and approved["alias"] == "小灯战歌"
        assert "小灯战歌" in aliases_mod.song_aliases(100101)

        song_item = SimpleNamespace(id=100101, display_id=101, title_for_search="迷星叫", search_text="", difficulties=[1])
        # Simulate Song class name check in extra_search_terms
        Song = type("Song", (), {"id": 100101, "display_id": 101, "title_for_search": "迷星叫", "search_text": ""})
        res = search_mod.resolve([Song()], "小灯战歌", kind="song", public=True)
        assert res.mode == "detail" and res.item.id == 100101
    finally:
        aliases_mod.set_community_store(None)


def test_all_new_templates_render_with_real_jinja_env() -> None:
    dataset = _sample_dataset()
    summary = SimpleNamespace(
        character_ranks={1: 15},
        member_cards=[SimpleNamespace(card_id=11001, level=60, skill_level=5, awake=True, rank=5)],
        support_cards=[],
        song_progress={(100101, "expert"): 1},
        high_scores={100101: 420000},
    )

    class _FakeManager:
        def read_table(self, _region: str, name: str):
            tables = {
                "MasterText": [
                    {"_id": "bi_1", "_simplifiedChinese": "MyGO 的吉他"},
                    {"_id": "bi_d1", "_simplifiedChinese": "演出得分 +{0}"},
                    {"_id": "dg_1", "_simplifiedChinese": "一生乐队"},
                    {"_id": "dg_d1", "_simplifiedChinese": "角色 Rank 5 达成"},
                    {"_id": "ex_1", "_simplifiedChinese": "常规兑换所"},
                    {"_id": "it_1", "_simplifiedChinese": "练习券"},
                    {"_id": "av_1", "_simplifiedChinese": "灯 Solo Ver."},
                ],
                "MasterBandItem": [{"_id": 1, "_bandId": 1, "_nameTextId": "bi_1", "_descriptionTextId": "bi_d1", "_displayOrder": 1}],
                "MasterBandItemLevel": [{"_bandItemId": 1, "_level": 5}],
                "MasterBandItemSkillEffect": [{"_bandItemId": 1, "_level": 1, "_effectValue": 2.0}, {"_bandItemId": 1, "_level": 5, "_effectValue": 10.0}],
                "MasterDegree": [{"_id": 1, "_nameTextId": "dg_1", "_descriptionTextId": "dg_d1", "_characterIds": [1], "_degreeType": 1, "_orderNum": 1}],
                "MasterExchange": [{"_id": 1, "_nameTextId": "ex_1", "_paymentResourceType": 1, "_paymentResourceId": 1, "_startAt": "2026-12-01", "_endAt": "2026-12-31"}],
                "MasterExchangeProduct": [{"_id": 1, "_exchangeId": 1, "_resourceType": 1, "_resourceId": 1, "_resourceCount": 5, "_paymentResourceCount": 100, "_limitCount": 3, "_resetType": 2}],
                "MasterItem": [{"_id": 1, "_nameTextId": "it_1", "_descriptionTextId": ""}],
                "MasterLiveMusicAnotherVocal": [{"_id": 1, "_liveMusicId": 100101, "_nameTextId": "av_1", "_characterIds": [1]}],
            }
            return tables.get(name, [])

    mgr = _FakeManager()
    anvo = catalog_pages.extract_another_vocals(mgr, "tw", "simplified", 100101, dataset)
    assert len(anvo) == 1 and anvo[0]["label"] == "灯 Solo Ver."

    renderer = render_mod.PageRenderer(ROOT / "bdon" / "templates", None)
    base_ctx = {
        "page_title": "Test", "page_width": 1080, "accent": "#0072C2",
        "region": SimpleNamespace(label="繁中服"), "script": SimpleNamespace(label="简体"),
        "region_prefix": "", "dt": "2026-12-17", "footer_text": "test",
    }

    cases = [
        ("card_box.html", {**base_ctx, "box": catalog_pages.build_card_box_context(dataset, summary, "全部")}),
        ("character_detail.html", {**base_ctx, "detail": catalog_pages.build_character_detail_context(dataset, dataset.characters[1], summary=summary, aliases=["Tomori"])}),
        ("birthday.html", {**base_ctx, "bday": catalog_pages.build_birthday_context("tw", dataset)}),
        ("schedule.html", {**base_ctx, "sched": catalog_pages.build_schedule_context("tw", dataset)}),
        ("band_items.html", {**base_ctx, "bi": catalog_pages.build_band_items_context(mgr, "tw", "simplified", dataset, "")}),
        ("exchange_list.html", {**base_ctx, "ex": catalog_pages.build_exchange_context(mgr, "tw", "simplified", "")}),
        ("degree_list.html", {**base_ctx, "deg": catalog_pages.build_degree_context(mgr, "tw", "simplified", dataset, "")}),
        ("circle.html", {**base_ctx, "club": catalog_pages.build_circle_context("tw", {"circle": {"detail": {"id": "77", "name": "MyGO粉丝社", "memberCount": 20, "weeklyTotalPoint": 10000, "totalPoint": 90000, "currentRank": 5}, "circleRanking": 5, "players": [{"playerId": "p1", "auth": 3, "weeklyTotalPoint": 2000, "profile": {"name": "Lamp"}}]}}, "77")}),
        ("arena_deck_trend.html", {**base_ctx, "trend": catalog_pages.build_arena_deck_trend_context("tw", 2, dataset.songs[0], dataset, {"leaders": [{"memberCardId": "11001"}], "members": [], "supports": [{"supportCardId": "21001"}]})}),
        ("reward_mining.html", {**base_ctx, "mining": catalog_pages.build_reward_mining_context(dataset, summary)}),
        ("song_efficiency.html", {**base_ctx, "eff": catalog_pages.build_song_efficiency_context("tw", dataset, [{"music_id": 100101, "title": "迷星叫", "difficulty_label": "EX", "level_label": "28", "duration": 115.0, "note_count": 800, "skill_weight": 0.4, "score_index": 100.0, "efficiency": 75.2, "pt_index": 100.0}])}),
    ]
    for tpl_name, ctx in cases:
        html = renderer.env.get_template(tpl_name).render(**ctx)
        assert "<!doctype html>" in html.lower() and len(html) > 400, tpl_name

    assert help_mod.kinds_without_help() == []
