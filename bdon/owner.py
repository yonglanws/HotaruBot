"""Trusted AstrBot event scope and a versioned Cloud save access check."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any


def _digest(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode("ascii")).hexdigest()


def _event_id(event: Any, getter: str) -> str:
    try:
        value = getattr(event, getter)()
    except Exception:  # an adapter without stable identity cannot access private data
        return ""
    if not isinstance(value, str) and type(value) is not int:
        return ""
    text = str(value)
    if not text or text != text.strip() or not text.isprintable() or len(text) > 128:
        return ""
    return text


@dataclass(frozen=True)
class Actor:
    platform: str
    sender: str
    private: bool

    @property
    def storage_key(self) -> str:
        return _digest(self.platform, self.sender)

    def headers(self, region: str | None = None) -> dict[str, str]:
        headers = {
            "X-BDON-Platform": self.platform,
            "X-BDON-Sender": self.sender,
            "X-BDON-Audience": "private" if self.private else "public",
        }
        if region is not None:
            headers["X-BDON-Region"] = region
        return headers


def actor_from_event(event: Any) -> Actor | None:
    adapter_type = _event_id(event, "get_platform_name")
    adapter = _event_id(event, "get_platform_id")
    bot = _event_id(event, "get_self_id")
    sender = _event_id(event, "get_sender_id")
    if not (adapter_type and adapter and bot and sender and sender.isascii()) or sender == "default":
        return None
    try:
        group = event.get_group_id()
        private = event.is_private_chat() is True and isinstance(group, str) and not group
    except Exception:  # missing or contradictory audience is public-only
        private = False
    return Actor("bot:" + _digest(adapter_type, adapter, bot)[:28], sender, private)


@dataclass(frozen=True)
class SaveAccess:
    binding_id: int
    region: str
    profile_id: str
    generation: int
    snapshot_version: int
    proof_version: str

    @classmethod
    def from_response(cls, value: Any, binding_id: int, region: str) -> SaveAccess | None:
        if not isinstance(value, dict):
            return None
        actual_id = value.get("bindingId")
        generation = value.get("generation")
        snapshot = value.get("snapshotVersion")
        proof = value.get("proofVersion")
        profile = value.get("profileId")
        if (
            type(actual_id) is not int or actual_id != binding_id or actual_id <= 0
            or value.get("region") != region
            or type(generation) is not int or generation <= 0
            or type(snapshot) is not int or snapshot < 0
            or not isinstance(proof, str) or not proof.strip()
            or not isinstance(profile, str) or not profile.strip()
        ):
            return None
        return cls(binding_id, region, profile, generation, snapshot, proof)

    def matches(self, payload: dict[str, Any], *, include_profile: bool = True) -> bool:
        scoped = payload if include_profile else {**payload, "profileId": self.profile_id}
        return self == self.from_response(scoped, self.binding_id, self.region)

    def same_binding(self, other: SaveAccess) -> bool:
        return (
            self.binding_id, self.region, self.profile_id, self.generation, self.proof_version
        ) == (
            other.binding_id, other.region, other.profile_id, other.generation, other.proof_version
        )
