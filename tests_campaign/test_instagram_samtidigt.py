"""Instagram Reels när två saker händer samtidigt: flera statusfrågor, flera klick, och ett klipp som Robin
nekar medan ett anrop är ute hos Meta. Låtsas-Meta via httpx.MockTransport (instagram_fake.py), inga riktiga anrop."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from campaign import editor, instagram, schedule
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


def _together(*jobs: Callable[[], object]) -> list:
    """Kör jobben i samma ögonblick, ett per tråd. Svaret är varje jobbs resultat, eller felet det gav."""
    start = threading.Barrier(len(jobs))

    def run(job: Callable[[], object]) -> object:
        start.wait()
        try:
            return job()
        except Exception as error:
            return error

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(run, jobs))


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


def test_another_clip_that_is_rejected_does_not_stop_the_publish(client, settings, fake, monkeypatch) -> None:
    """Publiceringen når aldrig Meta, och under försöket nekar Robin ett annat klipp. Det här klippet är
    fortfarande godkänt, så nästa försök postar det."""
    _connect(settings)
    clip_id, other = _clip(settings), _clip(settings)
    _send(client, clip_id)
    log = ClipLog(settings.data_dir / "klipp.db")
    fake.down, fake.during = {"publish"}, {"publish": lambda: log.update(other, status="nekad")}
    _latest(client, clip_id)

    fake.down, fake.during = set(), {}
    _later(monkeypatch, 1.1)
    assert _latest(client, clip_id)["status"] == "published" and len(_posts(settings, clip_id)) == 1


def test_an_upload_that_was_given_up_during_the_file_upload_says_so(client, settings, fake, monkeypatch) -> None:
    """Filuppladdningen tar över tio minuter, och under tiden frågar webben efter läget. Raden är då
    avbruten, och klicket svarar med just det felet, inte med att klippet är nekat."""
    _connect(settings)
    clip_id = _clip(settings)

    def ask_much_later() -> None:
        _later(monkeypatch, 11)
        instagram.Instagram(settings).latest(clip_id)

    fake.during = {"upload": ask_much_later}

    response = _send(client, clip_id)

    assert response.status_code == 409 and "The upload was aborted" in response.json()["detail"]


def test_a_clip_that_left_approved_while_the_status_question_was_out_is_not_posted(client, settings, fake) -> None:
    """Appen har läst raden som väntande och frågar Instagram. Under frågan nekar Robin klippet och godkänner
    det igen. Klippet är alltså godkänt när svaret FINISHED kommer, men raden är avbruten."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.during = {"status": _leaves_and_returns(settings, clip_id)}

    answer = _latest(client, clip_id)

    assert answer["status"] == "failed" and "changed or rejected" in answer["error"]
    assert len(fake.calls("status")) == 1 and fake.calls("publish") == [] and _posts(settings, clip_id) == []


def test_a_clip_that_is_rejected_during_the_file_upload_is_not_posted(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    log = ClipLog(settings.data_dir / "klipp.db")
    fake.during = {"upload": lambda: log.update(clip_id, status="nekad")}

    response = _send(client, clip_id)

    assert response.status_code == 409 and "changed or rejected" in response.json()["detail"]
    assert _row(settings, clip_id)["status"] == "failed"
    fake.during = {}
    log.update(clip_id, status="godkand")
    _later(monkeypatch, 1.1)
    instagram.Instagram(settings).follow()
    assert fake.calls("status") == [] and fake.calls("publish") == []  # den gamla filen postas aldrig


def test_eight_status_questions_at_once_publish_the_clip_once(client, settings, fake) -> None:
    """Webben och schemats tråd frågar samtidigt, och Meta svarar långsamt."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.during = {step: lambda: time.sleep(0.05) for step in ("status", "publish", "permalink")}

    results = _together(*[lambda: instagram.Instagram(settings).latest(clip_id),
                          lambda: instagram.Instagram(settings).follow()] * 4)

    assert [result for result in results if isinstance(result, Exception)] == []
    assert len(fake.calls("status")) == 1 and len(fake.calls("publish")) == 1
    assert _row(settings, clip_id)["status"] == "published" and len(_posts(settings, clip_id)) == 1


def test_six_clicks_at_once_send_the_clip_once(client, settings, fake) -> None:
    _connect(settings)
    clip = ClipLog(settings.data_dir / "klipp.db").get(_clip(settings))
    fake.during = {"container": lambda: time.sleep(0.05)}

    results = _together(*[lambda: instagram.Instagram(settings).upload(clip, Path(clip["file"]))] * 6)

    refused = [result for result in results if isinstance(result, Exception)]
    assert fake.containers == 1 and len(fake.calls("upload")) == 1
    assert len(refused) == 5 and all(isinstance(e, instagram.InstagramError) and e.status == 409 for e in refused)


def test_a_server_error_on_the_publish_is_never_followed_by_a_second_publish(client, settings, fake,
                                                                             monkeypatch) -> None:
    """HTTP 500 på media_publish: okänt om klippet blev postat. Raden står kvar och ett nytt klick nekas."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.broken = {"publish"}
    _latest(client, clip_id)
    fake.broken = set()

    assert _row(settings, clip_id)["status"] == "publishing"
    response = _send(client, clip_id)
    assert response.status_code == 409 and "Look at the profile" in response.json()["detail"]
    _later(monkeypatch, 1.1)
    _latest(client, clip_id)  # Instagram säger fortfarande FINISHED: appen publicerar inte en gång till
    assert fake.containers == 1 and len(fake.calls("publish")) == 1


# ---------- väntan: redigering, schemats tråd och frågorna till Instagram ----------


def test_nothing_is_sent_while_a_clip_is_being_edited(client, settings, fake) -> None:
    """Filen kan bytas mitt i uppladdningen."""
    _connect(settings)
    clip_id = _clip(settings)
    assert editor.lock.acquire(blocking=False)
    try:
        response = _send(client, clip_id)
    finally:
        editor.lock.release()

    assert response.status_code == 409 and "being edited" in response.json()["detail"]
    assert fake.requests == []


def test_the_schedule_thread_takes_a_step_for_instagram_every_round(client, settings, fake, monkeypatch) -> None:
    class Stop(Exception):
        """Trådens första sömn: ett varv är klart."""

    def stop(seconds: float) -> None:
        raise Stop

    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    monkeypatch.setattr(schedule.time, "sleep", stop)

    with pytest.raises(Stop):
        schedule._loop(settings)

    assert _row(settings, clip_id)["status"] == "published" and len(_posts(settings, clip_id)) == 1


def test_instagram_is_asked_once_a_minute_also_when_it_does_not_answer(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.down = {"status"}

    assert [_latest(client, clip_id)["status"] for _ in range(3)] == ["processing"] * 3
    assert len(fake.calls("status")) == 1
    _later(monkeypatch, 1.1)
    _latest(client, clip_id)
    assert len(fake.calls("status")) == 2


def test_a_post_whose_link_never_came_is_published_after_an_hour(client, settings, fake, monkeypatch) -> None:
    """Publiceringen gick fram (inläggets id finns), men länken går inte att hämta. Klippet ligger uppe, så
    raden får aldrig bli okänd eller misslyckad, och inget publiceras en gång till."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.lost = {"permalink"}
    assert _latest(client, clip_id)["status"] == "processing"
    _later(monkeypatch, 61)

    answer = _latest(client, clip_id)

    assert (answer["status"], answer["media_id"], answer["permalink"]) == ("published", "m1", None)
    assert len(fake.calls("publish")) == 1
    assert _send(client, clip_id).status_code == 409  # klippet ligger redan på kontot
