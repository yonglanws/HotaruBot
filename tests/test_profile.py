"""Player profile, save parsing and template tests (no network, no AstrBot)."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.star" in sys.modules:
        return

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon.profile")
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

        async def initialize(self):
            return None

        async def terminate(self):
            return None

        async def html_render(self, tmpl, data, return_url=True, options=None, umo=None):
            return ""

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

from astrbot_plugin_bdon.bdon.constants import REGIONS  # noqa: E402
from astrbot_plugin_bdon.bdon.profile import (  # noqa: E402
    BindingStore,
    MoeNotesClient,
    PlayerProfile,
    SAVE_SERVERS,
    SaveBinding,
    infer_profile_region,
    parse_deck,
    parse_profile,
    validate_profile_id,
)
from astrbot_plugin_bdon.bdon.progression import (  # noqa: E402
    band_rank_label,
    build_band_rows,
    build_profile_overview,
)
from astrbot_plugin_bdon.bdon.render import build_environment  # noqa: E402
from astrbot_plugin_bdon.bdon.save import (  # noqa: E402
    DIFFICULTY_ORDER,
    SaveSummary,
    build_summary,
    extract_arena_progress,
    extract_player,
    extract_song_high_score_ratings,
    extract_song_progress,
    extract_top_high_score_ratings,
    has_arena_block,
    parse_rank_rows,
    rank_for_exp,
    summarize_songs,
)


# -- profile ids ---------------------------------------------------------------
def test_derivative_asset_urls() -> None:
    from astrbot_plugin_bdon.bdon.assets import AssetBuilder

    tw = AssetBuilder("https://assets.bdon.moe", REGIONS["tw"], "simplified")
    face, face_alt = tw.derivative("Character/Image/10/character_face_icon")
    assert face == (
        "https://assets.bdon.moe/zh-Hans/Character/Image/10/"
        "character_face_icon/character_face_icon.webp"
    )
    assert face_alt == (
        "https://assets.bdon.moe/zh-Hant/Character/Image/10/"
        "character_face_icon/character_face_icon.webp"
    )
    jp = AssetBuilder("https://assets.bdon.moe", REGIONS["jp"], "simplified")
    assert jp.derivative("MemberCard/60/member_thumbnail")[0] == (
        "https://assets.bdon.moe/jp/ja/MemberCard/60/"
        "member_thumbnail/member_thumbnail.webp"
    )


def test_profile_id_shapes() -> None:
    assert validate_profile_id("tw", "21119987976") == "21119987976"
    assert validate_profile_id("en", "31119987976") == "31119987976"
    assert validate_profile_id("kr", "41119987976") == "41119987976"
    assert validate_profile_id("jp", "123456789") == "123456789"
    assert validate_profile_id("tw", "31119987976") is None
    assert validate_profile_id("tw", "2111998797") is None
    assert validate_profile_id("jp", "0") is None
    assert validate_profile_id("tw", "abc") is None
    assert validate_profile_id("tw", "#21119987976") == "21119987976"


def test_profile_region_inference() -> None:
    assert infer_profile_region("21119987976") == "tw"
    assert infer_profile_region("31119987976") == "en"
    assert infer_profile_region("41119987976") == "kr"
    assert infer_profile_region("123456789") is None
    assert SAVE_SERVERS == {"tw": "intl", "en": "intl", "kr": "intl", "jp": "jp"}


# -- response parsing ----------------------------------------------------------
def test_parse_profile_keeps_ids_apart() -> None:
    payload = {
        "id": "player-1",
        "profileId": "21119987976",
        "name": "慵懒午睡",
        "rankExp": 21129900,
        "lastUpdatedAt": "1796632425",
        "favoriteMemberCard": {
            "cardId": "60",
            "awakeCount": 5,
            "cardRank": 5,
            "liveSkillLevel": 5,
            "performanceSkillLevel": 5,
        },
        "profileCard": {"name": "Set1", "slot": 1, "thumbnailUrl": ["a", "b", "c"]},
    }
    profile = parse_profile(payload, "tw", "21119987976")
    assert profile.player_id == "player-1"
    assert profile.profile_id == "21119987976"
    assert profile.name == "慵懒午睡"
    assert profile.rank_exp == 21129900
    assert profile.profile_card_name == "Set1"
    assert profile.profile_card_pages == 3
    assert profile.favorite_card_id == 60
    assert profile.has_favorite


def test_parse_profile_without_favorite() -> None:
    profile = parse_profile({"profileId": "1", "name": "x"}, "jp", "1")
    assert profile.player_id == "1"
    assert not profile.has_favorite
    assert profile.profile_card_pages == 0


def test_parse_deck_orders_slots() -> None:
    payload = {
        "name": "羁绊2",
        "totalPower": 1626421,
        "cards": [
            {
                "slotIndex": 1,
                "memberCard": {"cardId": "52", "awakeCount": 5, "cardRank": 5},
                "supportCard": {"cardId": "28", "rank": 5},
            },
            {
                "slotIndex": 0,
                "memberCard": {"cardId": "54", "awakeCount": 5, "cardRank": 5},
                "supportCard": {"cardId": "51", "rank": 5},
            },
        ],
    }
    deck = parse_deck(payload)
    assert deck is not None
    assert deck.name == "羁绊2"
    assert deck.total_power == 1626421
    assert [slot.member_card_id for slot in deck.slots] == [54, 52]
    assert [slot.support_card_id for slot in deck.slots] == [51, 28]


# -- save parsing --------------------------------------------------------------
def _sample_player() -> dict:
    return {
        "_characters": [
            {"_masterId": 1, "_exp": 120},
            {"_masterId": 2, "_exp": 0},
            {"_masterId": 3, "_exp": 999},
        ],
        "_liveMusics": [
            {
                "_liveMusicId": 100001,
                "_difficulties": [
                    {"_difficulty": 3, "_isCleared": True, "_isFullCombo": True},
                    {"_difficulty": 2, "_highScore": 1000},
                ],
            },
            {
                "_musicId": 100002,
                "_difficulty": 4,
                "_isAllPerfect": True,
            },
        ],
    }


def test_extract_player_from_gzip() -> None:
    player = _sample_player()
    raw = gzip.compress(json.dumps({"_player": player}).encode("utf-8"))
    assert extract_player(raw) == player
    # Some exports store the player object at the root instead of under _player.
    root = gzip.compress(json.dumps(player).encode("utf-8"))
    assert extract_player(root) == player


def test_extract_player_rejects_non_gzip() -> None:
    try:
        extract_player(b"not gzip")
    except Exception as exc:  # noqa: BLE001
        assert "gzip" in str(exc)
    else:
        raise AssertionError("non-gzip save should fail")


def test_character_ranks() -> None:
    rows = parse_rank_rows(
        [
            {"_id": 1, "_rank": 1, "_exp": 0},
            {"_id": 2, "_rank": 2, "_exp": 10},
            {"_id": 3, "_rank": 3, "_exp": 100},
            {"_id": 4, "_rank": 4, "_exp": 200},
        ]
    )
    assert rows == [(1, 0), (2, 10), (3, 100), (4, 200)]
    assert rank_for_exp(rows, 0) == 1
    assert rank_for_exp(rows, 120) == 3
    assert rank_for_exp(rows, 200) == 4
    assert rank_for_exp(rows, -1) is None

    summary = build_summary(_sample_player(), rows, [1, 2, 3, 4])
    assert summary.character_ranks == {1: 3, 2: 1, 3: 4, 4: 1}


def test_song_progress_shapes() -> None:
    progress = extract_song_progress(_sample_player())
    assert progress[(100001, "expert")] == 2
    assert progress[(100001, "hard")] == 1
    assert progress[(100002, "expert")] == 3
    assert (100001, "easy") not in progress


def test_song_progress_flat_and_sub_lists() -> None:
    player = {
        "_liveResults": [
            {"_musicId": 100010, "_liveDifficulty": "hard", "_clearCount": 3},
            {"_musicId": 100011, "_results": [{"_liveDifficulty": 1, "_comboRank": 1}]},
        ]
    }
    progress = extract_song_progress(player)
    assert progress[(100010, "hard")] == 1
    # Numeric _liveDifficulty rows without an explicit 0 are 1-based: 1 is easy.
    assert progress[(100011, "easy")] == 2


def test_summarize_songs() -> None:
    charts = [
        (100001, "expert", "29", 29),
        (100001, "hard", "25", 25),
        (100002, "expert", "30", 30),
    ]
    summary = summarize_songs(extract_song_progress(_sample_player()), charts)
    expert = summary.by_difficulty["expert"]
    assert expert.total == 2
    assert expert.cleared == 2
    # FC includes AP, so both expert charts count here.
    assert expert.full_combo == 2
    assert expert.all_perfect == 1
    hard = summary.by_difficulty["hard"]
    assert (hard.total, hard.cleared, hard.full_combo, hard.all_perfect) == (1, 1, 0, 0)
    assert summary.total == 3
    assert summary.cleared == 3
    assert [level["level"] for level in summary.levels] == ["30", "29", "25"]


# -- band progression ----------------------------------------------------------
def _progression_dataset():
    return types.SimpleNamespace(
        bands={1: types.SimpleNamespace(id=1, name="MyGO!!!!!", color="#3388BB")},
        songs=[
            types.SimpleNamespace(id=1001, band_id=1, type_id=1, score_ranks=[]),
            types.SimpleNamespace(id=1002, band_id=1, type_id=2, score_ranks=[]),
        ],
        cards=[],
        supports=[],
        band_ranks=[(1, 0), (2, 90000), (5, 300000)],
        band_high_score_ratings=[
            (0, 0, 0, 0),
            (0, 0, 1, 3500),
            (0, 0, 4, 14100),
            (0, 1, 0, 21100),
        ],
        total_high_score_ratings=[
            (0, 0, 0),
            (0, 1, 17500),
            (1, 0, 105500),
        ],
        arena_rank_names={
            (1, 1, 1): "新手1",
            (1, 2, 1): "青铜1",
            (1, 2, 2): "青铜2",
        },
        arena_rank_lp={(1, 1, 1): 0, (1, 2, 1): 190, (1, 2, 2): 290},
    )


def test_band_rank_label() -> None:
    assert band_rank_label(1) == "D1"
    assert band_rank_label(4) == "D4"
    assert band_rank_label(5) == "C1"
    assert band_rank_label(8) == "C4"
    assert band_rank_label(9) == "B1"
    assert band_rank_label(13) == "A1"
    assert band_rank_label(17) == "S1"
    assert band_rank_label(21) == "SS1"
    assert band_rank_label(24) == "SS4"
    assert band_rank_label(None) is None
    assert band_rank_label(0) is None


def test_band_rows_and_overview() -> None:
    dataset = _progression_dataset()
    summary = SaveSummary(
        character_exps={},
        character_ranks={},
        song_progress={},
        top_high_score_ratings={1001: 4000, 1002: 12000},
        arena_lp={1: 300},
        arena_present=True,
    )
    rows = build_band_rows(dataset, summary, lambda _region, _table: [], "tw")
    row = rows[0]
    assert row["rating"] == 0
    assert row["rating_rank"] == 1
    assert row["rank_label"] == "D1"
    # One best rating per music type: 4,000 + 12,000.
    assert row["hsr"] == 16000
    assert row["hsr_label"] == "青铜 IV"
    assert row["hsr_grade"] == "bronze"
    assert row["ap"] == 300
    assert row["arena"] == "青铜2"

    overview = build_profile_overview(dataset, summary, 1626421)
    assert overview["hsr"] == 16000
    assert overview["hsr_label"] == "青铜"
    assert overview["hsr_grade"] == "bronze"
    assert overview["stage_points"] == 300
    assert overview["deck_power"] == 1626421


def test_band_rows_without_save() -> None:
    dataset = _progression_dataset()
    rows = build_band_rows(dataset, None, lambda _region, _table: [], "tw")
    assert rows[0]["rating"] is None
    assert rows[0]["hsr"] is None
    assert rows[0]["ap"] is None
    overview = build_profile_overview(dataset, None, 100)
    assert overview["hsr"] is None
    assert overview["stage_points"] is None


def test_high_score_ratings_and_arena_blocks() -> None:
    player = {
        "_topHighScoreRatings": [
            {"_mstLiveMusicId": 1001, "_highScoreRating": 4000}
        ],
        "_liveMusics": [
            {
                "_liveMusicId": 1002,
                "_highScoreRating": 12000,
                "_difficulties": [{"_difficulty": 3, "_highScoreRating": 15000}],
            }
        ],
        "_arenaData": [
            {"_bandId": 1, "_arenaRank": 2, "_arenaPoint": 0}
        ],
    }
    assert extract_top_high_score_ratings(player) == {1001: 4000}
    assert extract_song_high_score_ratings(player) == {1002: 15000}
    assert has_arena_block(player)
    ranks, points = extract_arena_progress(player)
    assert ranks == {1: 2}
    # AP 0 is still recorded so the card can show the lowest arena tier.
    assert points == {1: 0}


# -- binding store -------------------------------------------------------------
def test_binding_store_roundtrip(tmp_path: Path) -> None:
    store = BindingStore(tmp_path / "bindings.json")
    binding = SaveBinding("tw", "21119987976", "intl", "2026-12-07T18:00:00")

    async def run() -> None:
        assert await store.get("user") is None
        await store.set("user", binding)
        loaded = await store.get("user")
        assert loaded == binding
        assert await store.remove("user") is True
        assert await store.get("user") is None
        assert await store.remove("user") is False

    asyncio.run(run())


# -- client error mapping ------------------------------------------------------
def test_client_error_mapping() -> None:
    assert MoeNotesClient._error(404, b"", {}).not_found
    assert MoeNotesClient._error(401, b"", {}).status == 401
    assert MoeNotesClient._error(403, b"", {}).status == 403
    limited = MoeNotesClient._error(429, b"", {"Retry-After": "30"})
    assert limited.rate_limited and limited.retry_after == 30
    body = json.dumps({"error": {"code": "invalid_request", "message": "bad id"}}).encode()
    error = MoeNotesClient._error(400, body, {})
    assert error.status == 400
    assert "bad id" in str(error)


# -- commands ------------------------------------------------------------------
def test_profile_commands_route() -> None:
    from astrbot_plugin_bdon.main import COMMAND_ALIASES, COMMAND_RE

    cases = {
        "查资料 21119987976": "profile",
        "查名片": "profile",
        "jp 查资料 123456789": "profile",
        "绑定存档 21119987976": "bind_save",
        "解绑存档": "unbind_save",
        "查歌曲进度": "song_progress",
        "歌曲进度": "song_progress",
    }
    for text, expected in cases.items():
        match = COMMAND_RE.match(text)
        assert match is not None, text
        command = match.group("cmd")
        assert COMMAND_ALIASES[command] == expected, text
    assert COMMAND_ALIASES["查名片"] == "profile"


class _Event:
    def __init__(self, text: str):
        self.text = text
        self.stopped = False

    def get_platform_id(self) -> str:
        return "fixture-adapter"

    def get_self_id(self) -> str:
        return "fixture-bot"

    def get_group_id(self) -> str:
        return ""

    def is_private_chat(self) -> bool:
        return True

    def get_platform_name(self) -> str:
        return "fixture"

    def get_sender_id(self) -> str:
        return "fixture-sender"

    def get_message_str(self) -> str:
        return self.text

    def stop_event(self) -> None:
        self.stopped = True

    def plain_result(self, text: str):
        return ("plain", text)

    def image_result(self, path: str):
        return ("image", path)


async def _collect(generator):
    return [item async for item in generator]


def test_bind_and_unbind_command(tmp_path: Path) -> None:
    from astrbot_plugin_bdon.main import BdonPlugin

    plugin = BdonPlugin(None, {})
    from astrbot_plugin_bdon.bdon.owner import actor_from_event
    from astrbot_plugin_bdon.bdon.profile import SaveBinding, ScopedBindingStore

    plugin.binding_store = ScopedBindingStore(tmp_path / "bindings.json", tmp_path / "legacy.json")
    event = _Event("绑定存档 21119987976")
    results = asyncio.run(_collect(plugin.on_bdon_message(event)))
    assert event.stopped
    assert results and results[0][0] == "plain"
    assert "ournotes-cloud" in results[0][1] and "MoeNotes 链接" in results[0][1]
    assert asyncio.run(plugin.binding_store.get(actor_from_event(event))) is None

    # Existing legacy local bindings can still be removed via 解绑存档.
    asyncio.run(
        plugin.binding_store.set(
            actor_from_event(event),
            SaveBinding("tw", "21119987976", "intl", "2026-01-01T00:00:00"),
        )
    )
    event = _Event("解绑存档")
    results = asyncio.run(_collect(plugin.on_bdon_message(event)))
    assert results and "已解绑" in results[0][1]
    assert asyncio.run(plugin.binding_store.get(actor_from_event(event))) is None


def test_profile_command_without_secret() -> None:
    from astrbot_plugin_bdon.main import BdonPlugin

    plugin = BdonPlugin(None, {})
    results = asyncio.run(
        _collect(
            plugin._handle_profile_command(
                _Event("查资料 21119987976"),
                "tw",
                "simplified",
                "",
                object(),
                "profile",
                "21119987976",
            )
        )
    )
    assert results and "管理员" in results[0][1] and "MoeNotes" in results[0][1]


def test_profile_routes_without_secret_before_masterdata() -> None:
    from astrbot_plugin_bdon.main import BdonPlugin

    plugin = BdonPlugin(None, {})
    event = _Event("查资料 21119987976")
    results = asyncio.run(_collect(plugin.on_bdon_message(event)))
    assert event.stopped
    assert results and "管理员" in results[0][1] and "MoeNotes" in results[0][1]


def test_profile_region_selection() -> None:
    from astrbot_plugin_bdon.main import BdonPlugin

    assert BdonPlugin._profile_region("tw", False, "21119987976") == "tw"
    assert BdonPlugin._profile_region("tw", False, "31119987976") == "en"
    assert BdonPlugin._profile_region("tw", False, "41119987976") == "kr"
    assert BdonPlugin._profile_region("tw", False, "123456789") == "jp"
    # An explicit prefix always wins.
    assert BdonPlugin._profile_region("tw", True, "123456789") == "tw"



# -- templates -----------------------------------------------------------------
def _profile_context(has_save: bool = True) -> dict:
    player = PlayerProfile(
        region="tw",
        profile_id="21119987976",
        player_id="player-1",
        name="慵懒午睡",
        rank_exp=21129900,
        last_updated_at=1796632425,
        profile_card_name="Set1",
        profile_card_pages=9,
        favorite_card_id=60,
        favorite_awake=5,
        favorite_card_rank=5,
        favorite_live_skill=5,
        favorite_performance_skill=5,
    )
    bands = [
        {
            "name": "MyGO!!!!!",
            "color": "#3388BB",
            "characters": [
                {
                    "name": "灯",
                    "full_name": "高松灯",
                    "face": "https://example.invalid/1.webp",
                    "face_fallback": "",
                    "rank": 50 if has_save else None,
                }
            ],
            "avg": 50.0 if has_save else None,
            "max": 50 if has_save else None,
        }
    ]
    rows = [
        {
            "key": key,
            "short": key[:2].upper(),
            "long": key.upper(),
            "total": 91,
            "cleared": 90,
            "fc": 80,
            "ap": 60,
            "cleared_pct": 98.9,
            "fc_pct": 87.9,
            "ap_pct": 65.9,
        }
        for key in DIFFICULTY_ORDER
    ]
    return {
        "page_title": "慵懒午睡 · 玩家资料",
        "background": "data:image/jpeg;base64,page1",
        "profile_cards": [
            {"page": page, "src": f"data:image/jpeg;base64,page{page}"}
            for page in range(1, 10)
        ],
        "player": player,
        "level": 165,
        "favorites": 7,
        "avatar_face": "https://example.invalid/face.webp",
        "updated": "12-07 16:33",
        "region_label": "繁中服",
        "profile_card_name": "Set1",
        "profile_card_pages": 9,
        "deck": {
            "name": "羁绊2",
            "total_power": 1626421,
            "slots": [
                {
                    "member_art": "https://example.invalid/m.webp",
                    "member_art_fallback": "https://example.invalid/m_fb.webp",
                    "member_face_fallback": "https://example.invalid/m_face.webp",
                    "member_rarity": 4,
                    "member_rarity_label": "SSR",
                    "member_attr": "翡翠",
                    "member_awake": 5,
                    "member_rank": 5,
                    "support_art": "https://example.invalid/s.webp",
                    "support_art_fallback": "https://example.invalid/s_fb.webp",
                    "support_rarity": 4,
                    "support_rarity_label": "SSR",
                    "support_attr": "翡翠",
                    "support_rank": 5,
                }
            ],
        },
        "bands": bands,
        "band_rows": [
            {
                "id": 1,
                "name": "MyGO!!!!!",
                "color": "#3388BB",
                "rating": 512345 if has_save else None,
                "rating_rank": 5 if has_save else None,
                "rank_label": "C1" if has_save else None,
                "hsr": 30000 if has_save else None,
                "hsr_label": "白银 III" if has_save else None,
                "hsr_grade": "silver" if has_save else None,
                "grade": "SS" if has_save else None,
                "score": 8905492 if has_save else 0,
                "ap": 0 if has_save else None,
                "arena": "新手1" if has_save else None,
            }
        ],
        "band_count": len(bands),
        "character_count": sum(len(band["characters"]) for band in bands),
        "overview": {
            "hsr": 250000 if has_save else None,
            "hsr_label": "黄金" if has_save else None,
            "hsr_grade": "gold" if has_save else None,
            "stage_points": 0 if has_save else None,
            "deck_power": 1626421,
        },
        "rank_stats": {
            "avg": 50.0 if has_save else None,
            "max": 50 if has_save else None,
            "sum": 50 if has_save else 0,
            "count": 1 if has_save else 0,
        },
        "avg_rank": 50.0 if has_save else None,
        "deck_power": 1626421,
        "event_name": "光，自指缝间洒落。",
        "event_period": "2026-11-29 – 2026-12-08",
        "song_rows": rows,
        "song_totals": {
            "total": 364,
            "cleared": 360,
            "fc": 320,
            "ap": 240,
            "cleared_pct": 98.9,
            "fc_pct": 87.9,
            "ap_pct": 65.9,
        },
        "song_level_bands": [
            {
                "label": "31+",
                "total": 18,
                "cleared": 12,
                "fc": 8,
                "ap": 3,
                "cleared_pct": 66.7,
            },
            {
                "label": "29–30",
                "total": 24,
                "cleared": 20,
                "fc": 14,
                "ap": 6,
                "cleared_pct": 83.3,
            },
        ],
        "highest_cleared": "31",
        "has_save": has_save,
        "save_note": "" if has_save else "绑定存档后可显示角色 Rank 与歌曲达成",
        "dt": "2026-12-07 16:33 (UTC+8)",
    }


def test_profile_template_renders() -> None:
    env = build_environment(ROOT / "bdon" / "templates")
    html = env.get_template("profile.html").render(**_profile_context())
    assert "慵懒午睡" in html
    # Rank numbers are plain; the card no longer prints the R prefix.
    assert ">50<" in html
    assert "R50" not in html
    assert "歌曲达成" in html
    assert "乐队评级" in html
    assert "最高分" in html
    assert "激奏舞台" in html
    assert "综合最高分评级" in html
    assert "舞台pt" in html
    assert "综合能力" in html
    assert "C1" in html
    assert "白银 III" in html
    assert "新手1" in html
    assert "AP" in html
    assert "LEVEL RANGE" not in html
    assert "编队综合力" not in html
    assert "FAVORITE CARD" not in html
    assert "Set1" not in html
    assert "羁绊2" in html
    assert "当前编队" in html
    assert "角色等级" in html
    # Section headings are Chinese-only; decorative English kickers are gone.
    assert "PROFILE CARD" not in html
    assert "CHARACTER RANK" not in html
    assert "SONG PROGRESS" not in html
    assert ">BAND<" not in html
    assert ">DECK<" not in html
    assert ">RANK<" not in html
    assert ">EXP<" not in html
    assert ">等级<" in html and ">经验<" in html
    assert "共 9 页" in html
    assert "card-featured" in html
    assert html.count('class="card-mini"') == 4
    assert "+4" in html
    assert "thumb-frame" in html
    assert "thumb-attr" in html
    # Removed low-value chrome.
    assert "最近更新" not in html
    assert "PUBLIC ·" not in html
    assert "BAND RANK" not in html
    assert "Designed by" not in html
    assert "OUR NOTES · PLAYER PROFILE" not in html
    assert "CURRENT EVENT" not in html
    assert "{{" not in html
    assert "1160px" in html


def test_profile_deck_includes_frame_attr_and_fallbacks() -> None:
    from astrbot_plugin_bdon.bdon.assets import AssetBuilder
    from astrbot_plugin_bdon.bdon.profile import DeckSlot, EventDeck
    from astrbot_plugin_bdon.main import BdonPlugin

    builder = AssetBuilder("https://assets.example.invalid", REGIONS["tw"], "simplified")
    dataset = types.SimpleNamespace(
        cards=[
            types.SimpleNamespace(
                id=10,
                asset_id=1010,
                character_id=1,
                rarity=4,
                rarity_label="SSR",
                rarity_icon="icon-ssr",
                type_label="翡翠",
            )
        ],
        supports=[
            types.SimpleNamespace(
                id=20,
                asset_id=2020,
                rarity=3,
                rarity_label="SR",
                rarity_icon="icon-sr",
                type_label="琥珀",
            )
        ],
        characters={1: types.SimpleNamespace(face_url="https://assets.example.invalid/face1.webp")},
    )
    deck = EventDeck(
        name="羁绊2",
        total_power=1626421,
        slots=[DeckSlot(10, 5, 5, 20, 4)],
    )
    rendered = BdonPlugin._profile_deck(dataset, builder, deck)
    assert rendered is not None
    slot = rendered["slots"][0]
    assert slot["member_rarity"] == 4
    assert slot["member_rarity_label"] == "SSR"
    assert slot["member_attr"] == "翡翠"
    assert slot["member_art_fallback"]
    assert slot["member_face_fallback"] == "https://assets.example.invalid/face1.webp"
    assert slot["support_rarity"] == 3
    assert slot["support_rarity_label"] == "SR"
    assert slot["support_attr"] == "琥珀"
    assert slot["support_art_fallback"]


def test_profile_template_card_variants() -> None:
    env = build_environment(ROOT / "bdon" / "templates")
    ctx = _profile_context()
    # Single card falls back to background, fills stage width, and omits secondary grid.
    single_ctx = dict(ctx, profile_cards=[], profile_card_pages=1)
    single_html = env.get_template("profile.html").render(**single_ctx)
    assert "cards-stage is-count-1" in single_html
    assert "card-featured is-solo" in single_html
    assert 'class="card-mini"' not in single_html

    # 2..5 cards emit count-matched stage classes with the exact mini card count.
    for count in (2, 3, 4, 5):
        sized_ctx = dict(
            ctx,
            profile_card_pages=count,
            profile_cards=[{"page": p, "src": f"data:image/jpeg;base64,p{p}"} for p in range(1, count + 1)],
        )
        sized_html = env.get_template("profile.html").render(**sized_ctx)
        assert f"cards-stage is-count-{count}" in sized_html
        assert sized_html.count('class="card-mini"') == count - 1
        if count == 2:
            assert ">P1<" in sized_html
            assert ">P2<" in sized_html
        else:
            assert ">P1<" not in sized_html

    # Partial extra card fetch uses rendered card count for layout and overflow badge.
    partial_ctx = dict(
        ctx,
        profile_card_pages=5,
        profile_cards=[{"page": p, "src": f"data:image/jpeg;base64,p{p}"} for p in (1, 2)],
    )
    partial_html = env.get_template("profile.html").render(**partial_ctx)
    assert "cards-stage is-count-2" in partial_html
    assert "+3" in partial_html

    # 13 pages caps rendered cards at 5 (1 featured + 4 mini) with +8 overflow badge.
    overflow_ctx = dict(
        ctx,
        profile_card_pages=13,
        profile_cards=[{"page": p, "src": f"data:image/jpeg;base64,p{p}"} for p in range(1, 14)],
    )
    overflow_html = env.get_template("profile.html").render(**overflow_ctx)
    assert "cards-stage is-count-5" in overflow_html
    assert overflow_html.count('class="card-mini"') == 4
    assert "+8" in overflow_html


def test_profile_extra_cards_fetches_up_to_limit(tmp_path: Path) -> None:
    from astrbot_plugin_bdon.main import BdonPlugin, MAX_PROFILE_CARDS, PROFILE_CARD_THUMB_SIZE

    plugin = BdonPlugin(None, {})
    seen: list[tuple[int, tuple[int, int]]] = []

    async def fake_bg(_client, _region, _pid, page=1, *, size=(1224, 688)):
        seen.append((page, size))
        return "" if page == 4 else f"data:image/jpeg;base64,p{page}"

    plugin._profile_background = fake_bg  # type: ignore[method-assign]
    cards = asyncio.run(plugin._profile_extra_cards(object(), "tw", "21119987976", 20))
    assert [p for p, _ in seen] == list(range(2, MAX_PROFILE_CARDS + 1))
    assert all(size == PROFILE_CARD_THUMB_SIZE for _, size in seen)
    assert [c["page"] for c in cards] == [p for p in range(2, MAX_PROFILE_CARDS + 1) if p != 4]


def test_profile_template_without_save() -> None:
    env = build_environment(ROOT / "bdon" / "templates")
    html = env.get_template("profile.html").render(
        **_profile_context(has_save=False)
    )
    assert "绑定存档后可显示角色 Rank 与歌曲达成" in html
    assert "—" in html


def test_song_progress_template_renders() -> None:
    env = build_environment(ROOT / "bdon" / "templates")
    summary = {
        "by_difficulty": {
            key: {
                "total": 91,
                "cleared": 90,
                "full_combo": 80,
                "all_perfect": 60,
                "not_cleared": 1,
            }
            for key in DIFFICULTY_ORDER
        },
        "levels": [
            {
                "level": "30",
                "level_value": 30.0,
                "total": 4,
                "cleared": 3,
                "full_combo": 2,
                "all_perfect": 1,
                "not_cleared": 1,
            }
        ],
        "total": 364,
        "cleared": 360,
        "full_combo": 320,
        "all_perfect": 240,
    }
    html = env.get_template("song_progress.html").render(
        region=REGIONS["tw"],
        script="simplified",
        script_label="简体",
        region_prefix="",
        command_label="歌曲进度",
        accent="#3E53A8",
        page_width=1080,
        page_title="歌曲进度",
        player_name="慵懒午睡",
        profile_id="21119987976",
        summary=summary,
        difficulty_order=DIFFICULTY_ORDER,
        dt="2026-12-07 16:33 (UTC+8)",
    )
    assert "慵懒午睡" in html
    assert "Lv.30" in html
    assert "360" in html
    assert "{{" not in html


def test_song_progress_live_save_shape_and_high_scores() -> None:
    player = {
        "_liveMusicResults": [
            {
                "_mLiveMusicId": 100001,
                "_easyClearedStatus": 0,
                "_normalClearedStatus": 10,
                "_hardClearedStatus": 15,
                "_expertClearedStatus": 20,
                "_highScoreOnExpert": 900000,
            },
            {
                "_mLiveMusicId": 100002,
                "_easyClearedStatus": 0,
                "_normalClearedStatus": 0,
                "_hardClearedStatus": 0,
                "_expertClearedStatus": 30,
                "_highScoreOnExpert": 1000000,
            },
            {
                "_mLiveMusicId": 100003,
                "_easyClearedStatus": 0,
                "_normalClearedStatus": 0,
                "_hardClearedStatus": 0,
                "_expertClearedStatus": 5,
            },
        ]
    }
    progress = extract_song_progress(player)
    assert progress == {
        (100001, "normal"): 1,
        (100001, "hard"): 1,
        (100001, "expert"): 2,
        (100002, "expert"): 3,
    }
    from astrbot_plugin_bdon.bdon.save import extract_high_scores

    assert extract_high_scores(player) == {100001: 900000, 100002: 1000000}
    charts = [
        (100001, "normal", "20", 20),
        (100001, "hard", "25", 25),
        (100001, "expert", "29", 29),
        (100002, "expert", "30", 30),
    ]
    summary = summarize_songs(progress, charts)
    assert summary.cleared == 4
    assert summary.full_combo == 2
    assert summary.all_perfect == 1


def test_extract_deck_live_and_progression_fallback() -> None:
    from astrbot_plugin_bdon.bdon.save import (
        SaveDeck,
        extract_deck,
        summary_from_progression,
    )

    player = {
        "_lastLiveDeck": None,
        "_lastLiveDeckLeaderMemberCardId": 0,
        "_decks": [
            {"_id": 2, "_name": "Sub", "_memberCardIDs": [9], "_supportCardIDs": []},
            {
                "_id": 1,
                "_name": "Main",
                "_memberCardIDs": [101, 102, 103],
                "_supportCardIDs": [201, 202],
                "_performanceOrderIndexes": [],
            },
        ],
    }
    deck = extract_deck(player)
    assert isinstance(deck, SaveDeck)
    assert deck.name == "Main" and deck.source == "main"
    assert deck.member_card_ids == (101, 102, 103, 0, 0)
    assert deck.support_card_ids == (201, 202, 0, 0, 0)
    assert deck.leader_member_card_id == 103

    player["_lastLiveDeck"] = {
        "_name": "Live",
        "_memberCardIDs": [301, 302],
        "_supportCardIDs": [401],
    }
    player["_lastLiveDeckLeaderMemberCardId"] = 301
    live = extract_deck(player)
    assert live is not None and live.source == "last_live" and live.name == "Live"
    assert live.member_card_ids == (301, 302, 0, 0, 0)
    assert live.leader_member_card_id == 301
    assert extract_deck({"_decks": [{"_name": "empty"}]}) is None

    summary = summary_from_progression(
        {
            "characterExps": {"1": 100},
            "songProgress": [{"musicId": 100001, "difficulty": "expert", "status": 3}],
            "highScores": {"100001": 1000000},
            "deck": {
                "name": "Main",
                "memberCardIds": [101, 102, 103],
                "supportCardIds": [201],
                "leaderMemberCardId": 103,
                "source": "main",
            },
        },
        [],
        [1],
    )
    assert summary.deck is not None and summary.deck.name == "Main"
    assert summary.deck.member_card_ids == (101, 102, 103, 0, 0)
    assert summary.deck.leader_member_card_id == 103


def test_explicit_own_profile_id_attaches_bound_save(tmp_path, monkeypatch) -> None:
    from astrbot_plugin_bdon import main as plugin_main

    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(
        None, {"cloud_base": "http://127.0.0.1:8081", "cloud_api_key": "fixture"}
    )

    class Cloud:
        async def list_bindings_with_preferences(self, _p, _u, *, region=None, **_):
            return ([{"id": 7, "region": "tw", "profileId": "21119987976"}], "")

    cloud = Cloud()
    plugin._cloud_client = cloud
    plugin._cloud_client_key = ("http://127.0.0.1:8081", "fixture")
    monkeypatch.setattr(plugin, "_get_cloud_client", lambda: cloud)
    monkeypatch.setattr(plugin, "_get_online_client", lambda: cloud)
    seen = []

    async def fake_profile(*args, **kwargs):
        seen.append((args[3], args[4]))
        if False:
            yield None

    monkeypatch.setattr(plugin, "_handle_profile", fake_profile)
    results = asyncio.run(
        _collect(
            plugin._handle_profile_command(
                _Event("查资料 21119987976"),
                "tw",
                "simplified",
                "",
                object(),
                "profile",
                "21119987976",
            )
        )
    )
    assert not results and seen and seen[0][0] is not None
    assert seen[0][0].profile_id == "21119987976"
    assert seen[0][1] == 7


def test_failed_profile_queries_do_not_consume_cooldown(tmp_path, monkeypatch) -> None:
    from astrbot_plugin_bdon import main as plugin_main

    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(
        None,
        {
            "auto_sync": False,
            "cloud_base": "http://127.0.0.1:8081",
            "cloud_api_key": "fixture",
        },
    )

    class Manager:
        def has_required_data(self, _region: str) -> bool:
            return True

        async def get_dataset(self, _region: str, _script: str):
            return object()

        def invalidate(self) -> None:
            return None

    class Cloud:
        configured = True

        async def close(self) -> None:
            return None

        async def get_preferences(self, *_args, **_kwargs):
            return ""

        async def list_bindings_with_preferences(self, *_args, **_kwargs):
            return [], ""

        async def list_bindings(self, *_args, **_kwargs):
            return []

    cloud = Cloud()
    plugin.manager = Manager()
    plugin._cloud_client = cloud
    plugin._cloud_client_key = ("http://127.0.0.1:8081", "fixture")
    monkeypatch.setattr(plugin, "_get_cloud_client", lambda: cloud)
    monkeypatch.setattr(plugin, "_get_online_client", lambda: cloud)

    first = asyncio.run(_collect(plugin.on_bdon_message(_Event("查歌曲进度"))))
    assert first and "还没有绑定存档" in first[0][1]

    second = asyncio.run(_collect(plugin.on_bdon_message(_Event("查资料"))))
    assert second and "查询太频繁" not in second[0][1]

    async def fake_profile(event, *_args, **_kwargs):
        yield event.plain_result("资料正常")

    monkeypatch.setattr(plugin, "_handle_profile", fake_profile)
    valid = asyncio.run(
        _collect(plugin.on_bdon_message(_Event("查资料 21119987976")))
    )
    assert valid and valid[0][1] == "资料正常"
    repeated = asyncio.run(
        _collect(plugin.on_bdon_message(_Event("查资料 21119987976")))
    )
    assert repeated and "查询太频繁" in repeated[0][1]
    asyncio.run(plugin.terminate())
