"""Receptboken: mätningen ur rea-video, virala samlingen och analysen. Inget nätverk, ingen riktig Claude och
inget riktigt rea-video: nedladdning, underprocess, transkribering och Claude är låtsade."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from campaign import locate, receptbok, viral
from campaign.budget import BudgetExceeded
from campaign.profile import load_profile

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "rea_video"
BREAKDOWN = json.loads((FIXTURE / "breakdown.json").read_text(encoding="utf-8"))
TIMELINE = json.loads((FIXTURE / "timeline.json").read_text(encoding="utf-8"))

CLIP_ANSWER = {
    "title": "Calm call before the big win",
    "hook": {"visual": "Car in a showroom", "audio": "Upbeat music", "text": "Same Age Btw"},
    "moment_type": "big win",
    "arc": "expectation_shock",
    "parts": [
        {"part": "tension", "start": 3.0, "end": 6.0, "what": "Price shown"},
        {"part": "hook", "start": 0.2, "end": 2.0, "what": "Car"},
        {"part": "setup", "start": 2.0, "end": 3.0, "what": "Story"},
        {"part": "payoff", "start": 6.0, "end": 9.0, "what": "Win"},
    ],
    "caption_style": "white text, black outline",
    "music_mood": "upbeat",
    "cold_open": False,
}
CONCEPT_ANSWER = {
    "title": "Rich at a young age",
    "common": ["Big number first"],
    "varies": ["The car"],
    "why_popular": "People compare their own age.",
}


class FakeBrain:
    """Svarar per purpose och kostar 0,01 USD per anrop. error kastas av nästa anrop."""

    def __init__(self):
        self.calls: list[dict] = []
        self.last_usd = 0.0
        self.error: Exception | None = None

    def ask(self, *, purpose, **kwargs):
        self.calls.append({"purpose": purpose, **kwargs})
        if self.error:
            raise self.error
        self.last_usd = 0.01
        return dict(CONCEPT_ANSWER if purpose == "receptbok-koncept" else CLIP_ANSWER)


@pytest.fixture
def fake(monkeypatch, settings):
    """Låtsas yt-dlp, rea-video och transkriberingen. state.runs har varje rea-video-anrop (cmd, kwargs)."""
    state = SimpleNamespace(runs=[], downloads=[], rea_fails=False)

    def download(url, folder):
        state.downloads.append(url)
        if "instagram" in url:
            raise RuntimeError("Could not download the video from the link: login required")
        video = Path(folder) / "v.mp4"
        video.write_bytes(b"video")
        return {"title": f"Title {url[-1]}", "duration": 7.5}, str(video)

    def run(cmd, **kwargs):
        state.runs.append((cmd, kwargs))
        if state.rea_fails:
            return subprocess.CompletedProcess(cmd, 1, "", "boom: the video is broken")
        out = Path(cmd[cmd.index("-o") + 1])
        (out / "packaging").mkdir(parents=True)
        (out / "shots").mkdir()
        (out / "breakdown.json").write_text(json.dumps(BREAKDOWN), encoding="utf-8")
        (out / "packaging" / "timeline.json").write_text(json.dumps(TIMELINE), encoding="utf-8")
        for shot in BREAKDOWN["shots"]:
            for key in ("first_frame", "last_frame"):
                Image.new("RGB", (72, 128), "red").save(out / shot["assets"][key])
        return subprocess.CompletedProcess(cmd, 0, "{}", "")

    monkeypatch.setattr(viral, "_download", download)
    monkeypatch.setattr(viral, "load", lambda profile: [])
    monkeypatch.setattr(receptbok.subprocess, "run", run)
    monkeypatch.setattr(
        locate, "try_words", lambda clip: [{"word": "hi", "start": 0.5, "end": 0.9}]
    )
    return state


def _start(settings, sources, profile=None):
    row = receptbok.create(
        settings,
        profile.name if profile else None,
        profile.streamer if profile else None,
        profile.genre if profile else None,
        len(sources),
    )
    tmp = receptbok.new_tmp(settings)
    return row["id"], tmp


# ---------- mätningen ----------


def test_measure_reads_length_cuts_text_and_music_from_rea_video():
    facts = receptbok.measure(BREAKDOWN, TIMELINE)
    assert facts["length_s"] == 7.5
    assert facts["cuts_per_min"] == 16.0  # 3 shots: 2 klipp på 7,5 s
    assert facts["first_cut_s"] == pytest.approx(3.833)
    assert facts["music"] is True
    texts = facts["text_on_screen"]
    assert 1 <= len(texts) <= 8
    assert texts[0] == {"start": 0.0, "end": 7.5, "text": "63,495,56"}
    assert [t["start"] for t in texts] == sorted(t["start"] for t in texts)


def test_measure_without_timeline_uses_text_cues_and_one_shot_has_no_cut():
    one_shot = {
        **BREAKDOWN,
        "shots": BREAKDOWN["shots"][:1],
        "audio": {"music": {"present": False}},
    }
    facts = receptbok.measure(one_shot, {})
    assert facts["first_cut_s"] is None and facts["cuts_per_min"] == 0.0 and facts["music"] is False
    assert facts["text_on_screen"][0]["text"] == "63,495,56"


def test_text_on_screen_is_at_most_8():
    timeline = {"text": [{"t0": i, "t1": i + 1, "text": f"t{i}"} for i in range(12)]}
    assert len(receptbok.measure(BREAKDOWN, timeline)["text_on_screen"]) == 8


# ---------- virala samlingen ----------


def test_views_come_from_the_collection_by_tiktok_id_or_normalized_link(monkeypatch, settings):
    clips = [
        {
            "url": "https://www.tiktok.com/@a/video/123?lang=en",
            "views": 5000,
            "views_per_day": 250.0,
            "outlier": 3.5,
        }
    ]
    general = [
        {
            "url": "https://youtube.com/shorts/abc",
            "views": 900,
            "views_per_day": None,
            "outlier": None,
        }
    ]
    monkeypatch.setattr(viral, "load", lambda profile: clips)
    monkeypatch.setattr(viral, "load_general", lambda data_dir: general)
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    hit = receptbok.collection_facts("https://m.tiktok.com/@b/video/123", profile, settings)
    assert hit == {"views": 5000, "views_per_day": 250.0, "outlier": 3.5}
    assert (
        receptbok.collection_facts("https://www.youtube.com/shorts/abc/", None, settings)["views"]
        == 900
    )
    assert receptbok.collection_facts("https://www.tiktok.com/@c/video/999", profile, settings) == {
        "views": None,
        "views_per_day": None,
        "outlier": None,
    }
    assert receptbok.collection_facts(None, profile, settings)["views"] is None


# ---------- rea-video ----------


def test_rea_video_gets_no_claude_keys_low_priority_and_a_timeout(
    monkeypatch, settings, fake, tmp_path
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "hemlig")
    monkeypatch.setenv("CLAUDE_CODE_X", "hemlig")
    monkeypatch.delenv("REA_VIDEO_HOME", raising=False)
    monkeypatch.delenv("REA_VIDEO_MODELS", raising=False)
    receptbok.read_video(tmp_path / "v.mp4", tmp_path / "ut", settings)
    cmd, kwargs = fake.runs[0]
    assert cmd[1:4] == ["-m", "rea_video", "decompose"]
    for flag in ("--no-vlm", "--no-asr", "--no-survey", "--no-moments"):
        assert flag in cmd
    assert cmd[cmd.index("--lang") + 1] == "en" and cmd[cmd.index("--ocr-lang") + 1] == "en"
    env = kwargs["env"]
    assert not [k for k in env if k.startswith(("ANTHROPIC_", "CLAUDE"))]
    assert env["REA_VIDEO_THREADS"] == "4"
    assert env["REA_VIDEO_HOME"] == str(settings.work_dir / "_rea_video" / "home")
    assert env["REA_VIDEO_MODELS"] == str(settings.work_dir / "_rea_video" / "models")
    assert kwargs["timeout"] == 900 and kwargs["preexec_fn"] is not None


def test_rea_video_uses_home_and_models_from_the_environment(monkeypatch, settings, fake, tmp_path):
    monkeypatch.setenv("REA_VIDEO_HOME", "/ssd/home")
    monkeypatch.setenv("REA_VIDEO_MODELS", "/ssd/models")
    receptbok.read_video(tmp_path / "v.mp4", tmp_path / "ut", settings)
    env = fake.runs[0][1]["env"]
    assert env["REA_VIDEO_HOME"] == "/ssd/home" and env["REA_VIDEO_MODELS"] == "/ssd/models"


# ---------- analysen ----------


def test_three_clips_give_recipes_a_concept_thumbs_and_no_temporary_files(settings, fake):
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    urls = [
        "https://www.tiktok.com/@a/video/1",
        "https://www.tiktok.com/@a/video/2",
        "https://www.youtube.com/shorts/3",
    ]
    rid, tmp = _start(settings, urls, profile)
    brain = FakeBrain()
    receptbok.analyse(settings, rid, [{"url": u} for u in urls], profile, tmp, brain=brain)

    row = receptbok.get(settings, rid)
    assert row["status"] == "done" and row["error"] is None
    assert row["profile"] == "skiimasktimmy" and row["streamer"] == profile.streamer
    assert row["title"] == "Rich at a young age"
    assert row["concept"] == {
        "common": ["Big number first"],
        "varies": ["The car"],
        "why_popular": "People compare their own age.",
    }
    assert row["cost_usd"] == pytest.approx(0.04)
    assert len(row["clips"]) == 3
    clip = row["clips"][0]
    assert clip["source"]["platform"] == "tiktok" and clip["source"]["title"] == "Title 1"
    assert clip["source"]["thumbs"] == 3 and clip["source"]["views"] is None
    assert clip["length_s"] == 7.5 and clip["music"] is True and clip["arc"] == "expectation_shock"
    assert row["clips"][2]["source"]["platform"] == "youtube"
    parts = clip["parts"]
    assert [p["part"] for p in parts] == ["hook", "setup", "tension", "payoff"]
    assert parts[0]["start"] == 0.0 and parts[-1]["end"] == 7.5  # täcker 0 till length_s
    assert not tmp.exists()
    thumbs = sorted((settings.data_dir / "receptbok" / str(rid)).iterdir())
    assert [t.name for t in thumbs[:3]] == ["0_0.jpg", "0_1.jpg", "0_2.jpg"] and len(thumbs) == 9
    assert Image.open(thumbs[0]).width == 320
    purposes = [c["purpose"] for c in brain.calls]
    assert purposes == ["receptbok"] * 3 + ["receptbok-koncept"]
    assert brain.calls[0]["model"] == settings.review_model
    images = [part for part in brain.calls[0]["content"] if part["type"] == "image"]
    assert 4 <= len(images) <= 6
    text = brain.calls[0]["content"][-1]["text"]
    assert "hi" in text and "63,495,56" in text
    assert "own material" in brain.calls[0]["system"]


def test_instagram_login_error_is_clear_and_the_other_clips_go_on(settings, fake):
    sources = [
        {"url": "https://www.instagram.com/reel/x"},
        {"url": "https://www.tiktok.com/@a/video/1"},
    ]
    rid, tmp = _start(settings, sources)
    brain = FakeBrain()
    receptbok.analyse(settings, rid, sources, None, tmp, brain=brain)
    row = receptbok.get(settings, rid)
    assert row["status"] == "done"
    assert row["clips"][0] == {
        "source": row["clips"][0]["source"],
        "error": receptbok.INSTAGRAM_LOGIN,
    }
    assert row["clips"][0]["source"]["platform"] == "instagram"
    assert row["clips"][1]["error"] is None
    assert row["concept"] is None  # bara ett klipp lyckades
    assert row["title"] == CLIP_ANSWER["title"]
    assert [c["purpose"] for c in brain.calls] == ["receptbok"]
    assert not tmp.exists()


def test_all_clips_failing_gives_failed_and_removes_the_temporary_folder(settings, fake):
    fake.rea_fails = True
    sources = [
        {"url": "https://www.tiktok.com/@a/video/1"},
        {"url": "https://www.tiktok.com/@a/video/2"},
    ]
    rid, tmp = _start(settings, sources)
    receptbok.analyse(settings, rid, sources, None, tmp, brain=FakeBrain())
    row = receptbok.get(settings, rid)
    assert row["status"] == "failed" and row["error"]
    assert all("boom" in c["error"] for c in row["clips"])
    assert not tmp.exists()
    assert not (settings.data_dir / "receptbok" / str(rid)).exists() or not any(
        (settings.data_dir / "receptbok" / str(rid)).iterdir()
    )


def test_budget_stop_fails_the_recipe_with_the_apps_text(settings, fake):
    sources = [{"url": "https://www.tiktok.com/@a/video/1"}]
    rid, tmp = _start(settings, sources)
    brain = FakeBrain()
    brain.error = BudgetExceeded("The monthly cap is reached.")
    receptbok.analyse(settings, rid, sources, None, tmp, brain=brain)
    row = receptbok.get(settings, rid)
    assert row["status"] == "failed" and "The monthly cap is reached." in row["error"]
    assert not tmp.exists()


def test_uploaded_file_is_analysed_and_deleted(settings, fake):
    rid, tmp = _start(settings, ["f"])
    video = tmp / "upload_0.mp4"
    video.write_bytes(b"video")
    sources = [{"path": str(video), "filename": "mine.mp4"}]
    receptbok.analyse(settings, rid, sources, None, tmp, brain=FakeBrain())
    clip = receptbok.get(settings, rid)["clips"][0]
    assert clip["source"]["platform"] == "file" and clip["source"]["filename"] == "mine.mp4"
    assert clip["source"]["url"] is None and clip["source"]["title"] == "mine.mp4"
    assert fake.downloads == [] and not tmp.exists()


def test_concept_failure_keeps_the_clips(settings, fake):
    sources = [
        {"url": "https://www.tiktok.com/@a/video/1"},
        {"url": "https://www.tiktok.com/@a/video/2"},
    ]
    rid, tmp = _start(settings, sources)
    brain = FakeBrain()
    real_ask = brain.ask

    def ask(*, purpose, **kwargs):
        if purpose == "receptbok-koncept":
            raise RuntimeError("Claude svarade utan strukturerat svar.")
        return real_ask(purpose=purpose, **kwargs)

    brain.ask = ask
    receptbok.analyse(settings, rid, sources, None, tmp, brain=brain)
    row = receptbok.get(settings, rid)
    assert row["status"] == "done" and row["concept"] is None and len(row["clips"]) == 2
    assert row["error"]


def test_a_new_analysis_marks_old_running_rows_as_failed(settings):
    old = receptbok.create(settings, None, None, None, 1)
    receptbok.create(settings, None, None, None, 1)
    assert receptbok.get(settings, old["id"])["status"] == "failed"


def test_list_filters_and_newest_first(settings):
    a = receptbok.create(settings, "skiimasktimmy", "timmy", "fps", 1)
    b = receptbok.create(settings, None, None, "prat", 1)
    assert [r["id"] for r in receptbok.list_recipes(settings)] == [b["id"], a["id"]]
    assert [r["id"] for r in receptbok.list_recipes(settings, genre="prat")] == [b["id"]]
    assert [r["id"] for r in receptbok.list_recipes(settings, profile="skiimasktimmy")] == [a["id"]]
    assert receptbok.get(settings, 999) is None


def test_no_reference_video_is_kept(settings, fake):
    sources = [{"url": "https://www.tiktok.com/@a/video/1"}]
    rid, tmp = _start(settings, sources)
    receptbok.analyse(settings, rid, sources, None, tmp, brain=FakeBrain())
    kept = [
        p for p in settings.root.rglob("*") if p.is_file() and p.suffix in (".mp4", ".wav", ".json")
    ]
    assert kept == [], kept
