"""Structured card search: a typed filter object turned into one SQL query on `search_cards`.

`CardFilters` is the shared vocabulary for every way of searching: the /search endpoint now,
the LLM query parser in Phase 5 (it must output this object) and the UI's filter chips later.

Matching rules: different fields must all hold (AND). Inside one list, values are alternatives
(OR): a card has one attribute, so ["LIGHT", "DARK"] means either. `card_types` is the
exception: a card is several types at once ("Synchro" and "Tuner"), so all must be present.
"""

from __future__ import annotations

from typing import Any, Literal

import psycopg
from pydantic import BaseModel, ConfigDict, Field, model_validator

Kind = Literal["monster", "spell", "trap"]
Attribute = Literal["DARK", "DIVINE", "EARTH", "FIRE", "LIGHT", "WATER", "WIND"]
SpellTrapType = Literal["Normal", "Quick-Play", "Continuous", "Field", "Equip", "Ritual", "Counter"]
BanList = Literal["tcg", "ocg", "goat"]
BanStatus = Literal["forbidden", "limited", "semi_limited", "unlimited"]

# Filter name -> search_cards column, for the *_min / *_max pairs.
RANGES = {
    "level": "level",
    "rank": "rank",
    "link": "link_rating",
    "scale": "scale",
    "atk": "atk",
    "def": "def",
}
_BAN_STATUS_DB = {"forbidden": "Forbidden", "limited": "Limited", "semi_limited": "Semi-Limited"}


class CardFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str | None = Field(
        None, description='Full-text search on name and card text: words, "exact phrase", -not'
    )
    kinds: list[Kind] = []
    extra_deck: bool | None = None
    card_types: list[str] = Field(
        [], description='Typeline entries that must all be present, e.g. ["Synchro", "Tuner"]'
    )
    attributes: list[Attribute] = []
    monster_types: list[str] = Field([], description='e.g. "Dragon", "Winged Beast"')
    spell_trap_types: list[SpellTrapType] = []
    archetypes: list[str] = []

    level_min: int | None = Field(None, ge=0)
    level_max: int | None = Field(None, ge=0)
    rank_min: int | None = Field(None, ge=0)
    rank_max: int | None = Field(None, ge=0)
    link_min: int | None = Field(None, ge=1)
    link_max: int | None = Field(None, ge=1)
    scale_min: int | None = Field(None, ge=0)
    scale_max: int | None = Field(None, ge=0)
    atk_min: int | None = Field(None, ge=0)
    atk_max: int | None = Field(None, ge=0)
    def_min: int | None = Field(None, ge=0)
    def_max: int | None = Field(None, ge=0)
    atk_question: bool | None = Field(None, description='Printed ATK is "?"')
    def_question: bool | None = Field(None, description='Printed DEF is "?"')

    ban_list: BanList = "tcg"
    ban_statuses: list[BanStatus] = Field([], description="Status on `ban_list`")
    formats: list[str] = Field([], description='e.g. "Master Duel", "GOAT"')
    released_only: bool = False
    include_out_of_pool: bool = Field(
        False, description="Also return tokens, skills and cards outside TCG/OCG"
    )

    @model_validator(mode="after")
    def _ranges_in_order(self) -> CardFilters:
        for name in RANGES:
            lo, hi = getattr(self, f"{name}_min"), getattr(self, f"{name}_max")
            if lo is not None and hi is not None and lo > hi:
                raise ValueError(f"{name}_min ({lo}) is greater than {name}_max ({hi})")
        return self


def build_where(f: CardFilters) -> tuple[list[str], list[Any]]:
    """SQL conditions on `search_cards s`, with their parameters in order."""
    where: list[str] = []
    params: list[Any] = []

    def add(clause: str, *values: Any) -> None:
        where.append(clause)
        params.extend(values)

    if not f.include_out_of_pool:
        add("s.in_pool")
    if f.released_only:
        add("s.release_status = 'released'")
    if f.text:
        add("s.search_tsv @@ websearch_to_tsquery('english', %s)", f.text)
    if f.kinds:
        add("s.kind = ANY(%s)", list(f.kinds))
    if f.extra_deck is not None:
        add("s.extra_deck = %s", f.extra_deck)
    if f.card_types:
        add(
            "ARRAY(SELECT lower(t) FROM unnest(s.typeline) t) @> %s",
            [t.lower() for t in f.card_types],
        )
    if f.attributes:
        add("s.attribute = ANY(%s)", list(f.attributes))
    if f.monster_types:
        add("lower(s.monster_type) = ANY(%s)", [t.lower() for t in f.monster_types])
    if f.spell_trap_types:
        add("s.spell_trap_type = ANY(%s)", list(f.spell_trap_types))
    if f.archetypes:
        add("lower(s.archetype) = ANY(%s)", [a.lower() for a in f.archetypes])

    for name, column in RANGES.items():
        lo, hi = getattr(f, f"{name}_min"), getattr(f, f"{name}_max")
        if lo is not None:
            add(f"s.{column} >= %s", lo)
        if hi is not None:
            add(f"s.{column} <= %s", hi)
    if f.atk_question is not None:
        add("s.atk_question = %s", f.atk_question)
    if f.def_question is not None:
        add("s.def_question = %s", f.def_question)

    if f.ban_statuses:
        # card_banlist only has restricted cards: "unlimited" means no row for that list.
        parts, values = [], []
        restricted = [_BAN_STATUS_DB[s] for s in f.ban_statuses if s != "unlimited"]
        if restricted:
            parts.append(
                "EXISTS (SELECT 1 FROM card_banlist b"
                " WHERE b.card_id = s.id AND b.region = %s AND b.status = ANY(%s))"
            )
            values += [f.ban_list, restricted]
        if "unlimited" in f.ban_statuses:
            parts.append(
                "NOT EXISTS (SELECT 1 FROM card_banlist b WHERE b.card_id = s.id AND b.region = %s)"
            )
            values.append(f.ban_list)
        add("(" + " OR ".join(parts) + ")", *values)

    if f.formats:
        add(
            "EXISTS (SELECT 1 FROM card_formats cf"
            " WHERE cf.card_id = s.id AND lower(cf.format) = ANY(%s))",
            [fmt.lower() for fmt in f.formats],
        )
    return where, params


def filter_cards(conn: psycopg.Connection, f: CardFilters) -> list[int]:
    """Ids of all matching cards: best text match first when `text` is set, else by name."""
    where, params = build_where(f)
    order = "s.name, s.id"
    if f.text:
        order = "ts_rank(s.search_tsv, websearch_to_tsquery('english', %s)) DESC, " + order
        params.append(f.text)
    query = (
        f"SELECT s.id FROM search_cards s WHERE {' AND '.join(where) or 'true'} ORDER BY {order}"
    )
    return [row["id"] for row in conn.execute(query, params)]


SUMMARY_COLUMNS = (
    "id, name, kind, frame_type, typeline, attribute, monster_type, spell_trap_type, level, rank, "
    "link_rating, scale, atk, def, atk_question, def_question, archetype, release_status, "
    "release_date"
)


def card_summaries(conn: psycopg.Connection, ids: list[int]) -> list[dict]:
    """Display rows for `ids`, in the same order."""
    rows = conn.execute(
        f"SELECT {SUMMARY_COLUMNS} FROM search_cards WHERE id = ANY(%s)", (ids,)
    ).fetchall()
    by_id = {row["id"]: row for row in rows}
    return [by_id[i] for i in ids if i in by_id]
