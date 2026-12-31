"""Andras vinnare: en förebild från en annan streamer blir en sökning i kampanjens VOD. Förebildens transkript och
varför hämtas en gång och sparas. Låtsas-Claude, låtsas-nedladdning och låtsas-whisper; inga riktiga anrop."""

from __future__ import annotations

import json
import sqlite3

import pytest

from campaign import chat, locate, viral
from campaign.budget import BudgetExceeded
from campaign.scout import Scout

from .conftest import set_profile
from .test_api import client  # noqa: F401  (fixture)
from .test_chatt import _hit, chatapp  # noqa: F401  (fixture)

TIKTOK = "https://www.tiktok.com/@annan/video/7713339664442166535"
CDN = "https://cdn.contentrewards.com/downloaded-videos/abc.mp4"
OWN_CR = "https://contentrewards.com/c/campaigns/egen"
WHY = {"why": "Han skriker när fienden hoppar fram."}


def _general(settings, *clips: dict) -> None:
    folder = settings.data_dir / "viral"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "_general.json").write_text(json.dumps(list(clips)), encoding="utf-8")


def _clip(url: str, views: int, campaign: str, video_url: str | None = None, title: str = "Klipp") -> dict:
    return {"id": url, "url": url, "video_url": video_url, "title": title, "views": views, "campaign": campaign,
            "source": "content_rewards", "creator": "klipparen"}


@pytest.fixture
def fetched(monkeypatch):
    """Nedladdningarna och whisper fejkade. Listan säger vad som hämtades och hur."""
    got: list[tuple[str, str]] = []

    def cdn(url, file):
        got.append(("cdn", url))
        file.write_bytes(b"video")

    def ytdlp(url, folder):
        got.append(("ytdlp", url))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "video.mp4").write_bytes(b"video")
        return [{"url": url, "title": "TikTok-klippet", "views": 50000, "file": "video.mp4", "dir": folder}]

    monkeypatch.setattr(viral, "_download_cdn", cdn)
    monkeypatch.setattr(viral, "_ytdlp", ytdlp)
    monkeypatch.setattr(locate, "try_words", lambda clip: [
        {"word": w, "start": i * 0.5, "end": i * 0.5 + 0.4} for i, w in enumerate("oh no he jumped out".split())])
    return got


def _vod_b_hit() -> dict:
    return _hit(vod="vodB", start_quote="Dwarf shamans are", end_quote="up to totems", start_s=0.0, end_s=10.0,
                title="Totems for everyone", grade=7)


def test_a_link_in_the_chat_becomes_a_model_and_gives_hits_with_grade_and_model_url(
        client, chatapp, fetched, settings) -> None:  # noqa: F811
    chatapp.script.answers += [WHY, {"hits": [_vod_b_hit()]}]
    data = client.post("/campaign/profiles/skiimasktimmy/chats",
                       json={"message": f"hitta något som {TIKTOK}"}).json()
    assert fetched == [("ytdlp", TIKTOK)]
    why_call, search_call = chatapp.script.calls  # ingen tolkning: förebilden går direkt till sökningen
    assert why_call["model"] == settings.review_model and "oh no he jumped out" in str(why_call["messages"])
    asked = search_call["messages"][0]["content"]
    assert "model" in asked.lower() and "oh no he jumped out" in asked and WHY["why"] in asked
    (hit,) = data["hits"]
    assert (hit["grade"], hit["model_url"], hit["vod_id"]) == (7, TIKTOK, "vodB")


def test_the_model_is_fetched_once_and_cached(client, chatapp, fetched, settings) -> None:  # noqa: F811
    chatapp.script.answers += [WHY, {"hits": []}, {"hits": [_vod_b_hit()]}]
    client.post("/campaign/profiles/skiimasktimmy/chats", json={"message": TIKTOK})
    data = client.post("/campaign/profiles/skiimasktimmy/chats", json={"model_url": TIKTOK}).json()
    assert len(fetched) == 1 and len(chatapp.script.calls) == 3  # varför en gång, två sökningar
    assert data["hits"][0]["model_url"] == TIKTOK
    (cached,) = (settings.data_dir / "viral" / "models").glob("*.json")
    saved = json.loads(cached.read_text(encoding="utf-8"))
    assert saved["url"] == TIKTOK and saved["why"] == WHY["why"] and "jumped" in saved["transcript"]


def test_a_winner_in_the_general_list_is_fetched_from_its_video_url(
        client, chatapp, fetched, settings) -> None:  # noqa: F811
    _general(settings, _clip(TIKTOK, 90000, "annan/kampanj", video_url=CDN, title="Fienden hoppar fram"))
    chatapp.script.answers += [WHY, {"hits": []}]
    response = client.post("/campaign/profiles/skiimasktimmy/chats", json={"model_url": TIKTOK})
    assert response.status_code == 201 and fetched == [("cdn", CDN)]
    assert "Fienden hoppar fram" in str(chatapp.script.calls[0]["messages"])


def test_an_expensive_model_search_asks_first(client, chatapp, fetched, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(chat, "CONFIRM_USD", 0.0)
    chatapp.script.answers += [WHY]
    data = client.post("/campaign/profiles/skiimasktimmy/chats", json={"model_url": TIKTOK}).json()
    assert data["messages"][-1]["confirm"]["cost_usd"] > 0 and data["hits"] == []
    assert len(chatapp.script.calls) == 1  # bara varför, ingen sökning än
    chatapp.script.answers.append({"hits": [_vod_b_hit()]})
    data = client.post(f"/campaign/chats/{data['id']}/messages", json={"confirm": True}).json()
    assert data["hits"][0]["model_url"] == TIKTOK and "oh no" in chatapp.script.calls[1]["messages"][0]["content"]


def test_a_link_to_another_host_gives_400_and_asks_nothing(client, chatapp, fetched) -> None:  # noqa: F811
    response = client.post("/campaign/profiles/skiimasktimmy/chats", json={"model_url": "http://localhost:8000/x"})
    assert response.status_code == 400 and fetched == [] and chatapp.script.calls == []


def test_a_model_without_words_gives_400_and_caches_nothing(  # noqa: F811
        client, chatapp, fetched, settings, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(locate, "try_words", lambda clip: [])
    response = client.post("/campaign/profiles/skiimasktimmy/chats", json={"model_url": TIKTOK})
    assert response.status_code == 400 and chatapp.script.calls == []
    assert not list((settings.data_dir / "viral").glob("models/*.json"))


def test_a_model_that_the_budget_stops_gives_402_and_caches_nothing(  # noqa: F811
        client, chatapp, fetched, settings, monkeypatch) -> None:  # noqa: F811
    def spent(clip):
        raise BudgetExceeded("The daily cap is reached.")

    monkeypatch.setattr(locate, "try_words", spent)
    response = client.post("/campaign/profiles/skiimasktimmy/chats", json={"model_url": TIKTOK})
    assert response.status_code == 402 and "daily cap" in response.json()["detail"]
    assert chatapp.script.calls == [] and not list((settings.data_dir / "viral").glob("models/*.json"))


def test_an_old_chat_hits_table_gets_the_model_url_column(settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    path = settings.data_dir / "klipp.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE chat_hits (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, vod_id TEXT, "
                   "start_s REAL, end_s REAL, title TEXT, reason TEXT, grade INTEGER, quote TEXT, status TEXT, "
                   "clip_id INTEGER, problem TEXT)")
    chat.Chats(path)
    with sqlite3.connect(path) as db:
        assert "model_url" in {row[1] for row in db.execute("PRAGMA table_info(chat_hits)")}


def test_winners_are_other_campaigns_clips_most_views_first(client, settings) -> None:  # noqa: F811
    set_profile(settings, links={"content_rewards": OWN_CR})
    Scout(settings)  # tabellen
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute("INSERT INTO scout_campaigns (ref, data, first_seen, updated) VALUES ('egen/kampanj', ?, '', '')",
                   (json.dumps({"cr_url": OWN_CR}),))
    _general(settings, _clip("https://t/1", 20000, "annan/a"), _clip("https://t/2", 90000, "annan/b", video_url=CDN),
             _clip("https://t/3", 99999, "egen/kampanj"))
    winners = client.get("/campaign/profiles/skiimasktimmy/winners").json()
    assert [w["url"] for w in winners] == ["https://t/2", "https://t/1"]
    assert winners[0] == {"url": "https://t/2", "video_url": CDN, "title": "Klipp", "views": 90000,
                          "campaign": "annan/b"}


def test_winners_without_a_general_list_is_empty_and_unknown_campaign_404(client, settings) -> None:  # noqa: F811
    assert client.get("/campaign/profiles/skiimasktimmy/winners").json() == []
    assert client.get("/campaign/profiles/finnsinte/winners").status_code == 404


# ---------- fixrunda 1 ----------


def test_winners_leave_out_own_clips_with_a_slash_and_skip_broken_rows(client, settings) -> None:  # noqa: F811  F8
    set_profile(settings, links={"content_rewards": OWN_CR})
    Scout(settings)
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        for ref, data in (("egen/kampanj", json.dumps({"cr_url": OWN_CR + "/"})), ("trasig", "{inte json"),
                          ("lista", "[]")):
            db.execute("INSERT INTO scout_campaigns (ref, data, first_seen, updated) VALUES (?, ?, '', '')",
                       (ref, data))
    _general(settings, _clip("https://t/1", 20000, "annan/a"), _clip("https://t/3", 99999, "egen/kampanj"))
    winners = client.get("/campaign/profiles/skiimasktimmy/winners").json()
    assert [w["url"] for w in winners] == ["https://t/1"]


def test_winners_gives_at_most_ten(client, settings) -> None:  # noqa: F811  F15
    _general(settings, *(_clip(f"https://t/{n}", 1000 + n, "annan/a") for n in range(12)))
    assert len(client.get("/campaign/profiles/skiimasktimmy/winners").json()) == 10


def test_winners_show_a_clip_in_two_campaigns_once_with_the_most_views(client, settings) -> None:  # noqa: F811
    _general(settings, _clip("https://t/11", 5000, "annan/a"), _clip("https://t/11", 9000, "annan/b"),
             *(_clip(f"https://t/{n}", 1000 + n, "annan/a") for n in range(11)))
    winners = client.get("/campaign/profiles/skiimasktimmy/winners").json()
    assert [w["url"] for w in winners] == [f"https://t/{n}" for n in range(11, 1, -1)]
    assert (winners[0]["views"], winners[0]["campaign"]) == (9000, "annan/b")


def test_the_model_url_goes_before_a_link_in_the_message(client, chatapp, fetched) -> None:  # noqa: F811  F11
    chatapp.script.answers += [WHY, {"hits": []}]
    response = client.post("/campaign/profiles/skiimasktimmy/chats",
                           json={"message": "som https://www.tiktok.com/@x/video/1", "model_url": TIKTOK})
    assert response.status_code == 201 and fetched == [("ytdlp", TIKTOK)]


def test_a_broken_model_cache_is_made_again(client, chatapp, fetched, settings) -> None:  # noqa: F811  F12
    import hashlib

    folder = settings.data_dir / "viral" / "models"
    folder.mkdir(parents=True)
    (folder / f"{hashlib.sha1(TIKTOK.encode()).hexdigest()[:16]}.json").write_text("{trasig", encoding="utf-8")
    chatapp.script.answers += [WHY, {"hits": []}]
    response = client.post("/campaign/profiles/skiimasktimmy/chats", json={"model_url": TIKTOK})
    assert response.status_code == 201 and fetched == [("ytdlp", TIKTOK)]
