"""Guiden för nya kampanjer: ett utkast till formuläret ur scoutens sparade kampanjer. Inga nätverksanrop."""

from __future__ import annotations

import json
import shutil
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, kampanjguide, profiles_api
from campaign.profile import load_profile
from campaign.scout import Scout

from .conftest import PAKET

CR = "https://contentrewards.com/c/campaigns/frostbite-clips"
JOIN = "https://whop.com/frostbite/frostbite-clips/"
RULES = [
    {"kind": "must", "text": "Add the campaign overlay at the top of the video."},
    {"kind": "must", "text": "The streamer's facecam must be visible."},
    {"kind": "must", "text": "Use #ad and tag @frostbite in the caption."},
]


def _scout(
    settings,
    rules=RULES,
    title="Frostbite Valorant clips",
    login: str | None = "frostbite",
    about="Clip the best Valorant plays from the Twitch streams.",
) -> None:
    data = {
        "search": {
            "title": title,
            "brand": "Frostbite",
            "platforms": ["tiktok", "youtube"],
            "niche": "gaming",
            "ratePer1kUsd": 1.5,
        },
        "campaign": {
            "title": title,
            "brand": "Frostbite",
            "rules": {"checklist": rules},
            "about": about,
            "whereToJoin": [{"boardSlug": "content-rewards", "joinUrl": JOIN}],
        },
        "analytics": {"pay": {"minViews": 5000, "maxPayoutUsd": 300}},
        "cr_url": CR,
        "twitch_login": login,
    }
    Scout(settings)  # tabellen
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute(
            "INSERT INTO scout_campaigns (ref, data) VALUES (?, ?)",
            ("frostbite/clips", json.dumps(data)),
        )


@pytest.mark.parametrize("url", [CR, CR + "/?utm=x", "https://whop.com/frostbite/frostbite-clips"])
def test_a_link_in_scout_fills_the_form(settings, url):
    _scout(settings)
    found = kampanjguide.draft(settings, url)
    draft = found["draft"]
    assert draft["campaign"] == "Frostbite Valorant clips" and draft["streamer"] == "Frostbite"
    assert (draft["source"], draft["channel"]) == ("twitch", "frostbite")
    assert (draft["cpm_usd"], draft["min_views"], draft["max_payout_per_clip_usd"]) == (
        1.5,
        5000,
        300,
    )
    assert draft["platforms"] == ["tiktok", "youtube_shorts"]
    assert draft["content_rewards_url"] == CR and draft["scout_ref"] == "frostbite/clips"
    assert (draft["overlay_required"], draft["overlay_mode"], draft["facecam_required"]) == (
        True,
        "top",
        True,
    )
    assert draft["must_include"] == ["#ad", "@frostbite"]
    assert found["genre"] == "fps" and draft["genre"] == "fps"
    assert any("Found the campaign in Scout" in note for note in found["notes"])


def test_rules_without_overlay_or_facecam_turn_them_off(settings):
    _scout(
        settings,
        rules=[{"kind": "must", "text": "No overlay. Clips must be 15-60 seconds."}],
        title="Lacy GTA RP highlights",
        about="Lacy on the Twitch streams.",
    )
    found = kampanjguide.draft(settings, CR)
    draft = found["draft"]
    assert (draft["overlay_required"], draft["facecam_required"]) == (False, False)
    assert "overlay_mode" not in draft
    assert found["genre"] == "gta"
    assert any("overlay" in note.lower() for note in found["notes"])


def test_no_genre_keyword_gives_null_and_no_twitch_gives_own_videos(settings):
    _scout(settings, title="Brand launch clips", login=None, about="Clip the new trailer.")
    found = kampanjguide.draft(settings, CR)
    assert found["genre"] is None and "genre" not in found["draft"]
    assert found["draft"]["source"] == "local" and "channel" not in found["draft"]
    assert any("genre" in note.lower() for note in found["notes"])


@pytest.mark.parametrize(
    ("text", "required"),
    [
        ("Do not remove the overlay.", True),
        ("Don't hide the banner at the top.", True),
        ("Clips must not contain banners.", False),
        ("No overlay.", False),
        ("Never add an overlay.", False),
        ("Don't forget the overlay.", True),
        ("Never forget the overlay at the top.", True),
    ],
)
def test_negations_in_the_overlay_rule(settings, text, required):
    _scout(settings, rules=[{"kind": "must", "text": text}])
    assert kampanjguide.draft(settings, CR)["draft"]["overlay_required"] is required


def test_camera_shake_is_not_a_facecam(settings):
    _scout(settings, rules=[{"kind": "must", "text": "Avoid camera shake in the clips."}])
    assert kampanjguide.draft(settings, CR)["draft"]["facecam_required"] is False


@pytest.mark.parametrize(
    "word", ["Do not use", "Don't use", "No", "Never use", "Avoid", "Tags like"]
)
def test_tags_in_a_refusing_rule_are_not_must_include(settings, word):
    text = (
        f"{word} #giveaway in the caption."
        if word != "Tags like"
        else "Tags like #giveaway are not allowed."
    )
    _scout(
        settings,
        rules=[{"kind": "must", "text": text}, {"kind": "must", "text": "Use #ad in the caption."}],
    )
    found = kampanjguide.draft(settings, CR)
    assert found["draft"]["must_include"] == ["#ad"]
    assert any(
        "#ad" in note and "#giveaway" not in note
        for note in found["notes"]
        if "caption" in note.lower()
    )


def test_the_database_connection_is_closed(settings, monkeypatch):
    _scout(settings)
    opened = []
    connect = sqlite3.connect
    monkeypatch.setattr(
        kampanjguide.sqlite3,
        "connect",
        lambda *a, **k: opened.append(connect(*a, **k)) or opened[-1],
    )
    kampanjguide.draft(settings, CR)
    assert opened
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].execute("SELECT 1")


@pytest.mark.parametrize(
    ("text", "genre"),
    [
        ("GTA V roleplay", "gta"),
        ("Call of Duty: Warzone", "fps"),
        ("IRL streams in Tokyo", "irl"),
        ("Just Chatting podcast", "prat"),
        ("Minecraft builds", None),
    ],
)
def test_the_genre_is_guessed_from_keywords(text, genre):
    assert kampanjguide.guess_genre(text) == genre


def test_an_unknown_link_gives_an_empty_draft_with_a_note(settings):
    found = kampanjguide.draft(settings, "https://contentrewards.com/c/campaigns/other?x=1")
    assert found["draft"] == {"content_rewards_url": "https://contentrewards.com/c/campaigns/other"}
    assert found["genre"] is None
    assert any("not in Scout" in note for note in found["notes"])


def test_an_unknown_whop_link_is_not_put_in_the_content_rewards_field(settings):
    found = kampanjguide.draft(settings, "https://whop.com/someone/campaign")
    assert found["draft"] == {}
    assert any("contentrewards.com" in note for note in found["notes"])


@pytest.mark.parametrize(
    "url",
    [
        "http://contentrewards.com/c/x",
        "https://evil.com/c/x",
        "contentrewards.com/c",
        "",
        "https://contentrewards.com.evil.com/x",
    ],
)
def test_an_invalid_link_is_refused(settings, url):
    with pytest.raises(ValueError) as error:
        kampanjguide.draft(settings, url)
    assert (
        str(error.value).endswith(".")
        and not str(error.value).endswith(":.")
        and "//." not in str(error.value)
    )


# ---------- vägarna ----------


@pytest.fixture
def client(settings, monkeypatch) -> TestClient:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    monkeypatch.setattr(
        profiles_api.twitch, "gql_query", lambda query: {"data": {"user": {"id": "1"}}}
    )
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    app = FastAPI()
    app.include_router(api.router)
    app.include_router(profiles_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


def test_the_draft_route_gives_only_the_found_fields(client, settings):
    _scout(settings)
    answer = client.get("/campaign/profiles/draft", params={"url": CR})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["genre"] == "fps" and body["notes"]
    draft = body["draft"]
    assert draft["campaign"] == "Frostbite Valorant clips" and draft["genre"] == "fps"
    assert draft["scout_ref"] == "frostbite/clips"
    # Fält som guiden inte hittar skickas inte; formuläret behåller sina egna värden.
    assert not {"clip_min_s", "clip_max_s", "language", "formats"} & set(draft)
    assert set(draft) <= set(profiles_api.NewCampaign.model_fields)


def test_the_draft_route_for_an_unknown_link_is_an_empty_form(client):
    body = client.get("/campaign/profiles/draft", params={"url": CR}).json()
    assert body["draft"] == {"content_rewards_url": CR}
    assert body["genre"] is None


def test_the_draft_route_refuses_an_invalid_link(client):
    answer = client.get("/campaign/profiles/draft", params={"url": "https://evil.com/x"})
    assert answer.status_code == 400 and answer.json()["detail"]


def test_a_new_campaign_saves_its_genre(client, settings):
    answer = client.post(
        "/campaign/profiles", json={"channel": "nykanal", "streamer": "Ny", "genre": "gta"}
    )
    assert answer.status_code == 201, answer.text
    assert load_profile("nykanal", settings.profiles_dir).genre == "gta"


def test_a_new_campaign_without_genre_has_none(client, settings):
    assert (
        client.post("/campaign/profiles", json={"channel": "nykanal", "streamer": "Ny"}).status_code
        == 201
    )
    assert load_profile("nykanal", settings.profiles_dir).genre is None


def test_a_new_campaign_refuses_an_unknown_genre(client):
    answer = client.post(
        "/campaign/profiles", json={"channel": "nykanal", "streamer": "Ny", "genre": "rpg"}
    )
    assert answer.status_code == 422
