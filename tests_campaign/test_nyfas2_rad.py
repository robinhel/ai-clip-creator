"""Nya fas 2, editorns gula råd (E1-E2): tips som aldrig stoppar Klar."""

from __future__ import annotations

import json
import subprocess

from campaign import rad, recipe
from campaign.profile import Profile

from .conftest import needs_ffmpeg
from .test_recipe_api import _fake_render, _open, _put, setup  # noqa: F401  (setup är en fixture)

SHORT = "No way he hit that"


def _source(settings, delay_ms: int) -> str:
    """6 s ljud: tyst i delay_ms och sedan en ton."""
    name = f"src_{delay_ms}.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-af",
            f"adelay={delay_ms}",
            "-t",
            "6",
            "-c:a",
            "aac",
            str(settings.root / name),
        ],
        check=True,
    )
    return name


def _recipe(file: str = "missing.mp4", first_word_s: float = 0.5, headline: str = SHORT) -> dict:
    return {
        "source": {"file": file, "in": 0.0, "out": 6.0, "fps": 30},
        "cuts": [],
        "cold_open": None,
        "tracks": [
            {
                "id": "captions",
                "type": "captions",
                "words": [{"text": "go", "start": first_word_s, "end": first_word_s + 0.4}],
            },
            {"id": "rubrik", "type": "text", "role": "headline", "text": headline},
        ],
    }


def _clip(**over) -> dict:
    return {"id": 1, "title": SHORT, "headline": SHORT, "subscores": None, **over}


PROFILE = Profile(name="x", streamer="y")


def test_e1_no_advice_gives_an_empty_list(settings) -> None:
    assert rad.advice(_clip(), _recipe(), PROFILE, settings) == []
    assert rad.advice(_clip(subscores={"hook": 20}), None, PROFILE, settings) == []


@needs_ffmpeg
def test_e1_quiet_first_seconds_that_were_not_cut_give_advice(settings) -> None:
    quiet = _recipe(_source(settings, 3000), first_word_s=3.2)
    assert any("first 2 seconds" in a for a in rad.advice(_clip(), quiet, PROFILE, settings))
    loud = _recipe(_source(settings, 0), first_word_s=3.2)
    assert rad.advice(_clip(), loud, PROFILE, settings) == []


def test_e1_a_long_headline_gives_advice(settings) -> None:
    long = "This headline has way more words than seven"
    assert any(
        "headline" in a for a in rad.advice(_clip(), _recipe(headline=long), PROFILE, settings)
    )
    assert any("headline" in a for a in rad.advice(_clip(headline=long), None, PROFILE, settings))


def test_e1_a_weak_arc_gives_advice(settings) -> None:
    assert any(
        "arc" in a for a in rad.advice(_clip(subscores={"arc": 12}), None, PROFILE, settings)
    )
    assert rad.advice(_clip(subscores={"arc": 13}), None, PROFILE, settings) == []


def test_e1_the_genres_rules_are_advice(settings) -> None:
    folder = settings.data_dir / "smak" / "_grund"
    folder.mkdir(parents=True)
    (folder / "gta.json").write_text(
        json.dumps({"rules": [{"text": "Build up the chaos.", "based_on": []}]})
    )
    gta = Profile(name="x", streamer="y", genre="gta")
    assert rad.advice(_clip(), None, gta, settings) == ["GTA: Build up the chaos."]
    assert rad.advice(_clip(), None, Profile(name="x", streamer="y", genre="fps"), settings) == []


def test_e1_e2_get_edit_gives_advice_and_done_works_with_advice_left(
    setup, settings, monkeypatch  # noqa: F811
) -> None:
    client, log, clip_id = setup
    log.update(clip_id, subscores={"hook": 20, "arc": 5})
    _fake_render(settings, monkeypatch)
    assert client.get(f"/campaign/clips/{clip_id}/edit").json()["advice"] == [rad.WEAK_ARC]
    r = _open(client, clip_id)["recipe"]
    r["source"]["in"] = 0.5
    _put(client, clip_id, r)
    assert client.get(f"/campaign/clips/{clip_id}/edit").json()["advice"] == [rad.WEAK_ARC]
    response = client.post(f"/campaign/clips/{clip_id}/edit/done")
    assert response.status_code == 200, response.text


# ---------- fixrunda 1 ----------


@needs_ffmpeg
def test_get_edit_gives_the_advice_for_a_quiet_start(setup, settings) -> None:  # noqa: F811
    client, _, clip_id = setup
    _open(client, clip_id)
    r = recipe.load(clip_id, settings)
    r["source"] = {**r["source"], "file": _source(settings, 3000), "in": 0.0, "out": 6.0}
    for track in r["tracks"]:
        if track["type"] == "captions":
            track["words"] = [{"text": "go", "start": 3.2, "end": 3.6}]
    r["cuts"], r["cold_open"] = [], None
    recipe.save(r, settings)
    assert rad.QUIET_START in client.get(f"/campaign/clips/{clip_id}/edit").json()["advice"]


def test_put_gives_the_same_advice_as_get(setup, settings, monkeypatch) -> None:  # noqa: F811
    client, log, clip_id = setup
    log.update(clip_id, subscores={"hook": 20, "arc": 5})
    r = _open(client, clip_id)["recipe"]
    r["source"]["in"] = 0.5
    response = _put(client, clip_id, r)
    assert response.status_code == 200, response.text
    assert response.json()["advice"] == [rad.WEAK_ARC]
    assert client.get(f"/campaign/clips/{clip_id}/edit").json()["advice"] == [rad.WEAK_ARC]


def test_a_sentence_is_not_too_long_in_split(settings) -> None:
    sentence = "She shows what was HIDING under the old floor 😳"
    r = _recipe(headline=sentence)
    assert any("headline" in a for a in rad.advice(_clip(), r, PROFILE, settings))
    r["layout"] = {"mode": "split"}
    assert rad.advice(_clip(), r, PROFILE, settings) == []
    r = _recipe(headline="a " * 15)
    r["layout"] = {"mode": "split"}
    assert any("14 words and 75 characters" in a for a in rad.advice(_clip(), r, PROFILE, settings))
