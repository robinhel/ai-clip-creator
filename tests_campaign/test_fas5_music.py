"""Fas 5: musikbiblioteket, media per klipp och editorns nya vägar. Testtoner och bilder görs med ffmpeg."""
# ruff: noqa: F811  (fixturerna importeras från andra testfiler)

from __future__ import annotations

import io
import json
import subprocess

import pytest

from campaign import editor_api, editor_media, music_library, recipe

from .conftest import make_clip, needs_ffmpeg, set_profile
from .test_fas5_recipe import tone
from .test_recipe_api import FakeBrain, _open, setup  # noqa: F401  (fixturen)

pytestmark = needs_ffmpeg

LICENSE = "CC0, testton"
P = "skiimasktimmy"


def _add(root, tmp_path, mood="hype", name="ton.wav", license=LICENSE):
    file = tone(tmp_path / "ton.wav")  # namnet som skickas kan ha en annan ändelse
    with file.open("rb") as f:
        return music_library.add(root, P, f, name, "Tone", mood, None, license, None)


def _png(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:size=64x32",
            "-frames:v",
            "1",
            str(path),
        ],
        check=True,
    )
    return path


def _captions(r: dict) -> dict:
    return next(t for t in r["tracks"] if t["type"] == "captions")


# ---------- biblioteket: kampanjens mapp musik/<kampanj>/ och musik/index.json ----------


def test_the_library_saves_songs_with_license(settings, tmp_path) -> None:
    root = settings.root
    assert music_library.load(root, P) == [] and music_library.pick(root, P, "hype") is None
    song = _add(root, tmp_path)
    assert song["id"] == f"{P}/ton.wav" and song["file"] == "ton.wav"
    assert song["license"] == LICENSE and song["duration_s"] == pytest.approx(2.0, abs=0.1)
    assert music_library.path(root, song["id"]) == (root / "musik" / P / "ton.wav").resolve()
    index = json.loads((root / "musik" / "index.json").read_text())
    assert index[song["id"]]["license"] == LICENSE and index[song["id"]]["mood"] == "hype"
    assert music_library.load(root, P) == [song]
    assert music_library.load(root, "annan") == []
    assert music_library.pick(root, P, "hype") == song
    assert (
        music_library.pick(root, P, "calm") is None
        and music_library.pick(root, "annan", "hype") is None
    )
    second = _add(root, tmp_path)  # samma namn: ett nytt namn, ingen överskrivning
    assert second["file"] != song["file"]


def test_a_file_without_license_is_listed_and_can_get_one(settings) -> None:
    root = settings.root
    own = tone(root / "musik" / P / "egen.wav")  # en fil Robin redan har lagt i mappen
    [song] = music_library.load(root, P)
    assert (song["id"], song["title"], song["license"]) == (f"{P}/egen.wav", "egen", None)
    assert music_library.pick(root, P, "hype") is None
    with pytest.raises(ValueError, match="license"):
        music_library.set_info(root, song["id"], "Own", "hype", None, "  ", None)
    with pytest.raises(ValueError):
        music_library.set_info(root, song["id"], "Own", "loud", None, LICENSE, None)
    info = music_library.set_info(root, song["id"], "Own", "hype", 128, LICENSE, None)
    assert (info["title"], info["bpm"], info["license"]) == ("Own", 128, LICENSE)
    assert music_library.load(root, P) == [info] and music_library.pick(root, P, "hype") == info
    with pytest.raises(KeyError):
        music_library.set_info(root, f"{P}/finnsinte.wav", "A", "hype", None, LICENSE, None)
    assert own.is_file()


@pytest.mark.parametrize(
    ("license", "mood", "name"),
    [
        ("", "hype", "ton.wav"),
        ("  ", "hype", "ton.wav"),
        (LICENSE, "loud", "ton.wav"),
        (LICENSE, "hype", "ton.exe"),
    ],
)
def test_the_library_refuses_bad_songs(settings, tmp_path, license, mood, name) -> None:
    with pytest.raises(ValueError):
        _add(settings.root, tmp_path, mood=mood, name=name, license=license)
    assert music_library.load(settings.root, P) == []
    assert not (settings.root / "musik" / "index.json").exists()


def test_a_file_without_sound_is_refused(settings) -> None:
    with pytest.raises(ValueError, match="no sound"):
        music_library.add(
            settings.root, P, io.BytesIO(b"inte ljud"), "a.wav", "A", "hype", None, LICENSE, None
        )


@pytest.mark.parametrize(
    "song_id",
    ["../../etc/passwd", f"{P}/../../klipp.db", "../musik/x.wav", "abc123", f"{P}/", "/etc/x.wav"],
)
def test_path_does_not_leave_the_folder(settings, song_id) -> None:
    assert music_library.path(settings.root, song_id) is None
    assert music_library.get(settings.root, song_id) is None


# ---------- media ----------


def test_media_is_saved_per_clip_with_a_safe_name(settings, tmp_path) -> None:
    png = _png(tmp_path / "bild.png")
    with png.open("rb") as f:
        info = editor_media.save(settings, 7, f, "../../min bild.png")
    assert (
        info["src"].startswith("editor_media/7/")
        and "/" not in info["src"][len("editor_media/7/") :]
    )
    assert (info["kind"], info["width"], info["height"]) == ("image", 64, 32)
    assert (settings.data_dir / info["src"]).is_file()
    assert editor_media.listing(settings, 7) == [info]
    assert editor_media.path(settings, 7, "../../klipp.db") is None


def test_media_refuses_wrong_types_and_big_files(settings, monkeypatch) -> None:
    with pytest.raises(ValueError):
        editor_media.save(settings, 7, io.BytesIO(b"x"), "a.exe")
    monkeypatch.setattr(editor_media, "MAX_BYTES", 10)
    with pytest.raises(ValueError, match="MB"):
        editor_media.save(settings, 7, io.BytesIO(b"x" * 100), "a.png")
    assert editor_media.listing(settings, 7) == []


# ---------- vägarna ----------


def test_music_routes(setup, settings, tmp_path) -> None:
    client, _, clip_id = setup
    listed = client.get("/campaign/music", params={"profile": P}).json()
    assert listed["moods"] == ["hype", "chaos", "calm", "sfx"]
    built_in = listed["tracks"]  # appens egna ljudeffekter (effektljud), i alla kampanjer
    assert {s["id"].split("/")[0] for s in built_in} == {"_effekter"}
    assert client.get("/campaign/music", params={"profile": "../x"}).status_code == 400
    assert client.get("/campaign/music").status_code == 400
    file = tone(tmp_path / "ton.wav")
    form = {"profile": P, "title": "Tone", "mood": "calm", "license": ""}
    answer = client.post(
        "/campaign/music", data=form, files={"file": ("ton.wav", file.read_bytes())}
    )
    assert answer.status_code == 400 and answer.json()["detail"] == "Write the song's license."
    bad = {**form, "profile": "finnsinte", "license": LICENSE}
    assert (
        client.post("/campaign/music", data=bad, files={"file": ("ton.wav", b"x")}).status_code
        == 400
    )
    answer = client.post(
        "/campaign/music",
        data={**form, "license": LICENSE},
        files={"file": ("ton.wav", file.read_bytes())},
    )
    assert answer.status_code == 200, answer.text
    song = answer.json()
    assert song["id"] == f"{P}/ton.wav" and song["url"] == f"/campaign/music/{P}/ton.wav/file"
    assert client.get("/campaign/music", params={"profile": P}).json()["tracks"] == [
        song,
        *built_in,
    ]
    assert client.get("/campaign/music", params={"clip_id": clip_id}).json()["tracks"] == [
        song,
        *built_in,
    ]
    assert (
        client.get(song["url"]).content
        == music_library.path(settings.root, song["id"]).read_bytes()
    )
    assert client.get(f"/campaign/music/{P}/..%2F..%2Fklipp.db/file").status_code == 404
    url = f"/campaign/music/{song['id']}"
    body = {"title": "New", "mood": "hype", "bpm": 100, "license": "CC-BY", "source_url": None}
    assert client.put(url, json={**body, "license": " "}).status_code == 400
    assert client.put(f"/campaign/music/{P}/finnsinte.wav", json=body).status_code == 404
    answer = client.put(url, json=body)
    assert answer.status_code == 200, answer.text
    assert (answer.json()["title"], answer.json()["license"]) == ("New", "CC-BY")
    assert client.delete(url).status_code == 405  # editorn raderar inga filer
    assert (settings.root / "musik" / P / "ton.wav").is_file()


def test_the_music_button_on_own_videos_saves_the_license(setup, settings, tmp_path) -> None:
    client, _, _ = setup
    file = tone(tmp_path / "ton.wav").read_bytes()
    answer = client.post(
        "/campaign/uploads/music",
        data={"profile": P, "mood": "chaos", "bpm": "140", "license": LICENSE},
        files={"file": ("ton.wav", file)},
    )
    assert answer.status_code == 201, answer.text
    [song] = music_library.load(settings.root, P)
    assert (song["mood"], song["bpm"], song["license"]) == ("chaos", 140, LICENSE)
    answer = client.post(
        "/campaign/uploads/music", data={"profile": P}, files={"file": ("b.wav", file)}
    )
    assert answer.status_code == 201, answer.text
    index = json.loads((settings.root / "musik" / "index.json").read_text())
    assert list(index) == [song["id"]]  # utan licens: ingen rad
    bad = {"profile": P, "mood": "loud", "license": LICENSE}
    assert (
        client.post(
            "/campaign/uploads/music", data=bad, files={"file": ("c.wav", file)}
        ).status_code
        == 400
    )
    assert not (settings.root / "musik" / P / "c.wav").exists()


def test_a13_music_auto_gives_a_music_track(setup, settings, tmp_path) -> None:
    client, _, clip_id = setup
    song = _add(settings.root, tmp_path, mood="calm")
    set_profile(settings, music="auto", music_mood="calm")
    r = _open(client, clip_id)["recipe"]
    music = [t for t in r["tracks"] if t["type"] == "music"]
    assert len(music) == 1 and music[0]["src"] == song["id"] and music[0]["duck"] is True
    assert r["schema"] == 2


def test_music_auto_without_a_song_gives_no_track(setup, settings) -> None:
    client, _, clip_id = setup
    set_profile(settings, music="auto", music_mood="calm")
    r = _open(client, clip_id)["recipe"]
    assert not [t for t in r["tracks"] if t["type"] == "music"]


def test_music_suggest_goes_through_brain(setup, settings, tmp_path, monkeypatch) -> None:
    client, _, clip_id = setup
    _open(client, clip_id)
    url = f"/campaign/clips/{clip_id}/edit/music-suggest"
    answer = client.post(url)
    assert answer.status_code == 400 and answer.json()["detail"] == "The music library is empty."
    tone(settings.root / "musik" / P / "utan.wav")  # utan licens: räknas inte
    assert client.post(url).status_code == 400
    song = _add(settings.root, tmp_path)
    brain = FakeBrain({"track_id": song["id"], "why": "Fast and loud."})
    monkeypatch.setattr(editor_api, "_brain", lambda settings: brain)
    assert client.post(url).json() == {"track_id": song["id"], "why": "Fast and loud."}
    assert (
        brain.calls[0]["purpose"] == "musikforslag"
        and brain.calls[0]["model"] == settings.review_model
    )
    brain.answer = {"track_id": "finnsinte", "why": "x"}
    assert client.post(url).status_code == 502


def test_media_routes(setup, settings, tmp_path) -> None:
    client, _, clip_id = setup
    _open(client, clip_id)
    url = f"/campaign/clips/{clip_id}/edit/media"
    png = _png(tmp_path / "bild.png").read_bytes()
    answer = client.post(url, files={"file": ("bild.png", png)})
    assert answer.status_code == 200, answer.text
    info = answer.json()
    assert client.get(url).json() == {"files": [info]}
    assert client.get(info["url"]).content == png
    assert client.get(f"/campaign/edit/media/{clip_id}/..%2Fklipp.db").status_code == 404
    assert client.post(url, files={"file": ("a.exe", b"x")}).status_code == 400
    video = make_clip(tmp_path / "b.mp4", size="64x64", seconds=1).read_bytes()
    assert client.post(url, files={"file": ("b.mp4", video)}).json()["kind"] == "video"


def test_a12_auto_cuts_of_fillers_is_one_version(setup, settings) -> None:
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    r["cuts"] = []
    r = client.put(
        f"/campaign/clips/{clip_id}/edit", json={"recipe": r, "base_version": r["version"]}
    ).json()["recipe"]
    url = f"/campaign/clips/{clip_id}/edit/auto-cuts"
    assert (
        client.post(url, json={"kind": "fillers", "base_version": r["version"] - 1}).status_code
        == 409
    )
    answer = client.post(url, json={"kind": "fillers", "base_version": r["version"]})
    assert answer.status_code == 200, answer.text
    new = answer.json()["recipe"]
    uh = next(w for w in _captions(new)["words"] if w["text"] == "uh")
    assert new["version"] == r["version"] + 1
    assert new["cuts"] == [{"start": uh["start"], "end": uh["end"], "why": "utfyllnad"}]
    assert recipe.load(clip_id, settings)["version"] == new["version"]
    pauses = client.post(url, json={"kind": "pauses", "base_version": new["version"]}).json()[
        "recipe"
    ]
    assert [c["why"] for c in pauses["cuts"]].count("paus") >= 1  # luckan 3,4-6,0 s
    assert (
        client.post(url, json={"kind": "words", "base_version": pauses["version"]}).status_code
        == 422
    )


def test_face_route_calls_face_track(setup, settings, monkeypatch) -> None:
    client, _, clip_id = setup
    _open(client, clip_id)
    calls = []
    monkeypatch.setattr(
        editor_api.face,
        "track",
        lambda video, start, end, step=0.2: (
            calls.append((video, start, end)) or [(1.0, 0.4), (1.2, 0.5)]
        ),
    )
    monkeypatch.setattr(editor_api.face, "smooth", lambda points, **_k: points)
    body = client.get(f"/campaign/clips/{clip_id}/edit/face", params={"start": 1, "end": 2}).json()
    assert body == {"points": [{"t": 1.0, "x": 0.4}, {"t": 1.2, "x": 0.5}]}
    assert calls[0][1:] == (1.0, 2.0)
