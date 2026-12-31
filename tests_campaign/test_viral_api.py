"""Smaken i appen och i terminalen: virala klipp, egen länk, analys och skills.
campaign/viral.py och campaign/taste.py är låtsasmoduler här, så inget går mot nätet eller Claude."""

from __future__ import annotations

import shutil
import sys
import types
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import campaign
from campaign import api, cli, profiles_api, taste_api
from campaign import efterlikna as _efterlikna  # noqa: F401  (laddas före fake: den tar clock ur den riktiga viral)
from campaign import viral as real_viral
from campaign.budget import BudgetExceeded

from .conftest import PAKET

CLIP = {"id": "v1", "source": "link", "url": "https://www.tiktok.com/@a/video/1", "video_url": None,
        "title": "Insane clutch", "creator": "a", "views": 90000, "posted_at": "2026-11-20",
        "views_per_day": 15000.0, "outlier": 6.2, "duration": 21.0,
        "location": {"vod_id": "123", "start_s": 300.0, "end_s": 321.0, "method": "words", "confidence": 0.9},
        "measured": None}
TASTE = {"updated": "2026-11-26T12:00:00Z", "profile": "skiimasktimmy", "clip_ids": ["v1"],
         "numbers": {"length_s": 21.0, "first_cut_s": 0.8, "cuts_per_min": 9.0, "caption_words": 6,
                     "hook_text_share": 0.8, "payoff_s": 2.1},
         "rules": ["Open on the payoff"], "summary_en": "Viral clips open on the payoff."}


@pytest.fixture
def fake(monkeypatch) -> SimpleNamespace:
    """Låtsas-viral och låtsas-taste. `calls` visar vad som anropades; `error` kastas av nästa anrop."""
    state = SimpleNamespace(calls=[], error=None, clips=[CLIP], taste=TASTE)

    def call(name, *args, result=None, **kwargs):
        state.calls.append((name, args, kwargs))
        if state.error:
            raise state.error
        return result

    viral = types.ModuleType("campaign.viral")
    viral.collect = lambda profile: call("collect", profile.name, result=state.clips)
    viral.add_link = lambda profile, url, views=None: call("add_link", profile.name, url, views=views, result=CLIP)
    viral.load = lambda profile: state.clips
    viral.check_link = lambda url: real_viral.check_link(url)
    taste = types.ModuleType("campaign.taste")
    taste.analyse = lambda profile, top_n=5, brain=None: call("analyse", profile.name, top_n=top_n,
                                                             brain=brain is not None, result=state.taste)
    taste.load_taste = lambda profile: state.taste
    taste.taste_text = lambda profile, data_dir: "Viral clips taste: open on the payoff."
    taste.write_skills = lambda profile: call("write_skills", profile.name,
                                              result=[PAKET / "skills" / "hook.md"])
    for name, module in (("viral", viral), ("taste", taste)):
        monkeypatch.setitem(sys.modules, f"campaign.{name}", module)
        monkeypatch.setattr(campaign, name, module, raising=False)
    return state


@pytest.fixture
def client(settings, fake, monkeypatch) -> TestClient:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    monkeypatch.setattr(taste_api, "JOBS", {}, raising=False)
    monkeypatch.setattr(taste_api, "EFTERLIKNA", {}, raising=False)
    app = FastAPI()
    app.include_router(profiles_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


BASE = "/campaign/profiles/skiimasktimmy"
LINK = "https://www.tiktok.com/@a/video/1"


# ---------- API ----------


TEXT = "Viral clips taste: open on the payoff."
IDLE = {"taste": TASTE, "clips": [CLIP], "text": TEXT, "running": False, "error": None, "efterlikna": None}


def test_get_taste_gives_the_taste_the_clips_the_text_and_the_job(client, fake) -> None:
    assert client.get(f"{BASE}/taste").json() == IDLE


def test_without_analysis_the_taste_is_null(client, fake) -> None:
    fake.taste, fake.clips = None, []
    assert client.get(f"{BASE}/taste").json()["taste"] is None


def test_collect_fetches_the_clips_and_answers_with_the_list(client, fake) -> None:
    response = client.post(f"{BASE}/viral/collect")
    assert response.status_code == 200
    assert response.json() == IDLE
    assert fake.calls == [("collect", ("skiimasktimmy",), {})]


def test_link_runs_in_the_background_and_saves_the_url_and_the_views(client, fake) -> None:
    url = "https://www.tiktok.com/@a/video/1"
    response = client.post(f"{BASE}/viral/link", json={"url": url, "views": 90000})
    assert response.status_code == 202
    assert response.json() == {"taste": TASTE, "clips": [CLIP], "running": True}
    assert fake.calls == [("add_link", ("skiimasktimmy", url), {"views": 90000})]
    assert client.get(f"{BASE}/taste").json() == IDLE  # jobbet är klart
    client.post(f"{BASE}/viral/link", json={"url": url})
    assert fake.calls[-1][2] == {"views": None}


@pytest.mark.parametrize(("path", "body"), [("viral/link", {"url": LINK}), ("taste/analyse", None)])
def test_a_second_job_while_one_runs_is_409(client, fake, path, body) -> None:
    taste_api.JOBS["skiimasktimmy"] = {"running": True, "error": None}  # client lägger en ny JOBS per test
    assert client.post(f"{BASE}/{path}", json=body).status_code == 409
    assert client.get(f"{BASE}/taste").json()["running"] is True
    assert fake.calls == []


def test_a_link_to_another_site_is_400_and_starts_no_job(client, fake) -> None:
    response = client.post(f"{BASE}/viral/link", json={"url": "https://x.com/1"})
    assert response.status_code == 400 and "TikTok" in response.json()["detail"]
    assert fake.calls == [] and taste_api.JOBS == {}


def test_a_job_whose_start_fails_is_not_left_running(client, fake, monkeypatch) -> None:
    def broken(profile):
        raise OSError("The clip list could not be read.")

    monkeypatch.setattr(sys.modules["campaign.viral"], "load", broken)
    with pytest.raises(OSError):
        client.post(f"{BASE}/taste/analyse")
    assert taste_api.JOBS.get("skiimasktimmy", taste_api.IDLE)["running"] is False
    assert fake.calls == []


def test_link_without_a_url_or_with_negative_views_is_refused(client, fake) -> None:
    assert client.post(f"{BASE}/viral/link", json={"url": ""}).status_code == 422
    assert client.post(f"{BASE}/viral/link", json={"url": "https://x.com/1", "views": -1}).status_code == 422
    assert fake.calls == []


def test_analyse_asks_claude_through_the_brain_in_the_background(client, fake) -> None:
    response = client.post(f"{BASE}/taste/analyse")
    assert response.status_code == 202 and response.json()["running"] is True
    assert fake.calls == [("analyse", ("skiimasktimmy",), {"top_n": 5, "brain": True})]


def test_analyse_without_a_claude_key_says_so(client, fake, settings) -> None:
    settings.anthropic_api_key = ""
    response = client.post(f"{BASE}/taste/analyse")
    assert response.status_code == 400 and "Claude key is missing" in response.json()["detail"]
    assert fake.calls == []


ERRORS = [
    (ValueError("The link is not a TikTok, YouTube or Instagram video."), 400),
    (RuntimeError("TikTok did not answer."), 502),
    (BudgetExceeded("The daily cap is reached: 10.00 of 10.00 dollars."), 402),
]


@pytest.mark.parametrize(("error", "status"), ERRORS)
def test_collect_errors_come_back_as_plain_english(client, fake, error, status) -> None:
    fake.error = error
    response = client.post(f"{BASE}/viral/collect")
    assert response.status_code == status
    assert response.json()["detail"].startswith(str(error))


@pytest.mark.parametrize(("error", "status"), ERRORS)
def test_job_errors_come_back_in_get_taste(client, fake, error, status) -> None:
    fake.error = error
    for path, body in (("viral/link", {"url": LINK}), ("taste/analyse", None)):
        assert client.post(f"{BASE}/{path}", json=body).status_code == 202
        job = client.get(f"{BASE}/taste").json()
        assert job["running"] is False and job["error"].startswith(str(error))
    fake.error = None
    client.post(f"{BASE}/taste/analyse")
    assert client.get(f"{BASE}/taste").json()["error"] is None  # ett nytt jobb tömmer felet


def test_an_unexpected_job_error_does_not_leave_the_job_running(client, fake) -> None:
    fake.error = KeyError("x")
    client.post(f"{BASE}/taste/analyse")
    job = client.get(f"{BASE}/taste").json()
    assert job["running"] is False and job["error"]


def test_an_unknown_campaign_is_404(client, fake) -> None:
    assert client.get("/campaign/profiles/finns_inte/taste").status_code == 404
    assert client.post("/campaign/profiles/finns_inte/viral/collect").status_code == 404
    assert fake.calls == []


def test_the_writing_routes_need_the_api_key(client, fake, monkeypatch) -> None:
    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    assert client.post(f"{BASE}/viral/collect").status_code == 401
    assert client.post(f"{BASE}/viral/link", json={"url": "https://x.com/1"}).status_code == 401
    assert client.post(f"{BASE}/taste/analyse").status_code == 401
    assert client.get(f"{BASE}/taste").status_code == 200
    assert fake.calls == []


# ---------- terminalen ----------


@pytest.fixture
def run(settings, fake, monkeypatch):
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    return cli.main


def test_cli_collect(run, fake, capsys) -> None:
    assert run(["viral", "collect", "skiimasktimmy"]) == 0
    assert fake.calls == [("collect", ("skiimasktimmy",), {})]
    out = capsys.readouterr().out
    assert "Insane clutch" in out and "90,000" in out and "123" in out


def test_cli_a_clip_without_outlier_shows_a_dash_and_a_real_zero_stays(run, fake, capsys) -> None:
    fake.clips = [{**CLIP, "title": "No date", "outlier": None},
                  {**CLIP, "title": "Zero views", "outlier": 0.0},
                  {**CLIP, "title": "Normal", "outlier": 3.0}]
    assert run(["viral", "collect", "skiimasktimmy"]) == 0
    lines = capsys.readouterr().out.splitlines()[1:]
    assert lines[0].startswith("     –  ") and "No date" in lines[0]
    assert lines[1].startswith("  0.0x  ") and "Zero views" in lines[1]
    assert lines[2].startswith("  3.0x  ") and "Normal" in lines[2]


def test_cli_link(run, fake, capsys) -> None:
    assert run(["viral", "link", "skiimasktimmy", "https://x.com/1", "--views", "5000"]) == 0
    assert fake.calls == [("add_link", ("skiimasktimmy", "https://x.com/1"), {"views": 5000})]
    assert "Insane clutch" in capsys.readouterr().out


def test_cli_analyse(run, fake, capsys) -> None:
    assert run(["viral", "analyse", "skiimasktimmy", "--top", "3"]) == 0
    assert fake.calls == [("analyse", ("skiimasktimmy",), {"top_n": 3, "brain": True})]
    out = capsys.readouterr().out
    assert "Open on the payoff" in out and "Viral clips open on the payoff." in out


def test_cli_skills(run, fake, capsys) -> None:
    assert run(["viral", "skills", "skiimasktimmy"]) == 0
    assert fake.calls == [("write_skills", ("skiimasktimmy",), {})]
    assert "hook.md" in capsys.readouterr().out


def test_cli_errors_are_printed_and_give_1(run, fake, capsys) -> None:
    fake.error = RuntimeError("TikTok did not answer.")
    assert run(["viral", "collect", "skiimasktimmy"]) == 1
    assert "TikTok did not answer." in capsys.readouterr().out


# ---------- viral vod, viral monster och den äldre formen ----------


class Calls(list):
    """Anropen i ordning; settings(**ändringar) väljer inställningarna som main läser."""


@pytest.fixture
def vod(settings, monkeypatch) -> Calls:
    """VOD 777 med ett engelskt transkript. Motorerna och viral.run är falska: inget går mot Opper eller Whisper."""
    from dataclasses import replace

    from clipsmith.models.transcript import Transcript

    folder = settings.work_dir / "777"
    folder.mkdir(parents=True)
    (folder / "transcript.json").write_text(Transcript("777", "en", []).to_json(), encoding="utf-8")
    calls = Calls()

    def local(mp4, video_id, out, config, *, model, language, on_part=None):
        calls.append(("local", out.parent.name, model, language))
        return "lokalt"

    def opper(mp4, video_id, out, *, post, model, language, budget=None, **kwargs):
        calls.append(("opper", video_id, model, language))
        return "opper"

    def fake_run(vod_id, sources, work_dir, transcribe):
        clip = work_dir / vod_id / "viral" / "a"
        calls.append(("klar", transcribe(clip / "video.mp4", clip / "transcript.json")))
        return 0

    monkeypatch.setattr(cli, "transcribe_local", local)
    monkeypatch.setattr(cli, "transcribe_vod", opper)
    monkeypatch.setattr(real_viral, "run", fake_run)
    calls.settings = lambda **changes: monkeypatch.setattr(cli, "load_settings", lambda: replace(settings, **changes))
    calls.settings()
    return calls


def test_viral_vod_transcribes_locally_when_the_engine_is_local(vod, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "loading_message", lambda model: f"Laddar Whisper {model}")
    vod.settings(transcribe_engine="local", opper_api_key="nyckel")
    assert cli.main(["viral", "vod", "777", "klipp.mp4"]) == 0
    assert vod == [("local", "a", "small", "en"), ("klar", "lokalt")]
    assert "Laddar Whisper small" in capsys.readouterr().out  # som pipeline.py, före anropet


def test_viral_vod_transcribes_with_opper_when_the_engine_is_opper(vod) -> None:
    vod.settings(transcribe_engine="opper", opper_api_key="nyckel")
    assert cli.main(["viral", "vod", "777", "klipp.mp4"]) == 0
    assert vod == [("opper", "a", "berget/Systran/faster-whisper-large-v3", "en"), ("klar", "opper")]


def test_viral_vod_with_opper_and_no_key_says_opper_missing(vod) -> None:
    from campaign.config import OPPER_MISSING

    vod.settings(transcribe_engine="opper")
    with pytest.raises(SystemExit, match="OPPER_API_KEY"):
        cli.main(["viral", "vod", "777", "klipp.mp4"])
    with pytest.raises(SystemExit) as stopped:
        cli.main(["viral", "vod", "777", "klipp.mp4"])
    assert str(stopped.value) == OPPER_MISSING and [c[0] for c in vod] == []


@pytest.mark.parametrize(
    "argv",
    [
        ["viral", "collect", "skiimasktimmy"],
        ["viral", "link", "skiimasktimmy", "https://x.com/1"],
        ["viral", "analyse", "skiimasktimmy"],
        ["viral", "skills", "skiimasktimmy"],
        ["viral", "monster", "123"],
        ["viral", "vod", "123", "a.mp4"],
        ["viral", "--help"],
        ["viral", "-h"],
        ["viral", "colect", "skiimasktimmy"],
        ["viral"],
        ["status"],
    ],
)
def test_the_old_form_leaves_the_commands_help_and_misspellings_alone(argv, settings, monkeypatch) -> None:
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli._old_viral(argv) == argv


def test_the_old_form_with_a_vod_id_or_a_local_vod_folder_becomes_viral_vod(settings, monkeypatch) -> None:
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli._old_viral(["viral", "2925991945", "a.mp4"]) == ["viral", "vod", "2925991945", "a.mp4"]
    (settings.work_dir / "min_stream").mkdir(parents=True)  # en lokal VOD från campaign local
    assert cli._old_viral(["viral", "min_stream", "a.mp4"]) == ["viral", "vod", "min_stream", "a.mp4"]


def test_a_video_file_is_not_taken_as_a_vod_id(settings, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    own = tmp_path / "trailer.mp4"
    own.write_bytes(b"mp4")
    assert cli._old_viral(["viral", str(own), "a.mp4"]) == ["viral", str(own), "a.mp4"]


def test_a_misspelled_viral_command_gives_invalid_choice(capsys, settings, monkeypatch) -> None:
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["viral", "colect", "skiimasktimmy"])
    assert stopped.value.code == 2 and "invalid choice: 'colect'" in capsys.readouterr().err


def test_viral_commands_are_the_parsers_subcommands() -> None:
    assert set(cli.VIRAL_COMMANDS) == {"collect", "link", "analyse", "skills", "vod", "monster"}


def test_viral_monster_runs_the_analysis_and_prints_the_path(settings, monkeypatch, capsys) -> None:
    from clipsmith.models.transcript import Transcript

    from campaign import viral_analys

    folder = settings.work_dir / "900"
    folder.mkdir(parents=True)
    (folder / "transcript.json").write_text(Transcript("900", "sv", []).to_json(), encoding="utf-8")
    seen: list = []

    class FakeBrain:
        def __init__(self, settings_, budget):
            seen.append(("brain", budget is not None))
            self.available = bool(settings_.anthropic_api_key)

        def ask(self, **kwargs):
            raise AssertionError("inget anrop till Claude")

    real = viral_analys.analyse

    def analyse(vod_id, work_dir, brain):
        seen.append((vod_id, work_dir, type(brain).__name__))
        return real(vod_id, work_dir, brain)

    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(cli, "Brain", FakeBrain)
    monkeypatch.setattr(viral_analys, "analyse", analyse)
    assert cli.main(["viral", "monster", "900"]) == 0
    path = folder / "viral" / "monster.md"
    assert path.exists() and str(path) in capsys.readouterr().out
    assert seen == [("brain", True), ("900", settings.work_dir, "FakeBrain")]


def test_viral_monster_without_a_claude_key_stops_with_a_clear_error(settings, monkeypatch, capsys) -> None:
    from dataclasses import replace

    from campaign import viral_analys

    monkeypatch.setattr(cli, "load_settings", lambda: replace(settings, anthropic_api_key=""))
    monkeypatch.setattr(viral_analys, "analyse", lambda *a: pytest.fail("analysen ska inte köras"))
    assert cli.main(["viral", "monster", "900"]) == 1
    assert "ERROR: ANTHROPIC_API_KEY is missing" in capsys.readouterr().out
