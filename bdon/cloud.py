"""Async HTTP client for ournotes-cloud (Go backend + ournotes-deck worker)."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any
from urllib.parse import parse_qsl, quote, urlsplit

import aiohttp

from .bounded import ResponseTooLargeError, read_limited
from .numeric import bounded_text, strict_json_loads
from .owner import Actor, SaveAccess
from .profile import (
    EventDeck,
    PlayerProfile,
    _number,
    parse_deck,
)

# Backend save import singleflight is bounded at 90s and HTTP WriteTimeout at
# 120s. Operations that may trigger it wait at least past the backend bound so
# the client does not abort a request the server is still completing.
SAVE_OPERATION_TIMEOUT_FLOOR = 105.0

# Upper bound for one cloud JSON/image response.  Profile cards and deck
# results fit comfortably; a runaway upstream cannot exhaust bot memory.
MAX_CLOUD_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_CLOUD_BINDING_ROWS = 20


class CloudError(RuntimeError):
    """One ournotes-cloud failure with HTTP status and machine code."""

    def __init__(
        self,
        message: str,
        *,
        status: int = 0,
        code: str = "",
        retry_after: int = 0,
        request_id: str = "",
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after
        self.request_id = request_id

    @property
    def not_found(self) -> bool:
        return self.status == 404

    @property
    def unauthorized(self) -> bool:
        return self.status in {401, 403}

    @property
    def rate_limited(self) -> bool:
        return self.status == 429


def parse_cloud_profile(payload: Any, region: str, profile_id: str) -> PlayerProfile:
    """Converts ``/v1/profile/{region}/{profileId}`` into ``PlayerProfile``."""
    if not isinstance(payload, dict):
        raise CloudError("ournotes-cloud 返回了无法识别的资料格式", code="protocol")
    payload_region = payload.get("region")
    if payload_region is not None and str(payload_region).strip().lower() != str(region).strip().lower():
        raise CloudError("ournotes-cloud 返回的资料区服不匹配", code="protocol")
    payload_profile_id = payload.get("profileId")
    if payload_profile_id is not None and str(payload_profile_id).strip() != str(profile_id).strip():
        raise CloudError("ournotes-cloud 返回的资料 ID 不匹配", code="protocol")
    card = payload.get("profileCard")
    card = card if isinstance(card, dict) else {}
    thumbnails = card.get("thumbnailUrls")
    pages = _number(card.get("pages"))
    if pages <= 0 and isinstance(thumbnails, list):
        pages = min(len(thumbnails), 64)
    favorite = payload.get("favoriteMemberCard")
    favorite = favorite if isinstance(favorite, dict) else {}
    resolved_id = str(profile_id)
    return PlayerProfile(
        region=str(region).strip().lower(),
        profile_id=resolved_id,
        player_id=bounded_text(payload.get("playerId") or resolved_id, 128) or resolved_id,
        name=bounded_text(payload.get("name"), 64) or f"玩家 {resolved_id}",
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


_DEFAULT_INVITE_BASE = "https://bdon.moe/account"


def _invite_base_parts(base: str) -> Any:
    try:
        parts = urlsplit((base or "").strip())
        port = parts.port
    except ValueError:
        return None
    if (
        parts.scheme != "https" or not parts.hostname
        or parts.username is not None or parts.password is not None
        or parts.query or parts.fragment or not parts.path.rstrip("/")
    ):
        return None
    return parts


def validate_binding_link(data: Any, *, invite_base: str = _DEFAULT_INVITE_BASE) -> dict[str, Any]:
    """Accept only the configured https MoeNotes account page and matching ticket."""
    expected = _invite_base_parts(invite_base) or _invite_base_parts(_DEFAULT_INVITE_BASE)
    if isinstance(data, dict) and expected is not None:
        ticket, code = data.get("ticket"), data.get("code")
        invite, ttl = data.get("invite"), data.get("expiresIn")
        if (
            isinstance(ticket, str) and re.fullmatch(r"[A-Za-z0-9_-]{43}", ticket)
            and isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code)
            and isinstance(invite, str)
            and type(ttl) is int and 0 < ttl <= 300
        ):
            try:
                parts = urlsplit(invite)
                port = parts.port
            except ValueError:
                parts, port = None, None
            query = parse_qsl(parts.query, keep_blank_values=True) if parts is not None else []
            if (
                parts is not None
                and parts.scheme == "https"
                and parts.hostname is not None
                and parts.hostname.lower() == expected.hostname.lower()
                and (port or 443) == (expected.port or 443)
                and parts.username is None and parts.password is None
                and parts.path.rstrip("/") == expected.path.rstrip("/")
                and len(query) == 1 and query[0][0] == "invite"
                and bool(re.fullmatch(r"[A-Za-z0-9._~%+-]+", query[0][1] or ""))
                and parts.fragment == "bind=" + ticket
            ):
                return data
    raise CloudError("MoeNotes 绑定链接格式无效", code="protocol")


class CloudClient:
    """Thin async client for ``ournotes-cloud``."""

    def __init__(
        self,
        base: str,
        api_key: str = "",
        timeout: int = 20,
        session: aiohttp.ClientSession | None = None,
        invite_base: str = "",
    ) -> None:
        self.base = (base or "").strip().rstrip("/")
        self.api_key = (api_key or "").strip()
        self.timeout = max(3, int(timeout))
        self.invite_base = (invite_base or _DEFAULT_INVITE_BASE).strip().rstrip("/")
        self._session = session
        self._owns_session = session is None

    @property
    def configured(self) -> bool:
        return bool(self.base)

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            headers = {"Accept": "application/json"}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=16, ttl_dns_cache=300),
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                headers=headers,
            )
        return self._session

    async def close(self) -> None:
        if self._owns_session and self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        accept: str = "application/json",
        actor: Actor | None = None,
        region: str | None = None,
        request_id: str | None = None,
        timeout: float | None = None,
    ) -> Any:
        if not self.configured:
            raise CloudError("尚未配置 ournotes-cloud 地址（cloud_base）", code="not_configured")
        url = f"{self.base}/{path.lstrip('/')}"
        req_id = (request_id or "").strip() or uuid.uuid4().hex[:16]
        headers: dict[str, str] = {"Accept": accept, "X-Request-Id": req_id}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        options: dict[str, Any] = {"allow_redirects": False}
        if timeout is not None and timeout > 0:
            options["timeout"] = aiohttp.ClientTimeout(total=float(timeout))
        if actor is not None:
            headers.update(actor.headers(region))
        try:
            async with self._get_session().request(
                method, url, params=params, json=json_body, headers=headers, **options
            ) as response:
                raw = await read_limited(response, MAX_CLOUD_RESPONSE_BYTES)
                content_type = response.headers.get("content-type", "")
                resp_req_id = (response.headers.get("X-Request-Id") or req_id).strip()
                if response.status in {200, 201, 202, 204}:
                    if response.status == 204 or not raw:
                        return None
                    if "application/json" in content_type or accept == "application/json":
                        try:
                            return strict_json_loads(raw.decode("utf-8"))
                        except Exception as exc:  # noqa: BLE001
                            if accept != "application/json":
                                return raw
                            raise CloudError(
                                "ournotes-cloud 返回了无法解析的 JSON",
                                status=response.status,
                                code="invalid_json",
                                request_id=resp_req_id,
                            ) from exc
                    return raw
                raise self._error(response.status, raw, response.headers, request_id=resp_req_id)
        except CloudError:
            raise
        except ResponseTooLargeError as exc:
            raise CloudError(
                "ournotes-cloud 响应超过大小上限",
                code="too_large",
                request_id=req_id,
            ) from exc
        except (asyncio.TimeoutError, TimeoutError) as exc:
            raise CloudError(
                "ournotes-cloud 请求超时，请稍后重试", code="timeout", request_id=req_id
            ) from exc
        except aiohttp.ClientError as exc:
            raise CloudError(
                "无法连接 ournotes-cloud，请稍后重试", code="network", request_id=req_id
            ) from exc

    @staticmethod
    def _error(
        status: int, raw: bytes, headers: Any, *, request_id: str = ""
    ) -> CloudError:
        def clip(value: Any, limit: int) -> str:
            return bounded_text(value, limit)

        code = ""
        message = ""
        resolved_req_id = clip(
            (headers.get("X-Request-Id") if headers else "") or request_id, 128
        )
        try:
            payload = strict_json_loads(raw.decode("utf-8"))
            if isinstance(payload, dict):
                error = payload.get("error")
                if isinstance(error, dict):
                    code = clip(error.get("code"), 64)
                    message = clip(error.get("message"), 300)
                    resolved_req_id = clip(
                        error.get("requestId") or resolved_req_id, 128
                    )
                elif isinstance(error, str):
                    code = clip(error, 64)
                resolved_req_id = clip(
                    payload.get("requestId") or resolved_req_id, 128
                )
        except Exception:  # noqa: BLE001
            pass
        try:
            retry_after = (
                max(0, min(int(headers.get("Retry-After") or 0), 86400))
                if headers
                else 0
            )
        except (TypeError, ValueError):
            retry_after = 0
        return CloudError(
            message or f"ournotes-cloud 返回 HTTP {status}",
            status=status,
            code=code or f"http_{status}",
            retry_after=retry_after,
            request_id=resolved_req_id,
        )

    async def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, params=params)

    async def post_json(self, path: str, body: dict[str, Any]) -> Any:
        return await self.request("POST", path, json_body=body)

    # -- profile / query endpoints --------------------------------------------

    async def profile(self, region: str, profile_id: str) -> PlayerProfile:
        payload = await self.get_json(
            f"/v1/profile/{quote(region, safe='')}/{quote(str(profile_id), safe='')}"
        )
        return parse_cloud_profile(payload, region, profile_id)

    async def players(self, region: str, account_ids: list[str]) -> list[dict[str, Any]]:
        if not account_ids:
            return []
        payload = await self.get_json(
            f"/v1/profiles/{quote(region, safe='')}",
            params={"accountIds": ",".join(str(item) for item in account_ids[:100])},
        )
        players = payload.get("players") if isinstance(payload, dict) else None
        return [item for item in players if isinstance(item, dict)] if isinstance(players, list) else []

    async def favorites(self, region: str, player_id: str) -> int:
        payload = await self.get_json(
            f"/v1/player/{quote(region, safe='')}/{quote(str(player_id), safe='')}/favorites"
        )
        return _number(payload.get("totalFavorite") if isinstance(payload, dict) else 0)

    async def card(self, region: str, profile_id: str, page: int = 1) -> bytes:
        raw = await self.request(
            "GET",
            f"/v1/profile/{quote(region, safe='')}/{quote(str(profile_id), safe='')}/card/{int(page)}",
            accept="image/png",
        )
        if not isinstance(raw, (bytes, bytearray)) or not raw:
            raise CloudError("资料卡图片为空", code="empty")
        return bytes(raw)

    async def event_deck(self, region: str, event_id: int, player_id: str) -> EventDeck | None:
        payload = await self.get_json(
            f"/v1/event/{quote(region, safe='')}/{int(event_id)}/deck/{quote(str(player_id), safe='')}"
        )
        if not isinstance(payload, dict):
            return None
        return parse_deck(payload.get("deck"))

    async def raw_event_deck(self, region: str, event_id: int, player_id: str) -> dict[str, Any]:
        payload = await self.get_json(
            f"/v1/event/{quote(region, safe='')}/{int(event_id)}/deck/{quote(str(player_id), safe='')}"
        )
        return payload if isinstance(payload, dict) else {}

    async def event_ranking(self, region: str, event_id: int, ranks: str = "1,10,100") -> dict[str, Any]:
        payload = await self.get_json(
            f"/v1/event/{quote(region, safe='')}/{int(event_id)}/ranking",
            params={"ranks": ranks},
        )
        return payload if isinstance(payload, dict) else {}

    async def music_ranking(self, region: str, music_id: int) -> dict[str, Any]:
        """Public score leaderboard for one song."""
        payload = await self.get_json(
            f"/v1/music/{quote(region, safe='')}/{int(music_id)}/ranking"
        )
        if not isinstance(payload, dict):
            raise CloudError("ournotes-cloud 返回了无法识别的歌曲排位格式", code="protocol")
        return payload

    async def challenge_ranking(self, region: str, challenge_music_id: int) -> dict[str, Any]:
        """Public score leaderboard for one event Challenge Live song."""
        payload = await self.get_json(
            f"/v1/challenge/{quote(region, safe='')}/{int(challenge_music_id)}/ranking"
        )
        if not isinstance(payload, dict):
            raise CloudError("ournotes-cloud 返回了无法识别的挑战曲排位格式", code="protocol")
        return payload

    async def challenge_total_ranking(self, region: str, event_id: int) -> dict[str, Any]:
        """Public total-score leaderboard across an event's Challenge Live songs."""
        payload = await self.get_json(
            f"/v1/event/{quote(region, safe='')}/{int(event_id)}/challenge-total-ranking"
        )
        if not isinstance(payload, dict):
            raise CloudError("ournotes-cloud 返回了无法识别的挑战总榜格式", code="protocol")
        return payload

    async def arena_ranking(
        self,
        region: str,
        season_id: int,
        ranking_start: int,
        ranking_end: int,
        *,
        band_id: int | None = None,
    ) -> dict[str, Any]:
        """Public Arena leaderboard; an explicit ``band_id=0`` remains a query parameter."""
        params = {"bandId": str(int(band_id))} if band_id is not None else None
        payload = await self.get_json(
            f"/v1/arena/{quote(region, safe='')}/{int(season_id)}/ranking/"
            f"{int(ranking_start)}/{int(ranking_end)}",
            params=params,
        )
        if not isinstance(payload, dict):
            raise CloudError("ournotes-cloud 返回了无法识别的激奏舞台排行格式", code="protocol")
        return payload

    async def arena_player(
        self,
        region: str,
        season_id: int,
        band_id: int,
        profile_id: str,
        *,
        window: int = 5,
    ) -> dict[str, Any]:
        """Personal Arena row and surrounding rank window for one profile id."""
        payload = await self.get_json(
            f"/v1/arena/{quote(region, safe='')}/{int(season_id)}/player/"
            f"{quote(str(profile_id), safe='')}",
            params={"bandId": str(int(band_id)), "window": str(int(window))},
        )
        if not isinstance(payload, dict):
            raise CloudError("ournotes-cloud 返回了无法识别的个人激奏排行格式", code="protocol")
        return payload

    async def ranking_line(self, region: str, event_id: int, ranks: str = "1,10,100") -> dict[str, Any]:
        """Current line from the optional ranking history service."""
        payload = await self.get_json(
            f"/v1/ranking/events/{quote(region, safe='')}/{int(event_id)}/line",
            params={"ranks": ranks},
        )
        return payload if isinstance(payload, dict) else {}

    async def ranking_history(
        self, region: str, event_id: int, ranks: str = "1,10,100", step: str = "1h"
    ) -> dict[str, Any]:
        """History curve from the optional ranking history service."""
        payload = await self.get_json(
            f"/v1/ranking/events/{quote(region, safe='')}/{int(event_id)}/history",
            params={"ranks": ranks, "step": step},
        )
        return payload if isinstance(payload, dict) else {}

    async def sync_ranking_events(
        self, region: str, events: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Imports the event calendar so the sampler knows when to poll.

        The ranking service validates every event: ``startAt > 0`` and
        ``endAt > startAt``. Callers must skip undated events instead of
        sending 0 as a sentinel.
        """
        payload = await self.post_json(
            "/v1/ranking/events/sync",
            {
                "region": region,
                "source": "plugin-masterdata",
                "events": events,
            },
        )
        return payload if isinstance(payload, dict) else {}

    async def announcements(self, region: str, tab: str = "ALL") -> dict[str, Any]:
        payload = await self.get_json(
            f"/v1/announcements/{quote(region, safe='')}",
            params={"tab": tab},
        )
        return payload if isinstance(payload, dict) else {}

    async def openplatform_invite(self) -> str | None:
        payload = await self.get_json("/v1/openplatform/invite")
        if isinstance(payload, dict):
            invite = str(payload.get("invite") or "").strip()
            return invite or None
        return None

    # -- binding / save / deck endpoints --------------------------------------

    @staticmethod
    def _require_private_actor(actor: Actor) -> None:
        if not actor.private or actor.group:
            raise CloudError("MoeNotes 绑定仅限私聊", status=403, code="binding_scope_required")

    async def create_binding_link(self, *, actor: Actor) -> dict[str, Any]:
        self._require_private_actor(actor)
        data = await self.request("POST", "/v1/binding-links", json_body={}, actor=actor)
        return validate_binding_link(data, invite_base=self.invite_base)

    async def binding_link_status(self, ticket: str, *, actor: Actor) -> dict[str, Any]:
        self._require_private_actor(actor)
        if not isinstance(ticket, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", ticket):
            raise CloudError("MoeNotes 绑定状态无效", code="protocol")
        data = await self.request(
            "POST", "/v1/binding-links/status", json_body={"ticket": ticket}, actor=actor,
        )
        if not isinstance(data, dict) or data.get("state") not in ("pending", "expired", "completed"):
            raise CloudError("MoeNotes 绑定状态无效", code="protocol")
        return data

    async def list_bindings_with_preferences(
        self, platform: str, user_id: str, *, actor: Actor | None = None, region: str | None = None
    ) -> tuple[list[dict[str, Any]], str]:
        params = {"region": region} if region else None
        payload = await self.request(
            "GET", f"/v1/bindings/{quote(platform, safe='')}/{quote(user_id, safe='')}",
            params=params, actor=actor, region=region,
        )
        if isinstance(payload, dict) and "bindings" in payload:
            rows = payload["bindings"]
            default_region = str(payload.get("defaultRegion") or "").strip().lower()
            if rows is None:
                return [], default_region
            if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
                return rows[:MAX_CLOUD_BINDING_ROWS], default_region
        raise CloudError("ournotes-cloud 返回了无法识别的绑定列表", code="protocol")

    async def list_bindings(
        self, platform: str, user_id: str, *, actor: Actor | None = None, region: str | None = None
    ) -> list[dict[str, Any]]:
        rows, _ = await self.list_bindings_with_preferences(
            platform, user_id, actor=actor, region=region
        )
        return rows

    async def create_binding(
        self,
        platform: str,
        user_id: str,
        region: str,
        profile_id: str,
        *,
        set_primary: bool = False,
        actor: Actor | None = None,
    ) -> dict[str, Any]:
        payload = await self.request(
            "POST", "/v1/bindings",
            json_body={
                "platform": platform,
                "platformUserId": user_id,
                "region": region,
                "profileId": profile_id,
                "setPrimary": bool(set_primary),
            },
            actor=actor, region=region,
        )
        return payload if isinstance(payload, dict) else {}

    async def set_primary_binding(
        self, binding_id: int, *, actor: Actor | None = None, region: str | None = None
    ) -> dict[str, Any]:
        payload = await self.request(
            "PATCH", f"/v1/bindings/{int(binding_id)}/primary",
            json_body={}, actor=actor, region=region,
        )
        return payload if isinstance(payload, dict) else {}

    async def delete_binding(
        self, binding_id: int, *, actor: Actor | None = None, region: str | None = None
    ) -> dict[str, Any]:
        payload = await self.request(
            "DELETE", f"/v1/bindings/{int(binding_id)}", actor=actor, region=region
        )
        return payload if isinstance(payload, dict) else {}

    async def get_preferences(
        self, platform: str, user_id: str, *, actor: Actor | None = None
    ) -> str:
        payload = await self.request(
            "GET",
            f"/v1/preferences/{quote(platform, safe='')}/{quote(user_id, safe='')}",
            actor=actor,
        )
        if isinstance(payload, dict):
            return str(payload.get("defaultRegion") or "").strip().lower()
        return ""

    async def set_preferences(
        self, platform: str, user_id: str, default_region: str, *, actor: Actor | None = None
    ) -> str:
        payload = await self.request(
            "PUT",
            f"/v1/preferences/{quote(platform, safe='')}/{quote(user_id, safe='')}",
            json_body={"defaultRegion": default_region},
            actor=actor,
        )
        if isinstance(payload, dict):
            return str(payload.get("defaultRegion") or "").strip().lower()
        return default_region

    async def save_access(self, binding_id: int, *, actor: Actor, region: str) -> SaveAccess:
        payload = await self.request(
            "GET", f"/v1/bindings/{int(binding_id)}/save-access", actor=actor, region=region
        )
        access = SaveAccess.from_response(payload, binding_id, region)
        if access is None:
            raise CloudError(
                "当前账号尚未完成 MoeNotes 存档配对，请私聊发送「绑定 MoeNotes」重新配对",
                status=403, code="proof_required",
            )
        return access

    async def import_save(
        self, binding_id: int, *, actor: Actor | None = None, region: str | None = None
    ) -> dict[str, Any]:
        payload = await self.request(
            "POST", "/v1/saves/import", json_body={"bindingId": int(binding_id)},
            actor=actor, region=region,
            timeout=max(float(self.timeout), SAVE_OPERATION_TIMEOUT_FLOOR),
        )
        return payload if isinstance(payload, dict) else {}

    async def save_progression(
        self, binding_id: int, *, refresh: bool = False, auto_import: bool = True,
        actor: Actor | None = None, region: str | None = None,
    ) -> dict[str, Any]:
        params = {
            "refresh": "1" if refresh else "0",
            "autoImport": "1" if auto_import else "0",
        }
        req_timeout = (
            max(float(self.timeout), SAVE_OPERATION_TIMEOUT_FLOOR)
            if (auto_import or refresh)
            else None
        )
        payload = await self.request(
            "GET", f"/v1/saves/progression/{int(binding_id)}", params=params, actor=actor, region=region,
            timeout=req_timeout,
        )
        return payload if isinstance(payload, dict) else {}

    async def gacha_rates(self, region: str, gacha_id: int) -> dict[str, Any]:
        """Published/live gacha probabilities via ournotes-cloud."""
        payload = await self.get_json(
            f"/v1/gacha/{quote(region, safe='')}/{int(gacha_id)}/rates"
        )
        return payload if isinstance(payload, dict) else {}

    async def circle(self, region: str, circle_id: int | str) -> dict[str, Any]:
        """Club/Circle detail and member roster."""
        payload = await self.get_json(
            f"/v1/circle/{quote(region, safe='')}/{quote(str(circle_id), safe='')}"
        )
        return payload if isinstance(payload, dict) else {}

    async def circle_search(self, region: str, name: str) -> dict[str, Any]:
        """Search clubs/circles by name keyword."""
        payload = await self.get_json(
            f"/v1/circles/{quote(region, safe='')}/search",
            params={"name": str(name or "").strip()},
        )
        return payload if isinstance(payload, dict) else {}

    async def arena_deck_trend(self, region: str, season_id: int, music_id: int) -> dict[str, Any]:
        """Arena top deck card trend for a season + music pair."""
        payload = await self.get_json(
            f"/v1/arena/{quote(region, safe='')}/{int(season_id)}/music/{int(music_id)}/deck-trend"
        )
        return payload if isinstance(payload, dict) else {}

    async def deck_catalog(self, region: str) -> dict[str, Any]:
        payload = await self.get_json(f"/v1/deck/catalog/{quote(region, safe='')}")
        return payload if isinstance(payload, dict) else {}

    async def create_deck_job(
        self,
        *,
        binding_id: int,
        event_id: int,
        song_id: int,
        difficulty: str,
        goal: dict[str, Any],
        actor: Actor | None = None,
        region: str | None = None,
    ) -> dict[str, Any]:
        payload = await self.request(
            "POST", "/v1/deck/jobs",
            json_body={
                "bindingId": int(binding_id),
                "eventId": int(event_id),
                "songId": int(song_id),
                "difficulty": difficulty,
                "goal": goal,
            },
            actor=actor, region=region,
            timeout=max(float(self.timeout), SAVE_OPERATION_TIMEOUT_FLOOR),
        )
        return payload if isinstance(payload, dict) else {}

    async def get_deck_job(
        self, job_id: str, *, actor: Actor | None = None, region: str | None = None
    ) -> dict[str, Any]:
        payload = await self.request(
            "GET", f"/v1/deck/jobs/{quote(str(job_id), safe='')}", actor=actor, region=region
        )
        return payload if isinstance(payload, dict) else {}
