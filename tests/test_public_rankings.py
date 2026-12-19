"""Public song and Arena rankings: query semantics and user-facing output."""

from __future__ import annotations

import asyncio
import copy
import importlib
import logging
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.star" in sys.modules:
        return
    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon.public_rankings")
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
cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")
calendar = importlib.import_module("astrbot_plugin_bdon.bdon.calendar")
help_mod = importlib.import_module("astrbot_plugin_bdon.bdon.help")
constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")
render_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")
TEMPLATE_DIR = ROOT / "bdon" / "templates"


def test_song_ranking_sorts_scores_and_keeps_tied_rows() -> None:
    data = {"players": [
        {"score": 900, "playerData": {"id": "fixture-player", "name": "fixture-name"}},
        {"score": 1000},
        {"score": 1000, "playerData": {"id": "fixture-player", "name": "fixture-name"}},
        {"score": 800},
        {},
    ]}
    original = copy.deepcopy(data)
    text = plugin_main._format_song_score_ranking("tw", "测试曲", data)
    rows = [line for line in text.splitlines() if line.startswith("#")]
    assert rows == ["#1  1000", "#1  1000", "#3  900", "#4  800", "#5  0"]
    assert "fixture-player" not in text and "fixture-name" not in text
    assert data == original


def test_song_ranking_sorts_before_applying_display_limit() -> None:
    data = {"players": [{"score": n} for n in range(101)]}
    text = plugin_main._format_song_score_ranking("tw", "测试曲", data)
    rows = [line for line in text.splitlines() if line.startswith("#")]
    assert len(rows) == 100
    assert rows[0] == "#1  100"
    assert rows[-1] == "#100  1"
    assert "共 101 条" in text


@pytest.mark.parametrize("data", [{}, {"players": []}])
def test_song_ranking_empty_protobuf_response(data) -> None:
    assert "暂无排位数据" in plugin_main._format_song_score_ranking("tw", "测试曲", data)


@pytest.mark.parametrize("data", [{"players": {}}, {"players": [None]}, {"players": "bad"}])
def test_song_ranking_rejects_malformed_rows(data) -> None:
    with pytest.raises(cloud_mod.CloudError):
        plugin_main._format_song_score_ranking("tw", "测试曲", data)


def test_arena_ranking_preserves_rank_order_zero_point_and_large_max_rank() -> None:
    data = {"ranking": [
        {"rank": 8, "point": 12, "profile": {"name": "fixture-name", "id": "fixture-player"}},
        {"rank": 3},
    ], "maxRank": "9007199254740993"}
    original = copy.deepcopy(data)
    text = plugin_main._format_arena_ranking("tw", "激奏舞台排行", data)
    rows = [line for line in text.splitlines() if line.startswith("#")]
    assert rows == ["#8  12", "#3  0"]
    assert "9007199254740993" in text
    assert "fixture-player" not in text and "fixture-name" not in text
    assert data == original


@pytest.mark.parametrize("data", [{}, {"ranking": []}, {"maxRank": "0"}])
def test_arena_ranking_empty_protobuf_response(data) -> None:
    assert "暂无排位数据" in plugin_main._format_arena_ranking("tw", "激奏舞台排行", data)


@pytest.mark.parametrize("data", [{"ranking": {}}, {"ranking": [None]}, {"ranking": [{"point": 42}]}])
def test_arena_ranking_rejects_malformed_response(data) -> None:
    with pytest.raises(cloud_mod.CloudError):
        plugin_main._format_arena_ranking("tw", "激奏舞台排行", data)


def test_arena_parser_default_and_explicit_zero_band() -> None:
    defaults = plugin_main._parse_arena_ranking_args([])
    assert defaults.season_id is None and defaults.band_query is None
    assert (defaults.ranking_start, defaults.ranking_end) == (1, 10)
    explicit = plugin_main._parse_arena_ranking_args(["42", "1-100", "bandId=0"])
    assert explicit.season_id == 42 and explicit.band_query == "0"
    assert (explicit.ranking_start, explicit.ranking_end) == (1, 100)


@pytest.mark.parametrize("tokens", [
    ["0"], ["-1"], ["42", "0-10"], ["42", "20-10"],
    ["42", "1-101"], ["42", "bandId="], ["42", "bandId=-1"],
    ["42", "bandId=0", "bandId=1"], ["9223372036854775808"],
    ["42", "Roselia", "bandId=0"], ["42", "bandId=0", "Roselia"],
])
def test_arena_parser_rejects_invalid_query(tokens) -> None:
    with pytest.raises(ValueError):
        plugin_main._parse_arena_ranking_args(tokens)


@pytest.mark.parametrize("query", ["", "-1", "9223372036854775808"])
def test_arena_band_resolver_rejects_invalid_id(query) -> None:
    with pytest.raises(ValueError):
        plugin_main._resolve_arena_band_id(query, None)


def test_current_arena_season_uses_region_timezone_and_active_window() -> None:
    seasons = [
        {"_id": 1, "_startAt": "2026/12/01 00:00:00", "_endAt": "2026/12/15 23:59:59"},
        {"_id": 2, "_startAt": "2026/12/16 00:00:00", "_endAt": "2026/12/31 23:59:59"},
        {"_id": 3, "_startAt": "2027/01/01 00:00:00", "_endAt": "2027/01/31 23:59:59"},
    ]
    before = datetime(2026, 12, 15, 15, 59, 59, tzinfo=timezone.utc)
    start = datetime(2026, 12, 15, 16, 0, 0, tzinfo=timezone.utc)
    assert calendar.current_arena_season(seasons, timezone_name="Asia/Taipei", now=before) == 1
    assert calendar.current_arena_season(seasons, timezone_name="Asia/Taipei", now=start) == 2
    assert calendar.current_arena_season([], now=start) is None


def test_current_arena_season_does_not_select_future_or_expired_season() -> None:
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    for seasons in ([], [{"_id": 42}], [
        {"_id": 42, "_startAt": "2026/11/01 00:00:00", "_endAt": "2026/11/30 23:59:59"},
        {"_id": 43, "_startAt": "2027/01/01 00:00:00", "_endAt": "2027/01/31 23:59:59"},
    ]):
        assert calendar.current_arena_season(seasons, now=now) is None


def test_cloud_ranking_paths_keep_band_omission_distinct_from_zero() -> None:
    client = cloud_mod.CloudClient("https://cloud.invalid")
    calls = []

    async def get_json(path, **kwargs):
        calls.append((path, kwargs.get("params")))
        return {}

    client.get_json = get_json

    async def query():
        await client.music_ranking("tw", 100001)
        await client.arena_ranking("jp", 42, 1, 10)
        await client.arena_ranking("jp", 42, 1, 10, band_id=0)

    asyncio.run(query())
    assert calls == [
        ("/v1/music/tw/100001/ranking", None),
        ("/v1/arena/jp/42/ranking/1/10", None),
        ("/v1/arena/jp/42/ranking/1/10", {"bandId": "0"}),
    ]


class _Event:
    def __init__(self):
        self.sent = []

    async def send(self, message):
        self.sent.append(message)

    def plain_result(self, text):
        return ("plain", text)

    def image_result(self, path):
        return ("image", path)


class _Cloud:
    def __init__(self):
        self.calls = []
        self.error = None
        self.music_data = {"players": [{"score": 100}]}
        self.arena_data = {"ranking": [{"rank": 8, "point": 100}]}

    async def music_ranking(self, region, music_id):
        self.calls.append(("music", region, music_id))
        if self.error:
            raise self.error
        return self.music_data

    async def arena_ranking(self, region, season_id, start, end, *, band_id=None):
        self.calls.append(("arena", region, season_id, start, end, band_id))
        if self.error:
            raise self.error
        return self.arena_data


class _FakeRenderer:
    def __init__(self, result="out/ranking.jpg", error=None):
        self.result = result
        self.error = error
        self.calls = []

    async def render(self, template_name, context, **kwargs):
        self.calls.append((template_name, context, kwargs))
        if self.error is not None:
            raise self.error
        return self.result


def _render_template(template_name, context):
    env = render_mod.build_environment(TEMPLATE_DIR)
    return env.get_template(template_name).render(**context)


def _run_query(plugin, cloud, kind, args):
    plugin._get_cloud_client = lambda: cloud

    async def collect():
        return [result async for result in plugin._handle_cloud_query(
            _Event(), "tw", "", kind, args,
        )]

    return asyncio.run(collect())


def test_ranking_numeric_selectors_work_without_masterdata() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _Cloud()
    plugin.manager.has_required_data = lambda *args: False
    for kind, args in (("song_ranking", "100001"), ("arena_ranking", "42 1-10 bandId=0")):
        result = _run_query(plugin, cloud, kind, args)
        assert len(result) == 1 and result[0][0] == "plain"
        assert "#" in result[0][1]
    assert cloud.calls == [("music", "tw", 100001), ("arena", "tw", 42, 1, 10, 0)]


def test_song_ranking_display_id_uses_masterdata_music_id() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _Cloud()
    plugin.manager.has_required_data = lambda *args: True
    song = types.SimpleNamespace(id=100001, display_id=1, title="测试歌曲")

    async def get_dataset(*args):
        return types.SimpleNamespace(songs=[song])

    plugin.manager.get_dataset = get_dataset
    result = _run_query(plugin, cloud, "song_ranking", "1")
    assert result and "测试歌曲" in result[0][1]
    assert cloud.calls == [("music", "tw", 100001)]


def test_ranking_usage_and_bad_window_do_not_call_cloud() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _Cloud()
    assert "用法" in _run_query(plugin, cloud, "song_ranking", "")[0][1]
    assert "参数有误" in _run_query(plugin, cloud, "arena_ranking", "42 1-101")[0][1]
    assert cloud.calls == []


def test_ranking_rate_limit_is_not_displayed_as_empty_board() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager.has_required_data = lambda *args: False
    cloud = _Cloud()
    cloud.error = cloud_mod.CloudError("rate limited", status=429, retry_after=5)
    for kind, args in (("song_ranking", "100001"), ("arena_ranking", "42")):
        text = _run_query(plugin, cloud, kind, args)[0][1]
        assert "暂无排位数据" not in text
        assert "5" in text


def test_ranking_commands_and_help_use_single_registry() -> None:
    for word, kind in (("查排位", "song_ranking"), ("查激奏舞台排行", "arena_ranking")):
        match = plugin_main.COMMAND_RE.match(f"jp {word} help")
        assert match is not None and match.group("cmd") == word
        body = help_mod.help_text(kind)
        assert word in body and "用法" in body
    song_help = help_mod.help_text("song_ranking")
    assert "按分数降序" in song_help and "同分并列" in song_help
    assert "rank / point" not in song_help
    arena_help = help_mod.help_text("arena_ranking")
    assert "当前赛季" in arena_help and "最多 100" in arena_help
    assert "bandId=0" in arena_help and "隐藏玩家名" in arena_help


def test_song_ranking_renders_image_without_player_identity() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _Cloud()
    cloud.music_data = {"players": [
        {"score": 900, "playerData": {"id": "fixture-player", "name": "fixture-name"}},
        {"score": 1000},
        {"score": 1000, "playerData": {"id": "fixture-player", "name": "fixture-name"}},
    ]}
    renderer = _FakeRenderer("out/song-ranking.jpg")
    plugin.renderer = renderer
    result = _run_query(plugin, cloud, "song_ranking", "100001")
    assert result == [("image", "out/song-ranking.jpg")]
    assert cloud.calls == [("music", "tw", 100001)]
    template, context, kwargs = renderer.calls[0]
    assert template == "song_ranking.html"
    assert kwargs["width"] == constants.LIST_WIDTH
    assert [(row["rank"], row["score"], row["tied"]) for row in context["rows"]] == [
        (1, 1000, True),
        (1, 1000, True),
        (3, 900, False),
    ]
    assert context["top_score_label"] == "1,000"
    assert "fixture-player" not in repr(context) and "fixture-name" not in repr(context)
    html = _render_template(template, context)
    assert "#1" in html and "1,000" in html and "并列" in html
    assert "fixture-player" not in html and "fixture-name" not in html
    assert html.count("data:image") == 0


def test_arena_ranking_renders_image_preserving_order_and_zero_band() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _Cloud()
    cloud.arena_data = {
        "ranking": [
            {"rank": 8, "point": 12, "profile": {"name": "fixture-name", "id": "fixture-player"}},
            {"rank": 3},
        ],
        "maxRank": "9007199254740993",
    }
    renderer = _FakeRenderer("out/arena-ranking.jpg")
    plugin.renderer = renderer
    result = _run_query(plugin, cloud, "arena_ranking", "42 1-10 bandId=0")
    assert result == [("image", "out/arena-ranking.jpg")]
    template, context, kwargs = renderer.calls[0]
    assert template == "arena_ranking.html"
    assert kwargs["width"] == constants.LIST_WIDTH
    assert context["band_id"] == 0 and context["band_label"] == "bandId=0"
    assert context["max_rank"] == "9007199254740993"
    assert [(row["rank"], row["point"], row["point_label"]) for row in context["rows"]] == [
        ("8", "12", "12"),
        ("3", "0", "0"),
    ]
    assert "fixture-player" not in repr(context) and "fixture-name" not in repr(context)
    html = _render_template(template, context)
    assert "#8" in html and "#3" in html and "bandId=0" in html
    assert "9007199254740993" in html
    assert "fixture-player" not in html and "fixture-name" not in html


def test_ranking_render_failure_falls_back_to_text() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _Cloud()
    plugin.renderer = _FakeRenderer(error=RuntimeError("t2i down"))
    for kind, args in (("song_ranking", "100001"), ("arena_ranking", "42")):
        result = _run_query(plugin, cloud, kind, args)
        assert result and result[0][0] == "plain" and "#" in result[0][1]


def test_ranking_malformed_response_does_not_call_renderer() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _Cloud()
    cloud.music_data = {"players": {}}
    cloud.arena_data = {"ranking": [{"point": 42}]}
    renderer = _FakeRenderer("out/unused.jpg")
    plugin.renderer = renderer
    for kind, args in (("song_ranking", "100001"), ("arena_ranking", "42")):
        result = _run_query(plugin, cloud, kind, args)
        assert result and result[0][0] == "plain"
    assert renderer.calls == []


class _PersonalCloud(_Cloud):
    def __init__(self):
        super().__init__()
        self.personal_data = _personal_fixture()
        self.personal_calls = []
        self.profile_value = types.SimpleNamespace(favorite_card_id=0)

    async def arena_player(self, region, season_id, band_id, profile_id, *, window=5):
        self.personal_calls.append((region, season_id, band_id, profile_id, window))
        if self.error:
            raise self.error
        return self.personal_data

    async def profile(self, region, profile_id):
        return self.profile_value


def _personal_fixture(profile_id: str = "21119987976") -> dict:
    def row(rank, point, pid, name, *, is_self=False):
        return {
            "rank": rank,
            "point": point,
            "isSelf": is_self,
            "profile": {
                "profileId": pid,
                "name": name,
                "rankExp": 1000,
                "favoriteMemberCard": {"cardId": 87},
            },
            "deck": {"name": f"Deck{rank}"},
        }
    return {
        "region": "tw",
        "seasonId": 2,
        "bandId": 1,
        "profileId": profile_id,
        "rank": 10,
        "point": 500,
        "maxRank": 20,
        "observedAt": 1797472260,
        "windowStart": 5,
        "windowEnd": 15,
        "ranking": [
            row(5, 505, "21119987970", "P5"),
            row(10, 500, profile_id, "Self", is_self=True),
            row(11, 500, "21119987971", "P11"),
        ],
    }


def _stub_personal_manager(plugin, *, dataset=None, seasons=None, player_ranks=None):
    plugin.manager.has_required_data = lambda *args: dataset is not None
    plugin.manager.table_path = lambda region, table: Path(__file__)
    plugin.manager.sync_region = lambda *args, **kwargs: asyncio.sleep(0)

    async def get_dataset(*args):
        if dataset is None:
            raise RuntimeError("no dataset")
        return dataset

    plugin.manager.get_dataset = get_dataset

    def read_table(region, table):
        if table == "MasterArenaSeason":
            return seasons or []
        if table == "MasterPlayerRank":
            return player_ranks or []
        return []

    plugin.manager.read_table = read_table


def _personal_dataset():
    return types.SimpleNamespace(
        bands={
            1: types.SimpleNamespace(id=1, name="MyGO!!!!!", color="#3388BB", search_names="MyGO"),
            2: types.SimpleNamespace(id=2, name="Ave Mujica", color="#AA3355", search_names="Ave Mujica"),
        },
        cards=[
            types.SimpleNamespace(
                id=87,
                title="卡片标题",
                band_id=2,
                band_name="Ave Mujica",
                band_color="#AA3355",
                thumb_url="https://assets.invalid/avatar.webp",
                thumb_fallback="",
                face_url="",
            )
        ],
    )


def test_personal_ranking_parser_accepts_haruki_style_targets() -> None:
    parser = plugin_main._parse_personal_ranking_args
    args = parser(["激奏", "我"], "tw")
    assert (args.target_kind, args.slot, args.profile_id, args.season_id, args.band_query) == (
        "self", None, None, None, None,
    )
    args = parser(["激奏", "u2", "MyGO", "S2"], "tw")
    assert (args.target_kind, args.slot, args.season_id, args.band_query) == ("slot", 2, 2, "MyGO")
    args = parser(["激奏", "21119987976", "bandId=1", "season=2"], "tw")
    assert (args.target_kind, args.profile_id, args.band_query, args.season_id) == (
        "profile", "21119987976", "1", 2,
    )
    args = parser(["激奏", "我", "2"], "tw")
    assert args.season_id == 2 and args.band_query is None
    args = parser([], "tw")
    assert (args.target_kind, args.slot, args.profile_id, args.season_id, args.band_query) == (
        "self", None, None, None, None,
    )
    args = parser(["MyGO"], "tw")
    assert (args.target_kind, args.band_query) == ("self", "MyGO")
    for tokens in (
        ["歌曲", "我"], ["激奏", "我", "u2"], ["激奏", "我", "bandId="],
        ["激奏", "我", "bandId=-1"], ["激奏", "我", "S0"], ["激奏", "我", "S2", "S3"],
    ):
        with pytest.raises(ValueError):
            parser(tokens, "tw")


def test_personal_ranking_renders_self_window_with_gap_and_rank() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    _stub_personal_manager(
        plugin,
        player_ranks=[{"_rank": 100, "_exp": 0}, {"_rank": 103, "_exp": 1000}],
    )
    cloud = _PersonalCloud()
    renderer = _FakeRenderer("out/arena-player.jpg")
    plugin.renderer = renderer
    result = _run_query(plugin, cloud, "personal_ranking", "tw 激奏 21119987976 bandId=1 S2")
    assert result == [("image", "out/arena-player.jpg")]
    assert cloud.personal_calls == [("tw", 2, 1, "21119987976", 5)]
    template, context, kwargs = renderer.calls[0]
    assert template == "arena_player.html"
    assert kwargs["width"] == constants.LIST_WIDTH
    assert context["band_id"] == 1 and context["band_name"] == "bandId=1"
    assert context["rank"] == 10 and context["point_label"] == "500"
    assert context["window_start"] == 5 and context["window_end"] == 15
    rows = context["rows"]
    assert [row["rank"] for row in rows] == [5, 10, 11]
    assert rows[0]["gap_label"] == ""
    assert rows[1]["is_self"] is True and rows[1]["gap_label"] == "5"
    assert rows[2]["gap_label"] == ""
    assert rows[1]["diff_self_label"] == ""
    assert rows[1]["player_rank"] == 103
    html = _render_template(template, context)
    assert "Self" in html and "P5" in html and "距前一名 5" in html
    assert "距前一名 -0" not in html
    assert "Rank 103" in html and "我" in html


def test_personal_ranking_gap_label_handles_equal_and_inverted_scores() -> None:
    data = _personal_fixture()
    data["ranking"] = [
        {"rank": 4, "point": 400, "profile": {"profileId": "21119987970", "name": "P4"}},
        {"rank": 5, "point": 500, "profile": {"profileId": "21119987971", "name": "P5"}},
        {"rank": 6, "point": 500, "profile": {"profileId": "21119987972", "name": "P6"}},
        {"rank": 10, "point": 500, "profile": {"profileId": "21119987976", "name": "Self"}, "isSelf": True},
    ]
    parsed = plugin_main._parse_personal_ranking_response(data, "tw", 2, 1, "21119987976")
    labels = [row["gap_label"] for row in parsed["rows"]]
    assert labels == ["", "100", "", ""]


def test_personal_ranking_self_uses_binding_and_favorite_band() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    dataset = _personal_dataset()
    seasons = [{
        "_id": 2,
        "_startAt": "2020/01/01 00:00:00",
        "_endAt": "2099/01/01 00:00:00",
    }]
    _stub_personal_manager(plugin, dataset=dataset, seasons=seasons)

    async def fake_binding(event, cloud, region, **kwargs):
        assert region == "tw"
        return {"id": 7, "region": "tw", "profileId": "21119987976"}

    plugin._resolve_cloud_binding = fake_binding
    cloud = _PersonalCloud()
    cloud.profile_value = types.SimpleNamespace(favorite_card_id=87)
    cloud.personal_data = _personal_fixture()
    renderer = _FakeRenderer("out/arena-player.jpg")
    plugin.renderer = renderer
    result = _run_query(plugin, cloud, "personal_ranking", "tw 激奏 我")
    assert result == [("image", "out/arena-player.jpg")]
    assert cloud.personal_calls == [("tw", 2, 2, "21119987976", 5)]
    template, context, _ = renderer.calls[0]
    assert context["band_id"] == 2 and context["band_name"] == "Ave Mujica"
    assert context["rows"][1]["avatar"] == "https://assets.invalid/avatar.webp"
    assert context["rows"][1]["favorite_title"] == "卡片标题"
    assert "距结束" in _render_template(template, context)


def test_personal_ranking_falls_back_to_text_and_handles_errors() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    _stub_personal_manager(plugin)
    cloud = _PersonalCloud()
    plugin.renderer = _FakeRenderer(error=RuntimeError("t2i down"))
    result = _run_query(plugin, cloud, "personal_ranking", "tw 激奏 21119987976 bandId=1 S2")
    assert result and result[0][0] == "plain"
    assert "个人排行" in result[0][1] and "Self" in result[0][1] and "距前 5" in result[0][1]

    renderer = _FakeRenderer("out/unused.jpg")
    plugin.renderer = renderer
    cloud.personal_data = {"ranking": [{"point": 1}]}
    result = _run_query(plugin, cloud, "personal_ranking", "tw 激奏 21119987976 bandId=1 S2")
    assert result and result[0][0] == "plain"
    assert renderer.calls == []

    cloud.personal_data = _personal_fixture()
    cloud.error = cloud_mod.CloudError("not found", status=404, code="arena_player_not_found")
    result = _run_query(plugin, cloud, "personal_ranking", "tw 激奏 21119987976 bandId=1 S2")
    assert result and result[0][0] == "plain" and "未上榜" in result[0][1]

    cloud.error = cloud_mod.CloudError("disabled", status=503, code="arena_lookup_disabled")
   
    result = _run_query(plugin, cloud, "personal_ranking", "tw 激奏 21119987976 bandId=1 S2")
    assert result and result[0][0] == "plain" and "ARENA_LOOKUP_BASE" in result[0][1]


def test_personal_ranking_command_registry_cloud_path_and_usage() -> None:
    match = plugin_main.COMMAND_RE.match("查排行 tw 激奏 我")
    assert match is not None and match.group("cmd") == "查排行"
    assert match.group("args").strip() == "tw 激奏 我"
    body = help_mod.help_text("personal_ranking")
    assert "用法" in body and "查排行 tw 激奏 我" in body


def test_song_ranking_enriches_artwork_and_gap_without_leaking_identity() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    cloud = _Cloud()
    cloud.music_data = {"players": [
        {
            "score": 1000,
            "playerData": {"id": "secret-p1", "name": "SecretPlayer1"},
            "highScoreDeck": {"totalPower": 412345},
        },
        {
            "score": 850,
            "playerData": {"id": "secret-p2", "name": "SecretPlayer2"},
            "highScoreDeck": {"totalPower": 390000},
        },
    ]}
    song = types.SimpleNamespace(
        id=100001,
        display_id=1,
        title="迷星叫",
        search_names=("迷星叫",),
        jacket_url="https://assets.invalid/jacket.webp",
        jacket_fallback="",
        band_name="MyGO!!!!!",
        band_color="#3388BB",
        type_label="原创",
    )

    async def get_dataset(*args):
        return types.SimpleNamespace(songs=[song])

    plugin.manager.has_required_data = lambda *args: True
    plugin.manager.get_dataset = get_dataset
    renderer = _FakeRenderer("out/song-ranking.jpg")
    plugin.renderer = renderer
    result = _run_query(plugin, cloud, "song_ranking", "100001")
    assert result == [("image", "out/song-ranking.jpg")]
    template, context, _ = renderer.calls[0]
    assert context["song_jacket"] == "https://assets.invalid/jacket.webp"
    assert context["band_name"] == "MyGO!!!!!"
    assert context["has_power"] is True
    assert context["rows"][1]["gap_top_label"] == "-150"
    assert context["rows"][0]["total_power_label"] == "412,345"
    assert "SecretPlayer" not in repr(context) and "secret-p" not in repr(context)
    html = _render_template(template, context)
    assert "412,345" in html and "-150" in html and "MyGO!!!!!" in html
    assert "SecretPlayer" not in html and "secret-p" not in html

    client = cloud_mod.CloudClient("https://cloud.invalid")
    calls = []

    async def get_json(path, **kwargs):
        calls.append((path, kwargs.get("params")))
        return {}

    client.get_json = get_json

    async def query():
        await client.arena_player("tw", 2, 1, "21119987976")

    asyncio.run(query())
    assert calls == [
        ("/v1/arena/tw/2/player/21119987976", {"bandId": "1", "window": "5"})
    ]


def test_arena_ranking_auto_falls_back_to_band_when_omitted_pool_is_sparse() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    dataset = _personal_dataset()
    seasons = [{
        "_id": 2,
        "_startAt": "2020/01/01 00:00:00",
        "_endAt": "2099/01/01 00:00:00",
    }]
    _stub_personal_manager(plugin, dataset=dataset, seasons=seasons)

    class _SparseArenaCloud(_Cloud):
        async def arena_ranking(self, region, season_id, start, end, *, band_id=None):
            self.calls.append(("arena", region, season_id, start, end, band_id))
            if band_id is None:
                return {"ranking": [{"rank": 1, "point": 4158}], "maxRank": "9"}
            return {"ranking": [{"rank": 1, "point": 99000}], "maxRank": "42940"}

    cloud = _SparseArenaCloud()
    renderer = _FakeRenderer("out/arena-auto.jpg")
    plugin.renderer = renderer
    result = _run_query(plugin, cloud, "arena_ranking", "")
    assert result == [("image", "out/arena-auto.jpg")]
    assert cloud.calls == [("arena", "tw", 2, 1, 10, None), ("arena", "tw", 2, 1, 10, 1)]
    _, context, _ = renderer.calls[0]
    assert context["band_id"] == 1 and context["band_name"] == "MyGO!!!!!"
    assert "自动切换至 MyGO!!!!!" in context["auto_band_note"]
    html = _render_template("arena_ranking.html", context)
    assert "MyGO!!!!!" in html and "42940" in html


def test_challenge_ranking_song_and_total_flow_and_privacy() -> None:
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    song1 = types.SimpleNamespace(
        id=100056,
        title="影色舞",
        search_names=("影色舞",),
        jacket_url="https://assets.invalid/s1.webp",
        jacket_fallback="",
        band_name="MyGO!!!!!",
        band_color="#3388BB",
    )
    song2 = types.SimpleNamespace(
        id=100063,
        title="迷星叫",
        search_names=("迷星叫",),
        jacket_url="https://assets.invalid/s2.webp",
        jacket_fallback="",
        band_name="MyGO!!!!!",
        band_color="#3388BB",
    )
    ev7 = types.SimpleNamespace(
        id=7,
        name="第七期挑战",
        event_type=1,
        start_dt=now - timedelta(days=20),
        end_dt=now - timedelta(days=10),
        banner_url="https://assets.invalid/ev7.webp",
        banner_fallback="",
        logo_url="",
        logo_fallback="",
        ranking_music=True,
        ranking_total_music=True,
        challenge_songs=[
            types.SimpleNamespace(id=19, song=song1),
            types.SimpleNamespace(id=20, song=song2),
        ],
        status_at=lambda: "ended",
    )
    ev8 = types.SimpleNamespace(
        id=8,
        name="第八期普通",
        event_type=2,
        start_dt=now - timedelta(days=2),
        end_dt=now + timedelta(days=3),
        banner_url="",
        banner_fallback="",
        logo_url="",
        logo_fallback="",
        ranking_music=False,
        ranking_total_music=False,
        challenge_songs=[],
        status_at=lambda: "ongoing",
    )

    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager.has_required_data = lambda *args: True

    async def get_dataset(*args):
        return types.SimpleNamespace(events=[ev7, ev8], items_for=lambda k: [ev7, ev8])

    plugin.manager.get_dataset = get_dataset

    class _ChallengeCloud:
        def __init__(self):
            self.calls = []
            self.total_error = None

        async def challenge_ranking(self, region, challenge_music_id):
            self.calls.append(("ch_song", region, challenge_music_id))
            return {
                "players": [
                    {
                        "score": 2500000 - i * 10000,
                        "playerData": {"name": f"SecretCH{i}"},
                        "highScoreDeck": {"totalPower": 410000 - i * 500},
                    }
                    for i in range(30)
                ]
            }

        async def challenge_total_ranking(self, region, event_id):
            self.calls.append(("ch_total", region, event_id))
            if self.total_error is not None:
                raise self.total_error
            return {
                "players": [
                    {
                        "score": 7100000 - i * 20000,
                        "playerData": {"name": f"SecretTotal{i}"},
                        "highScoreDeck": {"totalPower": 420000 - i * 500},
                    }
                    for i in range(30)
                ]
            }

    cloud = _ChallengeCloud()
    renderer = _FakeRenderer("out/challenge.jpg")
    plugin.renderer = renderer
    plugin._get_cloud_client = lambda: cloud

    # 1. Empty args -> 4-in-1 overview image (songs + total, Top 10 each), auto-picking #7.
    res = asyncio.run(_collect_query(plugin, cloud, "challenge_ranking", "", raw_command="挑战榜"))
    assert res == [("image", "out/challenge.jpg")]
    assert ("ch_song", "tw", 19) in cloud.calls and ("ch_song", "tw", 20) in cloud.calls
    assert ("ch_total", "tw", 7) in cloud.calls
    tpl, ctx, _ = renderer.calls[-1]
    assert tpl == "challenge_ranking.html" and ctx["is_overview"] is True
    assert len(ctx["panels"]) == 3  # 2 songs + total
    assert len(ctx["panels"][0]["rows"]) == 10
    assert "自动展示最近一期挑战活动 #7" in ctx["auto_event_note"]
    assert "SecretCH" not in repr(ctx) and "SecretTotal" not in repr(ctx)
    html_ov = _render_template(tpl, ctx)
    assert "影色舞" in html_ov and "迷星叫" in html_ov and "挑战合计总榜" in html_ov
    assert "SecretCH" not in html_ov and "SecretTotal" not in html_ov

    # 2. Overview degrades gracefully if total ranking is unavailable on Open Platform yet.
    cloud.total_error = cloud_mod.CloudError("not ready", status=502, code="upstream")
    res_partial = asyncio.run(_collect_query(plugin, cloud, "challenge_ranking", "7", raw_command="挑战榜"))
    assert res_partial == [("image", "out/challenge.jpg")]
    total_panel = renderer.calls[-1][1]["panels"][-1]
    assert total_panel["kind"] == "total" and "挑战总榜暂不可用" in total_panel["error_text"]
    assert "PR #7" not in total_panel["error_text"]
    cloud.total_error = None

    # 3. Split mode emits separate images per board via event.send so the
    # stopped handler generator is not closed before the remaining boards.
    split_event = _Event()
    res_split = asyncio.run(
        _collect_query(plugin, cloud, "challenge_ranking", "7 分图", raw_command="挑战榜", event=split_event)
    )
    assert res_split == []
    assert split_event.sent == [("image", "out/challenge.jpg")] * 3

    # 4. Single-board defaults to Top 20; explicit limit/all expands it.
    res2 = asyncio.run(_collect_query(plugin, cloud, "challenge_ranking", "7 #2", raw_command="挑战榜"))
    assert res2 == [("image", "out/challenge.jpg")]
    assert cloud.calls[-1] == ("ch_song", "tw", 20)
    assert renderer.calls[-1][1]["board_title"] == "迷星叫"
    assert renderer.calls[-1][1]["is_overview"] is False
    assert len(renderer.calls[-1][1]["rows"]) == 20

    # An ordinal without an event id selects that challenge song of the
    # auto-selected challenge event instead of being mistaken for event #1.
    res_first = asyncio.run(_collect_query(plugin, cloud, "challenge_ranking", "#1", raw_command="挑战榜"))
    assert res_first == [("image", "out/challenge.jpg")]
    assert cloud.calls[-1] == ("ch_song", "tw", 19)
    res_second = asyncio.run(_collect_query(plugin, cloud, "challenge_ranking", "#2", raw_command="挑战榜"))
    assert res_second == [("image", "out/challenge.jpg")]
    assert cloud.calls[-1] == ("ch_song", "tw", 20)

    res2_all = asyncio.run(_collect_query(plugin, cloud, "challenge_ranking", "7 #2 all", raw_command="挑战榜"))
    assert res2_all == [("image", "out/challenge.jpg")]
    assert len(renderer.calls[-1][1]["rows"]) == 30

    # 5. Total ranking mode via command alias "挑战总榜".
    res_total = asyncio.run(_collect_query(plugin, cloud, "challenge_ranking", "", raw_command="挑战总榜"))
    assert res_total == [("image", "out/challenge.jpg")]
    assert cloud.calls[-1] == ("ch_total", "tw", 7)
    assert renderer.calls[-1][1]["is_total"] is True
    assert len(renderer.calls[-1][1]["rows"]) == 20
    html_total = _render_template("challenge_ranking.html", renderer.calls[-1][1])
    assert "7,100,000" in html_total and "SecretTotal" not in html_total

    # CloudClient routes for challenge_ranking and challenge_total_ranking.
    client = cloud_mod.CloudClient("https://cloud.invalid")
    client_calls = []

    async def fake_get(path, **kwargs):
        client_calls.append(path)
        return {}

    client.get_json = fake_get
    asyncio.run(client.challenge_ranking("tw", 19))
    asyncio.run(client.challenge_total_ranking("tw", 7))
    assert client_calls == ["/v1/challenge/tw/19/ranking", "/v1/event/tw/7/challenge-total-ranking"]


async def _collect_query(plugin, cloud, kind, args, *, raw_command="", event=None):
    plugin._get_cloud_client = lambda: cloud
    return [result async for result in plugin._handle_cloud_query(
        event or _Event(), "tw", "", kind, args, raw_command=raw_command,
    )]
