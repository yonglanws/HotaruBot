"""Regression coverage for the help-page command dispatch.

These tests exercise every handler branch that the command registry routes to
``_handle_catalog_extension``, ``_handle_extended_cloud_feature`` and
``_handle_song_efficiency``. They were added after those dispatch branches
shipped without implementations, which made 12 documented commands crash with
``AttributeError`` in production.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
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
    api.logger = logging.getLogger("test.bdon.dispatch")
    api.AstrBotConfig = dict
    event_module = types.ModuleType("astrbot.api.event")
    event_module.AstrMessageEvent = type("AstrMessageEvent", (), {})
    event_module.filter = types.SimpleNamespace(regex=lambda pattern: lambda function: function)
    star_module = types.ModuleType("astrbot.api.star")

    class Star:
        def __init__(self, context, config=None):
            self.context = context

        async def html_render(self, *args, **kwargs):
            return ""

    star_module.Star = Star
    star_module.Context = type("Context", (), {})
    sys.modules.update(
        {
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.event": event_module,
            "astrbot.api.star": star_module,
        }
    )


_ensure_astrbot_stubs()
plugin_main = __import__("astrbot_plugin_bdon.main", fromlist=["main"])
owner_mod = __import__("astrbot_plugin_bdon.bdon.owner", fromlist=["owner"])
save_mod = __import__("astrbot_plugin_bdon.bdon.save", fromlist=["save"])


def _event(text: str, *, admin: bool = False, private: bool = True, sender: str = "10001"):
    class _Event:
        def __init__(self):
            self.text = text
            self.admin = admin
            self.stopped = False
            self.message_obj = SimpleNamespace(self_id="99999", message=[])
            self._private = private

        def get_message_str(self):
            return self.text

        def stop_event(self):
            self.stopped = True

        def is_admin(self):
            return self.admin

        def get_platform_name(self):
            return "aiocqhttp"

        def get_platform_id(self):
            return "qq-main"

        def get_self_id(self):
            return "99999"

        def get_sender_id(self):
            return sender

        def get_group_id(self):
            return "" if self._private else "20001"

        def is_private_chat(self):
            return self._private

        def plain_result(self, text):
            return ("plain", text)

        def image_result(self, path):
            return ("image", path)

    return _Event()


def _dataset() -> Any:
    char = SimpleNamespace(
        id=1, name="高松灯", short_name="灯", band_id=1, band_name="MyGO!!!!!",
        color="#77BBDD", face_url="https://example.invalid/face1.webp", face_fallback="",
        search_names="tomori", is_non_playable=False, display_order=1,
        birthday_month=11, birthday_day=22, part="Vo.", voice_actor="羊宫妃那",
        catch_copy="迷失也没关系", bio="MyGO!!!!!主唱", blood_type="A", height="155cm",
        constellation="射手座", school="羽丘", school_class="1-A",
        favorite_food="团子", hobby="收集石头",
    )
    diff_ex = SimpleNamespace(
        key="expert", label="EX", color="#f43f5e", level=28,
        display_level="28", notes=800, chart_key="0001/0001_04",
    )
    song = SimpleNamespace(
        id=100101, display_id=101, title="迷星叫", title_for_search="迷星叫",
        title_ja="迷星叫", band_id=1, band_name="MyGO!!!!!", band_color="#3388BB",
        jacket_url="https://example.invalid/j1.webp", jacket_fallback="",
        difficulties=[diff_ex], categories=["原创"], tags=[],
        score_ranks=[SimpleNamespace(label="S", required=500000, battle=0, reward="星石 ×50")],
        combo_tiers_by_diff={
            "expert": [
                SimpleNamespace(
                    label="全连", combo=800, reward="星石 ×50",
                    difficulty="expert", difficulty_label="EX",
                )
            ]
        },
    )
    card = SimpleNamespace(
        id=11001, display_id=101, title="迷茫的日常", title_for_search="迷茫的日常",
        character_id=1, character_name="高松灯", band_name="MyGO!!!!!",
        rarity=4, rarity_label="SSR", rarity_color="#f59e0b", rarity_icon="",
        type_label="Powerful", type_icon="", frame_icon="",
        thumb_url="", thumb_fallback="", art_url="", art_fallback="",
        total_power=32000, search_text="高松灯",
    )
    sup = SimpleNamespace(
        id=21001, display_id=101, title="排练室之后", name="高松灯",
        title_for_search="排练室之后", band_name="MyGO!!!!!", rarity=4,
        rarity_label="SSR", rarity_color="#f59e0b", rarity_icon="",
        type_label="Powerful", type_icon="", frame_icon="",
        thumb_url="", thumb_fallback="", art_url="", art_fallback="",
        total_power=18000, search_text="高松灯",
    )
    now = datetime.now(timezone.utc)
    event = SimpleNamespace(
        id=10, name="春日的迷宫", start_dt=now, end_dt=now,
        period_label="12/10 ~ 12/20",
        status_at=lambda _now: "ongoing", days_label_at=lambda _now: "剩余 3 天",
    )
    gacha = SimpleNamespace(
        id=20, name="星光招募", start_dt=now, end_dt=now,
        period_label="12/10 ~ 12/20",
        status_at=lambda _now: "ongoing", days_label_at=lambda _now: "剩余 3 天",
    )
    return SimpleNamespace(
        bands={1: SimpleNamespace(id=1, name="MyGO!!!!!", color="#3388BB")},
        characters={1: char},
        songs=[song],
        cards=[card],
        supports=[sup],
        events=[event],
        gachas=[gacha],
        items_for=lambda kind: {
            "song": [song], "card": [card], "support": [sup],
            "event": [event], "gacha": [gacha],
        }.get(kind, []),
    )


class _FakeManager:
    def __init__(self, dataset: Any):
        self.dataset = dataset
        self.tables = {
            "MasterBandItem": [
                {"_id": 1, "_bandId": 1, "_nameTextId": "bi_1", "_descriptionTextId": "bi_d1", "_displayOrder": 1}
            ],
            "MasterBandItemLevel": [{"_bandItemId": 1, "_level": 5}],
            "MasterBandItemSkillEffect": [
                {"_bandItemId": 1, "_level": 1, "_effectValue": 2.0},
                {"_bandItemId": 1, "_level": 5, "_effectValue": 10.0},
            ],
            "MasterExchange": [
                {"_id": 1, "_nameTextId": "ex_1", "_paymentResourceType": 1, "_paymentResourceId": 1,
                 "_startAt": "2026-12-01", "_endAt": "2026-12-31"}
            ],
            "MasterExchangeProduct": [
                {"_id": 1, "_exchangeId": 1, "_resourceType": 1, "_resourceId": 1,
                 "_resourceCount": 5, "_paymentResourceCount": 100, "_limitCount": 3, "_resetType": 2}
            ],
            "MasterItem": [{"_id": 1, "_nameTextId": "it_1", "_descriptionTextId": ""}],
            "MasterDegree": [
                {"_id": 1, "_nameTextId": "dg_1", "_descriptionTextId": "dg_d1",
                 "_characterIds": [1], "_degreeType": 1, "_orderNum": 1}
            ],
            "MasterText": [
                {"_id": "bi_1", "_simplifiedChinese": "MyGO 的吉他"},
                {"_id": "bi_d1", "_simplifiedChinese": "演出得分 +{0}"},
                {"_id": "dg_1", "_simplifiedChinese": "一生乐队"},
                {"_id": "dg_d1", "_simplifiedChinese": "角色 Rank 5 达成"},
                {"_id": "ex_1", "_simplifiedChinese": "常规兑换所"},
                {"_id": "it_1", "_simplifiedChinese": "练习券"},
            ],
            "MasterArenaSeason": [
                {"_id": "2", "_startAt": "2026-01-01 00:00:00", "_endAt": "2099-01-01 00:00:00"}
            ],
        }

    def has_required_data(self, _region: str) -> bool:
        return True

    async def get_dataset(self, _region: str, _script: str):
        return self.dataset

    def read_table(self, _region: str, name: str):
        return self.tables.get(name, [])

    def table_path(self, _region: str, name: str) -> Path:
        return Path("missing") if name not in self.tables else Path(__file__)


class _RecordingRenderer:
    def __init__(self, tmp_path: Path, *, fail: bool = False):
        self.tmp_path = tmp_path
        self.fail = fail
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.kwargs_calls: list[dict[str, Any]] = []

    async def render(self, template_name: str, context: dict[str, Any], **kwargs: Any):
        if self.fail:
            raise RuntimeError("render down")
        self.calls.append((template_name, context))
        self.kwargs_calls.append(dict(kwargs))
        path = self.tmp_path / f"{template_name}.jpg"
        path.write_bytes(b"image")
        return path


class _FakeCloud:
    configured = True

    def __init__(self) -> None:
        self.circle_payload: dict[str, Any] = {}
        self.circle_search_payload: dict[str, Any] = {}
        self.trend_payload: dict[str, Any] = {}
        self.access: Any = None

    async def close(self):
        return None

    async def save_access(self, *_args, **_kwargs):
        return self.access

    async def circle(self, _region: str, _circle_id: str):
        return self.circle_payload

    async def circle_search(self, _region: str, _name: str):
        return self.circle_search_payload

    async def arena_deck_trend(self, _region: str, _season: int, _music: int):
        return self.trend_payload


def _plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, renderer: Any = None):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _name: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager = _FakeManager(_dataset())
    plugin.renderer = renderer if renderer is not None else _RecordingRenderer(tmp_path)
    return plugin


async def _collect(generator):
    return [item async for item in generator]


def _summary() -> Any:
    return SimpleNamespace(
        character_ranks={1: 15},
        member_cards=[save_mod.OwnedCard(master_id=11001, exp=500000, awake=5, rank=5)],
        support_cards=[],
        song_progress={(100101, "expert"): 1},
        high_scores={100101: 420000},
    )


def test_catalog_extension_dispatch_renders_all_pages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    dataset = plugin.manager.dataset
    cases = [
        ("character_info", "高松灯", "character_detail.html", "detail"),
        ("birthday", "", "birthday.html", "bday"),
        ("schedule", "", "schedule.html", "sched"),
        ("band_items", "MyGO", "band_items.html", "bi"),
        ("exchange", "练习券", "exchange_list.html", "ex"),
        ("degree", "一生乐队", "degree_list.html", "deg"),
    ]

    async def scenario() -> None:
        for kind, args, template, context_key in cases:
            plugin.renderer.calls.clear()
            out = await _collect(
                plugin._handle_catalog_extension(
                    _event(f"cmd {args}"), "tw", "cn", "", dataset, kind, "cmd", args
                )
            )
            assert out and out[0][0] == "image", (kind, out)
            assert plugin.renderer.calls, kind
            name, context = plugin.renderer.calls[-1]
            assert name == template and context_key in context, kind

    asyncio.run(scenario())


def test_catalog_extension_falls_back_to_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    renderer = _RecordingRenderer(tmp_path, fail=True)
    plugin = _plugin(tmp_path, monkeypatch, renderer=renderer)
    dataset = plugin.manager.dataset

    async def scenario() -> None:
        for kind, args in (
            ("character_info", "高松灯"),
            ("birthday", ""),
            ("schedule", ""),
            ("band_items", ""),
            ("exchange", ""),
            ("degree", ""),
        ):
            out = await _collect(
                plugin._handle_catalog_extension(
                    _event(f"cmd {args}"), "tw", "cn", "", dataset, kind, "cmd", args
                )
            )
            assert out and out[0][0] == "plain" and out[0][1].strip(), kind

    asyncio.run(scenario())


def test_card_box_and_reward_mining_use_bound_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    dataset = plugin.manager.dataset
    cloud = _FakeCloud()
    plugin._get_cloud_client = lambda: cloud  # type: ignore[method-assign]
    binding = SimpleNamespace(region="tw", profile_id="20000000001")
    access = SimpleNamespace(
        binding_id=11, region="tw", profile_id="20000000001", generation=1,
        snapshot_version=1, proof_version="pv1", stale=False, save_version="v1",
    )

    async def fake_resolve(*_args, **_kwargs):
        return binding, 11

    async def fake_summary(*_args, **_kwargs):
        return _summary(), access

    cloud.access = access
    plugin._resolve_user_binding = fake_resolve  # type: ignore[method-assign]
    plugin._get_save_summary = fake_summary  # type: ignore[method-assign]

    async def scenario() -> None:
        for kind, args, template, key in (
            ("card_box", "未持有 4星", "card_box.html", "box"),
            ("reward_mining", "ex", "reward_mining.html", "mining"),
        ):
            plugin.renderer.calls.clear()
            out = await _collect(
                plugin._handle_catalog_extension(
                    _event(f"{kind} {args}"), "tw", "cn", "", dataset, kind, kind, args
                )
            )
            assert out and out[0][0] == "image", (kind, out)
            name, context = plugin.renderer.calls[-1]
            assert name == template and key in context

    asyncio.run(scenario())


def test_card_box_and_reward_mining_with_progression_summary() -> None:
    from astrbot_plugin_bdon.bdon import catalog_pages

    payload = {
        "characterExps": {"1": 5000},
        "songProgress": [{"musicId": 100101, "difficulty": "expert", "status": 2}],
        "highScores": {"100101": 420000},
        "memberCards": [{"masterId": 11001, "exp": 500000, "awake": 5, "rank": 5}],
        "supportCards": [{"masterId": 21001, "exp": 100000, "rank": 2}],
        "deck": {"memberCardIds": [11001], "supportCardIds": [21001]},
    }
    summary = save_mod.summary_from_progression(payload, [], [1])
    dataset = _dataset()

    box = catalog_pages.build_card_box_context(dataset, summary, "全部")
    assert box["total_owned"] == 1 and box["total_catalog"] == 1
    assert box["items"][0]["card"].id == 11001
    assert box["items"][0]["owned"] is True

    support_box = catalog_pages.build_card_box_context(dataset, summary, "支援卡 全部")
    assert support_box["total_owned"] == 1 and support_box["is_support"] is True

    mining = catalog_pages.build_reward_mining_context(dataset, summary)
    assert mining["total_charts"] == 1
    assert mining["unclear_charts"] == 0
    assert mining["unfc_charts"] == 0  # status 2 is FC or better
    assert mining["unap_charts"] == 1


def test_aliases_command_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    dataset = plugin.manager.dataset

    async def run(raw_command: str, args: str, *, admin: bool = False):
        return await _collect(
            plugin._handle_catalog_extension(
                _event(f"{raw_command} {args}", admin=admin),
                "tw", "cn", "", dataset, "aliases", raw_command, args,
            )
        )

    async def scenario() -> None:
        out = await run("歌曲别名", "迷星叫")
        assert out and out[0][0] == "plain" and "暂无别名" in out[0][1]

        out = await run("添加歌曲别名", "迷星叫 小灯战歌", admin=False)
        assert "编号 #1" in out[0][1]

        out = await run("待审核别名", "", admin=False)
        assert "只有管理员" in out[0][1]

        out = await run("待审核别名", "", admin=True)
        assert "#1" in out[0][1] and "小灯战歌" in out[0][1]

        out = await run("同意别名", "1", admin=True)
        assert "已通过 #1" in out[0][1]

        out = await run("歌曲别名", "迷星叫")
        assert "小灯战歌" in out[0][1]

        out = await run("删除歌曲别名", "迷星叫 小灯战歌", admin=True)
        assert "已删除" in out[0][1]

        out = await run("角色别名", "高松灯")
        assert "高松灯" in out[0][1]

    asyncio.run(scenario())


def test_circle_search_validates_name_constraints_before_cloud(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    cloud = _FakeCloud()
    calls: list[tuple[str, str]] = []

    async def fake_search(region: str, name: str):
        calls.append((region, name))
        return {}

    cloud.circle_search = fake_search  # type: ignore[method-assign]
    plugin._get_cloud_client = lambda: cloud  # type: ignore[method-assign]

    async def scenario() -> None:
        for raw in ("A/B", "..", "长" * 101):
            out = await _collect(
                plugin._handle_extended_cloud_feature(
                    _event(f"查社团 {raw}"), "tw", "cn", "", "circle", raw
                )
            )
            assert out and "社团名称无效" in out[0][1], (raw, out)

    asyncio.run(scenario())
    assert calls == []


def test_circle_and_arena_deck_trend_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    cloud = _FakeCloud()
    cloud.circle_payload = {
        "circle": {"detail": {"id": "77", "name": "MyGO粉丝社", "memberCount": 20}},
        "circleRanking": 5,
        "players": [{"playerId": "p1", "auth": 3, "weeklyTotalPoint": 2000, "profile": {"name": "Lamp"}}],
    }
    cloud.circle_search_payload = {"circles": [{"circle": {"id": "77", "name": "MyGO粉丝社"}}]}
    cloud.trend_payload = {
        "leaders": [{"memberCardId": "11001"}],
        "members": [],
        "supports": [{"supportCardId": "21001"}],
    }
    plugin._get_cloud_client = lambda: cloud  # type: ignore[method-assign]

    async def scenario() -> None:
        out = await _collect(
            plugin._handle_extended_cloud_feature(_event("查社团 77"), "tw", "cn", "", "circle", "77")
        )
        assert out and out[0][0] == "image", out
        assert plugin.renderer.calls[-1][0] == "circle.html"

        out = await _collect(
            plugin._handle_extended_cloud_feature(_event("查社团 MyGO"), "tw", "cn", "", "circle", "MyGO")
        )
        assert out and out[0][0] == "image"
        assert plugin.renderer.calls[-1][1]["club"]["is_search"] is True

        out = await _collect(
            plugin._handle_extended_cloud_feature(
                _event("激奏配队 迷星叫 S2"), "tw", "cn", "", "arena_deck_trend", "迷星叫 S2"
            )
        )
        assert out and out[0][0] == "image", out
        name, context = plugin.renderer.calls[-1]
        assert name == "arena_deck_trend.html"
        assert context["trend"]["season_id"] == 2
        assert context["trend"]["leaders"]

    asyncio.run(scenario())


def test_effective_score_rejects_unavailable_requested_difficulty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    async def scenario() -> None:
        out = await _collect(
            plugin._handle_effective_score(
                _event("实效 迷星叫 hd"), "tw", "cn", "", "迷星叫 hd"
            )
        )
        assert out and out[0][0] == "plain", out
        assert "迷星叫" in out[0][1] and "HD" in out[0][1] and "没有" in out[0][1], out
    asyncio.run(scenario())


def test_song_efficiency_command_uses_cached_music_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    music_data = {
        "padding": "x" * 2048,
        "musics": [
            {
                "id": 100101,
                "title": "迷星叫",
                "lengthSeconds": 115.0,
                "charts": [
                    {
                        "difficulty": "expert",
                        "level": 28,
                        "displayLevel": "28",
                        "noteCount": 800,
                        "scoreFactors": {"nonSkill": 0.7, "skillNotes": [0.05, 0.05, 0.05, 0.05, 0.05]},
                    }
                ],
            }
        ]
    }
    cache = tmp_path / "music_data" / "intl.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps(music_data), encoding="utf-8")

    async def scenario() -> None:
        out = await _collect(
            plugin._handle_song_efficiency(_event("歌曲排行 激奏 ex>=27"), "tw", "cn", "", "激奏 ex>=27")
        )
        assert out and out[0][0] == "image", out
        name, context = plugin.renderer.calls[-1]
        assert name == "song_efficiency.html"
        assert context["eff"]["mode"] == "battle"
        assert context["eff"]["rows"]

        out = await _collect(
            plugin._handle_song_efficiency(_event("歌曲排行 不存在参数"), "tw", "cn", "", "不存在参数")
        )
        assert out and out[0][0] == "plain" and "无法识别参数" in out[0][1]

    asyncio.run(scenario())


def test_song_efficiency_supports_live_music_data_v2_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from astrbot_plugin_bdon.bdon import chart_stats

    music_data = {
        "format": "nnnotes.music-data/2",
        "deck": {
            "model": {"power": 300000},
            "kinds": [
                {
                    "id": 0,
                    "effectType": 2000,
                    "durationMs": 5000,
                    "skillTargetIds": [],
                    "skillConditionGroup": 0,
                    "skillReleaseConditionGroup": 0,
                    "effectLimitCount": 0,
                    "effectExecuteLimitCount": 0,
                }
            ],
        },
        "songs": [
            {
                "id": 100101,
                "title": {"ja": "迷星叫", "zh-Hans": "迷星叫"},
                "bgm": {"length": {"durationMs": 115000}},
                "charts": [
                    {
                        "difficulty": "expert",
                        "level": 28,
                        "displayLevel": 28.0,
                        "notes": {"judged": 800, "total": 800},
                        "deck": {
                            "positions": 5,
                            "expectation": {
                                "score": [2550444.0, 0.0],
                                "weights": [
                                    [
                                        [0.4, 0.0],
                                        [0.8, 0.0],
                                        [0.4, 0.0],
                                        [0.9, 0.0],
                                        [0.2, 0.0],
                                    ]
                                ],
                            },
                            "offSeeds": [
                                {
                                    "score": 1200000,
                                    "weights": [[0.1, 0.2, 0.3, 0.4, 0.5]],
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    cache = tmp_path / "music_data" / "intl.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps(music_data) + " " * 2048, encoding="utf-8")

    free_rows = chart_stats.rank_charts_from_music_data(music_data, mode="free")
    assert free_rows and free_rows[0]["title"] == "迷星叫"
    assert free_rows[0]["note_count"] == 800
    assert free_rows[0]["non_skill"] == pytest.approx(4.0, abs=0.001)
    assert free_rows[0]["skill_weight"] == pytest.approx(1.5, abs=0.001)

    battle_rows = chart_stats.rank_charts_from_music_data(music_data, mode="battle")
    assert battle_rows[0]["non_skill"] == pytest.approx(8.50148, abs=0.001)
    assert battle_rows[0]["skill_weight"] == pytest.approx(2.7, abs=0.001)

    plugin = _plugin(tmp_path, monkeypatch)
    out = asyncio.run(
        _collect(
            plugin._handle_song_efficiency(_event("歌曲排行 激奏"), "tw", "cn", "", "激奏")
        )
    )
    assert out and out[0][0] == "image", out
    name, context = plugin.renderer.calls[-1]
    assert name == "song_efficiency.html"
    assert context["eff"]["mode"] == "battle"
    assert context["eff"]["rows"][0]["skill_weight"] == pytest.approx(2.7, abs=0.001)


def test_on_bdon_message_routes_new_help_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    cloud = _FakeCloud()
    cloud.circle_search_payload = {"circles": [{"circle": {"id": "77", "name": "MyGO粉丝社"}}]}
    cloud.trend_payload = {"leaders": [{"memberCardId": "11001"}], "members": [], "supports": []}
    plugin._get_cloud_client = lambda: cloud  # type: ignore[method-assign]
    music_data = {
        "padding": "x" * 2048,
        "musics": [
            {
                "id": 100101,
                "title": "迷星叫",
                "lengthSeconds": 115.0,
                "charts": [
                    {
                        "difficulty": "expert",
                        "level": 28,
                        "displayLevel": "28",
                        "noteCount": 800,
                        "scoreFactors": {"nonSkill": 0.7, "skillNotes": [0.05] * 5},
                    }
                ],
            }
        ],
    }
    cache = tmp_path / "music_data" / "intl.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps(music_data), encoding="utf-8")

    async def scenario() -> None:
        for text, template in (
            ("查角色 高松灯", "character_detail.html"),
            ("生日", "birthday.html"),
            ("近期日程", "schedule.html"),
            ("查社团 MyGO", "circle.html"),
            ("激奏配队 迷星叫 S2", "arena_deck_trend.html"),
            ("歌曲排行", "song_efficiency.html"),
        ):
            plugin.renderer.calls.clear()
            event = _event(text)
            out = await _collect(plugin.on_bdon_message(event))
            assert event.stopped, text
            assert out and out[0][0] == "image", (text, out)
            assert plugin.renderer.calls[-1][0] == template, text

    asyncio.run(scenario())


def test_help_command_kinds_have_dispatch_targets() -> None:
    import inspect
    import re

    source = Path(plugin_main.__file__).read_text(encoding="utf-8")
    called = set(re.findall(r"self\.(_handle_[A-Za-z0-9_]+)", source))
    plugin_cls = plugin_main.BdonPlugin
    missing = sorted(name for name in called if not hasattr(plugin_cls, name))
    assert missing == []
    assert inspect.isasyncgenfunction(plugin_cls._handle_catalog_extension)
    assert inspect.isasyncgenfunction(plugin_cls._handle_extended_cloud_feature)
    assert inspect.isasyncgenfunction(plugin_cls._handle_song_efficiency)


def test_catalog_save_views_recheck_access_after_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    plugin.config["qq_official_buttons"] = False
    dataset = plugin.manager.dataset
    cloud = _FakeCloud()
    plugin._get_cloud_client = lambda: cloud  # type: ignore[method-assign]
    binding = SimpleNamespace(region="tw", profile_id="20000000001")
    access = plugin_main.SaveAccess(11, "tw", "20000000001", 1, 1, "pv1", False, "v1")
    changed = plugin_main.SaveAccess(11, "tw", "20000000001", 2, 1, "pv2", False, "v1")

    async def fake_resolve(*_args, **_kwargs):
        return binding, 11

    async def fake_summary(*_args, **_kwargs):
        return _summary(), access

    plugin._resolve_user_binding = fake_resolve  # type: ignore[method-assign]
    plugin._get_save_summary = fake_summary  # type: ignore[method-assign]
    # The save moved between the initial summary read and the post-render
    # delivery check; no image derived from the old snapshot may be delivered.
    cloud.access = changed

    async def scenario() -> None:
        for kind, args in (
            ("card_box", "未持有 4星"),
            ("reward_mining", "ex"),
            ("character_info", "高松灯"),
        ):
            plugin.renderer.calls.clear()
            plugin.renderer.kwargs_calls.clear()
            out = await _collect(
                plugin._handle_catalog_extension(
                    _event(f"{kind} {args}"), "tw", "cn", "", dataset, kind, kind, args
                )
            )
            assert out and out[0][0] == "plain", (kind, out)
            assert "配对" in out[0][1], (kind, out)
            assert not any(item[0] == "image" for item in out), kind
            assert plugin.renderer.calls, f"{kind} should render before recheck"

    asyncio.run(scenario())


def test_catalog_private_renders_disable_shared_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    dataset = plugin.manager.dataset
    cloud = _FakeCloud()
    plugin._get_cloud_client = lambda: cloud  # type: ignore[method-assign]
    binding = SimpleNamespace(region="tw", profile_id="20000000001")
    access = plugin_main.SaveAccess(11, "tw", "20000000001", 1, 1, "pv1", False, "v1")

    async def fake_resolve(*_args, **_kwargs):
        return binding, 11

    async def fake_summary(*_args, **_kwargs):
        return _summary(), access

    plugin._resolve_user_binding = fake_resolve  # type: ignore[method-assign]
    plugin._get_save_summary = fake_summary  # type: ignore[method-assign]
    cloud.access = access

    async def scenario() -> None:
        for kind, args in (
            ("card_box", "未持有 4星"),
            ("reward_mining", "ex"),
            ("character_info", "高松灯"),
        ):
            plugin.renderer.calls.clear()
            plugin.renderer.kwargs_calls.clear()
            out = await _collect(
                plugin._handle_catalog_extension(
                    _event(f"{kind} {args}"), "tw", "cn", "", dataset, kind, kind, args
                )
            )
            assert out and out[0][0] == "image", (kind, out)
            kwargs = plugin.renderer.kwargs_calls[-1]
            assert kwargs.get("private") is True, (kind, kwargs)
            assert kwargs.get("cache_ttl") == 0, (kind, kwargs)

    asyncio.run(scenario())

    # Public character detail without a save-derived summary keeps the shared
    # public render cache semantics.
    plugin._get_cloud_client = lambda: None  # type: ignore[method-assign]
    plugin.renderer.calls.clear()
    plugin.renderer.kwargs_calls.clear()
    out = asyncio.run(
        _collect(
            plugin._handle_catalog_extension(
                _event("character_info 高松灯"), "tw", "cn", "", dataset,
                "character_info", "character_info", "高松灯",
            )
        )
    )
    assert out and out[0][0] == "image"
    kwargs = plugin.renderer.kwargs_calls[-1]
    assert "private" not in kwargs and "cache_ttl" not in kwargs
