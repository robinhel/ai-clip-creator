"""Samlingen av virala klipp: mätningar, rangordning och Apify-spärren. Inga riktiga anrop görs."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from campaign import apify, samling

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
TOKEN = "hemlig-testtoken-123"


@pytest.fixture
def con(tmp_path):
    return samling.connect(tmp_path / "samling.db")


def post(
    con, url: str, account: str, age_h: float, views: tuple[int, int], gap_h: float = 3.0
) -> None:
    """Ett inlägg skapat age_h timmar före NOW, mätt gap_h timmar före NOW och vid NOW."""
    created = NOW - timedelta(hours=age_h)
    for at, seen in ((NOW - timedelta(hours=gap_h), views[0]), (NOW, views[1])):
        samling.record(
            con,
            {
                "url": url,
                "platform": "tiktok",
                "account": account,
                "created": created,
                "title": "",
                "source": "apify",
                "views": seen,
            },
            at,
        )


def rows(lines: list[str], url: str) -> str:
    return next(line for line in lines if url in line)


def test_a_post_growing_five_times_faster_than_its_account_is_picked(con, tmp_path) -> None:
    # sneda värden: medianen 60 ger 5×, ett medelvärde (370) skulle inte välja star
    for n, per_h in enumerate((50, 60, 1000)):
        post(con, f"https://www.tiktok.com/@a/video/{n}", "a", 10 + n, (1000, 1000 + per_h * 3))
    post(con, "https://www.tiktok.com/@a/video/star", "a", 11, (1000, 1000 + 300 * 3))
    # mycket äldre inlägg från samma konto: får inte dra upp medianen
    post(
        con, "https://www.tiktok.com/@a/video/gammal-snabb", "a", 300, (10_000, 10_000 + 10_000 * 3)
    )
    # massor av visningar men långsam fart
    post(
        con,
        "https://www.tiktok.com/@a/video/gammal-stor",
        "a",
        320,
        (5_000_000, 5_000_000 + 20 * 3),
    )
    out = tmp_path / "samling" / "utvalda.txt"
    lines = samling.lista(con, out, NOW, 3.0)
    ranked = [line for line in lines if "tiktok.com" in line]
    assert "video/2" in ranked[0] and "video/star" in ranked[1]
    assert "5,0×" in rows(lines, "video/star")
    assert "kontot" in rows(lines, "video/star")
    assert "för få att jämföra med" in rows(lines, "gammal-stor")
    assert out.read_text(encoding="utf-8").split() == [
        "https://tiktok.com/@a/video/2",
        "https://tiktok.com/@a/video/star",
    ]
    assert f"Hitta dem i en VOD: python -m campaign viral vod <VOD-id> {out}" in lines


def test_an_account_with_one_post_is_compared_with_the_whole_collection(con, tmp_path) -> None:
    for n, per_h in enumerate((100, 200, 300)):
        post(con, f"https://www.tiktok.com/@k{n}/video/{n}", f"k{n}", 10, (0, per_h * 3))
    post(con, "https://www.tiktok.com/@solo/video/9", "solo", 10, (0, 600 * 3))
    lines = samling.lista(con, tmp_path / "utvalda.txt", NOW, 3.0)
    line = rows(lines, "@solo")
    assert "3,0×" in line and "hela samlingen" in line
    assert (tmp_path / "utvalda.txt").read_text(encoding="utf-8").split() == [
        "https://tiktok.com/@solo/video/9"
    ]


def test_measurements_less_than_two_hours_apart_give_no_speed(con, tmp_path) -> None:
    post(con, "https://www.tiktok.com/@a/video/1", "a", 10, (0, 9000), gap_h=1.5)
    text = "\n".join(samling.lista(con, tmp_path / "utvalda.txt", NOW, 3.0))
    assert "1 inlägg väntar" in text
    assert "mät igen om tidigast 2026-11-26 12:30 UTC" in text
    assert (tmp_path / "utvalda.txt").read_text(encoding="utf-8") == ""


def test_the_same_url_with_and_without_query_is_one_post(con) -> None:
    samling.add_links(
        con,
        [
            "https://www.tiktok.com/@a/video/1?lang=en&is_from=x",
            "http://www.tiktok.com/@a/video/1",
            "https://www.tiktok.com/@a/video/1/",
        ],
        NOW,
    )
    assert con.execute("SELECT url FROM posts").fetchall() == [("https://tiktok.com/@a/video/1",)]


def test_tiktok_with_and_without_www_is_one_post_and_two_youtube_ids_are_two(con) -> None:
    samling.add_links(
        con,
        [
            "https://www.tiktok.com/@a/video/1",
            "https://tiktok.com/@a/video/1",
            "https://www.youtube.com/watch?v=AAA&t=10s",
            "https://youtube.com/watch?v=BBB",
            "https://www.youtube.com/watch?v=AAA",
        ],
        NOW,
    )
    assert sorted(u for (u,) in con.execute("SELECT url FROM posts")) == [
        "https://tiktok.com/@a/video/1",
        "https://youtube.com/watch?v=AAA",
        "https://youtube.com/watch?v=BBB",
    ]


def _iso(at: datetime) -> str:
    return at.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class FakeApify:
    """Låtsas-Apify. limits är månadens förbrukning, eller ett tal som är svarskoden när det är ett fel."""

    def __init__(
        self,
        usage: float | None,
        items: list[dict] | None = None,
        status: int = 200,
        run_error: int | Exception | None = None,
        start: str | None = None,
        cost: float | None = None,
        old_run: bool = False,
        max_usd: float | None = 5.0,
        shorts: list[dict] | None = None,
    ):
        """cost är körningens usageTotalUsd i körningsinfon; None ger fel när körningarna läses. old_run lägger
        bara en körning som startade en timme före vårt anrop i listan."""
        self.usage, self.items, self.status = usage, items or [], status
        self.run_error, self.start, self.cost, self.old_run = run_error, start, cost, old_run
        self.max_usd, self.shorts = max_usd, shorts or []
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert TOKEN not in str(request.url)
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if request.url.path == "/v2/users/me/limits":
            if self.status != 200:
                return httpx.Response(self.status, json={"error": {"message": "nej"}})
            data = {"current": {"monthlyUsageUsd": self.usage}}
            if self.max_usd is not None:
                data["limits"] = {"maxMonthlyUsageUsd": self.max_usd}
            if self.start:
                data["monthlyUsageCycle"] = {
                    "startAt": self.start,
                    "endAt": "2026-12-20T00:00:00.000Z",
                }
            return httpx.Response(200, json={"data": data})
        actor = request.url.path.split("/")[3] if request.url.path.startswith("/v2/acts/") else None
        assert actor in (None, apify.TIKTOK, apify.SHORTS)
        if request.url.path == f"/v2/acts/{actor}/runs":
            assert request.url.params["desc"] == "1" and request.url.params["limit"] == "5"
            if self.cost is None:
                return httpx.Response(500, json={"error": {"message": "nej"}})
            now = datetime.now(UTC)
            runs = [{"id": "gammal", "startedAt": _iso(now - timedelta(hours=1))}]
            if not self.old_run:
                runs.insert(0, {"id": "var", "startedAt": _iso(now)})
            return httpx.Response(200, json={"data": {"items": runs}})
        if request.url.path.startswith("/v2/actor-runs/"):
            assert request.url.path == "/v2/actor-runs/var"
            return httpx.Response(200, json={"data": {"id": "var", "usageTotalUsd": self.cost}})
        assert request.url.path == f"/v2/acts/{actor}/run-sync-get-dataset-items"
        if isinstance(self.run_error, Exception):
            raise self.run_error
        if self.run_error:
            return httpx.Response(self.run_error, json={"error": {"message": "nej"}})
        return httpx.Response(201, json=self.shorts if actor == apify.SHORTS else self.items)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))

    def runs(self, actor: str | None = None) -> list[httpx.Request]:
        return [
            r
            for r in self.requests
            if r.method == "POST" and (actor is None or f"/{actor}/" in r.url.path)
        ]


CONFIG = {
    "content_rewards": [],
    "apify": {"hashtags": ["bodycam"], "search": [], "profiles": [], "per_query": 5},
}
ITEMS = [
    {
        "webVideoUrl": "https://www.tiktok.com/@x/video/1?q=1",
        "playCount": 1000,
        "createTimeISO": "2026-11-26T02:00:00.000Z",
        "authorMeta": {"name": "x"},
        "text": "galet",
    },
    {
        "webVideoUrl": "https://www.tiktok.com/@y/video/2",
        "playCount": 50,
        "createTime": 1795600000,
        "authorMeta.name": "y",
        "text": "lugnt",
    },
]


def measure(con, fake: FakeApify, now=NOW, cfg=CONFIG, token=TOKEN, **kwargs) -> str:
    return "\n".join(samling.measure(con, cfg, token, now, http=fake.client(), **kwargs))


def test_apify_is_not_run_when_apify_says_the_month_is_almost_used(con) -> None:
    fake = FakeApify(4.46)
    text = measure(con, fake)
    assert not fake.runs() and "Apify körs inte" in text and TOKEN not in text


def test_with_ten_cents_left_no_run_starts_since_the_actor_needs_fifty(con) -> None:
    fake = FakeApify(4.40, ITEMS)
    text = measure(con, fake)
    assert not fake.runs() and "less than 0.50 US$ is left under the month's cap" in text
    assert not con.execute("SELECT COUNT(*) FROM apify_runs").fetchone()[0]


@pytest.mark.parametrize(("spent", "runs"), [(4.00, 1), (4.01, 0)])
def test_a_run_starts_only_when_fifty_cents_are_left(con, spent, runs) -> None:
    fake = FakeApify(spent, ITEMS)
    measure(con, fake)
    assert len(fake.runs()) == runs
    assert all(float(r.url.params["maxTotalChargeUsd"]) == 0.5 for r in fake.runs())


def many_items(n: int) -> list[dict]:
    return [{**ITEMS[0], "webVideoUrl": f"https://www.tiktok.com/@x/video/{i}"} for i in range(n)]


def test_the_real_cost_from_apify_is_saved_instead_of_the_estimate(con) -> None:
    fake = FakeApify(1.00, many_items(134), cost=0.4968)
    text = measure(con, fake)
    assert con.execute("SELECT cost_usd, done FROM apify_runs").fetchall() == [(0.4968, 1)]
    assert "Apify: 134 inlägg" in text and TOKEN not in text


def test_when_the_run_info_cannot_be_read_the_cost_is_at_most_the_cap(con) -> None:
    fake = FakeApify(4.00, many_items(134))  # 134 × 0,005 = 0,67, men bara 0,50 är kvar av månaden
    text = measure(con, fake)
    assert con.execute("SELECT cost_usd, done FROM apify_runs").fetchall() == [(0.5, 1)]
    assert con.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 134
    assert "Apify: 134 inlägg" in text


def test_a_run_that_started_before_ours_is_not_used(con) -> None:
    fake = FakeApify(1.00, ITEMS, cost=9.99, old_run=True)
    measure(con, fake)
    assert not [r for r in fake.requests if r.url.path.startswith("/v2/actor-runs/")]
    assert con.execute("SELECT cost_usd, done FROM apify_runs").fetchall() == [(0.01, 1)]


def test_apify_is_not_run_when_our_own_count_is_higher_than_apifys(con) -> None:
    con.execute(
        "INSERT INTO apify_runs (at, cost_usd) VALUES (?, ?)",
        ((NOW - timedelta(days=1)).isoformat(), 4.46),
    )
    fake = FakeApify(1.00)
    assert "Apify körs inte" in measure(con, fake)
    assert not fake.runs()


def test_apify_is_not_run_when_the_limits_cannot_be_read(con) -> None:
    fake = FakeApify(None, status=500)
    text = measure(con, fake)
    assert not fake.runs() and "Apify körs inte" in text and "usage" in text


def test_a_run_is_capped_at_one_dollar_and_its_cost_is_saved(con) -> None:
    fake = FakeApify(3.00, ITEMS)
    text = measure(con, fake)
    (run,) = fake.runs()
    assert float(run.url.params["maxTotalChargeUsd"]) == 1.0
    body = json.loads(run.content)
    assert body["hashtags"] == ["bodycam"] and body["resultsPerPage"] == 5
    assert all(body[key] is False for key in body if key.startswith("shouldDownload"))
    assert con.execute("SELECT SUM(cost_usd) FROM apify_runs").fetchone()[0] == pytest.approx(0.01)
    accounts = dict(con.execute("SELECT url, account FROM posts").fetchall())
    assert accounts == {"https://tiktok.com/@x/video/1": "x", "https://tiktok.com/@y/video/2": "y"}
    assert "Apify: 2 inlägg" in text


def test_the_second_apify_measurement_reuses_the_post_urls_instead_of_searching(con) -> None:
    measure(con, FakeApify(1.00, ITEMS))
    early = FakeApify(1.00, ITEMS)
    assert "mät igen om tidigast" in measure(con, early, now=NOW + timedelta(hours=1))
    assert not early.runs()
    later = FakeApify(1.00, ITEMS)
    measure(con, later, now=NOW + timedelta(hours=3))
    body = json.loads(later.runs()[0].content)
    assert sorted(body["postURLs"]) == [
        "https://tiktok.com/@x/video/1",
        "https://tiktok.com/@y/video/2",
    ]
    assert not body.get("hashtags")
    counts = con.execute("SELECT COUNT(*) FROM measurements GROUP BY url").fetchall()
    assert counts == [(2,), (2,)]


def test_without_a_token_apify_is_skipped_and_content_rewards_is_measured(con) -> None:
    clips = [
        {
            "post_url": "https://www.tiktok.com/@cr/video/7441234567890123456?x=1",
            "views": 9000,
            "platform": "tiktok",
            "title": "topp",
            "video_url": None,
            "name": "crnamn",
        }
    ]
    cfg = {**CONFIG, "content_rewards": ["https://contentrewards.com/c/campaigns/abc"]}
    fake = FakeApify(1.00)
    text = measure(con, fake, cfg=cfg, token="", cr_fetch=lambda url: {"clips": clips})
    assert "Apify hoppas över: APIFY_TOKEN saknas i .env." in text
    assert not fake.requests
    created, account = con.execute("SELECT created, account FROM posts").fetchone()
    assert account == "cr"
    assert created == datetime.fromtimestamp(7441234567890123456 >> 32, UTC).isoformat()
    assert con.execute("SELECT views FROM measurements").fetchall() == [(9000,)]


def test_a_failing_source_does_not_stop_the_others(con) -> None:
    samling.add_links(con, ["https://www.youtube.com/shorts/abc"], NOW)

    def cr_fetch(url):
        raise RuntimeError("Content Rewards svarar inte. Försök igen om en stund.")

    def info(url):
        return {"view_count": 42, "timestamp": 1795600000, "uploader": "robin", "title": "egen"}

    cfg = {**CONFIG, "content_rewards": ["https://contentrewards.com/c/campaigns/abc"]}
    text = measure(con, FakeApify(1.00, ITEMS), cfg=cfg, cr_fetch=cr_fetch, info=info)
    assert "Content Rewards svarar inte" in text
    assert con.execute("SELECT COUNT(*) FROM measurements").fetchone()[0] == 3


def test_a_missing_settings_file_points_to_the_template(tmp_path) -> None:
    with pytest.raises(SystemExit, match="samling.exempel.yaml"):
        samling.load_config(tmp_path)


def test_apify_items_are_read_flat_or_nested() -> None:
    posts = apify.parse(ITEMS)
    assert [p["account"] for p in posts] == ["x", "y"]
    assert posts[0]["created"] == datetime(2026, 11, 26, 2, tzinfo=UTC)
    assert posts[1]["created"] == datetime.fromtimestamp(1795600000, UTC)


def test_two_reservations_in_a_row_never_go_over_the_cap(con) -> None:
    _, first = samling.reserve(con, 4.00, None, NOW, 4.50)
    assert first == 0.5
    with pytest.raises(apify.Stopped):  # Apify vet inte om den första än: reservationen räknas ändå
        samling.reserve(con, 4.00, None, NOW, 4.50)
    assert 4.00 + con.execute("SELECT SUM(cost_usd) FROM apify_runs").fetchone()[0] <= 4.50


def test_a_second_reservation_is_stopped_when_less_than_fifty_cents_are_left(con) -> None:
    assert samling.reserve(con, 3.50, None, NOW, 4.50)[1] == 1.0
    with pytest.raises(apify.Stopped, match="less than 0.50"):  # 0 kvar räcker inte för aktören
        samling.reserve(con, 3.50, None, NOW, 4.50)
    assert con.execute("SELECT SUM(cost_usd) FROM apify_runs").fetchone()[0] == 1.0


@pytest.mark.parametrize("error", [500, httpx.ReadTimeout("väntade för länge")])
def test_an_error_or_timeout_from_the_run_leaves_the_whole_cap_saved(con, error) -> None:
    fake = FakeApify(3.00, ITEMS, run_error=error)
    text = measure(con, fake)
    assert len(fake.runs()) == 1 and "Apify körs inte" in text and "1.00" in text
    assert con.execute("SELECT cost_usd, done FROM apify_runs").fetchall() == [(1.0, 0)]
    assert not con.execute("SELECT COUNT(*) FROM posts").fetchone()[0]


def test_a_cost_before_apifys_cycle_start_is_not_counted(con) -> None:
    # 20 november: i kalendermånaden, men före Apifys period som börjar 21 november
    con.execute(
        "INSERT INTO apify_runs (at, cost_usd) VALUES (?, ?)",
        ((NOW - timedelta(days=6)).isoformat(), 4.46),
    )
    fake = FakeApify(1.00, ITEMS, start="2026-11-21T00:00:00.000Z")
    measure(con, fake)
    assert float(fake.runs()[0].url.params["maxTotalChargeUsd"]) == 1.0


def test_a_run_without_results_costs_at_least_one_cent(con) -> None:
    measure(con, FakeApify(1.00, []))
    assert con.execute("SELECT cost_usd, done FROM apify_runs").fetchall() == [(0.01, 1)]


def test_apify_that_is_not_a_mapping_gives_a_clear_message(tmp_path) -> None:
    (tmp_path / "samling.yaml").write_text("apify: bodycam\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="apify ha fälten"):
        samling.load_config(tmp_path)


def test_a_playlist_or_channel_link_gives_a_short_error_without_reading_it(
    con, monkeypatch
) -> None:
    import sys
    import types

    processed = []

    class FakeYDL:
        def __init__(self, options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=True, process=True):
            if process:
                processed.append(url)
            return {"_type": "playlist", "entries": []}

    # en falsk modul, så att testet går också där yt-dlp (extrat viral) inte är installerat, som i CI
    monkeypatch.setitem(sys.modules, "yt_dlp", types.SimpleNamespace(YoutubeDL=FakeYDL))
    samling.add_links(con, ["https://www.youtube.com/@kanal"], NOW)
    text = measure(con, FakeApify(1.00, ITEMS))
    assert "spellista eller kanal" in text and not processed


# ---------- etapp 3: det allmänna lärandet ----------


def test_per_query_is_ten_when_the_settings_file_does_not_say(con) -> None:
    fake = FakeApify(1.00, ITEMS)
    measure(con, fake, cfg={"content_rewards": [], "apify": {"hashtags": ["bodycam"]}})
    assert json.loads(fake.runs()[0].content)["resultsPerPage"] == 10


def test_an_old_database_gets_the_new_columns(tmp_path) -> None:
    import sqlite3

    path = tmp_path / "samling.db"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE posts (url TEXT PRIMARY KEY, platform TEXT, account TEXT, created TEXT, title TEXT,"
        " source TEXT)"
    )
    old.execute(
        "INSERT INTO posts VALUES ('https://tiktok.com/@x/video/1', 'tiktok', 'x', NULL, '', 'apify')"
    )
    old.commit()
    old.close()
    con = samling.connect(path)
    samling.connect(path)  # två gånger: kolumnerna läggs bara till en gång
    columns = {row[1] for row in con.execute("PRAGMA table_info(posts)")}
    assert {"length_s", "hashtags"} <= columns
    assert con.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 1


def _profiles(settings) -> None:
    """Timmy (streamer, spel Bodycam, stil gta), en kampanj utan streamer, en avstängd och _ingen."""
    from .conftest import PAKET

    timmy = settings.profiles_dir / "skiimasktimmy.yaml"
    timmy.write_text(timmy.read_text() + "\nstyle: gta\n")
    (settings.root / "config.timmy.yaml").write_text((PAKET / "config.timmy.yaml").read_text())
    (settings.root / "config.blizz.yaml").write_text("channels: []\n")
    (settings.profiles_dir / "blizz.yaml").write_text(
        "name: blizz\nstreamer: Blizzard Entertainment\nclipsmith_config: config.blizz.yaml\n"
        "preferred_games: [World of Warcraft]\n"
    )
    (settings.profiles_dir / "av.yaml").write_text(
        "name: av\nstreamer: Avstangd\nclipsmith_config: config.timmy.yaml\nactive: false\n"
    )
    (settings.profiles_dir / "_ingen.yaml").write_text("name: _ingen\nstreamer: Twitch-kanal\n")
    (settings.profiles_dir / "trasig.yaml").write_text("name: [\n")


def _general(settings, clips: list[dict]) -> None:
    path = settings.data_dir / "viral" / "_general.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(clips), encoding="utf-8")


def test_the_search_is_built_from_the_base_list_active_streamer_profiles_and_top_hashtags(
    settings,
) -> None:
    _profiles(settings)
    _general(
        settings,
        [
            {"title": "huge clutch #Bodycam #fyp #CallOfDuty", "views": 90000},
            {"title": "#callofduty again #Twitch", "views": 50000},
            {"title": "#ignored", "views": None},
        ],
    )
    con = samling.connect(settings.data_dir / "samling.db")
    samling.record(
        con,
        {
            "url": "https://www.youtube.com/shorts/a",
            "views": 70000,
            "platform": "youtube",
            "source": "apify_general",
            "hashtags": ["warzone"],
            "title": "",
        },
        NOW,
    )
    terms = samling.general_terms(settings)
    assert terms[:6] == ["twitchclips", "twitch", "streamer", "skiimasktimmy", "bodycam", "gta"]
    assert "callofduty" in terms
    assert "warzone" not in terms  # bara Content Rewards-klippen, annars matar sökningen sig själv
    assert "fyp" not in terms  # för allmän för att säga något
    assert len(terms) == len(set(terms))
    assert not {"blizzardentertainment", "worldofwarcraft", "avstangd", "twitchkanal"} & set(terms)


def _settings(settings, token: str = TOKEN):
    settings.apify_token = token
    _profiles(settings)
    return settings


SHORTS = [
    {
        "url": "https://www.youtube.com/shorts/abc",
        "viewCount": 4000,
        "duration": "00:00:40",
        "hashtags": ["#Twitch"],
        "date": "2026-11-25T12:00:00.000Z",
        "channelName": "k",
        "title": "t",
    }
]
TIKTOK = [{**ITEMS[0], "videoMeta": {"duration": 21}, "hashtags": [{"name": "Bodycam"}]}]


def test_refresh_general_fetches_tiktok_and_shorts_within_one_dollar_and_counts_the_budget(
    settings,
) -> None:
    from campaign.budget import budget_from_settings

    fake = FakeApify(0.0, TIKTOK, shorts=SHORTS, cost=0.12)
    text = samling.refresh_general(_settings(settings), http=fake.client(), now=NOW)
    (tiktok,), (shorts,) = fake.runs(apify.TIKTOK), fake.runs(apify.SHORTS)
    charges = [float(r.url.params["maxTotalChargeUsd"]) for r in (tiktok, shorts)]
    assert sum(charges) <= apify.RUN_CAP_USD
    terms = samling.general_terms(settings)
    assert json.loads(tiktok.content)["hashtags"] == terms
    assert json.loads(tiktok.content)["resultsPerPage"] == 10
    assert json.loads(
        shorts.content
    ) == {  # Shorts-aktören söker bara på kanaler: twitch och streamerna
        "channels": ["twitch", "skiimasktimmy"],
        "maxResultsShorts": 10,
    }
    assert "TikTok: 1 clips" in text and "Shorts: 1 clips" in text and TOKEN not in text
    spent = budget_from_settings(settings).summary()["by_purpose"]
    assert spent["apify general"]["calls"] == 2 and spent["apify general"]["usd"] == pytest.approx(
        0.24
    )


def test_general_posts_give_the_contracts_fields(settings) -> None:
    fake = FakeApify(0.0, TIKTOK, shorts=SHORTS, cost=0.12)
    samling.refresh_general(_settings(settings), http=fake.client(), now=NOW)
    posts = {p["platform"]: p for p in samling.general_posts(settings)}
    assert set(posts) == {"tiktok", "youtube"}
    short = posts["youtube"]
    assert set(short) == {
        "url",
        "platform",
        "account",
        "views",
        "views_per_day",
        "length_s",
        "hashtags",
        "created",
    }
    assert short["url"] == "https://youtube.com/shorts/abc" and short["views"] == 4000
    assert short["length_s"] == 40 and short["hashtags"] == ["twitch"]
    assert short["created"] == "2026-11-25T12:00:00+00:00"
    assert short["views_per_day"] == pytest.approx(4000 / 1.0)
    assert posts["tiktok"]["length_s"] == 21 and posts["tiktok"]["hashtags"] == ["bodycam"]
    assert posts["tiktok"]["views_per_day"] == pytest.approx(
        1000 / 1.0
    )  # yngre än ett dygn räknas som ett dygn


def test_general_posts_without_a_database_is_empty(settings) -> None:
    assert samling.general_posts(settings) == []
    assert not (settings.data_dir / "samling.db").exists()


def test_refresh_general_without_a_token_does_nothing(settings) -> None:
    fake = FakeApify(0.0, TIKTOK)
    text = samling.refresh_general(_settings(settings, token=""), http=fake.client(), now=NOW)
    assert "APIFY_TOKEN" in text and not fake.requests


def test_refresh_general_over_the_budget_does_nothing(settings) -> None:
    from campaign.budget import budget_from_settings

    budget_from_settings(settings).record_apify(10.0, "apify")
    fake = FakeApify(0.0, TIKTOK)
    text = samling.refresh_general(_settings(settings), http=fake.client(), now=NOW)
    assert "cap is reached" in text and not fake.requests
    con = samling.connect(settings.data_dir / "samling.db")
    assert con.execute("SELECT COUNT(*) FROM general_tries").fetchone() == (
        0,
    )  # bara vår budget: räknas inte


def test_the_run_cap_is_never_more_than_what_is_left_in_the_budget(settings) -> None:
    from campaign.budget import budget_from_settings

    budget_from_settings(settings).record_apify(9.40, "apify")  # 0,60 kvar i dygnet
    fake = FakeApify(0.0, TIKTOK, shorts=SHORTS, cost=0.30)
    samling.refresh_general(_settings(settings), http=fake.client(), now=NOW)
    charges = [float(r.url.params["maxTotalChargeUsd"]) for r in fake.runs()]
    assert charges and all(c <= 0.60 for c in charges)


@pytest.mark.parametrize(
    "problem", [{"usage": 4.46}, {"status": 500}, {"run_error": httpx.ConnectError("nej")}]
)
def test_refresh_general_turns_stops_and_network_errors_into_a_message(settings, problem) -> None:
    fake = FakeApify(problem.pop("usage", 0.0), TIKTOK, **problem)
    text = samling.refresh_general(_settings(settings), http=fake.client(), now=NOW)
    assert "not" in text and TOKEN not in text


def test_a_failed_run_counts_its_whole_cap_in_the_budget(settings) -> None:
    from campaign.budget import budget_from_settings

    fake = FakeApify(0.0, TIKTOK, run_error=500)
    samling.refresh_general(_settings(settings), http=fake.client(), now=NOW)
    charged = sum(float(r.url.params["maxTotalChargeUsd"]) for r in fake.runs())
    assert budget_from_settings(settings).spent_month() == pytest.approx(charged)


def test_apify_views_reads_one_tiktok_post(settings) -> None:
    url = "https://www.tiktok.com/@x/video/1"
    fake = FakeApify(0.0, [{**ITEMS[0], "webVideoUrl": url, "playCount": 777}], cost=0.02)
    assert samling.apify_views(_settings(settings), url, http=fake.client(), now=NOW) == 777
    (run,) = fake.runs(apify.TIKTOK)
    assert json.loads(run.content)["postURLs"] == [url]
    assert float(run.url.params["maxTotalChargeUsd"]) == apify.MIN_CHARGE_USD


def test_apify_views_without_a_token_or_an_answer_is_an_error(settings) -> None:
    url = "https://www.tiktok.com/@x/video/1"
    with pytest.raises(apify.Stopped, match="APIFY_TOKEN"):
        samling.apify_views(
            _settings(settings, token=""), url, http=FakeApify(0.0).client(), now=NOW
        )
    with pytest.raises(apify.Stopped, match="no views"):
        samling.apify_views(_settings(settings), url, http=FakeApify(0.0, []).client(), now=NOW)


def test_learning_clips_have_their_own_source_and_stay_out_of_robins_list(settings) -> None:
    fake = FakeApify(0.0, TIKTOK, shorts=SHORTS, cost=0.12)
    samling.refresh_general(_settings(settings), http=fake.client(), now=NOW)
    con = samling.connect(settings.data_dir / "samling.db")
    assert {s for (s,) in con.execute("SELECT DISTINCT source FROM posts")} == {"apify_general"}
    later = NOW + timedelta(hours=3)
    fake.requests.clear()
    samling.refresh_general(settings, http=fake.client(), now=later)  # inom veckan: ingen hämtning
    assert samling._speeds(con, later) == ([], [])
    post(con, "https://www.tiktok.com/@robin/video/9", "robin", 5, (10, 20))  # Robins samling
    assert [p["url"] for p in samling.general_posts(settings)] == [
        "https://tiktok.com/@x/video/1",
        "https://youtube.com/shorts/abc",
    ]


def test_old_rows_without_hashtags_are_unknown_not_empty(settings) -> None:
    con = samling.connect(settings.data_dir / "samling.db")
    samling.record(
        con,
        {"url": "https://www.tiktok.com/@x/video/5", "views": 10, "source": "apify_general"},
        NOW,
    )
    [row] = samling.general_posts(settings)
    assert row["hashtags"] is None and row["account"] == ""


def test_refresh_general_runs_at_most_once_in_six_days(settings) -> None:
    fake = FakeApify(0.0, TIKTOK, shorts=SHORTS, cost=0.12)
    samling.refresh_general(_settings(settings), http=fake.client(), now=NOW)
    fake.requests.clear()
    text = samling.refresh_general(settings, http=fake.client(), now=NOW + timedelta(days=5))
    assert not fake.requests and "skipped" in text and "2026-12-02" in text
    samling.refresh_general(settings, http=fake.client(), now=NOW + timedelta(days=6, hours=1))
    assert fake.runs(apify.TIKTOK)


def test_a_second_refresh_while_the_first_still_runs_does_not_fetch(settings, monkeypatch) -> None:
    settings = _settings(settings)
    run, second = samling._run, FakeApify(0.0, TIKTOK, shorts=SHORTS, cost=0.12)
    texts: list[str] = []
    started: list[bool] = []

    def run_while_another_starts(*args, **kwargs):
        if not started:  # en annan profils tråd startar medan den första hämtningen pågår
            started.append(True)
            texts.append(
                samling.refresh_general(
                    settings, http=second.client(), now=NOW + timedelta(minutes=1)
                )
            )
        return run(*args, **kwargs)

    monkeypatch.setattr(samling, "_run", run_while_another_starts)
    first = FakeApify(0.0, TIKTOK, shorts=SHORTS, cost=0.12)
    samling.refresh_general(settings, http=first.client(), now=NOW)
    assert first.runs() and not second.requests and "skipped" in texts[0]


@pytest.mark.parametrize(
    "fake", [FakeApify(0.0, [], cost=0.12), FakeApify(0.0, TIKTOK, run_error=500)]
)
def test_a_fetch_without_clips_or_with_failed_actors_also_waits_six_days(settings, fake) -> None:
    samling.refresh_general(_settings(settings), http=fake.client(), now=NOW)
    assert fake.runs()  # första försöket körde
    fake.requests.clear()
    text = samling.refresh_general(settings, http=fake.client(), now=NOW + timedelta(days=2))
    assert not fake.requests and "skipped" in text
