"""View-model builders for catalog extensions, character/box pages, and cloud features.

Keeps ``main.py`` lean while providing self-contained, unit-testable builders for:
- ``extract_another_vocals`` (ANVO rows on ``song_detail.html``)
- ``build_card_box_context`` (``/查箱`` owned/unowned card grid)
- ``build_character_detail_context`` (``/查角色`` profile, CV, birthday, cards)
- ``build_birthday_context`` (``/生日`` calendar & countdown)
- ``build_schedule_context`` (``/近期日程`` events, gachas, birthdays timeline)
- ``build_band_items_context`` (``/乐队道具`` band item buffs & upgrade steps)
- ``build_exchange_context`` (``/兑换所`` / ``/查道具`` shops & item lookup)
- ``build_degree_context`` (``/查称号`` titles & character rank unlock sources)
- ``build_circle_context`` & ``format_circle_text`` (``/查社团``)
- ``build_arena_deck_trend_context`` & ``format_arena_deck_trend_text`` (``/激奏配队``)
- ``build_reward_mining_context`` (``/歌曲奖励`` remaining reward mining calculator)
- ``build_song_efficiency_context`` (``/歌曲排行`` MoeNotes chart ranking)
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from .constants import (
    REGIONS,
    SCRIPT_TEXT_FIELDS,
)
from .models import clean_text
from .profile import format_timestamp


def _tz(name: str) -> Any:
    try:
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


def _load_text_resolver(
    manager: Any, region: str, script: str
) -> tuple[Any, dict[str, dict[str, Any]]]:
    fields = SCRIPT_TEXT_FIELDS.get(script, SCRIPT_TEXT_FIELDS["simplified"])
    raw_texts = manager.read_table(region, "MasterText") if hasattr(manager, "read_table") else []
    text_map = {
        str(row.get("_id")): row
        for row in raw_texts or ()
        if isinstance(row, dict) and row.get("_id")
    }

    def resolve_text(text_id: Any, *, allow_fallback: bool = True) -> str:
        tid = str(text_id or "").strip()
        if not tid:
            return ""
        row = text_map.get(tid)
        if not row:
            return tid if allow_fallback else ""
        for fname in fields:
            val = clean_text(str(row.get(fname) or "").strip())
            if val and val != tid:
                return val
        return tid if allow_fallback else ""

    return resolve_text, text_map


def extract_another_vocals(
    manager: Any, region: str, script: str, song_id: int, dataset: Any
) -> list[dict[str, str]]:
    """Return ANVO entries for ``song_id`` from ``MasterLiveMusicAnotherVocal``."""
    if not hasattr(manager, "read_table"):
        return []
    rows = manager.read_table(region, "MasterLiveMusicAnotherVocal") or []
    resolve_text, _ = _load_text_resolver(manager, region, script)
    chars = getattr(dataset, "characters", {}) or {}
    vocals: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        mid = int(row.get("_liveMusicId") or row.get("_musicId") or 0)
        if mid != song_id:
            continue
        label = resolve_text(row.get("_nameTextId") or row.get("_titleTextId") or "", allow_fallback=False)
        char_ids = row.get("_characterIds")
        if not isinstance(char_ids, list):
            single_cid = row.get("_characterId")
            char_ids = [single_cid] if single_cid else []
        names: list[str] = []
        for cid in char_ids:
            try:
                ch = chars.get(int(cid))
            except (TypeError, ValueError):
                ch = None
            if ch is not None:
                names.append(ch.short_name or ch.name)
        vocals.append({
            "label": label or f"Another Vocal #{row.get('_id', len(vocals) + 1)}",
            "vocalist_names": " / ".join(names),
        })
    return vocals


# ---------------------------------------------------------------------------
# /查箱 (Card Box)
# ---------------------------------------------------------------------------
_BOX_RARITY_TOKENS = {
    "4星": 4, "四星": 4, "ssr": 4, "4★": 4,
    "3星": 3, "三星": 3, "sr": 3, "3★": 3,
    "2星": 2, "二星": 2, "r": 2, "2★": 2,
    "1星": 1, "一星": 1, "1★": 1,
}
_BOX_ATTR_ALIASES = {
    "power": ("power", "powerful", "红", "紅", "力量"),
    "pure": ("pure", "绿", "綠", "纯粹", "純粹"),
    "cool": ("cool", "蓝", "藍", "冷静", "冷靜"),
    "happy": ("happy", "橙", "黄", "黃", "快乐", "快樂"),
    "cute": ("cute", "粉", "甜美"),
}


def build_card_box_context(
    dataset: Any,
    summary: Any,
    raw_args: str,
    *,
    limit: int = 48,
) -> dict[str, Any]:
    """Build owned/unowned card grid context for ``/查箱``."""
    tokens = [t.strip() for t in re.split(r"\s+", raw_args or "") if t.strip()]
    use_support = False
    mode = "owned"  # owned | missing | all
    rarities: set[int] = set()
    attr_terms: set[str] = set()
    sort_by = "rarity"  # rarity | power | id
    keywords: list[str] = []

    for tok in tokens:
        low = tok.lower()
        if low in {"支援", "支援卡", "support", "snap", "snaps"}:
            use_support = True
            continue
        if low in {"未持有", "缺少", "没抽到", "未拥有", "missing", "unowned"}:
            mode = "missing"
            continue
        if low in {"已持有", "拥有", "owned"}:
            mode = "owned"
            continue
        if low in {"全部", "all"}:
            mode = "all"
            continue
        if low in {"综合力", "战力", "power"}:
            sort_by = "power"
            continue
        if low in {"id", "最新", "new"}:
            sort_by = "id"
            continue
        if low in _BOX_RARITY_TOKENS:
            rarities.add(_BOX_RARITY_TOKENS[low])
            continue
        matched_attr = next((terms for terms in _BOX_ATTR_ALIASES.values() if low in terms), None)
        if matched_attr:
            attr_terms.update(matched_attr)
            continue
        keywords.append(low)

    all_cards = list(getattr(dataset, "supports" if use_support else "cards", []) or [])
    owned_rows = getattr(summary, "support_cards" if use_support else "member_cards", []) or []
    owned_by_id = {int(row.card_id): row for row in owned_rows if getattr(row, "card_id", None)}

    total_catalog = len(all_cards)
    total_owned = sum(1 for card in all_cards if card.id in owned_by_id)
    ssr_total = sum(1 for card in all_cards if card.rarity >= 4)
    ssr_owned = sum(1 for card in all_cards if card.rarity >= 4 and card.id in owned_by_id)

    filtered: list[tuple[Any, Any | None]] = []
    for card in all_cards:
        own = owned_by_id.get(card.id)
        if mode == "owned" and own is None:
            continue
        if mode == "missing" and own is not None:
            continue
        if rarities and card.rarity not in rarities:
            continue
        if attr_terms:
            tlabel = str(getattr(card, "type_label", "") or "").lower()
            hay = str(getattr(card, "search_text", "") or "").lower()
            if not any(term in tlabel or term in hay for term in attr_terms):
                continue
        if keywords:
            hay = f"{getattr(card, 'title', '')} {getattr(card, 'search_text', '')} {getattr(card, 'character_name', '')} {getattr(card, 'band_name', '')}".lower()
            if not all(kw in hay for kw in keywords):
                continue
        filtered.append((card, own))

    if sort_by == "power":
        filtered.sort(key=lambda pair: (-int(getattr(pair[0], "total_power", 0) or 0), -pair[0].rarity, -pair[0].id))
    elif sort_by == "id":
        filtered.sort(key=lambda pair: -pair[0].id)
    else:
        filtered.sort(key=lambda pair: (-pair[0].rarity, -int(getattr(pair[1], "level", 0) or 0), -pair[0].id))

    capped = filtered[:limit]
    rows: list[dict[str, Any]] = []
    for card, own in capped:
        sub_name = getattr(card, "character_name", "") or getattr(card, "name", "")
        rows.append({
            "card": card,
            "owned": own is not None,
            "level": getattr(own, "level", None) if own is not None else None,
            "skill": getattr(own, "skill_level", None) if own is not None else None,
            "awake": getattr(own, "awake", None) if own is not None else None,
            "rank": getattr(own, "rank", None) if own is not None else None,
            "sub_name": sub_name,
        })

    return {
        "kind_label": "支援卡" if use_support else "成员卡",
        "is_support": use_support,
        "mode": mode,
        "mode_label": {"owned": "已持有", "missing": "未持有", "all": "图鉴对照"}.get(mode, "已持有"),
        "total_catalog": total_catalog,
        "total_owned": total_owned,
        "completion_pct": round(total_owned / total_catalog * 100.0, 1) if total_catalog else 0.0,
        "ssr_total": ssr_total,
        "ssr_owned": ssr_owned,
        "matched_total": len(filtered),
        "shown_count": len(rows),
        "overflow": max(0, len(filtered) - len(rows)),
        "items": rows,
        "query": raw_args.strip(),
    }


# ---------------------------------------------------------------------------
# /查角色 & /生日 & /近期日程
# ---------------------------------------------------------------------------
def resolve_character(dataset: Any, query: str) -> tuple[Any | None, list[Any]]:
    chars = [c for c in (getattr(dataset, "characters", {}) or {}).values()]
    q = (query or "").strip()
    if not q:
        playable = [c for c in chars if not getattr(c, "is_non_playable", False)]
        playable.sort(key=lambda c: (getattr(c, "display_order", 0), c.id))
        return None, playable
    if q.lstrip("#＃").isdigit():
        cid = int(q.lstrip("#＃"))
        exact = (getattr(dataset, "characters", {}) or {}).get(cid)
        if exact is not None:
            return exact, [exact]
    ql = q.lower()
    exact_hits = [
        c for c in chars
        if ql == str(c.name).lower() or ql == str(c.short_name).lower()
    ]
    if len(exact_hits) == 1:
        return exact_hits[0], exact_hits
    hits = [
        c for c in chars
        if ql in f"{c.name} {c.short_name} {getattr(c, 'search_names', '')} {getattr(c, 'band_name', '')}".lower()
    ]
    hits.sort(key=lambda c: (getattr(c, "is_non_playable", False), getattr(c, "display_order", 0), c.id))
    if len(hits) == 1:
        return hits[0], hits
    return None, hits


def build_character_detail_context(
    dataset: Any,
    char: Any,
    *,
    summary: Any = None,
    aliases: Iterable[str] = (),
) -> dict[str, Any]:
    cards = [
        c for c in (getattr(dataset, "cards", []) or [])
        if getattr(c, "character_id", None) == char.id
    ]
    cards.sort(key=lambda c: (-c.rarity, -c.id))
    rank = None
    if summary is not None and isinstance(getattr(summary, "character_ranks", None), dict):
        rank = summary.character_ranks.get(char.id)
    bday = (
        f"{char.birthday_month} 月 {char.birthday_day} 日"
        if getattr(char, "birthday_month", 0) and getattr(char, "birthday_day", 0)
        else ""
    )
    facts = [
        (k, v)
        for k, v in (
            ("所属乐队", getattr(char, "band_name", "")),
            ("担当", getattr(char, "part", "")),
            ("CV", getattr(char, "voice_actor", "")),
            ("生日", bday),
            ("身高", getattr(char, "height", "")),
            ("星座", getattr(char, "constellation", "")),
            ("血型", getattr(char, "blood_type", "")),
            ("学校", " ".join(p for p in (getattr(char, "school", ""), getattr(char, "school_class", "")) if p)),
            ("喜欢的食物", getattr(char, "favorite_food", "")),
            ("兴趣", getattr(char, "hobby", "")),
        )
        if v
    ]
    return {
        "char": char,
        "birthday_label": bday,
        "facts": facts,
        "cards": cards[:8],
        "card_count": len(cards),
        "save_rank": rank,
        "aliases": list(aliases)[:16],
    }


def _days_until_birthday(month: int, day: int, today: datetime) -> int | None:
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    for year in (today.year, today.year + 1):
        try:
            candidate = datetime(year, month, day, tzinfo=today.tzinfo)
        except ValueError:
            continue
        delta = (candidate.date() - today.date()).days
        if delta >= 0:
            return delta
    return None


def build_birthday_context(region: str, dataset: Any, *, now: datetime | None = None) -> dict[str, Any]:
    tz = _tz(REGIONS[region].timezone)
    current = (now or datetime.now(tz)).astimezone(tz)
    rows: list[dict[str, Any]] = []
    for char in (getattr(dataset, "characters", {}) or {}).values():
        m = int(getattr(char, "birthday_month", 0) or 0)
        d = int(getattr(char, "birthday_day", 0) or 0)
        days = _days_until_birthday(m, d, current)
        if days is None:
            continue
        rows.append({
            "char": char,
            "month": m,
            "day": d,
            "date_label": f"{m}月{d}日",
            "days": days,
            "days_label": "今天生日!" if days == 0 else f"{days} 天后",
            "is_today": days == 0,
            "is_soon": days <= 14,
        })
    rows.sort(key=lambda r: (r["days"], r["month"], r["day"], r["char"].id))
    return {
        "today_label": f"{current.month} 月 {current.day} 日",
        "rows": rows,
        "next_birthday": rows[0] if rows else None,
    }


def build_schedule_context(region: str, dataset: Any, *, now: datetime | None = None) -> dict[str, Any]:
    tz = _tz(REGIONS[region].timezone)
    current = (now or datetime.now(tz)).astimezone(tz)

    def _status_item(item: Any, kind_label: str) -> dict[str, Any] | None:
        status = item.status_at(current) if hasattr(item, "status_at") else "ended"
        if status not in {"ongoing", "upcoming"}:
            return None
        days_label = item.days_label_at(current) if hasattr(item, "days_label_at") else ""
        return {
            "kind": kind_label,
            "status": status,
            "status_label": "进行中" if status == "ongoing" else "即将开始",
            "title": getattr(item, "name", "") or f"#{getattr(item, 'id', '')}",
            "id": getattr(item, "id", 0),
            "period": getattr(item, "period_label", "") or "",
            "days_label": days_label,
            "start_ts": item.start_dt.timestamp() if getattr(item, "start_dt", None) else 0.0,
        }

    events = [
        row
        for row in (_status_item(ev, "活动") for ev in getattr(dataset, "events", []) or [])
        if row is not None
    ]
    gachas = [
        row
        for row in (_status_item(g, "招募") for g in getattr(dataset, "gachas", []) or [])
        if row is not None
    ]
    events.sort(key=lambda r: (0 if r["status"] == "ongoing" else 1, r["start_ts"], r["id"]))
    gachas.sort(key=lambda r: (0 if r["status"] == "ongoing" else 1, r["start_ts"], r["id"]))

    bdays = [
        row for row in build_birthday_context(region, dataset, now=current)["rows"]
        if row["days"] <= 35
    ][:8]
    return {
        "now_label": current.strftime("%Y-%m-%d %H:%M"),
        "events": events[:10],
        "gachas": gachas[:12],
        "birthdays": bdays,
    }


# ---------------------------------------------------------------------------
# /乐队道具, /兑换所 (/查道具), /查称号
# ---------------------------------------------------------------------------
def build_band_items_context(
    manager: Any, region: str, script: str, dataset: Any, query: str
) -> dict[str, Any]:
    raw_items = manager.read_table(region, "MasterBandItem") if hasattr(manager, "read_table") else []
    raw_levels = manager.read_table(region, "MasterBandItemLevel") if hasattr(manager, "read_table") else []
    raw_effects = manager.read_table(region, "MasterBandItemSkillEffect") if hasattr(manager, "read_table") else []
    resolve_text, _ = _load_text_resolver(manager, region, script)
    bands = getattr(dataset, "bands", {}) or {}

    max_lv_by_item: dict[int, int] = {}
    for row in raw_levels or ():
        if isinstance(row, dict):
            bid = int(row.get("_bandItemId") or 0)
            lv = int(row.get("_level") or 0)
            if bid:
                max_lv_by_item[bid] = max(max_lv_by_item.get(bid, 0), lv)

    effects_by_item: dict[int, list[tuple[int, float]]] = {}
    for row in raw_effects or ():
        if isinstance(row, dict):
            bid = int(row.get("_bandItemId") or 0)
            lv = int(row.get("_level") or 0)
            val = float(row.get("_effectValue") or 0.0)
            if bid:
                effects_by_item.setdefault(bid, []).append((lv, val))
    for lst in effects_by_item.values():
        lst.sort(key=lambda pair: pair[0])

    needle = (query or "").strip().lower()
    items: list[dict[str, Any]] = []
    for row in sorted(raw_items or (), key=lambda r: (int(r.get("_bandId") or 0), int(r.get("_displayOrder") or 0), int(r.get("_id") or 0))):
        if not isinstance(row, dict):
            continue
        item_id = int(row.get("_id") or 0)
        if not item_id:
            continue
        band_id = int(row.get("_bandId") or 0)
        band = bands.get(band_id)
        band_name = band.name if band else f"乐队 #{band_id}"
        band_color = band.color if band else "#0072C2"
        name = resolve_text(row.get("_nameTextId"))
        desc = resolve_text(row.get("_descriptionTextId"), allow_fallback=False)
        if needle and needle not in f"{name} {desc} {band_name} {item_id}".lower():
            continue
        effs = effects_by_item.get(item_id, [])
        min_eff = effs[0][1] if effs else None
        max_eff = effs[-1][1] if effs else None
        eff_label = ""
        if min_eff is not None and max_eff is not None:
            fmt = lambda v: f"{v:g}%"
            eff_label = fmt(min_eff) if min_eff == max_eff else f"{fmt(min_eff)} → {fmt(max_eff)}"
        items.append({
            "id": item_id,
            "band_id": band_id,
            "band_name": band_name,
            "band_color": band_color,
            "name": name or f"道具 #{item_id}",
            "desc": re.sub(r"<[^>]+>", "", desc).replace("{0}", eff_label or "—"),
            "max_level": max_lv_by_item.get(item_id, len(effs) or 1),
            "effect_label": eff_label,
        })
    return {
        "query": query.strip(),
        "total": len(items),
        "items": items[:40],
        "overflow": max(0, len(items) - 40),
    }


def build_exchange_context(
    manager: Any, region: str, script: str, query: str
) -> dict[str, Any]:
    raw_exchanges = manager.read_table(region, "MasterExchange") if hasattr(manager, "read_table") else []
    raw_products = manager.read_table(region, "MasterExchangeProduct") if hasattr(manager, "read_table") else []
    raw_items = manager.read_table(region, "MasterItem") if hasattr(manager, "read_table") else []
    resolve_text, _ = _load_text_resolver(manager, region, script)

    item_names: dict[int, str] = {}
    item_rows: list[dict[str, Any]] = []
    for row in raw_items or ():
        if not isinstance(row, dict):
            continue
        iid = int(row.get("_id") or 0)
        if not iid:
            continue
        iname = resolve_text(row.get("_nameTextId"))
        idesc = resolve_text(row.get("_descriptionTextId"), allow_fallback=False)
        item_names[iid] = iname or f"道具 #{iid}"
        item_rows.append({"id": iid, "name": item_names[iid], "desc": idesc})

    products_by_ex: dict[int, list[dict[str, Any]]] = {}
    reset_labels = {1: "每日限", 2: "每周限", 3: "每月限"}
    for row in raw_products or ():
        if not isinstance(row, dict):
            continue
        ex_id = int(row.get("_exchangeId") or 0)
        if not ex_id:
            continue
        rid = int(row.get("_resourceId") or 0)
        rtype = int(row.get("_resourceType") or 0)
        rname = item_names.get(rid, f"物品 #{rid}") if rtype == 1 else f"资源#{rtype}:{rid}"
        count = int(row.get("_resourceCount") or 1)
        cost = int(row.get("_paymentResourceCount") or 0)
        limit = int(row.get("_limitCount") or 0)
        reset_t = int(row.get("_resetType") or 0)
        limit_text = (
            f"{reset_labels.get(reset_t, '限购')} {limit}" if limit > 0 else "不限"
        )
        products_by_ex.setdefault(ex_id, []).append({
            "id": int(row.get("_id") or 0),
            "name": f"{rname} ×{count}",
            "cost": cost,
            "limit_text": limit_text,
        })

    needle = (query or "").strip().lower()
    shops: list[dict[str, Any]] = []
    for row in sorted(raw_exchanges or (), key=lambda r: -int(r.get("_id") or 0)):
        if not isinstance(row, dict):
            continue
        ex_id = int(row.get("_id") or 0)
        if not ex_id:
            continue
        name = resolve_text(row.get("_nameTextId")) or f"兑换所 #{ex_id}"
        prods = products_by_ex.get(ex_id, [])
        if needle:
            shop_hit = needle in name.lower() or needle == str(ex_id)
            matched_prods = [p for p in prods if needle in p["name"].lower()]
            if not shop_hit and not matched_prods:
                continue
            show_prods = prods if shop_hit else matched_prods
        else:
            show_prods = prods
        pay_type = int(row.get("_paymentResourceType") or 0)
        pay_id = int(row.get("_paymentResourceId") or 0)
        currency = "卡池积分" if pay_type == 7 else item_names.get(pay_id, f"货币 #{pay_id}")
        shops.append({
            "id": ex_id,
            "name": name,
            "currency": currency,
            "period": f"{str(row.get('_startAt') or '')[:10]} ~ {str(row.get('_endAt') or '')[:10]}".strip(" ~"),
            "products": show_prods[:12],
            "total_products": len(show_prods),
        })

    matched_items = (
        [it for it in item_rows if needle in f"{it['id']} {it['name']} {it['desc']}".lower()][:12]
        if needle
        else item_rows[:12]
    )
    return {
        "query": query.strip(),
        "shops": shops[:8],
        "shop_total": len(shops),
        "items": matched_items,
    }


def build_degree_context(
    manager: Any, region: str, script: str, dataset: Any, query: str
) -> dict[str, Any]:
    raw_degrees = manager.read_table(region, "MasterDegree") if hasattr(manager, "read_table") else []
    resolve_text, _ = _load_text_resolver(manager, region, script)
    chars = getattr(dataset, "characters", {}) or {}
    needle = (query or "").strip().lower()
    degrees: list[dict[str, Any]] = []
    for row in sorted(raw_degrees or (), key=lambda r: (int(r.get("_orderNum") or 0), int(r.get("_id") or 0))):
        if not isinstance(row, dict):
            continue
        did = int(row.get("_id") or 0)
        if not did:
            continue
        name = resolve_text(row.get("_nameTextId"))
        desc = resolve_text(row.get("_descriptionTextId"), allow_fallback=False)
        cids = row.get("_characterIds") if isinstance(row.get("_characterIds"), list) else []
        cnames = [
            chars[int(cid)].short_name or chars[int(cid)].name
            for cid in cids
            if isinstance(cid, int) and int(cid) in chars
        ]
        hay = f"{did} {name} {desc} {' '.join(cnames)}".lower()
        if needle and needle not in hay:
            continue
        degrees.append({
            "id": did,
            "name": name or f"称号 #{did}",
            "desc": desc or "—",
            "characters": " / ".join(cnames),
            "degree_type": int(row.get("_degreeType") or 0),
        })
    return {
        "query": query.strip(),
        "total": len(degrees),
        "degrees": degrees[:36],
        "overflow": max(0, len(degrees) - 36),
    }


# ---------------------------------------------------------------------------
# Step 4: /查社团, /激奏配队, /歌曲奖励, /歌曲排行
# ---------------------------------------------------------------------------
_JOIN_RULE_LABELS = {0: "自由加入", 1: "需要审核", 2: "禁止加入"}
_PLAY_STYLE_LABELS = {0: "休闲", 1: "轻松", 2: "积极冲榜", 3: "交流向"}


def build_circle_context(
    region: str, payload: dict[str, Any], query: str, *, is_search: bool = False
) -> dict[str, Any]:
    tz = REGIONS[region].timezone
    if is_search:
        raw_list = payload.get("circles") or payload.get("items") or payload.get("results")
        if raw_list is None and isinstance(payload.get("circle"), list):
            raw_list = payload["circle"]
        rows: list[dict[str, Any]] = []
        for entry in raw_list if isinstance(raw_list, list) else []:
            if not isinstance(entry, dict):
                continue
            detail = entry.get("circle") if isinstance(entry.get("circle"), dict) else entry
            leader = entry.get("profile") if isinstance(entry.get("profile"), dict) else {}
            cid = str(detail.get("id") or "")
            if not cid:
                continue
            rows.append({
                "id": cid,
                "name": str(detail.get("name") or f"社团 #{cid}"),
                "member_count": int(detail.get("memberCount") or 0),
                "current_rank": int(detail.get("currentRank") or 0),
                "weekly_point": int(detail.get("weeklyTotalPoint") or 0),
                "total_point": int(detail.get("totalPoint") or 0),
                "join_rule": _JOIN_RULE_LABELS.get(int(detail.get("joinRule") or 0), "—"),
                "leader_name": str(leader.get("name") or ""),
            })
        return {
            "is_search": True,
            "query": query,
            "results": rows[:20],
            "total": len(rows),
        }

    circle_wrap = payload.get("circle") if isinstance(payload.get("circle"), dict) else payload
    detail = circle_wrap.get("detail") if isinstance(circle_wrap.get("detail"), dict) else circle_wrap
    ranking = circle_wrap.get("circleRanking")
    players_raw = circle_wrap.get("players") if isinstance(circle_wrap.get("players"), list) else []
    auth_labels = {1: "成员", 2: "副社长", 3: "社长"}
    members: list[dict[str, Any]] = []
    for p in players_raw:
        if not isinstance(p, dict):
            continue
        prof = p.get("profile") if isinstance(p.get("profile"), dict) else {}
        auth_code = int(p.get("auth") or 1)
        members.append({
            "name": str(prof.get("name") or p.get("playerId") or "玩家"),
            "role": auth_labels.get(auth_code, "成员"),
            "is_leader": auth_code >= 3,
            "weekly_point": int(p.get("weeklyTotalPoint") or 0),
            "point": int(p.get("point") or 0),
        })
    members.sort(key=lambda m: (-int(m["is_leader"]), -m["weekly_point"], -m["point"]))
    last_login_ms = detail.get("masterLastLoginAt")
    last_login_label = format_timestamp(int(last_login_ms), tz) if str(last_login_ms or "").lstrip("-").isdigit() else ""
    return {
        "is_search": False,
        "id": str(detail.get("id") or query),
        "name": str(detail.get("name") or f"社团 #{query}"),
        "description": str(detail.get("description") or ""),
        "ranking": ranking,
        "current_rank": int(detail.get("currentRank") or 0),
        "member_count": int(detail.get("memberCount") or len(members)),
        "weekly_point": int(detail.get("weeklyTotalPoint") or 0),
        "total_point": int(detail.get("totalPoint") or 0),
        "next_rank_point": int(detail.get("nextRankPoint") or 0),
        "join_rule": _JOIN_RULE_LABELS.get(int(detail.get("joinRule") or 0), "—"),
        "play_style": _PLAY_STYLE_LABELS.get(int(detail.get("playStyle") or 0), "—"),
        "last_login_label": last_login_label,
        "members": members[:30],
    }


def format_circle_text(view: dict[str, Any]) -> str:
    if view.get("is_search"):
        rows = view.get("results") or []
        if not rows:
            return f"没有找到包含「{view.get('query')}」的社团。"
        lines = [f"社团搜索 · {view.get('query')}（共 {view.get('total')} 个）"]
        for r in rows[:10]:
            leader = f" · 社长 {r['leader_name']}" if r.get("leader_name") else ""
            lines.append(f"#{r['id']} {r['name']} · {r['member_count']}人 · 周贡献 {r['weekly_point']:,}{leader}")
        return "\n".join(lines)
    lines = [
        f"社团 · {view['name']} (#{view['id']})",
        f"成员：{view['member_count']}人 · 社团排名：#{view['ranking'] or view['current_rank'] or '-'} · 招募：{view['join_rule']}",
        f"周贡献：{view['weekly_point']:,} · 总贡献：{view['total_point']:,}",
    ]
    if view.get("description"):
        lines.append(f"简介：{view['description']}")
    for m in (view.get("members") or [])[:10]:
        lines.append(f"· [{m['role']}] {m['name']}（周 {m['weekly_point']:,}）")
    return "\n".join(lines)


def build_arena_deck_trend_context(
    region: str,
    season_id: int,
    song: Any,
    dataset: Any,
    payload: dict[str, Any],
) -> dict[str, Any]:
    cards_by_id = {int(c.id): c for c in (getattr(dataset, "cards", []) or [])}
    supports_by_id = {int(s.id): s for s in (getattr(dataset, "supports", []) or [])}

    def map_entries(raw: Any, lookup: dict[int, Any], id_key: str, *, is_support: bool) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for idx, row in enumerate(raw if isinstance(raw, list) else [], start=1):
            if not isinstance(row, dict):
                continue
            try:
                cid = int(row.get(id_key) or 0)
            except (TypeError, ValueError):
                cid = 0
            if not cid:
                continue
            item = lookup.get(cid)
            out.append({
                "rank": idx,
                "id": cid,
                "display_id": getattr(item, "display_id", cid) if item else cid,
                "title": getattr(item, "title", "") or f"#{cid}",
                "sub": (
                    getattr(item, "name", "")
                    if is_support
                    else getattr(item, "character_name", "")
                ) or "",
                "card": item,
                "is_support": is_support,
            })
        return out[:15]

    leaders = map_entries(payload.get("leaders"), cards_by_id, "memberCardId", is_support=False)
    members = map_entries(payload.get("members"), cards_by_id, "memberCardId", is_support=False)
    supports = map_entries(payload.get("supports"), supports_by_id, "supportCardId", is_support=True)
    return {
        "region_label": REGIONS[region].label,
        "season_id": season_id,
        "song": song,
        "leaders": leaders,
        "members": members,
        "supports": supports,
    }


def format_arena_deck_trend_text(view: dict[str, Any]) -> str:
    song = view["song"]
    lines = [f"激奏配队趋势 · {view['region_label']} S{view['season_id']} · {song.title} (#{song.display_id})"]
    for label, key in (("热门队长", "leaders"), ("热门成员", "members"), ("热门支援卡", "supports")):
        rows = view.get(key) or []
        if rows:
            summary = " / ".join(f"{r['rank']}.{r['sub'] or ''}「{r['title']}」(#{r['display_id']})" for r in rows[:6])
            lines.append(f"{label}：{summary}")
    if len(lines) == 1:
        lines.append("该曲目在本赛季暂无配队趋势记录。")
    return "\n".join(lines)


def _extract_reward_amount(reward_text: str) -> tuple[int, int]:
    """Return ``(stars, other_items)`` parsed from localized reward text."""
    text = str(reward_text or "").strip()
    if not text:
        return 0, 0
    m = re.search(r"(?:星石|水晶|Star|Gem|스타|×|\*)\s*[×x*]?\s*(\d+)", text, re.IGNORECASE)
    if not m:
        m = re.search(r"(\d+)\s*(?:星石|水晶|Star)", text, re.IGNORECASE)
    if any(kw in text.lower() for kw in ("星石", "水晶", "star", "gem", "无偿", "免費")) and m:
        return int(m.group(1)), 0
    return 0, 1


def build_reward_mining_context(
    dataset: Any,
    summary: Any,
    *,
    diff_filter: str = "",
) -> dict[str, Any]:
    """Calculate remaining Clear/FC/AP/Combo/Score rewards per song from ``SaveSummary``."""
    songs = list(getattr(dataset, "songs", []) or [])
    progress = getattr(summary, "song_progress", {}) or {}
    high_scores = getattr(summary, "high_scores", {}) or {}

    total_charts = 0
    unclear_charts = 0
    unfc_charts = 0
    unap_charts = 0
    remaining_stars = 0
    remaining_combo_tiers = 0
    remaining_score_tiers = 0
    song_rows: list[dict[str, Any]] = []

    want_diff = diff_filter.strip().lower()
    for song in songs:
        song_stars = 0
        song_tiers = 0
        pending_labels: list[str] = []
        hi_score = int(high_scores.get(song.id) or 0)

        for sr in getattr(song, "score_ranks", ()) or ():
            req = int(getattr(sr, "required", 0) or 0)
            if req > 0 and hi_score < req:
                remaining_score_tiers += 1
                song_tiers += 1
                stars, _ = _extract_reward_amount(getattr(sr, "reward", ""))
                remaining_stars += stars
                song_stars += stars
                pending_labels.append(f"评级{sr.label}")

        for diff in getattr(song, "difficulties", ()) or ():
            if want_diff and diff.key != want_diff:
                continue
            total_charts += 1
            st = int(progress.get((song.id, diff.key), 0) or 0)
            if st < 1:
                unclear_charts += 1
            if st < 2:
                unfc_charts += 1
            if st < 3:
                unap_charts += 1
            tiers = (getattr(song, "combo_tiers_by_diff", {}) or {}).get(diff.key) or ()
            for t in tiers:
                # 25%/50%/75% cleared at status>=1; FC at status>=2.
                is_fc_tier = any(k in str(t.label).lower() for k in ("全连", "fc", "full", "100%"))
                achieved = st >= 2 if is_fc_tier else st >= 1
                if not achieved:
                    remaining_combo_tiers += 1
                    song_tiers += 1
                    stars, _ = _extract_reward_amount(getattr(t, "reward", ""))
                    remaining_stars += stars
                    song_stars += stars
                    pending_labels.append(f"{diff.label} {t.label}")

        if song_stars > 0 or song_tiers > 0:
            song_rows.append({
                "id": song.id,
                "display_id": song.display_id,
                "title": song.title,
                "band_name": song.band_name,
                "stars": song_stars,
                "tiers": song_tiers,
                "high_score": hi_score,
                "preview": " / ".join(pending_labels[:4]) + ("…" if len(pending_labels) > 4 else ""),
            })

    song_rows.sort(key=lambda r: (-r["stars"], -r["tiers"], r["id"]))
    return {
        "total_charts": total_charts,
        "unclear_charts": unclear_charts,
        "unfc_charts": unfc_charts,
        "unap_charts": unap_charts,
        "remaining_stars": remaining_stars,
        "remaining_combo_tiers": remaining_combo_tiers,
        "remaining_score_tiers": remaining_score_tiers,
        "songs": song_rows[:24],
        "songs_total": len(song_rows),
        "diff_filter": want_diff.upper() if want_diff else "全难度",
    }


def build_song_efficiency_context(
    region: str,
    dataset: Any,
    ranked_rows: list[dict[str, Any]],
    *,
    mode: str = "free",
    sort_by: str = "efficiency",
    filter_label: str = "",
) -> dict[str, Any]:
    songs_by_id = {int(s.id): s for s in (getattr(dataset, "songs", []) or [])}
    enriched: list[dict[str, Any]] = []
    for idx, row in enumerate(ranked_rows, start=1):
        song = songs_by_id.get(row["music_id"])
        enriched.append({
            **row,
            "rank": idx,
            "display_id": song.display_id if song else (row["music_id"] - 100000 if row["music_id"] >= 100000 else row["music_id"]),
            "jacket": getattr(song, "jacket_url", "") if song else "",
            "jacket_fallback": getattr(song, "jacket_fallback", "") if song else "",
            "band_name": getattr(song, "band_name", "") if song else "",
            "skill_pct": round(row["skill_weight"] * 100.0, 1),
        })
    mode_labels = {"free": "自由 Live", "battle": "激奏 Live"}
    sort_labels = {"efficiency": "单位时间效率", "score": "单局期望得分", "pt": "活动 PT", "short": "最短时长"}
    return {
        "region_label": REGIONS[region].label,
        "mode": mode,
        "mode_label": mode_labels.get(mode, mode),
        "sort_by": sort_by,
        "sort_label": sort_labels.get(sort_by, sort_by),
        "filter_label": filter_label or "全部难度",
        "rows": enriched,
    }
