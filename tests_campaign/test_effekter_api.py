"""Effekterna i API:t: knappen i editorn, biblioteket och kampanjens val. K2, K8, K10 och K11."""

from __future__ import annotations

import copy
import json

import pytest

from campaign import effekter, effektljud, music_library, recipe
from campaign.profile import load_profile

from .conftest import needs_ffmpeg, set_profile
from .test_fas5_recipe import tone
from .test_profiles_api import client, twitch  # noqa: F401  (fixturerna)
from .test_recipe_api import _open, setup  # noqa: F401  (fixturen)

P = "skiimasktimmy"
URL = f"/campaign/profiles/{P}"


@pytest.fixture
def editing(setup):  # noqa: F811
    """Klippet öppnat i Editing: klienten med effekternas väg, klippets id och receptet. "wow" sägs vid 6,0 s."""
    from campaign import effekter_api

    web, _, clip_id = setup
    web.app.include_router(effekter_api.router)
    return web, clip_id, _open(web, clip_id)["recipe"]


def _press(web, clip_id: int, r: dict, remove: bool = False) -> dict:
    answer = web.post(
        f"/campaign/clips/{clip_id}/edit/effects", json={"recipe": r, "remove": remove}
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


def _own(r: dict) -> list[dict]:
    return [t for t in r["tracks"] if t.get("group") == effekter.GROUP]


# ---------- knappen ----------


@needs_ffmpeg
def test_the_button_adds_the_effects_and_saves_nothing(editing, settings) -> None:
    web, clip_id, r = editing
    before = recipe.path(clip_id, settings).read_bytes()
    answer = _press(web, clip_id, r)
    assert [(m["t"], m["text"]) for m in answer["moments"]] == [(6.0, "wow")]
    assert answer["note"] is None
    new = answer["recipe"]
    assert [t["src"].split("/")[1].split("-")[0] for t in _own(new)] == ["riser", "small"]
    assert new["layout"]["keyframes"]
    assert recipe.path(clip_id, settings).read_bytes() == before
    # det webben sparar sedan går igenom, och regelpanelen är lika grön som förut
    put = web.put(f"/campaign/clips/{clip_id}/edit", json={"recipe": new, "base_version": 1})
    assert put.status_code == 200, put.text
    assert not [
        x for x in put.json()["check"]["rules"] if x["level"] == "red" and "music" in x["id"]
    ]


@needs_ffmpeg
def test_a_second_press_replaces_the_effects_and_remove_gives_the_recipe_back(editing) -> None:
    """K8. Webben jämför med JSON.stringify: samma recept ska ha samma ordning på nycklarna."""
    web, clip_id, r = editing
    first = _press(web, clip_id, r)["recipe"]
    assert json.dumps(_press(web, clip_id, first)["recipe"]) == json.dumps(first)
    gone = _press(web, clip_id, first, remove=True)
    assert json.dumps(gone["recipe"]) == json.dumps(r)
    assert gone["moments"] == [] and gone["note"] is None


@needs_ffmpeg
def test_the_unsaved_recipe_counts_but_not_its_source(editing) -> None:
    web, clip_id, r = editing
    sent = copy.deepcopy(r)
    sent["version"] = 7
    sent["source"]["file"] = "../../etc/passwd"
    next(t for t in sent["tracks"] if t["type"] == "captions")["words"][-1]["text"] = "insane"
    answer = _press(web, clip_id, sent)
    assert answer["moments"][0]["text"] == "insane"
    assert answer["recipe"]["version"] == 7
    assert answer["recipe"]["source"]["file"] == r["source"]["file"]


@needs_ffmpeg
def test_a_campaign_without_music_gets_only_the_zoom(editing, settings) -> None:
    """K10."""
    web, clip_id, r = editing
    set_profile(settings, music="forbidden")
    answer = _press(web, clip_id, r)
    assert not _own(answer["recipe"]) and answer["recipe"]["layout"]["keyframes"]
    assert "does not allow music" in answer["note"]


@needs_ffmpeg
def test_own_keyframes_are_kept_and_the_note_says_so(editing, settings) -> None:
    web, clip_id, r = editing
    keys = [{"t": 1.0, "ease": "linear", "zoom": 1.5, "x": 0.4, "y": 0.5}]
    sent = {**r, "layout": {**r["layout"], "keyframes": keys}}
    answer = _press(web, clip_id, sent)
    assert answer["recipe"]["layout"]["keyframes"] == keys and _own(answer["recipe"])
    assert "zoom was skipped" in answer["note"]
    set_profile(settings, music="forbidden")
    answer = _press(web, clip_id, sent)
    assert answer["recipe"]["layout"]["keyframes"] == keys and not _own(answer["recipe"])
    assert "nothing was added" in answer["note"]


@needs_ffmpeg
def test_no_moment_gives_a_note(editing) -> None:
    web, clip_id, r = editing
    sent = copy.deepcopy(r)
    next(t for t in sent["tracks"] if t["type"] == "captions")["words"] = []
    answer = _press(web, clip_id, sent)
    assert answer["recipe"] == sent and answer["moments"] == []
    assert "No strong moment" in answer["note"]


@needs_ffmpeg
def test_no_moment_on_a_new_press_says_that_the_old_effects_are_gone(editing) -> None:
    web, clip_id, r = editing
    sent = _press(web, clip_id, r)["recipe"]
    next(t for t in sent["tracks"] if t["type"] == "captions")["words"] = []
    answer = _press(web, clip_id, sent)
    assert not _own(answer["recipe"]) and "keyframes" not in answer["recipe"]["layout"]
    assert "No strong moment" in answer["note"] and "old effects were removed" in answer["note"]
    again = _press(web, clip_id, answer["recipe"])
    assert "No strong moment" in again["note"] and "removed" not in again["note"]


@needs_ffmpeg
def test_sounds_that_cannot_be_written_do_not_hide_the_songs(
    editing, settings, monkeypatch, tmp_path
) -> None:
    web, clip_id, r = editing
    song = tone(tmp_path / "ton.wav")
    target = settings.root / "musik" / P / "ton.wav"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(song.read_bytes())

    def full(*args):
        raise OSError(28, "No space left on device", "/hemlig/sokvag")

    monkeypatch.setattr(effektljud, "ensure", full)
    songs = web.get("/campaign/music", params={"clip_id": clip_id})
    assert songs.status_code == 200, songs.text
    assert [s["id"] for s in songs.json()["tracks"]] == [f"{P}/ton.wav"]
    answer = web.post(f"/campaign/clips/{clip_id}/edit/effects", json={"recipe": r})
    assert answer.status_code == 400
    assert "sound files" in answer.json()["detail"] and "/hemlig" not in answer.json()["detail"]


@needs_ffmpeg
def test_a_full_recipe_gives_another_note(editing) -> None:
    web, clip_id, r = editing
    many = [
        {"id": f"s{i}", "type": "sfx", "src": "x/a.wav", "start": 1.0, "volume": 1}
        for i in range(recipe.TRACK_LIMITS["sfx"])
    ]
    answer = _press(web, clip_id, {**r, "tracks": [*r["tracks"], *many]})
    assert answer["moments"] == [] and "too many" in answer["note"]


@needs_ffmpeg
def test_a_broken_recipe_or_a_clip_outside_editing_is_refused(editing) -> None:
    web, clip_id, r = editing
    url = f"/campaign/clips/{clip_id}/edit/effects"
    for bad in ({}, {**r, "tracks": 5}, {**r, "cuts": "x"}):
        answer = web.post(url, json={"recipe": bad})
        assert answer.status_code == 400 and answer.json()["detail"], bad
    web.delete(f"/campaign/clips/{clip_id}/editing")
    answer = web.post(url, json={"recipe": r})
    assert (answer.status_code, answer.json()["detail"]) == (400, "The clip is not in Editing.")


@needs_ffmpeg
def test_the_button_needs_the_api_key(editing, monkeypatch) -> None:
    web, clip_id, r = editing
    monkeypatch.setenv("CLIPSMITH_API_KEY", "hemlig")
    assert web.post(f"/campaign/clips/{clip_id}/edit/effects", json={"recipe": r}).status_code in (
        401,
        403,
    )


def test_the_app_has_the_route() -> None:
    from clipsmith.api.app import app

    assert "/campaign/clips/{clip_id}/edit/effects" in app.openapi()["paths"]


# ---------- biblioteket (K2) ----------


@needs_ffmpeg
def test_the_sounds_are_in_the_library_and_play(editing) -> None:
    web, clip_id, _ = editing
    songs = web.get("/campaign/music", params={"clip_id": clip_id}).json()["tracks"]
    assert {s["id"] for s in songs} == {f"{effektljud.FOLDER}/{name}" for name in effektljud.TITLES}
    assert all(s["mood"] == "sfx" and s["license"] for s in songs)
    sound = web.get(songs[0]["url"])
    assert sound.status_code == 200 and sound.content[:4] == b"RIFF"


@needs_ffmpeg
def test_the_sounds_are_never_chosen_as_music(editing, settings) -> None:
    web, clip_id, _ = editing
    effektljud.ensure(settings.root)
    for mood in music_library.MOODS:
        assert music_library.pick(settings.root, P, mood) is None
        assert music_library.next_track(settings.root, P, mood) is None
    answer = web.post(f"/campaign/clips/{clip_id}/edit/music-suggest")
    assert (answer.status_code, answer.json()["detail"]) == (400, "The music library is empty.")


# ---------- kampanjens val (K11) ----------


def test_the_campaign_choice_is_off_until_it_is_saved(client, settings) -> None:  # noqa: F811
    assert client.get(URL).json()["effects"] == "off"
    for value in ("auto", "off"):
        answer = client.put(f"{URL}/settings", json={"effects": value})
        assert answer.status_code == 200, answer.text
        assert answer.json()["effects"] == value
        assert load_profile(P, settings.profiles_dir).effects == value
    assert client.put(f"{URL}/settings", json={"effects": "loud"}).status_code == 422


def test_yaml_off_without_quotes_is_off_and_a_bad_value_is_refused(settings) -> None:
    path = settings.profiles_dir / f"{P}.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text + "\neffects: off\n", encoding="utf-8")
    assert load_profile(P, settings.profiles_dir).effects == "off"
    path.write_text(text + "\neffects: loud\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="effects must be off or auto"):
        load_profile(P, settings.profiles_dir)
