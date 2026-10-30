"""Eval scoring: metrics (pure), file checks, grades and the `ygo eval` command (real Postgres)."""

import json
import os

import pytest
from typer.testing import CliRunner

from ygosearch.cli import app
from ygosearch.config import get_settings
from ygosearch.evaluation import (
    MUST,
    OK,
    check,
    evaluate,
    ndcg_at_k,
    recall_at_k,
    resolve,
    summarize,
)
from ygosearch.ingest.load import load_cards

# Real fixture cards (tests/fixtures/cardinfo_sample.json).
TORNADO, TALKER, ODD_EYES, POT, MIRROR, FISH = (
    6983839, 1861629, 16178683, 55144522, 44095762, 23771716,
)  # fmt: skip


def test_recall_is_capped_at_k():
    grades = {i: MUST for i in range(50)}
    assert recall_at_k(list(range(10)), grades, k=10) == 1.0  # perfect top 10 of 50 "must"
    assert recall_at_k([0, 99, 1], {0: MUST, 1: MUST, 2: OK}, k=10) == 1.0
    assert recall_at_k([99], {0: MUST}, k=10) == 0.0
    assert recall_at_k([0], {0: OK}, k=10) is None  # no "must" cards: not measured


def test_ndcg_rewards_order_and_grade():
    grades = {1: MUST, 2: OK}
    assert ndcg_at_k([1, 2], grades, k=10) == 1.0
    assert ndcg_at_k([2, 1], grades, k=10) < 1.0  # ok before must
    assert ndcg_at_k([99, 1, 2], grades, k=10) < ndcg_at_k([1, 2, 99], grades, k=10)
    assert ndcg_at_k([99], grades, k=10) == 0.0
    assert ndcg_at_k([1], {}, k=10) is None


@pytest.fixture
def raw():
    return [
        {
            "id": "spells",
            "category": "exact",
            "query": "spells",
            "expected_sql": "kind = 'spell'",
            "spot_check": {POT: "Pot of Greed"},
        },
        {
            "id": "dragons",
            "category": "effect",
            "query": "dragons",
            "ok_sql": "monster_type IN ('Dragon', 'Wyrm')",
            "must": {ODD_EYES: "Odd-Eyes Pendulum Dragon"},
            "ok": {FISH: "7 Colored Fish"},
        },
    ]


def test_check_finds_disagreements(db, sample_cards, raw):
    load_cards(db, sample_cards)
    assert check(db, raw) == []
    raw[1]["must"] = {ODD_EYES: "Odd-Eyes Dragon", TALKER: "Decode Talker"}
    raw[0]["spot_check"] = {MIRROR: "Mirror Force"}
    problems = check(db, raw)
    assert any("'Odd-Eyes Pendulum Dragon' in the DB, not 'Odd-Eyes Dragon'" in p for p in problems)
    assert any(f"must {TALKER} doesn't match ok_sql" in p for p in problems)
    assert any(f"spot_check {MIRROR} doesn't match expected_sql" in p for p in problems)


def test_resolve_and_evaluate(db, sample_cards, raw):
    load_cards(db, sample_cards)
    spells, dragons = resolve(db, raw)
    assert spells.grades == {POT: MUST}
    assert dragons.grades == {ODD_EYES: MUST, TORNADO: OK, FISH: OK}

    ranking = {"spells": [MIRROR, POT], "dragons": [ODD_EYES, TORNADO, FISH]}
    results = evaluate(db, [spells, dragons], lambda conn, q: ranking[q])
    assert [(r.recall, r.returned) for r in results] == [(1.0, 2), (1.0, 3)]
    assert results[0].ndcg < 1.0 and results[1].ndcg == 1.0  # Mirror Force ranked above Pot
    summary = summarize(results)
    assert summary["all"]["queries"] == 2 and summary["exact"]["recall"] == 1.0


def test_eval_command(db, sample_cards, raw, tmp_path, monkeypatch):
    load_cards(db, sample_cards)
    db.commit()
    # JSON is valid YAML, and its keys are always strings: ids must still be read as numbers.
    (tmp_path / "q.yaml").write_text(json.dumps(raw))
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    get_settings.cache_clear()
    result = CliRunner().invoke(
        app, ["eval", "--file", str(tmp_path / "q.yaml"), "-s", "fulltext", "--save",
              str(tmp_path / "out")],
    )  # fmt: skip
    get_settings.cache_clear()
    assert result.exit_code == 0, result.output
    assert "== fulltext (top 10) ==" in result.output and "dragons" in result.output
    saved = json.loads((tmp_path / "out" / "fulltext.json").read_text())
    assert saved["searcher"] == "fulltext" and len(saved["queries"]) == 2
