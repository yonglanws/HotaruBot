import asyncio
from types import SimpleNamespace

from test_cloud_and_deck import plugin_main


def test_bundle_key_follows_event_and_a_partial_fetch_recovers(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {})
    monkeypatch.setattr(plugin_main.time, "time", lambda: 1000.0)
    events = [SimpleNamespace(id=42, status="ongoing")]
    dataset = SimpleNamespace(events=events)
    calls = []

    class Online:
        async def profile(self, region, profile_id):
            assert region == "tw"
            return SimpleNamespace(player_id="fixture-player")

        async def players(self, region, ids):
            return []

        async def favorites(self, region, player_id):
            calls.append("favorites")
            if calls.count("favorites") == 1:
                raise plugin_main.CloudError("fixture temporarily unavailable", status=503)
            return 3

        async def event_deck(self, region, event, player_id):
            calls.append(event)
            return SimpleNamespace(name=f"event-{event}")

    client = Online()

    async def scenario():
        async def bundle():
            return await plugin._fetch_profile_bundle(client, "tw", "21111111111", dataset)

        first = await bundle()
        assert first.favorites is None and first.deck.name == "event-42"
        second = await bundle()
        assert second.favorites == 3
        assert await bundle() is second
        events[0] = SimpleNamespace(id=43, status="ongoing")
        next_event = await bundle()
        assert next_event.event_id == 43 and next_event.deck.name == "event-43"

    asyncio.run(scenario())
    assert calls == ["favorites", 42, "favorites", 42, "favorites", 43]


def test_profile_render_key_ignores_clock_and_uses_region_generation(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {})
    generation = {"tw": 4, "jp": 1}
    calls = []

    def render_generation(region):
        calls.append(region)
        return generation.get(region, 0)

    plugin.manager = SimpleNamespace(asset_base="https://example.invalid", render_generation=render_generation,
                                     read_table=lambda *_: [])
    plugin._profile_bands = lambda *_: []
    plugin._profile_deck = lambda *_: None
    plugin._song_charts = lambda *_: []
    dataset = SimpleNamespace(cards=[], characters={}, events=[], bands={})
    from astrbot_plugin_bdon.bdon.cloud import parse_cloud_profile

    player = parse_cloud_profile({"name": "Fixture"}, "tw", "21111111111")
    bundle = plugin_main.ProfileBundle(player, 0, None, None, 10)
    clock = "10:00"
    monkeypatch.setattr(plugin_main, "now_label", lambda _: clock)

    def key():
        context = plugin._profile_context("tw", "cn", dataset, bundle, None, "", "")
        assert context["region"].key == "tw" and "dt" not in context
        return plugin.renderer._cache_key("profile.html", context, 1160, "jpeg", 92, "high", ("font", "icons"))

    first = key()
    clock = "10:01"
    assert first is not None and key() == first
    generation["tw"] += 1  # Same visible fields and resource version, fresh data generation.
    assert key() != first and calls == ["tw", "tw", "tw"]


def test_bundle_event_deck_502_backs_off_globally(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {})
    dataset = SimpleNamespace(events=[SimpleNamespace(id=42, status="ongoing")])
    calls = []

    class Online:
        async def profile(self, region, profile_id):
            return SimpleNamespace(player_id="fixture-player", profile_id=profile_id)

        async def players(self, region, ids):
            return []

        async def favorites(self, region, player_id):
            return 0

        async def event_deck(self, region, event, player_id):
            calls.append(player_id)
            raise plugin_main.CloudError("upstream failure", status=502, code="upstream")

    client = Online()

    async def scenario():
        first = await plugin._fetch_profile_bundle(client, "tw", "21111111111", dataset)
        second = await plugin._fetch_profile_bundle(client, "tw", "22222222222", dataset)
        assert first.deck is None and second.deck is None
        assert not first.complete and not second.complete

    asyncio.run(scenario())
    assert calls == ["fixture-player"]


def test_bundle_cancellation_cancels_players_task(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {})
    dataset = SimpleNamespace(events=[])
    profile_started = asyncio.Event()
    players_cancelled = asyncio.Event()
    release = asyncio.Event()

    class Online:
        async def profile(self, region, profile_id):
            profile_started.set()
            await release.wait()

        async def players(self, region, ids):
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                players_cancelled.set()
                raise

    async def scenario():
        task = asyncio.create_task(
            plugin._fetch_profile_bundle(Online(), "tw", "21111111111", dataset)
        )
        await profile_started.wait()
        await asyncio.sleep(0)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        try:
            await asyncio.wait_for(players_cancelled.wait(), 0.2)
        finally:
            for pending in asyncio.all_tasks():
                if pending is not asyncio.current_task() and not pending.done():
                    pending.cancel()
            await asyncio.gather(
                *(t for t in asyncio.all_tasks() if t is not asyncio.current_task()),
                return_exceptions=True,
            )
        assert players_cancelled.is_set()

    asyncio.run(scenario())
