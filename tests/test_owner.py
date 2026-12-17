import asyncio
import json
import sys
from functools import wraps
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_bdon.bdon.owner import SaveAccess, actor_from_event
from astrbot_plugin_bdon.bdon.profile import SaveBinding, ScopedBindingStore


def _run_async(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(test(*args, **kwargs))

    return run


def _event(*, adapter="onebot-a", bot="100", sender="101", private=True):
    return SimpleNamespace(
        get_platform_name=lambda: "onebot",
        get_platform_id=lambda: adapter,
        get_self_id=lambda: bot,
        get_sender_id=lambda: sender,
        get_group_id=lambda: "" if private else "200",
        is_private_chat=lambda: private,
    )


def test_actor_namespace_includes_adapter_and_bot():
    actor = actor_from_event(_event())
    assert actor == actor_from_event(_event())
    assert actor and actor.private and actor.sender == "101"
    assert actor.platform.startswith("bot:") and len(actor.platform) == 32
    assert actor.platform != actor_from_event(_event(adapter="onebot-b")).platform
    assert actor.platform != actor_from_event(_event(bot="102")).platform
    assert actor_from_event(_event(sender="")) is None
    assert actor_from_event(_event(bot="")) is None
    group_actor = actor_from_event(_event(private=False))
    assert group_actor and not group_actor.private and group_actor.group
    assert group_actor.headers("tw")["X-BDON-Audience"] == "group"
    event = _event()
    event.get_group_id = lambda: "200"
    contradictory = actor_from_event(event)
    assert contradictory and not contradictory.private and not contradictory.group
    del event.is_private_chat
    missing = actor_from_event(event)
    assert missing and not missing.private and not missing.group


def test_actor_headers_and_access_stamp_are_explicit():
    actor = actor_from_event(_event())
    assert actor.headers("jp") == {
        "X-BDON-Platform": actor.platform,
        "X-BDON-Sender": "101",
        "X-BDON-Region": "jp",
        "X-BDON-Audience": "private",
    }
    payload = {"bindingId": 5, "region": "jp", "profileId": "99", "generation": 2,
               "snapshotVersion": 0, "proofVersion": "verified-1"}
    access = SaveAccess.from_response(payload, 5, "jp")
    assert access and access.profile_id == "99" and access.snapshot_version == 0
    assert not access.stale and access.save_version == ""
    stale = SaveAccess.from_response({**payload, "stale": True, "saveVersion": "abc123"}, 5, "jp")
    assert stale and stale.stale and stale.save_version == "abc123"
    assert stale.matches(payload)  # stale/saveVersion do not change the pinned revision
    assert SaveAccess.from_response(payload, 5, "tw") is None
    assert SaveAccess.from_response({**payload, "snapshotVersion": False}, 5, "jp") is None
    assert SaveAccess.from_response({**payload, "proofVersion": ""}, 5, "jp") is None
    assert SaveAccess.from_response({**payload, "stale": 1}, 5, "jp") is None
    assert SaveAccess.from_response({**payload, "saveVersion": 7}, 5, "jp") is None


@_run_async
async def test_legacy_bookmarks_are_quarantined_and_unbind_is_durable(tmp_path):
    legacy = tmp_path / "profile_bindings.json"
    scoped = tmp_path / "profile_bindings_v2.json"
    legacy.write_text(json.dumps({"users": {"101": {"region": "tw", "profile_id": "21111111111",
                                                   "save_server": "intl", "unverified": "ignored"}}}), encoding="utf-8")
    actor = actor_from_event(_event())
    other = actor_from_event(_event(adapter="other"))
    store = ScopedBindingStore(scoped, legacy)
    await store.migrate()
    assert await store.get(actor, "tw") is None  # legacy has no adapter/Bot identity
    state = json.loads(scoped.read_text(encoding="utf-8"))
    assert state["legacyBookmarks"] == [{"region": "tw", "profile_id": "21111111111"}]
    await store.set(actor, SaveBinding("tw", "21111111111", "intl", ""))
    await store.set(actor, SaveBinding("jp", "25", "jp", ""))
    assert await store.get(other, "tw") is None
    assert await store.remove(actor, "jp")
    legacy.write_text('{"users":{"101":{"region":"jp","profile_id":"26"}}}', encoding="utf-8")
    reopened = ScopedBindingStore(scoped, legacy)
    await reopened.migrate()
    state = json.loads(scoped.read_text(encoding="utf-8"))
    assert state["legacyBookmarks"] == [{"region": "tw", "profile_id": "21111111111"}]
    assert state["unbound"][actor.storage_key] == ["jp"]
    assert await reopened.get(actor, "jp") is None
    assert (await reopened.get(actor, "tw")).profile_id == "21111111111"


async def _collect(results):
    return [reply async for reply in results]


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    from test_cloud_and_deck import plugin_main

    monkeypatch.setattr(plugin_main, "_data_dir", lambda _plugin_name: tmp_path)
    return plugin_main.BdonPlugin(None, {})


def _reply_event(**kwargs):
    event = _event(**kwargs)
    event.plain_result = lambda value: ("plain", value)
    event.image_result = lambda value: ("image", value)
    return event


@_run_async
async def test_explicit_region_cannot_fall_back_to_other_binding(plugin):
    async def list_bindings(*_args, **_kwargs):
        return [{"id": 1, "region": "tw", "profileId": "21111111111"}]

    cloud = SimpleNamespace(list_bindings=list_bindings)
    assert await plugin._resolve_cloud_binding(_reply_event(), cloud, "jp") is None
    row = await plugin._resolve_cloud_binding(_reply_event(), cloud)
    assert row and row["region"] == "tw"


@_run_async
async def test_group_private_access_stays_private_only(plugin):
    from astrbot_plugin_bdon.bdon.cloud import CloudError

    calls: list[str] = []

    async def save_access(*_args, **_kwargs):
        calls.append("access")
        return SaveAccess(8, "tw", "21111111111", 3, 2, "verified-1")

    cloud = SimpleNamespace(save_access=save_access)
    plugin._get_cloud_client = lambda: cloud
    event = _reply_event(private=False)
    actor = actor_from_event(event)
    with pytest.raises(CloudError) as exc:
        await plugin._private_access(event, cloud, actor, 8, "tw")
    assert exc.value.code == "proof_required"
    assert not calls
    access = await plugin._private_access(event, cloud, actor, 8, "tw", allow_group=True)
    assert access.binding_id == 8 and calls == ["access"]


@_run_async
async def test_group_deck_result_uses_group_audience(plugin):
    stamp = SaveAccess(8, "tw", "21111111111", 3, 2, "verified-1")
    seen: list[str] = []

    def assert_group_actor(options):
        actor = options["actor"]
        assert actor.group and not actor.private
        assert actor.headers("tw")["X-BDON-Audience"] == "group"

    async def get_job(job_id, **options):
        assert_group_actor(options)
        seen.append("job")
        return {"id": job_id, "bindingId": 8, "region": "tw", "generation": 3,
                "snapshotVersion": 2, "proofVersion": "verified-1", "status": "done"}

    async def save_access(binding_id, **options):
        assert_group_actor(options)
        assert binding_id == 8 and options["region"] == "tw"
        seen.append("access")
        return stamp

    async def render(*_args, **_kwargs):
        return "text", "group deck ok"

    cloud = SimpleNamespace(save_access=save_access, get_deck_job=get_job)
    plugin._get_cloud_client = lambda: cloud
    plugin._deck_reply = render
    replies = await _collect(plugin._handle_deck_command(
        _reply_event(private=False), "tw", "cn", "tw", "deck_result", "job"
    ))
    assert replies == [("plain", "group deck ok")]
    assert seen == ["job", "access", "access"]


@_run_async
async def test_stale_save_access_auto_imports(plugin):
    event = _reply_event()
    actor = actor_from_event(event)
    stale = SaveAccess(8, "tw", "21111111111", 3, 2, "verified-1", True, "old-version")
    fresh = SaveAccess(8, "tw", "21111111111", 3, 3, "verified-1", False, "new-version")
    calls: list[str] = []

    async def save_access(binding_id, *, actor, region):
        assert binding_id == 8 and region == "tw"
        return fresh if calls else stale

    async def import_save(binding_id, *, actor=None, region=None):
        assert binding_id == 8 and region == "tw"
        calls.append("import")
        return {"bindingId": binding_id, "region": region, "profileId": "21111111111",
                "generation": 3, "snapshotVersion": 3, "proofVersion": "verified-1"}

    cloud = SimpleNamespace(save_access=save_access, import_save=import_save)
    plugin._get_cloud_client = lambda: cloud
    current, data = await plugin._ensure_save_imported(event, cloud, actor, 8, "tw", access=stale)
    assert calls == ["import"] and current == fresh and data is not None
    assert current.matches(data) and not current.stale and current.save_version == "new-version"
    current, data = await plugin._ensure_save_imported(event, cloud, actor, 8, "tw", access=fresh)
    assert calls == ["import"] and current == fresh and data is None


@_run_async
async def test_group_deck_without_snapshot_asks_for_private_import(plugin):
    stamp = SaveAccess(8, "tw", "21111111111", 3, 0, "verified-1")
    created: list[dict] = []

    async def save_access(binding_id, **options):
        assert options["actor"].group and options["region"] == "tw"
        return stamp

    async def create_deck_job(**options):
        created.append(options)
        return {}

    async def binding_row(*_args, **_kwargs):
        return {"id": 8, "region": "tw", "profileId": "21111111111"}

    cloud = SimpleNamespace(save_access=save_access, create_deck_job=create_deck_job)
    plugin._get_cloud_client = lambda: cloud
    plugin._resolve_cloud_binding_slot = binding_row
    replies = await _collect(plugin._handle_deck_command(
        _reply_event(private=False), "tw", "cn", "", "deck", "迷星叫 ex 得分"
    ))
    assert len(replies) == 1 and replies[0][0] == "plain"
    assert "私聊" in replies[0][1] and "导入存档" in replies[0][1]
    assert "再回群组卡" in replies[0][1]
    assert not created


@_run_async
async def test_group_deck_with_stale_snapshot_asks_for_private_import(plugin):
    stamp = SaveAccess(8, "tw", "21111111111", 3, 2, "verified-1", True, "new-version")
    created: list[dict] = []

    async def save_access(binding_id, **options):
        assert options["actor"].group and options["region"] == "tw"
        return stamp

    async def create_deck_job(**options):
        created.append(options)
        return {}

    async def binding_row(*_args, **_kwargs):
        return {"id": 8, "region": "tw", "profileId": "21111111111"}

    cloud = SimpleNamespace(save_access=save_access, create_deck_job=create_deck_job)
    plugin._get_cloud_client = lambda: cloud
    plugin._resolve_cloud_binding_slot = binding_row
    replies = await _collect(plugin._handle_deck_command(
        _reply_event(private=False), "tw", "cn", "", "deck", "迷星叫 ex 得分"
    ))
    assert len(replies) == 1 and replies[0][0] == "plain"
    assert "私聊" in replies[0][1] and "导入存档" in replies[0][1]
    assert "再回群组卡" in replies[0][1]
    assert not created


@_run_async
async def test_group_deck_submit_uses_group_audience(plugin, monkeypatch):
    from test_cloud_and_deck import plugin_main

    stamp = SaveAccess(8, "tw", "21111111111", 3, 2, "verified-1")
    seen: list[str] = []

    def assert_group_actor(options):
        actor = options["actor"]
        assert actor.group and not actor.private
        assert actor.headers("tw")["X-BDON-Audience"] == "group"

    async def save_access(binding_id, **options):
        assert_group_actor(options)
        assert binding_id == 8 and options["region"] == "tw"
        seen.append("access")
        return stamp

    async def create_deck_job(**options):
        assert_group_actor(options)
        assert options["binding_id"] == 8 and options["region"] == "tw"
        seen.append("create")
        return {"id": "job-group", "bindingId": 8, "region": "tw", "generation": 3,
                "snapshotVersion": 2, "proofVersion": "verified-1", "status": "done"}

    async def catalog(_region):
        return {"_musics": {100001: {"id": 100001}}}

    async def binding_row(*_args, **_kwargs):
        return {"id": 8, "region": "tw", "profileId": "21111111111"}

    async def deck_reply(*_args, **_kwargs):
        return "text", "group deck done"

    monkeypatch.setattr(
        plugin_main,
        "parse_deck_args",
        lambda *_args, **_kwargs: {
            "eventId": 0,
            "songId": 100001,
            "difficulty": "expert",
            "goal": {"kind": "score"},
            "label": "得分",
            "subject": "迷星叫",
        },
    )
    cloud = SimpleNamespace(save_access=save_access, create_deck_job=create_deck_job)
    plugin._get_cloud_client = lambda: cloud
    plugin._deck_catalog = catalog
    plugin._resolve_cloud_binding_slot = binding_row
    plugin._deck_reply = deck_reply
    replies = await _collect(plugin._handle_deck_command(
        _reply_event(private=False), "tw", "cn", "", "deck", "迷星叫 ex 得分"
    ))
    assert replies == [("plain", "group deck done")]
    assert seen == ["access", "create", "access", "access"]


@_run_async
@pytest.mark.parametrize("render_result", ["image", "text"])
async def test_deck_result_rechecks_proof_after_preparing_reply(plugin, render_result):
    from astrbot_plugin_bdon.bdon.cloud import CloudError

    stamp = SaveAccess(8, "tw", "21111111111", 3, 2, "verified-1")
    verified = True
    checked = []

    async def get_job(job_id, **options):
        assert options["actor"].private and options["region"] == "tw"
        return {"id": job_id, "bindingId": 8, "region": "tw", "generation": 3,
                "snapshotVersion": 2, "proofVersion": "verified-1", "status": "done"}

    async def save_access(binding_id, **options):
        assert binding_id == 8 and options["actor"].private and options["region"] == "tw"
        checked.append(verified)
        if not verified:
            raise CloudError("unverified", status=403, code="proof_required")
        return stamp

    async def render(*_args, **_kwargs):
        nonlocal verified
        verified = False
        return render_result, "discard-me"

    cloud = SimpleNamespace(save_access=save_access, get_deck_job=get_job)
    plugin._get_cloud_client = lambda: cloud
    plugin._deck_reply = render
    replies = await _collect(plugin._handle_deck_command(
        _reply_event(), "tw", "cn", "tw", "deck_result", "job"
    ))
    assert checked == [True, False]
    assert len(replies) == 1 and replies[0][0] == "plain" and "discard-me" not in replies[0][1]


@_run_async
async def test_warm_summary_requires_live_matching_owner(plugin):
    from astrbot_plugin_bdon.bdon.cloud import CloudError

    holder = _reply_event()
    holder_actor = actor_from_event(holder)
    binding = SaveBinding("tw", "21111111111", "intl", "")
    stamp = SaveAccess(1, "tw", binding.profile_id, 1, 1, "fixture")
    revoked = False
    reads = 0

    async def save_access(_binding_id, *, actor, region):
        if revoked or actor != holder_actor:
            raise CloudError("unverified", status=403, code="proof_required")
        return stamp

    async def save_progression(binding_id, *, actor, region, refresh, auto_import):
        nonlocal reads
        assert not refresh and auto_import
        if revoked or actor != holder_actor:
            raise CloudError("unverified", status=403, code="proof_required")
        reads += 1
        return {"bindingId": binding_id, "region": region, "profileId": stamp.profile_id,
                "generation": stamp.generation, "snapshotVersion": stamp.snapshot_version,
                "proofVersion": stamp.proof_version, "characterExps": {"1": reads}}

    async def ranks(*_args):
        return [(1, 0)]

    cloud = SimpleNamespace(save_access=save_access, save_progression=save_progression)
    plugin._get_cloud_client = lambda: cloud
    plugin._character_rank_rows = ranks
    dataset = SimpleNamespace(characters={})

    async def summary(event):
        return await plugin._get_save_summary(event, actor_from_event(event), cloud, binding,
                                              dataset, "tw", "cn", cloud_binding_id=1)

    first, _ = await summary(holder)
    assert (await summary(holder))[0] is first and reads == 1
    with pytest.raises(CloudError, match="unverified"):
        await summary(_reply_event(adapter="other-adapter"))
    stamp = SaveAccess(1, "tw", binding.profile_id, 1, 2, "fixture")
    second, _ = await summary(holder)
    assert second is not first and reads == 2
    revoked = True
    with pytest.raises(CloudError, match="unverified"):
        await summary(holder)
    assert reads == 2


@_run_async
async def test_group_profile_context_uses_own_save_summary(plugin, tmp_path):
    seen = []
    calls = []

    async def public(*_args):
        return object()

    fake_summary = SimpleNamespace(issues=[])

    async def own_summary(*_args, **kwargs):
        calls.append(kwargs.get("allow_group"))
        return (fake_summary, None)

    async def render(_template, view, **_):
        seen.append(view)
        return tmp_path / "group.png"

    plugin._fetch_profile_bundle = plugin._profile_background = public
    plugin._get_save_summary = own_summary
    plugin._profile_context = lambda _r, _s, _d, _b, summary, _background, _note: {"summary": summary}
    plugin.renderer = SimpleNamespace(render=render)
    event = _reply_event(private=False)
    profile_id = "21111111111"
    replies = await _collect(plugin._handle_profile(
        event, object(), "fixture", SaveBinding("tw", profile_id, "intl", ""),
        1, "tw", "cn", "", object(), profile_id,
    ))
    assert [kind for kind, _ in replies] == ["image"]
    assert calls == [True]
    assert seen == [{"summary": fake_summary}]


@_run_async
async def test_migration_distinguishes_invalid_old_file_from_absence(tmp_path):
    legacy = tmp_path / "profile_bindings.json"
    scoped = tmp_path / "profile_bindings_v2.json"
    legacy.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        await ScopedBindingStore(scoped, legacy).migrate()
    assert not scoped.exists()
    legacy.unlink()
    await ScopedBindingStore(scoped, legacy).migrate()
    assert scoped.exists()
