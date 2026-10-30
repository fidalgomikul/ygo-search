"""Score search quality on the eval set (eval/queries.yaml): Recall@k and nDCG@k per query.

Grades: "must" = 2, "ok" = 1, any other card = 0 (counts as wrong). Exact queries store their
full answer as `expected_sql` (all "must"); effect queries with a huge answer use `ok_sql` (all
"ok") plus a hand-picked `must` list. Format: eval/README.md.

The SQL in queries.yaml is run as-is: the file is part of the repo, not user input.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

import psycopg
import yaml

from ygosearch.search.filters import CardFilters, filter_cards

MUST, OK = 2, 1

# A searcher takes the raw query text and returns ranked card ids.
Searcher = Callable[[psycopg.Connection, str], list[int]]
SEARCHERS: dict[str, Searcher] = {
    # Phase 2 baseline: the query text straight into full-text search, no understanding.
    "fulltext": lambda conn, q: filter_cards(conn, CardFilters(text=q)),
}


@dataclass
class EvalQuery:
    id: str
    category: str
    query: str
    grades: dict[int, int]  # card id -> grade; only cards with grade > 0


@dataclass
class QueryResult:
    id: str
    category: str
    recall: float | None  # None when the query has no "must" cards
    ndcg: float | None
    returned: int
    ms: float


def find_queries_file(start: Path | None = None) -> Path:
    """eval/queries.yaml from the repo root or from backend/."""
    base = start or Path.cwd()
    for candidate in (base / "eval" / "queries.yaml", base.parent / "eval" / "queries.yaml"):
        if candidate.exists():
            return candidate
    raise FileNotFoundError("eval/queries.yaml not found; pass --file")


def load_raw(path: Path) -> list[dict]:
    """The eval entries, with card ids as ints even if written as "123" (quoted, or JSON)."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    for q in raw:
        for key in ("must", "ok", "spot_check"):
            if q.get(key):
                q[key] = {int(card_id): name for card_id, name in q[key].items()}
    return raw


def _ids(conn: psycopg.Connection, condition: str) -> set[int]:
    rows = conn.execute(f"SELECT id FROM search_cards WHERE in_pool AND ({condition})")
    return {row["id"] for row in rows}


def check(conn: psycopg.Connection, raw: list[dict]) -> list[str]:
    """Problems that make the file disagree with the DB: unknown ids, renamed cards,
    spot-check cards outside their expected_sql, must cards outside their ok_sql."""
    problems = []
    for q in raw:
        named = {**(q.get("must") or {}), **(q.get("ok") or {}), **(q.get("spot_check") or {})}
        real = {
            row["id"]: row["name"]
            for row in conn.execute("SELECT id, name FROM cards WHERE id = ANY(%s)", (list(named),))
        }
        for card_id, name in named.items():
            if real.get(card_id) != name:
                problems.append(
                    f"{q['id']}: {card_id} is {real.get(card_id)!r} in the DB, not {name!r}"
                )
        if q.get("expected_sql") and q.get("spot_check"):
            outside = set(q["spot_check"]) - _ids(conn, q["expected_sql"])
            problems += [f"{q['id']}: spot_check {i} doesn't match expected_sql" for i in outside]
        if q.get("ok_sql") and q.get("must"):
            outside = set(q["must"]) - _ids(conn, q["ok_sql"])
            problems += [f"{q['id']}: must {i} doesn't match ok_sql" for i in outside]
    return problems


def resolve(conn: psycopg.Connection, raw: list[dict]) -> list[EvalQuery]:
    """Turn each entry into card grades. "must" wins over "ok"."""
    queries = []
    for q in raw:
        grades: dict[int, int] = {}
        if q.get("ok_sql"):
            grades.update(dict.fromkeys(_ids(conn, q["ok_sql"]), OK))
        grades.update(dict.fromkeys(q.get("ok") or {}, OK))
        if q.get("expected_sql"):
            grades.update(dict.fromkeys(_ids(conn, q["expected_sql"]), MUST))
        grades.update(dict.fromkeys(q.get("must") or {}, MUST))
        queries.append(EvalQuery(q["id"], q.get("category", "other"), q["query"], grades))
    return queries


def recall_at_k(ranked: list[int], grades: dict[int, int], k: int) -> float | None:
    """Share of "must" cards in the top k, out of at most k: a perfect top 10 scores 1.0 even
    when a query has 50 "must" cards."""
    must = {i for i, g in grades.items() if g == MUST}
    if not must:
        return None
    return len(must & set(ranked[:k])) / min(k, len(must))


def ndcg_at_k(ranked: list[int], grades: dict[int, int], k: int) -> float | None:
    """Ranking quality in [0, 1]: higher grades near the top score more (gain 2^grade - 1,
    discounted by log2 of the position). 1.0 = the best possible order of the known answers."""

    def dcg(gs: list[int]) -> float:
        return sum((2**g - 1) / math.log2(pos + 2) for pos, g in enumerate(gs))

    ideal = dcg(sorted(grades.values(), reverse=True)[:k])
    if not ideal:
        return None
    return dcg([grades.get(i, 0) for i in ranked[:k]]) / ideal


def evaluate(
    conn: psycopg.Connection, queries: list[EvalQuery], searcher: Searcher, k: int = 10
) -> list[QueryResult]:
    results = []
    for q in queries:
        start = time.perf_counter()
        ranked = searcher(conn, q.query)
        ms = (time.perf_counter() - start) * 1000
        results.append(
            QueryResult(
                q.id, q.category, recall_at_k(ranked, q.grades, k), ndcg_at_k(ranked, q.grades, k),
                len(ranked), round(ms, 1),
            )
        )  # fmt: skip
    return results


def summarize(results: list[QueryResult]) -> dict[str, dict]:
    """Mean recall / nDCG / latency per category and over all queries (None values skipped)."""

    def mean(values: list[float | None]) -> float | None:
        vs = [v for v in values if v is not None]
        return round(sum(vs) / len(vs), 3) if vs else None

    groups: dict[str, list[QueryResult]] = {"all": results}
    for r in results:
        groups.setdefault(r.category, []).append(r)
    return {
        name: {
            "queries": len(rs),
            "recall": mean([r.recall for r in rs]),
            "ndcg": mean([r.ndcg for r in rs]),
            "ms": mean([r.ms for r in rs]),
        }
        for name, rs in groups.items()
    }


def as_dict(results: list[QueryResult]) -> list[dict]:
    return [asdict(r) for r in results]
