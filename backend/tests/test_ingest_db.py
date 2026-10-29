"""End-to-end ingestion against a real Postgres (needs TEST_DATABASE_URL)."""

import copy

import pytest

from tests.conftest import no_sleep
from ygosearch.ingest.client import ImageDownloader, YgoProDeckClient
from ygosearch.ingest.images import download_images
from ygosearch.ingest.load import TruncatedDumpError, load_cards
from ygosearch.ingest.snapshots import list_snapshots, read_snapshot
from ygosearch.ingest.sync import sync
from ygosearch.migrate import migrate


def count(db, table):
    return db.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_migrations_are_idempotent(db):
    assert migrate(db) == []


def test_load_then_reload_is_noop(db, sample_cards):
    s1 = load_cards(db, sample_cards)
    assert (s1.inserted, s1.updated, s1.deleted) == (6, 0, 0)
    assert count(db, "cards") == 6
    assert count(db, "card_images") == 9  # alt arts: Decode Talker 2, Odd-Eyes 3
    assert count(db, "card_link_markers") == 3
    assert count(db, "card_banlist") == 4  # Pot of Greed in 3 lists, Mirror Force in GOAT

    s2 = load_cards(db, sample_cards)
    assert (s2.inserted, s2.updated, s2.unchanged) == (0, 0, 6)


def test_price_change_is_not_an_update(db, sample_cards):
    load_cards(db, sample_cards)
    cards = copy.deepcopy(sample_cards)
    cards[0]["card_prices"][0]["tcgplayer_price"] = "50.00"
    assert load_cards(db, cards).updated == 0


def test_errata_updates_card_and_children(db, sample_cards):
    load_cards(db, sample_cards)
    cards = copy.deepcopy(sample_cards)
    talker = next(c for c in cards if c["name"] == "Decode Talker")
    talker["desc"] += " Errata."
    talker["linkmarkers"] = ["Top"]
    talker["card_images"] = talker["card_images"][:1]
    stats = load_cards(db, cards)
    assert (stats.updated, stats.unchanged) == (1, 5)
    row = db.execute("SELECT description FROM cards WHERE id = 1861629").fetchone()
    assert row["description"].endswith("Errata.")
    assert count(db, "card_link_markers") == 1
    assert count(db, "card_images") == 8


def test_removed_card_is_deleted(db, sample_cards):
    load_cards(db, sample_cards)
    stats = load_cards(db, sample_cards[:-1], min_dump_ratio=0.5)
    assert stats.deleted == 1 and count(db, "cards") == 5


def test_truncated_dump_is_refused(db, sample_cards):
    load_cards(db, sample_cards)
    with pytest.raises(TruncatedDumpError):
        load_cards(db, sample_cards[:2])
    assert count(db, "cards") == 6  # nothing changed


def test_sync_only_fetches_on_new_version(db, fake_api, settings):
    with YgoProDeckClient(
        "https://db.test/api/v7", transport=fake_api.transport, sleep=no_sleep
    ) as c:
        r1 = sync(db, c, settings)
        assert r1.changed and r1.stats.inserted == 6
        assert len(list_snapshots(settings.raw_dir)) == 1
        assert len(read_snapshot(r1.snapshot)) == 6

        fake_api.calls.clear()
        r2 = sync(db, c, settings)
        assert not r2.changed
        assert fake_api.calls == ["/api/v7/checkDBVer.php"]  # one cheap call only

        fake_api.version = "100.2"
        r3 = sync(db, c, settings)
        assert r3.changed and r3.stats.unchanged == 6

    state = db.execute("SELECT db_version FROM sync_state").fetchone()
    assert state["db_version"] == "100.2"


def test_images_download_once(db, sample_cards, fake_api, settings):
    load_cards(db, sample_cards)
    with ImageDownloader(transport=fake_api.transport, sleep=no_sleep) as dl:
        s1 = download_images(db, dl, settings.images_dir, settings.data_dir, size="small", limit=3)
        assert s1.downloaded == 3
        s2 = download_images(db, dl, settings.images_dir, settings.data_dir, size="small")
        assert s2.downloaded == 6
        s3 = download_images(db, dl, settings.images_dir, settings.data_dir, size="small")
        assert s3.downloaded == 0
    paths = [r["local_small"] for r in db.execute("SELECT local_small FROM card_images")]
    assert all(p.startswith("images/small/") for p in paths)
    assert (settings.data_dir / paths[0]).read_bytes().startswith(b"\xff\xd8")
