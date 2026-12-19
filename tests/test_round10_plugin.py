"""Round 10 plugin fixes: runtime bounds, error UX and render budgets."""

from __future__ import annotations

import asyncio
import base64
import importlib
import io
import json
import os
import struct
import threading
import types
from pathlib import Path

import pytest

from test_cloud_and_deck import _FakeEvent, plugin_main
from test_ranking_history import _FailingRenderer, _FakeCloud, _collect

ROOT = Path(__file__).resolve().parents[1]

chart_stats = importlib.import_module("astrbot_plugin_bdon.bdon.chart_stats")
catalog_pages = importlib.import_module("astrbot_plugin_bdon.bdon.catalog_pages")
cloud_mod = importlib.import_module("astrbot_plugin_bdon.bdon.cloud")
render_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")
save_mod = importlib.import_module("astrbot_plugin_bdon.bdon.save")
story_mod = importlib.import_module("astrbot_plugin_bdon.bdon.story_summary")
constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _plugin(monkeypatch, tmp_path: Path, **config):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    return plugin_main.BdonPlugin(None, {"auto_sync": False, **config})


def _entry(value: int) -> dict:
    return {
        "source_key": "src",
        "prompt_version": story_mod.STORY_SUMMARY_PROMPT_VERSION,
        "generated_at": value,
        "summary": {"generated_at": value, "title": "t", "summary": "s"},
    }


def _write_music_cache(tmp_path: Path, payload: dict, *, age_seconds: float = 0.0) -> Path:
    path = chart_stats.music_data_cache_path(tmp_path, "tw")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    if age_seconds:
        stamp = os.path.getmtime(path) - age_seconds
        os.utime(path, (stamp, stamp))
    return path


def _music_payload(title: str) -> dict:
    return {"padding": "x" * 2048, "musics": [{"id": 100101, "title": title}]}


# -- save parsing / difficulty -------------------------------------------------


def test_summary_from_progression_ignores_malformed_collections() -> None:
    payload = {
        "characterExps": "not-a-dict",
        "songProgress": 7,
        "memberCards": 9,
        "supportCards": "nope",
        "deck": {"memberCardIds": 5, "supportCardIds": "x", "leaderMemberCardId": 1},
    }
    summary = save_mod.summary_from_progression(payload, (), ())
    assert summary.member_cards == []
    assert summary.support_cards == []
    assert summary.deck is None

    valid = save_mod.summary_from_progression(
        {
            "songProgress": [{"musicId": 1, "difficulty": "expert", "status": 2}],
            "memberCards": [{"masterId": 64, "exp": 5000, "awake": 2, "rank": 3}],
            "deck": {
                "memberCardIds": [64],
                "supportCardIds": [1],
                "leaderMemberCardId": 64,
                "name": "d",
                "source": "save",
            },
        },
        (),
        (),
    )
    assert valid.song_progress[(1, "expert")] == 2
    assert valid.member_cards[0].awake == 2 and valid.member_cards[0].rank == 3
    assert valid.deck is not None and valid.deck.member_card_ids[0] == 64


def test_resolve_difficulty_only_uses_index_when_raw_missing() -> None:
    assert save_mod._resolve_difficulty(None, 2) == "hard"
    assert save_mod._resolve_difficulty(1.5, 2) is None
    assert save_mod._resolve_difficulty(["bad"], 2) is None
    assert save_mod._resolve_difficulty(3, 2) == "expert"


# -- story summary bounds and store atomicity ---------------------------------


def test_story_metadata_truncates_to_episode_request_cap() -> None:
    episodes = [
        types.SimpleNamespace(
            episode_number=index,
            number=index,
            adv_id=20000 + index,
            kind="main",
            title=f"t{index}",
        )
        for index in range(70)
    ]
    event = types.SimpleNamespace(name="e", story_name="s", story_text="x", story_episodes=episodes)
    chapter = types.SimpleNamespace(id=1, name="c", band_name="b", description="d", is_special=False, episodes=episodes)
    job = types.SimpleNamespace(title="e", story_name="s", story_text="x", episodes=episodes)
    assert len(story_mod._episode_metadata(episodes)) == story_mod.MAX_EPISODES_PER_REQUEST
    assert len(story_mod.event_source_metadata(event)["episodes"]) == story_mod.MAX_EPISODES_PER_REQUEST
    assert len(story_mod.chapter_source_metadata(chapter)["episodes"]) == story_mod.MAX_EPISODES_PER_REQUEST
    assert len(story_mod._job_source_metadata(job)["episodes"]) == story_mod.MAX_EPISODES_PER_REQUEST


def test_extract_transcript_enforces_command_block_and_char_limits(monkeypatch) -> None:
    monkeypatch.setattr(story_mod, "MAX_TRANSCRIPT_COMMANDS", 4)
    monkeypatch.setattr(story_mod, "MAX_TRANSCRIPT_BLOCKS", 2)
    monkeypatch.setattr(story_mod, "MAX_TRANSCRIPT_CHARS", 40)
    commands = [
        {"cmd": "Talk", "lines": {"simplifiedChinese": "甲" * 30}, "TargetName": "a"},
        {"cmd": "Talk", "lines": {"simplifiedChinese": "乙" * 30}, "TargetName": "b"},
        {"cmd": "Talk", "lines": {"simplifiedChinese": "丙" * 30}, "TargetName": "c"},
        {"cmd": "Talk", "lines": {"simplifiedChinese": "丁" * 30}, "TargetName": "d"},
        {"cmd": "Talk", "lines": {"simplifiedChinese": "越过上限"}, "TargetName": "e"},
    ]
    transcript = story_mod.extract_transcript({"commands": commands, "text": {}}, ("zh-Hans",))
    assert len(transcript) <= 40
    assert "越过上限" not in transcript and "丙" not in transcript


def test_story_store_failed_persist_rolls_back_memory_and_file(tmp_path: Path) -> None:
    path = tmp_path / "summaries.json"
    store = story_mod.StorySummaryStore(path)
    asyncio.run(store.save("tw:event:1", _entry(1)))
    before = path.read_text(encoding="utf-8")

    real_replace = os.replace

    def failing_replace(src, dst):
        raise OSError("disk full")

    os.replace = failing_replace
    try:
        async def scenario() -> None:
            with pytest.raises(OSError):
                await store.save("tw:event:2", _entry(2))
            assert await store.load("tw:event:2") is None
            assert await store.load("tw:event:1") is not None

        asyncio.run(scenario())
    finally:
        os.replace = real_replace
    assert path.read_text(encoding="utf-8") == before


def test_story_store_lock_is_per_event_loop(tmp_path: Path) -> None:
    store = story_mod.StorySummaryStore(tmp_path / "summaries.json")
    locks: list[asyncio.Lock] = []

    async def grab() -> None:
        locks.append(store._lock())
        await store.save(f"k{len(locks)}", _entry(len(locks)))

    asyncio.run(grab())
    asyncio.run(grab())
    assert locks[0] is not locks[1]
    assert asyncio.run(store.load("k1")) is not None


# -- card box real progression fields -----------------------------------------


def test_card_box_maps_real_owned_card_fields() -> None:
    summary = save_mod.summary_from_progression(
        {"memberCards": [{"masterId": 64, "exp": 5000, "awake": 2, "rank": 3}]},
        (),
        (),
    )
    card = types.SimpleNamespace(
        id=64, rarity=4, title="测试卡", display_id=7, type_id=1,
        type_label="", search_text="测试卡", total_power=30000,
        character_name="角色", band_name="乐队",
    )
    dataset = types.SimpleNamespace(cards=[card], supports=[])
    box = catalog_pages.build_card_box_context(dataset, summary, "")
    item = box["items"][0]
    assert item["owned"] is True
    assert item["awake"] == 2 and item["rank"] == 3
    assert item["level"] is None and item["skill"] is None
    assert item["card"].id == 64


# -- catalog table prefetch ----------------------------------------------------


def test_catalog_builder_uses_prefetched_tables() -> None:
    class Manager:
        def read_table(self, *_args, **_kwargs):
            raise AssertionError("sync table read on prepared path")

    tables = {
        "MasterBandItem": [
            {"_id": 1, "_bandId": 1, "_displayOrder": 1, "_nameTextId": "n1", "_descriptionTextId": ""}
        ],
        "MasterBandItemLevel": [{"_bandItemId": 1, "_level": 5}],
        "MasterBandItemSkillEffect": [{"_bandItemId": 1, "_level": 1, "_effectValue": 1.0}],
        "MasterText": [{"_id": "n1", "_simplifiedChinese": "道具名"}],
    }
    band = types.SimpleNamespace(name="测试乐队", color="#0072C2")
    dataset = types.SimpleNamespace(bands={1: band})
    out = catalog_pages.build_band_items_context(
        Manager(), "tw", "simplified", dataset, "", tables=tables
    )
    assert out["items"][0]["name"] == "道具名"
    assert out["items"][0]["max_level"] == 5


def test_plugin_catalog_tables_prefetch_runs_off_event_loop(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path)
    threads: list[int] = []
    loop_threads: set[int] = set()

    class Manager:
        def read_table(self, _region, table):
            threads.append(threading.get_ident())
            return [{"_id": 1, "table": table}]

    plugin.manager = Manager()

    async def scenario():
        loop_threads.add(threading.get_ident())
        return await plugin._catalog_tables("tw", ("MasterText", "MasterDegree"))

    loaded = asyncio.run(scenario())
    assert set(loaded) == {"MasterText", "MasterDegree"}
    assert len(threads) == 2
    assert loop_threads.isdisjoint(threads)


# -- chart stats TTL / refresh safety -----------------------------------------


def test_music_refresh_does_not_overwrite_concurrent_force_refresh(
    tmp_path: Path, monkeypatch
) -> None:
    stale = _music_payload("旧缓存")
    background_payload = _music_payload("后台旧结果")
    forced_payload = _music_payload("强制新结果")
    path = _write_music_cache(tmp_path, stale, age_seconds=7 * 3600)
    background_started = asyncio.Event()
    release = asyncio.Event()
    calls = {"n": 0}

    async def fake_download(_url: str, _timeout: float):
        calls["n"] += 1
        if calls["n"] == 1:
            background_started.set()
            await release.wait()
            return background_payload, json.dumps(background_payload).encode("utf-8")
        return forced_payload, json.dumps(forced_payload).encode("utf-8")

    monkeypatch.setattr(chart_stats, "_download_music_data", fake_download)

    async def scenario():
        data = await chart_stats.load_music_data(tmp_path, "tw")
        assert data["musics"][0]["title"] == "旧缓存"
        await background_started.wait()
        forced = await chart_stats.load_music_data(tmp_path, "tw", force_refresh=True)
        assert forced["musics"][0]["title"] == "强制新结果"
        tasks = chart_stats._MUSIC_DATA_REFRESH_TASKS[asyncio.get_running_loop()]
        task = tasks[str(path)]
        release.set()
        await task

    asyncio.run(scenario())
    assert json.loads(path.read_text(encoding="utf-8"))["musics"][0]["title"] == "强制新结果"


def test_cancel_music_refresh_tasks_is_per_loop(tmp_path: Path, monkeypatch) -> None:
    _write_music_cache(tmp_path, _music_payload("旧缓存"), age_seconds=7 * 3600)
    gate = asyncio.Event()

    async def slow_download(_url: str, _timeout: float):
        await gate.wait()
        return _music_payload("新"), json.dumps(_music_payload("新")).encode("utf-8")

    monkeypatch.setattr(chart_stats, "_download_music_data", slow_download)

    async def scenario():
        await chart_stats.load_music_data(tmp_path, "tw")
        loop = asyncio.get_running_loop()
        task = next(iter(chart_stats._MUSIC_DATA_REFRESH_TASKS[loop].values()))
        chart_stats.cancel_music_data_refresh_tasks()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()
        assert loop not in chart_stats._MUSIC_DATA_REFRESH_TASKS

    asyncio.run(scenario())


def test_music_download_decodes_off_event_loop(monkeypatch) -> None:
    threads: list[int] = []

    class _Response:
        status = 200
        headers = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def read(self):
            return json.dumps(_music_payload("线程")).encode("utf-8")

    class _Session:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def get(self, _url):
            return _Response()

    monkeypatch.setattr(chart_stats.aiohttp, "ClientSession", _Session)
    original = chart_stats._decode_music_data_payload

    def tracking_decode(raw):
        threads.append(threading.get_ident())
        return original(raw)

    monkeypatch.setattr(chart_stats, "_decode_music_data_payload", tracking_decode)

    async def scenario():
        loop_thread = threading.get_ident()
        data, _raw = await chart_stats._download_music_data("https://example.invalid/x", 1.0)
        return loop_thread, data

    loop_thread, data = asyncio.run(scenario())
    assert data["musics"][0]["title"] == "线程"
    assert threads and loop_thread not in threads


# -- render WebP bomb and endpoint fallback -----------------------------------


def test_webp_or_original_rejects_decompression_bomb_webp() -> None:
    payload = (
        bytes([0])
        + b"\x00\x00\x00"
        + (50_000 - 1).to_bytes(3, "little")
        + (50_000 - 1).to_bytes(3, "little")
    )
    body = b"WEBP" + b"VP8X" + struct.pack("<I", len(payload)) + payload
    webp = b"RIFF" + struct.pack("<I", len(body)) + body
    with pytest.raises(render_mod.RenderError):
        render_mod._webp_or_original(webp, 90)


def test_render_post_falls_back_on_http_error_and_keeps_diagnostic(monkeypatch, tmp_path: Path) -> None:
    class _Response:
        def __init__(self, status: int, body: bytes = b"", content_type: str = ""):
            self.status = status
            self._body = body
            self.headers = {"Content-Type": content_type}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def read(self):
            return self._body

    class _Session:
        closed = False

        def __init__(self, responses):
            self.responses = list(responses)
            self.calls: list[str] = []

        def post(self, url, **_kwargs):
            self.calls.append(url)
            item = self.responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

    service = render_mod.RenderService("http://render.invalid", tmp_path)
    session = _Session([
        _Response(500, b"boom", "text/plain"),
        _Response(200, TINY_PNG, "image/png"),
    ])
    service._get_session = lambda: session  # type: ignore[method-assign]
    data, content_type = asyncio.run(service._post({"html": "x"}))
    assert data == TINY_PNG and content_type == "image/png"
    assert len(session.calls) == 2

    failing = _Session([
        _Response(500, b"boom", "text/plain"),
        ConnectionError("closed"),
    ])
    service._get_session = lambda: failing  # type: ignore[method-assign]
    with pytest.raises(render_mod.RenderError, match="HTTP 500"):
        asyncio.run(service._post({"html": "x"}))


# -- story summary render budget ----------------------------------------------


def test_worst_case_story_summary_payload_fits_render_budget() -> None:
    renderer = render_mod.PageRenderer(ROOT / "bdon" / "templates", None)
    font = (ROOT / "res" / "noto-ai.b64.txt").read_text(encoding="ascii").strip()
    quote = "'"
    context = {
        "region": constants.REGIONS["tw"],
        "script": "simplified",
        "script_label": constants.SCRIPT_LABELS["simplified"],
        "region_prefix": "",
        "command_label": "剧情总结",
        "accent": "#8F57B6",
        "page_width": constants.EVENT_WIDTH,
        "page_title": "x",
        "story_title": quote * 500,
        "story_name": quote * 500,
        "story_text": quote * 5000,
        "story_mode": "event",
        "story_chapter_id": 0,
        "story_chapter_kind": "",
        "story_chapter_band": "",
        "story_event": None,
        "episode_rows": [
            {
                "number": index,
                "title": quote * 500,
                "summary": quote * 2000,
                "available": True,
                "kind": "main",
                "kind_label": "",
                "adv_id": 10000 + index,
                "banner_url": "",
                "banner_fallback": "",
            }
            for index in range(100)
        ],
        "outline": quote * 4000,
        "overall_summary": quote * 8000,
        "summary_model": quote * 500,
        "generated_label": "",
        "refresh_command": "",
        "episode_count": 100,
        "available_count": 100,
    }
    html = render_mod.PageRenderer(ROOT / "bdon" / "templates", None).html(
        "story_summary.html", context
    )
    with_font = render_mod._inject_font_face(html, font, "400")
    options = render_mod.screenshot_options(
        constants.EVENT_WIDTH, "webp", 90, constants.LIST_SCALE, 120
    )
    body = json.dumps({"html": with_font, "options": options}).encode("utf-8")
    assert len(body) <= render_mod.MAX_RENDER_REQUEST_BYTES
    bounded = render_mod.bounded_story_summary_context(context)
    assert len(bounded["episode_rows"]) == story_mod.MAX_EPISODES_PER_REQUEST
    assert len(bounded["overall_summary"]) == story_mod.MAX_OVERALL_SUMMARY_CHARS


# -- ranking history visible error --------------------------------------------


def test_ranking_history_failure_is_visible_in_text_and_context(monkeypatch) -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.renderer = _FailingRenderer()  # type: ignore[assignment]
    cloud = _FakeCloud(
        line={"tiers": [{"rank": 1, "score": 1000}]},
        history_error=cloud_mod.CloudError("history down", status=504, code="ranking_timeout"),
    )
    plugin._get_cloud_client = lambda: cloud  # type: ignore[assignment]
    results = asyncio.run(
        _collect(
            plugin._handle_cloud_query(_FakeEvent("查榜 42 100"), "tw", "", "ranking", "42 100")
        )
    )
    assert results[0][0] == "plain"
    assert "历史曲线暂不可用，仅显示当前榜线" in results[0][1]

    context = plugin._ranking_context(
        "tw", "cn", "", "42", {"tiers": [{"rank": 1, "score": 1000}]}, "line",
        None, history_error=True,
    )
    assert context["history_error"] is True
    env = render_mod.PageRenderer(ROOT / "bdon" / "templates", None).env
    html = env.get_template("ranking.html").render(**context)
    assert "历史曲线暂不可用" in html


# -- deck error mapping and binding-link prompts ------------------------------


def test_deck_error_mapping_for_proof_and_queue_codes() -> None:
    proof = cloud_mod.CloudError("proof", status=403, code="proof_required")
    deck_text = plugin_main.BdonPlugin._save_profile_error_text(proof, deck=True)
    generic = plugin_main.BdonPlugin._save_profile_error_text(proof)
    assert "归属核验未通过" in deck_text and "重新组卡" in deck_text
    assert "尚未完成 MoeNotes 存档配对" in generic

    queue = cloud_mod.CloudError("full", status=429, code="deck_queue_full", retry_after=7)
    assert "队列已满" in plugin_main.BdonPlugin._save_profile_error_text(queue, deck=True)
    limit = cloud_mod.CloudError("limit", status=429, code="deck_user_limit", retry_after=9)
    assert "任务过多" in plugin_main.BdonPlugin._save_profile_error_text(limit, deck=True)


def test_binding_link_failure_prompts_handle_expired_and_disabled() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    expired = plugin._binding_link_failure_prompt(
        cloud_mod.CloudError("expired", code="expired"), prefix="/"
    )
    assert "过期" in expired.plain_text and "重新发送" in expired.plain_text
    disabled = plugin._binding_link_failure_prompt(
        cloud_mod.CloudError("disabled", status=503, code="binding_links_disabled"), prefix="/"
    )
    assert "未启用" in disabled.plain_text and "资料ID" in disabled.plain_text
    generic = plugin._binding_link_failure_prompt(
        cloud_mod.CloudError("down", status=503), prefix="/"
    )
    assert "配对服务暂不可用" in generic.plain_text and "未启用" not in generic.plain_text


# -- main handler bounds / profile card validation ----------------------------


def test_story_summary_args_accept_huge_digits_without_crashing() -> None:
    _query, _tokens, adv_id, refresh = plugin_main._parse_story_summary_args(
        "adv " + "9" * 5000
    )
    assert adv_id == 10_000_000_000 and refresh is False
    _query, _tokens, adv_id, _ = plugin_main._parse_story_summary_args("9" * 5000)
    assert adv_id == 10_000_000_000


def test_effective_score_rejects_invalid_or_out_of_range_bonus(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path)

    async def fake_dataset(_region, _script):
        return types.SimpleNamespace()

    plugin.manager.get_dataset = fake_dataset  # type: ignore[method-assign]

    async def run(args: str):
        return await _collect(
            plugin._handle_effective_score(
                _FakeEvent(f"实效 {args}"), "tw", "simplified", "", args
            )
        )

    huge = asyncio.run(run("迷星叫 ex " + "9" * 100 + "%"))
    assert huge and ("格式无效" in huge[0][1] or "0%~500%" in huge[0][1])
    too_high = asyncio.run(run("迷星叫 ex 600%"))
    assert too_high and "0%~500%" in too_high[0][1]


def test_profile_card_raw_validates_image_bytes(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path, profile_cooldown_seconds=0)

    class Client:
        def __init__(self, data: bytes):
            self.data = data

        async def card(self, _region, _profile_id, _page=1):
            return self.data

    import zlib

    def chunk(kind: bytes, payload: bytes) -> bytes:
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(
            ">I", zlib.crc32(body) & 0xFFFFFFFF
        )

    signature = bytes([0x89]) + b"PNG" + bytes([0x0D, 0x0A, 0x1A, 0x0A])
    png_bomb = (
        signature
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 50_000, 50_000, 8, 2, 0, 0, 0))
        + chunk(b"IEND", b"")
    )
    for bad in (b"not an image", b"\x89PNG\r\n\x1a\n", png_bomb):
        plugin._get_online_client = lambda bad=bad: Client(bad)  # type: ignore[method-assign]
        replies = asyncio.run(
            _collect(
                plugin._handle_profile_card_raw(
                    _FakeEvent("名片原图 21119987976"), "tw", "tw", "21119987976"
                )
            )
        )
        assert replies and replies[0][0] == "plain"
        assert "尺寸异常或无法识别" in replies[0][1]

    plugin._get_online_client = lambda: Client(TINY_PNG)  # type: ignore[method-assign]
    replies = asyncio.run(
        _collect(
            plugin._handle_profile_card_raw(
                _FakeEvent("名片原图 21119987976"), "tw", "tw", "21119987976"
            )
        )
    )
    assert replies and replies[0][0] == "image"


def test_character_rank_rows_and_render_version_tolerate_minimal_managers(
    monkeypatch, tmp_path: Path
) -> None:
    plugin = _plugin(monkeypatch, tmp_path)
    plugin.manager = types.SimpleNamespace()
    assert asyncio.run(plugin._character_rank_rows("tw", "simplified")) == []
    assert plugin._render_version({"region": constants.REGIONS["tw"]}) == 0


def test_card_raw_page_shortcut_surfaces_binding_lookup_error(monkeypatch, tmp_path: Path) -> None:
    plugin = _plugin(monkeypatch, tmp_path)

    class Client:
        async def card(self, *_args, **_kwargs):
            raise AssertionError("binding lookup failure must not fall back to a profile lookup")

    plugin._get_online_client = lambda: Client()  # type: ignore[method-assign]

    async def failing_binding(*_args, **_kwargs):
        raise cloud_mod.CloudError(
            "verifier down", status=503, code="owner_verifier_unavailable", request_id="req-abc-12345678"
        )

    plugin._resolve_user_binding = failing_binding  # type: ignore[method-assign]
    replies = asyncio.run(
        _collect(
            plugin._handle_profile_card_raw(
                _FakeEvent("名片原图 2"), "tw", "", "2"
            )
        )
    )
    assert replies and replies[0][0] == "plain"
    assert "存档核验暂不可用" in replies[0][1] and "12345678" in replies[0][1]
