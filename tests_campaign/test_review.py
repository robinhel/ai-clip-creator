"""Bildgranskningen: prompten berättar layouten, och bara verkliga regelbrott stoppar klippet.
Påhittad Brain, inga riktiga Claude-anrop."""

from __future__ import annotations

import shutil

from campaign import review
from campaign.caption import build_caption
from campaign.profile import load_profile
from campaign.rules import check_clip

from .conftest import PAKET

GOOD_INFO = {"width": 1080, "height": 1920, "duration": 30.0, "has_audio": True}
GOOD_MANIFEST = {"text_applied": True, "overlay_applied": True}
GOOD = {"facecam_visible": True, "text_visible": True, "overlay_visible": True, "face_covered": False,
        "notes": []}


class FakeBrain:
    def __init__(self):
        self.calls: list[dict] = []

    def ask(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        return GOOD


def _ask(settings, monkeypatch, tmp_path, split_ratio):
    frame = tmp_path / "f.jpg"
    frame.write_bytes(b"\xff\xd8\xff\xd9")
    monkeypatch.setattr(review, "grab_frames", lambda clip, out, count=4: [frame] * count)
    brain = FakeBrain()
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    assert review.review_clip(tmp_path / "c.mp4", profile, brain, "m", tmp_path, split_ratio=split_ratio) == GOOD
    (call,) = brain.calls
    text = "\n".join(part["text"] for part in call["content"] if part["type"] == "text")
    return call, text


def test_prompt_tells_the_stacked_layout(settings, monkeypatch, tmp_path) -> None:
    call, text = _ask(settings, monkeypatch, tmp_path, 0.4)
    assert "top 40%" in text and "bottom 60%" in text
    assert "CAM DISCONNECTED" in text  # spelets egna skärmar räknas inte som kameran
    assert "most frames" in call["schema"]["properties"]["facecam_visible"]["description"]
    assert set(call["schema"]["required"]) >= {"facecam_visible", "text_visible", "face_covered", "notes"}


def test_in_stacked_the_campaigns_headline_on_top_is_not_text_over_the_face(
    settings, monkeypatch, tmp_path
) -> None:
    # I stacked syns rubriken hela klippet ovanpå kameran (Robin 30/11), så den finns i alla fyra bildrutorna.
    call, text = _ask(settings, monkeypatch, tmp_path, 0.4)
    assert "headline" in text and "is not text over the face" in text
    assert "hides the streamer's eyes or mouth" in text  # text som verkligen täcker ansiktet räknas fortfarande
    assert "cover the streamer's face" in call["schema"]["properties"]["face_covered"]["description"]


def test_prompt_without_a_stacked_layout_has_no_panels(settings, monkeypatch, tmp_path) -> None:
    _, text = _ask(settings, monkeypatch, tmp_path, None)
    assert "top 40%" not in text and "headline" not in text


def test_split_ratio_comes_from_the_campaigns_stacked_config(settings) -> None:
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    assert review.stacked_split(profile, settings.root) is None  # ingen config-fil
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    assert review.stacked_split(profile, settings.root) == 0.4
    path = settings.root / "config.timmy.yaml"
    path.write_text(path.read_text().replace("  mode: stacked", "  mode: center "))
    assert review.stacked_split(profile, settings.root) is None


def _check(settings, answer):
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    return check_clip(GOOD_INFO, GOOD_MANIFEST, profile, build_caption("Close call", profile), "clutch", answer)


def test_real_rule_breaks_are_problems(settings) -> None:
    assert any("facecam" in p for p in _check(settings, {**GOOD, "facecam_visible": False})[0])
    assert any("on-screen text" in p for p in _check(settings, {**GOOD, "text_visible": False})[0])
    assert any("over the face" in p for p in _check(settings, {**GOOD, "face_covered": True})[0])
