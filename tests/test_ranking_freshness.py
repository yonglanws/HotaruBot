import asyncio

import pytest

from test_cloud_and_deck import plugin_main


class Ranking:
    def __init__(self, line, snapshot=None):
        self.line = line
        self.snapshot = snapshot
        self.calls = []

    async def ranking_line(self, _region, _event, _ranks):
        if isinstance(self.line, Exception):
            raise self.line
        return self.line

    async def event_ranking(self, region, event, ranks):
        self.calls.append((region, event, ranks))
        if isinstance(self.snapshot, Exception):
            raise self.snapshot
        return self.snapshot or {}


@pytest.mark.parametrize("tiers,ranks", [
    ([{"rank": 1, "missing": True}, {"rank": 10, "missing": True}], "1,10"),
    ([{"rank": 1, "score": 91, "delta": 3}, {"rank": 10, "missing": True}], "10"),
])
def test_snapshot_fills_requested_missing_tiers_only(monkeypatch, tiers, ranks):
    monkeypatch.setattr(plugin_main.time, "time", lambda: 1733753100.0)
    cloud = Ranking({"tiers": tiers, "stale": True}, {"ranking": [
        {"rank": 10, "point": 81, "profile": {"name": "fixture name"}},
        {"rank": 100, "point": 70},
    ]})
    source, data = asyncio.run(plugin_main._ranking_line_or_snapshot(cloud, "tw", 42, "1,10"))
    assert cloud.calls == [("tw", 42, ranks)]
    assert source == "line" and data["stale"] is True
    assert data["tiers"][0] == tiers[0]
    assert data["tiers"][1] == {"rank": 10, "score": 81, "source": "snapshot"}
    assert data["snapshotObservedAt"] == 1733753100
    text = plugin_main.BdonPlugin._format_ranking_line("tw", "42", data)
    assert "快照" in text and "过期" in text and "fixture name" not in text


def test_missing_tiers_stay_distinct_from_supplement_timeout(monkeypatch):
    monkeypatch.setattr(plugin_main, "_RANKING_SNAPSHOT_BUDGET", 0.01, raising=False)
    line = {"tiers": [{"rank": 1, "missing": True}]}
    cloud = Ranking(line)

    async def slow(region, event, ranks):
        cloud.calls.append((region, event, ranks))
        await asyncio.sleep(10)

    cloud.event_ranking = slow
    assert asyncio.run(plugin_main._ranking_line_or_snapshot(cloud, "tw", 42, "1")) == ("line", line)
    assert cloud.calls == [("tw", 42, "1")]


def test_stale_history_score_is_labeled_without_snapshot_request():
    line = {"tiers": [{"rank": 1, "score": 91}], "stale": True}
    cloud = Ranking(line)
    assert asyncio.run(plugin_main._ranking_line_or_snapshot(cloud, "tw", 42, "1")) == ("line", line)
    assert cloud.calls == []


@pytest.mark.parametrize("status", [400, 404, 429])
def test_rank_parameter_lookup_and_rate_limit_errors_are_not_masked(status):
    cloud = Ranking(plugin_main.CloudError("fixture", status=status))
    with pytest.raises(plugin_main.CloudError, match="fixture"):
        asyncio.run(plugin_main._ranking_line_or_snapshot(cloud, "tw", 42, "1"))
    assert cloud.calls == []
