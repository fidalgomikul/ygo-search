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
- Phase 2 search done: migration 002 (`search_cards` view, full-text column, `pool_exclusions`),
  `search/filters.py` (`CardFilters`, `filter_cards`), `POST /search`. Pool = 14,406 cards.
  "LIGHT Dragon, Level 8, ATK 3000+" returns the expected 19. Full-text baseline is weak as
  expected ("search a spell from the deck" → 0 results: card text says "add … to your hand").
- Eval started (30 Oct 2026): `eval/queries.yaml` (7 queries), scored by `ygo eval`. Phase 2
  baseline saved in `eval/results/phase2/`: full-text Recall@10 0.09, nDCG@10 0.12.
  Known filter gaps from the eval: `atk_equals_def`, `link_arrows`.
- Next: Phase 3 (clause splitting, tag taxonomy, LLM tagging); more eval queries over time.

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
  search/          filters.py: CardFilters (shared filter vocabulary) -> SQL on search_cards
  evaluation.py    eval scoring: grades from queries.yaml, Recall@k, nDCG@k, searchers
  api/main.py      FastAPI: /health, /cards/{id}, POST /search
  cli.py           `ygo` command: migrate, sync, load, images, status
backend/tests/     pytest; fixtures/cardinfo_sample.json = 6 real cards copied from snapshot v147.60
                   (Tornado Dragon, Decode Talker, Odd-Eyes Pendulum Dragon, Pot of Greed,
                   Mirror Force, 7 Colored Fish): xyz, link, pendulum, forbidden spell, trap, normal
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
uv run ygo eval                       # score all searchers; --save ..\eval\results\<name> to keep
```
`TEST_DATABASE_URL` must be a throwaway DB (tests wipe its public schema); without it DB tests skip.

## Conventions
- **Real API data is the source of truth.** Never write card values, field names, enum values, ids
  or dates from memory: check the snapshot (`data/raw/`) or the dev DB (`cards.raw`) first. Test
  fixtures are copied from a snapshot, not hand-typed; synthetic test cards are real cards with only
  the fields under test changed.
- Python 3.12, ruff (line length 100), type hints, small modules with a docstring saying why.
- Schema changes = a new migration file. Loader must stay idempotent and run in one transaction.
- Derived values (kind, rank vs level, release status, pool) live in the `search_cards` view, not
  stored columns: they can't go stale (release status depends on today's date). Store only what
  needs an index.
- Changing `transform()` output = bump `TRANSFORM_VERSION` (it's in the content hash), then
  `ygo load` rewrites every card; otherwise unchanged cards are skipped and keep the old values.
- Every new behavior gets a test; DB behavior is tested against real Postgres, HTTP with
  `httpx.MockTransport` (see `tests/conftest.py` `FakeApi`). Never call the real API in tests.
- Secrets only in `.env` (git-ignored); new settings get an empty entry in `.env.example`.
- Credit YGOPRODeck; non-commercial fan project, not affiliated with Konami.
