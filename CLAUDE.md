# YGO Contextual Card Search

Natural-language search for Yu-Gi-Oh! cards by what they *do*. Card text has no keywords and the
same effect is worded many ways, so we precompute understanding (clauses, tags, embeddings) offline
and search our own Postgres — never the live API.

Full plan, phases and decisions: @docs/PLAN.md

## Current status
- Phases 0 and 1 done, including the first real run (27 Oct 2026): DB version 147.60,
  14,645 cards, 25 MB snapshot, ~8 s. Re-sync and reload are no-ops as intended. 26 tests.
- Real-data quirks seen: some pendulums (old Majespecters etc.) have no pendulum effect, so
  `pendulum_text` is NULL; unfinished OCG-only entries have NULL race/ATK/level; descriptions use
  `\r\n`; 509 cards have no TCG date. Handle these in Phase 2 filters and Phase 3 clause splitting.
- Images: path verified with `ygo images --limit 20`; full download (~14.8k small, ~50 min) not run.
- Next: Phase 2 (structured filters + full-text baseline) and start the eval query set.

## Key decisions (don't revisit without the user)
- Data source: YGOPRODeck API v7. Download the full dump, store locally, re-sync only when
  `checkDBVer.php` changes. Max 20 req/s (1-hour block); we use 5/s. Images downloaded once, never
  hotlinked.
- Phase 5 is a **fixed pipeline** (parse → ground → retrieve with relaxation → rerank/explain), not a
  free-roaming agent. The tool loop is only an escape hatch. MCP server is a possible later add-on.
- Python-only backend for now (open question: C# API + Python worker).
- Card pool: TCG + OCG + announced cards (rule in PLAN.md Phase 2). It's a search-time filter;
  ingestion keeps everything.

## Developer environment
- Windows, PowerShell, Docker Desktop (WSL 2). Use PowerShell syntax in instructions
  (`Copy-Item`, `$env:VAR = "..."`, `curl.exe`).
- The developer has a C#/SQL background and is learning Python/Docker along the way: explain the why
  behind non-obvious steps, briefly.

## Layout
```
backend/src/ygosearch/
  config.py        Settings from env / .env (repo root .env is read too)
  db.py            psycopg connection helper (dict rows)
  migrate.py       applies migrations/NNN_*.sql in order, once each
  migrations/      plain SQL; append new files, never edit applied ones
  ingest/          client.py (rate-limited API + image client), snapshots.py, transform.py,
                   load.py (idempotent upsert, hash-based), images.py, sync.py
  api/main.py      FastAPI: /health, /cards/{id}
  cli.py           `ygo` command: migrate, sync, load, images, status
backend/tests/     pytest; fixtures/cardinfo_sample.json (6 cards covering xyz, link, pendulum,
                   banned spell, trap, normal monster)
docs/PLAN.md       the plan
web/, eval/        later phases
data/              snapshots + images, git-ignored
```

## Commands
```powershell
docker compose up -d --build          # db + api (http://localhost:8000, /docs)
docker compose run --rm sync          # ygo sync; extra args replace the command: `sync status`
cd backend; uv sync; uv run ygo status
$env:TEST_DATABASE_URL = "postgresql://ygo:ygo@localhost:5432/ygo_test"; uv run pytest
uv run ruff check .; uv run ruff format --check .
```
`TEST_DATABASE_URL` must be a throwaway DB (tests wipe its public schema); without it DB tests skip.

## Conventions
- Python 3.12, ruff (line length 100), type hints, small modules with a docstring saying why.
- Schema changes = a new migration file. Loader must stay idempotent and run in one transaction.
- Changing `transform()` output = bump `TRANSFORM_VERSION` (it's in the content hash), then
  `ygo load` rewrites every card; otherwise unchanged cards are skipped and keep the old values.
- Every new behavior gets a test; DB behavior is tested against real Postgres, HTTP with
  `httpx.MockTransport` (see `tests/conftest.py` `FakeApi`). Never call the real API in tests.
- Secrets only in `.env` (git-ignored); new settings get an empty entry in `.env.example`.
- Credit YGOPRODeck; non-commercial fan project, not affiliated with Konami.
