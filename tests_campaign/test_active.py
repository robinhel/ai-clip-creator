"""Stänga av en kampanj i appen: raden active: false i profilen. En avstängd kampanj syns bara under
Kampanjer. Dess streams, projekt, klipp och siffror döljs. Påhittad Twitch, inga riktiga anrop."""

from __future__ import annotations

from campaign.cliplog import ClipLog

from .conftest import PAKET

from .test_api import client  # noqa: F401  (fixture)
from .test_omgang5 import _done_run, _node, _second_campaign, twitch_streams  # noqa: F401  (fixture)
from .test_profiles_api import (
    _profile_text,
    twitch,  # noqa: F401  (fixture)
)
from .test_profiles_api import client as profiles_client  # noqa: F401  (fixture)


def test_turning_a_campaign_off_and_on_is_saved_in_its_profile(profiles_client, settings, monkeypatch) -> None:  # noqa: F811
    before = _profile_text(settings)
    assert profiles_client.get("/campaign/profiles/skiimasktimmy").json()["active"] is True

    response = profiles_client.put("/campaign/profiles/skiimasktimmy/active", json={"active": False})
    assert response.status_code == 200, response.text
    assert response.json()["active"] is False
    after = _profile_text(settings)
    assert after.startswith(before)  # kommentarerna och resten av filen är orörda
    assert after[len(before):].startswith("active: false")
    listed = profiles_client.get("/campaign/profiles").json()
    assert [p["active"] for p in listed if p["name"] == "skiimasktimmy"] == [False]

    assert profiles_client.put("/campaign/profiles/skiimasktimmy/active", json={"active": True}).json()["active"]
    turned_on = _profile_text(settings)
    assert turned_on.count("active:") == 1  # samma rad ändras, ingen ny
    assert profiles_client.put("/campaign/profiles/finnsinte/active", json={"active": False}).status_code == 404

    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    assert profiles_client.put("/campaign/profiles/skiimasktimmy/active", json={"active": False}).status_code == 401
    assert _profile_text(settings) == turned_on


def test_active_must_be_true_or_false_in_the_yaml(profiles_client, settings) -> None:  # noqa: F811
    response = profiles_client.put("/campaign/profiles/skiimasktimmy/yaml",
                                   json={"yaml": _profile_text(settings) + 'active: "nej"\n'})
    assert response.status_code == 400
    assert "active" in response.json()["detail"]


def test_an_off_campaign_is_hidden_everywhere_but_under_campaigns(client, settings, twitch_streams) -> None:  # noqa: F811
    _second_campaign(settings, "annan", "annankanal")
    twitch_streams.users["annankanal"] = ("AnnanKanal", [_node("2925999999", "2026-11-12T10:00:00Z")])
    log = ClipLog(settings.data_dir / "klipp.db")
    timmy_run = _done_run(settings, "2925991945")
    other_run = _done_run(settings, "2925999999")
    log.add_run(other_run, "2925999999", "annan", "Bodycam")  # samma körning hör till den andra kampanjen
    log.add(vod_id="2925991945", profile="skiimasktimmy", file="a.mp4", title="a", caption="c", status="godkand")
    log.add(vod_id="2925999999", profile="annan", file="b.mp4", title="b", caption="c", status="godkand")
    log.add(vod_id="2925999999", profile="annan", file="c.mp4", title="c", caption="c", status="renderad")

    def shown() -> dict:
        summary = client.get("/campaign/summary").json()
        return {"streams": sorted(s["vod_id"] for s in client.get("/campaign/streams").json()),
                "runs": sorted(r["run_id"] for r in client.get("/campaign/runs").json()),
                "clips": sorted(c["profile"] for c in client.get("/campaign/clips").json()),
                "counts": summary["counts"], "todo": len(summary["todo"])}

    assert shown() == {"streams": ["2925070238", "2925991945", "2925999999"], "runs": sorted([timmy_run, other_run]),
                       "clips": ["annan", "annan", "skiimasktimmy"], "counts": {"godkand": 2, "renderad": 1},
                       "todo": 2}

    path = settings.profiles_dir / "annan.yaml"
    path.write_text(path.read_text() + "active: false\n")
    assert shown() == {"streams": ["2925070238", "2925991945"], "runs": [timmy_run], "clips": ["skiimasktimmy"],
                       "counts": {"godkand": 1}, "todo": 1}
    listed = {p["name"]: p["active"] for p in client.get("/campaign/profiles").json()}
    assert listed == {"annan": False, "skiimasktimmy": True}
    # En direktlänk till den avstängda kampanjens projekt visar fortfarande dess klipp.
    assert len(client.get("/campaign/clips", params={"run_id": other_run}).json()) == 2


def _off_campaign_with_posts(settings) -> dict[str, int]:
    """En påslagen kampanj med ett godkänt klipp och ett postat, och en avstängd med ett postat, ett inskickat och
    ett godkänt klipp. Det postade och det godkända klippet i den avstängda kampanjen har 5 000 visningar, över
    min_views."""
    _second_campaign(settings, "annan", "annankanal")
    log = ClipLog(settings.data_dir / "klipp.db")
    ids = {
        "on_approved": log.add(vod_id="2925991945", profile="skiimasktimmy", file="a.mp4", title="a", caption="c",
                               status="godkand"),
        "on_posted": log.add(vod_id="2925991945", profile="skiimasktimmy", file="b.mp4", title="b", caption="c",
                             status="postad"),
        "off_posted": log.add(vod_id="2925999999", profile="annan", file="c.mp4", title="c", caption="c",
                              status="postad"),
        "off_sent": log.add(vod_id="2925999999", profile="annan", file="d.mp4", title="d", caption="c",
                            status="inskickad"),
        "off_approved": log.add(vod_id="2925999999", profile="annan", file="e.mp4", title="e", caption="c",
                                status="godkand"),
    }
    log.update(ids["off_posted"], views=5000)
    log.update(ids["off_approved"], views=5000)  # över min_views, men det godkända klippet räknas inte i intäkterna
    path = settings.profiles_dir / "annan.yaml"
    path.write_text(path.read_text() + "active: false\n")
    return ids


def test_statistics_shows_posted_clips_from_an_off_campaign(client, settings) -> None:  # noqa: F811
    ids = _off_campaign_with_posts(settings)
    shown = {c["id"]: c["campaign_off"] for c in client.get("/campaign/clips", params={"posted_off": True}).json()}
    assert shown == {ids["on_approved"]: False, ids["on_posted"]: False,
                     ids["off_posted"]: True, ids["off_sent"]: True}  # inte det godkända i den avstängda

    # Utan posted_off döljs den avstängda kampanjens klipp som förut.
    plain = {c["id"]: c["campaign_off"] for c in client.get("/campaign/clips").json()}
    assert plain == {ids["on_approved"]: False, ids["on_posted"]: False}


def test_saving_a_post_keeps_campaign_off_on_the_clip(client, settings) -> None:  # noqa: F811
    ids = _off_campaign_with_posts(settings)
    log = ClipLog(settings.data_dir / "klipp.db")
    off_post = log.add_post(ids["off_posted"], "tiktok", "https://www.tiktok.com/@me/video/1")
    on_post = log.add_post(ids["on_posted"], "tiktok", "https://www.tiktok.com/@me/video/2")

    # Webben byter ut klippet mot svaret, så att märket Avstängd står kvar efter att visningar sparats.
    off = client.patch(f"/campaign/posts/{off_post}", json={"views": 6000})
    assert off.status_code == 200, off.text
    assert off.json()["campaign_off"] is True
    assert client.patch(f"/campaign/posts/{on_post}", json={"views": 300}).json()["campaign_off"] is False


def test_posted_off_does_not_change_a_run_or_a_campaign(client, settings) -> None:  # noqa: F811
    _off_campaign_with_posts(settings)
    run_id = _done_run(settings, "2925999999")
    ClipLog(settings.data_dir / "klipp.db").add_run(run_id, "2925999999", "annan", "Bodycam")
    for params in ({"profile": "annan"}, {"profile": "skiimasktimmy"}, {"run_id": run_id}):
        plain = client.get("/campaign/clips", params=params).json()
        assert plain
        assert client.get("/campaign/clips", params={**params, "posted_off": True}).json() == plain


def test_summary_earnings_count_posted_clips_from_an_off_campaign(client, settings) -> None:  # noqa: F811
    ids = _off_campaign_with_posts(settings)
    summary = client.get("/campaign/summary").json()
    assert summary["earnings"]["per_clip"] == [{"id": ids["off_posted"], "views": 5000, "usd": 5.0}]
    assert summary["earnings"]["estimated_usd"] == 5.0
    # Antalen och Att göra gäller bara påslagna kampanjer, som förut.
    assert summary["counts"] == {"godkand": 1, "postad": 1}
    assert len(summary["todo"]) == 2
    assert not [item for item in summary["todo"] if f"#{ids['off_posted']} " in item or f"#{ids['off_sent']} " in item]


def test_a_general_clip_is_not_marked_off_when_general_is_off(client, settings) -> None:  # noqa: F811
    # Beslut 6: General av döljs bara i Working in. Klippen får inte märket Avstängd.
    path = settings.profiles_dir / "_ingen.yaml"
    path.write_text((PAKET / "profiles" / "_ingen.yaml").read_text() + "active: false\n")
    clip_id = ClipLog(settings.data_dir / "klipp.db").add(vod_id="2925999999", profile="_ingen", file="g.mp4",
                                                          title="g", caption="c", status="godkand")
    shown = {c["id"]: c["campaign_off"] for c in client.get("/campaign/clips").json()}
    assert shown[clip_id] is False
