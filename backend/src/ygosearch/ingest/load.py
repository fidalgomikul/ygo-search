"""Idempotent loader: upsert a full card dump into Postgres.

- Only cards whose content hash changed are written (prices and view counts are ignored).
- Cards missing from the dump are deleted, unless the dump looks truncated.
- Runs in one transaction: a failed load leaves the previous data untouched.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from ygosearch.ingest.transform import CardRows, transform

log = logging.getLogger(__name__)

CARD_COLUMNS = [
    "id", "name", "type", "human_type", "frame_type", "typeline", "description",
    "monster_text", "pendulum_text", "race", "attribute", "atk", "def", "level", "scale",
    "linkval", "archetype", "konami_id", "beta_name", "treated_as", "tcg_date", "ocg_date",
    "has_effect", "ygoprodeck_url", "raw", "content_hash",
]  # fmt: skip

_UPSERT_CARD = f"""
INSERT INTO cards ({", ".join(CARD_COLUMNS)})
VALUES ({", ".join(["%s"] * len(CARD_COLUMNS))})
ON CONFLICT (id) DO UPDATE SET
  {", ".join(f"{c} = EXCLUDED.{c}" for c in CARD_COLUMNS if c != "id")},
  updated_at = now()
"""

_UPSERT_IMAGE = """
INSERT INTO card_images (image_id, card_id, is_default, url_full, url_small, url_cropped)
VALUES (%(image_id)s, %(card_id)s, %(is_default)s, %(url_full)s, %(url_small)s, %(url_cropped)s)
ON CONFLICT (image_id) DO UPDATE SET
  card_id = EXCLUDED.card_id, is_default = EXCLUDED.is_default,
  url_full = EXCLUDED.url_full, url_small = EXCLUDED.url_small,
  url_cropped = EXCLUDED.url_cropped
"""


class TruncatedDumpError(RuntimeError):
    pass


@dataclass
class LoadStats:
    total: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    deleted: int = 0
    skipped: int = 0

    def __str__(self) -> str:
        return (
            f"{self.total} cards: {self.inserted} new, {self.updated} updated, "
            f"{self.unchanged} unchanged, {self.deleted} deleted, {self.skipped} skipped"
        )


def load_cards(
    conn: psycopg.Connection,
    raw_cards: list[dict[str, Any]],
    min_dump_ratio: float = 0.9,
    allow_delete: bool = True,
) -> LoadStats:
    stats = LoadStats()
    rows: dict[int, CardRows] = {}
    for raw in raw_cards:
        try:
            r = transform(raw)
        except (KeyError, TypeError, ValueError) as exc:
            stats.skipped += 1
            log.warning("skipping malformed card %r: %s", raw.get("id"), exc)
            continue
        rows[r.card["id"]] = r  # duplicate ids: last one wins
    stats.total = len(rows)

    with conn.transaction():
        existing = {
            r["id"]: r["content_hash"] for r in conn.execute("SELECT id, content_hash FROM cards")
        }
        if existing and stats.total < min_dump_ratio * len(existing):
            raise TruncatedDumpError(
                f"dump has {stats.total} cards but the DB has {len(existing)}; refusing to load. "
                "Re-fetch, or lower MIN_DUMP_RATIO if this is intended."
            )

        changed = []
        for cid, r in rows.items():
            old = existing.get(cid)
            if old is None:
                stats.inserted += 1
                changed.append(r)
            elif old != r.card["content_hash"]:
                stats.updated += 1
                changed.append(r)
            else:
                stats.unchanged += 1

        if changed:
            _write(conn, changed)

        removed = set(existing) - set(rows)
        if removed and allow_delete:
            conn.execute("DELETE FROM cards WHERE id = ANY(%s)", (list(removed),))
            stats.deleted = len(removed)

    return stats


def _write(conn: psycopg.Connection, changed: list[CardRows]) -> None:
    ids = [r.card["id"] for r in changed]
    with conn.cursor() as cur:
        cur.executemany(
            _UPSERT_CARD,
            [
                [Jsonb(r.card[c]) if c == "raw" else r.card[c] for c in CARD_COLUMNS]
                for r in changed
            ],
        )
        # Child tables are small per card: replace them wholesale.
        for table in ("card_link_markers", "card_formats", "card_banlist", "card_sets"):
            cur.execute(f"DELETE FROM {table} WHERE card_id = ANY(%s)", (ids,))
        cur.executemany(
            "INSERT INTO card_link_markers (card_id, marker) VALUES (%s, %s)",
            [(r.card["id"], m) for r in changed for m in r.link_markers],
        )
        cur.executemany(
            "INSERT INTO card_formats (card_id, format) VALUES (%s, %s)",
            [(r.card["id"], f) for r in changed for f in r.formats],
        )
        cur.executemany(
            "INSERT INTO card_banlist (card_id, region, status) VALUES (%s, %s, %s)",
            [(r.card["id"], reg, st) for r in changed for reg, st in r.banlist],
        )
        cur.executemany(
            "INSERT INTO card_sets (card_id, set_code, set_name, set_rarity) "
            "VALUES (%s, %s, %s, %s)",
            [(r.card["id"], *s) for r in changed for s in r.sets],
        )
        # Images: upsert so local download paths survive card updates.
        images = [img for r in changed for img in r.images]
        cur.executemany(_UPSERT_IMAGE, images)
        keep = [img["image_id"] for img in images]
        cur.execute(
            "DELETE FROM card_images WHERE card_id = ANY(%s) AND NOT (image_id = ANY(%s))",
            (ids, keep),
        )
