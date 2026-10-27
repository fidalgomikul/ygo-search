"""Command line: `ygo migrate`, `ygo sync`, `ygo images`, `ygo load`, `ygo status`."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Annotated

import typer

from ygosearch.config import get_settings
from ygosearch.db import connect
from ygosearch.ingest.client import ImageDownloader, YgoApiError, YgoProDeckClient
from ygosearch.ingest.images import SIZES, download_images
from ygosearch.ingest.load import TruncatedDumpError
from ygosearch.ingest.snapshots import latest_snapshot
from ygosearch.ingest.sync import current_state, load_snapshot, sync
from ygosearch.migrate import migrate as run_migrations

app = typer.Typer(no_args_is_help=True, add_completion=False, help="YGO card search tools")


@app.callback()
def _main(verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


@app.command()
def migrate() -> None:
    """Apply pending database migrations."""
    with connect() as conn:
        applied = run_migrations(conn)
    typer.echo(f"applied: {', '.join(applied)}" if applied else "schema is up to date")


@app.command(name="sync")
def sync_cmd(
    force: Annotated[bool, typer.Option(help="Fetch even if the version is unchanged")] = False,
    images: Annotated[bool, typer.Option(help="Also download missing small images")] = False,
) -> None:
    """Check the YGOPRODeck DB version; on a change, fetch, snapshot and load all cards."""
    s = get_settings()
    with connect() as conn:
        run_migrations(conn)
        try:
            with YgoProDeckClient(
                s.ygoprodeck_api_url, s.api_requests_per_second, s.user_agent
            ) as c:
                result = sync(conn, c, s, force=force)
        except (YgoApiError, TruncatedDumpError) as exc:
            typer.secho(f"sync failed: {exc}", fg="red", err=True)
            raise typer.Exit(1) from exc
        if result.changed:
            typer.echo(
                f"synced to v{result.db_version} (was {result.previous_version}): {result.stats}"
            )
        else:
            typer.echo(f"already at v{result.db_version}; nothing to do")
        if images:
            _images(conn, "small", None)


@app.command()
def load(
    snapshot: Annotated[Path | None, typer.Argument(help="Snapshot file; default: latest")] = None,
) -> None:
    """Re-load a saved snapshot into the DB without calling the API."""
    s = get_settings()
    path = snapshot or latest_snapshot(s.raw_dir)
    if path is None:
        raise typer.BadParameter(f"no snapshots in {s.raw_dir}; run `ygo sync` first")
    with connect() as conn:
        run_migrations(conn)
        stats = load_snapshot(conn, path, s)
    typer.echo(f"loaded {path.name}: {stats}")


@app.command()
def images(
    size: Annotated[str, typer.Option(help=f"One of {', '.join(SIZES)}")] = "small",
    limit: Annotated[int | None, typer.Option(help="Download at most N images")] = None,
) -> None:
    """Download card images that aren't stored locally yet (resumable)."""
    with connect() as conn:
        _images(conn, size, limit)


@app.command()
def status() -> None:
    """Show what's in the local database."""
    with connect() as conn:
        state = current_state(conn)
        counts = conn.execute(
            """SELECT (SELECT count(*) FROM cards) AS cards,
                      (SELECT count(*) FROM card_images) AS images,
                      (SELECT count(local_small) FROM card_images) AS small_local
            """
        ).fetchone()
    if state:
        typer.echo(f"DB version {state['db_version']}, synced {state['synced_at']:%Y-%m-%d %H:%M}")
    else:
        typer.echo("never synced")
    typer.echo(
        f"{counts['cards']} cards, {counts['images']} artworks, "
        f"{counts['small_local']} small images on disk"
    )


def _images(conn, size: str, limit: int | None) -> None:
    s = get_settings()
    with ImageDownloader(s.image_requests_per_second, s.user_agent) as dl:
        stats = download_images(conn, dl, s.images_dir, s.data_dir, size=size, limit=limit)
    typer.echo(f"images ({size}): {stats}")


if __name__ == "__main__":
    app()
