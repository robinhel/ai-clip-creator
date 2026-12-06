"""Fas 2, genre och viral-grunden (G1-G7, G9-G11). Påhittad Apify, yt-dlp och Claude; inga riktiga anrop."""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import apify, grund, profiles_api, samling, taste, taste_api, viral
from campaign.brain import Brain
from campaign.budget import budget_from_settings
from campaign.profile import load_profile

from .conftest import PAKET, FakeClient
from .test_samling import TIKTOK, TOKEN, FakeApify


def _save_rules(data_dir, genre="gta", rules=None):
    folder = data_dir / "smak" / "_grund"
    folder.mkdir(parents=True, exist_ok=True)
    rules = (
        rules if rules is not None else [{"text": "Build up the chaos.", "based_on": ["length_s"]}]
    )
    (folder / f"{genre}.json").write_text(
        json.dumps({"genre": genre, "rules": rules}), encoding="utf-8"
    )


# ---------- G7: prompt_text ----------


def test_prompt_text_has_the_common_layer_without_genre(settings, monkeypatch) -> None:
    monkeypatch.delenv("KLIPP_GRUND", raising=False)
    text = grund.prompt_text(SimpleNamespace(name="x"), settings.data_dir)
    assert "first second" in text and "pauses" in text and "subtitles" in text and "English" in text


def test_prompt_text_adds_the_genres_rules(settings, monkeypatch) -> None:
    monkeypatch.delenv("KLIPP_GRUND", raising=False)
    _save_rules(settings.data_dir)
    text = grund.prompt_text(SimpleNamespace(genre="gta"), settings.data_dir)
    assert "first second" in text and "Build up the chaos." in text and "GTA" in text
    assert "Build up" not in grund.prompt_text(SimpleNamespace(genre="fps"), settings.data_dir)


def test_klipp_grund_0_gives_empty_text(settings, monkeypatch) -> None:
    _save_rules(settings.data_dir)
    monkeypatch.setenv("KLIPP_GRUND", "0")
    assert grund.prompt_text(SimpleNamespace(genre="gta"), settings.data_dir) == ""


NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
KEY = {"X-Api-Key": "nyckel"}
TASTE = {"length_s": 20.0, "first_cut_s": 0.8, "cuts_per_min": 12.0, "hook_text": True}
PROFILE = "skiimasktimmy"


@pytest.fixture
def env(settings, monkeypatch):
    monkeypatch.setenv("KLIPP_ROOT", str(settings.root))
    monkeypatch.delenv("KLIPP_GRUND", raising=False)
    settings.apify_token = TOKEN
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    return settings


def _set_genre(settings, genre: str) -> None:
    path = settings.profiles_dir / f"{PROFILE}.yaml"
    path.write_text(path.read_text(encoding="utf-8") + f"\ngenre: {genre}\n", encoding="utf-8")


def _brain(settings, answer: dict | None = None, error: Exception | None = None) -> Brain:
    client = FakeClient(answer or {})
    if error is not None:

        def boom(**kwargs):
            client.messages.calls.append(kwargs)
            raise error

        client.messages.create = boom
    return Brain(settings, budget_from_settings(settings), client=client)


def _calls(brain: Brain) -> list[dict]:
    return brain._client.messages.calls


def _viral_clips(settings, n: int, genre: str = "gta", name: str = "kampanj") -> None:
    clips = [
        {
            "id": f"u{i}",
            "source": "content_rewards",
            "genre": genre,
            "views_per_day": 100 + i,
            "taste": TASTE,
            "measured": True,
        }
        for i in range(n)
    ]
    path = settings.data_dir / "viral" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(clips), encoding="utf-8")


def _tiktok(n: int) -> list[dict]:
    return [
        {**TIKTOK[0], "webVideoUrl": f"https://www.tiktok.com/@x/video/{7000000000000000000 + i}"}
        for i in range(n)
    ]


# ---------- G1: profilens genre ----------


def test_profile_reads_genre_and_an_unknown_genre_is_a_problem(env) -> None:
    assert load_profile(PROFILE, env.profiles_dir).genre is None
    _set_genre(env, "gta")
    assert load_profile(PROFILE, env.profiles_dir).genre == "gta"
    _set_genre(env, "golf")
    profile = load_profile(PROFILE, env.profiles_dir)
    assert any("genre" in p for p in profile.problems(env.root))


@pytest.fixture
def client(env, monkeypatch):
    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    app = FastAPI()
    app.include_router(profiles_api.router)
    app.dependency_overrides[profiles_api.get_settings] = lambda: env
    return TestClient(app)


def test_settings_save_genre_and_the_detail_gives_it(client, env) -> None:
    assert client.get(f"/campaign/profiles/{PROFILE}").json()["genre"] is None
    answer = client.put(
        f"/campaign/profiles/{PROFILE}/settings", json={"genre": "fps"}, headers=KEY
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["genre"] == "fps"
    assert load_profile(PROFILE, env.profiles_dir).genre == "fps"
    answer = client.put(f"/campaign/profiles/{PROFILE}/settings", json={"genre": None}, headers=KEY)
    assert answer.json()["genre"] is None and load_profile(PROFILE, env.profiles_dir).genre is None


def test_settings_with_an_unknown_genre_give_422(client) -> None:
    answer = client.put(
        f"/campaign/profiles/{PROFILE}/settings", json={"genre": "golf"}, headers=KEY
    )
    assert answer.status_code == 422


# ---------- G2: kolumnen genre ----------


def test_an_old_samling_db_gets_the_genre_column(tmp_path) -> None:
    path = tmp_path / "samling.db"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE posts (url TEXT PRIMARY KEY, platform TEXT, account TEXT, created TEXT, "
        "title TEXT, source TEXT)"
    )
    old.commit()
    old.close()
    con = samling.connect(path)
    assert "genre" in {row[1] for row in con.execute("PRAGMA table_info(posts)")}


# ---------- G3: hämtningen per genre ----------


def test_fetch_uses_the_genres_hashtags_at_most_30_clips_and_the_budget(env) -> None:
    fake = FakeApify(0.0, _tiktok(45), cost=0.2)
    text, ok = grund.fetch(env, "gta", NOW, http=fake.client())
    (run,) = fake.runs(apify.TIKTOK)
    sent = json.loads(run.content)
    assert sent["hashtags"] == grund.HASHTAGS["gta"]
    con = samling.connect(env.data_dir / "samling.db")
    (n,) = con.execute(
        "SELECT COUNT(*) FROM posts WHERE genre = 'gta' AND source = ?", (samling.GENRE_SOURCE,)
    ).fetchone()
    assert n == 30 and "30" in text and ok
    assert con.execute("SELECT COUNT(*) FROM apify_runs").fetchone()[0] == 1  # reserve
    spent = budget_from_settings(env).summary()["by_purpose"]
    assert spent["apify genre gta"]["calls"] == 1  # record_apify


def test_genre_clips_do_not_mix_into_robins_list(env) -> None:
    fake = FakeApify(0.0, _tiktok(3), cost=0.2)
    grund.fetch(env, "gta", NOW, http=fake.client())
    con = samling.connect(env.data_dir / "samling.db")
    for post in _tiktok(3):
        samling.record(con, {"url": post["webVideoUrl"], "views": 5000}, NOW + timedelta(hours=3))
    found, _ = samling._speeds(con, NOW + timedelta(hours=3))
    assert found == []


# ---------- G4: mätningen per genre ----------


@pytest.fixture
def downloads(monkeypatch) -> list[Path]:
    made: list[Path] = []

    def download(url, folder):
        video = Path(folder) / "v.mp4"
        video.write_bytes(b"mp4")
        made.append(video)
        return {"title": "t"}, str(video)

    monkeypatch.setattr(viral, "_download", download)
    monkeypatch.setattr(taste, "measure", lambda video: dict(TASTE))
    return made


def test_measure_new_measures_at_most_10_and_deletes_the_videos(env, downloads) -> None:
    con = samling.connect(env.data_dir / "samling.db")
    for post in _tiktok(14):
        samling.record(
            con, {"url": post["webVideoUrl"], "source": samling.GENRE_SOURCE, "genre": "gta"}, NOW
        )
    grund.measure_new(env, "gta", NOW)
    assert len(downloads) == 10 and not any(v.exists() for v in downloads)
    assert len(samling.genre_measured(con, "gta")) == 10
    grund.measure_new(env, "gta", NOW)
    assert len(downloads) == 14 and len(samling.genre_measured(con, "gta")) == 14


def test_a_clip_that_fails_to_measure_is_not_tried_again(env, monkeypatch) -> None:
    tries: list[str] = []

    def broken(url, folder):
        tries.append(url)
        raise RuntimeError("blocked")

    monkeypatch.setattr(viral, "_download", broken)
    con = samling.connect(env.data_dir / "samling.db")
    samling.record(
        con,
        {
            "url": "https://www.tiktok.com/@x/video/7000000000000000001",
            "source": samling.GENRE_SOURCE,
            "genre": "gta",
        },
        NOW,
    )
    grund.measure_new(env, "gta", NOW)
    grund.measure_new(env, "gta", NOW)
    assert len(tries) == 1 and samling.genre_measured(con, "gta") == []


# ---------- G5 och G6: reglerna och veckan ----------

RULES = {"rules": [{"text": f"Rule {i}", "based_on": ["length_s"]} for i in range(10)]}


def test_under_50_measured_clips_no_rules_and_no_ai_call(env) -> None:
    _viral_clips(env, 49)
    brain = _brain(env, RULES)
    grund.refresh(env, "gta", brain=brain, http=FakeApify(0.0, [], cost=0.1).client(), now=NOW)
    assert _calls(brain) == []
    saved = grund.load("gta", env.data_dir)
    assert saved["rules"] == [] and saved["measured"] == 49


def test_at_50_one_haiku_call_gives_at_most_8_rules_with_based_on(env) -> None:
    _viral_clips(env, 50)
    brain = _brain(env, RULES)
    grund.refresh(env, "gta", brain=brain, http=FakeApify(0.0, [], cost=0.1).client(), now=NOW)
    (call,) = _calls(brain)
    assert call["model"] == env.review_model
    saved = grund.load("gta", env.data_dir)
    assert len(saved["rules"]) == 8 and all(r["based_on"] == ["length_s"] for r in saved["rules"])
    md = (env.data_dir / "smak" / "_grund" / "gta.md").read_text(encoding="utf-8")
    assert "Rule 0" in md and "length_s" in md


def test_a_failed_ai_call_keeps_the_old_rules(env) -> None:
    _save_rules(env.data_dir)
    _viral_clips(env, 50)
    brain = _brain(env, error=RuntimeError("nej"))
    grund.refresh(env, "gta", brain=brain, http=FakeApify(0.0, [], cost=0.1).client(), now=NOW)
    assert grund.load("gta", env.data_dir)["rules"][0]["text"] == "Build up the chaos."


def test_refresh_runs_at_most_once_a_week_per_genre(env) -> None:
    fake = FakeApify(0.0, [], cost=0.1)
    brain = _brain(env, RULES)
    grund.refresh(env, "gta", brain=brain, http=fake.client(), now=NOW)
    grund.refresh(env, "gta", brain=brain, http=fake.client(), now=NOW + timedelta(days=3))
    assert len(fake.runs()) == 1
    grund.refresh(env, "fps", brain=brain, http=fake.client(), now=NOW + timedelta(days=3))
    assert len(fake.runs()) == 2
    grund.refresh(env, "gta", brain=brain, http=fake.client(), now=NOW + timedelta(days=7))
    assert len(fake.runs()) == 3


def test_the_learning_round_checks_the_genres_base(env, monkeypatch) -> None:
    from campaign import larande

    _set_genre(env, "gta")
    seen: list[str] = []
    monkeypatch.setattr(samling, "refresh_general", lambda settings: "ok")
    monkeypatch.setattr(grund, "refresh", lambda settings, genre, **kw: seen.append(genre) or "ok")
    larande.run_round(load_profile(PROFILE, env.profiles_dir), env)
    assert seen == []  # grunden körs efter att smakens lås har släppts, inte i rundan
    larande.refresh_base(load_profile(PROFILE, env.profiles_dir), env)
    assert seen == ["gta"]


def test_refresh_base_survives_errors_and_skips_a_genre_that_is_running(env, monkeypatch) -> None:
    from campaign import larande

    _set_genre(env, "gta")
    profile = load_profile(PROFILE, env.profiles_dir)
    monkeypatch.setattr(grund, "refresh", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("x")))
    larande.refresh_base(profile, env)  # loggar en varning
    calls: list[str] = []

    def again(settings, genre, **kw):
        calls.append(genre)
        larande.refresh_base(profile, settings)  # genren är redan i gång: hoppas över
        return "ok"

    monkeypatch.setattr(grund, "refresh", again)
    larande.refresh_base(profile, env)
    assert calls == ["gta"]


# ---------- G9: base i lärorundan ----------


def test_changes_give_base_when_the_campaign_has_few_own_clips(client, env) -> None:
    assert client.get(f"/campaign/profiles/{PROFILE}/changes").json()["base"] is None
    _set_genre(env, "gta")
    assert client.get(f"/campaign/profiles/{PROFILE}/changes").json()["base"] is None  # inga regler
    _save_rules(env.data_dir)
    _viral_clips(env, 29, name=PROFILE)
    base = client.get(f"/campaign/profiles/{PROFILE}/changes").json()["base"]
    assert base == {
        "genre": "gta",
        "label": "GTA",
        "rules": [{"text": "Build up the chaos.", "based_on": ["length_s"]}],
    }
    _viral_clips(env, 30, name=PROFILE)
    assert client.get(f"/campaign/profiles/{PROFILE}/changes").json()["base"] is None


# ---------- G10: länkens genre ----------

LINK = "https://www.tiktok.com/@x/video/7000000000000000009"


def test_suggest_asks_haiku_with_the_title(env, monkeypatch) -> None:
    from campaign import link

    monkeypatch.setattr(
        link,
        "link_facts",
        lambda url: {"title": "Valorant ace", "channel_name": "k", "site": "TikTok"},
    )
    brain = _brain(env, {"genre": "fps", "reason": "Valorant is a shooter."})
    assert grund.suggest(LINK, "gta", brain) == {"genre": "fps", "reason": "Valorant is a shooter."}
    (call,) = _calls(brain)
    assert call["model"] == env.review_model and "Valorant ace" in json.dumps(call["messages"])


def test_suggest_falls_back_to_the_campaigns_genre(env, monkeypatch) -> None:
    from campaign import link

    monkeypatch.setattr(link, "link_facts", lambda url: {"title": "t"})
    assert grund.suggest(LINK, "gta", _brain(env, error=RuntimeError("nej")))["genre"] == "gta"


def test_link_genre_route(client, env, monkeypatch) -> None:
    from campaign import link

    _set_genre(env, "prat")
    monkeypatch.setattr(link, "link_facts", lambda url: (_ for _ in ()).throw(RuntimeError("nät")))
    monkeypatch.setattr(
        taste_api, "Brain", lambda s, b: _brain(env, {"genre": "fps", "reason": "r"})
    )
    answer = client.post(
        f"/campaign/profiles/{PROFILE}/viral/link/genre", json={"url": LINK}, headers=KEY
    )
    assert answer.status_code == 200 and answer.json() == {
        "genre": "prat",
        "reason": "The campaign's genre.",
    }


def test_a_link_is_saved_with_the_chosen_genre(env, downloads, monkeypatch) -> None:
    from campaign import locate

    monkeypatch.setattr(locate, "try_locate", lambda *a, **k: None)
    _set_genre(env, "gta")
    profile = load_profile(PROFILE, env.profiles_dir)
    assert viral.add_link(profile, LINK, genre="fps")["genre"] == "fps"
    assert viral.add_link(profile, LINK)["genre"] == "gta"


def test_link_route_passes_the_genre(client, env, monkeypatch) -> None:
    seen: list = []
    monkeypatch.setattr(
        viral, "add_link", lambda profile, url, views=None, genre=None: seen.append(genre)
    )
    answer = client.post(
        f"/campaign/profiles/{PROFILE}/viral/link", json={"url": LINK, "genre": "fps"}, headers=KEY
    )
    assert answer.status_code == 202 and seen == ["fps"]
    bad = client.post(
        f"/campaign/profiles/{PROFILE}/viral/link", json={"url": LINK, "genre": "golf"}, headers=KEY
    )
    assert bad.status_code == 422


def test_content_rewards_clips_get_the_campaigns_genre(env, monkeypatch) -> None:
    from campaign import examples

    _set_genre(env, "gta")
    profile = load_profile(PROFILE, env.profiles_dir)
    monkeypatch.setattr(type(profile), "content_rewards_url", property(lambda self: "https://x"))
    monkeypatch.setattr(examples, "fetch", lambda url: {"clips": [{"post_url": LINK, "views": 5}]})
    assert [c["genre"] for c in viral._content_rewards(profile)] == ["gta"]


# ---------- G11: GET /campaign/genres/{genre} ----------


def test_genre_route_gives_the_state(client, env) -> None:
    _viral_clips(env, 12)
    body = client.get("/campaign/genres/gta").json()
    assert body == {
        "genre": "gta",
        "label": "GTA",
        "measured": 12,
        "needed": 50,
        "rules": [],
        "updated": None,
    }
    assert client.get("/campaign/genres/golf").status_code == 404


# ---------- fixrunda 1 ----------


def test_updated_is_not_saved_when_apify_or_haiku_failed(env, monkeypatch) -> None:
    _viral_clips(env, 50)
    fetched: list[str] = []
    monkeypatch.setattr(
        grund, "fetch", lambda *a: fetched.append("x") or ("Apify not fetched: stopped", False)
    )
    grund.refresh(env, "gta", brain=_brain(env, RULES), now=NOW)
    assert grund.load("gta", env.data_dir)["updated"] is None
    grund.refresh(env, "gta", brain=_brain(env, error=RuntimeError("nej")), now=NOW)
    monkeypatch.setattr(grund, "fetch", lambda *a: fetched.append("x") or ("Apify: 0 clips", True))
    grund.refresh(env, "gta", brain=_brain(env, error=RuntimeError("nej")), now=NOW)
    assert len(fetched) == 3 and grund.load("gta", env.data_dir)["updated"] is None
    grund.refresh(env, "gta", brain=_brain(env, RULES), now=NOW)
    assert grund.load("gta", env.data_dir)["updated"] == NOW.isoformat(timespec="seconds")


def test_any_error_in_one_measurement_does_not_stop_the_others(env, downloads, monkeypatch) -> None:
    con = samling.connect(env.data_dir / "samling.db")
    for post in _tiktok(2):
        samling.record(
            con, {"url": post["webVideoUrl"], "source": samling.GENRE_SOURCE, "genre": "gta"}, NOW
        )
    answers = iter([KeyError("x"), dict(TASTE)])

    def measure(video):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(taste, "measure", measure)
    assert grund.measure_new(env, "gta", NOW) == "1 clips measured"
    assert len(samling.genre_measured(con, "gta")) == 1
    assert samling.genre_unmeasured(con, "gta", 10) == []


def test_the_dead_ideas_list_is_gone() -> None:
    assert not hasattr(grund, "IDEAS")


def test_a_link_with_genre_none_gets_no_genre(env, downloads, monkeypatch) -> None:
    from campaign import locate

    monkeypatch.setattr(locate, "try_locate", lambda *a, **k: None)
    _set_genre(env, "gta")
    profile = load_profile(PROFILE, env.profiles_dir)
    assert viral.add_link(profile, LINK, genre="")["genre"] is None
    assert viral.add_link(profile, LINK, genre=None)["genre"] == "gta"


def test_link_route_accepts_an_empty_genre(client, env, monkeypatch) -> None:
    seen: list = []
    monkeypatch.setattr(
        viral, "add_link", lambda profile, url, views=None, genre=None: seen.append(genre)
    )
    for body in ({"url": LINK, "genre": ""}, {"url": LINK, "genre": None}, {"url": LINK}):
        answer = client.post(f"/campaign/profiles/{PROFILE}/viral/link", json=body, headers=KEY)
        assert answer.status_code == 202
    assert seen == ["", None, None]


def test_old_clips_without_genre_count_with_the_campaigns_genre(env) -> None:
    _set_genre(env, "gta")
    _viral_clips(env, 3, name=PROFILE)
    path = env.data_dir / "viral" / f"{PROFILE}.json"
    clips = json.loads(path.read_text(encoding="utf-8"))
    for clip in clips:
        del clip["genre"]
    path.write_text(json.dumps(clips), encoding="utf-8")
    _viral_clips(env, 2, genre="fps", name="annan")
    assert len(grund.measured(env, "gta")) == 3 and len(grund.measured(env, "fps")) == 2


def test_suggest_without_campaign_genre_gives_no_guess(env, monkeypatch) -> None:
    from campaign import link

    monkeypatch.setattr(link, "link_facts", lambda url: {"title": "t"})
    answer = grund.suggest(LINK, None, _brain(env, error=RuntimeError("nej")))
    assert answer == {"genre": None, "reason": "No guess."}


def test_learning_base_reads_the_list_with_viral_load(env, monkeypatch) -> None:
    from campaign import larande

    _set_genre(env, "gta")
    _save_rules(env.data_dir)
    profile = load_profile(PROFILE, env.profiles_dir)
    monkeypatch.setattr(viral, "load", lambda p: [{"taste": TASTE}] * 30)
    assert larande.base(profile, env) is None
    monkeypatch.setattr(viral, "load", lambda p: [])
    assert larande.base(profile, env)["genre"] == "gta"


# ---------- fixrunda 2 ----------


def test_a_failed_fetch_flags_the_error_and_refresh_keeps_updated_whatever_the_text(
    env, monkeypatch
) -> None:
    def broken(*a, **k):
        raise httpx.ConnectError("nere")

    monkeypatch.setattr(samling, "_run", broken)
    assert grund.fetch(env, "gta", NOW, http=httpx.Client())[1] is False
    _viral_clips(env, 50)
    monkeypatch.setattr(grund, "fetch", lambda *a: ("any text", False))
    grund.refresh(env, "gta", brain=_brain(env, RULES), now=NOW)
    assert grund.load("gta", env.data_dir)["updated"] is None
