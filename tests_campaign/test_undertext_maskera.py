"""Svordomar i den inbrända undertexten maskeras (f***) bara om kampanjen vill det: subtitles.mask_swears."""

from __future__ import annotations

import copy

import yaml

from campaign import subtitles, timemap
from campaign.profile import Profile, load_profile
from clipsmith.settings import CaptionConfig

WORDS = [{"start": 3.0, "end": 3.4, "word": "WHAT"}, {"start": 3.5, "end": 3.8, "word": "the"},
         {"start": 3.9, "end": 4.3, "word": "fuck,"}, {"start": 4.4, "end": 4.9, "word": "fucking"},
         {"start": 5.0, "end": 5.3, "word": "SHIT"}, {"start": 5.4, "end": 5.8, "word": "classic"},
         {"start": 5.9, "end": 6.5, "word": "Scunthorpe"}]


def _data() -> dict:
    return {"words": copy.deepcopy(WORDS), "caption": CaptionConfig(enabled=True, style="box").model_dump(),
            "reframe": {"mode": "center", "split_ratio": 0.4}}


def _ass(tmp_path, monkeypatch, profile: Profile, silences=()) -> tuple[str, dict]:
    monkeypatch.setattr(timemap, "probe", lambda path: {"duration": 6.0, "fps": 30.0, "has_audio": True})
    monkeypatch.setattr(timemap, "silences", lambda path: list(silences))
    data = _data()
    ass = tmp_path / "a.ass"
    timemap.prepare(tmp_path / "x.mp4", data, 2.0, 8.0, profile, ass)
    return ass.read_text(encoding="utf-8"), data


def test_masked_subtitles_keep_the_first_letter_and_punctuation(tmp_path, monkeypatch) -> None:
    text, data = _ass(tmp_path, monkeypatch, Profile(name="x", streamer="y", mask_swears=True))
    # stilen box skriver orden med versaler
    assert "F***," in text and "F******" in text and "S***" in text
    assert "FUCK" not in text.upper() and "SHIT" not in text.upper()
    assert "CLASSIC" in text and "SCUNTHORPE" in text
    assert data["words"] == WORDS  # orden i ordfilen ändras inte


def test_masking_also_works_when_the_plan_moves_the_words(tmp_path, monkeypatch) -> None:
    text, _ = _ass(tmp_path, monkeypatch, Profile(name="x", streamer="y", mask_swears=True, min_seconds=1.0),
                   silences=[(0.2, 0.9)])
    assert "F***," in text and "FUCK" not in text.upper()


def test_by_default_the_subtitles_are_unchanged(tmp_path, monkeypatch) -> None:
    text, _ = _ass(tmp_path, monkeypatch, Profile(name="x", streamer="y"))
    assert "FUCK," in text and "FUCKING" in text and "SHIT" in text and "*" not in text


def test_each_swear_keeps_its_first_letter_and_its_length() -> None:
    words = [{"start": 0.0, "end": 0.5, "word": w} for w in ("fuck", "SHIT", "fuck,", "fucking", "classic",
                                                              "Scunthorpe", "f*ck")]
    assert [w["word"] for w in subtitles.mask_words(words)] == ["f***", "S***", "f***,", "f******", "classic",
                                                                 "Scunthorpe", "f***"]
    assert words[0]["word"] == "fuck"  # listan in ändras inte


def _profile(tmp_path, extra: dict):
    path = tmp_path / "kampanj.yaml"
    path.write_text(yaml.safe_dump({"name": "K", "streamer": "s", **extra}), encoding="utf-8")
    return load_profile(path, tmp_path)


def test_the_profile_field_is_off_unless_the_campaign_turns_it_on(tmp_path) -> None:
    assert _profile(tmp_path, {}).mask_swears is False
    assert _profile(tmp_path, {"subtitles": {"mask_swears": True}}).mask_swears is True


def _drawtext(tmp_path, monkeypatch, profile: Profile) -> str:
    """Filtergrafen som render_clip ger ffmpeg (formatvägen), med ffmpeg utbytt."""
    from campaign import formatrender
    from campaign.formatmall import Mall

    seen = {}
    monkeypatch.setattr(formatrender, "probe", lambda path: {"duration": 6.0, "fps": 30.0, "has_audio": False,
                                                             "width": 1080, "height": 1920})
    monkeypatch.setattr(formatrender, "run", lambda args: seen.update(graph=args[args.index("-filter_complex") + 1]))
    mall = Mall(name="prov", title="Prov", why="", source_clips=[], length_s=[1.0, 60.0], cold_open=False,
                layout="center", hook={"seconds": 0.0, "position": "top", "max_words": 8, "style": "sans",
                                       "box": False},
                captions={"words_per_chunk": 1, "position": "bottom", "caps": True, "size_px": 80,
                          "highlight": False},
                zoom={"on_payoff": False, "scale": 1.15})
    words = copy.deepcopy(WORDS)
    clip = formatrender.Clip(words=words, payoff_s=None, headline="", profile=profile, root=tmp_path)
    formatrender.render_clip(tmp_path / "x.mp4", tmp_path / "out.mp4", mall, clip)
    assert words == WORDS  # orden i ordfilen ändras inte
    return seen["graph"]


def test_the_format_path_masks_the_drawtext_when_the_campaign_wants_it(tmp_path, monkeypatch) -> None:
    graph = _drawtext(tmp_path, monkeypatch, Profile(name="x", streamer="y", mask_swears=True, cut_silence=False))
    assert "drawtext" in graph and ("F***" in graph or "f***" in graph)
    assert "FUCK" not in graph.upper() and "SHIT" not in graph.upper() and "CLASSIC" in graph.upper()


def test_the_format_path_is_unchanged_by_default(tmp_path, monkeypatch) -> None:
    graph = _drawtext(tmp_path, monkeypatch, Profile(name="x", streamer="y", cut_silence=False))
    assert "FUCK" in graph.upper() and "SHIT" in graph.upper()


def test_mask_swears_must_be_true_or_false(tmp_path) -> None:
    import pytest

    with pytest.raises(SystemExit, match="subtitles.mask_swears"):
        _profile(tmp_path, {"subtitles": {"mask_swears": "yes"}})
