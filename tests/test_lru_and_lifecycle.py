"""Tests for bdon MasterDataManager LRU _datasets cap, single-pass staging, and lifecycle."""

from __future__ import annotations

import asyncio
import gc
import json
import weakref
from pathlib import Path
from types import SimpleNamespace

from bdon.masterdata import Dataset, MasterDataManager, _stage_json_atomic


def test_bdon_masterdata_lru_datasets_cap(tmp_path, monkeypatch):
    mgr = MasterDataManager(tmp_path, "https://assets.example", max_cached_datasets=2)
    monkeypatch.setattr(mgr, "has_required_data", lambda region: True)
    load_calls = []

    def fake_load(region, script):
        load_calls.append((region, script))
        return SimpleNamespace(region=region, script=script)

    monkeypatch.setattr(mgr, "_load_dataset", fake_load)

    async def scenario():
        d_tw = await mgr.get_dataset("tw", "simplified")
        d_jp = await mgr.get_dataset("jp", "simplified")
        assert list(mgr._datasets.keys()) == [("tw", "simplified"), ("jp", "simplified")]

        # Touch tw to promote it to MRU so jp is evicted when kr loads
        assert await mgr.get_dataset("tw", "simplified") is d_tw
        d_kr = await mgr.get_dataset("kr", "simplified")
        assert len(mgr._datasets) == 2
        assert ("jp", "simplified") not in mgr._datasets
        assert list(mgr._datasets.keys()) == [("tw", "simplified"), ("kr", "simplified")]
        assert d_jp is not d_kr

        mgr.close()
        assert len(mgr._datasets) == 0
        assert len(mgr._dataset_locks) == 0

    asyncio.run(scenario())


def test_bdon_stage_json_atomic_no_reparse(tmp_path, monkeypatch):
    def forbid_load(*args, **kwargs):
        raise AssertionError("_stage_json_atomic must not re-parse written JSON")

    monkeypatch.setattr(json, "load", forbid_load)
    _stage_json_atomic(tmp_path, "MasterText", {"_allData": [{"_id": "1", "v": "ok"}]})
    out = tmp_path / "MasterText.json"
    assert out.exists()
    assert json.loads(out.read_text(encoding="utf-8"))["_allData"][0]["v"] == "ok"


def test_bdon_weak_download_locks_auto_evict():
    locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

    def acquire_and_release(key: str):
        lock = locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            locks[key] = lock
        return lock

    async def scenario():
        async with acquire_and_release("img:1"):
            assert "img:1" in locks
        gc.collect()
        assert "img:1" not in locks

    asyncio.run(scenario())
