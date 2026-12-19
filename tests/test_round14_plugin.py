"""Round 14 plugin fixes: circle payload shapes, off-loop JSON, numeric and deck bounds."""

from __future__ import annotations

import asyncio
import importlib
import threading

from test_cloud_and_deck import _FakeEvent, plugin_main  # noqa: F401 - installs stubs and sys.path

catalog_pages = importlib.import_module("astrbot_plugin_bdon.bdon.catalog_pages")
deck_mod = importlib.import_module("astrbot_plugin_bdon.bdon.deck")
masterdata = importlib.import_module("astrbot_plugin_bdon.bdon.masterdata")
profile_mod = importlib.import_module("astrbot_plugin_bdon.bdon.profile")


def test_circle_context_supports_both_payload_shapes_and_bounds_ranking() -> None:
    detail = {"id": "77", "name": "MyGO粉丝社", "memberCount": 20, "currentRank": 4}
    top_level = {
        "circle": {"detail": detail},
        "circleRanking": 5,
        "players": [
            {"playerId": "p1", "auth": 3, "weeklyTotalPoint": 2000, "profile": {"name": "Lamp"}}
        ],
    }
    nested = {
        "circle": {
            "detail": detail,
            "circleRanking": 5,
            "players": top_level["players"],
        }
    }
    for payload in (top_level, nested):
        view = catalog_pages.build_circle_context("tw", payload, "77")
        assert view["ranking"] == 5, payload
        assert len(view["members"]) == 1
        assert view["members"][0]["name"] == "Lamp"
        assert view["members"][0]["role"] == "社长"
        text = catalog_pages.format_circle_text(view)
        assert "#5" in text and "Lamp" in text

    hostile = {
        "circle": {"detail": detail},
        "circleRanking": {"nested": ["x"] * 100},
        "players": [{"playerId": "p", "auth": 1, "profile": {"name": "x" * 500}}] * 500,
    }
    view = catalog_pages.build_circle_context("tw", hostile, "77")
    assert view["ranking"] == 0
    assert len(view["members"]) == 30
    assert all(len(member["name"]) <= 128 for member in view["members"])
    assert len(view["last_login_label"]) <= 64


def test_masterdata_json_parsing_runs_off_event_loop(monkeypatch, tmp_path) -> None:
    calls: list[int] = []
    original = masterdata._parse_json_bytes

    def tracking(data: bytes):
        calls.append(threading.get_ident())
        return original(data)

    monkeypatch.setattr(masterdata, "_parse_json_bytes", tracking)
    manager = masterdata.MasterDataManager(tmp_path, "https://assets.bdon.moe")
    bodies = {
        "commits/main": b'{"sha":"abc"}',
        "git/trees/abc": b'{"tree":[]}',
        "current_version.json": b'{"regions":{"hk-tw-mo":{"version":"1.0"}}}',
        "hk-tw-mo/MasterEvent.json": b'{"_allData":[]}',
    }

    async def fake_request(url, headers=None):
        if "git/trees/abc" in url:
            return 200, {"etag": "e"}, b'{"tree":[]}'
        for suffix, body in bodies.items():
            if url.endswith(suffix):
                return 200, {"etag": "e"}, body
        raise AssertionError(url)

    manager._request_bytes = fake_request  # type: ignore[method-assign]
    monkeypatch.setattr(manager, "_github_repo_info", lambda: ("owner/repo", "main"))

    async def run() -> None:
        assert (await manager._probe_github_repo()).commit_sha == "abc"
        probe = masterdata._GitHubProbe(
            repo="owner/repo", ref="main", commit_sha="abc", commit_etag="e", not_modified=False
        )
        assert await manager._ensure_github_tree(probe) == {}
        assert (await manager._remote_version("hk-tw-mo"))["version"] == "1.0"
        payload, etag, not_modified = await manager._download_table_with_meta(
            "hk-tw-mo", "MasterEvent"
        )
        assert payload == {"_allData": []}
        assert etag == "e" and not_modified is False

    asyncio.run(run())
    main_thread = threading.main_thread().ident
    assert len(calls) >= 4
    assert all(ident != main_thread for ident in calls)
    assert "NaN" not in str(calls)
    # Strict parsing rejects non-finite constants in downloaded data.
    try:
        original(b'{"x":NaN}')
    except ValueError:
        pass
    else:
        raise AssertionError("NaN payload was accepted")


def test_deck_numeric_helpers_tolerate_huge_and_non_finite_values() -> None:
    huge = 10**400
    assert deck_mod._format_int(huge) == "-"
    assert deck_mod._format_number(huge) == "-"
    assert deck_mod._num(huge) is None
    assert deck_mod._metric_value_text(huge, "score") == "-"
    assert deck_mod._metric_value_text(float("inf"), "score") == "-"
    assert deck_mod._interval_endpoint(huge) is None
    assert deck_mod._interval_endpoint({"numerator": huge, "denominator": 2}) is None
    assert deck_mod._interval_endpoint({"numerator": 1, "denominator": 0}) is None
    assert deck_mod._percent_text(huge) == ""
    assert deck_mod._percent_text(1e308) == ""
    assert deck_mod._interval_text({"lower": huge, "upper": huge + 1}, "eventPoints") == ""
    summary, note = deck_mod._reward_texts(
        {"levels": [[{"kind": "eventPoints", "weight": huge}]]}
    )
    assert "×1" in summary
    assert note == ""
    # Normal values keep their previous formatting.
    assert deck_mod._metric_value_text(1234567, "eventPoints") == "1,234,567"
    assert deck_mod._metric_value_text(12.5, "eventPoints") == "12.5"
    assert deck_mod._percent_text(0.125) == "12.5%"


def test_parse_deck_caps_cards_and_name() -> None:
    cards = [
        {
            "slotIndex": i,
            "memberCard": {"cardId": 100000 + i, "awakeCount": 1, "cardRank": 2},
            "supportCard": {"cardId": 200000 + i, "rank": 3},
        }
        for i in range(5000)
    ]
    cards.reverse()
    deck = profile_mod.parse_deck(
        {"name": "长" * 500, "totalPower": 10**400, "cards": cards}
    )
    assert deck is not None
    assert len(deck.slots) == profile_mod.MAX_DECK_SLOTS
    assert [slot.member_card_id for slot in deck.slots] == [
        100000 + i for i in range(profile_mod.MAX_DECK_SLOTS)
    ]
    assert deck.name == "长" * 64
    assert deck.total_power == 0
