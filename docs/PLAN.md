# Project plan

Source of truth for scope and phases. Original draft: the "Yu-Gi-Oh Contextual Card Search — Project Plan"
doc on claude.ai (Oct 2026). Update this file when a decision changes.

## Goal

A web app where a player describes a card in plain language ("a Level 4 or lower monster that searches a
Spell from the Deck when Normal Summoned") and gets matching cards, each with a one-line reason.
Yu-Gi-Oh! card text has no keywords and the same effect is worded many ways, so exact-text search fails.

**MVP:** natural-language query in, ranked cards out (images + "why it matched"); hybrid search (exact
filters + semantic effect matching); TCG + OCG + announced cards, English text; single user, no
accounts.
**Later:** chat refinement, "find cards like this one", Rush Duel, deck-building context.

## Architecture

Offline pipeline (at each sync): YGOPRODeck API → ingest + sync → enrichment (clause split, LLM tags,
embeddings) → Postgres + pgvector.
Per query: Web UI ↔ FastAPI agent (LLM parse / rerank / explain) ↔ hybrid search → Postgres.
The YGOPRODeck API is called only by the sync job, never per search.

| Layer | Choice |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic, psycopg 3 |
| Database | Postgres 16 + pgvector |
| LLM | Capable model for one-off tagging; fast cheap model for per-query parsing |
| Embeddings | Local open model (bge-m3 / e5-large) or a hosted API — to be compared |
| Frontend | React + Vite, Tailwind |
| Infra | Docker Compose locally; container host + managed Postgres in prod |

## Phases

### Phase 0 — Setup ✅ (code done)
Monorepo (`backend/`, `web/`, `eval/`), Docker Compose with pgvector, FastAPI health check, CI.

### Phase 1 — Data ingestion ✅ (first real run 27 Oct 2026: v147.60, 14,645 cards)
Full `cardinfo.php?misc=yes` dump in one request → gzip snapshot in `data/raw/` → idempotent upsert
(content hash ignores prices/views) → images downloaded once (never hotlinked) → daily-safe sync that
checks `checkDBVer.php` first. Rate limit: 20 req/s max (1-hour block), we use 5/s.

### Phase 2 — Data model and structured search ✅ (search done 29 Oct 2026; eval set next)
Typed columns for every exact filter (frame type, attribute, race, level/rank, link rating, ATK/DEF,
scale, archetype, ban status, formats). Postgres full-text search (`tsvector`) on name + text as the
baseline to beat. One internal function: `filter_cards(filters) -> card_ids`.
**Card pool (decided 27 Oct 2026):** TCG + OCG + announced. Ingestion keeps the full dump; the pool is
a default filter, not a deletion. Rule: has a `TCG` or `OCG` format tag (announced cards already carry
one, with a future date), OR has no format tags and a temporary id (100…/101… prefix: announced, not
yet tagged); minus a small exclusion list of placeholders ("???", id 149694341). Leaves out tokens,
skills and video-game/app exclusives. Derive a release status from the dates — `released`,
`ocg_only`, `announced` (with date) — for a UI badge and a "released only" filter.
Done when "LIGHT Dragon, Level 8, ATK 3000+" returns the right cards. Start the eval set here.

### Phase 3 — Effect enrichment (core of the project)
1. Clause splitting: rule-based on Problem-Solving Card Text (numbered effects, `:` condition/cost,
   `;` effect, "You can only use each effect … once per turn"), LLM fallback for old wording.
2. Fixed tag taxonomy (~80–150 tags) defined before tagging, by family: action (`negate`, `destroy`,
   `banish`, `bounce`, `search_deck`, `send_to_gy`, `special_summon`, `draw`, `mill`), zone
   (`from_deck`, `from_gy`, `from_hand`, `from_banished`, `opponent_field`), speed/limits
   (`quick_effect`, `trigger`, `ignition`, `continuous`, `hard_once_per_turn`, `soft_once_per_turn`),
   cost (`discard_cost`, `tribute_cost`, `banish_cost`, `lp_cost`), drawbacks
   (`self_destruct_condition`, `summon_lock_this_turn`, `cannot_attack`, `material_restriction`,
   `banished_when_leaves`, `archetype_dependent`). Drawbacks often sit outside the effect being
   searched: Burning Abyss monsters summon themselves easily but "If you control a monster that is
   not a "Burning Abyss" monster, destroy this card" (decided 30 Oct 2026).
   Limit tags describe the **effective** limit, not only the printed clause (decided 29 Oct 2026):
   Cosmic Blazar Dragon has no "once per turn" text, but its cost banishes it until the End Phase,
   so it can negate once per turn. Keep the printed form available too (e.g. a separate tag).
   Likewise "summons itself" covers both activated effects and inherent summons (Cyber Dragon's
   "you can Special Summon this card (from your hand)"), which players count as the same thing;
   a second tag keeps the two apart.
   Negation needs separate tags by what is negated: activation, effect, Summon, attack (decided
   30 Oct 2026). Players' plain "negate" means activation or effect; Summon negation is a weaker
   match; attack negation only when the query says so. The Phase 5 parser follows the same rule.
3. LLM tagging per clause → strict JSON (tags from the list only + one-line summary), schema-validated.
4. Hand-review 200 random cards; iterate until tag precision > ~90%.

### Phase 4 — Semantic search
Embed each clause (raw text and summary). pgvector HNSW (~80k vectors). One hybrid SQL query:
filters → tags → vector similarity → full-text, merged with Reciprocal Rank Fusion; aggregate clause
hits to cards (a card ranks by its best clause). Must beat the Phase 2 baseline on the eval set.

### Phase 5 — Query pipeline (decided 27 Oct 2026: fixed pipeline, NOT a free-roaming agent)
LLM at two points only; plain code in between; every answer comes from the DB.
1. **Parse:** one fast-model call, strict JSON schema → `filters`, `tags_must`, `tags_exclude`,
   `semantic_text`, `reference_cards`, `sort`, `needs_agent`. Allowed values from DB enums + taxonomy.
2. **Ground in code:** fuzzy-match archetype/card names to real values; a referenced card ("like Ash
   Blossom") contributes its own tags and embedding; drop unknown tags.
3. **Retrieve with relaxation:** too few results → relax in fixed order (tags optional → wider ranges →
   pure semantic) and tell the user what was relaxed.
4. **Rerank, then explain:** cross-encoder (e.g. bge-reranker) on top ~30; LLM reads top ~10, drops
   false positives, writes "why it matched". Stream results first, explanations after.
   Among equally relevant cards, prefer the least restrictive: fewer conditions, cheaper costs,
   softer limits, no drawbacks elsewhere on the card (self-destruction, rest-of-turn locks) (e.g. an unconditional soft-OPT negate before one that needs a discard and an
   archetype). Phase 3 tags supply the raw signals; the eval's graded `must`/`ok` measures it.
   Restrictiveness depends on context: an archetype requirement (Amazement Abomination Arlekino:
   "If you control an "Amazement" monster: You can Special Summon this card from your hand") counts
   against a card in a generic query, but not when the query names that archetype or, later, the
   user is editing a deck of it; then matching cards can rank higher. Deck context becomes part of
   the parsed state (deck builder, see "Later").
5. **Refine by editing state:** the parsed object is the conversation state; follow-ups return a
   modified object; UI filter chips show/edit the same object.
6. **Agent loop only as escape hatch:** `needs_agent` queries get a tool loop (`search_cards`,
   `get_card`, `list_tags`), capped at 3–5 calls. These tools can later be exposed as an MCP server
   (same pattern as the Northwind MCP project) — not before the pipeline works.
Target: < ~5 s per query, ~2 LLM calls.

### Phase 6 — Evaluation (started 30 Oct 2026: 7 queries, scorer, Phase 2 baseline)
50–100 queries with expected cards: exact, effect-only, mixed, vague ("good hand traps"), tricky
wording ("bounce" vs "return to hand" vs "add to hand"). Metrics: Recall@10, nDCG@10, tag precision,
median latency, cost/query. `ygo eval` (backend `evaluation.py`, not a separate eval/run.py, so it
shares the search code and tests) in CI on any prompt/tag/ranking change.
Phase 2 baseline (v147.60, `eval/results/phase2/`): full-text Recall@10 0.09, nDCG@10 0.12. The
target for Phase 4. (An "any word" variant was tried and dropped: card text shares so much
vocabulary that OR-ing words matches nearly every card.)

### Phase 7 — Web UI
Single search page first: card grid (image, name, key stats, why it matched), parsed filters as
removable chips, thumbs up/down feeding the eval set. Credit YGOPRODeck; not affiliated with Konami.

### Phase 8 — Deployment
One container host + managed Postgres/pgvector; deploy on merge to `main`; scheduled sync; images on
object storage/CDN; per-IP rate limit and daily LLM budget cap; logs, errors, latency, cost per query.

## Open questions
- Backend Python-only (current assumption) vs C# API + Python ML worker?
- Which LLM for tagging vs parsing?
- Local embedding model vs hosted API?
- Public site, or portfolio project with a demo video?

## Milestones
M1 data in hand (Phases 0–2) · M2 cards understood (Phase 3 + eval set) · M3 search beats baseline
(Phase 4) · M4 it talks (Phase 5) · M5 others can use it (Phases 7–8).
