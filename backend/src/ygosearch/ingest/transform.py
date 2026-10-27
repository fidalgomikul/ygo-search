"""Turn one raw YGOPRODeck card object into typed rows for our tables.

The API omits empty fields entirely (a Link monster has no "def" or "level"),
so every field is read defensively.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

# Bump whenever transform() output changes: it is part of the content hash, so the next
# `ygo load` rewrites every card instead of skipping them as unchanged.
TRANSFORM_VERSION = 2

# Fields that change daily without the card itself changing; excluded from the hash.
_VOLATILE_MISC = {"views", "viewsweek", "upvotes", "downvotes"}

_PEND_HEADER = re.compile(r"\[\s*Pendulum Effect\s*\]", re.I)
_MONSTER_HEADER = re.compile(r"\[\s*(Monster Effect|Flavor Text)\s*\]", re.I)
_DIVIDER = re.compile(r"\n-{5,}\n")

BAN_REGIONS = {"ban_tcg": "tcg", "ban_ocg": "ocg", "ban_goat": "goat"}


@dataclass
class CardRows:
    card: dict[str, Any]
    link_markers: list[str] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)
    banlist: list[tuple[str, str]] = field(default_factory=list)  # (region, status)
    sets: list[tuple[str, str, str]] = field(default_factory=list)  # (code, name, rarity)
    images: list[dict[str, Any]] = field(default_factory=list)


def content_hash(raw: dict[str, Any]) -> str:
    """Hash of the card minus prices and popularity counters, plus the transform version."""
    c = copy.deepcopy(raw)
    c.pop("card_prices", None)
    for s in c.get("card_sets") or []:
        s.pop("set_price", None)
    for m in c.get("misc_info") or []:
        for k in _VOLATILE_MISC:
            m.pop(k, None)
    blob = f"v{TRANSFORM_VERSION}:" + json.dumps(
        c, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def split_pendulum(raw: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return (monster_text, pendulum_text) for Pendulum monsters, else (None, None)."""
    if "pendulum" not in (raw.get("frameType") or ""):
        return None, None
    if raw.get("pend_desc") is not None or raw.get("monster_desc") is not None:
        return _clean(raw.get("monster_desc")), _clean(raw.get("pend_desc"))
    desc = raw.get("desc") or ""
    pend_m, mon_m = _PEND_HEADER.search(desc), _MONSTER_HEADER.search(desc)
    if not pend_m or not mon_m:
        return _clean(desc), None
    if pend_m.start() < mon_m.start():
        pend_part, mon_part = desc[pend_m.end() : mon_m.start()], desc[mon_m.end() :]
    else:
        mon_part, pend_part = desc[mon_m.end() : pend_m.start()], desc[pend_m.end() :]
    return _clean(_DIVIDER.sub("\n", mon_part)), _clean(_DIVIDER.sub("\n", pend_part))


def transform(raw: dict[str, Any]) -> CardRows:
    misc = (raw.get("misc_info") or [{}])[0]
    monster_text, pendulum_text = split_pendulum(raw)
    card = {
        "id": int(raw["id"]),
        "name": raw["name"],
        "type": raw.get("type") or "",
        "human_type": _text(raw.get("humanReadableCardType")),
        "frame_type": raw.get("frameType") or "",
        # Unfinished entries come through as race "" and typeline [""]; store NULL instead.
        "typeline": [t for t in raw.get("typeline") or [] if t] or None,
        "description": raw.get("desc") or "",
        "monster_text": monster_text,
        "pendulum_text": pendulum_text,
        "race": _text(raw.get("race")),
        "attribute": _text(raw.get("attribute")),
        "atk": _int(raw.get("atk")),
        "def": _int(raw.get("def")),
        "level": _int(raw.get("level")),
        "scale": _int(raw.get("scale")),
        "linkval": _int(raw.get("linkval")),
        "archetype": _text(raw.get("archetype")),
        "konami_id": _int(misc.get("konami_id")),
        "beta_name": _text(misc.get("beta_name")),
        "treated_as": _text(misc.get("treated_as")),
        "tcg_date": _date(misc.get("tcg_date")),
        "ocg_date": _date(misc.get("ocg_date")),
        "has_effect": _bool(misc.get("has_effect")),
        "ygoprodeck_url": raw.get("ygoprodeck_url"),
        "raw": raw,
        "content_hash": content_hash(raw),
    }

    banlist = [
        (region, str(raw["banlist_info"][key]))
        for key, region in BAN_REGIONS.items()
        if (raw.get("banlist_info") or {}).get(key)
    ]
    sets = {
        (s["set_code"], s.get("set_name") or "", s.get("set_rarity") or "")
        for s in raw.get("card_sets") or []
        if s.get("set_code")
    }
    raw_images = raw.get("card_images") or []
    image_ids = [int(img["id"]) for img in raw_images]
    default_id = card["id"] if card["id"] in image_ids else (image_ids[0] if image_ids else None)
    images = []
    for img in raw_images:
        images.append(
            {
                "image_id": int(img["id"]),
                "card_id": card["id"],
                "is_default": int(img["id"]) == default_id,
                "url_full": img.get("image_url"),
                "url_small": img.get("image_url_small"),
                "url_cropped": img.get("image_url_cropped"),
            }
        )

    return CardRows(
        card=card,
        link_markers=sorted(set(raw.get("linkmarkers") or [])),
        formats=sorted(set(misc.get("formats") or [])),
        banlist=banlist,
        sets=sorted(sets),
        images=images,
    )


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    text = text.strip()
    return text or None


def _text(v: Any) -> str | None:
    return _clean(str(v)) if v is not None else None


def _int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _bool(v: Any) -> bool | None:
    if v is None or v == "":
        return None
    return bool(int(v)) if str(v).isdigit() else str(v).lower() == "true"


def _date(v: Any) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None
