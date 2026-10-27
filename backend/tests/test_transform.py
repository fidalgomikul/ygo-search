import copy
from datetime import date

from ygosearch.ingest import transform as transform_module
from ygosearch.ingest.transform import content_hash, split_pendulum, transform


def by_name(cards, name):
    return next(c for c in cards if c["name"] == name)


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
    assert c["tcg_date"] == date(2016, 11, 3) and c["has_effect"] is True
    assert rows.formats == ["Master Duel", "OCG", "TCG"]
    assert rows.link_markers == [] and rows.banlist == []


def test_link_monster_has_no_def_or_level(sample_cards):
    rows = transform(by_name(sample_cards, "Decode Talker"))
    assert rows.card["def"] is None and rows.card["level"] is None
    assert rows.card["linkval"] == 3
    assert rows.link_markers == ["Bottom-Left", "Bottom-Right", "Top"]


def test_alt_art_images_one_default(sample_cards):
    rows = transform(by_name(sample_cards, "Decode Talker"))
    assert [(i["image_id"], i["is_default"]) for i in rows.images] == [
        (1861629, True),
        (1861630, False),
    ]


def test_pendulum_split_from_desc_markers(sample_cards):
    rows = transform(by_name(sample_cards, "Odd-Eyes Pendulum Dragon"))
    assert rows.card["pendulum_text"].startswith("You can reduce the battle damage")
    assert rows.card["pendulum_text"].endswith("once per turn.")
    assert rows.card["monster_text"].startswith("If this card battles")
    assert "----" not in rows.card["monster_text"] + rows.card["pendulum_text"]
    assert rows.card["scale"] == 4


def test_pendulum_split_prefers_api_fields():
    raw = {
        "frameType": "effect_pendulum",
        "desc": "ignored",
        "pend_desc": " P ",
        "monster_desc": "M",
    }
    assert split_pendulum(raw) == ("M", "P")


def test_non_pendulum_has_no_split(sample_cards):
    assert split_pendulum(by_name(sample_cards, "Mirror Force")) == (None, None)


def test_banlist_and_duplicate_sets(sample_cards):
    rows = transform(by_name(sample_cards, "Pot of Greed"))
    assert sorted(rows.banlist) == [("goat", "Limited"), ("ocg", "Banned"), ("tcg", "Banned")]
    # same set code + rarity listed twice with different prices -> one row
    assert rows.sets == [("LOB-119", "Legend of Blue Eyes White Dragon", "Rare")]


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


def test_missing_optional_fields():
    rows = transform({"id": "123", "name": "Token", "frameType": "token", "type": "Token"})
    assert rows.card["id"] == 123 and rows.card["description"] == ""
    assert rows.images == [] and rows.formats == [] and rows.card["tcg_date"] is None


def test_hash_changes_with_transform_version(sample_cards, monkeypatch):
    card = by_name(sample_cards, "Mirror Force")
    before = content_hash(card)
    monkeypatch.setattr(
        transform_module, "TRANSFORM_VERSION", transform_module.TRANSFORM_VERSION + 1
    )
    assert content_hash(card) != before


def test_empty_strings_become_null():
    # Seen in the real dump for unfinished entries (e.g. "Ilios the Black Sun Dragon").
    rows = transform(
        {
            "id": 1,
            "name": "X",
            "frameType": "effect",
            "race": "",
            "typeline": [""],
            "archetype": " ",
        }
    )
    c = rows.card
    assert c["race"] is None and c["typeline"] is None and c["archetype"] is None
