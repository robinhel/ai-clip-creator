"""Läget General (_ingen): klipp utan riktig kampanj kan göras, godkännas och postas, med en egen profil
under Settings. Påhittad Twitch och yt-dlp, inga riktiga anrop."""

# ruff: noqa: F811  (fixturerna importeras)
from __future__ import annotations

import json
import shutil
import struct

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, profiles_api, schedule
from campaign.caption import build_caption, check_caption
from campaign.cliplog import ClipLog
from campaign.profile import load_profile
from campaign.rules import NO_CAMPAIGN, check_clip

from .conftest import PAKET, make_clip, needs_ffmpeg
from .test_link import URL, ydl  # noqa: F401  (fixture)

KEY = {"X-Api-Key": "nyckel"}
GREEN = {"width": 1080, "height": 1920, "duration": 20.0, "has_audio": True}


@pytest.fixture
def general(settings):
    shutil.copy(PAKET / "profiles" / "_ingen.yaml", settings.profiles_dir / "_ingen.yaml")
    shutil.copy(PAKET / "config.live.yaml", settings.root / "config.live.yaml")
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    settings.anthropic_api_key = "test"
    settings.opper_api_key = "test"
    return settings


@pytest.fixture
def client(general, tmp_path, monkeypatch, fake_twitch):
    from clipsmith.db.session import init_db

    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    init_db(tmp_path / "clipsmith.db")
    monkeypatch.setattr(api.estimate, "disk_gb", lambda path: (100.0, 228.0))
    app = FastAPI()
    app.state.active_run_id = None
    app.include_router(api.router)
    app.include_router(profiles_api.router)
    app.dependency_overrides[api.get_settings] = lambda: general
    return TestClient(app)


@pytest.fixture
def started(monkeypatch) -> list:
    calls: list = []
    monkeypatch.setattr(api, "run_campaign_vod", lambda *a, **k: calls.append((a, k)))
    return calls


def _clip(general, status: str = "renderad") -> tuple[ClipLog, int]:
    log = ClipLog(general.data_dir / "klipp.db")
    path = general.out_dir / "555_live_1" / "klipp.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"mp4")
    clip_id = log.add(vod_id="555_live_1", profile=NO_CAMPAIGN, file=str(path), title="t",
                      caption="Speed goes bananas", status=status, problems=[])
    return log, clip_id


def _png(width: int, height: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + struct.pack(">II", width, height) + b"\x08\x06\x00\x00\x00"


# ---------- regelkontrollen ----------


def test_a_general_clip_with_a_green_check_has_no_problems(general) -> None:
    profile = load_profile(NO_CAMPAIGN, general.profiles_dir)
    assert check_clip(GREEN, {}, profile, "Speed goes bananas") == ([], [])


def test_a_caption_with_a_forbidden_word_is_red_for_every_profile(general) -> None:
    path = general.profiles_dir / "_ingen.yaml"
    path.write_text(path.read_text() + "forbidden_words: [Gamble, bet365]\n")
    profile = load_profile(NO_CAMPAIGN, general.profiles_dir)
    assert profile.forbidden_words == ["Gamble", "bet365"]
    problems = check_caption("Time to GAMBLE again", profile)
    assert problems == ["Caption has a forbidden word: GAMBLE. Remove it."]
    assert check_caption("Gambler's luck", profile) == []  # bara hela ord
    problems, _ = check_clip(GREEN, {}, profile, "bet365 time")
    assert problems == ["Caption has a forbidden word: bet365. Remove it."]
    assert load_profile("skiimasktimmy", general.profiles_dir).forbidden_words == []  # tom lista som standard


def test_forbidden_words_must_be_a_list_of_text(general) -> None:
    path = general.profiles_dir / "_ingen.yaml"
    path.write_text(path.read_text() + "forbidden_words: gamble\n")
    with pytest.raises(SystemExit, match="forbidden_words"):
        load_profile(NO_CAMPAIGN, general.profiles_dir)


# ---------- godkänna och posta ----------


def test_a_general_clip_can_be_approved_scheduled_and_posted(client, general) -> None:
    log, clip_id = _clip(general)
    answer = client.patch(f"/campaign/clips/{clip_id}", json={"status": "godkand"}, headers=KEY)
    assert (answer.status_code, answer.json()["status"]) == (200, "godkand")
    for platform in ("youtube", "tiktok"):
        assert schedule.clip_file(general, log.get(clip_id), platform).name == "klipp.mp4"
    answer = client.post(f"/campaign/clips/{clip_id}/posts",
                         json={"platform": "tiktok", "url": "https://www.tiktok.com/@a/video/1"}, headers=KEY)
    assert answer.status_code == 201, answer.text
    assert [p["platform"] for p in log.posts(clip_id)] == ["tiktok"]


def test_a_general_clip_with_problems_still_cannot_be_approved_or_scheduled(client, general) -> None:
    log, clip_id = _clip(general)
    log.update(clip_id, problems=["Caption has a forbidden word: gamble. Remove it."])
    answer = client.patch(f"/campaign/clips/{clip_id}", json={"status": "godkand"}, headers=KEY)
    assert answer.status_code == 400
    log.update(clip_id, status="godkand")  # även om klippet på något sätt blivit godkänt
    with pytest.raises(schedule.ScheduleError, match="problems"):
        schedule.clip_file(general, log.get(clip_id), "tiktok")


def test_the_clip_list_shows_general_clips(client, general) -> None:
    _, clip_id = _clip(general)
    for params in ({"profile": NO_CAMPAIGN}, {}):
        ids = [c["id"] for c in client.get("/campaign/clips", params=params, headers=KEY).json()]
        assert ids == [clip_id]


# ---------- körningar ----------


def test_a_link_from_any_site_starts_a_general_run(client, general, started, ydl) -> None:
    answer = client.post("/campaign/runs", json={"profile": NO_CAMPAIGN, "url": URL}, headers=KEY)
    assert answer.status_code == 201, answer.text
    assert [a[2] for a, _ in started] == [NO_CAMPAIGN]
    assert ClipLog(general.data_dir / "klipp.db").runs()[0]["profile"] == NO_CAMPAIGN


def test_a_vod_from_any_channel_starts_a_general_run(client, general, started) -> None:
    answer = client.post("/campaign/runs", json={"profile": NO_CAMPAIGN, "vod_id": "2925991945"}, headers=KEY)
    assert answer.status_code == 201, answer.text
    assert answer.json()["channel"] == "skiimasktimmy"  # VOD:ens kanal, inte en kampanjs
    run = ClipLog(general.data_dir / "klipp.db").runs()[0]
    assert (run["profile"], run["channel_name"]) == (NO_CAMPAIGN, "SkiiMaskTimmy")


def test_other_hidden_campaigns_are_still_not_found(client, general, started) -> None:
    shutil.copy(general.profiles_dir / "_ingen.yaml", general.profiles_dir / "_annan.yaml")
    answer = client.post("/campaign/runs", json={"profile": "_annan", "vod_id": "2925991945"}, headers=KEY)
    assert answer.status_code == 404
    assert started == []


# ---------- inställningar ----------


def test_general_settings_are_read_and_saved_with_the_comments_kept(client, general) -> None:
    before = client.get("/campaign/general/settings", headers=KEY)
    assert before.status_code == 200
    assert before.json() == {"active": True, "forbidden_words": [], "overlay": {"required": False, "file": None, "has_image": False},
                             "caption": {"template": "{title}", "hashtags": []}}
    body = {"forbidden_words": ["gamble", "casino"], "overlay": {"required": False, "file": None},
            "caption": {"template": "{title} | clips", "hashtags": ["#clips", "gaming"]}}
    saved = client.put("/campaign/general/settings", json=body, headers=KEY)
    assert saved.status_code == 200, saved.text
    want = {**body, "active": True, "overlay": {"required": False, "file": None, "has_image": False},
            "caption": {"template": "{title} | clips", "hashtags": ["#clips", "#gaming"]}}
    assert saved.json() == want
    assert client.get("/campaign/general/settings", headers=KEY).json() == want
    text = (general.profiles_dir / "_ingen.yaml").read_text()
    assert "# 9:16 ur mitten" in text  # kommentaren på raden clipsmith_config finns kvar
    profile = load_profile(NO_CAMPAIGN, general.profiles_dir)
    assert (profile.forbidden_words, profile.hashtags) == (["gamble", "casino"], ["#clips", "#gaming"])


@pytest.mark.parametrize("change", [
    {"caption": {"template": "{title} {streamer}", "hashtags": []}},
    {"caption": {"template": "{title", "hashtags": []}},
    {"caption": {"template": "{title}", "hashtags": ["two words"]}},
    {"forbidden_words": ["x" * 41]},
    {"forbidden_words": [""]},
    {"overlay": {"required": True, "file": None}},
    {"overlay": {"required": True, "file": "../.env"}},
    {"overlay": {"required": True, "file": "overlays/finns_inte.png"}},
])
def test_bad_general_settings_are_refused_and_nothing_is_written(client, general, change) -> None:
    before = (general.profiles_dir / "_ingen.yaml").read_text()
    body = {"forbidden_words": [], "overlay": {"required": False, "file": None},
            "caption": {"template": "{title}", "hashtags": []}, **change}
    answer = client.put("/campaign/general/settings", json=body, headers=KEY)
    assert answer.status_code in (400, 422), answer.text
    assert (general.profiles_dir / "_ingen.yaml").read_text() == before


def test_general_settings_need_the_api_key(client) -> None:
    body = {"forbidden_words": [], "overlay": {"required": False, "file": None},
            "caption": {"template": "{title}", "hashtags": []}}
    assert client.put("/campaign/general/settings", json=body).status_code == 401
    assert client.post("/campaign/general/overlay", files={"file": ("o.png", _png(1080, 1920))}).status_code == 401


def test_an_overlay_is_uploaded_for_general_and_can_be_turned_on(client, general) -> None:
    answer = client.post("/campaign/general/overlay", files={"file": ("o.png", _png(1080, 1920), "image/png")},
                         headers=KEY)
    assert answer.status_code == 200, answer.text
    # bara bilden: profilen är orörd, så overlay av förblir av tills Robin slår på den
    assert answer.json()["overlay"] == {"required": False, "file": None, "has_image": True}
    assert load_profile(NO_CAMPAIGN, general.profiles_dir).overlay_file is None
    assert (general.root / "overlays" / "_ingen.png").read_bytes() == _png(1080, 1920)
    # has_image från svaret följer med, som webben skickar det: PUT bryr sig inte om fältet
    body = {**answer.json(), "overlay": {"required": True, "file": "overlays/_ingen.png", "has_image": False}}
    on = client.put("/campaign/general/settings", json=body, headers=KEY)
    assert on.status_code == 200, on.text
    profile = load_profile(NO_CAMPAIGN, general.profiles_dir)
    assert (profile.overlay_required, profile.overlay_file) == (True, "overlays/_ingen.png")
    off = client.put("/campaign/general/settings", json={**body, "overlay": {"required": False, "file": None}},
                     headers=KEY)
    assert off.json()["overlay"] == {"required": False, "file": None, "has_image": True}  # av: ingen overlay i klippen


def test_a_bad_overlay_is_refused(client, general) -> None:
    answer = client.post("/campaign/general/overlay", files={"file": ("o.png", b"not a png", "image/png")},
                         headers=KEY)
    assert answer.status_code == 400
    answer = client.post("/campaign/general/overlay", files={"file": ("o.png", _png(500, 500), "image/png")},
                         headers=KEY)
    assert answer.status_code == 400
    assert not (general.root / "overlays" / "_ingen.png").exists()


# ---------- toppklipp ----------


def test_general_winners_are_all_campaigns_top_clips_most_views_first(client, general) -> None:
    folder = general.data_dir / "viral"
    folder.mkdir(parents=True)
    clips = [{"url": "https://x/1", "video_url": "v1", "title": "a", "views": 10, "campaign": "one", "id": "1"},
             {"url": "https://x/2", "video_url": "v2", "title": "b", "views": 900, "campaign": "two", "id": "2"},
             {"url": None, "title": "no link", "views": 5000, "campaign": "two", "id": "3"}]
    (folder / "_general.json").write_text(json.dumps(clips))
    answer = client.get("/campaign/general/winners", headers=KEY)
    assert answer.status_code == 200
    assert answer.json() == [
        {"url": "https://x/2", "video_url": "v2", "title": "b", "views": 900, "campaign": "two"},
        {"url": "https://x/1", "video_url": "v1", "title": "a", "views": 10, "campaign": "one"},
    ]


def test_general_winners_are_empty_without_the_list(client) -> None:
    assert client.get("/campaign/general/winners", headers=KEY).json() == []


# ---------- chatten ----------


def test_the_chat_takes_general(client, general, monkeypatch) -> None:
    from campaign import chat

    seen = []

    def send(settings, profile, **kwargs):
        seen.append(profile)
        return chat.Chats(settings.data_dir / "klipp.db").add_turn(None, profile, [
            {"role": "user", "text": "funny", "created": "2026-12-03T10:00:00+00:00"}])

    monkeypatch.setattr(chat, "send", send)
    assert client.get(f"/campaign/profiles/{NO_CAMPAIGN}/material", headers=KEY).json() == []
    assert client.get(f"/campaign/profiles/{NO_CAMPAIGN}/chats", headers=KEY).json() == []
    answer = client.post(f"/campaign/profiles/{NO_CAMPAIGN}/chats", json={"message": "funny"}, headers=KEY)
    assert answer.status_code == 201, answer.text
    assert (seen, answer.json()["profile"]) == ([NO_CAMPAIGN], NO_CAMPAIGN)
    assert client.get("/campaign/profiles/_annan/chats", headers=KEY).status_code == 404



# ---------- egna videor ----------


def test_upload_options_take_general(client) -> None:
    answer = client.get("/campaign/uploads/options", params={"profile": NO_CAMPAIGN}, headers=KEY)
    assert answer.status_code == 200, answer.text
    assert (answer.json()["overlay_locked"], answer.json()["min_seconds"]) == (False, 5)
    assert client.get("/campaign/uploads/options", params={"profile": "_annan"}, headers=KEY).status_code == 400


@needs_ffmpeg
def test_an_own_video_becomes_a_general_clip_that_can_be_approved(client, general, tmp_path, monkeypatch) -> None:
    from campaign import finish

    monkeypatch.setitem(finish.ENCODER_ARGS, "libx264", ["-c:v", "libx264", "-preset", "ultrafast"])
    source = make_clip(tmp_path / "egen.mov", size="1920x1080", seconds=6)
    with source.open("rb") as file:
        answer = client.post("/campaign/uploads", files={"file": (source.name, file, "video/mp4")},
                             data={"profile": NO_CAMPAIGN, "title": "Galet skott"}, headers=KEY)
    assert answer.status_code == 201, answer.text
    clip = answer.json()
    assert (clip["profile"], clip["status"], clip["problems"]) == (NO_CAMPAIGN, "renderad", [])
    answer = client.patch(f"/campaign/clips/{clip['id']}", json={"status": "godkand"}, headers=KEY)
    assert (answer.status_code, answer.json()["status"]) == (200, "godkand")


# ---------- fixrunda 1 ----------

SETTINGS = {"forbidden_words": [], "overlay": {"required": False, "file": None},
            "caption": {"template": "{title}", "hashtags": []}}
OLD_NO_CAMPAIGN = ["The clip has no campaign. Choose a campaign first.",
                   "Klippet har ingen kampanj. Välj kampanj först."]


def _put(client, **change):
    return client.put("/campaign/general/settings", json={**SETTINGS, **change}, headers=KEY)


def test_overlay_off_saves_no_file_even_when_the_web_sends_one_and_keeps_the_image(client, general) -> None:
    image = general.root / "overlays" / "_ingen.png"
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(_png(1080, 1920))
    assert _put(client, overlay={"required": True, "file": "overlays/_ingen.png"}).status_code == 200
    off = _put(client, overlay={"required": False, "file": "overlays/_ingen.png"})  # som webben skickade förut
    assert (off.status_code, off.json()["overlay"]) == (200, {"required": False, "file": None, "has_image": True})
    got = client.get("/campaign/general/settings", headers=KEY).json()["overlay"]
    assert got == {"required": False, "file": None, "has_image": True}  # av, men bilden finns: ingen "No image yet"
    assert load_profile(NO_CAMPAIGN, general.profiles_dir).overlay_file is None  # finish lägger inte på bilden
    assert image.read_bytes() == _png(1080, 1920)  # bilden finns kvar
    on = _put(client, overlay={"required": True, "file": "overlays/_ingen.png"})  # på igen utan ny uppladdning
    assert (on.status_code, on.json()["overlay"]) == (200, {"required": True, "file": "overlays/_ingen.png", "has_image": True})


def test_overlay_on_without_the_image_asks_for_an_upload(client) -> None:
    answer = _put(client, overlay={"required": True, "file": "overlays/_ingen.png"})
    assert (answer.status_code, answer.json()["detail"]) == (400, "Upload an image first.")


@pytest.mark.parametrize("required", [True, False])
def test_overlay_file_of_another_campaign_is_refused(client, general, required) -> None:
    other = general.root / "overlays" / "skiimasktimmy.png"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(_png(1080, 1920))
    before = (general.profiles_dir / "_ingen.yaml").read_text()
    answer = _put(client, overlay={"required": required, "file": "overlays/skiimasktimmy.png"})
    assert answer.status_code == 400, answer.text
    assert (general.profiles_dir / "_ingen.yaml").read_text() == before
    assert other.read_bytes() == _png(1080, 1920)


@pytest.mark.parametrize("size", [(2160, 540), (1920, 1080), (720, 1280)])
def test_general_overlay_must_be_1080x1920(client, general, size) -> None:
    answer = client.post("/campaign/general/overlay", files={"file": ("o.png", _png(*size), "image/png")},
                         headers=KEY)
    assert (answer.status_code, answer.json()["detail"]) == (400, "Upload a 1080x1920 image.")
    assert not (general.root / "overlays" / "_ingen.png").exists()


def test_general_overlay_over_the_size_limit_is_refused(client, general, monkeypatch) -> None:
    from campaign import profiles_api

    monkeypatch.setattr(profiles_api, "OVERLAY_MAX", 100)  # general_api läser den i funktionen
    answer = client.post("/campaign/general/overlay",
                         files={"file": ("o.png", _png(1080, 1920) + b"\x00" * 200, "image/png")}, headers=KEY)
    assert answer.status_code == 400
    assert not (general.root / "overlays" / "_ingen.png").exists()


def test_put_without_the_profile_file_is_404(client, general) -> None:
    (general.profiles_dir / "_ingen.yaml").unlink()
    assert _put(client).status_code == 404


def test_put_writes_the_backup_before_the_profile(client, general, monkeypatch) -> None:
    from campaign import profile_edit

    written: list[str] = []
    real = profile_edit.write_atomic
    monkeypatch.setattr(profile_edit, "write_atomic", lambda path, data, check=None: (
        written.append(path.name), real(path, data, check))[1])
    assert _put(client, forbidden_words=["casino"]).status_code == 200
    assert written == ["._ingen.yaml.bak", "_ingen.yaml"]


@pytest.mark.parametrize("old", OLD_NO_CAMPAIGN)
def test_the_old_no_campaign_problem_does_not_stop_approval_and_is_not_shown(client, general, old) -> None:
    log, clip_id = _clip(general, status="underkand")
    log.update(clip_id, problems=[old])
    [shown] = client.get("/campaign/clips", params={"profile": NO_CAMPAIGN}, headers=KEY).json()
    assert (shown["problems"], shown["status"]) == ([], "renderad")
    answer = client.patch(f"/campaign/clips/{clip_id}", json={"status": "godkand"}, headers=KEY)
    assert (answer.status_code, answer.json()["status"], answer.json()["problems"]) == (200, "godkand", [])
    assert log.get(clip_id)["problems"] == []  # schemat och postningen ser inga gamla texter


def test_the_old_no_campaign_problem_does_not_hide_other_problems(client, general) -> None:
    log, clip_id = _clip(general, status="underkand")
    log.update(clip_id, problems=[OLD_NO_CAMPAIGN[0], "The clip has no sound. The stream's sound must be heard."])
    [shown] = client.get("/campaign/clips", params={"profile": NO_CAMPAIGN}, headers=KEY).json()
    assert (shown["status"], shown["problems"]) == (
        "underkand", ["The clip has no sound. The stream's sound must be heard."])
    assert client.patch(f"/campaign/clips/{clip_id}", json={"status": "godkand"}, headers=KEY).status_code == 400


@pytest.mark.parametrize("profile", [NO_CAMPAIGN, "skiimasktimmy"])
def test_a_forbidden_word_added_later_stops_approval(client, general, profile) -> None:
    log, clip_id = _clip(general)
    path = general.profiles_dir / f"{profile}.yaml"
    path.write_text(path.read_text() + "forbidden_words: [gamble]\n")
    caption = build_caption("Time to gamble", load_profile(profile, general.profiles_dir))  # annars grön
    with log._db() as db:
        db.execute("UPDATE clips SET profile = ?, caption = ? WHERE id = ?", (profile, caption, clip_id))
    assert check_caption(caption, load_profile(profile, general.profiles_dir)) == [
        "Caption has a forbidden word: gamble. Remove it."]
    answer = client.patch(f"/campaign/clips/{clip_id}", json={"status": "godkand"}, headers=KEY)
    assert (answer.status_code, answer.json()["detail"]) == (400, "The clip has problems. Fix them before you approve.")
    clip = log.get(clip_id)
    assert (clip["status"], clip["problems"]) == ("underkand", ["Caption has a forbidden word: gamble. Remove it."])


@pytest.mark.parametrize("text", ["Use promo code now", "Use promo   code now", "Use promo\ncode now"])
def test_a_forbidden_phrase_matches_any_whitespace(general, text) -> None:
    path = general.profiles_dir / "_ingen.yaml"
    path.write_text(path.read_text() + "forbidden_words: [promo code, c++]\n")
    profile = load_profile(NO_CAMPAIGN, general.profiles_dir)
    assert len(check_caption(text, profile)) == 1
    assert check_caption("I love c++ a lot", profile) == ["Caption has a forbidden word: c++. Remove it."]
    assert check_caption("promotional code", profile) == []


def test_is_general() -> None:
    from campaign.rules import is_general

    assert [is_general(name) for name in (NO_CAMPAIGN, "_annan", "skiimasktimmy", "")] == [
        True, False, False, False]


def test_a_chat_run_in_general_gets_the_videos_channel(general) -> None:
    from campaign import chat_api

    log = ClipLog(general.data_dir / "klipp.db")
    log.add_run(1, "123456", NO_CAMPAIGN, None, channel_name="IShowSpeed")
    log.add_run(2, "777777", NO_CAMPAIGN, None, channel_name="Twitch-kanal")  # en gammal chattkörning
    general_profile = load_profile(NO_CAMPAIGN, general.profiles_dir)
    assert chat_api._channel_name(general_profile, "123456", log) == "IShowSpeed"
    assert chat_api._channel_name(general_profile, "777777", log) == "General"
    assert chat_api._channel_name(general_profile, "999999", log) == "General"
    timmy = load_profile("skiimasktimmy", general.profiles_dir)
    assert chat_api._channel_name(timmy, "123456", log) == timmy.streamer


def test_a_general_vod_run_uses_the_login_not_the_display_name(general, monkeypatch) -> None:
    from types import SimpleNamespace

    from campaign import pipeline

    profile = load_profile(NO_CAMPAIGN, general.profiles_dir)
    cfg = SimpleNamespace(channels=[])
    meta = {"channel_name": "IShowSpeed"}
    monkeypatch.setattr(pipeline, "vod_facts", lambda vod_id: {"channel": "ishowspeed"})
    assert pipeline._channel(cfg, profile, meta, "123456") == "ishowspeed"
    assert pipeline._channel(cfg, profile, meta, "555_live_1") == "IShowSpeed"  # ingen VOD: namnet i körningen

    def down(vod_id):
        raise OSError("no network")

    monkeypatch.setattr(pipeline, "vod_facts", down)
    assert pipeline._channel(cfg, profile, meta, "123456") == "IShowSpeed"
