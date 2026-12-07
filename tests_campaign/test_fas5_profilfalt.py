"""Fas 5: Ställ in sparar frames, music och music_mood i profilen och visar dem i kampanjen."""

from __future__ import annotations

import pytest
import yaml

from campaign.profile import load_profile

from .test_profiles_api import client, twitch  # noqa: F401  (fixturerna)

URL = "/campaign/profiles/skiimasktimmy"


def test_detail_has_the_defaults(client) -> None:  # noqa: F811
    detail = client.get(URL).json()
    assert (detail["frames"], detail["music"], detail["music_mood"]) == (0, "off", "hype")


def test_settings_save_the_three_fields(client, settings) -> None:  # noqa: F811
    answer = client.put(
        f"{URL}/settings", json={"frames": 4, "music": "auto", "music_mood": "calm"}
    )
    assert answer.status_code == 200, answer.text
    assert (answer.json()["frames"], answer.json()["music"], answer.json()["music_mood"]) == (
        4,
        "auto",
        "calm",
    )
    data = yaml.safe_load((settings.profiles_dir / "skiimasktimmy.yaml").read_text())
    assert (data["frames"], data["music"], data["music_mood"]) == (4, "auto", "calm")
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    assert (profile.frames, profile.music, profile.music_mood) == (4, "auto", "calm")


def test_bad_values_are_refused(client, settings) -> None:  # noqa: F811
    before = (settings.profiles_dir / "skiimasktimmy.yaml").read_bytes()
    for body in ({"frames": 9}, {"frames": -1}, {"music": "loud"}, {"music_mood": ""}):
        assert client.put(f"{URL}/settings", json=body).status_code == 422, body
    assert (settings.profiles_dir / "skiimasktimmy.yaml").read_bytes() == before


def test_title_hashtags_is_read_from_the_caption_section(settings) -> None:
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    assert load_profile("skiimasktimmy", settings.profiles_dir).caption_title_hashtags is None  # saknas: som förut
    data = yaml.safe_load(path.read_text())
    for value, expected in ((5, 5), ("10", 10), (1, 1)):
        data["caption"]["title_hashtags"] = value
        path.write_text(yaml.safe_dump(data))
        assert load_profile("skiimasktimmy", settings.profiles_dir).caption_title_hashtags == expected
    for value in (0, 11, "many"):
        data["caption"]["title_hashtags"] = value
        path.write_text(yaml.safe_dump(data))
        with pytest.raises(SystemExit, match="caption.title_hashtags"):
            load_profile("skiimasktimmy", settings.profiles_dir)
