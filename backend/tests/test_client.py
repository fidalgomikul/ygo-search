import pytest

from tests.conftest import no_sleep
from ygosearch.ingest.client import RateLimiter, YgoApiError, YgoProDeckClient


def make_client(fake_api, **kw):
    return YgoProDeckClient(
        "https://db.test/api/v7", transport=fake_api.transport, sleep=no_sleep, **kw
    )


def test_db_version(fake_api):
    with make_client(fake_api) as c:
        v = c.db_version()
    assert v.database_version == "100.1" and v.last_update.startswith("2026")


def test_full_dump_returns_bytes(fake_api):
    with make_client(fake_api) as c:
        content = c.all_cards_raw()
    assert b"Tornado Dragon" in content


def test_retries_transient_errors(fake_api):
    fake_api.fail_next = 2
    with make_client(fake_api) as c:
        assert c.db_version().database_version == "100.1"
    assert len(fake_api.calls) == 3


def test_gives_up_after_max_retries(fake_api):
    fake_api.fail_next = 10
    with make_client(fake_api, max_retries=2) as c, pytest.raises(YgoApiError):
        c.db_version()
    assert len(fake_api.calls) == 3


def test_rate_limiter_spaces_calls():
    t = [0.0]
    slept = []

    def clock():
        return t[0]

    def sleep(s):
        slept.append(round(s, 3))
        t[0] += s

    rl = RateLimiter(4, clock=clock, sleep=sleep)  # 0.25 s apart
    for _ in range(3):
        rl.wait()
    assert slept == [0.25, 0.25]
