"""Builds the published Our Notes asset URLs for one game server.

The asset service publishes every MasterData image as
``{base}/{region}/{language}/{key}/{label}.webp`` where ``key`` is the
MasterData path without its extension and ``label`` is the key's last segment.
The TW catalog is the service's default region, so its URLs have no region
segment.
"""

from __future__ import annotations

import ipaddress
import socket
import unicodedata
from urllib.parse import quote, urlparse

from .constants import RegionProfile


_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")
_IPV4_TRANSLATED = ipaddress.ip_network("::ffff:0:0:0/96")


def _is_public_ipv4(address: ipaddress.IPv4Address) -> bool:
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    ) and address.is_global


def _is_public_ipv6(address: ipaddress.IPv6Address) -> bool:
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or getattr(address, "is_site_local", False)
    ) and address.is_global


def _is_public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        # ::ffff:127.0.0.1 must be judged as the IPv4 loopback it really is.
        mapped = address.ipv4_mapped
        if mapped is not None:
            return _is_public_ipv4(mapped)
        # IPv4-compatible ::/96 is deprecated and Python's is_global misses
        # embedded loopback/private addresses such as ::127.0.0.1.
        if int(address) >> 32 == 0:
            return False
        # NAT64 prefixes embed arbitrary IPv4 destinations; reject literals
        # instead of letting a client map them onto internal services.
        if address in _NAT64_WELL_KNOWN or address in _NAT64_LOCAL:
            return False
        # IPv4-translated addresses (RFC 2765 ::ffff:0:0:0/96) embed the IPv4
        # destination in the low 32 bits; ipaddress.is_global reports True
        # even for ::ffff:0:127.0.0.1, so judge the embedded IPv4.
        if address in _IPV4_TRANSLATED:
            return _is_public_ipv4(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
        if address.sixtofour is not None:
            return _is_public_ipv4(address.sixtofour)
        teredo = address.teredo
        if teredo is not None:
            server, client = teredo
            return bool(_is_public_ipv4(server) and _is_public_ipv4(client))
        return _is_public_ipv6(address)
    return _is_public_ipv4(address)


def _normalize_hostname(raw: str) -> str | None:
    """Canonical ASCII host used for SSRF checks.

    URL hosts may use full-width digits/letters or Unicode dot separators that
    resolve to loopback on the HTTP stack even though ipaddress/inet_aton do
    not recognise them. NFKC + UTS46-style dot mapping + IDNA makes those
    spellings collapse to the ASCII hostname/address the client will resolve.
    """
    host = unicodedata.normalize("NFKC", raw).strip().lower()
    if not host:
        return None
    for dot in ("。", "．", "｡"):
        host = host.replace(dot, ".")
    if any(ch.isspace() or ord(ch) < 0x20 or ch in "%/\\" for ch in host):
        return None
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None
    host = host.rstrip(".")
    return host or None


def _valid_dns_hostname(host: str) -> bool:
    if not host or len(host) > 253:
        return False
    labels = host.split(".")
    for label in labels:
        if not 1 <= len(label) <= 63 or label[0] == "-" or label[-1] == "-":
            return False
        if any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789-" for ch in label):
            return False
    return True


def is_public_http_url(url: str) -> bool:
    """Whether a server-side fetch of ``url`` is allowed: public http(s) hosts.

    Blocks non-http schemes, localhost names and loopback / private / reserved
    address literals so a misconfigured base cannot turn the bot into an SSRF
    probe. Hostnames are NFKC + IDNA-normalized first so full-width digits,
    Unicode dot variants and percent-encoding tricks cannot hide loopback.
    DNS names are allowed on purpose: deployments behind Clash/sing-box TUN get
    synthetic fake-IP answers (198.18/15), and a separate lookup here would
    reject a host the HTTP client can still reach through the proxy.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    host = _normalize_hostname(parsed.hostname or "")
    if not host or host == "localhost" or host.endswith((".localhost", ".local")):
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        # Legacy IPv4 spellings (127.1, 2130706433, 0x7f000001, 0177.0.0.1)
        # resolve as loopback/private on common libc stacks; judge them by the
        # address they actually encode instead of treating them as DNS names.
        try:
            packed = socket.inet_aton(host)
        except OSError:
            return _valid_dns_hostname(host)
        return _is_public_address(str(ipaddress.IPv4Address(packed)))
    return _is_public_address(host)


class AssetBuilder:
    def __init__(
        self, base: str, region: RegionProfile, script: str = "simplified"
    ) -> None:
        self.base = base.rstrip("/")
        self.region = region
        # The TW catalog publishes both Chinese scripts; pick the one that
        # matches the command text so a Simplified query does not return
        # Traditional artwork (sticker images carry visible Chinese text).
        if region.key == "tw":
            self.language = "zh-Hans" if script == "simplified" else "zh-Hant"
        else:
            self.language = region.asset_language

    def url(self, path: str, label: str | None = None) -> str:
        key = path.strip().lstrip("/")
        if key.lower().endswith(".png"):
            key = key[:-4]
        # Member-card atlases are published under the original image's key.
        key = key.removesuffix("_atlas")
        if not key:
            return ""
        if label is None:
            label = f"{key.split('/')[-1]}.webp"
        segments = [
            self.region.asset_prefix,
            self.language,
            *key.split("/"),
            label,
        ]
        return self.base + "/" + "/".join(quote(part, safe="") for part in segments if part)

    def alternate(self, path: str, label: str | None = None) -> str:
        """The other Chinese script, used as a browser-side fallback on TW."""
        if self.region.key != "tw":
            return ""
        alternate = "zh-Hant" if self.language == "zh-Hans" else "zh-Hans"
        key = path.strip().lstrip("/")
        if key.lower().endswith(".png"):
            key = key[:-4]
        key = key.removesuffix("_atlas")
        if not key:
            return ""
        if label is None:
            label = f"{key.split('/')[-1]}.webp"
        segments = [alternate, *key.split("/"), label]
        return self.base + "/" + "/".join(quote(part, safe="") for part in segments if part)

    def pair(self, path: str, label: str | None = None) -> tuple[str, str]:
        return self.url(path, label), self.alternate(path, label)

    def _assemble(self, segments: list[str]) -> str:
        return self.base + "/" + "/".join(
            quote(part, safe="") for part in segments if part
        )

    def derivative(self, key: str) -> tuple[str, str]:
        """One published derivative: ``{key}/{name}.webp``.

        The asset service repeats the derivative name as a directory, which is
        how the site addresses every published file (``member_full``,
        ``character_face_icon``, ``snap_full`` ...).  ``url`` keeps the older
        flat shape for callers that still use it; new code should prefer this.
        """
        key = key.strip().strip("/")
        if key.lower().endswith(".png"):
            key = key[:-4]
        if not key:
            return "", ""
        name = key.rsplit("/", 1)[-1]
        parts = key.split("/")
        primary = self._assemble(
            [self.region.asset_prefix, self.language, *parts, f"{name}.webp"]
        )
        alternate = ""
        if self.region.key == "tw":
            other = "zh-Hant" if self.language == "zh-Hans" else "zh-Hans"
            alternate = self._assemble([other, *parts, f"{name}.webp"])
        return primary, alternate

    # -- helpers named after the MasterData paths ---------------------------------
    def jacket(self, asset_name: str) -> tuple[str, str]:
        return self.pair(f"Image/Jacket/{asset_name}.png")

    def card_full(self, asset_id: int) -> tuple[str, str]:
        return self.pair(f"MemberCard/{asset_id}/member_full_atlas.png")

    def card_thumb(self, asset_id: int) -> tuple[str, str]:
        return self.pair(f"MemberCard/{asset_id}/member_thumbnail_atlas.png")

    def support_full(self, asset_id: int) -> tuple[str, str]:
        return self.pair(f"SupportCard/{asset_id}/snap_full.png")

    def support_thumb(self, asset_id: int) -> tuple[str, str]:
        return self.pair(f"SupportCard/{asset_id}/snap_thumbnail.png")

    def stamp(self, asset_path: str) -> tuple[str, str]:
        return self.pair(f"{asset_path}.png")

    def comic(self, asset_name: str) -> tuple[str, str]:
        return self.pair(f"Image/Comic/{asset_name}.png")

    def event_logo(self, asset_path: str) -> tuple[str, str]:
        return self.pair(f"Image/Event/{asset_path}.png") if asset_path else ("", "")

    def event_background(self, asset_path: str) -> tuple[str, str]:
        return self.pair(f"Image/Event/{asset_path}.png") if asset_path else ("", "")

    def event_banner(self, asset_path: str) -> tuple[str, str]:
        return self.pair(f"Image/Event/{asset_path}.png") if asset_path else ("", "")

    def gacha_banner(self, asset_path: str) -> tuple[str, str]:
        return self.pair(f"{asset_path}.png") if asset_path else ("", "")

    def gacha_logo(self, asset_path: str) -> tuple[str, str]:
        return self.pair(f"{asset_path}.png") if asset_path else ("", "")

    def item(self, image_path: str) -> tuple[str, str]:
        return self.pair(f"{image_path}.png") if image_path else ("", "")

    def character_face(self, character_id: int) -> tuple[str, str]:
        return self.pair(f"Character/Image/{character_id}/character_face_icon.png")

    def skill_icon(self, asset_name: str) -> tuple[str, str]:
        return self.pair(f"Character/Skill/{asset_name}.png") if asset_name else ("", "")
