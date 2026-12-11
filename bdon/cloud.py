"""Async HTTP client for ournotes-cloud (Go backend + Haneoka worker)."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any
from urllib.parse import quote

import aiohttp

from .owner import Actor, SaveAccess
from .profile import (
    EventDeck,
    PlayerProfile,
    _number,
    parse_deck,
)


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
    card = payload.get("profileCard")
    card = card if isinstance(card, dict) else {}
    thumbnails = card.get("thumbnailUrls")
    pages = _number(card.get("pages"))
    if pages <= 0 and isinstance(thumbnails, list):
        pages = len(thumbnails)
    favorite = payload.get("favoriteMemberCard")
    favorite = favorite if isinstance(favorite, dict) else {}
    resolved_id = str(payload.get("profileId") or profile_id)
    return PlayerProfile(
        region=str(payload.get("region") or region),
        profile_id=resolved_id,
        player_id=str(payload.get("playerId") or resolved_id),
        name=str(payload.get("name") or "").strip() or f"玩家 {resolved_id}",
        rank_exp=_number(payload.get("rankExp")),
        last_updated_at=_number(payload.get("lastUpdatedAt")),
        profile_card_name=str(card.get("name") or "").strip(),
        profile_card_pages=pages,
        favorite_card_id=_number(favorite.get("cardId")),
        favorite_awake=_number(favorite.get("awakeCount")),
        favorite_card_rank=_number(favorite.get("cardRank")),
        favorite_live_skill=_number(favorite.get("liveSkillLevel")),
        favorite_performance_skill=_number(favorite.get("performanceSkillLevel")),
    )


class CloudClient:
    """Thin async client for ``ournotes-cloud``."""

    def __init__(
        self,
        base: str,
        api_key: str = "",
        timeout: int = 20,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self.base = (base or "").strip().rstrip("/")
        self.api_key = (api_key or "").strip()
        self.timeout = max(3, int(timeout))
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
    ) -> Any:
        if not self.configured:
            raise CloudError("尚未配置 ournotes-cloud 地址（cloud_base）", code="not_configured")
        url = f"{self.base}/{path.lstrip('/')}"
        req_id = (request_id or "").strip() or uuid.uuid4().hex[:16]
        headers: dict[str, str] = {"Accept": accept, "X-Request-Id": req_id}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        options = {}
        if actor is not None:
            headers.update(actor.headers(region))
            options["allow_redirects"] = False
        try:
            async with self._get_session().request(
                method, url, params=params, json=json_body, headers=headers, **options
            ) as response:
                raw = await response.read()
                content_type = response.headers.get("content-type", "")
                resp_req_id = (response.headers.get("X-Request-Id") or req_id).strip()
                if response.status in {200, 201, 202, 204}:
                    if response.status == 204 or not raw:
                        return None
                    if "application/json" in content_type or accept == "application/json":
                        try:
                            return json.loads(raw.decode("utf-8"))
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
        except (asyncio.TimeoutError, TimeoutError) as exc:
            raise CloudError(
                "ournotes-cloud 请求超时，请稍后重试", code="timeout", request_id=req_id
            ) from exc
        except aiohttp.ClientError as exc:
            raise CloudError(
                f"无法连接 ournotes-cloud：{exc}", code="network", request_id=req_id
            ) from exc

    @staticmethod
    def _error(
        status: int, raw: bytes, headers: Any, *, request_id: str = ""
    ) -> CloudError:
        text = raw.decode("utf-8", errors="replace")[:300]
        code = ""
        message = text
        resolved_req_id = (headers.get("X-Request-Id") or request_id or "").strip() if headers else request_id
        try:
            payload = json.loads(raw.decode("utf-8"))
            if isinstance(payload, dict):
                error = payload.get("error")
                if isinstance(error, dict):
                    code = str(error.get("code") or "")
                    message = str(error.get("message") or message)
                    resolved_req_id = str(error.get("requestId") or resolved_req_id or "").strip()
                elif isinstance(error, str):
                    code = error
                resolved_req_id = str(payload.get("requestId") or resolved_req_id or "").strip()
        except Exception:  # noqa: BLE001
            pass
        try:
            retry_after = int(headers.get("Retry-After") or 0) if headers else 0
        except (TypeError, ValueError):
            retry_after = 0
        return CloudError(
            message or f"HTTP {status}",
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
                return rows, default_region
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
                "无法核验当前存档归属（需要 bdon.moe 存档授权与云端核验来源）",
                status=403, code="proof_required",
            )
        return access

    async def import_save(
        self, binding_id: int, *, actor: Actor | None = None, region: str | None = None
    ) -> dict[str, Any]:
        payload = await self.request(
            "POST", "/v1/saves/import", json_body={"bindingId": int(binding_id)},
            actor=actor, region=region,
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
        payload = await self.request(
            "GET", f"/v1/saves/progression/{int(binding_id)}", params=params, actor=actor, region=region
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
        )
        return payload if isinstance(payload, dict) else {}

    async def get_deck_job(
        self, job_id: str, *, actor: Actor | None = None, region: str | None = None
    ) -> dict[str, Any]:
        payload = await self.request(
            "GET", f"/v1/deck/jobs/{quote(str(job_id), safe='')}", actor=actor, region=region
        )
        return payload if isinstance(payload, dict) else {}
