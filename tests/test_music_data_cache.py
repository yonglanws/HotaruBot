from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_bdon.bdon import chart_stats
from astrbot_plugin_bdon.bdon.bounded import ResponseTooLargeError


def _payload(title: str = "迷星叫") -> dict:
    return {
        "padding": "x" * 2048,
        "musics": [
            {
                "id": 100101,
                "title": title,
                "lengthSeconds": 115.0,
                "charts": [
                    {
                        "difficulty": "expert",
                        "level": 28,
                        "displayLevel": "28",
                        "noteCount": 800,
                        "scoreFactors": {
                            "nonSkill": 0.7,
                            "skillNotes": [0.05, 0.05, 0.05, 0.05, 0.05],
                        },
                    }
                ],
            }
        ],
    }


def _write_cache(tmp_path: Path, payload: dict, *, age_seconds: float = 0.0) -> Path:
    path = chart_stats.music_data_cache_path(tmp_path, "tw")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    if age_seconds:
        stamp = os.path.getmtime(path) - age_seconds
        os.utime(path, (stamp, stamp))
    return path


@pytest.fixture(autouse=True)
def _reset_refresh_state():
    chart_stats._MUSIC_DATA_REFRESH_TASKS.clear()
    chart_stats._MUSIC_DATA_REFRESH_LAST_ATTEMPT.clear()
    yield
    for tasks in list(chart_stats._MUSIC_DATA_REFRESH_TASKS.values()):
        for task in list(tasks.values()):
            if not task.done():
                task.cancel()
    chart_stats._MUSIC_DATA_REFRESH_TASKS.clear()
    chart_stats._MUSIC_DATA_REFRESH_LAST_ATTEMPT.clear()


def test_fresh_cache_returns_without_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_cache(tmp_path, _payload())

    async def fail(*args, **kwargs):
        raise AssertionError("network should not be used for a fresh cache")

    monkeypatch.setattr(chart_stats, "_download_music_data", fail)
    data = asyncio.run(chart_stats.load_music_data(tmp_path, "tw"))
    assert data["musics"][0]["title"] == "迷星叫"


def test_cold_cache_fetches_and_writes_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _payload("冷缓存")
    raw = json.dumps(payload).encode("utf-8")

    async def fake_download(url: str, timeout_seconds: float):
        assert url == chart_stats.MUSIC_DATA_URLS["intl"]
        return payload, raw

    monkeypatch.setattr(chart_stats, "_download_music_data", fake_download)
    data = asyncio.run(chart_stats.load_music_data(tmp_path, "tw"))
    assert data["musics"][0]["title"] == "冷缓存"
    path = chart_stats.music_data_cache_path(tmp_path, "tw")
    assert path.read_bytes() == raw


def test_transient_error_is_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _payload("重试成功")
    raw = json.dumps(payload).encode("utf-8")
    calls = {"n": 0}

    async def flaky_download(url: str, timeout_seconds: float):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("connection reset")
        return payload, raw

    monkeypatch.setattr(chart_stats, "_download_music_data", flaky_download)
    monkeypatch.setattr(chart_stats, "MUSIC_DATA_RETRY_DELAY_SECONDS", 0.0)
    data = asyncio.run(chart_stats.load_music_data(tmp_path, "tw"))
    assert calls["n"] == 2
    assert data["musics"][0]["title"] == "重试成功"
    assert chart_stats.music_data_cache_path(tmp_path, "tw").is_file()


def test_non_retryable_error_is_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    async def bad_payload(url: str, timeout_seconds: float):
        calls["n"] += 1
        raise ValueError("invalid music-data payload")

    monkeypatch.setattr(chart_stats, "_download_music_data", bad_payload)
    monkeypatch.setattr(chart_stats, "MUSIC_DATA_RETRY_DELAY_SECONDS", 0.0)
    with pytest.raises(ValueError):
        asyncio.run(chart_stats.load_music_data(tmp_path, "tw"))
    assert calls["n"] == 1


def test_stale_cache_returns_immediately_and_refreshes_in_background(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_payload = _payload("旧缓存")
    new_payload = _payload("新缓存")
    new_raw = json.dumps(new_payload).encode("utf-8")
    path = _write_cache(tmp_path, old_payload, age_seconds=7 * 3600)

    gate = asyncio.Event()

    async def slow_download(url: str, timeout_seconds: float):
        await gate.wait()
        return new_payload, new_raw

    monkeypatch.setattr(chart_stats, "_download_music_data", slow_download)

    async def scenario():
        data = await chart_stats.load_music_data(tmp_path, "tw")
        assert data["musics"][0]["title"] == "旧缓存"
        key = str(path)
        tasks = chart_stats._MUSIC_DATA_REFRESH_TASKS.get(asyncio.get_running_loop(), {})
        task = tasks.get(key)
        assert task is not None
        gate.set()
        await task
        return data

    asyncio.run(scenario())
    refreshed = json.loads(path.read_text(encoding="utf-8"))
    assert refreshed["musics"][0]["title"] == "新缓存"


def test_force_refresh_bypasses_fresh_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_cache(tmp_path, _payload("旧缓存"))
    payload = _payload("强制刷新")
    raw = json.dumps(payload).encode("utf-8")

    async def fake_download(url: str, timeout_seconds: float):
        return payload, raw

    monkeypatch.setattr(chart_stats, "_download_music_data", fake_download)
    data = asyncio.run(chart_stats.load_music_data(tmp_path, "tw", force_refresh=True))
    assert data["musics"][0]["title"] == "强制刷新"
    refreshed = json.loads(
        chart_stats.music_data_cache_path(tmp_path, "tw").read_text(encoding="utf-8")
    )
    assert refreshed["musics"][0]["title"] == "强制刷新"


def test_invalid_cache_is_ignored_and_refetched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = chart_stats.music_data_cache_path(tmp_path, "tw")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"padding": "x" * 2048}), encoding="utf-8")
    payload = _payload("重新下载")
    raw = json.dumps(payload).encode("utf-8")

    async def fake_download(url: str, timeout_seconds: float):
        return payload, raw

    monkeypatch.setattr(chart_stats, "_download_music_data", fake_download)
    data = asyncio.run(chart_stats.load_music_data(tmp_path, "tw"))
    assert data["musics"][0]["title"] == "重新下载"


def test_music_data_download_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _Response:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def read(self):
            return b"x" * 2048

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
    monkeypatch.setattr(chart_stats, "MAX_MUSIC_DATA_BYTES", 1024)
    with pytest.raises(ResponseTooLargeError):
        asyncio.run(chart_stats._download_music_data("https://example.invalid/music-data.json", 1.0))


def test_level_label_preserves_non_numeric_display_string() -> None:
    assert chart_stats._level_label("28+", 28.0) == "28+"
    assert chart_stats._level_label(28.0, 28.0) == "28"
    assert chart_stats._level_label(None, 28.5) == "28.5"


def test_music_data_cache_writes_use_unique_temporary_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = chart_stats.music_data_cache_path(tmp_path, "tw")
    sources: list[str] = []
    original_replace = os.replace

    def recording_replace(src, dst):
        sources.append(Path(src).name)
        return original_replace(src, dst)

    monkeypatch.setattr(os, "replace", recording_replace)
    chart_stats._write_music_data_cache(target, b'{"musics":[]}')
    chart_stats._write_music_data_cache(target, b'{"musics":[]}')
    assert len(sources) == 2 and len(set(sources)) == 2
    assert all(name.endswith(".part") and name != target.with_suffix(".part").name for name in sources)
    assert json.loads(target.read_text(encoding="utf-8")) == {"musics": []}
    assert not list(target.parent.glob("*.part"))


def test_cached_music_data_rejects_oversized_files_without_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = chart_stats.music_data_cache_path(tmp_path, "tw")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 4097)
    monkeypatch.setattr(chart_stats, "MAX_MUSIC_DATA_BYTES", 4096)

    def forbidden_read(*_args, **_kwargs):
        raise AssertionError("oversized cache must be rejected before reading")

    monkeypatch.setattr(Path, "read_text", forbidden_read)
    assert chart_stats._read_cached_music_data(path) is None


def test_fresh_cache_reuses_parsed_payload_without_rereading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_cache(tmp_path, _payload("内存缓存"))
    first = asyncio.run(chart_stats.load_music_data(tmp_path, "tw"))
    assert first["musics"][0]["title"] == "内存缓存"

    def forbidden_read(*_args, **_kwargs):
        raise AssertionError("fresh cache was decoded again from disk")

    monkeypatch.setattr(Path, "read_text", forbidden_read)
    second = asyncio.run(chart_stats.load_music_data(tmp_path, "tw"))
    assert second["musics"][0]["title"] == "内存缓存"


def test_concurrent_cold_loads_share_one_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _payload("并发冷加载")
    raw = json.dumps(payload).encode("utf-8")
    calls = {"n": 0}

    async def scenario():
        release = asyncio.Event()

        async def fake_download(_url: str, _timeout_seconds: float):
            calls["n"] += 1
            await release.wait()
            return payload, raw

        monkeypatch.setattr(chart_stats, "_download_music_data", fake_download)
        first = asyncio.create_task(chart_stats.load_music_data(tmp_path, "tw"))
        await asyncio.sleep(0.02)
        second = asyncio.create_task(chart_stats.load_music_data(tmp_path, "tw"))
        await asyncio.sleep(0.05)
        assert calls["n"] == 1
        release.set()
        return await asyncio.gather(first, second)

    results = asyncio.run(scenario())
    assert [item["musics"][0]["title"] for item in results] == ["并发冷加载", "并发冷加载"]
    assert calls["n"] == 1
    assert chart_stats.music_data_cache_path(tmp_path, "tw").read_bytes() == raw


def test_writing_cache_invalidates_parsed_payload(tmp_path: Path) -> None:
    path = _write_cache(tmp_path, _payload("旧内存"))
    first = chart_stats._read_cached_music_data(path)
    assert first is not None and first[0]["musics"][0]["title"] == "旧内存"
    new_payload = _payload("新内存")
    chart_stats._write_music_data_cache(path, json.dumps(new_payload).encode("utf-8"))
    second = chart_stats._read_cached_music_data(path)
    assert second is not None and second[0]["musics"][0]["title"] == "新内存"
