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
    group: bool = False

    @property
    def storage_key(self) -> str:
        return _digest(self.platform, self.sender)

    def headers(self, region: str | None = None) -> dict[str, str]:
        if self.private:
            audience = "private"
        elif self.group:
            audience = "group"
        else:
            audience = "public"
        headers = {
            "X-BDON-Platform": self.platform,
            "X-BDON-Sender": self.sender,
            "X-BDON-Audience": audience,
        }
        if region is not None:
            # The cloud requires its normalized lowercase region in the scope
            # header; callers may still pass uppercase user input to commands.
            headers["X-BDON-Region"] = str(region).strip().lower()
        return headers


def original_sender_id(event: Any) -> str:
    """Return the adapter sender before third-party identity replacement.

    On QQ Official deployments other plugins may rewrite ``sender.user_id`` to a
    bound QQ number while keeping the adapter openid in event extras/session
    metadata.  Private private-chat origins still use the adapter session id,
    so callers validating proactive notification targets need the original id.
    """
    candidates: list[Any] = []
    get_extra = getattr(event, "get_extra", None)
    if callable(get_extra):
        try:
            candidates.append(get_extra("mzkbot_openid"))
        except Exception:  # noqa: BLE001 - optional identity metadata only
            pass
    message_obj = getattr(event, "message_obj", None)
    sender = getattr(message_obj, "sender", None) if message_obj is not None else None
    candidates.append(getattr(sender, "original_openid", None))
    for value in candidates:
        if not isinstance(value, str):
            continue
        text = value
        if (
            text
            and text == text.strip()
            and text.isprintable()
            and text.isascii()
            and len(text) <= 128
        ):
            return text
    return ""


_QQ_ADAPTER_TYPES = frozenset({"aiocqhttp", "qq_official", "qq_official_webhook"})


def _is_qq_number(sender: str) -> bool:
    return bool(sender) and len(sender) <= 12 and sender.isascii() and sender.isdigit()


def _at_qq(component: Any) -> str:
    cls_name = type(component).__name__
    if cls_name != "At" and getattr(component, "type", None) != "at":
        return ""
    raw = getattr(component, "qq", None)
    if raw is None:
        raw = getattr(component, "user_id", None)
    text = str(raw or "").strip()
    if not text or text.lower() == "all":
        return ""
    return text


def _at_name(component: Any) -> str:
    cls_name = type(component).__name__
    if cls_name != "At" and getattr(component, "type", None) != "at":
        return ""
    return str(getattr(component, "name", "") or "").strip()


def extract_at_targets(event: Any) -> tuple[str, ...]:
    """Return ordered unique user IDs mentioned via At segments (excluding bot self)."""
    msg_obj = getattr(event, "message_obj", None)
    segments = getattr(msg_obj, "message", None)
    if not isinstance(segments, (list, tuple)):
        if callable(getattr(event, "get_messages", None)):
            try:
                segments = event.get_messages()
            except Exception:
                segments = ()
        else:
            segments = ()
    self_id = str(getattr(msg_obj, "self_id", "") or "").strip()
    if not self_id and callable(getattr(event, "get_self_id", None)):
        try:
            self_id = str(event.get_self_id() or "").strip()
        except Exception:
            self_id = ""
    targets: list[str] = []
    seen: set[str] = set()
    for comp in segments or ():
        target = _at_qq(comp)
        if not target or (self_id and target == self_id):
            continue
        if not target.isascii() or not target.isprintable() or len(target) > 128:
            continue
        if target in seen:
            continue
        seen.add(target)
        targets.append(target)
    return tuple(targets)


def extract_at_labels(event: Any) -> tuple[str, ...]:
    """Return literal ``@name`` / ``@qq`` strings carried by At segments (for stripping from args)."""
    msg_obj = getattr(event, "message_obj", None)
    segments = getattr(msg_obj, "message", None)
    if not isinstance(segments, (list, tuple)):
        return ()
    self_id = str(getattr(msg_obj, "self_id", "") or "").strip()
    labels: list[str] = []
    for comp in segments:
        target = _at_qq(comp)
        if not target or (self_id and target == self_id):
            continue
        labels.append(f"@{target}")
        name = _at_name(comp)
        if name:
            labels.append(f"@{name}")
    return tuple(labels)


def actor_for_target(event: Any, target_sender: str) -> Actor | None:
    """Resolve a synthetic public-only ``Actor`` for an ``@member`` target."""
    sender = str(target_sender or "").strip()
    if not sender or not sender.isascii() or not sender.isprintable() or len(sender) > 128 or sender == "default":
        return None
    adapter_type = _event_id(event, "get_platform_name")
    if adapter_type.lower() in _QQ_ADAPTER_TYPES and _is_qq_number(sender):
        platform = "qq"
    else:
        caller = actor_from_event(event)
        if caller is None:
            return None
        platform = caller.platform
    return Actor(platform, sender, private=False, group=True)


def actor_from_event(event: Any) -> Actor | None:
    adapter_type = _event_id(event, "get_platform_name")
    adapter = _event_id(event, "get_platform_id")
    bot = _event_id(event, "get_self_id")
    sender = _event_id(event, "get_sender_id")
    if not (adapter_type and adapter and bot and sender and sender.isascii()) or sender == "default":
        return None
    try:
        raw_group = event.get_group_id()
        private_chat = event.is_private_chat()
    except Exception:  # missing or contradictory audience is public-only
        raw_group = None
        private_chat = None
    valid_group = (
        isinstance(raw_group, str)
        and raw_group == raw_group.strip()
        and raw_group.isprintable()
        and 0 < len(raw_group) <= 128
    )
    private = private_chat is True and isinstance(raw_group, str) and not raw_group
    group = private_chat is False and valid_group
    # QQ official's get_self_id() changes with the scene (bot openid,
    # "unknown_selfid", "qq_official"), and multiple adapter instances can
    # carry the same QQ account. Numeric QQ senders therefore use Haruki's
    # stable "qq" platform key instead of hashing adapter metadata.
    if adapter_type.lower() in _QQ_ADAPTER_TYPES and _is_qq_number(sender):
        platform = "qq"
    else:
        platform = "bot:" + _digest(adapter_type, adapter, bot)[:28]
    return Actor(platform, sender, private, group)


@dataclass(frozen=True)
class SaveAccess:
    binding_id: int
    region: str
    profile_id: str
    generation: int
    snapshot_version: int
    proof_version: str
    stale: bool = False
    save_version: str = ""

    @classmethod
    def from_response(cls, value: Any, binding_id: int, region: str) -> SaveAccess | None:
        if not isinstance(value, dict):
            return None
        actual_id = value.get("bindingId")
        generation = value.get("generation")
        snapshot = value.get("snapshotVersion")
        proof = value.get("proofVersion")
        profile = value.get("profileId")
        stale = value.get("stale", False)
        save_version = value.get("saveVersion", "")
        if (
            type(actual_id) is not int or actual_id != binding_id or actual_id <= 0
            or value.get("region") != region
            or type(generation) is not int or generation <= 0
            or type(snapshot) is not int or snapshot < 0
            or not isinstance(proof, str) or not proof.strip()
            or not isinstance(profile, str) or not profile.strip()
            or type(stale) is not bool
            or not isinstance(save_version, str) or len(save_version) > 128
        ):
            return None
        return cls(binding_id, region, profile, generation, snapshot, proof, stale, save_version)

    def _core(self) -> tuple[int, str, str, int, int, str]:
        return (
            self.binding_id, self.region, self.profile_id, self.generation,
            self.snapshot_version, self.proof_version,
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SaveAccess):
            return NotImplemented
        return self._core() == other._core() and self.stale == other.stale

    def __hash__(self) -> int:
        return hash((self._core(), self.stale))

    def matches(self, payload: dict[str, Any], *, include_profile: bool = True) -> bool:
        scoped = payload if include_profile else {**payload, "profileId": self.profile_id}
        other = self.from_response(scoped, self.binding_id, self.region)
        return other is not None and self._core() == other._core()

    def same_binding(self, other: SaveAccess) -> bool:
        return (
            self.binding_id, self.region, self.profile_id, self.generation, self.proof_version
        ) == (
            other.binding_id, other.region, other.profile_id, other.generation, other.proof_version
        )
