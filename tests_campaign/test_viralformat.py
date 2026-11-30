"""Virala format i klipploggen: varje klipp kan ha namnet på formatmallen det gjordes i (viral_format), och
Statistik visar per format hur många klipp som är postade, visningarna, andelen som når 2 000 och engagemanget.
Kampanjens format (format: clutch, funny) är en annan sak och står kvar som förut."""

from __future__ import annotations

import re
import sqlite3

import pytest

from campaign import cli, editor, efterlikna, formatjobb, formatmall, formatrender
from campaign.cliplog import ClipLog

from .conftest import needs_subtitles
from .test_api import client  # noqa: F401  (fixture)
from .test_matt import _old_cliplog
from .test_ny_version import _make, vclip  # noqa: F401  (fixture)

TIKTOK = "https://www.tiktok.com/@me/video/{n}"


def format_stats(clips: list[dict], **limits) -> list[dict]:
    # Hämtas här som i test_matt: campaign.metrics går inte att importera först av alla (cirkel via schedule).
    from campaign.metrics import format_stats as stats

    return stats(clips, **limits)


def _add(
    log: ClipLog, viral_format: str | None = None, profile: str = "skiimasktimmy", **fields
) -> int:
    return log.add(
        vod_id="123",
        profile=profile,
        file="",
        title="No way",
        caption="x",
        status="godkand",
        viral_format=viral_format,
        **fields,
    )


def _post(log: ClipLog, clip_id: int, n: int = 1, **stats) -> None:
    """Ett inlägg på klippet. Klippets siffror räknas fram ur inläggen."""
    post_id = log.add_post(
        clip_id, "tiktok", TIKTOK.format(n=f"{clip_id}{n}"), account=f"konto-{n}"
    )
    if stats:
        log.update_post(post_id, **stats)


def _clip(viral_format: str | None, views: int | None, status: str = "postad", **stats) -> dict:
    """Ett klipp som format_stats ser det: en rad ur ClipLog.list()."""
    return {
        "viral_format": viral_format,
        "status": status,
        "views": views,
        "likes": None,
        "comments": None,
        "shares": None,
        **stats,
    }


def _by_name(stats: list[dict]) -> dict:
    return {row["viral_format"]: row for row in stats}


# ---------- kolumnen ----------


def test_an_old_cliplog_gets_the_column_and_keeps_every_row(tmp_path) -> None:
    for version in (2, 3):
        path = tmp_path / f"klipp{version}.db"
        _old_cliplog(path, version)
        with sqlite3.connect(path) as db:
            old = db.execute("SELECT * FROM clips ORDER BY id").fetchall()
            columns = [row[1] for row in db.execute("PRAGMA table_info(clips)")]
        assert "viral_format" not in columns

        log = ClipLog(path)

        with sqlite3.connect(path) as db:
            assert (
                db.execute(f"SELECT {', '.join(columns)} FROM clips ORDER BY id").fetchall() == old
            )  # noqa: S608
            assert db.execute("SELECT viral_format FROM clips").fetchall() == [(None,), (None,)]
        assert [clip["viral_format"] for clip in log.list()] == [None, None]
        ClipLog(path)  # en gång till: inget ändras och inget fel
        assert (
            _by_name(format_stats(log.list()))[None]["posted"] == 2
        )  # gamla klipp räknas som inget format


def test_the_format_is_saved_with_a_new_clip_and_is_not_the_campaign_format(settings) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    with_both = _add(log, "payoff-forst", clip_format="funny")
    without = _add(log, clip_format="clutch")

    assert (log.get(with_both)["viral_format"], log.get(with_both)["format"]) == (
        "payoff-forst",
        "funny",
    )
    assert (log.get(without)["viral_format"], log.get(without)["format"]) == (None, "clutch")


# ---------- siffrorna per format ----------


def test_median_average_and_share_per_format_with_2000_as_reached() -> None:
    clips = [
        _clip("payoff-forst", 500),
        _clip("payoff-forst", 3000),
        _clip("payoff-forst", 10000),
        # Jämnt antal: medianen är mitt emellan de två i mitten. 2 000 når gränsen, 1 999 gör det inte.
        _clip("fraga-hook", 9001),
        _clip("fraga-hook", 100),
        _clip("fraga-hook", 2000),
        _clip("fraga-hook", 1999),
    ]

    stats = _by_name(format_stats(clips))

    assert stats["payoff-forst"] == {
        "viral_format": "payoff-forst",
        "posted": 3,
        "with_views": 3,
        "median_views": 3000,
        "avg_views": 4500,
        "reached": 2,
        "reached_pct": pytest.approx(66.67, abs=0.01),
        "engagement": 0.0,
    }
    fraga = stats["fraga-hook"]
    assert (fraga["posted"], fraga["median_views"], fraga["avg_views"]) == (4, 1999.5, 3275)
    assert (fraga["reached"], fraga["reached_pct"]) == (2, 50.0)


def test_another_limit_than_2000_can_be_asked_for() -> None:
    clips = [_clip("payoff-forst", 500), _clip("payoff-forst", 3000), _clip("payoff-forst", 10000)]

    assert format_stats(clips, min_views=500)[0]["reached"] == 3
    assert format_stats(clips, min_views=3001)[0]["reached"] == 1


def test_clips_without_a_format_are_one_group_and_names_are_trimmed() -> None:
    clips = [
        _clip(None, 100),
        _clip("", 300),
        _clip("   ", 500),
        _clip(" payoff-forst ", 700),
        _clip("payoff-forst", 900),
    ]

    stats = _by_name(format_stats(clips))

    assert set(stats) == {None, "payoff-forst"}
    assert (stats[None]["posted"], stats[None]["median_views"]) == (3, 300)
    assert (stats["payoff-forst"]["posted"], stats["payoff-forst"]["median_views"]) == (2, 800)


def test_only_posted_clips_count() -> None:
    clips = [
        _clip("payoff-forst", 5000, status=status)
        for status in ("renderad", "underkand", "godkand", "nekad", "postad_utan_lank")
    ]
    assert format_stats(clips) == []

    posted = [
        _clip("payoff-forst", 5000, status=status)
        for status in ("postad", "inskickad", "analytics_inskickad", "betald")
    ]
    assert format_stats(clips + posted)[0]["posted"] == 4


def test_a_posted_clip_without_views_counts_as_posted_but_not_in_the_numbers() -> None:
    clips = [
        _clip("payoff-forst", None),
        _clip("payoff-forst", 4000),
        _clip("payoff-forst", 0),
        _clip("ny-mall", None),
    ]

    stats = _by_name(format_stats(clips))

    # 0 visningar är ett känt tal, None är okänt.
    assert stats["payoff-forst"] == {
        "viral_format": "payoff-forst",
        "posted": 3,
        "with_views": 2,
        "median_views": 2000,
        "avg_views": 2000,
        "reached": 1,
        "reached_pct": 50.0,
        "engagement": 0.0,
    }
    assert stats["ny-mall"] == {
        "viral_format": "ny-mall",
        "posted": 1,
        "with_views": 0,
        "median_views": None,
        "avg_views": None,
        "reached": 0,
        "reached_pct": None,
        "engagement": None,
    }


def test_engagement_is_all_reactions_over_all_views_in_the_format() -> None:
    clips = [
        _clip("payoff-forst", 100, likes=50),  # 50 % för sig
        _clip("payoff-forst", 9900, likes=50, comments=30, shares=20),  # cirka 1 % för sig
        _clip("payoff-forst", None, likes=7),  # utan visningar: räknas inte
        _clip("noll", 0, likes=3),
    ]

    stats = _by_name(format_stats(clips))

    assert stats["payoff-forst"]["engagement"] == pytest.approx(
        1.5
    )  # 150 av 10 000, inte snittet av 50 och 1
    assert stats["noll"]["engagement"] is None  # inga visningar att dela med


def test_the_best_format_comes_first_and_no_format_last() -> None:
    clips = [
        _clip(None, 90000),
        _clip("svag", 300),
        _clip("ny-mall", None),
        _clip("stark", 8000),
        _clip("alfa", 300),
    ]

    assert [row["viral_format"] for row in format_stats(clips)] == [
        "stark",
        "alfa",
        "svag",
        "ny-mall",
        None,
    ]


# ---------- genom klipploggen och API:t ----------


def test_the_api_gives_the_numbers_per_format_from_the_posts(client, settings) -> None:  # noqa: F811
    log = ClipLog(settings.data_dir / "klipp.db")
    two_posts = _add(log, "payoff-forst")
    _post(log, two_posts, 1, views=1500, likes=30)
    _post(
        log, two_posts, 2, views=1000, likes=10, comments=5, shares=5
    )  # klippet: 2 500 visningar, 50 reaktioner
    low = _add(log, "payoff-forst")
    _post(log, low, views=500)
    _add(log, "payoff-forst")  # godkänt men inte postat
    plain = _add(log)
    _post(log, plain, views=7000, likes=70)

    stats = client.get("/campaign/viral-formats").json()

    assert stats == [
        {
            "viral_format": "payoff-forst",
            "posted": 2,
            "with_views": 2,
            "median_views": 1500,
            "avg_views": 1500,
            "reached": 1,
            "reached_pct": 50.0,
            "engagement": pytest.approx(100 * 50 / 3000),
        },
        {
            "viral_format": None,
            "posted": 1,
            "with_views": 1,
            "median_views": 7000,
            "avg_views": 7000,
            "reached": 1,
            "reached_pct": 100.0,
            "engagement": 1.0,
        },
    ]


def test_the_api_can_show_one_campaign(client, settings) -> None:  # noqa: F811
    log = ClipLog(settings.data_dir / "klipp.db")
    _post(log, _add(log, "payoff-forst"), views=3000)
    _post(log, _add(log, "payoff-forst", profile="annan"), views=100)
    _post(log, _add(log, "fraga-hook", profile="annan"), views=200)

    timmy = client.get("/campaign/viral-formats", params={"profile": "skiimasktimmy"}).json()
    other = client.get("/campaign/viral-formats", params={"profile": "annan"}).json()

    assert [(row["viral_format"], row["posted"], row["median_views"]) for row in timmy] == [
        ("payoff-forst", 1, 3000)
    ]
    assert [(row["viral_format"], row["median_views"]) for row in other] == [
        ("fraga-hook", 200),
        ("payoff-forst", 100),
    ]
    assert (
        client.get("/campaign/viral-formats").json()[0]["posted"] == 2
    )  # utan val: alla kampanjer


def test_a_clip_in_the_api_says_its_format(client, settings) -> None:  # noqa: F811
    log = ClipLog(settings.data_dir / "klipp.db")
    _add(log, "payoff-forst")
    _add(log)

    assert [clip["viral_format"] for clip in client.get("/campaign/clips").json()] == [
        "payoff-forst",
        None,
    ]


# ---------- en ny version ärver formatets namn ----------


# ---------- ett formatklipp kan inte redigeras än ----------
# Editorn och Ny version renderar om klippet med finish_clip, som inte kan formatet: klippet skulle tappa det.

NOT_YET = "A clip made in a viral format cannot be edited yet."


@pytest.mark.parametrize("status", ["renderad", "underkand", "godkand", "nekad"])
def test_a_format_clip_cannot_be_edited(tmp_path, status: str) -> None:
    raw = tmp_path / "clip_01_a.mp4"
    raw.write_bytes(b"mp4")  # råklippet finns: det är formatet som stoppar

    assert editor.why_not({"status": status, "viral_format": "payoff-first"}, raw) == NOT_YET


@pytest.mark.parametrize("no_format", [None, "", "  "])
def test_a_clip_without_a_format_can_still_be_edited(tmp_path, no_format) -> None:
    raw = tmp_path / "clip_01_a.mp4"
    raw.write_bytes(b"mp4")

    assert editor.why_not({"status": "renderad", "viral_format": no_format}, raw) is None
    assert editor.why_not({"status": "renderad"}, raw) is None  # en rad från en äldre klipplogg


@needs_subtitles
def test_a_format_clip_gets_no_new_version(vclip) -> None:  # noqa: F811
    api_client, log, clip_id = vclip
    with sqlite3.connect(log.db_path) as db:  # originalet gjordes i ett format
        db.execute("UPDATE clips SET viral_format = 'payoff-first' WHERE id = ?", (clip_id,))
    clips = len(log.list())

    answer = _make(api_client, clip_id, start_cut_s=1.2)  # utan formatet ger samma anrop en version (201)

    assert (answer.status_code, answer.json()["detail"]) == (400, NOT_YET)
    assert len(log.list()) == clips  # ingen version gjordes


# ---------- python -m campaign efterlikna --format ----------

FORMAT = "rubrik-over-bilden"  # en av mallarna i format/


@pytest.fixture
def steps(settings, monkeypatch) -> dict:
    """Kommandot efterlikna utan klippning: det som cmd_efterlikna ger efterlikna.run, och mallen och
    körningen som formatjobb fick när stegen byggdes."""
    seen: dict = {}

    def run(vod_id, profile, settings, **how) -> int:
        seen["run"] = {"vod_id": vod_id, "profile": profile.name, **how}
        return 0

    def step(name: str):
        def make(mall, job):
            seen[name] = (mall, job)
            return f"{name} i {mall.name}"

        return make

    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(efterlikna, "run", run)
    monkeypatch.setattr(formatjobb, "make_cut", step("cut"))
    monkeypatch.setattr(formatjobb, "make_finish", step("finish"))
    # kampanjen tillåter mallen här, oavsett vad formatrender.blocked säger om Timmys profil
    monkeypatch.setattr(formatrender, "blocked", lambda mall, profile: None)
    return seen


def test_efterlikna_with_a_format_cuts_and_finishes_in_that_format(steps) -> None:
    assert (
        cli.main(["efterlikna", "123", "--format", FORMAT, "--game", "Arc Raiders", "--max", "2"])
        == 0
    )

    run = steps["run"]
    assert (run["cut"], run["finish"]) == (f"cut i {FORMAT}", f"finish i {FORMAT}")
    assert (run["vod_id"], run["profile"], run["game"], run["max_n"]) == (
        "123",
        "skiimasktimmy",
        "Arc Raiders",
        2,
    )
    for mall, job in (steps["cut"], steps["finish"]):
        assert mall == formatmall.load(FORMAT)
        assert (job.vod_id, job.profile.name, job.game) == ("123", "skiimasktimmy", "Arc Raiders")
        assert (
            job.log is run["log"]
        )  # klippen hamnar i samma klipplogg som efterlikna.run skriver förebilden i


def test_efterlikna_without_a_format_runs_as_before(steps) -> None:
    assert cli.main(["efterlikna", "123", "--game", "Arc Raiders"]) == 0

    assert set(steps) == {"run"}  # formatjobb bygger inga steg
    assert set(steps["run"]) == {
        "vod_id",
        "profile",
        "log",
        "brain",
        "game",
        "max_n",
    }  # varken cut eller finish


def test_a_dry_run_with_a_format_only_lists(steps) -> None:
    assert cli.main(["efterlikna", "123", "--format", FORMAT, "--dry-run"]) == 0

    assert steps["run"]["dry_run"] is True
    assert "brain" not in steps["run"]


@pytest.mark.parametrize("more", [[], ["--dry-run"]])
@pytest.mark.parametrize("name", ["finns-inte", "../hemlig"])
def test_an_unknown_format_stops_and_lists_the_formats(steps, name: str, more: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["efterlikna", "123", "--format", name, *more])

    message = stopped.value.code  # en text: Python skriver den på stderr och avslutar med kod 1
    assert isinstance(message, str)
    assert name in message
    for mall in formatmall.all_malls():
        assert mall.name in message
    assert steps == {}  # inget klipps


def test_efterlikna_with_a_format_ends_with_how_many_clips_could_not_be_cut(steps, monkeypatch, capsys) -> None:
    fake_run = efterlikna.run

    def run(*args, **how) -> int:
        print("Råklippen ligger i out/123. Klara klipp väntar i Att granska.")  # efterliknas egen sista rad
        steps["cut"][1].uncut = 2  # som make_cut räknar valen som inte gick att skära
        return fake_run(*args, **how)

    monkeypatch.setattr(efterlikna, "run", run)
    assert cli.main(["efterlikna", "123", "--format", FORMAT]) == 0

    assert capsys.readouterr().out.strip().splitlines()[-1] == "2 klipp gick inte att skära."


@pytest.mark.parametrize("argv", [["--format", FORMAT, "--dry-run"], []])
def test_a_dry_run_and_a_run_without_a_format_say_nothing_about_cutting(steps, capsys, argv: list[str]) -> None:
    assert cli.main(["efterlikna", "123", *argv]) == 0

    assert "skära" not in capsys.readouterr().out


@pytest.mark.parametrize("more", [[], ["--dry-run"]])
def test_a_format_the_campaign_does_not_allow_stops_with_the_reason(steps, monkeypatch, more: list[str]) -> None:
    reason = "Formatet rubrik-over-bilden kräver en rubrik, och kampanjen skiimasktimmy tillåter ingen."
    asked = []
    monkeypatch.setattr(formatrender, "blocked", lambda mall, profile: asked.append((mall.name, profile.name)) or reason)

    with pytest.raises(SystemExit) as stopped:
        cli.main(["efterlikna", "123", "--format", FORMAT, *more])

    assert stopped.value.code == reason  # en text: Python skriver den på stderr och avslutar med kod 1
    assert asked == [(FORMAT, "skiimasktimmy")]
    assert steps == {}  # inget klipps


@pytest.fixture
def broken_mall(tmp_path, monkeypatch) -> None:
    """format/ i tmp_path med en kopia av FORMAT och en trasig mall (trasig.yaml), som cli och taste_api läser
    (formatmall.REPO och load)."""
    folder = tmp_path / formatmall.FOLDER
    folder.mkdir()
    (folder / f"{FORMAT}.yaml").write_bytes((formatmall.REPO / formatmall.FOLDER / f"{FORMAT}.yaml").read_bytes())
    (folder / "trasig.yaml").write_text("title: [", encoding="utf-8")
    real = formatmall.load
    with pytest.raises(ValueError):
        real("trasig", tmp_path)
    monkeypatch.setattr(formatmall, "REPO", tmp_path)
    monkeypatch.setattr(formatmall, "load", lambda name, root=tmp_path: real(name, root))


@pytest.fixture
def wrong_number(tmp_path, monkeypatch) -> str:
    """format/ med en kopia av FORMAT där hook.seconds inte är ett tal. Ger mallens namn."""
    folder = tmp_path / formatmall.FOLDER
    folder.mkdir()
    text = (formatmall.REPO / formatmall.FOLDER / f"{FORMAT}.yaml").read_text(encoding="utf-8")
    (folder / f"{FORMAT}.yaml").write_text(re.sub(r"(?m)^  seconds: .*$", "  seconds: abc", text), encoding="utf-8")
    real = formatmall.load
    monkeypatch.setattr(formatmall, "REPO", tmp_path)
    monkeypatch.setattr(formatmall, "load", lambda name, root=tmp_path: real(name, root))
    return FORMAT


def test_a_format_with_a_field_that_is_not_a_number_stops_with_a_text(steps, wrong_number) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["efterlikna", "123", "--format", wrong_number])

    message = stopped.value.code  # en text, inte en traceback från formatrender.blocked
    assert isinstance(message, str) and "hook.seconds" in message
    assert "run" not in steps


def test_an_unknown_format_lists_the_names_also_when_another_mall_is_broken(steps, broken_mall) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["efterlikna", "123", "--format", "finns-inte"])

    message = stopped.value.code  # en text och kod 1, inte en traceback från den trasiga mallen
    assert isinstance(message, str) and "finns-inte" in message
    assert f"{FORMAT}, trasig" in message


def test_the_broken_mall_itself_stops_with_a_text(steps, broken_mall) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["efterlikna", "123", "--format", "trasig"])

    message = stopped.value.code  # en text, inte en traceback
    assert isinstance(message, str) and "format/trasig.yaml" in message
    assert "run" not in steps