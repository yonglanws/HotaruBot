from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

from test_binding_flow_and_buttons import plugin_main


def test_character_rank_rows_reads_masterdata_off_event_loop(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    threads: list[int] = []
    loop_threads: set[int] = set()
    sync_calls = 0

    class Manager:
        def read_table(self, _region, _table):
            threads.append(threading.get_ident())
            return []

        async def get_dataset(self, _region, _script, force_sync=False):
            nonlocal sync_calls
            if force_sync:
                sync_calls += 1

    plugin.manager = Manager()

    async def scenario():
        loop_threads.add(threading.get_ident())
        return await plugin._character_rank_rows("tw", "simplified")

    assert asyncio.run(scenario()) == []
    assert sync_calls == 1
    assert len(threads) == 2
    assert loop_threads.isdisjoint(threads)


def test_profile_table_reader_preloads_tables_off_event_loop(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    threads: list[int] = []
    loop_threads: set[int] = set()

    class Manager:
        def read_table(self, _region, table):
            threads.append(threading.get_ident())
            return [{"_id": 1, "table": table}]

    plugin.manager = Manager()
    summary = SimpleNamespace(member_cards=[object()], support_cards=[object()])

    async def scenario():
        loop_threads.add(threading.get_ident())
        reader = await plugin._profile_table_reader("tw", summary)
        return reader

    reader = asyncio.run(scenario())
    assert reader is not None
    assert len(threads) == 6
    assert loop_threads.isdisjoint(threads)
    assert reader("tw", "MasterMemberCard") == [{"_id": 1, "table": "MasterMemberCard"}]
    assert reader("tw", "MasterSupportCardLevel") == [{"_id": 1, "table": "MasterSupportCardLevel"}]
    assert reader("tw", "Unknown") == []

    async def empty_scenario():
        assert await plugin._profile_table_reader("tw", None) is None
        assert await plugin._profile_table_reader(
            "tw", SimpleNamespace(member_cards=[], support_cards=[])
        ) is None

    asyncio.run(empty_scenario())
