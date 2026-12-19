"""Short command paths and recent deck results keep the existing save checks."""

from __future__ import annotations

import asyncio
import importlib
import json

import pytest

from test_cloud_and_deck import _FakeEvent, _sample_catalog, deck_mod, plugin_main

commands = importlib.import_module("astrbot_plugin_bdon.bdon.commands")
help_mod = importlib.import_module("astrbot_plugin_bdon.bdon.help")


async def _collect(gen):
    return [item async for item in gen]


@pytest.mark.parametrize("text, kind, args", [
    ("组卡 结果", "deck_result", ""),
    ("jp 组卡 结果 task-1", "deck_result", "task-1"),
    ("組卡 結果", "deck_result", ""),
    ("组卡 歌曲 迷星叫", "deck_songs", "迷星叫"),
    ("组卡 活动", "deck_events", ""),
    ("组卡 说明", "deck_guide", ""),
    ("组卡 活动4 迷星叫", "deck", "活动4 迷星叫"),
    ("组卡 挑战", "deck", "挑战"),
    ("组卡 综合力", "deck", "综合力"),
])
def test_grouped_deck_commands(text, kind, args):
    parsed = commands.parse_command(text, help_checker=help_mod.is_help_arg)
    assert parsed.kind == kind
    assert parsed.args == args


def test_empty_deck_is_a_short_menu_without_cloud(monkeypatch, tmp_path):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    reply, = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("jp 组卡"))))
    assert reply[0] == "plain"
    text = reply[1]
    for command in ("jp 组卡 迷星叫", "jp 组卡 挑战", "jp 组卡 综合力", "jp 组卡结果", "jp 组卡说明"):
        assert command in text
    assert len(text.splitlines()) <= 8
    assert "goal.kind" not in text and "great5" not in text


class _DeckCloud:
    def __init__(self):
        self.jobs = {}
        self.created = []
        self.lookups = []
        self.access_calls = []
        self.snapshot = 2

    async def list_bindings(self, platform, sender, *, region=None, **_):
        rows = [
            {"id": 7, "region": "tw", "profileId": "21111111111", "isPrimary": True},
            {"id": 8, "region": "jp", "profileId": "12345", "isPrimary": True},
        ]
        return [row for row in rows if not region or row["region"] == region]

    async def save_access(self, binding_id, *, actor, region):
        self.access_calls.append((actor.sender, region))
        profile = "12345" if region == "jp" else "21111111111"
        return plugin_main.SaveAccess(binding_id, region, profile, 1, self.snapshot, "fixture")

    async def deck_catalog(self, region):
        return _sample_catalog()

    async def create_deck_job(self, **kwargs):
        self.created.append(kwargs)
        job_id = f"task-{len(self.created)}"
        data = {
            "id": job_id, "status": "queued", "region": kwargs["region"],
            "bindingId": kwargs["binding_id"], "generation": 1,
            "snapshotVersion": self.snapshot, "proofVersion": "fixture",
        }
        self.jobs[job_id] = (kwargs["actor"].storage_key, data)
        return dict(data)

    async def get_deck_job(self, job_id, *, actor, region=None):
        self.lookups.append((job_id, actor.storage_key, region))
        owner, data = self.jobs[job_id]
        assert owner == actor.storage_key
        assert region is None or region == data["region"]
        return dict(data)


def _plugin(monkeypatch, tmp_path, cloud):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False, "deck_wait_seconds": 0})
    plugin._get_cloud_client = lambda: cloud
    return plugin


def _run(plugin, text, sender="user-a"):
    return asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent(text, sender))))


def test_simple_deck_defaults_and_short_wait_prompt(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    reply, = _run(plugin, "组卡 迷星叫")
    submitted, = cloud.created
    assert (submitted["binding_id"], submitted["event_id"], submitted["song_id"]) == (7, 4, 100001)
    assert submitted["difficulty"] == "expert" and submitted["goal"]["kind"] == "eventPoints"
    assert reply[0] == "plain" and "自动发送结果" in reply[1]
    assert "组卡结果" not in reply[1]
    assert "task-1" not in reply[1] and "queued" not in reply[1]
    assert len(reply[1].splitlines()) <= 2


@pytest.mark.parametrize("command, expected", [("组卡 挑战", "challenge"), ("组卡 综合力", "power")])
def test_short_presets_submit_without_a_song(monkeypatch, tmp_path, command, expected):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    _run(plugin, command)
    assert cloud.created[0]["goal"]["kind"] == expected


def test_latest_result_survives_restart_and_respects_region(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    _run(plugin, "组卡 迷星叫")
    _run(plugin, "jp 组卡 迷星叫")
    restarted = _plugin(monkeypatch, tmp_path, cloud)
    reply, = _run(restarted, "组卡 结果")
    assert "自动发送结果" in reply[1]
    assert cloud.lookups[-1][0] == "task-2" and cloud.lookups[-1][2] == "jp"
    _run(restarted, "tw 组卡结果")
    assert cloud.lookups[-1][0] == "task-1" and cloud.lookups[-1][2] == "tw"
    assert len(cloud.access_calls) >= 8


def test_latest_result_does_not_cross_senders_or_clouds(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    _run(plugin, "组卡 迷星叫", "user-a")
    reply, = _run(plugin, "组卡结果", "user-b")
    assert "没有" in reply[1] and "组卡 迷星叫" in reply[1]
    assert not cloud.lookups
    other = _plugin(monkeypatch, tmp_path, cloud)
    other.config["cloud_base"] = "https://different-cloud.example"
    reply, = _run(other, "组卡结果", "user-a")
    assert "没有" in reply[1] and not cloud.lookups


def test_explicit_result_id_does_not_replace_latest_submission(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    _run(plugin, "组卡 迷星叫")
    _run(plugin, "组卡 春日影")
    _run(plugin, "组卡结果 task-1")
    _run(plugin, "组卡结果")
    assert [call[0] for call in cloud.lookups] == ["task-1", "task-2"]


def test_latest_result_rejects_changed_snapshot(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    _run(plugin, "组卡 迷星叫")
    cloud.snapshot += 1
    reply, = _run(plugin, "组卡结果")
    assert "配对" in reply[1] or "核验" in reply[1]
    assert "还在" not in reply[1]


def test_latest_result_rechecks_before_delivery(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    _run(plugin, "组卡 迷星叫")

    async def rendered(data, **_):
        cloud.snapshot += 1
        return "text", "must-not-be-delivered"

    plugin._deck_reply = rendered
    reply, = _run(plugin, "组卡结果")
    assert "must-not-be-delivered" not in reply[1]
    assert "配对" in reply[1] or "核验" in reply[1]


def test_expired_latest_result_has_an_actionable_message(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    _run(plugin, "组卡 迷星叫")

    async def expired(*args, **kwargs):
        raise plugin_main.CloudError("fixture", status=404, code="not_found")

    cloud.get_deck_job = expired
    reply, = _run(plugin, "组卡结果")
    assert "过期" in reply[1] and "重新组卡" in reply[1]


def test_proof_required_from_deck_lookup_is_not_reported_as_pairing(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    _run(plugin, "组卡 迷星叫")

    async def denied(*args, **kwargs):
        raise plugin_main.CloudError("fixture", status=403, code="proof_required")

    cloud.get_deck_job = denied
    reply, = _run(plugin, "组卡结果")
    assert "过期" in reply[1] and "配对" not in reply[1]
    explicit, = _run(plugin, "组卡结果 task-1")
    assert "没有找到" in explicit[1] and "配对" not in explicit[1]


def test_deck_status_messages_hide_internal_job_details():
    for status in ("queued", "running", "unavailable", "failed"):
        text = deck_mod.deck_early_text({"id": "internal-job-id", "status": status, "error": "deck worker is unavailable"})
        assert "internal-job-id" not in text and "HANEOKA_WORKER" not in text
        assert "deck worker" not in text and len(text) < 120


def test_recent_deck_store_bounds_and_reference_only_payload(tmp_path):
    history = importlib.import_module("astrbot_plugin_bdon.bdon.deck_history")
    store = history.DeckHistoryStore(tmp_path / "recent.json", maxsize=2)

    async def scenario():
        await store.record("scope-a", "tw", "old")
        await store.record("scope-b", "tw", "middle")
        await store.record("scope-c", "jp", "new")
        assert await store.latest("scope-a") is None
        assert await store.latest("scope-c") == ("jp", "new")
        reopened = history.DeckHistoryStore(store.path, maxsize=2)
        assert await reopened.latest("scope-b", "tw") == ("tw", "middle")
        assert await reopened.latest("scope-c", "tw") is None

    asyncio.run(scenario())
    payload = json.loads(store.path.read_text(encoding="utf-8"))
    assert len(payload["entries"]) == 2
    assert all(set(entry) == {"scope", "region", "job", "updated"} for entry in payload["entries"])


def test_wait_rate_limit_keeps_job_for_watcher(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    lookups = 0

    async def limited(job_id, *, actor, region=None):
        nonlocal lookups
        lookups += 1
        raise plugin_main.CloudError(
            "rate", status=429, code="owner_verifier_rate_limited", retry_after=5
        )

    cloud.get_deck_job = limited
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    plugin.config["deck_wait_seconds"] = 1
    reply, = _run(plugin, "组卡 迷星叫")
    assert reply[0] == "plain"
    assert "正在组卡" in reply[1] and "自动发送结果" in reply[1]
    assert lookups == 1
    for task in list(plugin._deck_tasks.values()):
        task.cancel()


def test_transient_verifier_timeout_during_wait_keeps_job(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    lookups = 0

    async def transient(job_id, *, actor, region=None):
        nonlocal lookups
        lookups += 1
        assert actor.storage_key
        raise plugin_main.CloudError(
            "verifier down", status=503, code="owner_verifier_unavailable",
            request_id="req-171b4bfc",
        )

    cloud.get_deck_job = transient
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    plugin.config["deck_wait_seconds"] = 1
    reply, = _run(plugin, "组卡 迷星叫")
    assert reply[0] == "plain"
    assert "正在组卡" in reply[1] and "自动发送结果" in reply[1]
    assert "存档核验暂不可用" not in reply[1]
    assert lookups >= 1


def test_queued_deck_result_is_sent_automatically(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    monkeypatch.setattr(plugin, "_DECK_WATCH_DELAYS", (0.01,))
    sent = []

    async def scenario():
        event = _FakeEvent("组卡 迷星叫", "user-a")

        async def send(result):
            sent.append(result)

        async def fake_reply(data, *, script="simplified"):
            return "text", "队伍结果已生成"

        async def get_done(job_id, *, actor, region=None):
            owner, data = cloud.jobs[job_id]
            assert owner == actor.storage_key
            done = dict(data)
            done["status"] = "done"
            return done

        event.send = send
        plugin._deck_reply = fake_reply
        cloud.get_deck_job = get_done
        replies = [item async for item in plugin.on_bdon_message(event)]
        assert len(replies) == 1 and replies[0][0] == "plain"
        assert "正在组卡" in replies[0][1] and "自动发送结果" in replies[0][1]
        assert "组卡结果" not in replies[0][1]
        task = next(iter(plugin._deck_tasks.values()))
        await task
        assert sent == [("plain", "队伍结果已生成")]

    asyncio.run(scenario())


def test_background_transient_verifier_error_retries_and_delivers(monkeypatch, tmp_path):
    cloud = _DeckCloud()
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    monkeypatch.setattr(plugin, "_DECK_WATCH_DELAYS", (0.01,))
    calls = 0
    sent = []

    async def flaky(job_id, *, actor, region=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise plugin_main.CloudError(
                "verifier down", status=503, code="owner_verifier_unavailable",
                request_id="req-171b4bfc",
            )
        owner, data = cloud.jobs[job_id]
        assert owner == actor.storage_key
        done = dict(data)
        done["status"] = "done"
        return done

    async def scenario():
        event = _FakeEvent("组卡 迷星叫", "user-a")

        async def send(result):
            sent.append(result)

        async def fake_reply(data, *, script="simplified"):
            return "text", "自动送达"

        event.send = send
        plugin._deck_reply = fake_reply
        cloud.get_deck_job = flaky
        replies = [item async for item in plugin.on_bdon_message(event)]
        assert "正在组卡" in replies[0][1] and "存档核验暂不可用" not in replies[0][1]
        task = next(iter(plugin._deck_tasks.values()))
        await task
        assert calls >= 2
        assert sent == [("plain", "自动送达")]

    asyncio.run(scenario())


def test_proof_failure_during_wait_still_fails_closed(monkeypatch, tmp_path):
    cloud = _DeckCloud()

    async def denied(job_id, *, actor, region=None):
        raise plugin_main.CloudError("proof required", status=403, code="proof_required")

    cloud.get_deck_job = denied
    plugin = _plugin(monkeypatch, tmp_path, cloud)
    plugin.config["deck_wait_seconds"] = 1
    reply, = _run(plugin, "组卡 迷星叫")
    assert "配对" in reply[1] or "核验" in reply[1]
    assert "正在组卡" not in reply[1]
