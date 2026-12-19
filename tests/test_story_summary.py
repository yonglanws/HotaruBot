"""AI story summary: source parsing, LLM pipeline, cache, command and render."""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import io
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from test_cloud_and_deck import _FakeEvent, plugin_main

ROOT = Path(__file__).resolve().parents[1]
story_mod = __import__("astrbot_plugin_bdon.bdon.story_summary", fromlist=["story_summary"])
models_mod = __import__("astrbot_plugin_bdon.bdon.models", fromlist=["models"])
render_mod = __import__("astrbot_plugin_bdon.bdon.render", fromlist=["render"])
constants = __import__("astrbot_plugin_bdon.bdon.constants", fromlist=["constants"])


def _episode_payload(asset: str, lines: list[dict[str, Any]]) -> dict[str, Any]:
    text_rows: dict[str, Any] = {
        "adv_tomori": {"simplifiedChinese": "灯", "traditionalChinese": "燈", "japanese": "燈"},
        "adv_anon": {"simplifiedChinese": "爱音", "traditionalChinese": "愛音", "japanese": "愛音"},
        "adv_chat": {"simplifiedChinese": "萤同学", "japanese": "蛍さん"},
    }
    commands: list[dict[str, Any]] = []
    for index, item in enumerate(lines, 1):
        text_id = f"{asset}_{index}"
        text_rows[text_id] = item["text"]
        command: dict[str, Any] = {"cmd": item.get("cmd", "Talk"), "i": index}
        if item.get("speaker_ids"):
            command["TargetTextIDs"] = item["speaker_ids"]
        if item.get("target_name"):
            command["TargetName"] = item["target_name"]
        command["AdvTextID"] = text_id
        command["lines"] = item["text"]
        commands.append(command)
    return {"commands": commands, "text": text_rows}


def _asset_path(seed: str) -> str:
    return "assets/" + hashlib.sha256(seed.encode("utf-8")).hexdigest() + ".json.gz"


class FakeStorySite:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.requests: list[str] = []

    def add_episode(
        self,
        adv_id: int,
        *,
        seed: str = "v1",
        base: str = "https://story.invalid",
        title: str = "标题",
        lines: list[dict[str, Any]] | None = None,
    ) -> str:
        asset = f"adv_script_{adv_id}"
        payload = _episode_payload(
            asset,
            lines
            or [
                {
                    "speaker_ids": ["adv_tomori"],
                    "text": {"simplifiedChinese": f"{title}的原文内容{seed}"},
                }
            ],
        )
        asset_path = _asset_path(f"{adv_id}-{seed}")
        manifest = {
            "advId": adv_id,
            "format": "ournotes.story-manifest/2",
            "files": {"episode.json": {"asset": asset_path}},
            "story": {"titles": {"zh-Hans": title, "ja": title}},
        }
        self.files[f"{base}/stories/{adv_id}.json"] = json.dumps(manifest).encode("utf-8")
        self.files[f"{base}/{asset_path}"] = gzip.compress(
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
        )
        return asset_path

    async def fetch(self, url: str, max_bytes: int) -> bytes:
        self.requests.append(url)
        if url not in self.files:
            raise story_mod.StorySummaryError("not_found", "未找到该话剧情数据（可能尚未实装）。")
        data = self.files[url]
        if len(data) > max_bytes:
            raise story_mod.StorySummaryError("protocol", "剧情数据格式异常，请稍后重试。")
        return data


class FakeLLM:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, system_prompt: str, user_prompt: str) -> Any:
        self.calls.append((system_prompt, user_prompt))
        match = re.search(r"请用简体中文总结(?:Another |Extra )?第 (\d+) 话", user_prompt)
        if match:
            number = int(match.group(1))
            return story_mod.LLMResult(
                json.dumps(
                    {"title": f"第{number}话标题", "summary": f"第{number}话总结"},
                    ensure_ascii=False,
                ),
                model="fixture/model",
            )
        return story_mod.LLMResult(
            json.dumps({"outline": "整体概要", "summary": "整体总结"}, ensure_ascii=False),
            model="fixture/model",
        )


def _event(event_id: int = 7, episodes: list[Any] | None = None, name: str = "测试活动") -> Any:
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=event_id,
        name=name,
        story_name="测试章节",
        story_text="章节简介",
        search_text=f"{name} {event_id} 测试章节 测试活动",
        start_dt=now - timedelta(days=1),
        end_dt=now + timedelta(days=1),
        display_end_dt=now + timedelta(days=1),
        story_episodes=episodes
        if episodes is not None
        else [
            SimpleNamespace(
                episode_number=1,
                adv_id=10001,
                kind="main",
                title="第一话",
                banner_url="",
                banner_fallback="",
            ),
            SimpleNamespace(
                episode_number=2,
                adv_id=10002,
                kind="main",
                title="第二话",
                banner_url="",
                banner_fallback="",
            ),
        ],
    )


def test_extract_transcript_handles_speakers_locations_chat_and_rich_text() -> None:
    payload = _episode_payload(
        "adv_script_1",
        [
            {
                "speaker_ids": ["adv_tomori"],
                "target_name": "tomori",
                "text": {"simplifiedChinese": "你好<size=150%>！", "japanese": "こんにちは"},
            },
            {
                "speaker_ids": ["adv_tomori", "adv_anon"],
                "text": {"traditionalChinese": "一起走吧", "japanese": "行こう"},
            },
            {
                "target_name": "tomori",
                "text": {"simplifiedChinese": "只有模型名"},
            },
            {
                "text": {"simplifiedChinese": "旁白内容"},
            },
            {
                "cmd": "Location",
                "text": {"simplifiedChinese": "羽丘女子学园 中庭"},
            },
            {
                "cmd": "ChatTalk",
                "speaker_ids": ["adv_chat"],
                "text": {"simplifiedChinese": "辛苦了"},
            },
            {
                "cmd": "ChatTyping",
                "speaker_ids": ["adv_chat"],
                "text": {"simplifiedChinese": "明天见"},
            },
        ],
    )
    transcript = story_mod.extract_transcript(payload, ("zh-Hans", "zh-Hant", "ja"))
    assert "灯：你好！" in transcript
    assert "灯 & 爱音：一起走吧" in transcript
    assert "灯：只有模型名" in transcript
    assert "（旁白内容）" in transcript
    assert "【地点】羽丘女子学园 中庭" in transcript
    assert "[聊天] 萤同学：辛苦了" in transcript
    assert "[聊天] 萤同学：明天见" in transcript
    assert "<size" not in transcript


def test_episode_labels_distinguish_another_and_extra() -> None:
    assert story_mod.episode_label(2, "main") == "第 2 话"
    assert story_mod.episode_label(2, "another") == "Another 第 2 话"
    assert story_mod.episode_label(2, "extra") == "Extra 第 2 话"
    text = story_mod.format_summary_text(
        {
            "title": "活动",
            "episodes": [
                {"number": 1, "kind": "main", "title": "本篇", "summary": "s1", "available": True},
                {"number": 1, "kind": "another", "title": "支线", "summary": "s2", "available": True},
            ],
        }
    )
    assert "【第 1 话】本篇" in text
    assert "【Another 第 1 话】支线" in text


def test_manifest_and_asset_validation() -> None:
    path = _asset_path("ok")
    payload = {
        "advId": 10001,
        "format": "ournotes.story-manifest/2",
        "files": {"episode.json": {"asset": path}},
        "story": {"titles": {"zh-Hans": "标题"}},
    }
    parsed = story_mod.parse_manifest(payload, 10001)
    assert parsed["episode_asset"] == path
    assert parsed["titles"]["zh-Hans"] == "标题"

    for broken in (
        {**payload, "advId": 10002},
        {**payload, "format": "other"},
        {**payload, "files": {"episode.json": {"asset": "assets/../secret.json"}}},
        {**payload, "files": {}},
        "not-a-dict",
    ):
        with pytest.raises(story_mod.StorySummaryError):
            story_mod.parse_manifest(broken, 10001)

    raw = json.dumps({"ok": True}).encode("utf-8")
    assert story_mod.decode_story_asset(gzip.compress(raw), path) == raw
    with pytest.raises(story_mod.StorySummaryError):
        story_mod.decode_story_asset(b"not gzip", path)
    with pytest.raises(story_mod.StorySummaryError):
        story_mod.decode_story_asset(gzip.compress(b"x" * 2000), path, max_bytes=100)


def test_story_site_bases_for_jp_and_invalid_base() -> None:
    assert story_mod.story_site_bases("https://example.invalid/moenotes", "tw") == (
        "https://example.invalid/moenotes",
    )
    assert story_mod.story_site_bases("https://example.invalid/moenotes", "jp") == (
        "https://example.invalid/moenotes/jp",
        "https://example.invalid/moenotes",
    )
    with pytest.raises(story_mod.StorySummaryError):
        story_mod.story_site_bases("file:///tmp/story", "tw")


def test_summary_service_generates_caches_and_reuses_episode_summaries(tmp_path: Path) -> None:
    site = FakeStorySite()
    site.add_episode(10001, seed="v1", title="第一话原文")
    site.add_episode(10002, seed="v1", title="第二话原文")
    llm = FakeLLM()
    clock = {"now": 1000.0}
    store = story_mod.StorySummaryStore(tmp_path / "story_summaries.json")
    service = story_mod.StorySummaryService(
        store,
        site.fetch,
        llm,
        site_base="https://story.invalid",
        retries=2,
        clock=lambda: clock["now"],
    )
    event = _event()

    async def scenario() -> None:
        job = await service.prepare_event("tw", "simplified", event)
        assert job.key == "tw:simplified:event:7"
        assert job.title == "测试活动"
        assert len(job.episodes) == 2
        assert all(item.source is not None for item in job.episodes)
        assert "原文内容" in job.episodes[0].source.transcript
        assert await service.cached(job) is None

        entry = await service.generate(job)
        summary = entry["summary"]
        assert summary["outline"] == "整体概要"
        assert summary["summary"] == "整体总结"
        assert summary["model"] == "fixture/model"
        assert [ep["title"] for ep in summary["episodes"]] == ["第1话标题", "第2话标题"]
        assert [ep["summary"] for ep in summary["episodes"]] == ["第1话总结", "第2话总结"]
        assert len(llm.calls) == 3
        # The second episode prompt includes the first episode summary for continuity.
        assert "第1话标题" in llm.calls[1][1]
        # The final call sees both episode summaries.
        assert "第1话总结" in llm.calls[2][1] and "第2话总结" in llm.calls[2][1]
        saved = (tmp_path / "story_summaries.json").read_text(encoding="utf-8")
        assert "整体总结" in saved
        assert "原文内容" not in saved

        cached = await service.cached(job)
        assert cached is not None and cached["summary"]["summary"] == "整体总结"
        again = await service.generate(job)
        assert again["summary"]["summary"] == "整体总结"
        assert len(llm.calls) == 3

        clock["now"] = 2000.0
        refreshed = await service.generate(job, refresh=True)
        assert refreshed["summary"]["generated_at"] == 2000
        assert len(llm.calls) == 6

        # A changed episode invalidates the event key but keeps the unchanged
        # episode's cached summary, so only the changed episode and final call run.
        site.add_episode(10002, seed="v2", title="第二话改版")
        changed_job = await service.prepare_event("tw", "simplified", event)
        assert changed_job.source_key != job.source_key
        assert await service.cached(changed_job) is None
        before = len(llm.calls)
        changed_entry = await service.generate(changed_job)
        assert len(llm.calls) - before == 2
        assert changed_entry["summary"]["episodes"][0]["summary"] == "第1话总结"
        assert changed_entry["summary"]["episodes"][1]["summary"] == "第2话总结"

    asyncio.run(scenario())


def test_summary_service_marks_missing_episode_unavailable(tmp_path: Path) -> None:
    site = FakeStorySite()
    site.add_episode(10001, seed="v1", title="第一话原文")
    llm = FakeLLM()
    service = story_mod.StorySummaryService(
        story_mod.StorySummaryStore(tmp_path / "summaries.json"),
        site.fetch,
        llm,
        site_base="https://story.invalid",
    )
    event = _event()

    async def scenario() -> None:
        job = await service.prepare_event("tw", "simplified", event)
        assert job.episodes[1].source is None
        assert job.episodes[1].unavailable
        entry = await service.generate(job)
        episodes = entry["summary"]["episodes"]
        assert episodes[0]["available"] is True
        assert episodes[1]["available"] is False
        assert episodes[1]["summary"] == ""
        assert len(llm.calls) == 2
        text = story_mod.format_summary_text(entry["summary"], refresh_hint="刷新：剧情总结 7 刷新")
        assert "本话剧情暂未收录" in text
        assert "整体总结" in text
        assert "刷新：剧情总结 7 刷新" in text

    asyncio.run(scenario())


def test_summary_service_retries_invalid_json_and_does_not_retry_no_provider(
    tmp_path: Path,
) -> None:
    site = FakeStorySite()
    site.add_episode(10001, seed="v1", title="第一话")
    event = _event(episodes=[SimpleNamespace(
        episode_number=1, adv_id=10001, kind="main", title="第一话",
        banner_url="", banner_fallback="",
    )])

    class FlakyLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def __call__(self, system_prompt: str, user_prompt: str) -> str:
            self.calls += 1
            if self.calls == 1:
                return "not json"
            if "请用简体中文总结" in user_prompt and "第" in user_prompt:
                return json.dumps({"title": "标题", "summary": "总结"}, ensure_ascii=False)
            return json.dumps({"outline": "概要", "summary": "总总结"}, ensure_ascii=False)

    flaky = FlakyLLM()
    service = story_mod.StorySummaryService(
        story_mod.StorySummaryStore(tmp_path / "flaky.json"),
        site.fetch,
        flaky,
        site_base="https://story.invalid",
        retries=2,
    )

    async def scenario() -> None:
        job = await service.prepare_event("tw", "simplified", event)
        entry = await service.generate(job)
        assert entry["summary"]["summary"] == "总总结"
        assert flaky.calls == 3  # invalid episode reply, retried episode reply, final

    asyncio.run(scenario())

    class NoProviderLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def __call__(self, system_prompt: str, user_prompt: str) -> str:
            self.calls += 1
            raise story_mod.StorySummaryError("no_provider", "当前没有可用的 AI 模型。")

    no_provider = NoProviderLLM()
    service2 = story_mod.StorySummaryService(
        story_mod.StorySummaryStore(tmp_path / "noprovider.json"),
        site.fetch,
        no_provider,
        site_base="https://story.invalid",
        retries=2,
    )

    async def fail() -> None:
        job = await service2.prepare_event("tw", "simplified", event)
        with pytest.raises(story_mod.StorySummaryError) as excinfo:
            await service2.generate(job)
        assert excinfo.value.code == "no_provider"
        assert no_provider.calls == 1

    asyncio.run(fail())


def test_summary_service_jp_prefers_jp_site_and_falls_back(tmp_path: Path) -> None:
    site = FakeStorySite()
    # Only the international root has this episode; JP manifest 404s first.
    site.add_episode(10001, seed="v1", title="国际版标题", base="https://story.invalid")
    llm = FakeLLM()
    service = story_mod.StorySummaryService(
        story_mod.StorySummaryStore(tmp_path / "jp.json"),
        site.fetch,
        llm,
        site_base="https://story.invalid",
    )
    event = _event(episodes=[SimpleNamespace(
        episode_number=1, adv_id=10001, kind="main", title="日文标题",
        banner_url="", banner_fallback="",
    )])

    async def scenario() -> None:
        job = await service.prepare_event("jp", "simplified", event)
        assert job.episodes[0].source is not None
        assert any("/jp/stories/10001.json" in url for url in site.requests)
        assert any(url == "https://story.invalid/stories/10001.json" for url in site.requests)

    asyncio.run(scenario())


def test_prepare_event_cancellation_cancels_sibling_fetches(tmp_path: Path) -> None:
    started = asyncio.Event()
    cancelled: list[str] = []

    async def fetch(url: str, max_bytes: int) -> bytes:
        if "stories/" in url:
            started.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.append(url)
                raise
        raise story_mod.StorySummaryError("not_found", "missing")

    service = story_mod.StorySummaryService(
        story_mod.StorySummaryStore(tmp_path / "cancel.json"),
        fetch,
        FakeLLM(),
        site_base="https://story.invalid",
    )
    event = _event()

    async def scenario() -> None:
        task = asyncio.create_task(service.prepare_event("tw", "simplified", event))
        await started.wait()
        await asyncio.sleep(0)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0)
        assert len(cancelled) >= 1

    asyncio.run(scenario())


def test_store_persists_validates_and_bounds_entries(tmp_path: Path) -> None:
    path = tmp_path / "summaries.json"
    store = story_mod.StorySummaryStore(path, max_entries=2)
    entry = lambda value: {
        "source_key": "src",
        "prompt_version": story_mod.STORY_SUMMARY_PROMPT_VERSION,
        "generated_at": value,
        "summary": {"generated_at": value, "title": "t", "summary": "s"},
    }

    async def scenario() -> None:
        await store.save("tw:event:1", entry(1))
        await store.save("tw:event:2", entry(2))
        await store.save("tw:event:3", entry(3))
        assert await store.get("tw:event:1", source_key="src", prompt_version=story_mod.STORY_SUMMARY_PROMPT_VERSION) is None
        assert (await store.get("tw:event:3", source_key="src", prompt_version=story_mod.STORY_SUMMARY_PROMPT_VERSION))["summary"]["title"] == "t"
        assert await store.get("tw:event:3", source_key="other", prompt_version=story_mod.STORY_SUMMARY_PROMPT_VERSION) is None
        reopened = story_mod.StorySummaryStore(path)
        assert await reopened.load("tw:event:2") is not None

    asyncio.run(scenario())
    path.write_text("{broken", encoding="utf-8")
    broken = story_mod.StorySummaryStore(path)
    assert asyncio.run(broken.load("tw:event:2")) is None


def test_astrbot_llm_adapter_uses_provider_without_history() -> None:
    calls: list[dict[str, Any]] = []

    class Provider:
        def meta(self) -> Any:
            return SimpleNamespace(id="fixture-provider", model="fixture-model")

        async def text_chat(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return SimpleNamespace(completion_text="回复")

    class Context:
        def __init__(self) -> None:
            self.provider = Provider()

        async def get_using_provider_async(self) -> Any:
            return self.provider

        def get_provider_by_id(self, provider_id: str) -> Any:
            return self.provider if provider_id == "fixture-provider" else None

    result = asyncio.run(story_mod.AstrBotLLM(Context())("系统", "用户"))
    assert result.text == "回复"
    assert result.model == "fixture-provider · fixture-model"
    assert calls == [{"prompt": "用户", "system_prompt": "系统"}]

    configured = asyncio.run(
        story_mod.AstrBotLLM(Context(), "fixture-provider")("系统", "用户")
    )
    assert configured.text == "回复"
    with pytest.raises(story_mod.StorySummaryError) as excinfo:
        asyncio.run(story_mod.AstrBotLLM(Context(), "missing")("系统", "用户"))
    assert excinfo.value.code == "no_provider"
    with pytest.raises(story_mod.StorySummaryError) as excinfo:
        asyncio.run(story_mod.AstrBotLLM(None)("系统", "用户"))
    assert excinfo.value.code == "no_provider"

    class BrokenProvider:
        def meta(self) -> Any:
            return SimpleNamespace(id="broken", model="m")

        async def text_chat(self, **kwargs: Any) -> Any:
            raise RuntimeError("secret-key-should-not-leak")

    class BrokenContext:
        def get_provider_by_id(self, provider_id: str) -> Any:
            return BrokenProvider()

    with pytest.raises(story_mod.StorySummaryError) as excinfo:
        asyncio.run(story_mod.AstrBotLLM(BrokenContext(), "broken")("系统", "用户"))
    assert "secret-key-should-not-leak" not in str(excinfo.value)


def test_story_summary_template_renders_and_escapes_model_output() -> None:
    renderer = render_mod.PageRenderer(ROOT / "bdon" / "templates", None)
    renderer.font_face = ""
    summary = {
        "title": "测试活动",
        "story_name": "测试章节",
        "story_text": "章节简介",
        "outline": "概要 <script>alert(1)</script>",
        "summary": "总总结 & 结尾",
        "episodes": [
            {
                "number": 1,
                "adv_id": 10001,
                "kind": "main",
                "title": "第一话 <b>标题</b>",
                "summary": "第一话总结",
                "available": True,
            },
            {
                "number": 2,
                "adv_id": 10002,
                "kind": "main",
                "title": "第二话",
                "summary": "",
                "available": False,
            },
        ],
        "model": "fixture/model",
        "generated_at": 1766000000,
    }
    context = {
        "region": constants.REGIONS["tw"],
        "script": "simplified",
        "script_label": "简体",
        "region_prefix": "",
        "command_label": "剧情总结",
        "accent": "#8F57B6",
        "page_width": constants.EVENT_WIDTH,
        "page_title": "繁中服 · 剧情总结",
        "story_event": None,
        "story_mode": "event",
        "story_summary": summary,
        "episode_rows": [
            {
                **item,
                "kind_label": "",
                "banner_url": "",
                "banner_fallback": "",
            }
            for item in summary["episodes"]
        ],
        "outline": summary["outline"],
        "overall_summary": summary["summary"],
        "story_title": summary["title"],
        "story_name": summary["story_name"],
        "story_text": summary["story_text"],
        "summary_model": summary["model"],
        "generated_label": "2026-12-18 10:00",
        "refresh_command": "剧情总结 7 刷新",
        "episode_count": 2,
        "available_count": 1,
    }
    html = renderer.html("story_summary.html", context)
    assert "剧透警告" in html
    assert "AI 剧情总结" in html
    assert "第一话总结" in html
    assert "本话剧情暂未收录" in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html
    assert "&lt;b&gt;标题&lt;/b&gt;" in html
    assert "「剧情总结 7 刷新」" in html
    assert "「刷新：剧情总结 7 刷新」" not in html

    ai_payload = (ROOT / "res" / "noto-ai.b64.txt").read_text(encoding="ascii").strip()
    html_with_font = render_mod._inject_font_face(html, ai_payload, "400")
    options = render_mod.screenshot_options(
        context["page_width"], "webp", 90, constants.LIST_SCALE, 120
    )
    request_body = json.dumps({"html": html_with_font, "options": options}).encode("utf-8")
    assert len(request_body) <= 2 * 1024 * 1024


def _make_plugin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(
        None,
        {
            "auto_sync": False,
            "story_summary_cooldown_seconds": 0,
            "story_summary_timeout": 30,
            "story_site_base": "https://story.invalid",
        },
    )
    site = FakeStorySite()
    site.add_episode(10001, seed="v1", title="第一话原文")
    site.add_episode(10002, seed="v1", title="第二话原文")
    llm = FakeLLM()
    plugin.story_summary_service.fetch_bytes = site.fetch
    plugin.story_summary_service.llm_call = llm
    plugin.story_summary_service.site_base = "https://story.invalid"
    return plugin, site, llm


def _install_dataset(
    plugin: Any, events: list[Any], story_chapters: list[Any] | None = None
) -> None:
    dataset = SimpleNamespace(events=events, story_chapters=story_chapters or [])
    plugin.manager.has_required_data = lambda region: True
    async def get_dataset(region: str, script: str) -> Any:
        return dataset
    plugin.manager.get_dataset = get_dataset


def _chapter(
    chapter_id: int,
    name: str,
    *,
    band_name: str = "MyGO!!!!!",
    is_special: bool = False,
    episodes: list[tuple[int, int, str]] | None = None,
) -> Any:
    rows = episodes or [(1, 10000, "第一话"), (2, 10001, "第二话")]
    return models_mod.StoryChapter(
        id=chapter_id,
        name=name,
        description="章节简介",
        band_id=1,
        band_name=band_name,
        is_special=is_special,
        episodes=[
            models_mod.EventStoryEpisode(
                episode_number=number,
                title=title,
                adv_id=adv_id,
            )
            for number, adv_id, title in rows
        ],
        search_text=f"{name} {band_name} {chapter_id}".lower(),
    )


def _install_renderer(plugin: Any, tmp_path: Path) -> tuple[list[tuple[str, dict[str, Any], dict[str, Any]]], Path]:
    image_path = tmp_path / "summary.png"
    with Image.new("RGB", (20, 20), "white") as image:
        image.save(image_path, "PNG")
    captured: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    async def fake_render(template: str, context: dict[str, Any], **kwargs: Any) -> str:
        captured.append((template, context, kwargs))
        return str(image_path)

    plugin.renderer.render = fake_render
    return captured, image_path


async def _collect(gen: Any) -> list[Any]:
    return [item async for item in gen]


async def _collect_like_astrbot(gen: Any, event: Any) -> list[Any]:
    """Mimic AstrBot closing a stopped event's handler at its first yield.

    ``on_bdon_message`` calls ``event.stop_event()``; AstrBot's scheduler
    breaks out of the stage generator after the first yield, so any work
    placed after a yielded progress message would never run.
    """
    results: list[Any] = []
    try:
        async for item in gen:
            results.append(item)
            if event.stopped:
                break
    finally:
        await gen.aclose()
    return results


def test_story_summary_command_generates_caches_refreshes_and_renders(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plugin, site, llm = _make_plugin(monkeypatch, tmp_path)
    event = _event()
    _install_dataset(plugin, [event])
    captured, image_path = _install_renderer(plugin, tmp_path)

    first_event = _FakeEvent("剧情总结 7")
    first = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(first_event), first_event)
    )
    assert first_event.sent and first_event.sent[0][0] == "plain"
    assert "正在生成" in first_event.sent[0][1]
    assert first == [("image", str(image_path))]
    assert len(llm.calls) == 3
    template, context, kwargs = captured[-1]
    assert template == "story_summary.html"
    assert kwargs["width"] == constants.EVENT_WIDTH
    assert context["story_title"] == "测试活动"
    assert context["outline"] == "整体概要"
    assert context["overall_summary"] == "整体总结"
    assert len(context["episode_rows"]) == 2
    assert context["episode_rows"][0]["summary"] == "第1话总结"
    assert context["refresh_command"] == "剧情总结 7 刷新"

    second = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("剧情总结 7"))))
    assert len(second) == 1 and second[0] == ("image", str(image_path))
    assert len(llm.calls) == 3
    assert len(captured) == 2

    refresh_event = _FakeEvent("剧情总结 7 刷新")
    refreshed = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(refresh_event), refresh_event)
    )
    assert refresh_event.sent and "正在生成" in refresh_event.sent[0][1]
    assert refreshed[-1][0] == "image"
    assert len(llm.calls) == 6

    adv_event = _FakeEvent("剧情总结 #10001")
    adv = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(adv_event), adv_event)
    )
    assert adv[-1][0] == "image"
    assert len(llm.calls) == 8
    assert captured[-1][1]["story_mode"] == "adv"
    assert captured[-1][1]["refresh_command"] == "剧情总结 #10001 刷新"


def test_story_summary_command_multi_match_help_and_render_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plugin, site, llm = _make_plugin(monkeypatch, tmp_path)
    event_a = _event(7, name="测试活动甲")
    event_b = _event(8, name="测试活动乙")
    _install_dataset(plugin, [event_a, event_b])
    captured, image_path = _install_renderer(plugin, tmp_path)

    multi = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("剧情总结 测试活动"))))
    assert len(multi) == 1 and multi[0][0] == "plain"
    assert "#7" in multi[0][1] and "#8" in multi[0][1]
    assert not llm.calls

    help_result = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("剧情总结 help"))))
    assert len(help_result) == 1 and help_result[0][0] == "plain"
    assert "用法" in help_result[0][1] and "#ADV" in help_result[0][1]

    async def broken_render(template: str, context: dict[str, Any], **kwargs: Any) -> str:
        raise plugin_main.RenderError("offline")

    plugin.renderer.render = broken_render
    fallback_event = _FakeEvent("剧情总结 7")
    fallback = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(fallback_event), fallback_event)
    )
    assert fallback_event.sent and "正在生成" in fallback_event.sent[0][1]
    assert fallback[-1][0] == "plain"
    assert "AI 剧情总结" in fallback[-1][1]
    assert "整体总结" in fallback[-1][1]
    assert "请勿转载" in fallback[-1][1]


def test_story_summary_command_no_provider_and_cooldown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plugin, site, llm = _make_plugin(monkeypatch, tmp_path)
    event_a = _event(7, name="测试活动甲")
    event_b = _event(8, name="测试活动乙")
    _install_dataset(plugin, [event_a, event_b])
    _install_renderer(plugin, tmp_path)

    async def no_provider(system_prompt: str, user_prompt: str) -> Any:
        raise story_mod.StorySummaryError("no_provider", "当前没有可用的 AI 模型。")

    plugin.story_summary_service.llm_call = no_provider
    failed = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("剧情总结 7"))))
    assert failed[-1][0] == "plain" and "没有可用的 AI 模型" in failed[-1][1]
    assert not (tmp_path / "story_summaries.json").exists()

    plugin.story_summary_service.llm_call = llm
    plugin.config["story_summary_cooldown_seconds"] = 60
    first = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("剧情总结 7"))))
    assert first[-1][0] == "image"
    # A cache hit never consumes or checks the generation cooldown.
    cached = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("剧情总结 7"))))
    assert cached[-1][0] == "image"
    blocked = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("剧情总结 8"))))
    assert len(blocked) == 1 and blocked[0][0] == "plain"
    assert "太频繁" in blocked[0][1]


def test_story_summary_main_story_listing_generation_and_progress(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plugin, site, llm = _make_plugin(monkeypatch, tmp_path)
    site.add_episode(10000, seed="v1", title="主线第一话")
    site.add_episode(10001, seed="v1", title="主线第二话")
    for adv_id in range(20000, 20006):
        site.add_episode(adv_id, seed="v1", title=f"长章节 {adv_id}")
    chapter = _chapter(1, "迷途之星，呐喊交织")
    special = _chapter(33, "Happy Birthday 26-27", band_name="", is_special=True, episodes=[(1, 10001, "特别篇")])
    long_chapter = _chapter(
        2,
        "虚幻的箱庭",
        band_name="Ave Mujica",
        episodes=[
            (index, 20000 + index - 1, f"长章节第 {index} 话")
            for index in range(1, 7)
        ],
    )
    _install_dataset(plugin, [_event()], [chapter, long_chapter, special])
    captured, image_path = _install_renderer(plugin, tmp_path)

    # Chapter parsing accepts numeric, Chinese numeral, and prefixed labels.
    assert plugin_main._story_chapter_number("1") == 1
    assert plugin_main._story_chapter_number("第1章") == 1
    assert plugin_main._story_chapter_number("第一章") == 1
    assert plugin_main._story_chapter_number("第三十三章") == 33
    assert plugin_main._story_chapter_number("主线2") == 2
    assert plugin_main._story_chapter_number("0") is None
    assert plugin_main._story_chapter_number("第99章") == 99

    # "主线" / alias without a chapter lists chapters instead of guessing.
    for text in ("主线剧情", "剧情总结 主线"):
        listing = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent(text))))
        assert len(listing) == 1 and listing[0][0] == "plain"
        assert "#1" in listing[0][1] and "迷途之星，呐喊交织" in listing[0][1]
        assert "#33" in listing[0][1] and "特别篇" in listing[0][1]
        assert not llm.calls

    chapter_event = _FakeEvent("剧情总结 主线 1")
    generated = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(chapter_event), chapter_event)
    )
    assert chapter_event.sent and "正在生成《迷途之星，呐喊交织》剧情总结（2/2 话）" in chapter_event.sent[0][1]
    assert generated == [("image", str(image_path))]
    assert len(llm.calls) == 3
    template, context, _ = captured[-1]
    assert template == "story_summary.html"
    assert context["story_mode"] == "chapter"
    assert context["story_chapter_id"] == 1
    assert context["story_title"] == "迷途之星，呐喊交织"
    assert context["story_name"] == "主线剧情 · MyGO!!!!!"
    assert "剧情总结 主线 1 刷新" in context["refresh_command"]

    # Alias + Chinese chapter label hits the cache without calling the model.
    cached = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("主线剧情 第一章"))))
    assert cached[-1][0] == "image"
    assert len(llm.calls) == 3

    # Keyword lookup finds the chapter by title.
    keyword_event = _FakeEvent("剧情总结 主线 迷途")
    keyword = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(keyword_event), keyword_event)
    )
    assert keyword[-1][0] == "image"
    assert len(llm.calls) == 3

    # Long chapters send periodic progress updates while episodes are generated.
    long_event = _FakeEvent("主线剧情 2")
    long_result = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(long_event), long_event)
    )
    assert long_result[-1][0] == "image"
    progress_messages = [item[1] for item in long_event.sent if isinstance(item, tuple)]
    assert any("正在生成《虚幻的箱庭》剧情总结（6/6 话）" in text for text in progress_messages)
    assert any("已整理 5/6 话" in text for text in progress_messages)
    assert len(llm.calls) == 3 + 6 + 1

    unknown = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("主线剧情 99"))))
    assert len(unknown) == 1 and unknown[0][0] == "plain"
    assert "没有找到主线章节 #99" in unknown[0][1]
    assert "#1" in unknown[0][1]


def test_story_summary_cache_hit_skips_site_and_refresh_refetches(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    plugin, site, llm = _make_plugin(monkeypatch, tmp_path)
    _install_dataset(plugin, [_event()])
    captured, image_path = _install_renderer(plugin, tmp_path)

    first_event = _FakeEvent("剧情总结 7")
    first = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(first_event), first_event)
    )
    assert first == [("image", str(image_path))]
    assert len(llm.calls) == 3
    assert captured[-1][1]["refresh_command"] == "剧情总结 7 刷新"

    outage_calls: list[str] = []

    async def outage(url: str, max_bytes: int) -> bytes:
        outage_calls.append(url)
        raise story_mod.StorySummaryError("unavailable", "剧情站点暂不可用，请稍后重试。")

    plugin.story_summary_service.fetch_bytes = outage

    cached = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("剧情总结 7"))))
    assert cached == [("image", str(image_path))]
    assert outage_calls == []
    assert len(llm.calls) == 3
    assert captured[-1][1]["refresh_command"] == "剧情总结 7 刷新"

    refresh_event = _FakeEvent("剧情总结 7 刷新")
    refreshed = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(refresh_event), refresh_event)
    )
    assert outage_calls, "explicit 刷新 must re-fetch the story source"
    assert refreshed and refreshed[0][0] == "plain"
    assert "剧情站点暂不可用" in refreshed[0][1]
    assert len(llm.calls) == 3


def test_story_summary_adv_command_bypasses_masterdata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    plugin, site, llm = _make_plugin(monkeypatch, tmp_path)
    calls: list[str] = []

    class OfflineManager:
        def has_required_data(self, _region: str) -> bool:
            calls.append("has_required_data")
            return True

        async def get_dataset(self, _region: str, _script: str) -> Any:
            calls.append("get_dataset")
            raise RuntimeError("masterdata offline")

    plugin.manager = OfflineManager()  # type: ignore[assignment]
    captured, image_path = _install_renderer(plugin, tmp_path)

    adv_event = _FakeEvent("剧情总结 #10001")
    adv = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(adv_event), adv_event)
    )
    assert adv == [("image", str(image_path))]
    assert calls == []
    assert adv_event.sent and "正在生成" in adv_event.sent[0][1]
    template, context, _ = captured[-1]
    assert template == "story_summary.html"
    assert context["story_mode"] == "adv"
    assert context["refresh_command"] == "剧情总结 #10001 刷新"
    assert len(llm.calls) == 2

    event = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("剧情总结 7"))))
    assert event and event[0][0] == "plain"
    assert "数据暂不可用" in event[0][1]
    assert calls == ["has_required_data", "get_dataset"]

def test_story_summary_fast_path_revalidates_masterdata_metadata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plugin, site, llm = _make_plugin(monkeypatch, tmp_path)
    event = _event()
    _install_dataset(plugin, [event])
    captured, image_path = _install_renderer(plugin, tmp_path)

    def run(text: str) -> list[Any]:
        fake = _FakeEvent(text)
        return asyncio.run(_collect_like_astrbot(plugin.on_bdon_message(fake), fake))

    assert run("剧情总结 7") == [("image", str(image_path))]
    assert len(llm.calls) == 3
    assert run("剧情总结 7") == [("image", str(image_path))]
    assert len(llm.calls) == 3

    # Adding an episode to current MasterData must invalidate the fast-path
    # cache even if the old cached summary still exists on disk.
    site.add_episode(10003, seed="v1", title="第三话原文")
    event.story_episodes.append(
        SimpleNamespace(
            episode_number=3, adv_id=10003, kind="main", title="第三话",
            banner_url="", banner_fallback="",
        )
    )
    _install_dataset(plugin, [event])
    assert run("剧情总结 7") == [("image", str(image_path))]
    assert len(captured[-1][1]["episode_rows"]) == 3
    assert len(llm.calls) == 5

    # A title metadata change invalidates the fast path even when the story
    # site content/source_key is unchanged; episode summaries may be reused.
    event.story_episodes[0].title = "第一话改版"
    assert run("剧情总结 7") == [("image", str(image_path))]
    assert len(llm.calls) == 6

    event.name = "改名活动"
    assert run("剧情总结 7") == [("image", str(image_path))]
    assert len(llm.calls) == 7
    assert captured[-1][1]["story_title"] == "改名活动"


def test_story_summary_font_covers_model_generated_glyphs(tmp_path: Path) -> None:
    from fontTools.ttLib import TTFont

    payload = (ROOT / "res" / "noto-ai.b64.txt").read_text(encoding="ascii").strip()
    # Static 400 GB2312 face keeps room for the page inside a 2 MiB request.
    assert len(payload) <= 1_750_000
    raw = base64.b64decode(payload)
    with TTFont(io.BytesIO(raw)) as font:
        cmap = font.getBestCmap()
    for glyph in "暧昧踉跄":
        assert ord(glyph) in cmap, glyph
    asset = render_mod._font_asset(payload, static_fallback_weight="400")
    assert asset is not None and asset.weight == "400"

    res = tmp_path / "res"
    res.mkdir()
    (res / "noto-subset.b64.txt").write_text(
        base64.b64encode(b"DEFAULT").decode("ascii"), encoding="ascii"
    )
    (res / "noto-ai.b64.txt").write_text(
        base64.b64encode(b"AI-FONT").decode("ascii"), encoding="ascii"
    )
    templates = tmp_path / "bdon" / "templates"
    templates.mkdir(parents=True)
    renderer = render_mod.PageRenderer(templates, None)
    assert renderer.font_face_for("tw", "story_summary.html") == base64.b64encode(b"AI-FONT").decode("ascii")
    assert renderer.font_face_for("tw", "song_list.html") == base64.b64encode(b"DEFAULT").decode("ascii")

def test_story_summary_chapter_fast_path_revalidates_masterdata_metadata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plugin, site, llm = _make_plugin(monkeypatch, tmp_path)
    site.add_episode(10000, seed="v1", title="主线第一话")
    chapter = _chapter(1, "迷途之星，呐喊交织")
    _install_dataset(plugin, [_event()], [chapter])
    captured, image_path = _install_renderer(plugin, tmp_path)

    def run(text: str) -> list[Any]:
        fake = _FakeEvent(text)
        return asyncio.run(_collect_like_astrbot(plugin.on_bdon_message(fake), fake))

    assert run("剧情总结 主线 1") == [("image", str(image_path))]
    assert len(llm.calls) == 3
    assert run("剧情总结 主线 1") == [("image", str(image_path))]
    assert len(llm.calls) == 3

    chapter.name = "改名后的主线章节"
    assert run("剧情总结 主线 1") == [("image", str(image_path))]
    assert len(llm.calls) == 4
    assert captured[-1][1]["story_title"] == "改名后的主线章节"
    assert len(captured[-1][1]["episode_rows"]) == 2


def test_story_summary_cooldown_rejects_refresh_before_story_fetch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plugin, site, llm = _make_plugin(monkeypatch, tmp_path)
    plugin.config["story_summary_cooldown_seconds"] = 20
    _install_dataset(plugin, [_event()])
    _install_renderer(plugin, tmp_path)

    first_event = _FakeEvent("剧情总结 7")
    first = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(first_event), first_event)
    )
    assert first and first[0][0] == "image"
    requests_before = len(site.requests)
    assert requests_before > 0

    blocked_event = _FakeEvent("剧情总结 7 刷新")
    blocked = asyncio.run(
        _collect_like_astrbot(plugin.on_bdon_message(blocked_event), blocked_event)
    )
    assert blocked and "太频繁" in blocked[0][1]
    assert len(site.requests) == requests_before
    assert len(llm.calls) == 3


def test_story_summary_source_key_includes_transcript_bytes(tmp_path: Path) -> None:
    site = FakeStorySite()
    site.add_episode(10001, seed="v1", title="标题")
    service = story_mod.StorySummaryService(
        story_mod.StorySummaryStore(tmp_path / "summaries.json"),
        site.fetch,
        FakeLLM(),
        site_base="https://story.invalid",
    )
    language_order = story_mod.story_language_order("tw", "simplified")

    async def scenario() -> None:
        first = await service.fetch_episode("tw", 10001, language_order)
        asset_url = site.requests[-1]
        payload = _episode_payload(
            "adv_script_10001",
            [
                {
                    "speaker_ids": ["adv_tomori"],
                    "text": {"simplifiedChinese": "同一路径下的新文本"},
                }
            ],
        )
        site.files[asset_url] = gzip.compress(
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
        )
        second = await service.fetch_episode("tw", 10001, language_order)
        assert second.transcript != first.transcript
        assert second.source_key != first.source_key

    asyncio.run(scenario())


def test_story_summary_ttl_refreshes_incomplete_and_adv_entries(tmp_path: Path) -> None:
    site = FakeStorySite()
    site.add_episode(10001, seed="v1", title="第一话原文")
    llm = FakeLLM()
    clock = {"now": 1000.0}
    store = story_mod.StorySummaryStore(tmp_path / "summaries.json")
    service = story_mod.StorySummaryService(
        store,
        site.fetch,
        llm,
        site_base="https://story.invalid",
        clock=lambda: clock["now"],
    )
    event = _event()

    async def scenario() -> None:
        job = await service.prepare_event("tw", "simplified", event)
        entry = await service.generate(job)
        assert entry["incomplete"] is True
        assert await service.cached_key(job.key, mode="event") is not None
        clock["now"] += story_mod.STORY_SUMMARY_INCOMPLETE_TTL_SECONDS
        assert await service.cached_key(job.key, mode="event") is None

        # Once the missing episode appears the external key changes and a
        # complete entry no longer expires on the incomplete TTL.
        site.add_episode(10002, seed="v1", title="第二话原文")
        job2 = await service.prepare_event("tw", "simplified", event)
        assert job2.source_key != job.source_key
        entry2 = await service.generate(job2)
        assert entry2["incomplete"] is False
        clock["now"] += 10 * 365 * 86400
        metadata = entry2.get("source_metadata")
        assert (
            await service.cached_key(job2.key, expected_metadata=metadata, mode="event")
            is not None
        )

        adv_job = await service.prepare_adv("tw", "simplified", 10001)
        adv_entry = await service.generate(adv_job)
        assert adv_entry["mode"] == "adv"
        assert await service.cached_key(adv_job.key, mode="adv") is not None
        clock["now"] += story_mod.STORY_SUMMARY_ADV_TTL_SECONDS
        assert await service.cached_key(adv_job.key, mode="adv") is None

    asyncio.run(scenario())
