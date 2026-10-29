import os

from fastapi.testclient import TestClient

from ygosearch.config import get_settings
from ygosearch.ingest.load import load_cards


def make_app_client(monkeypatch, url):
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    from ygosearch.api.main import app

    return TestClient(app)


def test_health_and_card(db, sample_cards, monkeypatch):
    load_cards(db, sample_cards)
    db.commit()
    url = os.environ["TEST_DATABASE_URL"]
    with make_app_client(monkeypatch, url) as client:
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok" and r.json()["cards"] == 6

        card = client.get("/cards/1861629").json()
        assert card["name"] == "Decode Talker"
        assert card["link_markers"] == ["Bottom-Left", "Bottom-Right", "Top"]
        assert len(card["images"]) == 2

        assert client.get("/cards/1").status_code == 404
    get_settings.cache_clear()


def test_health_reports_db_down(monkeypatch):
    with make_app_client(monkeypatch, "postgresql://nobody@127.0.0.1:1/none") as client:
        assert client.get("/health").status_code == 503
    get_settings.cache_clear()


def test_search(db, sample_cards, monkeypatch):
    load_cards(db, sample_cards)
    db.commit()
    url = os.environ["TEST_DATABASE_URL"]
    with make_app_client(monkeypatch, url) as client:
        r = client.post("/search", json={"attributes": ["DARK"], "kinds": ["monster"]})
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 2
        assert [c["name"] for c in body["cards"]] == ["Decode Talker", "Odd-Eyes Pendulum Dragon"]
        assert body["cards"][0]["link_rating"] == 3 and body["cards"][0]["kind"] == "monster"

        paged = client.post("/search?limit=1&offset=1", json={"attributes": ["DARK"]}).json()
        assert paged["total"] == 2 and [c["name"] for c in paged["cards"]] == [
            "Odd-Eyes Pendulum Dragon"
        ]

        bad = client.post("/search", json={"atk_min": 3000, "atk_max": 100})
        assert bad.status_code == 422
    get_settings.cache_clear()
