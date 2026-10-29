"""HTTP API: health, single cards, and structured search (Phase 2). Semantic search: Phase 4-5."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Request
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from ygosearch import __version__
from ygosearch.config import get_settings
from ygosearch.search.filters import CardFilters, card_summaries, filter_cards


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    pool = ConnectionPool(
        get_settings().database_url,
        min_size=1,
        max_size=10,
        kwargs={"row_factory": dict_row},
        open=False,
    )
    pool.open(wait=False)
    app.state.pool = pool
    yield
    pool.close()


app = FastAPI(title="YGO Contextual Card Search", version=__version__, lifespan=lifespan)


@app.get("/health")
def health(request: Request) -> dict:
    """Liveness plus a quick look at the data: 503 if the DB is unreachable."""
    try:
        with request.app.state.pool.connection(timeout=3) as conn:
            conn.execute("SELECT 1")
            has_schema = conn.execute(
                "SELECT to_regclass('public.cards') IS NOT NULL AS ok"
            ).fetchone()["ok"]
            data = {"cards": 0, "db_version": None, "synced_at": None}
            if has_schema:
                row = conn.execute(
                    """SELECT (SELECT count(*) FROM cards) AS cards, s.db_version, s.synced_at
                       FROM (SELECT 1) one LEFT JOIN sync_state s ON s.id = 1"""
                ).fetchone()
                data = dict(row)
    except Exception as exc:  # noqa: BLE001 - any DB failure means unhealthy
        raise HTTPException(status_code=503, detail=f"database unavailable: {exc}") from exc
    return {"status": "ok", "version": __version__, "schema": bool(has_schema), **data}


@app.get("/cards/{card_id}")
def get_card(card_id: int, request: Request) -> dict:
    """One card with its formats and ban status — enough to eyeball the ingest."""
    with request.app.state.pool.connection() as conn:
        card = conn.execute(
            """SELECT id, name, type, frame_type, typeline, description, monster_text,
                      pendulum_text, race, attribute, atk, def, level, scale, linkval, archetype,
                      tcg_date, ocg_date
               FROM cards WHERE id = %s""",
            (card_id,),
        ).fetchone()
        if not card:
            raise HTTPException(status_code=404, detail="card not found")
        card["link_markers"] = [
            r["marker"]
            for r in conn.execute(
                "SELECT marker FROM card_link_markers WHERE card_id = %s ORDER BY marker",
                (card_id,),
            )
        ]
        card["formats"] = [
            r["format"]
            for r in conn.execute(
                "SELECT format FROM card_formats WHERE card_id = %s ORDER BY format", (card_id,)
            )
        ]
        card["banlist"] = {
            r["region"]: r["status"]
            for r in conn.execute(
                "SELECT region, status FROM card_banlist WHERE card_id = %s", (card_id,)
            )
        }
        card["images"] = conn.execute(
            """SELECT image_id, is_default, local_small, local_full FROM card_images
               WHERE card_id = %s ORDER BY is_default DESC, image_id""",
            (card_id,),
        ).fetchall()
    return card


@app.post("/search")
def search(
    filters: CardFilters,
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """Structured search: exact filters plus full-text on name and text (the Phase 2 baseline)."""
    with request.app.state.pool.connection() as conn:
        ids = filter_cards(conn, filters)
        cards = card_summaries(conn, ids[offset : offset + limit])
    return {"total": len(ids), "cards": cards}
