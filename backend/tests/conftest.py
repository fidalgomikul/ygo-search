import copy
import json
import os
from pathlib import Path

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from ygosearch.config import Settings
from ygosearch.migrate import migrate

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def sample_cards() -> list[dict]:
    return json.loads((FIXTURES / "cardinfo_sample.json").read_text())["data"]


@pytest.fixture
def db():
    """A clean, migrated database. Set TEST_DATABASE_URL to run DB tests.

    WARNING: the target database's public schema is wiped on every test.
    """
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    with psycopg.connect(url, row_factory=dict_row) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
        conn.commit()
        migrate(conn)
        yield conn


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(database_url="unused", data_dir=tmp_path / "data")


class FakeApi:
    """Stands in for db.ygoprodeck.com and images.ygoprodeck.com."""

    def __init__(self, cards: list[dict], version: str = "100.1") -> None:
        self.cards = copy.deepcopy(cards)
        self.version = version
        self.calls: list[str] = []
        self.fail_next = 0  # return 500 for the next N requests

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        if self.fail_next:
            self.fail_next -= 1
            return httpx.Response(500, text="boom")
        path = request.url.path
        if path.endswith("/checkDBVer.php"):
            return httpx.Response(
                200, json=[{"database_version": self.version, "last_update": "2026-10-27 10:00:00"}]
            )
        if path.endswith("/cardinfo.php"):
            assert request.url.params.get("misc") == "yes"
            return httpx.Response(200, json={"data": self.cards})
        if path.endswith(".jpg"):
            return httpx.Response(200, content=b"\xff\xd8fake-jpeg")
        return httpx.Response(404)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


@pytest.fixture
def fake_api(sample_cards) -> FakeApi:
    return FakeApi(sample_cards)


def no_sleep(_seconds: float) -> None:
    pass
