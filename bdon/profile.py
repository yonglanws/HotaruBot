"""MoeNotes Open Platform client, public profile models and the save binding store.

The Open Platform is the only source for a player's public profile: the game's
own site endpoints answer only for players StarMoe already tracks, while this
API answers for every player whose profile is public.  The client keeps the
Secret in memory and sends it only in the Authorization header.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import threading
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from heapq import nsmallest
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import aiohttp

from .bounded import ResponseTooLargeError, read_limited
from .numeric import bounded_text, coerce_int, strict_json_loads
from .owner import Actor

DEFAULT_API_BASE = "https://passport.bdon.moe/api/open/v1"
# The ranking card endpoint is public and mirrors the same rendered page.  It
# is a fallback for the background only, never for profile data.
PUBLIC_API_BASE = "https://api.bdon.moe/api/v1"

# tw/en/kr profile ids are 11 digits with a server prefix; jp is a positive
# int64.  A mismatched id is almost always a missing region prefix, so callers
# validate before spending an API call.
PROFILE_ID_PATTERNS: dict[str, re.Pattern[str]] = {
    "tw": re.compile(r"^2[0-9]{10}$"),
    "en": re.compile(r"^3[0-9]{10}$"),
    "kr": re.compile(r"^4[0-9]{10}$"),
    "jp": re.compile(r"^[0-9]{1,19}$"),
}

# Upper bound for one Open Platform response.  Saves are capped at 8 MiB by
# the platform; profile JSON and card images are far smaller.
MAX_PROFILE_RESPONSE_BYTES = 16 * 1024 * 1024

SAVE_SERVERS: dict[str, str] = {
    "tw": "intl",
    "en": "intl",
    "kr": "intl",
    "jp": "jp",
}

# The card endpoint renders 1224x688 pages; anything else is a layout change
# worth seeing rather than silently stretching.
PROFILE_CARD_SIZE = (1224, 688)


class ProfileError(RuntimeError):
    """One Open Platform failure with the HTTP facts the bot needs to explain it."""

    def __init__(
        self,
        message: str,
        *,
        status: int = 0,
        code: str = "",
        retry_after: int = 0,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after

    @property
    def not_found(self) -> bool:
        return self.status == 404

    @property
    def unauthorized(self) -> bool:
        return self.status in {401, 403}

    @property
    def rate_limited(self) -> bool:
        return self.status == 429


def validate_profile_id(region: str, value: str) -> str | None:
    """Returns the normalised profile id, or ``None`` when it cannot be one.

    Only the digit shape is checked; whether the player exists (or is public)
    is what the API's 404 answers.
    """
    profile_id = (value or "").strip()
    if profile_id[:1] in {"#", "＃"}:
        profile_id = profile_id[1:].strip()
    # ASCII digits only: str.isdigit() also accepts full-width and other
    # Unicode numerals that the game API never issues.
    if not profile_id or not profile_id.isascii() or not profile_id.isdigit():
        return None
    if len(profile_id) > 19:
        return None
    if region == "jp":
        number = int(profile_id)
        return str(number) if 0 < number < 2**63 else None
    pattern = PROFILE_ID_PATTERNS.get(region)
    return profile_id if pattern and pattern.fullmatch(profile_id) else None


def infer_profile_region(value: str) -> str | None:
    """The server a bare 11-digit profile id belongs to, if its prefix says so."""
    profile_id = (value or "").strip()
    if profile_id[:1] in {"#", "＃"}:
        profile_id = profile_id[1:].strip()
    if not profile_id or not profile_id.isascii() or not profile_id.isdigit():
        return None
    if re.fullmatch(r"2[0-9]{10}", profile_id):
        return "tw"
    if re.fullmatch(r"3[0-9]{10}", profile_id):
        return "en"
    if re.fullmatch(r"4[0-9]{10}", profile_id):
        return "kr"
    return None


def public_card_url(region: str, profile_id: str, page: int = 1) -> str:
    return (
        f"{PUBLIC_API_BASE}/{region}/ranking/profile/"
        f"{quote(str(profile_id), safe='')}/card/{int(page)}"
    )


def _number(value: Any, default: int = 0) -> int:
    return coerce_int(value, default)


@dataclass
class PlayerProfile:
    """The public fields the card shows, parsed from ``playerProfile``."""

    region: str
    profile_id: str
    player_id: str
    name: str
    rank_exp: int
    last_updated_at: int
    profile_card_name: str
    profile_card_pages: int
    favorite_card_id: int
    favorite_awake: int
    favorite_card_rank: int
    favorite_live_skill: int
    favorite_performance_skill: int

    @property
    def has_favorite(self) -> bool:
        return self.favorite_card_id > 0


def parse_profile(payload: Any, region: str, profile_id: str) -> PlayerProfile:
    """Normalises one ``playerProfile`` object.

    ``id`` is the player id used by the favorites and deck endpoints;
    ``profileId`` is the public id the caller already has.  They are not
    interchangeable, so both are kept separately.
    """
    if not isinstance(payload, dict):
        raise ProfileError("资料响应格式不正确")
    payload_region = payload.get("region")
    if payload_region is not None and str(payload_region).strip().lower() != str(region).strip().lower():
        raise ProfileError("资料响应区服不匹配")
    payload_profile_id = payload.get("profileId")
    if payload_profile_id is not None and str(payload_profile_id).strip() != str(profile_id).strip():
        raise ProfileError("资料响应 ID 不匹配")
    card = payload.get("profileCard")
    card = card if isinstance(card, dict) else {}
    thumbnails = card.get("thumbnailUrl")
    pages = min(len(thumbnails), 64) if isinstance(thumbnails, list) else 0
    favorite = payload.get("favoriteMemberCard")
    favorite = favorite if isinstance(favorite, dict) else {}
    return PlayerProfile(
        region=str(region).strip().lower(),
        profile_id=str(profile_id),
        player_id=bounded_text(payload.get("id") or profile_id, 128) or str(profile_id),
        name=bounded_text(payload.get("name"), 64) or f"玩家 {profile_id}",
        rank_exp=_number(payload.get("rankExp")),
        last_updated_at=_number(payload.get("lastUpdatedAt")),
        profile_card_name=bounded_text(card.get("name"), 64),
        profile_card_pages=pages,
        favorite_card_id=_number(favorite.get("cardId")),
        favorite_awake=_number(favorite.get("awakeCount")),
        favorite_card_rank=_number(favorite.get("cardRank")),
        favorite_live_skill=_number(favorite.get("liveSkillLevel")),
        favorite_performance_skill=_number(favorite.get("performanceSkillLevel")),
    )


@dataclass
class DeckSlot:
    member_card_id: int
    member_awake: int
    member_rank: int
    support_card_id: int
    support_rank: int


@dataclass
class EventDeck:
    name: str
    total_power: int
    slots: list[DeckSlot]


# A deck has a handful of slots; cap parsed entries so a hostile oversized
# cards list cannot drive unbounded sorting/retention or template output.
MAX_DECK_SLOTS = 16


def parse_deck(payload: Any) -> EventDeck | None:
    """The current event's deck; ``None`` when the payload has no cards."""
    if not isinstance(payload, dict):
        return None
    cards = payload.get("cards")
    if not isinstance(cards, list):
        return None
    # slotIndex is the game's left-to-right order; the response is not guaranteed
    # to be sorted. Keep only the lowest slot indexes with bounded heap memory.
    ordered = nsmallest(
        MAX_DECK_SLOTS,
        (entry for entry in cards if isinstance(entry, dict)),
        key=lambda entry: _number(entry.get("slotIndex")),
    )
    slots: list[DeckSlot] = []
    for entry in ordered:
        member = entry.get("memberCard")
        member = member if isinstance(member, dict) else {}
        support = entry.get("supportCard")
        support = support if isinstance(support, dict) else {}
        slots.append(
            DeckSlot(
                member_card_id=_number(member.get("cardId")),
                member_awake=_number(member.get("awakeCount")),
                member_rank=_number(member.get("cardRank")),
                support_card_id=_number(support.get("cardId")),
                support_rank=_number(support.get("rank")),
            )
        )
    return EventDeck(
        name=bounded_text(payload.get("name"), 64),
        total_power=_number(payload.get("totalPower")),
        slots=slots,
    )


@dataclass
class ProfileBundle:
    """Everything one render needs, cached together so a repeat is one lookup."""

    profile: PlayerProfile
    favorites: int | None
    level: int | None
    deck: EventDeck | None
    fetched_at: float
    avatar_id: int | None = None
    event_id: int | None = None
    complete: bool = True


class _RateLimiter:
    """The documented 100/minute and 10000/day budget, shared by one Secret."""

    def __init__(self, per_minute: int = 100, per_day: int = 10_000) -> None:
        self.per_minute = max(1, int(per_minute))
        self.per_day = max(1, int(per_day))
        self._minute: deque[float] = deque()
        self._day_key = ""
        self._day_count = 0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                while self._minute and now - self._minute[0] >= 60.0:
                    self._minute.popleft()
                today = datetime.now(timezone.utc).date().isoformat()
                if today != self._day_key:
                    self._day_key = today
                    self._day_count = 0
                if self._day_count >= self.per_day:
                    raise ProfileError(
                        "今日 Open Platform 调用额度已用完，请明天再试",
                        status=429,
                        code="daily_limit",
                    )
                if len(self._minute) < self.per_minute:
                    self._minute.append(now)
                    self._day_count += 1
                    return
                wait = 60.0 - (now - self._minute[0]) + 0.05
            await asyncio.sleep(max(0.1, wait))


class MoeNotesClient:
    """Minimal async client for the endpoints the bot uses.

    A session can be injected for tests.  The client owns its session unless
    one is passed in, and ``close`` only closes the session it owns.
    """

    def __init__(
        self,
        secret: str,
        base: str = DEFAULT_API_BASE,
        timeout: int = 25,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self.secret = (secret or "").strip()
        self.base = (base or DEFAULT_API_BASE).rstrip("/")
        self.timeout = max(5, int(timeout))
        self._session = session
        self._owns_session = session is None
        self._limiter = _RateLimiter()
        # The platform documents four concurrent requests per user.
        self._semaphore = asyncio.Semaphore(4)

    @property
    def configured(self) -> bool:
        return bool(self.secret)

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=8, ttl_dns_cache=300),
                timeout=aiohttp.ClientTimeout(total=self.timeout),
            )
        return self._session

    async def close(self) -> None:
        if self._owns_session and self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    # -- transport -------------------------------------------------------------
    async def _request(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
        accept: str = "application/json",
    ) -> bytes:
        if not self.configured:
            raise ProfileError(
                "尚未配置 MoeNotes Open Platform Secret", code="not_configured"
            )
        await self._limiter.acquire()
        url = f"{self.base}/{path.lstrip('/')}"
        headers = {
            "Authorization": f"Bearer {self.secret}",
            "Accept": accept,
        }
        async with self._semaphore:
            try:
                async with self._get_session().get(
                    url,
                    params=params,
                    headers=headers,
                    allow_redirects=False,
                ) as response:
                    raw = await read_limited(response, MAX_PROFILE_RESPONSE_BYTES)
                    if response.status == 200:
                        return raw
                    raise self._error(response.status, raw, response.headers)
            except ProfileError:
                raise
            except ResponseTooLargeError as exc:
                raise ProfileError(
                    "Open Platform 响应超过大小上限", code="too_large"
                ) from exc
            except (asyncio.TimeoutError, TimeoutError) as exc:
                raise ProfileError(
                    "Open Platform 请求超时，请稍后重试", code="timeout"
                ) from exc
            except aiohttp.ClientError as exc:
                raise ProfileError(
                    "Open Platform 连接失败，请稍后重试", code="network"
                ) from exc

    @staticmethod
    def _error(status: int, raw: bytes, headers: Any) -> ProfileError:
        try:
            payload = strict_json_loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001 - an error body is not guaranteed JSON
            payload = {}
        error = payload.get("error") if isinstance(payload, dict) else None
        if not isinstance(error, dict):
            error = payload if isinstance(payload, dict) else {}
        code = str(error.get("code") or error.get("error") or "").strip()[:64]
        message = str(error.get("message") or error.get("detail") or "").strip()[:300]
        try:
            retry_after = max(0, min(int(headers.get("Retry-After") or 0), 86400))
        except (AttributeError, TypeError, ValueError):
            retry_after = 0
        if status == 404:
            return ProfileError(
                "没有找到该玩家，或对方未公开资料", status=404, code=code or "not_found"
            )
        if status == 401:
            return ProfileError(
                "Open Platform Secret 无效，请管理员检查配置",
                status=401,
                code=code or "invalid_api_key",
            )
        if status == 403:
            return ProfileError(
                "Open Platform Secret 缺少所需权限（scope）",
                status=403,
                code=code or "insufficient_scope",
            )
        if status == 413:
            return ProfileError(
                "存档超过 Open Platform 的大小上限", status=413, code=code or "too_large"
            )
        if status == 429:
            return ProfileError(
                f"Open Platform 限流，请 {retry_after or 60} 秒后重试",
                status=429,
                code=code or "rate_limited",
                retry_after=retry_after or 60,
            )
        detail = f"：{message}" if message else ""
        return ProfileError(
            f"Open Platform 返回 HTTP {status}{detail}",
            status=status,
            code=code or f"http_{status}",
        )

    @staticmethod
    def _json(raw: bytes) -> dict[str, Any]:
        try:
            payload = strict_json_loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ProfileError("Open Platform 返回了无法解析的 JSON") from exc
        if not isinstance(payload, dict):
            raise ProfileError("Open Platform 返回了无法识别的数据")
        return payload

    # -- endpoints -------------------------------------------------------------
    async def profile(self, region: str, profile_id: str) -> PlayerProfile:
        raw = await self._request(
            f"moenotes/{region}/profile/{quote(str(profile_id), safe='')}"
        )
        payload = self._json(raw)
        return parse_profile(payload.get("playerProfile"), region, profile_id)

    async def players(self, region: str, account_ids: list[str]) -> list[dict[str, Any]]:
        if not account_ids:
            return []
        raw = await self._request(
            f"moenotes/{region}/profiles",
            params={"accountIds": ",".join(str(item) for item in account_ids[:100])},
        )
        payload = self._json(raw)
        players = payload.get("players")
        return [item for item in players if isinstance(item, dict)] if isinstance(players, list) else []

    async def favorites(self, region: str, player_id: str) -> int:
        raw = await self._request(
            f"moenotes/{region}/player/{quote(str(player_id), safe='')}/favorites"
        )
        return _number(self._json(raw).get("totalFavorite"))

    async def card(self, region: str, profile_id: str, page: int = 1) -> bytes:
        raw = await self._request(
            f"moenotes/{region}/profile/{quote(str(profile_id), safe='')}/card/{int(page)}",
            accept="image/png",
        )
        if not raw:
            raise ProfileError("资料卡图片为空")
        return raw

    async def event_deck(self, region: str, event_id: int, player_id: str) -> EventDeck | None:
        raw = await self._request(
            f"moenotes/{region}/event/{int(event_id)}/deck/"
            f"{quote(str(player_id), safe='')}"
        )
        payload = self._json(raw)
        return parse_deck(payload.get("deck"))

    async def save(self, save_server: str, account_id: str) -> bytes:
        """The raw gzip bytes of one authorised save; never written to disk."""
        return await self._request(
            f"saves/{quote(str(save_server), safe='')}/"
            f"{quote(str(account_id), safe='')}",
            accept="application/gzip",
        )


@dataclass
class SaveBinding:
    """A public profile bookmark. This metadata does not prove save ownership."""

    region: str
    profile_id: str
    save_server: str
    bound_at: str


class BindingStore:
    """Per-user save bindings in one small JSON file.

    The file holds identifiers only: no save contents and no Secret.  Writes
    replace the file atomically so a crash cannot truncate the bindings.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = asyncio.Lock()
        self._data: dict[str, dict[str, str]] | None = None

    def _load(self) -> dict[str, dict[str, str]]:
        if self._data is not None:
            return self._data
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        users = payload.get("users") if isinstance(payload, dict) else None
        if not isinstance(users, dict):
            users = {}
        self._data = {
            str(key): value for key, value in users.items() if isinstance(value, dict)
        }
        return self._data

    def _write(self, data: dict[str, dict[str, str]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(
            f"{self.path.name}.{os.getpid()}.{uuid.uuid4().hex}.part"
        )
        try:
            temporary.write_text(
                json.dumps({"users": data}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
        except OSError:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise

    async def get(self, user_key: str) -> SaveBinding | None:
        async with self._lock:
            entry = await asyncio.to_thread(lambda: self._load().get(str(user_key)))
        if not isinstance(entry, dict):
            return None
        region = str(entry.get("region") or "")
        profile_id = str(entry.get("profile_id") or "")
        if region not in SAVE_SERVERS or not profile_id:
            return None
        return SaveBinding(
            region=region,
            profile_id=profile_id,
            save_server=str(entry.get("save_server") or SAVE_SERVERS[region]),
            bound_at=str(entry.get("bound_at") or ""),
        )

    async def set(self, user_key: str, binding: SaveBinding) -> None:
        async with self._lock:
            data = dict(await asyncio.to_thread(self._load))
            data[str(user_key)] = {
                "region": binding.region,
                "profile_id": binding.profile_id,
                "save_server": binding.save_server,
                "bound_at": binding.bound_at,
            }
            await asyncio.to_thread(self._write, data)
            self._data = data

    async def remove(self, user_key: str) -> bool:
        async with self._lock:
            data = dict(await asyncio.to_thread(self._load))
            removed = data.pop(str(user_key), None) is not None
            if removed:
                await asyncio.to_thread(self._write, data)
                self._data = data
            return removed


class ScopedBindingStore:
    """Local public bookmarks; legacy records cannot attest a Bot namespace."""

    def __init__(self, path: Path, legacy_path: Path) -> None:
        self.path = path
        self.legacy_path = legacy_path
        self._lock = threading.Lock()

    @staticmethod
    def _normalize(data: Any) -> dict[str, Any] | None:
        """Returns a sanitized v2 store, or ``None`` when the top level is invalid.

        Malformed per-actor rows are dropped instead of failing every user's
        reads; profile ids are re-validated against the region's shape.
        """
        if (
            not isinstance(data, dict) or data.get("version") != 2
            or not isinstance(data.get("bookmarks"), dict)
            or not isinstance(data.get("unbound"), dict)
        ):
            return None
        bookmarks: dict[str, dict[str, dict[str, str]]] = {}
        for key, rows in data["bookmarks"].items():
            if not isinstance(key, str) or not isinstance(rows, dict):
                continue
            cleaned_rows: dict[str, dict[str, str]] = {}
            for region, row in rows.items():
                if region not in SAVE_SERVERS or not isinstance(row, dict):
                    continue
                profile_id = validate_profile_id(region, str(row.get("profile_id") or ""))
                if not profile_id:
                    continue
                bound_at = row.get("bound_at")
                cleaned_rows[region] = {
                    "profile_id": profile_id,
                    "bound_at": bound_at if isinstance(bound_at, str) else "",
                }
            if cleaned_rows:
                bookmarks[key] = cleaned_rows
        unbound: dict[str, list[str]] = {}
        for key, regions in data["unbound"].items():
            if not isinstance(key, str) or not isinstance(regions, (list, tuple, set)):
                continue
            cleaned = sorted(
                {region for region in regions if isinstance(region, str) and region in SAVE_SERVERS}
            )
            if cleaned:
                unbound[key] = cleaned
        legacy: list[dict[str, str]] = []
        raw_legacy = data.get("legacyBookmarks")
        if isinstance(raw_legacy, list):
            seen: set[tuple[str, str]] = set()
            for entry in raw_legacy:
                if not isinstance(entry, dict):
                    continue
                region = str(entry.get("region") or "")
                profile_id = validate_profile_id(region, str(entry.get("profile_id") or ""))
                if region in SAVE_SERVERS and profile_id and (region, profile_id) not in seen:
                    seen.add((region, profile_id))
                    legacy.append({"region": region, "profile_id": profile_id})
        return {
            "version": 2,
            "bookmarks": bookmarks,
            "unbound": unbound,
            "legacyBookmarks": legacy,
        }

    def _read(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return self._migrate_legacy()
        data = self._normalize(raw)
        if data is None:
            raise ValueError("invalid scoped binding store")
        return data

    def _migrate_legacy(self) -> dict[str, Any]:
        try:
            legacy = json.loads(self.legacy_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            legacy = {"users": {}}
        users = legacy.get("users") if isinstance(legacy, dict) else None
        if not isinstance(users, dict):
            raise ValueError("invalid legacy binding store")
        bookmarks = set()
        for entry in users.values():
            if isinstance(entry, dict):
                region = str(entry.get("region") or "")
                profile_id = validate_profile_id(region, str(entry.get("profile_id") or ""))
                if profile_id:
                    bookmarks.add((region, profile_id))
        data = {
            "version": 2,
            "bookmarks": {},
            "unbound": {},
            "legacyBookmarks": [
                {"region": region, "profile_id": profile_id} for region, profile_id in sorted(bookmarks)
            ],
        }
        self._write(data)
        return data

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(
            f"{self.path.name}.{os.getpid()}.{uuid.uuid4().hex}.part"
        )
        try:
            with temporary.open("w", encoding="utf-8") as output:
                json.dump(data, output, ensure_ascii=False, indent=2)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
        except OSError:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise

    def _apply(self, change):
        with self._lock:
            return change(self._read())

    async def migrate(self) -> None:
        await asyncio.to_thread(self._apply, lambda _data: None)

    def _read_existing_readonly(self) -> dict[str, Any] | None:
        """Reads ``profile_bindings_v2.json`` without ever creating or writing files."""
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError):
            return None
        return self._normalize(raw)

    async def peek_actor_bookmarks(self, actor: Actor) -> list[SaveBinding]:
        """Returns valid local bookmarks for ``actor`` without mutating disk."""
        def inspect() -> list[SaveBinding]:
            with self._lock:
                data = self._read_existing_readonly()
            if data is None:
                return []
            rows = data["bookmarks"].get(actor.storage_key, {})
            if not isinstance(rows, dict):
                return []
            unbound = set(data["unbound"].get(actor.storage_key, []) or [])
            found: list[SaveBinding] = []
            for candidate in ("tw", "jp", "en", "kr"):
                row = rows.get(candidate)
                if not isinstance(row, dict) or candidate in unbound:
                    continue
                profile_id = validate_profile_id(candidate, str(row.get("profile_id") or ""))
                if profile_id:
                    found.append(
                        SaveBinding(
                            candidate,
                            profile_id,
                            SAVE_SERVERS[candidate],
                            str(row.get("bound_at") or ""),
                        )
                    )
            return found

        return await asyncio.to_thread(inspect)

    async def has_legacy_bookmarks(self) -> bool:
        """True when ``profile_bindings_v2.json`` exists with legacy or scoped records."""
        def inspect() -> bool:
            with self._lock:
                data = self._read_existing_readonly()
            if data is None:
                return False
            legacy = data.get("legacyBookmarks")
            if isinstance(legacy, list) and len(legacy) > 0:
                return True
            bookmarks = data.get("bookmarks")
            return isinstance(bookmarks, dict) and any(bool(v) for v in bookmarks.values())

        return await asyncio.to_thread(inspect)

    async def get(self, actor: Actor, region: str | None = None) -> SaveBinding | None:
        def select(data):
            rows = data["bookmarks"].get(actor.storage_key, {})
            unbound = set(data["unbound"].get(actor.storage_key, ()))
            regions = (region,) if region else ("tw", "jp", "en", "kr")
            for candidate in regions:
                row = rows.get(candidate)
                if candidate in SAVE_SERVERS and isinstance(row, dict) and candidate not in unbound:
                    profile_id = validate_profile_id(candidate, str(row.get("profile_id") or ""))
                    if profile_id:
                        return SaveBinding(
                            candidate,
                            profile_id,
                            SAVE_SERVERS[candidate],
                            str(row.get("bound_at") or ""),
                        )
            return None

        return await asyncio.to_thread(self._apply, select)

    async def set(self, actor: Actor, binding: SaveBinding) -> None:
        if binding.region not in SAVE_SERVERS:
            raise ValueError("invalid binding region")
        profile_id = validate_profile_id(binding.region, binding.profile_id)
        if not profile_id:
            raise ValueError("invalid profile id")

        def put(data):
            key = actor.storage_key
            data["bookmarks"].setdefault(key, {})[binding.region] = {
                "profile_id": profile_id, "bound_at": binding.bound_at,
            }
            removed = data["unbound"].get(key, [])
            if binding.region in removed:
                removed.remove(binding.region)
                if not removed:
                    data["unbound"].pop(key)
            self._write(data)

        await asyncio.to_thread(self._apply, put)

    async def remove(self, actor: Actor, region: str | None = None) -> bool:
        def drop(data):
            key = actor.storage_key
            rows = data["bookmarks"].get(key, {})
            targets = (region,) if region else tuple(SAVE_SERVERS)
            removed = any(target in rows for target in targets)
            for target in targets:
                rows.pop(target, None)
            if not rows:
                data["bookmarks"].pop(key, None)
            data["unbound"][key] = sorted(set(data["unbound"].get(key, ())) | set(targets))
            self._write(data)
            return removed

        return await asyncio.to_thread(self._apply, drop)


def format_timestamp(value: int, timezone_name: str = "UTC") -> str:
    """``MM-DD HH:MM`` in the server's timezone, or ``—`` when unknown."""
    if value <= 0:
        return "—"
    try:
        zone = ZoneInfo(timezone_name)
    except Exception:  # noqa: BLE001 - a missing tzdata falls back to UTC
        zone = timezone.utc
    try:
        return datetime.fromtimestamp(value, zone).strftime("%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return "—"


def now_label(timezone_name: str = "UTC") -> str:
    try:
        zone = ZoneInfo(timezone_name)
    except Exception:  # noqa: BLE001
        zone = timezone.utc
    current = datetime.now(zone)
    offset = current.utcoffset() or timedelta(0)
    hours = int(offset.total_seconds() // 3600)
    sign = "+" if hours >= 0 else "-"
    return f"{current.strftime('%Y-%m-%d %H:%M')} (UTC{sign}{abs(hours)})"


# M2 retains only validated image data URIs and content digests, never input
# bytes or any player/save structures. Age is measured from encoding, not hits.
_CARD_URI_CACHE: OrderedDict[bytes, tuple[float, str]] = OrderedDict()
_CARD_URI_CACHE_LIMIT = 8
_CARD_URI_CACHE_MAX_BYTES = 4 * 1024 * 1024
_CARD_URI_CACHE_TTL = 600.0
_CARD_URI_LOCK = threading.Lock()


def clear_card_uri_cache() -> None:
    with _CARD_URI_LOCK:
        _CARD_URI_CACHE.clear()


def _card_image_mime(raw: bytes) -> str:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _encode_card_uri(
    raw: bytes,
    mime: str,
    *,
    size: tuple[int, int] = PROFILE_CARD_SIZE,
    quality: int = 90,
) -> str:
    try:
        from PIL import Image
    except ImportError:
        return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
    from .imaging import check_image_pixels

    try:
        with Image.open(io.BytesIO(raw)) as image, io.BytesIO() as output:
            check_image_pixels(image)
            image.load()
            try:
                with image.convert("RGB") as converted:
                    if converted.size == size:
                        converted.save(output, "JPEG", quality=quality, optimize=True)
                    else:
                        with converted.resize(size, Image.Resampling.LANCZOS) as resized:
                            resized.save(output, "JPEG", quality=quality, optimize=True)
            except (OSError, KeyError, ValueError):
                return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
            return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")
    except (OSError, ValueError, Image.DecompressionBombError):
        return ""


def card_data_uri(
    raw: bytes,
    *,
    size: tuple[int, int] = PROFILE_CARD_SIZE,
) -> str:
    """Encode the profile-card image for detached HTML; do not retain raw bytes."""
    mime = _card_image_mime(raw)
    if not mime:
        return ""
    digest = hashlib.blake2b(raw, digest_size=16).digest()
    cache_key = (digest, size)
    with _CARD_URI_LOCK:
        now = time.monotonic()
        for key, (expires_at, _) in list(_CARD_URI_CACHE.items()):
            if expires_at <= now:
                del _CARD_URI_CACHE[key]
        cached = _CARD_URI_CACHE.get(cache_key)
        if cached is not None:
            _CARD_URI_CACHE.move_to_end(cache_key)
            return cached[1]
    quality = 90 if size == PROFILE_CARD_SIZE else 84
    value = _encode_card_uri(raw, mime, size=size, quality=quality)
    if not value or len(value) > _CARD_URI_CACHE_MAX_BYTES:
        return value
    with _CARD_URI_LOCK:
        _CARD_URI_CACHE[cache_key] = (time.monotonic() + _CARD_URI_CACHE_TTL, value)
        _CARD_URI_CACHE.move_to_end(cache_key)
        retained = sum(len(uri) for _, uri in _CARD_URI_CACHE.values())
        while len(_CARD_URI_CACHE) > _CARD_URI_CACHE_LIMIT or retained > _CARD_URI_CACHE_MAX_BYTES:
            _, (_, evicted) = _CARD_URI_CACHE.popitem(last=False)
            retained -= len(evicted)
    return value
