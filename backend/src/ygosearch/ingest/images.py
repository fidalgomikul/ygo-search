"""Download card images once and record where they are stored.

Re-runnable: only images without a local copy are fetched, and progress is
committed in batches, so an interrupted run resumes where it stopped.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import psycopg

from ygosearch.ingest.client import ImageDownloader, YgoApiError

log = logging.getLogger(__name__)

SIZES = ("small", "full", "cropped")
BATCH = 100


@dataclass
class ImageStats:
    downloaded: int = 0
    already_on_disk: int = 0
    failed: int = 0

    def __str__(self) -> str:
        return (
            f"{self.downloaded} downloaded, {self.already_on_disk} already on disk, "
            f"{self.failed} failed"
        )


def download_images(
    conn: psycopg.Connection,
    downloader: ImageDownloader,
    images_dir: Path,
    data_dir: Path,
    size: str = "small",
    limit: int | None = None,
) -> ImageStats:
    if size not in SIZES:
        raise ValueError(f"size must be one of {SIZES}")
    url_col, local_col = f"url_{size}", f"local_{size}"
    target_dir = images_dir / size
    target_dir.mkdir(parents=True, exist_ok=True)

    todo = conn.execute(
        f"SELECT image_id, {url_col} AS url FROM card_images "
        f"WHERE {local_col} IS NULL AND {url_col} IS NOT NULL ORDER BY image_id"
        + (" LIMIT %s" if limit else ""),
        (limit,) if limit else None,
    ).fetchall()
    conn.commit()

    stats = ImageStats()
    pending: list[tuple[str, int]] = []
    for i, row in enumerate(todo, 1):
        path = target_dir / f"{row['image_id']}.jpg"
        if path.exists() and path.stat().st_size > 0:
            stats.already_on_disk += 1
        else:
            try:
                content = downloader.fetch(row["url"])
            except YgoApiError as exc:
                stats.failed += 1
                log.warning("image %s failed: %s", row["image_id"], exc)
                continue
            tmp = path.with_suffix(".part")
            tmp.write_bytes(content)
            tmp.replace(path)
            stats.downloaded += 1
        pending.append((path.resolve().relative_to(data_dir.resolve()).as_posix(), row["image_id"]))
        if len(pending) >= BATCH or i == len(todo):
            _record(conn, local_col, pending)
            pending.clear()
            log.info("images: %d/%d", i, len(todo))
    if pending:
        _record(conn, local_col, pending)
    return stats


def _record(conn: psycopg.Connection, local_col: str, pending: list[tuple[str, int]]) -> None:
    with conn.cursor() as cur:
        cur.executemany(f"UPDATE card_images SET {local_col} = %s WHERE image_id = %s", pending)
    conn.commit()
