"""Tests for merged ournotes-cloud queries, progression sync, and Haneoka deck features."""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.event" in sys.modules:
        return
    import logging

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon")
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
constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")
deck_mod = importlib.import_module("astrbot_plugin_bdon.bdon.deck")
save_mod = importlib.import_module("astrbot_plugin_bdon.bdon.save")


class _FakeEvent:
    def __init__(self, text: str, sender: str = "u-1"):
        self.text = text
        self.sender = sender
        self.stopped = False
        self.unified_msg_origin = f"qq:FriendMessage:{sender}"

    def get_platform_id(self) -> str:
        return "fixture-adapter"

    def get_self_id(self) -> str:
        return "fixture-bot"

    def get_group_id(self) -> str:
        return ""

    def is_private_chat(self) -> bool:
        return True

    def get_message_str(self) -> str:
        return self.text

    def get_platform_name(self) -> str:
        return "qq"

    def get_sender_id(self) -> str:
        return self.sender

    def stop_event(self) -> None:
        self.stopped = True

    def plain_result(self, text: str):
        return ("plain", text)

    def image_result(self, path: str):
        return ("image", path)


def _sample_catalog() -> dict[str, Any]:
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
                },
                {
                    "id": 100109,
                    "difficulties": ["expert"],
                    "title": {"zh-Hans": "春日影"},
                    "phonetic": {"zh-Hans": "haruhikage"},
                    "jacket": "jacket_100109",
                    "bandIds": [1],
                },
            ],
            "challengeMusics": [{"id": 1, "eventId": 4, "musicId": 100109}],
            "memberCards": [
                {"id": 64, "characterId": 10},
                {"id": 65, "characterId": 11},
                {"id": 66, "characterId": 12},
                {"id": 67, "characterId": 13},
                {"id": 68, "characterId": 14},
            ],
            "supportCards": [{"id": 51, "characterIds": [10]}],
            "characters": [
                {"id": 10, "name": {"zh-Hans": "高松灯"}, "shortName": {"zh-Hans": "灯"}, "color": "#77BBDD"},
                {"id": 11, "name": {"zh-Hans": "千早爱音"}, "shortName": {"zh-Hans": "爱音"}, "color": "#FF8899"},
                {"id": 12, "name": {"zh-Hans": "要乐奈"}, "shortName": {"zh-Hans": "乐奈"}, "color": "#77DD77"},
                {"id": 13, "name": {"zh-Hans": "长崎爽世"}, "shortName": {"zh-Hans": "爽世"}, "color": "#FFDD88"},
                {"id": 14, "name": {"zh-Hans": "椎名立希"}, "shortName": {"zh-Hans": "立希"}, "color": "#7777AA"},
            ],
            "bands": [{"id": 1, "name": {"zh-Hans": "MyGO!!!!!"}, "mainColor": "#3388BB"}],
        }
    )


def test_command_regex_resolves_without_collisions():
    cases = {
        "查歌 迷星叫": "song",
        "歌曲 迷星叫": "song",
        "活动一览": "event_list",
        "活动列表": "event_list",
        "查名片 21111111111": "profile",
        "查档 21111111111": "profile",
        "名片原图 21111111111 2": "profile_card_raw",
        "资料卡图": "profile_card_raw",
        "查榜 4 1,10,100": "ranking",
        "公告": "announcements",
        "查卡组 4 player1": "event_deck",
        "绑定 21111111111": "bind_save",
        "导入存档": "import_save",
        "组卡 当前 迷星叫 ex pt 加成3": "deck",
        "组卡歌曲 迷星叫": "deck_songs",
        "组卡活动": "deck_events",
        "组卡结果 job-1": "deck_result",
    }
    for text, expected in cases.items():
        match = plugin_main.COMMAND_RE.match(text)
        assert match is not None, f"not matched: {text}"
        cmd = match.group("cmd")
        kind = constants.COMMAND_ALIASES.get(cmd) or constants.COMMAND_ALIASES.get(cmd.lower())
        assert kind == expected, f"{text} -> {kind}, expected {expected}"


def test_deck_args_and_render_html_template():
    catalog = _sample_catalog()
    parsed = deck_mod.parse_deck_args("当前 迷星叫 ex pt 加成3 #64 - #65".replace("- #", "-#"), catalog, "tw", vip_rank=2)
    assert parsed["eventId"] == 4
    assert parsed["songId"] == 100001
    assert parsed["difficulty"] == "expert"
    assert parsed["goal"]["kind"] == "eventPoints"
    assert parsed["goal"]["consumption"] == 3
    assert parsed["goal"]["vipRank"] == 2
    assert parsed["goal"]["includeMembers"] == [64]
    assert parsed["goal"]["excludeMembers"] == [65]

    job_payload = {
        "id": "job-1",
        "region": "tw",
        "eventId": 4,
        "songId": 100001,
        "difficulty": "expert",
        "goal": parsed["goal"],
        "status": "done",
        "result": {
            "status": "ok",
            "attribution": "Team-building algorithm from Haneoka — https://haneoka.org",
            "engine": {"commit": "6de572be31b0"},
            "dataset": {"sha256": "839a7837a6ef"},
            "result": {
                "proven": True,
                "exitReason": "complete",
                "elapsedMs": 117,
                "metric": {"kind": "eventPoints"},
                "cards": {
                    "members": {"64": {"level": 60, "rank": 5, "liveSkillLevel": 5}},
                    "supports": {"51": {"rank": 4}},
                },
                "teams": [
                    {
                        "rank": 1,
                        "rankCertified": True,
                        "power": 57447,
                        "score": 234665,
                        "payoff": 31,
                        "bonusPercent": 110,
                        "leader": {"member": 64},
                        "layout": {"members": [64, 65, 66, 67, 68], "snaps": [51, None, None, None, None]},
                    },
                    {
                        "rank": 2,
                        "rankCertified": True,
                        "power": 56000,
                        "score": 220000,
                        "payoff": 29,
                        "bonusPercent": 100,
                        "leader": {"member": 65},
                        "layout": {"members": [65, 64, 66, 67, 68], "snaps": [51, None, None, None, None]},
                    },
                ],
            },
        },
    }
    view = deck_mod.build_deck_view(job_payload, catalog, default_region="tw", script="simplified")
    assert view["metricValue"] == "31"
    assert view["others"][0]["behindText"] == "−2"
    text = deck_mod.format_deck_text(view)
    assert "Haneoka" in text
    assert "31" in text

    renderer_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")
    env = renderer_mod.build_environment(ROOT / "bdon" / "templates")
    html = env.get_template("deck_result.html").render(**view)
    assert "组卡结果" in html
    assert "迷星叫" in html
    assert "haneoka.org" in html

    job_payload["result"]["attribution"] = "Additional engine credit"
    view = deck_mod.build_deck_view(job_payload, catalog, default_region="tw", script="simplified")
    notice = "Team-building algorithm from Haneoka — https://haneoka.org"
    assert "Additional engine credit" in view["attribution"]
    assert notice in env.get_template("deck_result.html").render(**view)
    assert notice in deck_mod.format_deck_text(view)


def test_summary_from_progression_matches_build_summary():
    rank_rows = [(1, 0), (2, 100), (3, 500)]
    prog = {
        "characterExps": {"10": 600, "11": 50},
        "songProgress": [{"musicId": 100001, "difficulty": "expert", "status": 3}],
        "highScores": {"100001": 900000},
        "topHighScoreRatings": {"100001": 125},
        "songHighScoreRatings": {"100001": 120},
        "memberCards": [{"masterId": 64, "exp": 5000, "awake": 2, "rank": 3}],
        "supportCards": [{"masterId": 51, "exp": 1000, "rank": 2}],
        "arenaRanks": {"1": 4},
        "arenaLp": {"1": 320},
        "arenaPresent": True,
        "missionStageCounts": {"1": 2},
    }
    summary = save_mod.summary_from_progression(prog, rank_rows, [10, 11])
    assert summary.character_ranks == {10: 3, 11: 1}
    assert summary.song_progress[(100001, "expert")] == 3
    assert summary.top_high_score_ratings[100001] == 125
    assert summary.arena_ranks[1] == 4
    assert summary.arena_lp[1] == 320


def test_plugin_cloud_handlers(tmp_path):
    class _FakeCloud:
        configured = True

        def __init__(self):
            self.bindings = [{"id": 7, "region": "tw", "profileId": "21111111111", "displayName": "Tomori"}]
            self.catalog = _sample_catalog()

        async def close(self):
            return None

        async def list_bindings(self, platform: str, user_id: str, **_):
            return list(self.bindings)

        async def create_binding(self, platform: str, user_id: str, region: str, profile_id: str, **_):
            return {"id": 7, "region": region, "profileId": profile_id, "displayName": "Tomori"}

        async def openplatform_invite(self):
            return "https://bdon.moe/open-platform?invite=app_test"

        async def save_access(self, binding_id, *, actor, region):
            assert actor.private and binding_id == 7 and region == "tw"
            return plugin_main.SaveAccess(7, "tw", "21111111111", 1, 2, "fixture")

        async def import_save(self, binding_id: int, **_):
            return {"bindingId": binding_id, "region": "tw", "profileId": "21111111111",
                    "generation": 1, "snapshotVersion": 2, "proofVersion": "fixture",
                    "memberCardCount": 27, "supportCardCount": 4}

        async def ranking_line(self, region: str, event_id: int, ranks: str = "1,10,100"):
            return {"tiers": [{"rank": 1, "score": 123456}]}

        async def event_ranking(self, region: str, event_id: int, ranks: str = "1,10,100"):
            return {"ranking": [{"rank": 1, "point": 123456, "profile": {"name": "Tomori"}}]}

        async def announcements(self, region: str, tab: str = "ALL"):
            return {"announcements": [{"id": 10, "title": "维护通知"}]}

        async def card(self, region: str, profile_id: str, page: int = 1) -> bytes:
            return b"\x89PNG\r\n\x1a\nfake"

        async def event_deck(self, region: str, event_id: int, player_id: str):
            profile_mod = importlib.import_module("astrbot_plugin_bdon.bdon.profile")
            return profile_mod.EventDeck(
                name="MyGO",
                total_power=55000,
                slots=[profile_mod.DeckSlot(64, 0, 1, 51, 1)],
            )

        async def deck_catalog(self, region: str):
            return self.catalog

        async def create_deck_job(self, **kwargs):
            return {
                "bindingId": 7, "generation": 1, "snapshotVersion": 2, "proofVersion": "fixture",
                "id": "job-42",
                "region": "tw",
                "eventId": kwargs["event_id"],
                "songId": kwargs["song_id"],
                "difficulty": kwargs["difficulty"],
                "goal": kwargs["goal"],
                "status": "done",
                "result": {
                    "status": "ok",
                    "attribution": "Team-building algorithm from Haneoka — https://haneoka.org",
                    "result": {
                        "proven": True,
                        "exitReason": "complete",
                        "metric": {"kind": "eventPoints"},
                        "teams": [
                            {
                                "rank": 1,
                                "rankCertified": True,
                                "power": 57447,
                                "score": 234665,
                                "payoff": 31,
                                "bonusPercent": 110,
                                "leader": {"member": 64},
                                "layout": {"members": [64, 65, 66, 67, 68], "snaps": [51, None, None, None, None]},
                            }
                        ],
                    },
                },
            }

    plugin = plugin_main.BdonPlugin(
        context=types.SimpleNamespace(),
        config={"cloud_base": "http://127.0.0.1:8081", "cloud_api_key": "k"},
    )
    plugin.data_dir = tmp_path
    plugin._cloud_client = _FakeCloud()
    plugin._cloud_client_key = ("http://127.0.0.1:8081", "k")

    # Image encoding is covered by the renderer tests; keep this command test
    # independent of the global AstrBot stub and its filesystem state.
    async def _render_page(*args, **kwargs):
        return tmp_path / "rendered.png"

    plugin.renderer.render = _render_page  # type: ignore[method-assign]

    async def run_cmd(text: str):
        ev = _FakeEvent(text)
        out = []
        async for item in plugin.on_bdon_message(ev):
            out.append(item)
        return ev, out

    async def scenario():
        _, res = await run_cmd("导入存档")
        assert res[0][0] == "plain" and "27 张" in res[0][1]

        _, res = await run_cmd("查榜 4")
        # X-04: 查榜 renders ranking.html; the stubbed html_render returns a path.
        assert res[0][0] == "image"

        _, res = await run_cmd("公告")
        assert res[0][0] == "plain" and "维护通知" in res[0][1]

        _, res = await run_cmd("查卡组 4 p1")
        assert res[0][0] == "plain" and "55000" in res[0][1]

        _, res = await run_cmd("组卡 活动4 迷星叫 ex pt 加成3")
        assert res[0][0] == "image"

        _, res = await run_cmd("名片原图 21111111111 2")
        assert res[0][0] == "image"
        assert Path(res[0][1]).read_bytes().startswith(b"\x89PNG")

        # Fallback to plain text when deck image rendering fails
        async def _fail_render(*args, **kwargs):
            raise RuntimeError("t2i down")

        plugin.renderer.render = _fail_render  # type: ignore[method-assign]
        _, res = await run_cmd("组卡 活动4 迷星叫 ex pt 加成3")
        assert res[0][0] == "plain"
        assert "Team-building algorithm from Haneoka — https://haneoka.org" in res[0][1]

    asyncio.run(scenario())
