"""Nya fas 2, grunden (G1-G2): förändringsbågen i det gemensamma lagret och genren irl."""

from __future__ import annotations

from types import SimpleNamespace

from campaign import (
    api,  # noqa: F401  (först: annars cirkulär import)
    grund,
    profile,
    profiles_api,
    search,
    taste_api,
)
from campaign.profile import Profile


def test_g1_common_has_the_arc_and_prompt_text_takes_it(settings, monkeypatch) -> None:
    monkeypatch.delenv("KLIPP_GRUND", raising=False)
    arc = next(rule for rule in grund.COMMON if "change" in rule)
    for example in (
        "underdog to comeback",
        "cocky to fail",
        "calm to chaos",
        "frustration to breakthrough",
        "expectation to shock",
    ):
        assert example in arc
    assert "before" in arc and "after" in arc
    assert arc in grund.prompt_text(SimpleNamespace(genre=None), settings.data_dir)


def test_g2_irl_is_a_genre_with_label_hashtags_and_ideas(settings) -> None:
    assert "irl" in profile.GENRES and "irl" in grund.GENRES
    assert grund.LABELS["irl"] == "IRL and lifestyle"
    assert "irl" in grund.HASHTAGS["irl"] and "justchatting" not in grund.HASHTAGS["irl"]
    assert len(search.GENRE_IDEAS["irl"]) == 4
    assert not any(
        "genre" in p for p in Profile(name="x", streamer="y", genre="irl").problems(settings.root)
    )
    assert grund.status(settings, "irl")["label"] == "IRL and lifestyle"
    assert "irl" in grund.SUGGEST_SYSTEM


def test_g2_the_routes_accept_irl() -> None:
    assert profiles_api.CampaignSettings(genre="irl").genre == "irl"
    assert taste_api.ViralLink(url="https://x.test/v", genre="irl").genre == "irl"
