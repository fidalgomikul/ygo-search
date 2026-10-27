"""The sync job: check the DB version, and only on a change fetch, snapshot and load.

version unchanged  -> 1 API call, nothing else
version changed    -> 2 API calls (version + full dump), snapshot, upsert
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import psycopg

from ygosearch.config import Settings
from ygosearch.ingest.client import YgoProDeckClient
from ygosearch.ingest.load import LoadStats, load_cards
from ygosearch.ingest.snapshots import read_snapshot, save_snapshot

log = logging.getLogger(__name__)


@dataclass
class SyncResult:
    db_version: str
    previous_version: str | None
    changed: bool
    snapshot: Path | None = None
    stats: LoadStats | None = None


def current_state(conn: psycopg.Connection) -> dict | None:
    return conn.execute("SELECT * FROM sync_state WHERE id = 1").fetchone()


def sync(
    conn: psycopg.Connection,
    client: YgoProDeckClient,
    settings: Settings,
    force: bool = False,
) -> SyncResult:
    state = current_state(conn)
    previous = state["db_version"] if state else None
    version = client.db_version()
    log.info("remote database version %s (local: %s)", version.database_version, previous)

    if not force and previous == version.database_version:
        return SyncResult(version.database_version, previous, changed=False)

    content = client.all_cards_raw()
    snapshot = save_snapshot(
        settings.raw_dir, version.database_version, content, keep=settings.keep_snapshots
    )
    log.info("saved snapshot %s (%.1f MB)", snapshot, len(content) / 1e6)

    stats = load_snapshot(conn, snapshot, settings)
    _save_state(conn, version.database_version, version.last_update, snapshot)
    return SyncResult(version.database_version, previous, True, snapshot, stats)


def load_snapshot(conn: psycopg.Connection, snapshot: Path, settings: Settings) -> LoadStats:
    cards = read_snapshot(snapshot)
    stats = load_cards(conn, cards, min_dump_ratio=settings.min_dump_ratio)
    log.info("load: %s", stats)
    return stats


def _save_state(conn: psycopg.Connection, version: str, last_update: str, snapshot: Path) -> None:
    conn.execute(
        """INSERT INTO sync_state (id, db_version, last_update, snapshot_path, synced_at)
           VALUES (1, %s, %s, %s, now())
           ON CONFLICT (id) DO UPDATE SET db_version = EXCLUDED.db_version,
             last_update = EXCLUDED.last_update, snapshot_path = EXCLUDED.snapshot_path,
             synced_at = now()""",
        (version, last_update, str(snapshot)),
    )
    conn.commit()
