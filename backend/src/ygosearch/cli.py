"""Command line: `ygo migrate`, `ygo sync`, `ygo images`, `ygo load`, `ygo status`, `ygo eval`."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from ygosearch.config import get_settings
from ygosearch.db import connect
from ygosearch.evaluation import (
    SEARCHERS,
    as_dict,
    check,
    evaluate,
    find_queries_file,
    load_raw,
    resolve,
    summarize,
)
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


@app.command(name="eval")
def eval_cmd(
    file: Annotated[Path | None, typer.Option(help="Default: eval/queries.yaml")] = None,
    searcher: Annotated[
        list[str] | None,
        typer.Option("--searcher", "-s", help=f"One of {', '.join(SEARCHERS)}; default: all"),
    ] = None,
    k: Annotated[int, typer.Option(help="Score the top k results")] = 10,
    save: Annotated[Path | None, typer.Option(help="Write <searcher>.json results here")] = None,
) -> None:
    """Score search quality on the eval set: Recall@k and nDCG@k per query and category."""
    searcher = searcher or list(SEARCHERS)
    unknown = [s for s in searcher if s not in SEARCHERS]
    if unknown:
        raise typer.BadParameter(f"unknown searcher(s) {unknown}; choose from {list(SEARCHERS)}")
    path = file or find_queries_file()
    raw = load_raw(path)
    with connect() as conn:
        problems = check(conn, raw)
        if problems:
            for p in problems:
                typer.secho(p, fg="red", err=True)
            raise typer.Exit(1)
        queries = resolve(conn, raw)
        state = current_state(conn)
        for name in searcher:
            results = evaluate(conn, queries, SEARCHERS[name], k)
            summary = summarize(results)
            _print_eval(name, k, results, summary)
            if save:
                save.mkdir(parents=True, exist_ok=True)
                out = {
                    "searcher": name,
                    "k": k,
                    "db_version": state["db_version"] if state else None,
                    "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "summary": summary,
                    "queries": as_dict(results),
                }
                (save / f"{name}.json").write_text(json.dumps(out, indent=2) + "\n")


def _print_eval(name: str, k: int, results, summary: dict) -> None:
    def f(v: float | None) -> str:
        return f"{v:6.2f}" if v is not None else "     -"

    typer.echo(f"\n== {name} (top {k}) ==")
    typer.echo(f"{'query':<34} {'category':<8} {'recall':>6} {'nDCG':>6} {'found':>6} {'ms':>6}")
    for r in results:
        typer.echo(
            f"{r.id:<34} {r.category:<8} {f(r.recall)} {f(r.ndcg)} {r.returned:>6} {r.ms:>6.0f}"
        )
    typer.echo(f"{'':-<72}")
    for group, s in summary.items():
        typer.echo(
            f"{group:<34} {s['queries']:>3} q    {f(s['recall'])} {f(s['ndcg'])} {'':>6} "
            f"{s['ms'] or 0:>6.0f}"
        )


def _images(conn, size: str, limit: int | None) -> None:
    s = get_settings()
    with ImageDownloader(s.image_requests_per_second, s.user_agent) as dl:
        stats = download_images(conn, dl, s.images_dir, s.data_dir, size=size, limit=limit)
    typer.echo(f"images ({size}): {stats}")


if __name__ == "__main__":
    app()
