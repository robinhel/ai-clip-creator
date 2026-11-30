"""Instagram Reels när två saker händer samtidigt: flera statusfrågor, flera klick, och ett klipp som Robin
nekar medan ett anrop är ute hos Meta. Låtsas-Meta via httpx.MockTransport (instagram_fake.py), inga riktiga anrop."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from campaign import instagram
from campaign.cliplog import ClipLog

from .instagram_fake import FakeMeta, _clip, _connect, _later, _latest, _posts, _send, install, make_client


@pytest.fixture
def fake(monkeypatch) -> Iterator[FakeMeta]:
    fake = install(monkeypatch)
    yield fake
    assert fake.leaks() == []  # ingen token eller hemlighet i någon adress


@pytest.fixture
def client(settings, fake) -> TestClient:
    return make_client(settings)


def _row(settings, clip_id: int) -> dict:
    (row,) = instagram.Instagram(settings)._rows("clip_id = ?", clip_id)
    return row


def _leaves_and_returns(settings, clip_id: int):
    """Robin nekar klippet och godkänner det igen."""
    log = ClipLog(settings.data_dir / "klipp.db")

    def change() -> None:
        log.update(clip_id, status="nekad")
        log.update(clip_id, status="godkand")

    return change


def test_a_clip_that_left_approved_during_a_publish_that_never_went_out_is_not_posted(client, settings, fake,
                                                                                      monkeypatch) -> None:
    """Publiceringen når aldrig Meta, och under försöket nekar Robin klippet och godkänner det igen.
    Det gamla ja:et gäller inte längre, så appen försöker inte en gång till."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.down, fake.during = {"publish"}, {"publish": _leaves_and_returns(settings, clip_id)}
    _latest(client, clip_id)

    fake.down, fake.during = set(), {}
    row = _row(settings, clip_id)
    assert row["status"] == "failed" and "changed or rejected" in row["error"]
    _later(monkeypatch, 1.1)  # nästa fråga till Instagram får gå
    instagram.Instagram(settings).follow()
    assert len(fake.calls("publish")) == 1 and _posts(settings, clip_id) == []  # bara försöket som aldrig gick fram
