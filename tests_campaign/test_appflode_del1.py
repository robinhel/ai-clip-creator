"""Kampanjen styr appen, del 1: arkiv, siffror per kampanj, intjänat för raderade kampanjer och länkar utan
kampanjen _ingen. Påhittad Twitch och yt-dlp, inga riktiga anrop."""

# ruff: noqa: F811  (fixturerna importeras)
from __future__ import annotations

import shutil
from datetime import date

from campaign import overview, samling
from campaign.cliplog import ClipLog
from campaign.profile import load_profile

from .conftest import PAKET
from .test_api import client  # noqa: F401  (fixture)
from .test_flow import started  # noqa: F401  (fixture)
from .test_link import URL, ydl  # noqa: F401  (fixture)
from .test_omgang5 import _second_campaign
from .test_profiles_api import _profile_text
from .test_profiles_api import client as profiles_client  # noqa: F401  (fixture)
from .test_profiles_api import twitch  # noqa: F401  (fixture)

# ---------- arkiv ----------


def test_archiving_turns_the_campaign_off_and_is_saved_in_its_profile(
    profiles_client, settings
) -> None:
    response = profiles_client.put(
        "/campaign/profiles/skiimasktimmy/archived", json={"archived": True}
    )
    assert response.status_code == 200, response.text
    assert (response.json()["archived"], response.json()["active"]) == (True, False)
    text = _profile_text(settings)
    assert "archived: true" in text and "active: false" in text
    listed = {
        p["name"]: (p["archived"], p["active"])
        for p in profiles_client.get("/campaign/profiles").json()
    }
    assert listed == {"skiimasktimmy": (True, False)}

    # En arkiverad kampanj går inte att slå på förrän den är tillbaka ur arkivet.
    assert (
        profiles_client.put(
            "/campaign/profiles/skiimasktimmy/active", json={"active": True}
        ).status_code
        == 400
    )

    back = profiles_client.put(
        "/campaign/profiles/skiimasktimmy/archived", json={"archived": False}
    ).json()
    assert (back["archived"], back["active"]) == (False, False)  # tillbaka, men fortfarande av
    assert _profile_text(settings).count("archived:") == 1
    assert (
        profiles_client.put(
            "/campaign/profiles/finnsinte/archived", json={"archived": True}
        ).status_code
        == 404
    )


def test_archived_must_be_true_or_false_in_the_yaml(profiles_client, settings) -> None:
    response = profiles_client.put(
        "/campaign/profiles/skiimasktimmy/yaml",
        json={"yaml": _profile_text(settings) + 'archived: "ja"\n'},
    )
    assert response.status_code == 400 and "archived" in response.json()["detail"]


def test_an_archived_campaign_counts_as_off_everywhere(client, settings) -> None:
    _second_campaign(settings, "annan", "annankanal")
    path = settings.profiles_dir / "annan.yaml"
    path.write_text(path.read_text() + "archived: true\n")  # active står inte i filen
    profile = load_profile("annan", settings.profiles_dir)
    assert (profile.archived, profile.active) == (True, False)
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add(
        vod_id="2925999999", profile="annan", file="b.mp4", title="b", caption="c", status="godkand"
    )
    assert client.get("/campaign/clips").json() == []
    assert client.get("/campaign/summary").json()["counts"] == {}
    # Samlingen (lärandet) och livebevakningen hoppar över den.
    assert [p.name for p in samling._streamer_profiles(settings)] == ["skiimasktimmy"]
    from campaign.live import _can_watch

    described = {p["name"]: p for p in client.get("/campaign/profiles").json()}
    assert not _can_watch(described["annan"]) and _can_watch(described["skiimasktimmy"])


# ---------- siffror per kampanj ----------


def _two_campaigns_with_clips(settings) -> dict[str, int]:
    _second_campaign(settings, "annan", "annankanal")
    log = ClipLog(settings.data_dir / "klipp.db")
    ids = {
        "timmy_approved": log.add(
            vod_id="1",
            profile="skiimasktimmy",
            file="a.mp4",
            title="a",
            caption="c",
            status="godkand",
        ),
        "timmy_posted": log.add(
            vod_id="1",
            profile="skiimasktimmy",
            file="b.mp4",
            title="b",
            caption="c",
            status="godkand",
        ),
        "other_posted": log.add(
            vod_id="2", profile="annan", file="c.mp4", title="c", caption="c", status="godkand"
        ),
    }
    timmy_post = log.add_post(ids["timmy_posted"], "tiktok", "https://www.tiktok.com/@me/video/1")
    log.update_post(timmy_post, status="inskickad", views=5000)
    other_post = log.add_post(ids["other_posted"], "tiktok", "https://www.tiktok.com/@me/video/2")
    log.update_post(other_post, status="inskickad", views=8000)
    return ids


def test_summary_for_one_campaign_counts_only_its_clips(client, settings) -> None:
    ids = _two_campaigns_with_clips(settings)
    everything = client.get("/campaign/summary").json()
    assert everything["counts"] == {"godkand": 1, "inskickad": 2}
    assert len(everything["earnings"]["per_clip"]) == 2

    timmy = client.get("/campaign/summary", params={"profile": "skiimasktimmy"}).json()
    assert timmy["counts"] == {"godkand": 1, "inskickad": 1}
    assert [c["id"] for c in timmy["earnings"]["per_clip"]] == [ids["timmy_posted"]]
    assert timmy["earnings"]["estimated_usd"] == 5.0
    assert timmy["todo"] and not [t for t in timmy["todo"] if f"#{ids['other_posted']} " in t]
    assert timmy["budget"] == everything["budget"] and timmy["disk"] == everything["disk"]

    weeks = timmy["views_by_week"]
    assert len(weeks) == 8 and weeks[-1]["views"] == 5000
    assert all(date.fromisoformat(w["week"]).weekday() == 0 for w in weeks)
    assert everything["views_by_week"][-1]["views"] == 13000


def test_views_by_week_sums_the_latest_views_per_week_the_post_was_made() -> None:
    clips = [
        {"id": 1, "status": "inskickad", "views": 900, "created": "2026-11-20T10:00:00+00:00"},
        {
            "id": 2,
            "status": "postad",
            "views": 70,
            "created": "2026-11-30T10:00:00+00:00",
        },  # utan inlägg
        {"id": 3, "status": "godkand", "views": None, "created": "2026-12-01T10:00:00+00:00"},
    ]
    posts = [
        {"clip_id": 1, "views": 100, "created": "2026-12-01T09:00:00+00:00"},  # måndag 30 nov
        {"clip_id": 1, "views": 50, "created": "2026-11-29T23:00:00+00:00"},  # söndag: veckan före
        {"clip_id": 1, "views": None, "created": "2026-12-02T09:00:00+00:00"},
        {"clip_id": 1, "views": 999, "created": "2026-09-01T09:00:00+00:00"},
    ]  # äldre än 8 veckor
    weeks = overview.views_by_week(clips, posts, today=date(2026, 12, 2))
    assert [w["week"] for w in weeks] == [
        "2026-10-12",
        "2026-10-19",
        "2026-10-26",
        "2026-11-02",
        "2026-11-09",
        "2026-11-16",
        "2026-11-23",
        "2026-11-30",
    ]
    assert [w["views"] for w in weeks][-2:] == [50, 170]
    assert sum(w["views"] for w in weeks) == 220


# ---------- intjänat för en raderad kampanj ----------


def test_earnings_of_a_deleted_campaign_use_the_saved_payment_rules(client, settings) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(
        vod_id="3", profile="borta", file="x.mp4", title="x", caption="c", status="postad"
    )
    log.update(clip_id, views=10000)
    assert client.get("/campaign/summary").json()["earnings"]["per_clip"] == [
        {"id": clip_id, "views": 10000, "usd": 0.0}
    ]  # utan sparade regler: som förut

    (settings.data_dir / "raderade").mkdir(parents=True)
    (settings.data_dir / "raderade" / "borta.yaml").write_text(
        "payment:\n  cpm_usd: 2.0\n  min_views: 1000\n  max_payout_per_clip_usd: 15\n"
    )
    assert client.get("/campaign/summary").json()["earnings"]["per_clip"] == [
        {"id": clip_id, "views": 10000, "usd": 15.0}
    ]


# ---------- länkar ----------


def _ingen(settings) -> None:
    shutil.copy(PAKET / "profiles" / "_ingen.yaml", settings.profiles_dir)
    shutil.copy(PAKET / "config.live.yaml", settings.root / "config.live.yaml")


def test_general_is_never_offered_for_a_link_but_takes_one(
    client, settings, started, ydl
) -> None:
    _ingen(settings)
    assert client.get("/campaign/link", params={"url": URL}).json()["campaigns"] == []
    # General tar länken, men erbjuds inte som kampanj (webben visar General för sig).
    assert client.post("/campaign/runs", json={"profile": "_ingen", "url": URL}).status_code == 201
    assert len(started) == 1


def test_a_link_to_a_campaign_without_links_names_one_that_takes_links(
    client, settings, started, ydl
) -> None:
    alone = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "url": URL})
    assert alone.status_code == 400 and "Create a new campaign" in alone.json()["detail"]

    _second_campaign(settings, "annan", "annankanal")
    path = settings.profiles_dir / "annan.yaml"
    path.write_text(path.read_text() + "source:\n  allowed: Anything\n  links: true\n")
    named = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "url": URL})
    assert named.status_code == 400 and "annan" in named.json()["detail"]
    assert started == []


def test_a_vod_from_another_channel_names_the_campaign_for_that_channel(
    client, settings, started, fake_twitch
) -> None:
    fake_twitch.videos["111111111"] = {
        "title": "x",
        "lengthSeconds": 60,
        "createdAt": "",
        "game": None,
        "owner": {"login": "annankanal", "displayName": "AnnanKanal"},
    }
    alone = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "vod_id": "111111111"})
    assert alone.status_code == 400 and "Create a new campaign" in alone.json()["detail"]

    _second_campaign(settings, "annan", "annankanal")
    named = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "vod_id": "111111111"})
    assert named.status_code == 400
    assert "AnnanKanal" in named.json()["detail"] and "annan" in named.json()["detail"]
    assert started == []
