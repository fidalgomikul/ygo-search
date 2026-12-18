# YGO Contextual Card Search

![Status](https://img.shields.io/badge/status-work%20in%20progress-yellow)

Search Yu-Gi-Oh! cards by what they *do*, in plain language, instead of by exact keywords.

Card data and images come from the [YGOPRODeck API](https://ygoprodeck.com/api-guide/), stored locally.
This is a non-commercial fan project, not affiliated with or endorsed by Konami.

## Layout

```
backend/            Python 3.12 package `ygosearch`
  src/ygosearch/
    ingest/         Phase 1: API client, snapshots, loader, images, sync
    search/         Phase 2: CardFilters -> SQL on the search_cards view
    api/            FastAPI app (health, card lookup, POST /search)
    migrations/     Plain SQL, applied in order by `ygo migrate`
  tests/            pytest; DB tests need TEST_DATABASE_URL
web/                Phase 7 (later)
eval/               Phase 6 (start during Phase 2)
data/               Snapshots and images (git-ignored, rebuilt by `ygo sync`)
```

## Prerequisites

- Docker Desktop (or Docker Engine + Compose)
- [uv](https://docs.astral.sh/uv/) for running the backend outside Docker (optional but nicer for development)

## Quick start (everything in Docker)

```bash
cp .env.example .env
docker compose up -d --build        # Postgres + pgvector, and the API on :8000
curl localhost:8000/health          # {"status":"ok", "cards":0, ...}

docker compose run --rm sync        # fetch all cards once (~10 seconds, 25 MB)
docker compose run --rm sync sync --images   # same, plus small card images (slow, resumable)
curl localhost:8000/health          # cards: ~14k, db_version set
curl localhost:8000/cards/6983839   # Tornado Dragon
```

## Development setup (backend on your machine, DB in Docker)

```bash
cp .env.example .env
docker compose up -d db
cd backend
uv sync                     # creates .venv with all dependencies
uv run ygo migrate          # creates the tables
uv run ygo sync             # version check -> full dump -> snapshot -> load
uv run ygo status
uv run uvicorn ygosearch.api.main:app --reload
```

## The `ygo` command

| Command | What it does |
| --- | --- |
| `ygo migrate` | Applies new SQL files from `migrations/` (each once). |
| `ygo sync` | Checks `checkDBVer.php`. Only if the version changed: downloads the full dump, saves it to `data/raw/`, upserts into Postgres. |
| `ygo sync --force` | Fetches even if the version is unchanged. |
| `ygo load [file]` | Reloads a saved snapshot (default: the latest) without calling the API. |
| `ygo images --size small` | Downloads missing images (`small`, `full` or `cropped`). Resumable; skips what's on disk. |
| `ygo status` | DB version, card count, images on disk. |

## How Phase 1 respects the API

- **Rate limit:** 20 requests/s max, or a 1-hour block. We default to 5/s, with exponential backoff on errors.
- **Store locally:** a sync with no new version makes one tiny request. A real update is two requests.
- **Images:** downloaded once to `data/images/<size>/<image_id>.jpg`, never hotlinked.
- **Safe loads:** one transaction per load; cards are only rewritten when their content hash changes
  (prices and view counts are ignored); a dump more than 10% smaller than the DB is refused.

## Tests

```bash
docker compose up -d db
docker compose exec db createdb -U ygo ygo_test
cd backend
TEST_DATABASE_URL=postgresql://ygo:ygo@localhost:5432/ygo_test uv run pytest
uv run ruff check . && uv run ruff format --check .
```

`TEST_DATABASE_URL` must point to a throwaway database: tests wipe its `public` schema.
Without it, the DB tests are skipped and only the pure-Python tests run.
On Windows PowerShell, set it with `$env:TEST_DATABASE_URL = "postgresql://..."` first.
