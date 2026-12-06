"""Visningarna för kampanjens innehåll. Låtsas-ClippingAlpha och låtsas-Twitch via httpx.MockTransport,
inga riktiga anrop.

Utdragen kommer från riktiga svar (.amp/in/orb-backup/clippingalpha-views/): get_assets för
irubyana-twitch/clipping och johndoe-twitch-stream/streaming, och /go/11045701.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from campaign import content_views

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
CR = "https://contentrewards.com/c/campaigns/a1cefc3b-4533-438f-8e70-a7299550f1cf"

# get_assets för irubyana-twitch/clipping: videorna och sist kanalen, vars channel är null
IRUBYANA = {"videos": [
    {"kind": "video", "platform": "twitch", "channel": "irubyana",
     "url": "https://www.twitch.tv/videos/2893935494"},
    {"kind": "channel", "platform": "twitch", "channel": None,
     "url": "https://www.twitch.tv/irubyana/videos?filter=archives&sort=time"}]}
# get_assets för johndoe-twitch-stream/streaming: bara videor, och channel är null i alla
JOHNDOE = {"videos": [{"kind": "video", "platform": "twitch", "channel": None,
                       "url": "https://www.twitch.tv/videos/2919796761"}]}


# ---------- kanalen ur get_assets ----------


def test_the_channel_entry_gives_the_login() -> None:
    assets = {"videos": [IRUBYANA["videos"][1] | {"url": "https://www.twitch.tv/JohnDoe_100x/videos?filter=archives"}]}
    assert content_views.channel_from_assets(assets) == "johndoe_100x"


def test_the_channel_entry_goes_before_the_videos() -> None:
    assets = {"videos": [{**IRUBYANA["videos"][0], "channel": "someone_else"}, IRUBYANA["videos"][1]]}
    assert content_views.channel_from_assets(assets) == "irubyana"


def test_the_channel_of_a_video_is_the_fallback() -> None:
    assets = {"videos": [IRUBYANA["videos"][0], {**IRUBYANA["videos"][1], "url": "https://evil.example/x"}]}
    assert content_views.channel_from_assets(assets) == "irubyana"


@pytest.mark.parametrize("assets", [
    JOHNDOE,
    {"videos": [{**IRUBYANA["videos"][1], "url": "https://www.twitch.tv/a!b/videos"}]},
    {"videos": [{**IRUBYANA["videos"][1], "url": "https://evil.example/irubyana/videos"}]},
    {"videos": [{**IRUBYANA["videos"][1], "url": None}]},
    {"videos": [{**IRUBYANA["videos"][0], "channel": "ab"}]},  # för kort
    {"videos": [{**IRUBYANA["videos"][0], "platform": "youtube"}]},
    {},
])
def test_no_valid_twitch_channel_gives_none(assets) -> None:
    assert content_views.channel_from_assets(assets) is None


def test_the_first_twitch_vod_gives_the_video_id() -> None:
    assets = {"videos": [{**JOHNDOE["videos"][0], "platform": "youtube", "url": "https://www.twitch.tv/videos/1"},
                         *JOHNDOE["videos"], {**JOHNDOE["videos"][0], "url": "https://www.twitch.tv/videos/2"}]}
    assert content_views.vod_from_assets(assets) == "2919796761"


@pytest.mark.parametrize("url", [
    "https://evil.example/videos/2919796761", "http://www.twitch.tv/videos/2919796761",
    "https://www.twitch.tv/videos/abc", "https://www.twitch.tv/irubyana/videos?filter=archives",
    "https://www.twitch.tv/timmy/videos/123", "https://www.twitch.tv/videos/123/x", None])
def test_no_valid_twitch_vod_gives_none(url) -> None:
    assert content_views.vod_from_assets({"videos": [{**JOHNDOE["videos"][0], "url": url}]}) is None
    assert content_views.vod_from_assets({}) is None


# ---------- /go/-länken ----------


def _http(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_a_redirect_to_content_rewards_gives_the_address_without_query() -> None:
    seen: list[httpx.Request] = []

    def go(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"Location": f"{CR}?utm_source=clippingalpha&utm_medium=referral"})

    with _http(go) as http:
        assert content_views.resolve_join(http, "https://clippingalpha.com/go/11045701?via=mcp") == CR
    (request,) = seen
    assert (request.method, str(request.url)) == ("GET", "https://clippingalpha.com/go/11045701")


@pytest.mark.parametrize("response", [
    httpx.Response(302, headers={"Location": "https://evil.example/c/campaigns/a1cefc3b-4533-438f-8e70-a7299550f1cf"}),
    httpx.Response(302, headers={"Location": "https://contentrewards.com/c/other/x"}),
    httpx.Response(200, text="<html></html>"),
    httpx.Response(404, text="Not found"),
    httpx.Response(410, text="Gone"),
])
def test_other_answers_give_none(response) -> None:
    with _http(lambda request: response) as http:
        assert content_views.resolve_join(http, "https://clippingalpha.com/go/11045701?via=mcp") is None


@pytest.mark.parametrize("status", [429, 500, 503])
def test_a_temporary_error_is_raised_so_that_it_is_tried_again(status) -> None:
    with _http(lambda request: httpx.Response(status, text="fel")) as http, pytest.raises(httpx.HTTPStatusError):
        content_views.resolve_join(http, "https://clippingalpha.com/go/11045701?via=mcp")


@pytest.mark.parametrize("url", [
    "https://evil.example/go/1", "https://clippingalpha.com/campaigns/a/b", "http://clippingalpha.com/go/1",
    "https://clippingalpha.com/go/abc", None])
def test_other_links_are_never_fetched(url) -> None:
    def never(request: httpx.Request) -> httpx.Response:
        raise AssertionError("inget anrop")

    with _http(never) as http:
        assert content_views.resolve_join(http, url) is None


# ---------- kampanjens klipp ----------


def test_the_campaign_page_gives_the_clip_views_and_the_price_per_country(monkeypatch) -> None:
    urls: list[str] = []

    def fetch(url: str) -> dict:
        urls.append(url)
        return {"clips": [{"views": 23000, "rank": 1}, {"views": 900, "rank": 2}], "earners": [], "geo": GEO}

    monkeypatch.setattr(content_views.examples, "fetch", fetch)
    page = content_views.campaign_page(CR)
    assert page is not None and (page["clip_views"], page["geo"]) == ([23000, 900], GEO)
    assert [c["views"] for c in page["top_clips"]] == [23000, 900]
    assert urls == [CR]


GEO = {"priced": True, "rates": {"restOfWorld": [{"platform": "tiktok", "rate": 200}], "tiers": []},
       "payout_model": [{"platform": "tiktok", "rate": 0}]}


def test_a_new_campaign_without_clips_gives_no_views_and_no_warning(monkeypatch, caplog) -> None:
    page = '<script>self.__next_f.push([1,"4:{\\"campaign\\":{\\"topEarners\\":[],\\"topClips\\":[]}}"])</script>'
    monkeypatch.setattr(content_views.examples, "http_client", lambda: httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text=page))))
    content_views.examples.clear_cache()
    assert content_views.campaign_page(CR) == {
        "clip_views": [], "top_clips": [], "geo": {"priced": False, "rates": None, "payout_model": []}}
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []  # en ny kampanj utan klipp är inget fel


def test_a_page_without_campaign_data_gives_none_and_a_warning(monkeypatch, caplog) -> None:
    monkeypatch.setattr(content_views.examples, "http_client", lambda: httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text="<html>Inloggning krävs</html>"))))
    content_views.examples.clear_cache()
    assert content_views.campaign_page(CR) is None
    assert "No clips found" in caplog.text


def test_a_page_that_cannot_be_read_gives_none(monkeypatch) -> None:
    def fetch(url: str) -> dict:
        raise RuntimeError("Content Rewards svarar inte.")

    monkeypatch.setattr(content_views.examples, "fetch", fetch)
    assert content_views.campaign_page(CR) is None


# ---------- Twitch ----------


class FakeHelix:
    """Svarar som Twitch på token, /users, /videos och /clips."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.users = {"irubyana": "42"}
        self.clips = [{"view_count": 1200}, {"view_count": 300}]
        self.videos = {"2919796761": "johndoe_100x"}  # video-id och kanalens user_login
        self.video_data: object = None  # något annat än None: /videos svarar 200 med det som data
        self.down: object = False  # True ger 500, ett tal den statuskoden, ett undantag kastas
        self.user_data: object = None  # något annat än None: /users svarar 200 med det som data

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.down, Exception):
            raise self.down
        if self.down:
            return httpx.Response(500 if self.down is True else self.down)
        if request.url.host == "id.twitch.tv":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        if request.url.path == "/helix/users":
            login = request.url.params["login"]
            if self.user_data is not None:
                return httpx.Response(200, json={"data": self.user_data})
            return httpx.Response(200, json={"data": [{"id": self.users[login]}] if login in self.users else []})
        if request.url.path == "/helix/videos":
            video = request.url.params["id"]
            if self.video_data is not None:
                return httpx.Response(200, json={"data": self.video_data})
            return httpx.Response(200, json={"data": [{"id": video, "user_login": self.videos[video]}]
                                             if video in self.videos else []})
        assert request.url.path == "/helix/clips"
        return httpx.Response(200, json={"data": self.clips, "pagination": {"cursor": "next"}})

    def paths(self, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path == path]


@pytest.fixture
def helix(monkeypatch) -> FakeHelix:
    fake = FakeHelix()

    class Client(content_views.TwitchClient):
        def __init__(self, client_id: str, client_secret: str):
            super().__init__(client_id, client_secret)
            self._http.close()
            self._http = httpx.Client(transport=httpx.MockTransport(fake))

    monkeypatch.setattr(content_views, "TwitchClient", Client)
    monkeypatch.setattr(content_views, "load_secrets",
                        lambda: SimpleNamespace(twitch_client_id="id", twitch_client_secret="secret"))
    return fake


def test_one_page_of_the_ten_best_clips_from_the_last_30_days(helix) -> None:
    assert content_views.twitch_clip_views("irubyana", NOW) == [1200, 300]
    (clips,) = helix.paths("/helix/clips")  # en sida, fast Twitch har fler
    params = clips.url.params
    assert (params["broadcaster_id"], params["first"]) == ("42", "10")
    started, ended = (datetime.fromisoformat(params[k].replace("Z", "+00:00")) for k in ("started_at", "ended_at"))
    assert (started, ended) == (NOW - timedelta(days=30), NOW)
    assert helix.paths("/helix/users")[0].url.params["login"] == "irubyana"


def test_a_channel_without_clips_gives_an_empty_list(helix) -> None:
    helix.clips = []
    assert content_views.twitch_clip_views("irubyana", NOW) == []


def test_a_channel_that_does_not_exist_gives_none(helix) -> None:
    assert content_views.twitch_clip_views("nobody_here", NOW) is None
    assert helix.paths("/helix/clips") == []


def test_twitch_down_gives_none(helix) -> None:
    helix.down = True
    assert content_views.twitch_clip_views("irubyana", NOW) is None


def test_top_clips_of_a_channel_that_does_not_exist_is_an_empty_list(helix) -> None:
    # B33: Twitch säger att kanalen inte finns, så delen Kreatören går till nästa källa direkt
    assert content_views.twitch_top_clips("nobody_here", NOW) == []
    assert helix.paths("/helix/clips") == []


@pytest.mark.parametrize("down", [True, 503, 401, httpx.ConnectError("nere")])
def test_top_clips_when_twitch_is_down_is_none(helix, down) -> None:
    helix.down = down  # ett avbrott ska provas igen nästa dygn, inte räknas som en borttagen kanal
    assert content_views.twitch_top_clips("irubyana", NOW) is None


def test_top_clips_when_users_has_an_unexpected_form_is_none(helix) -> None:
    helix.user_data = [{}]  # 200 utan id: ett trasigt svar, inte en kanal som saknas
    assert content_views.twitch_top_clips("irubyana", NOW) is None


@pytest.mark.parametrize("clips", [[{"view_count": "x"}], "x", [None]])
def test_an_unexpected_clips_answer_gives_none(helix, clips) -> None:
    helix.clips = clips  # Helix svarar 200, men i en annan form
    assert content_views.twitch_clip_views("irubyana", NOW) is None


def test_without_keys_no_call_and_none(helix, monkeypatch) -> None:
    monkeypatch.setattr(content_views, "load_secrets",
                        lambda: SimpleNamespace(twitch_client_id="", twitch_client_secret=""))
    assert content_views.twitch_clip_views("irubyana", NOW) is None
    assert content_views.twitch_login_from_vod("2919796761") is None
    assert helix.requests == []


# ---------- kanalen via VOD-länken ----------


def test_the_vod_gives_the_channel_with_one_call_to_videos(helix) -> None:
    helix.videos["2919796761"] = "JohnDoe_100x"
    assert content_views.twitch_login_from_vod("2919796761") == "johndoe_100x"
    (videos,) = helix.paths("/helix/videos")
    assert videos.url.params["id"] == "2919796761"
    assert [r.url.path for r in helix.requests if r.url.host == "api.twitch.tv"] == ["/helix/videos"]


@pytest.mark.parametrize("login", ["a!b", "ab", "", None, 42])
def test_an_invalid_user_login_gives_no_login(helix, login) -> None:
    helix.videos["2919796761"] = login
    assert content_views.twitch_login_from_vod("2919796761") is None


def test_a_vod_that_does_not_exist_or_twitch_down_gives_none(helix) -> None:
    assert content_views.twitch_login_from_vod("1") is None
    helix.down = True
    assert content_views.twitch_login_from_vod("2919796761") is None


@pytest.mark.parametrize("data", ["x", [None], ["x"]])
def test_an_unexpected_videos_answer_gives_none(helix, data) -> None:
    helix.video_data = data  # Helix svarar 200, men i en annan form
    assert content_views.twitch_login_from_vod("2919796761") is None


# ---------- kreatörens moment ur get_assets (ny fas 1c) ----------


def _video(platform: str, url: str, title: str, views: int | None, *moments: tuple) -> dict:
    return {"kind": "video", "platform": platform, "url": url, "title": title, "views": views, "language": "English",
            "moments": [{"startSec": start, "endSec": end, "label": label, "url": f"{url}&t={int(start)}s",
                         "score": score} for start, end, label, score in moments]}


YT1 = "https://www.youtube.com/watch?v=MVu2xViOmBw"
YT2 = "https://www.youtube.com/watch?v=Dp86i0ijSBU"
YT3 = "https://www.youtube.com/watch?v=vVAmSxXiWHA"
VOD1 = "https://www.twitch.tv/videos/2926219142"
# get_assets för threadguy/clipping, kortat: tre YouTube-videor och en Twitch-VOD, tre moment i varje
THREADGUY = {"videos": [
    _video("youtube", YT1, "How One Man Blew Up a $10B Hedge Fund", 3820,
           (333.48, 398.52, "LP Realizes Amaranth Owns 65%", 93), (401.32, 478.4, "Trapped With No Liquidity", 82),
           (483.84, 556.6, "Hurricane Never Comes, Margin Call", 77)),
    _video("youtube", YT2, "the reason im buying crypto again", 5464,
           (637.92, 722.92, "Peter Borish Faked The Fractal", 92), (0.04, 54.24, "I Bought Coins And I'm A Bull", 88),
           (358.32, 416.28, "Nobody Has Crypto To Sell", 77)),
    _video("youtube", YT3, "The Pokemon Cards Bubble is About to Pop", 685,
           (45.4, 134.16, "Fake PSA Slab Sold For $288,000", 90), (0.04, 40.84, "Million Dollar Heist And Fake Slabs", 86),
           (244.16, 277, "Convicted In Two Million Dollar Card Fraud", 86)),
    _video("twitch", VOD1, "BREAKING: JENSEN OUT AS NVDA CEO", 2149,
           (671.98, 711.8, "They Didn't Even Fake a Cover-Up Story", 84),
           (770.11, 802.53, "The Story Broke 45 Minutes Before the Ouster", 84),
           (635.98, 656.04, "Who Is Actually Above Jensen Huang?", 83))]}
# get_assets för clix/jbl: bara kanalen, utan moment; adriano-finucci/clipping: inga videor
CLIX = {"videos": [{"kind": "channel", "platform": "twitch", "title": "Clix", "views": None, "moments": [],
                    "url": "https://www.twitch.tv/clix/videos?filter=archives&sort=time"}]}


def test_one_moment_per_video_with_the_highest_score_first_when_there_are_three_videos() -> None:
    moments = content_views.creator_moments(THREADGUY)
    assert [(m["url"], m["score"]) for m in moments["youtube"]] == [(YT1, 93), (YT2, 92), (YT3, 90)]
    assert moments["youtube"][0] == {"url": YT1, "start": 333.48, "end": 398.52,
                                     "title": "LP Realizes Amaranth Owns 65%",
                                     "video_title": "How One Man Blew Up a $10B Hedge Fund", "views": 3820,
                                     "score": 93, "language": "English"}
    # bara en VOD: flera moment från samma video, högst score först
    assert [(m["url"], m["start"]) for m in moments["twitch_vod"]] == [(VOD1, 671.98), (VOD1, 770.11), (VOD1, 635.98)]


def test_at_most_five_moments_and_several_per_video_under_three_videos() -> None:
    videos = THREADGUY["videos"]
    two = content_views.creator_moments({"videos": videos[:2]})["youtube"]
    assert [m["score"] for m in two] == [93, 92, 88, 82, 77] and len(two) == content_views.MOMENTS_MAX == 5
    many = [_video("youtube", f"https://youtu.be/v{i}", f"V{i}", None, (0, 30, f"M{i}", i)) for i in range(8)]
    found = content_views.creator_moments({"videos": many})["youtube"]
    assert [m["title"] for m in found] == ["M7", "M6", "M5", "M4", "M3"]
    assert found[0]["views"] is None and found[0]["url"] == "https://youtu.be/v7"


def test_a_long_moment_is_cut_to_90_seconds_and_a_missing_label_takes_the_video_title() -> None:
    video = _video("youtube", YT1, "Hedge fund", "many", (100, 400, "", 50))
    (moment,) = content_views.creator_moments({"videos": [video]})["youtube"]
    assert (moment["start"], moment["end"], moment["title"], moment["views"]) == (100, 190, "Hedge fund", None)
    assert content_views.MOMENT_MAX_S == 90


@pytest.mark.parametrize(("platform", "url", "clean"), [
    ("youtube", f"{YT1}&list=PL1&t=333s&index=2", YT1),
    ("youtube", "https://www.youtube.com/watch?list=PL1&v=MVu2xViOmBw#x", YT1),
    ("youtube", "https://youtu.be/MVu2xViOmBw?t=12&si=abc", "https://youtu.be/MVu2xViOmBw"),
    ("twitch", f"{VOD1}?t=1h2m3s", VOD1),
])
def test_the_url_keeps_only_the_video(platform, url, clean) -> None:
    (moment,) = content_views.creator_moments({"videos": [_video(platform, url, "T", 1, (0, 30, "M", 80))]})[
        "youtube" if platform == "youtube" else "twitch_vod"]
    assert moment["url"] == clean


@pytest.mark.parametrize("language", [None, 3, ""])
def test_a_missing_language_is_none(language) -> None:
    video = _video("youtube", YT1, "T", 1, (0, 30, "M", 80)) | {"language": language}
    assert content_views.creator_moments({"videos": [video]})["youtube"][0]["language"] is None


@pytest.mark.parametrize("video", [
    {"platform": "youtube", "url": "http://www.youtube.com/watch?v=x"},
    {"platform": "youtube", "url": "https://evil.example/watch?v=x"},
    {"platform": "youtube", "url": "https://www.youtube.com.evil.example/x"},
    {"platform": "youtube", "url": "https://www.youtube.com/watch?list=PL1"},
    {"platform": "youtube", "kind": "channel"},
    {"platform": "twitch", "url": "https://www.twitch.tv/videos/12a"},
    {"platform": "twitch", "url": "https://www.twitch.tv/clix/videos"},
    {"platform": "tiktok", "url": YT1},
    {"url": None},
])
def test_wrong_urls_kinds_and_platforms_give_no_moments(video) -> None:
    base = _video("youtube", YT1, "T", 1, (0, 30, "M", 80))
    assert content_views.creator_moments({"videos": [base | video]}) == {"youtube": [], "twitch_vod": []}


@pytest.mark.parametrize("moment", [{"startSec": "1"}, {"endSec": None}, {"score": None}, {"startSec": -1},
                                    {"endSec": 0}, {"score": True}, {"startSec": float("nan")}])
def test_a_broken_moment_is_left_out(moment) -> None:
    video = _video("youtube", YT1, "T", 1, (0, 30, "M", 80))
    video["moments"][0].update(moment)
    assert content_views.creator_moments({"videos": [video]})["youtube"] == []


@pytest.mark.parametrize("assets", [CLIX, {"videos": []}, {}, {"videos": None}, {"videos": ["x", {"moments": "x"}]}])
def test_no_creator_videos_give_empty_lists(assets) -> None:
    assert content_views.creator_moments(assets) == {"youtube": [], "twitch_vod": []}
