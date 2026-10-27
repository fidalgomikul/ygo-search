"""Raw API dumps on disk, gzip-compressed and named by database version.

Every later step (load, tagging, embeddings) can be re-run from a snapshot
without calling the API again.
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def save_snapshot(raw_dir: Path, db_version: str, content: bytes, keep: int = 5) -> Path:
    raw_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = raw_dir / f"cardinfo_v{_SAFE.sub('_', db_version)}_{stamp}.json.gz"
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wb") as fh:
        fh.write(content)
    tmp.replace(path)  # atomic: never leave a half-written snapshot behind
    prune_snapshots(raw_dir, keep)
    return path


def list_snapshots(raw_dir: Path) -> list[Path]:
    return sorted(raw_dir.glob("cardinfo_*.json.gz"), key=lambda p: p.stat().st_mtime)


def latest_snapshot(raw_dir: Path) -> Path | None:
    snaps = list_snapshots(raw_dir)
    return snaps[-1] if snaps else None


def prune_snapshots(raw_dir: Path, keep: int) -> None:
    snaps = list_snapshots(raw_dir)
    for old in snaps[: max(0, len(snaps) - keep)]:
        old.unlink(missing_ok=True)


def read_snapshot(path: Path) -> list[dict[str, Any]]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as fh:
        payload = json.load(fh)
    return payload["data"] if isinstance(payload, dict) else payload
