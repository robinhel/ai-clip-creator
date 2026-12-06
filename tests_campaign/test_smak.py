"""Smakfilen: profilens style väljer en fil i smak/ som går in i Claudes val via focus."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from campaign.cliplog import ClipLog
from campaign.pipeline import _with_memory
from campaign.profile import load_profile
from campaign.smak import load_taste

PAKET = Path(__file__).resolve().parent.parent


def _profile(settings, style: str | None):
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    text = path.read_text(encoding="utf-8")
    if style is not None:
        path.write_text(f"{text.rstrip()}\nstyle: {style}\n", encoding="utf-8")
    return load_profile("skiimasktimmy", settings.profiles_dir)


def _remember(settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(
        vod_id="1",
        profile="skiimasktimmy",
        file="/x/a.mp4",
        title="Huge clutch",
        caption="c",
        status="betald",
    )
    log.update(clip_id, views=9000)


def test_style_comes_after_focus_and_before_memory(settings) -> None:
    shutil.copytree(PAKET / "smak", settings.root / "smak")
    _remember(settings)
    focus = _with_memory("funny NPC moments", _profile(settings, "gta"), settings)
    taste = load_taste("gta", settings.root)
    assert taste and taste in focus
    assert focus.index("funny NPC moments") < focus.index(taste) < focus.index("Huge clutch")  # fas 2, G8


def test_no_style_gives_todays_focus(settings, monkeypatch) -> None:
    monkeypatch.setenv("KLIPP_GRUND", "0")  # utan viral-grunden
    _remember(settings)
    profile = _profile(settings, None)
    assert profile.style == ""
    focus = _with_memory("funny NPC moments", profile, settings)
    from campaign.memory import selection_memory

    memory = selection_memory(
        ClipLog(settings.data_dir / "klipp.db"), "skiimasktimmy", profile.min_views or 2000
    )
    assert focus == f"funny NPC moments\n\n{memory}"
    assert _with_memory("", profile, settings) == memory


def test_bad_style_names_the_file(settings, tmp_path) -> None:
    with pytest.raises(SystemExit, match=r"smak/\.\./hemligt\.md"):
        _profile(settings, "../hemligt")
    with pytest.raises(ValueError, match=r"smak/\.\./hemligt\.md"):
        load_taste("../hemligt", tmp_path)
    with pytest.raises(ValueError, match=r"smak/finnsinte\.md"):
        load_taste("finnsinte", tmp_path)
    assert load_taste("", tmp_path) == ""


def test_gta_taste_file_keeps_the_patterns() -> None:
    text = (PAKET / "smak" / "gta.md").read_text(encoding="utf-8")
    assert len(text) <= 1200
    lower = text.lower()
    assert "quote" in lower and "headline" in lower and "shareable" in lower
    assert "40 characters" in lower and "8-15" not in lower and "audio" not in lower
    taste = load_taste("gta", PAKET)
    assert "#" not in taste.splitlines()[0]


def test_missing_taste_file_shows_in_problems(settings) -> None:
    profile = _profile(settings, "GTA")
    assert profile.style == "gta"  # gemener, så att style: GTA fungerar
    assert any("smak/gta.md" in problem for problem in profile.problems(settings.root))
    # appen är på engelska och visar problemen som de är
    assert any(problem.startswith("The taste file is missing") for problem in profile.problems(settings.root))
    with pytest.raises(ValueError, match="The taste file is missing"):
        load_taste("finnsinte", settings.root)
    shutil.copytree(PAKET / "smak", settings.root / "smak")
    assert not any("smak/" in problem for problem in profile.problems(settings.root))


def test_heading_comes_first_also_without_focus_and_memory(settings, monkeypatch) -> None:
    monkeypatch.setenv("KLIPP_GRUND", "0")  # utan viral-grunden
    shutil.copytree(PAKET / "smak", settings.root / "smak")
    focus = _with_memory("", _profile(settings, "gta"), settings)
    assert focus.startswith("What makes clips in this style spread:\n")
    assert load_taste("gta", settings.root) in focus


def test_max_candidates_outside_10_to_60_names_the_field(settings) -> None:
    assert _profile(settings, None).max_candidates == 20
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("clip:\n", "clip:\n  max_candidates: 9\n", 1),
                    encoding="utf-8")
    with pytest.raises(SystemExit, match=r"clip\.max_candidates"):
        load_profile("skiimasktimmy", settings.profiles_dir)


def test_window_before_s_outside_30_to_120_names_the_field(settings) -> None:
    assert _profile(settings, None).window_before_s == 60
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("clip:\n", "clip:\n  window_before_s: 90\n", 1), encoding="utf-8")
    assert load_profile("skiimasktimmy", settings.profiles_dir).window_before_s == 90
    for value in (29, 121, "lång"):
        path.write_text(text.replace("clip:\n", f"clip:\n  window_before_s: {value}\n", 1), encoding="utf-8")
        with pytest.raises(SystemExit, match=r"clip\.window_before_s"):
            load_profile("skiimasktimmy", settings.profiles_dir)
