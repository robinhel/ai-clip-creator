"""Spärrarna för Instagram Reels: inget postas som inte ska postas, inget postas två gånger, och ingen
hemlighet visas. Låtsas-Meta via httpx.MockTransport (instagram_fake.py), inga riktiga anrop."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, instagram, instagram_api
from campaign.cliplog import ClipLog

from .conftest import set_helper
from .instagram_fake import (
    ACCOUNTS,
    CAPTION,
    IG,
    KEYS,
    LINK,
    SHORT,
    TOKEN,
    FakeMeta,
    _clip,
    _connect,
    _later,
    _latest,
    _login,
    _posts,
    _send,
    install,
    make_client,
)


@pytest.fixture
def fake(monkeypatch) -> Iterator[FakeMeta]:
    fake = install(monkeypatch)
    yield fake
    assert fake.leaks() == []  # ingen token eller hemlighet i någon adress


@pytest.fixture
def client(settings, fake) -> TestClient:
    return make_client(settings)


# ---------- spärrar: inget postas som inte ska postas ----------


@pytest.mark.parametrize("case", [
    ("godkand", ["Caption is missing '#LaurenHamden'."], "The clip has problems"),
    ("underkand", ["The on-screen text is missing."], "Only approved clips"),
    ("renderad", [], "Only approved clips"),  # Robin har inte sagt ja
    ("nekad", [], "Only approved clips"),
])
def test_nothing_is_sent_when_the_rule_check_is_not_green(client, settings, fake, case) -> None:
    status, problems, message = case
    _connect(settings)
    response = _send(client, _clip(settings, status=status, problems=problems))
    assert response.status_code == 400
    assert message in response.json()["detail"]
    assert fake.requests == []  # inte ens kvoten läses


@pytest.mark.parametrize("change", [{"status": "renderad"}, {"problems": ["The clip has no sound."]}])
def test_the_client_itself_refuses_a_clip_that_is_not_ready(settings, fake, tmp_path, change) -> None:
    """Spärren finns också i klienten, så att en ny väg in inte kan gå förbi den."""
    settings.instagram_app_id, settings.instagram_app_secret = KEYS
    _connect(settings)
    path = tmp_path / "7.mp4"
    path.write_bytes(b"mp4")
    clip = {"id": 7, "status": "godkand", "problems": [], "caption": CAPTION, **change}

    with pytest.raises(instagram.InstagramError) as error:
        instagram.Instagram(settings).upload(clip, path)

    assert error.value.status == 400
    assert fake.requests == []


def test_a_changed_caption_must_still_follow_the_campaigns_rules(client, settings, fake) -> None:
    _connect(settings)
    response = _send(client, _clip(settings), caption="No way #fps")
    assert response.status_code == 400
    assert "Caption is missing 'twitch.tv/skiimasktimmy'" in response.json()["detail"]
    assert fake.requests == []


def test_a_changed_caption_is_the_text_that_is_posted(client, settings, fake) -> None:
    _connect(settings)
    caption = CAPTION.replace("No way", "He did not see that coming")
    assert _send(client, _clip(settings), caption=caption).status_code == 202
    assert json.loads(fake.calls("container")[0].content)["caption"] == caption


@pytest.mark.parametrize("case", [
    (" " + "x" * 2200, "at most 2200 characters"),
    (" " + " ".join(f"#tag{n}" for n in range(27)), "31 hashtags"),  # 4 i captionen och 27 till
    (" " + " ".join(f"@user{n}" for n in range(21)), "21 @ tags"),
])
def test_instagrams_limits_for_the_caption(settings, fake, tmp_path, case) -> None:
    extra, message = case
    settings.instagram_app_id, settings.instagram_app_secret = KEYS
    _connect(settings)
    path = tmp_path / "7.mp4"
    path.write_bytes(b"mp4")
    clip = {"id": 7, "status": "godkand", "problems": [], "caption": CAPTION + extra}

    with pytest.raises(instagram.InstagramError, match=message):
        instagram.Instagram(settings).upload(clip, path)

    assert fake.requests == []


def test_thirty_hashtags_and_twenty_tags_are_allowed() -> None:
    caption = " ".join([f"#tag{n}" for n in range(30)] + [f"@user{n}" for n in range(20)] + ["mail@example.com"])
    assert instagram.check_limits(caption) == caption


def test_a_full_quota_stops_before_the_container(client, settings, fake) -> None:
    _connect(settings)
    fake.quota = (50, 50)
    response = _send(client, _clip(settings))
    assert response.status_code == 429
    assert "used its 50 posts" in response.json()["detail"]
    assert fake.steps() == ["limit"]


def test_a_quota_that_cannot_be_read_does_not_stop_the_upload(client, settings, fake) -> None:
    _connect(settings)
    fake.down = {"limit"}
    assert _send(client, _clip(settings)).status_code == 202


def test_a_double_click_sends_the_clip_once(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    assert _send(client, clip_id).status_code == 202

    second = _send(client, clip_id)

    assert second.status_code == 409 and "just sent" in second.json()["detail"]
    assert fake.containers == 1


def test_a_clip_that_is_on_the_account_is_not_uploaded_again(client, settings, fake, monkeypatch) -> None:
    set_helper(settings, False)  # utan hjälpen sparas inget inlägg, så bara uppladdningstabellen kan stoppa
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    assert _latest(client, clip_id)["status"] == "published"
    _later(monkeypatch, 60 * 24)

    again = _send(client, clip_id)

    assert again.status_code == 409 and "already on that Instagram account" in again.json()["detail"]
    assert fake.containers == 1


def test_the_campaigns_limit_per_account_and_day_counts_instagram(client, settings, fake) -> None:
    _connect(settings)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with instagram.Instagram(settings)._db() as db:
        for clip_id in (901, 902, 903):
            db.execute("INSERT INTO instagram_uploads (clip_id, ig_user_id, status, created) VALUES (?,?,?,?)",
                       (clip_id, IG, "published", now))

    response = _send(client, _clip(settings))

    assert response.status_code == 400
    assert "already has 3 posts on Instagram" in response.json()["detail"]
    assert fake.requests == []


def test_two_connected_accounts_need_a_choice(client, settings, fake) -> None:
    _connect(settings)
    _connect(settings, "17841400000000002", "clipvault2")
    clip_id = _clip(settings)

    assert "Choose which Instagram account" in _send(client, clip_id).json()["detail"]
    assert _send(client, clip_id, ig_user_id="17841400000000002").status_code == 202
    assert fake.calls("container")[0].url.path == "/v27.0/17841400000000002/media"


def test_a_campaign_that_does_not_post_on_instagram_refuses(client, settings, fake) -> None:
    from .conftest import set_profile

    set_profile(settings, platforms=["tiktok"])
    _connect(settings)
    response = _send(client, _clip(settings))
    assert response.status_code == 400 and "does not post on Instagram" in response.json()["detail"]
    assert fake.requests == []


# ---------- fel från Meta ----------


def test_a_token_meta_does_not_accept_marks_the_account_for_a_new_login(client, settings, fake) -> None:
    _connect(settings)
    fake.errors = {"container": {"message": "Error validating access token", "type": "OAuthException", "code": 190}}

    response = _send(client, _clip(settings))

    assert response.status_code == 400
    assert response.json()["detail"] == "Sign in to Instagram again under Settings."
    assert "EAA" not in response.text
    assert client.get("/campaign/instagram/status").json()["accounts"][0]["needs_login"] is True


def test_a_refused_file_fails_the_upload_and_can_be_tried_again(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    fake.upload_answer = {"debug_info": {"retriable": False, "type": "ProcessingFailedError"}}

    response = _send(client, clip_id)

    assert response.status_code == 502 and "ProcessingFailedError" in response.json()["detail"]
    assert _latest(client, clip_id)["status"] == "failed"
    assert fake.calls("status") == []  # en misslyckad uppladdning frågas inte om och publiceras aldrig
    fake.upload_answer = {"success": True}
    assert _send(client, clip_id).status_code == 202


def test_no_network_gives_the_unreachable_message_and_saves_nothing(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    fake.down = {"container"}

    response = _send(client, clip_id)

    assert response.status_code == 502 and "did not answer" in response.json()["detail"]
    assert client.get(f"/campaign/clips/{clip_id}/instagram").json() is None


def test_an_upload_the_server_died_in_is_failed_after_ten_minutes(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    with instagram.Instagram(settings)._db() as db:
        db.execute("INSERT INTO instagram_uploads (clip_id, ig_user_id, container_id, status, created) "
                   "VALUES (?,?,?,?,?)", (clip_id, IG, "c1", "uploading",
                                          datetime.now(UTC).isoformat(timespec="seconds")))
    assert _latest(client, clip_id)["status"] == "uploading"
    _later(monkeypatch, 11)
    answer = _latest(client, clip_id)
    assert answer["status"] == "failed" and "aborted" in answer["error"]
    assert fake.requests == []


# ---------- flera konton, stängd sida och hemligheter ----------


def test_the_schedule_thread_posts_the_clip_when_robin_has_closed_the_page(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)

    instagram.Instagram(settings).follow()  # ingen fråga från webben

    assert len(fake.calls("publish")) == 1
    assert [post["url"] for post in _posts(settings, clip_id)] == [LINK]
    instagram.Instagram(settings).follow()
    assert len(fake.calls("publish")) == 1 and len(fake.calls("status")) == 1  # ett publicerat klipp följs inte


def test_follow_never_posts_a_clip_whose_window_has_passed(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    _later(monkeypatch, 60 * 12)  # servern var av i natt

    instagram.Instagram(settings).follow()

    assert fake.calls("publish") == []
    assert _latest(client, clip_id)["status"] == "failed"


def test_the_same_clip_to_two_accounts_is_posted_on_both(client, settings, fake) -> None:
    from .conftest import set_profile

    other = "17841400000000002"
    set_profile(settings, accounts={"instagram_reels": [IG, other]})
    _connect(settings)
    _connect(settings, other, "clipvault2")
    clip_id = _clip(settings)
    assert _send(client, clip_id, ig_user_id=IG).status_code == 202
    second = _send(client, clip_id, ig_user_id=other, caption=CAPTION.replace("No way", "Not again"))
    assert second.status_code == 202, second.text

    assert _latest(client, clip_id)["ig_user_id"] == other  # webben visar det senaste

    assert sorted(json.loads(r.content)["creation_id"] for r in fake.calls("publish")) == ["c1", "c2"]
    assert sorted(post["account"] for post in _posts(settings, clip_id)) == [IG, other]


def test_an_error_text_that_names_the_token_is_never_shown(client, settings, fake) -> None:
    _connect(settings)
    fake.errors = {"container": {"message": f"Unsupported request with token {TOKEN}", "code": 100}}

    response = _send(client, _clip(settings))

    assert response.status_code == 502
    assert "EAA" not in response.text and "error 100" in response.json()["detail"]


# ---------- fynden från granskningen ----------


@pytest.mark.parametrize("change", [{"status": "nekad"}, {"status": "renderad"},
                                    {"problems": ["The clip has no sound."]}])
def test_a_clip_that_is_rejected_or_changed_after_the_click_is_not_posted(client, settings, fake, change) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    log = ClipLog(settings.data_dir / "klipp.db")
    log.update(clip_id, **change)  # Robin nekar eller ändrar klippet medan Instagram arbetar

    instagram.Instagram(settings).follow()  # Instagram är klar med videon

    answer = _latest(client, clip_id)
    assert answer["status"] == "failed" and "changed or rejected" in answer["error"]
    assert fake.calls("publish") == [] and _posts(settings, clip_id) == []
    assert log.get(clip_id)["status"] == change.get("status", "godkand")  # klippet blir inte postad


def _waiting_row(settings, clip_id: int, created: str) -> None:
    with instagram.Instagram(settings)._db() as db:
        db.execute("INSERT INTO instagram_uploads (clip_id, ig_user_id, container_id, status, created) "
                   "VALUES (?,?,?,?,?)", (clip_id, IG, "c9", "processing", created))


def test_a_clip_that_no_longer_exists_is_not_posted(client, settings, fake) -> None:
    _connect(settings)
    _waiting_row(settings, 999, datetime.now(UTC).isoformat(timespec="seconds"))

    instagram.Instagram(settings).follow()

    assert fake.calls("publish") == []
    (row,) = instagram.Instagram(settings)._rows("clip_id = ?", 999)
    assert row["status"] == "failed" and "Nothing was posted" in row["error"]


def test_a_broken_row_does_not_stop_the_other_uploads(client, settings, fake) -> None:
    _connect(settings)
    _waiting_row(settings, 999, "inte en tid")
    clip_id = _clip(settings)
    _send(client, clip_id)

    instagram.Instagram(settings).follow()

    assert _latest(client, clip_id)["status"] == "published"


def test_a_file_error_that_names_the_token_is_never_shown(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    fake.upload_answer = {"debug_info": {"retriable": False, "type": f"Bad {TOKEN}"}}

    response = _send(client, clip_id)

    assert response.status_code == 502 and "EAA" not in response.text
    assert "EAA" not in (_latest(client, clip_id)["error"] or "")


def test_the_short_token_is_never_shown_when_the_exchange_fails(client, settings, fake, monkeypatch) -> None:
    answer = fake.answer

    def refuse_exchange(step: str, request: httpx.Request) -> dict | None:
        if step == "token" and b"fb_exchange_token" in request.content:
            return {"error": {"message": f"Invalid token {SHORT}", "code": 100}}
        return answer(step, request)

    monkeypatch.setattr(fake, "answer", refuse_exchange)

    location = _login(client)

    assert "instagram=fel" in location and "EAA" not in location
    assert not (settings.data_dir / ACCOUNTS).exists()


def test_an_id_from_meta_that_is_not_an_id_is_refused(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    monkeypatch.setattr(fake, "_container", lambda request: {"id": "../me/accounts"})

    response = _send(client, _clip(settings))

    assert response.status_code == 502
    assert fake.calls("upload") == []  # id:t sätts aldrig in i en adress


def test_a_login_that_takes_more_than_ten_minutes_is_refused(client, settings, fake, monkeypatch) -> None:
    state = parse_qs(urlparse(client.get("/campaign/instagram/connect").headers["location"]).query)["state"][0]
    late = instagram_api.monotonic() + 601
    monkeypatch.setattr(instagram_api, "monotonic", lambda: late)

    location = client.get("/campaign/instagram/callback/", params={"code": "c", "state": state}).headers["location"]

    assert "instagram=fel" in location and fake.requests == []
    assert not (settings.data_dir / ACCOUNTS).exists()


def test_connect_and_callback_only_work_from_this_computer(settings, fake) -> None:
    settings.instagram_app_id, settings.instagram_app_secret = KEYS
    app = FastAPI()
    app.include_router(instagram_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    other = TestClient(app, follow_redirects=False, client=("192.168.1.20", 50000))
    response = other.get("/campaign/instagram/connect")
    assert (response.status_code, response.json()["detail"]) == (
        403, "This can only be done from the computer where the server runs.")
    assert other.get("/campaign/instagram/callback/", params={"code": "c", "state": "s"}).status_code == 403
    assert fake.requests == []


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "localhost.evil.example"])
def test_connect_and_callback_refuse_another_host_name(client, fake, host) -> None:
    """DNS rebinding: en webbsida vars namn pekar på 127.0.0.1 når servern från den här datorn."""
    assert client.get("/campaign/instagram/connect", headers={"host": host}).status_code == 403
    response = client.get("/campaign/instagram/callback/", params={"code": "c", "state": "s"}, headers={"host": host})
    assert response.status_code == 403
    assert fake.requests == []


def test_post_routes_need_the_api_key(client, settings, fake, monkeypatch) -> None:
    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    _connect(settings)
    clip_id = _clip(settings)
    assert _send(client, clip_id).status_code == 401
    assert client.post(f"/campaign/instagram/accounts/{IG}/disconnect").status_code == 401
    assert client.get("/campaign/instagram/status").status_code == 200  # läser: ingen nyckel
    assert fake.requests == []
    response = client.post(f"/campaign/clips/{clip_id}/instagram", json={}, headers={"X-Api-Key": "nyckel"})
    assert response.status_code == 202


def test_the_schedule_refuses_a_platform_it_does_not_know(settings, fake) -> None:
    """Schemat känner YouTube, TikTok och Instagram (nya fas 3). Utan spärren skulle en annan plattform gå vidare
    som TikTok."""
    from campaign.schedule import Schedule, ScheduleError

    _connect(settings)
    clip_id = _clip(settings)
    with pytest.raises(ScheduleError, match="Only YouTube, TikTok and Instagram"):
        Schedule(settings).add(clip_id, "facebook", datetime.now(UTC) + timedelta(hours=1), IG, {})
    assert fake.requests == []


# ---------- fynden från omgranskningen ----------


@pytest.mark.parametrize("left", ["nekad", "renderad"])
def test_a_clip_that_left_approved_is_not_posted_when_robin_approves_it_again(client, settings, fake, left) -> None:
    """Robin nekar eller ändrar klippet efter klicket och godkänner det igen medan Instagram arbetar.
    Det gamla ja:et gäller inte längre: den gamla filen postas inte."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    log = ClipLog(settings.data_dir / "klipp.db")
    log.update(clip_id, status=left)
    log.update(clip_id, status="godkand")

    instagram.Instagram(settings).follow()

    answer = _latest(client, clip_id)
    assert answer["status"] == "failed" and "changed or rejected" in answer["error"]
    assert fake.calls("status") == [] and fake.calls("publish") == []  # raden följs inte ens
    assert _send(client, clip_id).status_code == 202  # ett nytt klick skickar den nya filen
    assert fake.containers == 2


def test_a_publish_that_is_on_its_way_is_not_marked_as_failed(client, settings, fake) -> None:
    """Publiceringen har redan gått iväg när Robin nekar klippet: raden får inte säga Nothing was posted.
    Den märks bara, så att appen inte försöker en gång till."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.lost = {"publish"}
    _latest(client, clip_id)

    ClipLog(settings.data_dir / "klipp.db").update(clip_id, status="nekad")

    (row,) = instagram.Instagram(settings)._rows("clip_id = ?", clip_id)
    assert (row["status"], row["error"], row["cancelled"]) == ("publishing", None, 1)


def test_a_post_whose_link_could_not_be_read_is_never_marked_as_failed(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.lost = {"permalink"}  # klippet är publicerat (media_id finns), men länken kom aldrig
    assert _latest(client, clip_id)["status"] == "processing"

    fake.lost, fake.statuses = set(), ["ERROR"]  # vad Instagram än säger om containern efteråt
    _later(monkeypatch, 1.1)
    answer = _latest(client, clip_id)

    assert (answer["status"], answer["permalink"]) == ("published", LINK)
    assert len(fake.calls("publish")) == 1 and len(_posts(settings, clip_id)) == 1


def test_a_post_without_a_verdict_counts_against_the_accounts_day(client, settings, fake, monkeypatch) -> None:
    """Efter en timme utan besked kan klippet ligga uppe. Det räknas därför som ett inlägg på kontot."""
    from campaign.schedule import Schedule

    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.lost = {"publish"}
    _latest(client, clip_id)
    _later(monkeypatch, 61)
    assert _latest(client, clip_id)["status"] == "failed"

    start = (datetime.now(UTC) - timedelta(hours=1)).isoformat(timespec="seconds")
    end = (datetime.now(UTC) + timedelta(hours=1)).isoformat(timespec="seconds")
    assert len(Schedule(settings)._post_times("instagram", IG, start, end)) == 1


def test_a_call_that_never_reached_instagram_gives_up_when_the_window_has_passed(client, settings, fake,
                                                                                 monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.down = {"publish"}
    _latest(client, clip_id)
    fake.down = set()
    _later(monkeypatch, 11)

    answer = _latest(client, clip_id)

    assert answer["status"] == "failed" and "Nothing was posted" in answer["error"]  # säkert: inget gick iväg
    assert len(fake.calls("publish")) == 1 and _posts(settings, clip_id) == []


# ---------- en tabell från en äldre version ----------

OLD_TABLE = """CREATE TABLE instagram_uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clip_id INTEGER, ig_user_id TEXT, container_id TEXT,
    media_id TEXT, permalink TEXT, status TEXT, error TEXT, caption TEXT, created TEXT, checked TEXT)"""


@pytest.mark.parametrize("server_first", [False, True], ids=["terminal", "server"])
def test_a_clip_can_be_rejected_with_a_table_from_before_the_cancelled_mark(settings, fake, server_first) -> None:
    """En äldre tabell saknar kolumnen cancelled. Att neka ett klipp ska gå ändå, också från terminalen
    (python -m campaign approve) innan servern har gått ett varv."""
    clip_id = _clip(settings)
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute(OLD_TABLE)
        db.execute("INSERT INTO instagram_uploads (clip_id, ig_user_id, container_id, status, created) "
                   "VALUES (?,?,?,?,?)", (clip_id, IG, "c1", "publishing", datetime.now(UTC).isoformat()))
    if server_first:
        instagram.Instagram(settings).follow()  # schemats tråd går ett varv och lägger till kolumnen
        with sqlite3.connect(settings.data_dir / "klipp.db") as db:  # gamla rader är inte märkta
            assert db.execute("SELECT cancelled FROM instagram_uploads").fetchall() == [(0,)]

    log = ClipLog(settings.data_dir / "klipp.db")
    log.update(clip_id, status="nekad")

    (row,) = instagram.Instagram(settings)._rows("clip_id = ?", clip_id)
    assert log.get(clip_id)["status"] == "nekad" and (row["status"], row["cancelled"]) == ("publishing", 1)
