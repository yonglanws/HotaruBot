"""Deck command/UX regressions aligned with the MoeNotes deck workspace."""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
import types
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.event" in sys.modules:
        return

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon.deckux")
    api.AstrBotConfig = dict
    event_module = types.ModuleType("astrbot.api.event")

    class AstrMessageEvent:
        pass

    class _Filter:
        def regex(self, pattern):
            def decorator(function):
                function.__regex_pattern__ = pattern
                return function

            return decorator

    event_module.AstrMessageEvent = AstrMessageEvent
    event_module.filter = _Filter()

    star_module = types.ModuleType("astrbot.api.star")

    class Star:
        def __init__(self, context, config=None):
            self.context = context

        async def html_render(self, tmpl, data, return_url=True, options=None, umo=None):
            return str(ROOT / "tests" / "output" / "mock-html-render.png")

    class Context:
        pass

    star_module.Star = Star
    star_module.Context = Context
    sys.modules.update(
        {
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.event": event_module,
            "astrbot.api.star": star_module,
        }
    )


_ensure_astrbot_stubs()

plugin_main = importlib.import_module("astrbot_plugin_bdon.main")
deck_mod = importlib.import_module("astrbot_plugin_bdon.bdon.deck")
renderer_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")


def _catalog() -> dict[str, Any]:
    return deck_mod.index_catalog(
        {
            "events": [
                {
                    "id": 4,
                    "itemId": 71,
                    "startAt": "2020/01/01 00:00:00",
                    "endAt": "2099/01/01 00:00:00",
                }
            ],
            "musics": [
                {
                    "id": 100001,
                    "difficulties": ["easy", "normal", "hard", "expert"],
                    "title": {"zh-Hans": "迷星叫"},
                    "phonetic": {"zh-Hans": "mayoiuta"},
                    "jacket": "jacket_100001",
                    "bandIds": [1],
                    "hasLuck": False,
                },
                {
                    "id": 100109,
                    "difficulties": ["expert"],
                    "title": {"zh-Hans": "春日影"},
                    "phonetic": {"zh-Hans": "haruhikage"},
                    "jacket": "jacket_100109",
                    "bandIds": [1],
                    "hasLuck": True,
                },
            ],
            "challengeMusics": [{"id": 1, "eventId": 4, "musicId": 100109}],
            "memberCards": [
                {"id": 64 + i, "characterId": 10 + i, "cardType": 1, "rarity": 4}
                for i in range(5)
            ],
            "supportCards": [{"id": 51, "characterIds": [10]}],
            "characters": [
                {"id": 10 + i, "name": {"zh-Hans": f"角色{i}"}, "color": "#77BBDD"}
                for i in range(5)
            ],
            "bands": [{"id": 1, "name": {"zh-Hans": "MyGO!!!!!"}, "mainColor": "#3388BB"}],
        }
    )


def test_goal_and_venue_are_order_independent() -> None:
    catalog = _catalog()
    for args in ("当前 迷星叫 ex pt 撃奏", "当前 迷星叫 ex 撃奏 pt", "当前 迷星叫 ex 活动pt 激奏"):
        parsed = deck_mod.parse_deck_args(args, catalog, "tw")
        assert parsed["goal"]["kind"] == "battle"
        assert parsed["goal"]["metric"] == "eventPoints"
        assert parsed["eventId"] == 4
        assert parsed["label"] == "激奏 · 活动PT"


def test_new_goal_venue_combinations_and_aliases() -> None:
    catalog = _catalog()

    parsed = deck_mod.parse_deck_args("当前 迷星叫 ex 跳过 徽章", catalog, "tw")
    assert parsed["goal"]["kind"] == "skip"
    assert parsed["goal"]["metric"] == "eventItems"

    parsed = deck_mod.parse_deck_args("当前 迷星叫 ex 跳过 pt", catalog, "tw")
    assert parsed["goal"]["kind"] == "eventPointsSkip"
    assert parsed["label"] == "活动 PT Skip"

    parsed = deck_mod.parse_deck_args("当前 100109 ex 挑战 活动pt 消耗800", catalog, "tw")
    assert parsed["goal"]["kind"] == "challenge"
    assert parsed["goal"]["metric"] == "eventPoints"
    assert parsed["goal"]["consumption"] == 800
    assert parsed["goal"]["challengeMusicId"] == 1

    parsed = deck_mod.parse_deck_args("当前 100109 ex 挑战跳过 cp800", catalog, "tw")
    assert parsed["goal"]["kind"] == "challengeSkip"
    assert parsed["goal"]["consumption"] == 800

    parsed = deck_mod.parse_deck_args("当前 迷星叫 ex 单人 cp", catalog, "tw")
    assert parsed["goal"]["kind"] == "mission"
    assert parsed["goal"]["metric"] == "challengePoints"

    with pytest.raises(deck_mod.DeckUsageError, match="场地冲突"):
        deck_mod.parse_deck_args("迷星叫 ex 撃奏 跳过", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError, match="只比较分数"):
        deck_mod.parse_deck_args("对比 迷星叫 春日影 撃奏 pt", catalog, "tw")


def test_play_conditions_and_timing() -> None:
    catalog = _catalog()
    parsed = deck_mod.parse_deck_args(
        "迷星叫 ex 得分 最高 最佳时序 帧率60 great5% 每10miss", catalog, "tw"
    )
    assert parsed["goal"]["kind"] == "score"
    assert parsed["goal"]["aggregation"] == "maximum"
    play = parsed["goal"]["play"]
    assert play["cumulativeTiming"] == "best"
    assert play["frameRate"] == 60
    assert play["greatFraction"] == 0.05
    assert "justFraction" not in play
    assert play["missEvery"] == 10

    with pytest.raises(deck_mod.DeckUsageError, match="配合「最高」"):
        deck_mod.parse_deck_args("迷星叫 ex 得分 最佳时序", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError, match="最多 120 秒"):
        deck_mod.parse_deck_args("迷星叫 ex 不限", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError, match="1–120 秒"):
        deck_mod.parse_deck_args("迷星叫 ex 150s", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError, match="0–100"):
        deck_mod.parse_deck_args("迷星叫 ex great120", catalog, "tw")


def test_play_judgment_sum_and_venue_rules_validate_locally() -> None:
    catalog = _catalog()
    with pytest.raises(deck_mod.DeckUsageError, match="不能超过 100%"):
        deck_mod.parse_deck_args("迷星叫 ex 得分 great90 good90", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError, match="只支持 great 与 just"):
        deck_mod.parse_deck_args("当前 迷星叫 ex 激奏 活动pt great90 good10", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError, match="Just 判定仅适用"):
        deck_mod.parse_deck_args("迷星叫 ex 得分 great5 just95", catalog, "tw")
    with pytest.raises(deck_mod.DeckUsageError, match="不能超过 100%"):
        deck_mod.parse_deck_args("当前 迷星叫 ex 激奏 活动pt great10 just95", catalog, "tw")
    parsed = deck_mod.parse_deck_args(
        "当前 迷星叫 ex 激奏 活动pt great5 just95", catalog, "tw"
    )
    assert parsed["goal"]["kind"] == "battle"
    assert parsed["goal"]["play"]["greatFraction"] == 0.05
    assert parsed["goal"]["play"]["justFraction"] == 0.95
    implicit = deck_mod.parse_deck_args("当前 迷星叫 ex 激奏 活动pt great5", catalog, "tw")
    assert implicit["goal"]["play"]["justFraction"] == 0.95


def _rich_payload() -> dict[str, Any]:
    return {
        "id": "job-rich",
        "region": "tw",
        "eventId": 4,
        "songId": 100001,
        "difficulty": "expert",
        "goal": {"kind": "eventPoints", "consumption": 3, "aggregation": "expected"},
        "status": "done",
        "result": {
            "status": "ok",
            "attribution": deck_mod.DECK_ATTRIBUTION,
            "engine": {"commit": "cafebabe"},
            "dataset": {"sha256": "1234567890ab"},
            "result": {
                "proven": False,
                "exitReason": "timeLimit",
                "elapsedMs": 30012,
                "aggregation": "expected",
                "goalKind": "freeLive",
                "metric": {"kind": "eventPoints"},
                "lowerBound": 28,
                "upperBound": 33,
                "play": {"judged": 1000, "misses": 5, "greatFraction": 0.05},
                "coverage": {"covered": 2, "total": 2, "proven": 2},
                "account": {"coversAllOwnedCards": False},
                "levels": [[{"kind": "eventPoints", "weight": 2}, {"kind": "challengePoints", "weight": 35}]],
                "teams": [
                    {
                        "rank": 1,
                        "rankCertified": False,
                        "power": 57447,
                        "score": 234665,
                        "payoff": 31,
                        "payoffInterval": {"lower": 30, "upper": 32},
                        "bonusPercent": 110,
                        "leader": {"member": 64},
                        "layout": {
                            "members": [64, 65, 66, 67, 68],
                            "snaps": [51, None, None, None, None],
                        },
                        "orders": {
                            "count": 120,
                            "min": {"score": 220000, "order": [64, 65, 66, 67, 68]},
                            "median": {"score": 230000, "order": [65, 64, 66, 67, 68]},
                            "max": {"score": 240000, "order": [68, 67, 66, 65, 64]},
                        },
                        "levels": [{"value": 31, "terms": [31, 2]}],
                    },
                    {
                        "rank": 2,
                        "rankCertified": False,
                        "power": 56000,
                        "score": 220000,
                        "payoff": 29,
                        "bonusPercent": 100,
                        "leader": {"member": 65},
                        "layout": {
                            "members": [65, 64, 66, 67, 68],
                            "snaps": [51, None, None, None, None],
                        },
                    },
                ],
            },
        },
    }


def test_build_deck_view_surfaces_proof_bounds_orders_and_changes() -> None:
    view = deck_mod.build_deck_view(_rich_payload(), _catalog())
    assert view["valueLabel"] == "每局期望 PT"
    assert view["proven"] is False
    assert "未证明" in view["proofBadge"]
    assert "当前最好 28" in view["boundsText"] and "最优不超过 33" in view["boundsText"]
    assert view["gapText"] == "差距 17.86%"
    assert "1000 个判定音符" in view["playSummary"]
    assert "Great 5%" in view["playNote"]
    assert "排序依据" in view["rewardFormula"]
    assert view["top"]["intervalText"] == "30 – 32"
    assert view["top"]["rankBadge"] == "候选#1"
    assert [row["label"] for row in view["top"]["orderRows"]] == ["最低", "中位", "最高"]
    assert "角色4" in view["top"]["orderRows"][2]["orderText"]
    assert view["others"][0]["changedText"] == "与第 1 名有 2 处不同"
    assert view["top"]["rewardBreakdownText"] == "构成：PT 31 · CP 2"

    text = deck_mod.format_deck_text(view)
    assert "边界：当前最好 28" in text
    assert "技能发动顺序" in text
    assert "与第 1 名有 2 处不同" in text
    assert "指定演奏" in text

    env = renderer_mod.build_environment(ROOT / "bdon" / "templates")
    html = env.get_template("deck_result.html").render(**view)
    for expected in ("当前最好 28", "候选#1", "技能发动顺序", "与第 1 名有 2 处不同", "指定演奏"):
        assert expected in html


def test_deck_guide_command_works_without_cloud() -> None:
    class _FakeEvent:
        text = "组卡说明"
        stopped = False
        unified_msg_origin = "qq:FriendMessage:u-1"

        def get_platform_id(self):
            return "fixture-adapter"

        def get_self_id(self):
            return "fixture-bot"

        def get_group_id(self):
            return ""

        def is_private_chat(self):
            return True

        def get_message_str(self):
            return self.text

        def get_platform_name(self):
            return "qq"

        def get_sender_id(self):
            return "u-1"

        def stop_event(self):
            self.stopped = True

        def plain_result(self, text):
            return ("plain", text)

        def image_result(self, path):
            return ("image", path)

    plugin = plugin_main.BdonPlugin(context=types.SimpleNamespace(), config={"auto_sync": False})
    results = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent())))
    assert results and results[0][0] == "plain"
    body = results[0][1]
    assert "【组卡说明】" in body
    assert "已证明最优" in body and "当前最优（未证明）" in body
    assert "最佳时序" in body and "跳过 徽章" in body


async def _collect(gen):
    return [item async for item in gen]
