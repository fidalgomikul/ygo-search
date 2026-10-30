# eval

Phase 6: hand-labeled queries (`queries.yaml`), scored by `ygo eval` (Recall@10, nDCG@10).
Started during Phase 2; every search change is scored on the same queries.

```powershell
cd backend
uv run ygo eval                                   # all searchers, top 10
uv run ygo eval -s fulltext --save ..\eval\results\<name>   # keep a run to compare later
```

The run refuses to start if the file disagrees with the DB (unknown id, renamed card, a "must"
card outside its rule). Saved runs: `results/phase2/` is the baseline later phases must beat.

- **Recall@10**: "must" cards in the top 10, out of at most 10 (a perfect top 10 scores 1.0 even
  with 50 "must" cards).
- **nDCG@10**: ranking quality, 0–1: "must" (grade 2) counts more than "ok" (grade 1), and both
  count more near the top. Any other card counts as wrong.

## Writing a query

Plain natural language, the way a player would type it. For each query give:

- **query** (required): casual wording, slang and abbreviations welcome.
- **must** (required): the cards you're sure are correct. Doesn't need to be complete; the DB is
  searched for candidates you then accept or reject.
- **ok** (optional): acceptable but not ideal answers, only when there's a grey zone.
- **note** (optional): how to read the query, scope, or why a card is (not) expected.

Precise queries (pure stats, like "machines with same atk and def") store the full answer as an
`expected_sql` condition on the `search_cards` view instead of a list, so they stay right when new
cards are released.

Effect queries with a very large answer (e.g. ~1,300 monsters that summon themselves from the
hand) use `ok_sql`: a text-match condition that marks every likely answer as acceptable, so correct
cards outside the hand-picked `must` list aren't counted as wrong. `must` then holds the best
answers (e.g. the easiest to summon), which a good search should rank first.

Every card is checked in the DB by name and stored by id. Real API data is the source of truth:
nothing in this file comes from memory.
