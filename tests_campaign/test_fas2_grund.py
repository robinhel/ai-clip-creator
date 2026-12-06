"""Fas 2, genre och viral-grunden (G1-G7, G9-G11). Påhittad Apify, yt-dlp och Claude; inga riktiga anrop."""

from __future__ import annotations

import json
from types import SimpleNamespace

from campaign import grund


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
