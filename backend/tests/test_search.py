"""Structured search on the search_cards view (needs TEST_DATABASE_URL).

The six fixture cards are real API data; the extra cards are real cards with only the fields
under test changed (a LIGHT Dragon, a "?" ATK monster, an announced trap, ...).
"""

import copy
from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from ygosearch.ingest.load import load_cards
from ygosearch.search.filters import CardFilters, filter_cards


def by_name(cards, name):
    return next(c for c in cards if c["name"] == name)


def variant(base, card_id, name, misc=None, **fields):
    """A real fixture card with a new id/name and some fields changed (None = removed)."""
    card = copy.deepcopy(base)
    card.update(id=card_id, name=name, **fields)
    card = {k: v for k, v in card.items() if v is not None}
    # Image ids are unique: sharing the original's would move its artwork to the copy.
    card["card_images"] = [{**card["card_images"][0], "id": card_id}]
    card["misc_info"][0].update(misc or {})
    return card


@pytest.fixture
def cards(sample_cards):
    fish = by_name(sample_cards, "7 Colored Fish")
    tornado = by_name(sample_cards, "Tornado Dragon")
    mirror = by_name(sample_cards, "Mirror Force")
    soon = (date.today() + timedelta(days=30)).isoformat()
    return sample_cards + [
        variant(fish, 1001, "Light Dragon 3000", race="Dragon", attribute="LIGHT", level=8,
                atk=3000, typeline=["Dragon", "Normal"]),
        variant(fish, 1002, "Light Dragon 2900", race="Dragon", attribute="LIGHT", level=8,
                atk=2900, typeline=["Dragon", "Normal"]),
        variant(tornado, 1003, "Light Dragon Rank 8", race="Dragon", attribute="LIGHT", level=8,
                atk=3000, typeline=["Dragon", "Xyz", "Effect"]),
        variant(fish, 1004, "Question Fish", atk=-1, misc={"question_atk": 1}),
        variant(mirror, 1005, "Announced Trap", misc={"formats": ["OCG"], "tcg_date": None,
                                                      "ocg_date": soon}),
        variant(mirror, 1006, "OCG Trap", misc={"formats": ["OCG"], "tcg_date": soon}),
        variant(fish, 1007, "Fish Token", frameType="token", type="Token"),
        variant(mirror, 149694341, "???"),
        variant(mirror, 100461001, "Untagged Announced", misc={"formats": [], "tcg_date": None,
                                                               "ocg_date": None}),
        variant(mirror, 1008, "Video Game Trap", misc={"formats": []}),
    ]  # fmt: skip


@pytest.fixture
def search(db, cards):
    load_cards(db, cards)

    def run(**filters):
        ids = filter_cards(db, CardFilters(**filters))
        names = db.execute("SELECT id, name FROM cards WHERE id = ANY(%s)", (ids,)).fetchall()
        by_id = {r["id"]: r["name"] for r in names}
        return [by_id[i] for i in ids]

    return run


def test_light_dragon_level_8_atk_3000(search):
    result = search(attributes=["LIGHT"], monster_types=["dragon"], level_min=8, level_max=8,
                    atk_min=3000)  # fmt: skip
    assert result == ["Light Dragon 3000"]  # not the Rank 8 Xyz, not ATK 2900


def test_rank_is_not_level(search):
    assert search(rank_min=8) == ["Light Dragon Rank 8"]
    assert search(rank_min=4, rank_max=4) == ["Tornado Dragon"]


def test_pool(search):
    names = set(search())
    assert {"Untagged Announced", "Announced Trap", "OCG Trap"} <= names
    assert not {"Fish Token", "???", "Video Game Trap"} & names
    assert "Fish Token" in search(include_out_of_pool=True)


def test_release_status(search, db):
    rows = db.execute(
        "SELECT name, release_status FROM search_cards WHERE id IN (1001, 1005, 1006)"
    ).fetchall()
    assert {r["name"]: r["release_status"] for r in rows} == {
        "Announced Trap": "announced",
        "OCG Trap": "ocg_only",
        "Light Dragon 3000": "released",
    }
    released = search(released_only=True)
    assert "Light Dragon 3000" in released and "OCG Trap" not in released


def test_question_atk(search):
    assert "Question Fish" not in search(atk_max=5000)
    assert search(atk_question=True) == ["Question Fish"]


def test_banlist_per_list(search):
    assert search(ban_statuses=["forbidden"]) == ["Pot of Greed"]
    assert {"Pot of Greed", "Mirror Force"} <= set(
        search(ban_list="goat", ban_statuses=["limited"])
    )
    assert search(ban_list="goat", ban_statuses=["forbidden"]) == []
    assert "Pot of Greed" not in search(ban_statuses=["unlimited"])
    assert "Pot of Greed" in search(ban_statuses=["forbidden", "unlimited"])


def test_or_inside_a_field_and_across_fields(search):
    assert search(attributes=["WIND", "DARK"], kinds=["monster"]) == [
        "Decode Talker",
        "Odd-Eyes Pendulum Dragon",
        "Tornado Dragon",
    ]
    assert search(attributes=["WIND", "DARK"], extra_deck=False) == ["Odd-Eyes Pendulum Dragon"]
    assert set(search(kinds=["spell", "trap"], released_only=True)) == {
        "Mirror Force",
        "Pot of Greed",
    }


def test_card_types_must_all_match(search):
    assert search(card_types=["xyz", "effect"]) == ["Light Dragon Rank 8", "Tornado Dragon"]
    assert search(card_types=["xyz", "normal"]) == []


def test_formats_and_archetype(search):
    speed_duel = set(search(formats=["speed duel"]))  # real: only 7 Colored Fish of the six
    assert "7 Colored Fish" in speed_duel
    assert not {"Tornado Dragon", "Mirror Force"} & speed_duel
    assert search(archetypes=["-eyes dragon"]) == ["Odd-Eyes Pendulum Dragon"]  # real archetype


def test_text_search_ranks_name_matches_first(search):
    result = search(text="dragon")
    assert result and all("Dragon" in n for n in result[:2])
    assert search(text='"mirror force"') == ["Mirror Force"]


def test_min_above_max_is_rejected():
    with pytest.raises(ValidationError, match="atk_min"):
        CardFilters(atk_min=3000, atk_max=1000)
    with pytest.raises(ValidationError):
        CardFilters(colour="red")  # unknown fields are errors, not silently ignored
