"""Transform tests. Fixture cards are real API data (copied from a snapshot); variants are real
cards with only the field under test changed."""

import copy
from datetime import date

from ygosearch.ingest import transform as transform_module
from ygosearch.ingest.transform import content_hash, split_pendulum, transform


def by_name(cards, name):
    return copy.deepcopy(next(c for c in cards if c["name"] == name))


def test_xyz_monster_fields(sample_cards):
    rows = transform(by_name(sample_cards, "Tornado Dragon"))
    c = rows.card
    assert (c["id"], c["frame_type"], c["level"], c["atk"], c["def"]) == (
        6983839,
        "xyz",
        4,
        2100,
        2000,
    )
    assert c["attribute"] == "WIND" and c["race"] == "Wyrm"
    assert c["tcg_date"] == date(2017, 5, 4) and c["has_effect"] is True
    assert rows.formats == ["Common Charity", "Duel Links", "Master Duel", "OCG", "TCG"]
    assert rows.link_markers == [] and rows.banlist == []


def test_link_monster(sample_cards):
    rows = transform(by_name(sample_cards, "Decode Talker"))
    # The API sends "def": null and "level": 0 for Link monsters.
    assert rows.card["def"] is None and rows.card["level"] == 0
    assert rows.card["linkval"] == 3
    assert rows.link_markers == ["Bottom-Left", "Bottom-Right", "Top"]


def test_alt_art_images_one_default(sample_cards):
    rows = transform(by_name(sample_cards, "Decode Talker"))
    assert [(i["image_id"], i["is_default"]) for i in rows.images] == [
        (1861629, True),
        (1861630, False),
    ]


def test_pendulum_split_uses_api_fields(sample_cards):
    rows = transform(by_name(sample_cards, "Odd-Eyes Pendulum Dragon"))
    assert rows.card["pendulum_text"].startswith("You can reduce the battle damage")
    assert rows.card["pendulum_text"].endswith("once per turn.")
    assert rows.card["monster_text"].startswith("If this card battles")
    assert rows.card["scale"] == 4


def test_pendulum_without_pendulum_effect(sample_cards):
    # Like the real "Dragong": no pend_desc/monster_desc, all text belongs to the monster.
    card = by_name(sample_cards, "Odd-Eyes Pendulum Dragon")
    del card["pend_desc"], card["monster_desc"]
    assert split_pendulum(card) == (card["desc"].strip(), None)


def test_non_pendulum_has_no_split(sample_cards):
    assert split_pendulum(by_name(sample_cards, "Mirror Force")) == (None, None)


def test_banlist_and_sets(sample_cards):
    card = by_name(sample_cards, "Pot of Greed")
    rows = transform(card)
    assert sorted(rows.banlist) == [("goat", "Limited"), ("ocg", "Forbidden"), ("tcg", "Forbidden")]
    assert (
        len(rows.sets) == 21
        and ("LOB-119", "Legend of Blue Eyes White Dragon", "Rare") in rows.sets
    )
    # Not seen in real data, but the primary key needs it: a repeated printing is stored once.
    card["card_sets"].append({**card["card_sets"][0], "set_price": "9.99"})
    assert len(transform(card).sets) == 21


def test_hash_ignores_prices_and_views(sample_cards):
    card = by_name(sample_cards, "Mirror Force")
    noisy = copy.deepcopy(card)
    noisy["card_prices"][0]["tcgplayer_price"] = "99.99"
    noisy["card_sets"][0]["set_price"] = "1.00"
    noisy["misc_info"][0]["views"] += 1000
    assert content_hash(card) == content_hash(noisy)

    errata = copy.deepcopy(card)
    errata["desc"] += " (errata)"
    assert content_hash(card) != content_hash(errata)


def test_missing_optional_fields(sample_cards):
    # Real cards without these exist: 539 have no card_sets, 509 no tcg_date, 236 no konami_id.
    card = by_name(sample_cards, "Mirror Force")
    del card["card_sets"]
    for key in ("tcg_date", "konami_id"):
        del card["misc_info"][0][key]
    rows = transform(card)
    assert rows.sets == [] and rows.card["tcg_date"] is None and rows.card["konami_id"] is None


def test_hash_changes_with_transform_version(sample_cards, monkeypatch):
    card = by_name(sample_cards, "Mirror Force")
    before = content_hash(card)
    monkeypatch.setattr(
        transform_module, "TRANSFORM_VERSION", transform_module.TRANSFORM_VERSION + 1
    )
    assert content_hash(card) != before


def test_empty_strings_become_null(sample_cards):
    # Seen in the real dump for unfinished entries (e.g. "Ilios the Black Sun Dragon").
    card = by_name(sample_cards, "7 Colored Fish")
    card.update(race="", typeline=[""])
    c = transform(card).card
    assert c["race"] is None and c["typeline"] is None
