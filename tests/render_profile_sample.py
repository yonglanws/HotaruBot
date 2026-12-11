"""Renders one realistic profile card to tests/output for visual review.

Usage (from the plugin directory):
    python tests/render_profile_sample.py [region]

The fixture uses the cached masterdata/assets; character ranks, owned cards,
song progress and band progression are synthetic so the sample stays
reproducible offline. Drop a 1224×688 profile card page at
``tests/output/profile-bg.png`` to use it as the background (the sample renders
the dark fallback when it is absent).
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.star" in sys.modules:
        return
    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("render.profile")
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

from astrbot_plugin_bdon.bdon.constants import (  # noqa: E402
    DEFAULT_ASSET_BASE,
    DEFAULT_DATA_SOURCES,
)
from astrbot_plugin_bdon.bdon.masterdata import MasterDataManager  # noqa: E402
from astrbot_plugin_bdon.bdon.profile import (  # noqa: E402
    DeckSlot,
    EventDeck,
    PlayerProfile,
    ProfileBundle,
    card_data_uri,
)
from astrbot_plugin_bdon.bdon.render import PageRenderer, RenderService  # noqa: E402
from astrbot_plugin_bdon.bdon.save import OwnedCard, SaveSummary  # noqa: E402
from astrbot_plugin_bdon.main import BdonPlugin  # noqa: E402

T2I_ENDPOINT = "http://127.0.0.1:8999"
OUTPUT = ROOT / "tests" / "output"
DATA = ROOT / "tests" / ".data"
BACKGROUND = OUTPUT / "profile-bg.png"


def _song_progress(charts) -> dict[tuple[int, str], int]:
    progress: dict[tuple[int, str], int] = {}
    for index, (song_id, difficulty, _label, _value) in enumerate(charts):
        bucket = index % 20
        status = 3 if bucket < 12 else 2 if bucket < 16 else 1 if bucket < 19 else 0
        if status:
            progress[(song_id, difficulty)] = status
    return progress


def _high_scores(dataset) -> dict[int, int]:
    """A plausible best-score spread: SS for two bands, S for two, A for one."""
    target = {1: 4, 2: 4, 3: 3, 4: 3, 5: 2}
    scores: dict[int, int] = {}
    for song in dataset.songs:
        ranks = song.score_ranks
        if not ranks:
            continue
        index = min(target.get(song.band_id, 3), len(ranks) - 1)
        scores[song.id] = ranks[index].required + 60_000
    return scores


def _high_score_ratings(dataset) -> dict[int, int]:
    """A per-band rating spread that lands on bronze/silver/gold steps."""
    base = {1: 3200, 2: 7600, 3: 2400, 4: 2400, 5: 2200}
    return {
        song.id: base.get(song.band_id, 2500) + (song.id % 5) * 120
        for song in dataset.songs
    }


async def main(region: str) -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    manager = MasterDataManager(
        data_dir=DATA,
        asset_base=DEFAULT_ASSET_BASE,
        sources=list(DEFAULT_DATA_SOURCES),
        timeout=90,
    )
    await manager.sync_region(region, force=False)
    script = "simplified" if region == "tw" else "traditional"
    dataset = await manager.get_dataset(region, script)
    print(
        "loaded:",
        len(dataset.songs),
        "songs,",
        len(dataset.cards),
        "cards,",
        len(dataset.characters),
        "characters",
    )

    plugin = BdonPlugin(None, {})
    plugin.manager = manager

    favorite = dataset.cards[0]
    profile = PlayerProfile(
        region=region,
        profile_id="21111111111" if region == "tw" else "123456789",
        player_id="player-1",
        name="慵懒午睡",
        rank_exp=21_129_900,
        last_updated_at=int(time.time()),
        profile_card_name="Set1",
        profile_card_pages=9,
        favorite_card_id=favorite.id,
        favorite_awake=5,
        favorite_card_rank=5,
        favorite_live_skill=5,
        favorite_performance_skill=5,
    )
    deck_cards = dataset.cards[:5]
    supports = dataset.supports[:5]
    deck = EventDeck(
        name="羁绊2",
        total_power=1_626_421,
        slots=[
            DeckSlot(
                member_card_id=card.id,
                member_awake=5,
                member_rank=5,
                support_card_id=supports[index].id if index < len(supports) else 0,
                support_rank=5,
            )
            for index, card in enumerate(deck_cards)
        ],
    )
    character_ranks = {
        character_id: 25 + (character_id * 7) % 26
        for character_id in dataset.characters
    }
    summary = SaveSummary(
        character_exps={},
        character_ranks=character_ranks,
        song_progress=_song_progress(plugin._song_charts(dataset)),
        high_scores=_high_scores(dataset),
        top_high_score_ratings=dict(
            sorted(
                _high_score_ratings(dataset).items(),
                key=lambda item: item[1],
                reverse=True,
            )[:50]
        ),
        song_high_score_ratings=_high_score_ratings(dataset),
        member_cards=[
            OwnedCard(card.id, 10**9, 5, 5) for card in dataset.cards
        ],
        support_cards=[
            OwnedCard(card.id, 10**9, 0, 5) for card in dataset.supports
        ],
        arena_ranks={1: 17, 2: 17, 3: 18, 4: 18, 5: 19},
        arena_lp={1: 400, 2: 400, 3: 800, 4: 800, 5: 1200},
        arena_present=True,
    )
    bundle = ProfileBundle(
        profile=profile,
        favorites=1234,
        level=165,
        deck=deck,
        fetched_at=time.time(),
        avatar_id=favorite.character_id,
    )
    background = (
        await asyncio.to_thread(card_data_uri, BACKGROUND.read_bytes())
        if BACKGROUND.is_file()
        else ""
    )
    context = plugin._profile_context(
        region, script, dataset, bundle, summary, background, ""
    )
    if background:
        cards = [{"page": 1, "src": background}]
        thumb_fallback = await asyncio.to_thread(
            card_data_uri, BACKGROUND.read_bytes(), size=(360, 202)
        )
        for page_num in range(2, min(profile.profile_card_pages, 5) + 1):
            extra = OUTPUT / f"profile-bg-{page_num}.png"
            src = (
                await asyncio.to_thread(card_data_uri, extra.read_bytes(), size=(360, 202))
                if extra.is_file()
                else thumb_fallback
            )
            if src:
                cards.append({"page": page_num, "src": src})
        context["profile_cards"] = cards
    renderer = PageRenderer(
        ROOT / "bdon" / "templates",
        RenderService(T2I_ENDPOINT, OUTPUT, timeout=180),
    )
    (OUTPUT / "profile-sample.html").write_text(
        renderer.html("profile.html", context), encoding="utf-8"
    )
    try:
        path = await renderer.render(
            "profile.html",
            context,
            width=1160,
            image_type="jpeg",
            quality=92,
            scale="high",
        )
        print("rendered ->", path, Path(path).stat().st_size, "bytes")
    finally:
        await renderer.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "tw"))
