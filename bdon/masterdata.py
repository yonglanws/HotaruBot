"""Downloads and caches the Our Notes masterdata for each game server."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import json
import logging
import math
import os
import shutil
import threading
import uuid
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

import aiohttp

from .assets import is_public_http_url
from .bounded import ResponseTooLargeError, read_limited
from .constants import (
    ALL_TABLES,
    DEFAULT_DATA_SOURCES,
    LEGACY_DATA_SOURCES,
    MASTERDATA_REF,
    REGIONS,
    REQUIRED_TABLES,
    SCRIPT_TEXT_FIELDS,
)
from .models import Dataset, DatasetBuilder
from .numeric import strict_json_loads

logger = logging.getLogger("astrbot")

_ATOMIC_WRITE_LOCK = threading.Lock()


def _parse_json_bytes(data: bytes) -> Any:
    """Decode and parse downloaded JSON; intended to run in a worker thread."""
    return strict_json_loads(data.decode("utf-8"))

_GITHUB_API_HOST = "api.github.com"
_VERSION_CACHE_TTL = 20.0
_GITHUB_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}


class MasterDataError(RuntimeError):
    pass


def is_github_api_source(source: str) -> bool:
    """Whether ``source`` is a GitHub repository addressed through the REST API."""
    parsed = urlparse(source)
    return parsed.scheme == "https" and (parsed.hostname or "") == _GITHUB_API_HOST


def github_api_repo_ref(source: str) -> tuple[str, str] | None:
    """Extracts ``("owner/repo", ref)`` from a GitHub REST API source URL."""
    if not is_github_api_source(source):
        return None
    parsed = urlparse(source)
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 3 or parts[0] != "repos":
        return None
    repo = f"{parts[1]}/{parts[2]}"
    query_ref = parse_qs(parsed.query).get("ref", [])
    ref = query_ref[0] if query_ref and query_ref[0] else MASTERDATA_REF
    return repo, ref


def source_request(source: str, path: str) -> tuple[str, dict[str, str]]:
    """Builds the URL and extra headers for one file on one configured source.

    A GitHub API source (``https://api.github.com/repos/owner/repo``) goes
    through its contents endpoint; the raw media type returns the file bytes
    instead of the base64 JSON envelope, so large tables work the same way as
    on raw.githubusercontent. Any other source is a plain base URL.
    """
    if is_github_api_source(source):
        parsed = urlparse(source)
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) >= 3 and parts[0] == "repos":
            repo = "/".join(parts[:3])
            query = parsed.query or f"ref={MASTERDATA_REF}"
            return (
                f"https://api.github.com/{repo}/contents/{path}?{query}",
                {
                    "Accept": "application/vnd.github.raw",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
    return f"{source}/{path}", {}


def _header_ci(headers: Mapping[str, str], name: str) -> str:
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return str(value)
    return ""


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _replace_with_retry(source: Path, target: Path) -> None:
    for attempt in range(5):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.01 * (attempt + 1))


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.part")
    with _ATOMIC_WRITE_LOCK:
        try:
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            _replace_with_retry(temporary, path)
        finally:
            try:
                temporary.unlink()
            except OSError:
                pass


def _stage_json_atomic(staging_dir: Path, table: str, payload: Any) -> None:
    staging_dir.mkdir(parents=True, exist_ok=True)
    target = staging_dir / f"{table}.json"
    part = staging_dir / f"{table}.json.{os.getpid()}.{uuid.uuid4().hex}.part"
    with _ATOMIC_WRITE_LOCK:
        try:
            with part.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
                handle.flush()
            _replace_with_retry(part, target)
        finally:
            try:
                part.unlink()
            except OSError:
                pass


def _promote_staged_tables(
    staging_dir: Path, region_dir: Path, tables: Iterable[str]
) -> None:
    region_dir.mkdir(parents=True, exist_ok=True)
    for table in tables:
        staged = staging_dir / f"{table}.json"
        if staged.is_file():
            os.replace(staged, region_dir / f"{table}.json")


def _cleanup_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


@dataclass
class _GitHubProbe:
    repo: str
    ref: str
    commit_sha: str
    commit_etag: str
    not_modified: bool
    tree_shas: dict[str, str] | None = None


class MasterDataManager:
    DEFAULT_MAX_CACHED_DATASETS = 2

    def __init__(
        self,
        data_dir: Path,
        asset_base: str,
        sources: Iterable[str] | None = None,
        timeout: int = 60,
        max_cached_datasets: int = DEFAULT_MAX_CACHED_DATASETS,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.asset_base = asset_base
        self.sources = self._normalize_sources(sources)
        self.timeout = max(10, int(timeout))
        self._max_cached_datasets = max(1, int(max_cached_datasets))
        # The unauthenticated GitHub API allows 60 requests an hour while a
        # first sync of every server needs more, so once the quota is spent the
        # direct raw mirror takes over until GitHub's reset time; sending
        # requests that are certain to 403 would only slow the sync down.
        self._api_blocked_until = 0.0
        cached_meta = self.local_repo_meta()
        blocked = cached_meta.get("api_blocked_until")
        if isinstance(blocked, (int, float)) and blocked > time.time():
            self._api_blocked_until = float(blocked)
        self._api_quota_warned = False
        # Bounded LRU cache keyed by (server key, script) to prevent keeping
        # up to 8 region x script MasterData datasets pinned in RAM simultaneously.
        self._datasets: OrderedDict[tuple[str, str], Dataset] = OrderedDict()
        # Render-cache namespaces: a newly published set of tables need not
        # change the remote resource/CDN version.
        self._render_generations = dict.fromkeys(REGIONS, 0)
        self._dataset_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._sync_locks: dict[str, asyncio.Lock] = {
            key: asyncio.Lock() for key in REGIONS
        }
        # Coalesces the manifest fetch when several regions sync in parallel.
        self._version_lock = asyncio.Lock()
        self._version_cache: tuple[float, dict[str, Any], str] | None = None
        self._tree_lock = asyncio.Lock()
        self._repo_meta_lock = asyncio.Lock()
        self._session: aiohttp.ClientSession | None = None
        self._close_tasks: set[asyncio.Task[Any]] = set()

    @staticmethod
    def _normalize_sources(sources: Iterable[str] | None) -> list[str]:
        cleaned = [
            str(source).strip().rstrip("/")
            for source in (sources or ())
            if str(source).strip()
        ]
        if not cleaned:
            return list(DEFAULT_DATA_SOURCES)
        # An untouched pre-1.7 default list is upgraded in place; a custom list
        # is kept exactly as the administrator wrote it.
        if tuple(cleaned) == LEGACY_DATA_SOURCES:
            return list(DEFAULT_DATA_SOURCES)
        return cleaned

    # -- paths -----------------------------------------------------------------
    def region_dir(self, region: str) -> Path:
        profile = REGIONS[region]
        return self.data_dir / "masterdata" / profile.data_region

    def table_path(self, region: str, table: str) -> Path:
        return self.region_dir(region) / f"{table}.json"

    def meta_path(self, region: str) -> Path:
        return self.region_dir(region) / "_meta.json"

    def repo_meta_path(self) -> Path:
        return self.data_dir / "masterdata" / "_repo_meta.json"

    def has_required_data(self, region: str) -> bool:
        return all(
            self.table_path(region, table).is_file()
            for table in REQUIRED_TABLES
        )

    def has_all_tables(self, region: str) -> bool:
        return all(self.table_path(region, table).is_file() for table in ALL_TABLES)

    def read_table(self, region: str, table: str) -> list[dict[str, Any]]:
        """Rows of one downloaded table, or ``[]`` when it is absent/unreadable.

        Used for tables that are read on demand instead of by ``DatasetBuilder``
        (character rank thresholds), so a partial install does not fail the
        whole dataset.
        """
        try:
            payload = _read_json(self.table_path(region, table))
        except (OSError, ValueError):
            return []
        if isinstance(payload, list):
            rows = payload
        elif isinstance(payload, dict):
            rows = payload.get("_allData")
        else:
            rows = None
        return [row for row in rows or [] if isinstance(row, dict)]

    def local_meta(self, region: str) -> dict[str, Any]:
        try:
            data = _read_json(self.meta_path(region))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def local_repo_meta(self) -> dict[str, Any]:
        try:
            data = _read_json(self.repo_meta_path())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    async def cleanup_staging(self, regions: Iterable[str] | None = None) -> None:
        targets = list(REGIONS) if regions is None else [r for r in regions if r in REGIONS]
        for region in targets:
            staging = self.region_dir(region) / ".staging"
            if staging.exists():
                await asyncio.to_thread(_cleanup_dir, staging)

    # -- public ----------------------------------------------------------------
    def _dataset_lock(self, region: str, script: str) -> asyncio.Lock:
        key = (region, script)
        lock = self._dataset_locks.get(key)
        if lock is None:
            lock = self._dataset_locks[key] = asyncio.Lock()
        return lock

    def _put_dataset(self, key: tuple[str, str], dataset: Dataset) -> None:
        self._datasets[key] = dataset
        self._datasets.move_to_end(key)
        while len(self._datasets) > self._max_cached_datasets:
            self._datasets.popitem(last=False)

    async def get_dataset(
        self,
        region: str,
        script: str = "simplified",
        force_sync: bool = False,
    ) -> Dataset:
        if region not in REGIONS:
            raise MasterDataError(f"Unknown region: {region}")
        if script not in SCRIPT_TEXT_FIELDS:
            script = "simplified"
        key = (region, script)
        async with self._dataset_lock(region, script):
            if not force_sync and key in self._datasets:
                self._datasets.move_to_end(key)
                return self._datasets[key]
            if force_sync or not self.has_required_data(region):
                async with self._sync_locks[region]:
                    await self._sync_region_locked(
                        region,
                        force=force_sync,
                        bypass_version_cache=force_sync,
                    )
            async with self._sync_locks[region]:
                try:
                    dataset = await asyncio.to_thread(
                        self._load_dataset, region, script
                    )
                except MasterDataError:
                    if force_sync:
                        raise
                    logger.warning("[bdon] %s data unreadable; forcing a re-sync", region)
                    await self._sync_region_locked(
                        region, True, bypass_version_cache=True
                    )
                    dataset = await asyncio.to_thread(
                        self._load_dataset, region, script
                    )
            self._put_dataset(key, dataset)
            return dataset

    def render_generation(self, region: str) -> int:
        """In-memory namespace for pages backed by this region's snapshot."""
        return self._render_generations.get(region, 0)

    def invalidate(self, region: str | None = None) -> None:
        if region is None:
            self._datasets.clear()
            for region in self._render_generations:
                self._render_generations[region] += 1
            return
        for key in [item for item in self._datasets if item[0] == region]:
            self._datasets.pop(key, None)
        if region in self._render_generations:
            self._render_generations[region] += 1

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=16, ttl_dns_cache=300),
                timeout=aiohttp.ClientTimeout(total=self.timeout),
            )
        return self._session

    def close(self) -> None:
        """Clear cached datasets, locks and version metadata on plugin unload."""
        self._datasets.clear()
        self._dataset_locks.clear()
        self._version_cache = None
        session = self._session
        self._session = None
        if session is not None and not session.closed:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None and not loop.is_closed():
                task = loop.create_task(session.close())
                self._close_tasks.add(task)
                task.add_done_callback(self._on_close_task_done)

    def _on_close_task_done(self, task: asyncio.Task[Any]) -> None:
        self._close_tasks.discard(task)
        if not task.cancelled():
            try:
                task.exception()
            except Exception:  # noqa: BLE001
                pass

    async def aclose(self) -> None:
        """Async close that cleanly closes the pooled HTTP session and caches."""
        session = self._session
        self._session = None
        if session is not None and not session.closed:
            await session.close()
        self.close()
        pending = [task for task in self._close_tasks if not task.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._close_tasks.clear()

    async def _refresh_warm_datasets(
        self, region: str, warm_keys: list[tuple[str, str]]
    ) -> None:
        """Rebuilds previously cached ``(region, script)`` datasets cleanly."""
        for key in warm_keys:
            if key[0] != region:
                continue
            _, script = key
            async with self._dataset_lock(region, script):
                try:
                    async with self._sync_locks[region]:
                        dataset = await asyncio.to_thread(
                            self._load_dataset, region, script
                        )
                    self._put_dataset(key, dataset)
                except Exception:  # noqa: BLE001 - keep invalidated on rebuild failure
                    self._datasets.pop(key, None)

    async def sync_region(self, region: str, force: bool = False) -> bool:
        """Returns True when files were downloaded, False when already current."""
        if region not in REGIONS:
            raise MasterDataError(f"Unknown region: {region}")
        warm_keys = [key for key in self._datasets if key[0] == region]
        async with self._sync_locks[region]:
            changed = await self._sync_region_locked(
                region, force, bypass_version_cache=force
            )
        if changed and warm_keys:
            await self._refresh_warm_datasets(region, warm_keys)
        return changed

    async def _sync_region_locked(
        self,
        region: str,
        force: bool,
        *,
        github_probe: _GitHubProbe | None = None,
        bypass_version_cache: bool = False,
    ) -> bool:
        changed, _ = await self._sync_region_locked_detail(
            region,
            force,
            github_probe=github_probe,
            bypass_version_cache=bypass_version_cache,
        )
        return changed

    async def _sync_region_locked_detail(
        self,
        region: str,
        force: bool,
        *,
        github_probe: _GitHubProbe | None = None,
        bypass_version_cache: bool = False,
    ) -> tuple[bool, list[str]]:
        profile = REGIONS[region]
        directory = self.region_dir(region)
        staging_dir = directory / ".staging"
        await asyncio.to_thread(_cleanup_dir, staging_dir)
        await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)

        local_meta = await asyncio.to_thread(self.local_meta, region)
        has_data = await asyncio.to_thread(self.has_required_data, region)
        has_all = await asyncio.to_thread(self.has_all_tables, region)
        complete = has_data and has_all and not local_meta.get("failures")

        if github_probe is None and self._has_active_github_api():
            github_probe = await self._probe_github_repo(force=force)

        tree_shas: dict[str, str] | None = None
        tables_to_download: list[str]
        remote: dict[str, Any] = {}

        if github_probe is not None:
            if (
                not force
                and complete
                and github_probe.not_modified
                and github_probe.commit_sha
                and local_meta.get("commit_sha") == github_probe.commit_sha
            ):
                logger.info(
                    "[bdon] %s masterdata unchanged at commit %s",
                    profile.label,
                    github_probe.commit_sha[:7],
                )
                return False, []

            if github_probe.commit_sha:
                tree_shas = await self._ensure_github_tree(github_probe)

            if tree_shas is not None:
                if force:
                    tables_to_download = list(ALL_TABLES)
                else:
                    local_shas = local_meta.get("table_shas")
                    if not isinstance(local_shas, dict):
                        local_shas = {}
                    tables_to_download = []
                    for table in ALL_TABLES:
                        path_key = f"{profile.data_region}/{table}.json"
                        remote_sha = tree_shas.get(path_key)
                        table_file = self.table_path(region, table)
                        if not table_file.is_file():
                            tables_to_download.append(table)
                        elif remote_sha is not None and local_shas.get(table) != remote_sha:
                            tables_to_download.append(table)
                        elif remote_sha is None and table in REQUIRED_TABLES and not table_file.is_file():
                            tables_to_download.append(table)

                if not force and complete and not tables_to_download:
                    # Tree diff confirms no table in this region changed; record commit_sha.
                    if local_meta.get("commit_sha") != github_probe.commit_sha:
                        updated_meta = dict(local_meta)
                        updated_meta["commit_sha"] = github_probe.commit_sha
                        updated_meta["table_shas"] = {
                            table: tree_shas[f"{profile.data_region}/{table}.json"]
                            for table in ALL_TABLES
                            if f"{profile.data_region}/{table}.json" in tree_shas
                        }
                        await asyncio.to_thread(
                            _write_json_atomic, self.meta_path(region), updated_meta
                        )
                    await self._persist_repo_meta(github_probe)
                    logger.info(
                        "[bdon] %s masterdata already current (commit %s)",
                        profile.label,
                        github_probe.commit_sha[:7],
                    )
                    return False, []

                remote = await self._remote_version(
                    profile.data_region,
                    bypass_cache=(force or bypass_version_cache or bool(tables_to_download)),
                )
            else:
                # Tree endpoint failed (e.g. quota exhausted); fall back to Tier 2.
                github_probe = None

        if github_probe is None:
            remote = await self._remote_version(
                profile.data_region,
                bypass_cache=(force or bypass_version_cache),
            )
            remote_sig = (
                str(remote.get("version") or ""),
                str(remote.get("manifest_sha256") or ""),
                str(remote.get("client_version") or ""),
                str(remote.get("resource_version") or ""),
            )
            local_sig = (
                str(local_meta.get("version") or ""),
                str(local_meta.get("manifest_sha256") or ""),
                str(local_meta.get("client_version") or ""),
                str(local_meta.get("resource_version") or ""),
            )
            if not force and complete:
                if any(remote_sig):
                    if local_sig == remote_sig:
                        logger.info(
                            "[bdon] %s masterdata already current (%s)",
                            profile.label,
                            remote_sig[0] or remote_sig[1][:8],
                        )
                        return False, []
                elif local_meta.get("version"):
                    # The version file is unreachable but we have a complete, tagged
                    # dataset. Keep what we have and let the next run compare again.
                    logger.info(
                        "[bdon] %s masterdata version unknown; keeping %s",
                        profile.label,
                        local_meta.get("version"),
                    )
                    return False, []
            tables_to_download = list(ALL_TABLES)

        started = time.time()
        await asyncio.to_thread(staging_dir.mkdir, parents=True, exist_ok=True)

        local_etags = local_meta.get("table_etags")
        if not isinstance(local_etags, dict):
            local_etags = {}
        local_shas = local_meta.get("table_shas")
        if not isinstance(local_shas, dict):
            local_shas = {}
        new_etags: dict[str, str] = dict(local_etags)
        new_shas: dict[str, str] = dict(local_shas)
        if tree_shas is not None:
            for table in ALL_TABLES:
                path_key = f"{profile.data_region}/{table}.json"
                if path_key in tree_shas and table not in tables_to_download:
                    new_shas[table] = tree_shas[path_key]

        failures: list[str] = []
        failed_tables: set[str] = set()
        staged_tables: list[str] = []
        semaphore = asyncio.Semaphore(4)
        use_table_etag = tree_shas is None and not force

        async def download(table: str) -> tuple[str, bool, bool, str, str]:
            async with semaphore:
                try:
                    cached_etag = (
                        str(local_etags.get(table) or "")
                        if use_table_etag and self.table_path(region, table).is_file()
                        else ""
                    )
                    payload, resp_etag, not_modified = await self._download_table_with_meta(
                        profile.data_region,
                        table,
                        etag=cached_etag or None,
                    )
                    if not_modified:
                        return table, True, False, resp_etag or cached_etag, ""
                    if not isinstance(payload, (dict, list)):
                        raise MasterDataError(f"{table} JSON 根结构无效")
                    await asyncio.to_thread(_stage_json_atomic, staging_dir, table, payload)
                    return table, True, True, resp_etag, ""
                except Exception as exc:  # noqa: BLE001 - reported per table
                    return table, False, False, "", str(exc)

        results = await asyncio.gather(*(download(table) for table in tables_to_download))
        for table, ok, staged, resp_etag, error in results:
            if not ok:
                failures.append(f"{table}: {error}")
                failed_tables.add(table)
                continue
            if staged:
                staged_tables.append(table)
            if resp_etag:
                new_etags[table] = resp_etag
            if tree_shas is not None:
                path_key = f"{profile.data_region}/{table}.json"
                if path_key in tree_shas:
                    new_shas[table] = tree_shas[path_key]

        staged_set = set(staged_tables)
        missing_required = [
            table
            for table in REQUIRED_TABLES
            if table in failed_tables
            or (table not in staged_set and not self.table_path(region, table).is_file())
        ]
        if missing_required:
            await asyncio.to_thread(_cleanup_dir, staging_dir)
            raise MasterDataError(
                f"{profile.label} 数据同步失败，缺少必需表: {', '.join(missing_required)}"
                + (f"；{failures[0]}" if failures else "")
            )

        if staged_tables:
            await asyncio.to_thread(
                _promote_staged_tables, staging_dir, directory, staged_tables
            )
            # Publish the new render namespace in the same event-loop turn as
            # promotion, even if writing subsequent metadata fails.
            self.invalidate(region)
        await asyncio.to_thread(_cleanup_dir, staging_dir)

        present_tables = sum(
            1 for table in ALL_TABLES if self.table_path(region, table).is_file()
        )
        meta = {
            "region": profile.data_region,
            "version": str(remote.get("version") or local_meta.get("version") or ""),
            "manifest_sha256": str(
                remote.get("manifest_sha256") or local_meta.get("manifest_sha256") or ""
            ),
            "client_version": str(
                remote.get("client_version") or local_meta.get("client_version") or ""
            ),
            "resource_version": str(
                remote.get("resource_version") or local_meta.get("resource_version") or ""
            ),
            "commit_sha": (
                github_probe.commit_sha
                if github_probe is not None and github_probe.commit_sha
                else str(local_meta.get("commit_sha") or "")
            ),
            "table_shas": new_shas,
            "table_etags": new_etags,
            "synced_at": datetime.now().isoformat(timespec="seconds"),
            "source": self.sources[0] if self.sources else "",
            "tables": present_tables,
            "failures": failures,
        }
        await asyncio.to_thread(_write_json_atomic, self.meta_path(region), meta)
        if not staged_tables and meta["resource_version"] != (local_meta.get("resource_version") or ""):
            # An asset-only release can update what a stable CDN URL displays.
            self._render_generations[region] += 1
        if github_probe is not None and not failures:
            await self._persist_repo_meta(github_probe)

        if staged_tables:
            logger.info(
                "[bdon] synced %s masterdata in %.1fs (%d updated, %d/%d tables)",
                profile.label,
                time.time() - started,
                len(staged_tables),
                present_tables,
                len(ALL_TABLES),
            )
            return True, staged_tables

        logger.info(
            "[bdon] %s masterdata verified unchanged (%d/%d tables)",
            profile.label,
            present_tables,
            len(ALL_TABLES),
        )
        return False, []

    async def check_and_sync_changes(
        self,
        regions: Iterable[str] | None = None,
        force: bool = False,
        parallel: bool = False,
    ) -> dict[str, Any]:
        """Checks remote sources for changes and pulls only modified regions/tables."""
        if regions is None:
            raw_regions = list(REGIONS)
        elif isinstance(regions, str):
            raw_regions = [regions]
        else:
            raw_regions = list(regions)

        unique = [region for region in dict.fromkeys(raw_regions) if region in REGIONS]
        checked_at = datetime.now().isoformat(timespec="seconds")

        github_probe: _GitHubProbe | None = None
        if unique and self._has_active_github_api():
            github_probe = await self._probe_github_repo(force=force)
            if not force and github_probe is not None and github_probe.not_modified and github_probe.commit_sha:
                all_current = True
                for region in unique:
                    local_meta = await asyncio.to_thread(self.local_meta, region)
                    has_all = await asyncio.to_thread(self.has_all_tables, region)
                    if (
                        not has_all
                        or local_meta.get("failures")
                        or local_meta.get("commit_sha") != github_probe.commit_sha
                    ):
                        all_current = False
                        break
                if all_current:
                    await self._persist_repo_meta(github_probe)
                    results = {region: (True, "已是最新") for region in unique}
                    ordered = {
                        region: results.get(region, (False, "未知区服"))
                        for region in raw_regions
                        if region in REGIONS or region not in results
                    }
                    return {
                        "checked_at": checked_at,
                        "changed_regions": [],
                        "resource_changed_regions": [],
                        "updated_tables": {},
                        "errors": {},
                        "results": ordered,
                    }

        changed_regions: list[str] = []
        resource_changed_regions: list[str] = []
        updated_tables: dict[str, list[str]] = {}
        errors: dict[str, str] = {}

        async def one(region: str) -> tuple[str, tuple[bool, str]]:
            warm_keys = [key for key in self._datasets if key[0] == region]
            old_meta = await asyncio.to_thread(self.local_meta, region)
            old_rv = str(old_meta.get("resource_version") or "")
            try:
                async with self._sync_locks[region]:
                    changed, updated = await self._sync_region_locked_detail(
                        region,
                        force=force,
                        github_probe=github_probe,
                        bypass_version_cache=True,
                    )
                if changed:
                    changed_regions.append(region)
                    updated_tables[region] = updated
                    new_meta = await asyncio.to_thread(self.local_meta, region)
                    new_rv = str(new_meta.get("resource_version") or "")
                    if force or (new_rv and new_rv != old_rv):
                        resource_changed_regions.append(region)
                    if warm_keys:
                        await self._refresh_warm_datasets(region, warm_keys)
                return region, (True, "已更新" if changed else "已是最新")
            except Exception as exc:  # noqa: BLE001 - summarised to the caller
                logger.warning("[bdon] sync %s failed: %s", region, exc)
                errors[region] = str(exc)
                return region, (False, str(exc))

        if parallel:
            pairs = await asyncio.gather(*(one(region) for region in unique))
            results = dict(pairs)
        else:
            results = {}
            for region in unique:
                _, value = await one(region)
                results[region] = value

        ordered: dict[str, tuple[bool, str]] = {}
        for region in raw_regions:
            if region in REGIONS:
                ordered[region] = results[region]
            elif region not in ordered:
                ordered[region] = (False, "未知区服")

        return {
            "checked_at": checked_at,
            "changed_regions": changed_regions,
            "resource_changed_regions": resource_changed_regions,
            "updated_tables": updated_tables,
            "errors": errors,
            "results": ordered,
        }

    async def sync_all(
        self,
        regions: Iterable[str],
        force: bool = False,
        parallel: bool = False,
    ) -> dict[str, tuple[bool, str]]:
        """Syncs several servers, returning one ``(ok, message)`` per region.

        ``parallel`` runs the regions concurrently, which cuts a first install
        from the sum of four downloads to the slowest one. Each region has its
        own lock, so the daily loop can keep calling this serially.
        """
        summary = await self.check_and_sync_changes(
            regions=regions, force=force, parallel=parallel
        )
        return summary["results"]

    async def daily_loop(
        self,
        region_provider: Callable[[], Iterable[str]],
        hour: int,
        minute: int,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        while True:
            now = datetime.now()
            target = now.replace(
                hour=max(0, min(23, int(hour))),
                minute=max(0, min(59, int(minute))),
                second=0,
                microsecond=0,
            )
            if target <= now:
                target += timedelta(days=1)
            await sleep(max(30.0, (target - now).total_seconds()))
            regions = list(region_provider())
            logger.info("[bdon] daily masterdata sync: %s", ",".join(regions))
            try:
                await self.sync_all(regions, force=False)
            except Exception:  # noqa: BLE001 - the loop must survive
                logger.exception("[bdon] daily sync failed")

    # -- loading ---------------------------------------------------------------
    def _load_dataset(self, region: str, script: str) -> Dataset:
        profile = REGIONS[region]
        tables: dict[str, Any] = {}
        for table in ALL_TABLES:
            path = self.table_path(region, table)
            try:
                tables[table] = _read_json(path)
            except FileNotFoundError:
                if table in REQUIRED_TABLES:
                    raise MasterDataError(f"缺少数据表 {table}")
                tables[table] = {"_allData": []}
            except ValueError as exc:
                if table in REQUIRED_TABLES:
                    raise MasterDataError(f"数据表 {table} 损坏: {exc}") from exc
                tables[table] = {"_allData": []}
        builder = DatasetBuilder(profile, self.asset_base, script)
        return builder.build(tables)

    # -- GitHub Tier 1 ---------------------------------------------------------
    def _github_repo_info(self) -> tuple[str, str] | None:
        for source in self.sources:
            info = github_api_repo_ref(source)
            if info is not None:
                return info
        return None

    def _has_active_github_api(self) -> bool:
        return (
            self._github_repo_info() is not None
            and time.time() >= self._api_blocked_until
        )

    async def _persist_repo_meta(self, probe: _GitHubProbe) -> None:
        payload = {
            "repo": probe.repo,
            "ref": probe.ref,
            "commit_sha": probe.commit_sha,
            "commit_etag": probe.commit_etag,
            "checked_at": datetime.now().isoformat(timespec="seconds"),
        }
        async with self._repo_meta_lock:
            await asyncio.to_thread(_write_json_atomic, self.repo_meta_path(), payload)

    async def _probe_github_repo(self, *, force: bool = False) -> _GitHubProbe | None:
        info = self._github_repo_info()
        if info is None or time.time() < self._api_blocked_until:
            return None
        repo, ref = info
        repo_meta = await asyncio.to_thread(self.local_repo_meta)
        same_repo = repo_meta.get("repo") == repo and repo_meta.get("ref") == ref
        prev_sha = str(repo_meta.get("commit_sha") or "") if same_repo else ""
        prev_etag = str(repo_meta.get("commit_etag") or "") if same_repo else ""

        url = f"https://api.github.com/repos/{repo}/commits/{ref}"
        headers = dict(_GITHUB_HEADERS)
        if not force and prev_etag:
            headers["If-None-Match"] = prev_etag

        try:
            status, resp_headers, body = await self._request_bytes(url, headers)
        except Exception as exc:  # noqa: BLE001 - fall back to Tier 2 manifest
            logger.debug("[bdon] GitHub commit probe failed, falling back: %s", exc)
            return None

        if status == 304:
            probe = _GitHubProbe(
                repo=repo,
                ref=ref,
                commit_sha=prev_sha,
                commit_etag=prev_etag,
                not_modified=True,
            )
            return probe

        try:
            payload = await asyncio.to_thread(_parse_json_bytes, body)
        except (UnicodeDecodeError, ValueError):
            return None
        if not isinstance(payload, dict) or not payload.get("sha"):
            return None

        commit_sha = str(payload["sha"])
        commit_etag = _header_ci(resp_headers, "etag") or prev_etag
        not_modified = (not force) and bool(prev_sha and commit_sha == prev_sha)
        return _GitHubProbe(
            repo=repo,
            ref=ref,
            commit_sha=commit_sha,
            commit_etag=commit_etag,
            not_modified=not_modified,
        )

    async def _ensure_github_tree(self, probe: _GitHubProbe) -> dict[str, str] | None:
        if probe.tree_shas is not None:
            return probe.tree_shas
        async with self._tree_lock:
            if probe.tree_shas is not None:
                return probe.tree_shas
            if time.time() < self._api_blocked_until or not probe.commit_sha:
                return None
            url = (
                f"https://api.github.com/repos/{probe.repo}"
                f"/git/trees/{probe.commit_sha}?recursive=1"
            )
            try:
                status, _, body = await self._request_bytes(url, dict(_GITHUB_HEADERS))
                if status != 200:
                    return None
                payload = await asyncio.to_thread(_parse_json_bytes, body)
            except Exception as exc:  # noqa: BLE001 - fall back to Tier 2
                logger.debug("[bdon] GitHub tree fetch failed, falling back: %s", exc)
                return None
            tree_items = payload.get("tree") if isinstance(payload, dict) else None
            if not isinstance(tree_items, list):
                return None
            probe.tree_shas = {
                str(entry["path"]): str(entry["sha"])
                for entry in tree_items
                if isinstance(entry, dict)
                and entry.get("type") == "blob"
                and entry.get("path")
                and entry.get("sha")
            }
            return probe.tree_shas

    # -- downloads -------------------------------------------------------------
    async def _remote_version(
        self, data_region: str, *, bypass_cache: bool = False
    ) -> dict[str, Any]:
        now = time.time()
        cached: dict[str, Any] | None = None
        if (
            not bypass_cache
            and self._version_cache is not None
            and now - self._version_cache[0] < _VERSION_CACHE_TTL
        ):
            cached = self._version_cache[1]
        else:
            async with self._version_lock:
                now = time.time()
                if (
                    not bypass_cache
                    and self._version_cache is not None
                    and now - self._version_cache[0] < _VERSION_CACHE_TTL
                ):
                    cached = self._version_cache[1]
                else:
                    cached_etag = self._version_cache[2] if self._version_cache else ""
                    cached_payload = self._version_cache[1] if self._version_cache else None
                    payload: dict[str, Any] | None = None
                    for source in self.sources:
                        if is_github_api_source(source) and time.time() < self._api_blocked_until:
                            continue
                        try:
                            url, headers = source_request(source, "current_version.json")
                            if cached_etag and cached_payload is not None:
                                headers = dict(headers)
                                headers["If-None-Match"] = cached_etag
                            status, resp_headers, data = await self._request_bytes(
                                url, headers
                            )
                            if status == 304 and cached_payload is not None:
                                new_etag = _header_ci(resp_headers, "etag") or cached_etag
                                self._version_cache = (time.time(), cached_payload, new_etag)
                                payload = cached_payload
                                break
                            parsed = await asyncio.to_thread(_parse_json_bytes, data)
                            if isinstance(parsed, dict):
                                new_etag = _header_ci(resp_headers, "etag")
                                self._version_cache = (time.time(), parsed, new_etag)
                                payload = parsed
                                break
                        except Exception:  # noqa: BLE001 - try the next mirror
                            continue
                    # Never cache {} on total mirror failure so retries recover immediately.
                    cached = payload if payload is not None else {}

        regions = cached.get("regions") if isinstance(cached, dict) else None
        if isinstance(regions, dict):
            entry = regions.get(data_region)
            if isinstance(entry, dict):
                return entry
        return {}

    async def _download_table_with_meta(
        self, data_region: str, table: str, *, etag: str | None = None
    ) -> tuple[Any, str, bool]:
        errors = []
        for source in self.sources:
            if is_github_api_source(source) and time.time() < self._api_blocked_until:
                errors.append(f"{source}: GitHub API 配额已用尽")
                continue
            try:
                url, headers = source_request(source, f"{data_region}/{table}.json")
                if etag:
                    headers = dict(headers)
                    headers["If-None-Match"] = etag
                status, resp_headers, data = await self._request_bytes(url, headers)
                if status == 304:
                    return None, _header_ci(resp_headers, "etag") or etag or "", True
                parsed = await asyncio.to_thread(_parse_json_bytes, data)
                return parsed, _header_ci(resp_headers, "etag"), False
            except Exception as exc:  # noqa: BLE001 - try the next mirror
                errors.append(f"{source}: {exc}")
        raise MasterDataError("; ".join(errors[-2:]) or "no source available")

    async def _download_table(self, data_region: str, table: str) -> Any:
        payload, _, _ = await self._download_table_with_meta(data_region, table)
        return payload

    async def _fetch_source(self, source: str, path: str) -> bytes:
        url, headers = source_request(source, path)
        if is_github_api_source(source) and time.time() < self._api_blocked_until:
            raise MasterDataError("GitHub API 配额已用尽")
        return await self._fetch_bytes(url, headers)

    def _persist_blocked_quota(self) -> None:
        repo_meta = self.local_repo_meta()
        repo_meta["api_blocked_until"] = self._api_blocked_until
        try:
            _write_json_atomic(self.repo_meta_path(), repo_meta)
        except OSError:
            pass

    def _note_github_quota(
        self, url: str, response: aiohttp.ClientResponse
    ) -> bool:
        """Updates the in-memory quota state; returns True when metadata must persist."""
        if not is_github_api_source(url):
            return False
        try:
            remaining = int(response.headers.get("x-ratelimit-remaining", "1"))
        except (TypeError, ValueError):
            return False
        if remaining > 0:
            return False
        try:
            reset_at = float(response.headers.get("x-ratelimit-reset", "0"))
        except (TypeError, ValueError):
            reset_at = 0.0
        now = time.time()
        if not math.isfinite(reset_at) or reset_at <= now:
            reset_at = now + 60
        reset_at = min(reset_at, now + 86400.0)
        should_persist = False
        if reset_at > now:
            before = self._api_blocked_until
            self._api_blocked_until = max(self._api_blocked_until, reset_at)
            should_persist = self._api_blocked_until > before
        if not self._api_quota_warned:
            self._api_quota_warned = True
            logger.info(
                "[bdon] GitHub API quota exhausted; falling back to the raw mirror"
            )
        return should_persist

    async def _request_bytes(
        self, url: str, extra_headers: dict[str, str] | None = None
    ) -> tuple[int, dict[str, str], bytes]:
        if (
            "_fetch_bytes" in self.__dict__
            or type(self)._fetch_bytes is not MasterDataManager._fetch_bytes
        ):
            data = await self._fetch_bytes(url, extra_headers)
            return 200, {}, data
        return await self._http_get_bytes(url, extra_headers)

    async def _http_get_bytes(
        self, url: str, extra_headers: dict[str, str] | None = None
    ) -> tuple[int, dict[str, str], bytes]:
        if not is_public_http_url(url):
            raise MasterDataError(f"拒绝非公网数据源：{url}")
        headers = {
            "User-Agent": "astrbot-plugin-bdon/1.0 (+https://github.com/StarMoe-org/moenotes)",
            "Accept": "application/json,*/*",
        }
        if extra_headers:
            headers.update(extra_headers)
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        session = self._get_session()
        current = url
        for _hop in range(4):
            if not is_public_http_url(current):
                raise MasterDataError("拒绝非公网数据源")
            async with session.get(
                current,
                headers=headers,
                timeout=timeout,
                allow_redirects=False,
            ) as response:
                if self._note_github_quota(current, response):
                    await asyncio.to_thread(self._persist_blocked_quota)
                if response.status == 304:
                    return 304, dict(response.headers), b""
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.headers.get("Location") or ""
                    if not location:
                        raise MasterDataError("HTTP 重定向缺少目标地址")
                    current = urljoin(current, location)
                    continue
                if response.status != 200:
                    if is_github_api_source(current) and response.status in {403, 429}:
                        raise MasterDataError(f"GitHub API 限流 (HTTP {response.status})")
                    raise MasterDataError(f"HTTP {response.status}")
                try:
                    raw = await read_limited(response, 64 * 1024 * 1024)
                except ResponseTooLargeError as exc:
                    raise MasterDataError("数据表超过 64 MiB 上限") from exc
                return 200, dict(response.headers), raw
        raise MasterDataError("数据源重定向次数过多")

    async def _fetch_bytes(
        self, url: str, extra_headers: dict[str, str] | None = None
    ) -> bytes:
        status, _, data = await self._http_get_bytes(url, extra_headers)
        if status == 304:
            raise MasterDataError("HTTP 304")
        return data
