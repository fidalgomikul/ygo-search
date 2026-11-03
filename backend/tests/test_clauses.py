"""Clause splitting on real cards (fixtures copied from snapshot v147.60; pure, no DB)."""

import json
from pathlib import Path

import pytest

from ygosearch.enrich.clauses import sentences, split_card

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def card():
    data = json.loads((FIXTURES / "clause_cards.json").read_text(encoding="utf-8"))["data"]
    data += json.loads((FIXTURES / "cardinfo_sample.json").read_text(encoding="utf-8"))["data"]
    by_name = {c["name"]: c for c in data}
    return lambda name: split_card(by_name[name])


def texts(split):
    return [c.text for c in split.clauses]


def test_sentences_ignore_periods_in_quotes_brackets_and_min():
    assert sentences('Add 1 "B.E.S." card. Draw 1 card.') == [
        'Add 1 "B.E.S." card.',
        "Draw 1 card.",
    ]
    assert sentences("If all monsters you control (min. 1) are Level 4, draw 1.") == [
        "If all monsters you control (min. 1) are Level 4, draw 1."
    ]


def test_bullet_list_inside_one_effect_and_its_limit(card):
    ash = card("Ash Blossom & Joyous Spring")
    assert len(ash.clauses) == 1
    assert ash.clauses[0].text.endswith("● Send a card from the Deck to the GY.")
    assert ash.clauses[0].limit.startswith("You can only use this effect of")
    assert ash.card_limits == []


def test_bullets_that_are_effects_and_a_card_limit(card):
    scarm = card("Scarm, Malebranche of the Burning Abyss")
    assert [t[:40] for t in texts(scarm)] == [
        'If you control a monster that is not a "',
        "If you control no Spell/Trap Cards: You ",
        "During the End Phase, if this card is in",
    ]
    assert scarm.card_limits[0].startswith("You can only use 1 of these effects")


def test_shared_header_goes_in_front_of_each_bullet(card):
    blazar = card("Cosmic Blazar Dragon")
    assert blazar.materials == "1 Tuner Synchro Monster + 2+ non-Tuner Synchro Monsters"
    header = "(Quick Effect): You can banish this card until the End Phase"
    assert texts(blazar)[0] == "Must be Synchro Summoned."
    assert [t.startswith(header) for t in texts(blazar)[1:]] == [True, True, True]
    assert "Negate the attack" in texts(blazar)[3]


def test_bracket_note_stays_with_its_effect(card):
    infinity = card("Cyber Dragon Infinity")
    assert infinity.materials == "3 Level 6 LIGHT Machine monsters"
    assert texts(infinity)[0].endswith("(Transfer its materials to this card.)")
    assert texts(infinity)[1] == "Gains 200 ATK for each material attached to it."
    assert len(infinity.clauses) == 4


def test_cost_only_bullets_are_effects(card):
    sun_mou = card("Ancient Warriors - Masterful Sun Mou")
    assert len(sun_mou.clauses) == 3 and not sun_mou.needs_llm
    assert texts(sun_mou)[1].startswith("You can send 1 card from your hand or field to the GY;")


def test_pendulum_parts_and_materials(card):
    odd_eyes = card("Odd-Eyes Pendulum Dragon")
    assert [c.section for c in odd_eyes.clauses] == ["pendulum", "pendulum", "monster"]
    talker = card("Decode Talker")
    assert talker.materials == "2+ Effect Monsters" and len(talker.clauses) == 2


def test_no_effects_is_not_a_failure(card):
    assert card("Aqua Dragon").clauses == [] and not card("Aqua Dragon").needs_llm
    assert card("7 Colored Fish").clauses == [] and not card("7 Colored Fish").needs_llm


def test_ambiguous_bullets_go_to_the_llm(card):
    raise_moon = card('"Raise Moon" the City that Never Sleeps')
    assert raise_moon.needs_llm == ["monster: bullets mix own effects and list items"]
