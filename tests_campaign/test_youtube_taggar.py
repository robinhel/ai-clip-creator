"""YouTube-taggar, hashtags och not made for kids. Låtsas-Google, inga riktiga anrop."""

from __future__ import annotations

import json

import pytest
import yaml

from campaign import plattformstext, youtube, youtube_api
from campaign.cliplog import ClipLog

from .conftest import needs_ffmpeg
from .test_ny_version import _make, vclip  # noqa: F401
from .test_plattformstext import _text, _title_hashtags
from .test_youtube import BODY, PROFILE_TAGS, _clip, _connect, _send, client, fake  # noqa: F401


def test_a_forbidden_word_or_swear_word_split_by_a_space_is_dropped(settings):
    _title_hashtags(settings, 5, hashtags=["#fps"])
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["forbidden_words"] = ["giveaway"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    text = _text(settings, "Big play", ["give away", "bull shit", "clutch"])  # som hashtag: #giveaway, #bullshit
    assert text["title"] == "Big play #fps #clutch #Shorts"
    assert text["tags"] == ["SkiiMaskTimmy", "fps", "clutch"]


def test_tags_that_are_not_a_list_of_text_are_refused(client, settings, fake) -> None:  # noqa: F811
    _connect(settings)
    assert _send(client, _clip(settings), tags="fps").status_code == 422  # pydantic, som andra fel typer
    assert _send(client, _clip(settings), tags=[1]).status_code == 422
    with pytest.raises(youtube.YouTubeError):  # schemat kontrollerar med _check direkt
        youtube.YouTube._check({**BODY, "tags": "fps"}, 30)
    assert fake.requests == []


def test_made_for_kids_is_always_false_and_an_old_body_with_the_field_still_works(client, settings, fake) -> None:  # noqa: F811
    _connect(settings)
    assert _send(client, _clip(settings), made_for_kids=True).status_code == 202  # gammalt schemalagt inlägg
    assert _send(client, _clip(settings), made_for_kids=None).status_code == 202
    assert [json.loads(r.content)["status"]["selfDeclaredMadeForKids"] for r in fake.calls("upload")] == [False, False]
    assert "made_for_kids" not in youtube_api.YouTubeBody.model_fields


def test_own_tags_are_sent_and_an_empty_list_sends_none(client, settings, fake) -> None:  # noqa: F811
    _connect(settings)
    assert _send(client, _clip(settings), tags=["timmy", "last round"]).status_code == 202
    assert _send(client, _clip(settings), tags=[]).status_code == 202
    first, second = (json.loads(r.content)["snippet"] for r in fake.calls("upload"))
    assert first["tags"] == ["timmy", "last round"] and "tags" not in second


def test_the_clips_own_tags_are_used_when_the_body_has_none(client, settings, fake, monkeypatch) -> None:  # noqa: F811
    _connect(settings)
    clip_id = _clip(settings)
    real = youtube_api._get
    monkeypatch.setattr(youtube_api, "_get", lambda log, cid: {**real(log, cid), "tags": ["bodycam", "Gaming"]})
    assert _send(client, clip_id).status_code == 202
    (init,) = fake.calls("upload")
    assert json.loads(init.content)["snippet"]["tags"] == [*PROFILE_TAGS, "bodycam"]


def test_the_text_route_gives_title_description_and_tags(client, settings) -> None:  # noqa: F811
    clip_id = _clip(settings)
    answer = client.get(f"/campaign/clips/{clip_id}/youtube/text")
    assert answer.status_code == 200, answer.text
    clip = ClipLog(settings.data_dir / "klipp.db").get(clip_id)
    assert answer.json() == {"title": "No way #Shorts", "description": plattformstext.caption(settings, clip),
                             "tags": PROFILE_TAGS}  # utan title_hashtags: som förut
    assert client.get("/campaign/clips/999/youtube/text").status_code == 404


@needs_ffmpeg
def test_a_version_gets_the_clips_tags(vclip) -> None:  # noqa: F811
    app, log, clip_id = vclip
    log.update(clip_id, tags=["lobby", "clutch"])
    answer = _make(app, clip_id)
    assert answer.status_code == 201, answer.text
    assert log.get(answer.json()["id"])["tags"] == ["lobby", "clutch"]
