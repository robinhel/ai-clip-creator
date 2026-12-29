"""Editorns vägar: Editing-fliken, receptet med PUT, Klar, mallar och städningen. Testvideor görs med ffmpeg."""

from __future__ import annotations

import json
import shutil

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import (
    api,
    cleanup,
    editor,
    editor_api,
    finish,
    recipe,
    recipe_render,
    subtitles,
    timemap,
)
from campaign.cliplog import ClipLog
from campaign.profile import load_profile
from campaign.workflow import finish_vod

from clipsmith.models.transcript import Segment, Transcript, Word
from clipsmith.rendering import face
from clipsmith.rendering.clipper import split_box
from clipsmith.settings import CaptionConfig, ReframeConfig

from .conftest import PAKET, make_clip, make_overlay, needs_ffmpeg

pytestmark = needs_ffmpeg

RAW = "clip_01_no_way.mp4"
WORDS = [
    {"start": 0.5, "end": 0.9, "word": "Bro,"},
    {"start": 1.0, "end": 1.5, "word": "no"},
    {"start": 2.0, "end": 2.6, "word": "wei"},
    {"start": 3.0, "end": 3.4, "word": "uh"},
    {"start": 6.0, "end": 6.5, "word": "wow"},
]


@pytest.fixture
def setup(settings, monkeypatch):
    """Kampanjen med gränserna 3–12 s, overlay, ett färdigt klipp på 10 s med ordfil (start_s 100 i VOD:en)."""
    monkeypatch.setitem(finish.ENCODER_ARGS, "libx264", ["-c:v", "libx264", "-preset", "ultrafast"])
    config = (PAKET / "config.timmy.yaml").read_text(encoding="utf-8")
    config = config.replace("min_seconds: 15", "min_seconds: 3").replace(
        "max_seconds: 45", "max_seconds: 12"
    )
    (settings.root / "config.timmy.yaml").write_text(config, encoding="utf-8")
    profile_path = settings.profiles_dir / "skiimasktimmy.yaml"
    profile_path.write_text(
        profile_path.read_text(encoding="utf-8")
        .replace("min_seconds: 7 ", "min_seconds: 3 ")
        .replace("max_seconds: 60 ", "max_seconds: 12 "),
        encoding="utf-8",
    )
    make_overlay(settings.root / "overlays" / "skiimasktimmy.png")
    raw = make_clip(settings.out_dir / "123" / RAW, seconds=10)
    subtitles.save_words(
        raw, WORDS, CaptionConfig(enabled=True, style="box"), ReframeConfig(mode="center"), raw
    )
    picks = settings.work_dir / "123" / "picks.json"
    picks.parent.mkdir(parents=True)
    picks.write_text(
        json.dumps(
            [
                {
                    "candidate": {},
                    "pick": {
                        "start_offset_s": 100,
                        "end_offset_s": 110,
                        "title_es": "No way",
                        "score": 80,
                        "reason": "Hook.",
                    },
                }
            ]
        )
    )
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(1, "123", "skiimasktimmy", "Bodycam")
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    (result,) = finish_vod("123", profile, settings, log, game="Bodycam", review=False)
    log.update(result["id"], format="funny")
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    app = FastAPI()
    app.state.active_run_id = None
    app.include_router(api.router)
    app.include_router(editor_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app), log, result["id"]


def _vod(settings) -> None:
    """VOD:en (120 s) och transkriptet, med ord i VOD-tid."""
    make_clip(settings.work_dir / "123" / "123.mp4", size="320x180", seconds=120)
    words = [
        Word(98.5, 98.9, "Before", 1.0),
        *(Word(100 + w["start"], 100 + w["end"], w["word"], 1.0) for w in WORDS),
    ]
    transcript = Transcript("123", "en", [Segment(98.0, 107.0, "x", words)])
    (settings.work_dir / "123" / "transcript.json").write_text(
        transcript.to_json(), encoding="utf-8"
    )


def _open(client, clip_id) -> dict:
    response = client.post(f"/campaign/clips/{clip_id}/editing")
    assert response.status_code == 200, response.text
    return response.json()


def _put(client, clip_id, r, base=None):
    return client.put(
        f"/campaign/clips/{clip_id}/edit",
        json={"recipe": r, "base_version": r["version"] if base is None else base},
    )


# ---------- förvalt recept ----------


def test_the_default_recipe_keeps_the_same_pieces_as_finish(setup, settings, tmp_path) -> None:
    """A1 i receptet: förvalt recept har samma bitar som timemap.prepare (utfyllnadsordet uh bort)."""
    client, log, clip_id = setup
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    raw = settings.out_dir / "123" / RAW
    plan = timemap.prepare(
        raw, subtitles.load_words(raw, raw), 0.0, 10.0, profile, tmp_path / "x.ass"
    )
    assert plan is not None and plan["fillers_cut"] == 1
    r = recipe.default_recipe(log.get(clip_id), profile, settings)
    assert recipe.kept_pieces(r) == plan["pieces"]
    assert r["source"]["kind"] == "raw" and r["source"]["offset"] == 100.0
    assert [c["why"] for c in r["cuts"]] == ["utfyllnad"]
    captions = next(t for t in r["tracks"] if t["type"] == "captions")
    assert captions["preset"] == "box" and [w["text"] for w in captions["words"]][:2] == [
        "Bro,",
        "no",
    ]
    assert {t.get("role") for t in r["tracks"]} >= {"headline", "campaign_text", "campaign_overlay"}
    assert recipe.validate(r) == r


def test_the_default_recipe_with_a_hook_starts_with_it(setup, settings, tmp_path) -> None:
    _, log, clip_id = setup
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    raw = settings.out_dir / "123" / RAW
    subtitles.save_words(
        raw,
        WORDS,
        CaptionConfig(enabled=True, style="box"),
        ReframeConfig(mode="center"),
        raw,
        hook=[4.0, 5.5],
    )
    plan = timemap.prepare(
        raw, subtitles.load_words(raw, raw), 0.0, 10.0, profile, tmp_path / "x.ass"
    )
    assert plan["cold_open"]
    r = recipe.default_recipe(log.get(clip_id), profile, settings)
    assert r["cold_open"] == [4.0, 5.5]
    assert recipe.kept_pieces(r) == plan["pieces"]


def test_a_square_recipe_has_word_by_word_captions_in_the_middle(setup, settings) -> None:
    _, log, clip_id = setup
    raw = settings.out_dir / "123" / RAW
    subtitles.save_words(
        raw, WORDS, CaptionConfig(enabled=True, style="box"), ReframeConfig(mode="square"), raw
    )
    r = recipe.default_recipe(
        log.get(clip_id), load_profile("skiimasktimmy", settings.profiles_dir), settings
    )
    assert r["layout"]["mode"] == "square"
    captions = next(t for t in r["tracks"] if t["type"] == "captions")
    assert captions["preset"] == "ord-for-ord" and captions["position"]["y"] == 0.5
    assert recipe.validate(r) == r


def test_the_vod_is_the_source_when_it_exists(setup, settings) -> None:
    _, log, clip_id = setup
    _vod(settings)
    r = recipe.default_recipe(
        log.get(clip_id), load_profile("skiimasktimmy", settings.profiles_dir), settings
    )
    s = r["source"]
    assert (s["kind"], s["file"], s["in"], s["offset"]) == ("vod", "work/123/123.mp4", 100.0, 0.0)
    assert s["out"] == pytest.approx(110.0, abs=0.05) and s["max"] == pytest.approx(120.0, abs=0.1)


# ---------- Editing-fliken ----------


def test_open_list_and_close_editing(setup, settings) -> None:
    client, log, clip_id = setup
    status = log.get(clip_id)["status"]
    body = _open(client, clip_id)
    assert body["recipe"]["version"] == 1 and "ok" in body["check"]
    assert log.get(clip_id)["status"] == "redigeras"
    items = client.get("/campaign/editing", params={"profile": "skiimasktimmy"}).json()
    assert [(i["clip_id"], i["state"], i["version"]) for i in items] == [(clip_id, "not_opened", 1)]
    assert client.get("/campaign/editing", params={"profile": "other"}).json() == []
    info = client.get(f"/campaign/clips/{clip_id}/edit").json()
    assert info["recipe"]["clip_id"] == clip_id and info["check"]["rules"]
    assert info["editable"] is False and info["reason"] == "The clip is in Editing. Open it there."

    assert client.delete(f"/campaign/clips/{clip_id}/editing").status_code == 200
    assert log.get(clip_id)["status"] == status
    assert recipe.load(clip_id, settings) is None
    assert client.delete(f"/campaign/clips/{clip_id}/editing").status_code == 400


def test_a_rejected_clip_cannot_be_opened(setup) -> None:
    client, log, clip_id = setup
    log.update(clip_id, status="nekad")
    assert client.post(f"/campaign/clips/{clip_id}/editing").status_code == 400
    assert log.get(clip_id)["status"] == "nekad"


# ---------- PUT ----------


def test_put_normalizes_raises_the_version_and_refuses_an_old_base(setup, settings) -> None:
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    r["cuts"] = [
        {"start": 7.0, "end": 7.5, "why": "hand"},
        {"start": 7.5, "end": 8.0, "why": "hand"},
    ]
    response = _put(client, clip_id, r)
    assert response.status_code == 200, response.text
    saved = response.json()["recipe"]
    assert saved["version"] == 2
    assert [(c["start"], c["end"]) for c in saved["cuts"] if c["why"] == "hand"] == [(7.0, 8.0)]
    assert recipe.load(clip_id, settings) == saved
    old = _put(client, clip_id, r, base=1)
    assert old.status_code == 409
    assert recipe.load(clip_id, settings)["version"] == 2
    items = client.get("/campaign/editing").json()
    assert items[0]["state"] == "started" and items[0]["version"] == 2


def test_put_keeps_the_server_fields(setup, settings) -> None:
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    r["source"] = {**r["source"], "file": "../../etc/passwd", "max": 9999.0}
    r["clip_id"] = 999
    for t in r["tracks"]:
        if t["type"] == "image":
            t["src"] = "/etc/passwd"
    saved = _put(client, clip_id, r).json()["recipe"]
    assert saved["source"]["file"] == f"out/123/{RAW}" and saved["clip_id"] == clip_id
    assert (
        next(t for t in saved["tracks"] if t["type"] == "image")["src"]
        == "overlays/skiimasktimmy.png"
    )


def test_put_with_a_bad_recipe_gives_400(setup) -> None:
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    r["layout"]["mode"] = "spin"
    response = _put(client, clip_id, r)
    assert response.status_code == 400 and response.json()["detail"]


def test_moving_in_on_the_vod_fetches_words_and_keeps_edits_in_place(setup, settings) -> None:
    """Webben flyttar cuts, ord och textlager själv. Servern tar om orden och behåller rättade ord."""
    client, _, clip_id = setup
    _vod(settings)
    r = _open(client, clip_id)["recipe"]
    captions = next(t for t in r["tracks"] if t["type"] == "captions")
    r["source"]["in"] = 98.0
    for w in captions["words"]:  # som webben: samma ställe i källan
        w["start"], w["end"] = w["start"] + 2, w["end"] + 2
    captions["words"][2]["text"] = "way"
    captions["words"][2]["style"] = {"color": "#FF3B30"}
    r["cuts"] = [{"start": 7.0, "end": 7.5, "why": "hand"}]
    r["tracks"].append(
        {
            "id": "t1",
            "type": "text",
            "text": "hej",
            "start": 3.0,
            "end": 5.0,
            "transform": {"x": 0.5, "y": 0.3, "scale": 1, "rotate": 0},
        }
    )
    response = _put(client, clip_id, r)
    assert response.status_code == 200, response.text
    saved = response.json()["recipe"]
    words = next(t for t in saved["tracks"] if t["type"] == "captions")["words"]
    assert words[0]["text"] == "Before" and words[0]["start"] == pytest.approx(0.5)
    way = next(w for w in words if w["start"] == pytest.approx(4.0))
    assert way["text"] == "way" and way["style"] == {"color": "#FF3B30"}
    assert saved["cuts"] == [
        {"start": 7.0, "end": 7.5, "why": "hand"}
    ]  # inte flyttade en gång till
    t1 = next(t for t in saved["tracks"] if t["id"] == "t1")
    assert (t1["start"], t1["end"]) == (3.0, 5.0)


def test_frame_ignores_the_version_parameter(setup, settings, monkeypatch) -> None:
    client, _, clip_id = setup
    _open(client, clip_id)
    seen: list = []

    def frame(r, clip, profile, s, t, out, size):
        seen.append((t, size))
        out.write_bytes(b"\x89PNG")

    monkeypatch.setattr(recipe_render, "frame", frame)
    response = client.get(
        f"/campaign/clips/{clip_id}/edit/frame", params={"t": 1.5, "w": 540, "h": 960, "v": 3}
    )
    assert response.status_code == 200 and response.headers["content-type"] == "image/png"
    assert seen == [(1.5, (540, 960))]


# ---------- Klar ----------


def _fake_render(settings, monkeypatch) -> list:
    calls: list = []

    def render(r, clip, profile, s, out):
        calls.append(r["version"])
        shutil.copy(settings.out_dir / "123" / "klara" / RAW, out)
        return {"overlay_applied": True, "text_applied": True, "recipe_version": r["version"]}

    monkeypatch.setattr(recipe_render, "render", render)
    return calls


def test_done_renders_and_moves_a_green_clip_to_ready_to_post(setup, settings, monkeypatch) -> None:
    client, log, clip_id = setup
    calls = _fake_render(settings, monkeypatch)
    r = _open(client, clip_id)["recipe"]
    r["source"]["in"] = 0.5
    r = _put(client, clip_id, r).json()["recipe"]
    response = client.post(f"/campaign/clips/{clip_id}/edit/done")
    assert response.status_code == 200, response.text
    assert response.json()["moved_to"] == "posta"
    clip = log.get(clip_id)
    assert clip["status"] == "godkand" and clip["problems"] == []
    assert (clip["start_s"], clip["end_s"]) == (100.5, pytest.approx(110.0, abs=0.05))
    assert calls == [r["version"]]
    assert recipe.load(clip_id, settings)["rendered_version"] == r["version"]
    # B10: den gamla dialogen kan inte ändra klippet längre
    info = client.get(f"/campaign/clips/{clip_id}/edit").json()
    assert info["reason"] == "The clip was made in the editor. Open it in Editing."
    assert info["recipe"] is None and "check" not in info  # bara i Editing
    assert client.post(f"/campaign/clips/{clip_id}/edit", json={"title": "New"}).status_code == 400
    # och kan öppnas i editorn igen med samma recept
    assert _open(client, clip_id)["recipe"]["version"] == r["version"]


def test_done_without_a_format_goes_to_review(setup, settings, monkeypatch) -> None:
    client, log, clip_id = setup
    _fake_render(settings, monkeypatch)
    log.update(clip_id, format=None)
    _open(client, clip_id)
    response = client.post(f"/campaign/clips/{clip_id}/edit/done")
    assert response.status_code == 200 and response.json()["moved_to"] == "granska"
    assert log.get(clip_id)["status"] == "renderad"


def test_done_is_refused_while_a_rule_is_red(setup, settings, monkeypatch) -> None:
    """A8: Klar är spärrad när texten ligger utanför säker zon."""
    client, log, clip_id = setup
    calls = _fake_render(settings, monkeypatch)
    r = _open(client, clip_id)["recipe"]
    next(t for t in r["tracks"] if t["type"] == "captions")["position"]["y"] = 0.95
    body = _put(client, clip_id, r).json()
    assert body["check"]["ok"] is False
    assert client.post(f"/campaign/clips/{clip_id}/edit/done").status_code == 400
    assert calls == [] and log.get(clip_id)["status"] == "redigeras"


def test_done_gives_409_while_a_run_or_another_edit_runs(setup, settings, monkeypatch) -> None:
    client, _, clip_id = setup
    _fake_render(settings, monkeypatch)
    _open(client, clip_id)
    client.app.state.active_run_id = 7
    assert client.post(f"/campaign/clips/{clip_id}/edit/done").status_code == 409
    client.app.state.active_run_id = None
    editor.lock.acquire()
    try:
        assert client.post(f"/campaign/clips/{clip_id}/edit/done").status_code == 409
    finally:
        editor.lock.release()


WRITES = [
    (method, route.path)
    for route in editor_api.router.routes
    for method in route.methods
    if method not in ("GET", "HEAD")
]


@pytest.mark.parametrize("method, path", WRITES)
def test_writes_need_the_api_key(setup, monkeypatch, method, path) -> None:
    client, _, clip_id = setup
    monkeypatch.setenv("CLIPSMITH_API_KEY", "hemlig")
    url = path.replace("{clip_id}", str(clip_id)).replace("{template_id}", "1")
    assert client.request(method, url, json={}).status_code == 401


def test_all_write_routes_are_tested() -> None:
    assert len(WRITES) >= 10


# ---------- städningen ----------


def test_the_vod_is_kept_while_a_clip_is_in_editing(setup, settings) -> None:
    client, log, clip_id = setup
    _vod(settings)
    _open(client, clip_id)
    result = cleanup.remove_vods(settings, "skiimasktimmy", True, lambda *a: False)
    assert result["removed"] == [] and result["skipped"][0]["vod_id"] == "123"
    assert (settings.work_dir / "123" / "123.mp4").exists()
    client.delete(f"/campaign/clips/{clip_id}/editing")
    assert cleanup.remove_vods(settings, "skiimasktimmy", True, lambda *a: False)["removed"]


def test_deleting_the_clip_removes_its_recipe(setup, settings) -> None:
    client, _, clip_id = setup
    _open(client, clip_id)
    cleanup.delete_clip(settings, clip_id)
    assert recipe.load(clip_id, settings) is None


# ---------- mallar, förval och Claude ----------


@pytest.mark.parametrize("how", ["put", "template"])
def test_the_face_is_searched_before_the_lock_and_only_in_the_saved_source(
    setup, settings, monkeypatch, how
) -> None:
    """Sökningen tar många sekunder, och låset delas av alla klipp."""
    client, _, clip_id = setup
    _vod(settings)
    r = _open(client, clip_id)["recipe"]
    asked = []

    def find(video, *spans, **_):
        asked.append((video, editor_api._recipe_lock.locked()))
        return [(0.0, (0.7, 0.5, 0.5))]

    face._typical.cache_clear()
    monkeypatch.setattr(face, "_faces", find)
    own = settings.root / "own.mp4"
    shutil.copy(settings.work_dir / "123" / "123.mp4", own)
    if how == "put":
        source = {**r["source"], "file": str(own)}
        answer = _put(
            client, clip_id, {**r, "source": source, "layout": {**r["layout"], "mode": "split"}}
        )
    else:
        part = {"layout": {"mode": "split"}}
        saved = client.post("/campaign/edit/templates", json={"name": "Split", "part": part}).json()
        answer = client.post(
            f"/campaign/edit/templates/{saved['id']}/apply", json={"clip_ids": [clip_id]}
        )
    face._typical.cache_clear()
    assert answer.status_code == 200, answer.text
    assert {(video.resolve(), locked) for video, locked in asked} == {
        ((settings.work_dir / "123" / "123.mp4").resolve(), False)
    }
    new = recipe.load(clip_id, settings)
    box = split_box(320, 180, (0.7, 0.5, 0.5))
    assert new["layout"]["mode"] == "split" and new["source"]["file"] == r["source"]["file"]
    assert new["layout"]["game"] == [round(v / (320, 180)[i % 2], 4) for i, v in enumerate(box)]

    # rutan finns: nästa sparning söker inte igen
    asked.clear()
    kept = _put(client, clip_id, new)
    assert kept.status_code == 200 and asked == []

    # redan i split, men rutan har fel form: servern söker på nytt, också det före låset
    wrong = {**kept.json()["recipe"], "layout": {**new["layout"], "game": [0, 0, 1, 1]}}
    face._typical.cache_clear()
    fixed = _put(client, clip_id, wrong)
    face._typical.cache_clear()
    assert fixed.json()["recipe"]["layout"]["game"] == new["layout"]["game"]
    assert [locked for _, locked in asked] == [False]


def test_a_save_after_cancel_during_the_face_search_changes_nothing(
    setup, settings, monkeypatch
) -> None:
    client, log, clip_id = setup
    _vod(settings)
    r = _open(client, clip_id)["recipe"]

    def cancel(*_, **__):
        log.update(clip_id, status="renderad")
        return []

    face._typical.cache_clear()
    monkeypatch.setattr(face, "_faces", cancel)
    answer = _put(client, clip_id, {**r, "layout": {**r["layout"], "mode": "split"}})
    face._typical.cache_clear()
    assert (answer.status_code, answer.json()["detail"]) == (400, editor_api.NOT_IN_EDITING)
    assert recipe.load(clip_id, settings) == r


@pytest.mark.parametrize(
    "broken", [{"layout": None}, {"layout": {"mode": "split"}, "source": None}]
)
def test_a_template_without_a_layout_skips_a_broken_recipe(setup, settings, broken) -> None:
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    recipe.save({**r, **broken}, settings)
    part = {"captions": {"words_per_page": 2}}
    saved = client.post("/campaign/edit/templates", json={"name": "Text", "part": part}).json()
    answer = client.post(
        f"/campaign/edit/templates/{saved['id']}/apply", json={"clip_ids": [clip_id]}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["applied"] == [] and answer.json()["skipped"][0]["clip_id"] == clip_id


def test_templates_save_apply_and_delete(setup, settings) -> None:
    client, _, clip_id = setup
    _open(client, clip_id)
    part = {"captions": {"preset": "karaoke", "animation": "karaoke", "words_per_page": 2}}
    saved = client.post("/campaign/edit/templates", json={"name": "Min mall", "part": part})
    assert saved.status_code == 200, saved.text
    template_id = saved.json()["id"]
    assert [t["name"] for t in client.get("/campaign/edit/templates").json()["templates"]] == [
        "Min mall"
    ]
    applied = client.post(
        f"/campaign/edit/templates/{template_id}/apply", json={"clip_ids": [clip_id]}
    )
    assert applied.status_code == 200, applied.text
    r = recipe.load(clip_id, settings)
    captions = next(t for t in r["tracks"] if t["type"] == "captions")
    assert (captions["preset"], captions["words_per_page"], r["version"]) == ("karaoke", 2, 2)
    assert (
        client.post(
            "/campaign/edit/templates", json={"name": "x", "part": {"audio": {}}}
        ).status_code
        == 400
    )
    assert client.delete(f"/campaign/edit/templates/{template_id}").status_code == 200
    assert client.get("/campaign/edit/templates").json()["templates"] == []


def test_presets_and_fonts(setup) -> None:
    client, _, _ = setup
    body = client.get("/campaign/edit/presets").json()
    assert {"box", "gul-aktiv", "vit-klassisk", "karaoke", "ord-for-ord"} <= {
        p["id"] for p in body["presets"]
    }
    assert {f["name"] for f in body["fonts"]} == {
        "Montserrat",
        "DM Serif Display",
        "Poppins",
        "Anton",
        "Bebas Neue",
        "Luckiest Guy",
        "Bangers",
    }
    font = client.get(body["fonts"][0]["url"])
    assert font.status_code == 200 and len(font.content) > 1000


@pytest.mark.parametrize(
    "name", ["..%2Fapi.py", "..%2F..%2Fpyproject.toml", "%2E%2E%2Frecipe.py", "../api.py"]
)
def test_fonts_cannot_leave_the_folder(setup, name) -> None:
    client, _, _ = setup
    assert client.get(f"/campaign/edit/fonts/{name}").status_code == 404


@pytest.mark.parametrize("file", ["../outside.mp4", "/etc/hosts", "out/../../outside.mp4"])
def test_the_source_cannot_leave_the_root(setup, settings, file) -> None:
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    shutil.copy(settings.out_dir / "123" / RAW, settings.root.parent / "outside.mp4")
    recipe.save({**r, "source": {**r["source"], "file": file}}, settings)
    assert client.get(f"/campaign/clips/{clip_id}/edit/source").status_code == 404


class FakeBrain:
    available = True

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def ask(self, **kwargs):
        self.calls.append(kwargs)
        return self.answer


def test_headline_suggestions_are_checked(setup, monkeypatch) -> None:
    client, _, clip_id = setup
    _open(client, clip_id)
    texts = ["He did not see that coming", "wait for it guys", "Bro said no way", "He said it all"]
    options = [{"headline": t, "question": "What?", "answer": "wow"} for t in texts]
    options[3]["question"] = ""  # öppnar ingen fråga
    brain = FakeBrain({"headlines": options})
    monkeypatch.setattr(editor_api, "_brain", lambda settings: brain)
    response = client.post(f"/campaign/clips/{clip_id}/edit/headlines")
    assert response.status_code == 200, response.text
    assert response.json()["suggestions"] == ["He did not see that coming", "Bro said no way"]
    assert response.json()["warning"] == "" and len(brain.calls) == 1
    brain.answer = {"headlines": options[3:]}
    response = client.post(f"/campaign/clips/{clip_id}/edit/headlines")
    assert response.json()["suggestions"] == ["He said it all"]
    assert "open a question" in response.json()["warning"] and len(brain.calls) == 3


def test_headline_suggestions_in_split_may_be_a_sentence_and_follow_the_campaign(
    setup, settings, monkeypatch
) -> None:
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    config = settings.root / "config.timmy.yaml"
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            "\nllm:\n", "\nllm:\n  instructions: Say Bodycam.\n"
        ),
        encoding="utf-8",
    )
    assert "Say Bodycam." in config.read_text(encoding="utf-8")
    text = "What he saw in the DARK behind the old house 😳"  # 9 ord och emojin
    brain = FakeBrain({"headlines": [{"headline": text, "question": "What?", "answer": "wow"}]})
    monkeypatch.setattr(editor_api, "_brain", lambda settings: brain)
    for mode, found in (("split", [text]), ("square", [])):
        recipe.save({**r, "layout": {**r["layout"], "mode": mode}}, settings)
        answer = client.post(f"/campaign/clips/{clip_id}/edit/headlines")
        assert answer.status_code == 200 and answer.json()["suggestions"] == found
    # första anropet i split, sedan det första och det nya försöket i square
    assert len(brain.calls) == 3 and all("Say Bodycam." in call["system"] for call in brain.calls)


def test_keywords_are_word_indices(setup, monkeypatch) -> None:
    client, _, clip_id = setup
    _open(client, clip_id)
    monkeypatch.setattr(
        editor_api, "_brain", lambda settings: FakeBrain({"indices": [1, 99, -1, 1]})
    )
    response = client.post(f"/campaign/clips/{clip_id}/edit/keywords")
    assert response.status_code == 200 and response.json() == {"indices": [1]}


def test_chat_counts_from_the_vod_chat(setup, settings) -> None:
    client, _, clip_id = setup
    _open(client, clip_id)
    messages = [
        {
            "time_in_seconds": t,
            "message": "x",
            "author": "a",
            "is_clip_command": False,
            "hype_emote_count": 0,
        }
        for t in (100.2, 100.4, 104.0)
    ]
    (settings.work_dir / "123" / "chat.json").write_text(
        json.dumps({"video_id": "123", "messages": messages})
    )
    body = client.get(
        f"/campaign/clips/{clip_id}/edit/chat", params={"start": 0, "end": 10, "buckets": 5}
    ).json()
    assert body["counts"] == [2, 0, 1, 0, 0]


# ---------- fixrunda 1 ----------


def _captions(r: dict) -> dict:
    return next(t for t in r["tracks"] if t["type"] == "captions")


def test_trimming_shorter_fixes_words_cold_open_and_texts(setup) -> None:
    """Webben flyttar men tar inte bort det som hamnar utanför. Servern tar om orden och klipper resten."""
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    r["source"]["in"], r["source"]["out"] = 2.0, 8.0  # 6 s kvar
    for w in _captions(r)["words"]:  # som webben: samma ställe i källan
        w["start"], w["end"] = round(w["start"] - 2, 3), round(w["end"] - 2, 3)
    _captions(r)["words"].append({"text": "late", "start": 9.5, "end": 9.8})  # utanför
    r["cold_open"] = [4.5, 7.0]
    r["tracks"] += [
        {"id": "t1", "type": "text", "text": "gone", "start": 6.5, "end": 8.0},
        {"id": "t2", "type": "text", "text": "kept", "start": 1.0, "end": 9.0},
    ]
    response = _put(client, clip_id, r)
    assert response.status_code == 200, response.text
    saved = response.json()["recipe"]
    assert [(w["text"], w["start"]) for w in _captions(saved)["words"]] == [
        ("wei", 0.0),
        ("uh", 1.0),
        ("wow", 4.0),
    ]
    assert saved["cold_open"] == [4.5, 6.0]
    assert [t["id"] for t in saved["tracks"] if t["type"] == "text" and not t.get("role")] == ["t2"]


def test_a_cold_open_outside_the_clip_is_removed(setup) -> None:
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    r["source"]["out"] = 5.0
    r["cold_open"] = [6.0, 8.0]
    response = _put(client, clip_id, r)
    assert response.status_code == 200, response.text
    assert response.json()["recipe"]["cold_open"] is None


def test_a_broken_transcript_keeps_the_old_words(setup, settings) -> None:
    client, _, clip_id = setup
    _vod(settings)
    r = _open(client, clip_id)["recipe"]
    (settings.work_dir / "123" / "transcript.json").write_text("{trasig", encoding="utf-8")
    r["source"]["in"] = 101.0
    for w in _captions(r)["words"]:  # som webben
        w["start"], w["end"] = round(w["start"] - 1, 3), round(w["end"] - 1, 3)
    response = _put(client, clip_id, r)
    assert response.status_code == 200, response.text
    texts = [w["text"] for w in _captions(response.json()["recipe"])["words"]]
    assert texts == ["no", "wei", "uh", "wow"]  # Bro, låg före det nya in


def test_get_edit_says_if_the_headline_is_shown(setup, settings) -> None:
    client, _, clip_id = setup
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    info = client.get(f"/campaign/clips/{clip_id}/edit").json()
    assert info["headline_shown"] is bool(profile.hook_text)
    assert info["recipe"] is None and "check" not in info


def test_patch_on_a_clip_in_editing_gives_400(setup) -> None:
    client, log, clip_id = setup
    _open(client, clip_id)
    response = client.patch(f"/campaign/clips/{clip_id}", json={"status": "godkand"})
    assert response.status_code == 400, response.text
    assert log.get(clip_id)["status"] == "redigeras"


def test_put_while_the_clip_renders_gives_409_and_done_keeps_a_late_put(
    setup, settings, monkeypatch
) -> None:
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    editor.editing = clip_id
    try:
        assert _put(client, clip_id, r).status_code == 409
    finally:
        editor.editing = None

    def render(rendering, clip, profile, s, out):
        late = recipe.load(clip_id, settings)  # en PUT som hann före låset
        recipe.save({**late, "version": late["version"] + 1, "cuts": []}, settings)
        shutil.copy(settings.out_dir / "123" / "klara" / RAW, out)
        return {"overlay_applied": True, "text_applied": True}

    monkeypatch.setattr(recipe_render, "render", render)
    assert client.post(f"/campaign/clips/{clip_id}/edit/done").status_code == 200
    saved = recipe.load(clip_id, settings)
    assert (saved["version"], saved["rendered_version"], saved["cuts"]) == (2, 1, [])


def test_opening_again_without_the_vod_makes_a_new_recipe(setup, settings) -> None:
    client, log, clip_id = setup
    _vod(settings)
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    old = recipe.default_recipe(log.get(clip_id), profile, settings)
    recipe.save({**old, "version": 5, "rendered_version": 5}, settings)
    (settings.work_dir / "123" / "123.mp4").unlink()  # städad
    r = _open(client, clip_id)["recipe"]
    assert r["version"] == 1 and r["source"]["kind"] == "raw"


def test_put_keeps_the_format_and_refuses_a_bad_font(setup) -> None:
    client, _, clip_id = setup
    r = _open(client, clip_id)["recipe"]
    original = r["format"]
    r["format"] = {"width": 4000, "height": 4000, "fps": 60}
    saved = _put(client, clip_id, r).json()["recipe"]
    assert saved["format"] == original
    _captions(saved)["style"]["font"] = {"name": "Montserrat"}
    response = _put(client, clip_id, saved)
    assert response.status_code == 400 and "font" in response.json()["detail"]
