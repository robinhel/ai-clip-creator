"""Mönster i virala klipp: tider ur VOD:en, bilder till Haiku bara för Content Rewards, cache och monster.md.
Inga riktiga anrop görs och ffmpeg fejkas."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from campaign import viral_analys
from campaign.budget import BudgetExceeded
from clipsmith.models.transcript import Segment, Transcript, Word

from .test_viral import TEXT, VOD, clip_words, t, vod_words

GTA = "# GTA clips that spread\n\n- One moment per clip.\n"


class FakeBrain:
    """Räknar anrop och svarar per titel. Titlar i `fail` ger BudgetExceeded, titlar i `nej` börjar på poängen."""

    def __init__(self, fail: tuple[str, ...] = (), nej: tuple[str, ...] = ()):
        self.calls: list[dict] = []
        self.fail = fail
        self.nej = nej

    def ask(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        text = next(b["text"] for b in kwargs["content"] if b["type"] == "text")
        if any(title in text for title in self.fail):
            raise BudgetExceeded("taket är nått")
        return {
            "rubrik": "\"I can't even shoot\"",
            "rubrik_lage": "topp",
            "layout": "stacked",
            "facecam": True,
            "facecam_lage": "topp",
            "undertext": True,
            "effekter": ["zoom"],
            "fore_poangen": "nej" if any(f"Title: {title}." in text for title in self.nej) else "ja",
            "varfor": "Han erkänner något pinsamt.",
        }


@pytest.fixture
def setup(tmp_path: Path, monkeypatch):
    work = tmp_path / "work"
    vod_dir = work / "900"
    vod_dir.mkdir(parents=True)
    words = vod_words(VOD)
    transcript = Transcript("900", "sv", [Segment(words[0].start, words[-1].end, TEXT, words)])
    (vod_dir / "transcript.json").write_text(transcript.to_json(), encoding="utf-8")
    (tmp_path / "smak").mkdir()
    (tmp_path / "smak" / "gta.md").write_text(GTA, encoding="utf-8")
    grabbed: list[Path] = []

    def grab_frames(path: Path, out_dir: Path, count: int = 4, width: int = 540) -> list[Path]:
        grabbed.append(path)
        out_dir.mkdir(parents=True, exist_ok=True)
        frames = [out_dir / f"ruta{i}.jpg" for i in range(count)]
        for frame in frames:
            frame.write_bytes(b"\xff\xd8jpg")
        return frames

    monkeypatch.setattr(viral_analys, "grab_frames", grab_frames)
    monkeypatch.setattr(viral_analys, "probe", lambda path: {"duration": 12.0})
    return {"root": tmp_path, "work": work, "viral": vod_dir / "viral", "grabbed": grabbed}


def add_clip(viral_dir: Path, name: str, source: str, title: str, views: int | None, tokens: list[str]) -> Path:
    folder = viral_dir / name
    folder.mkdir(parents=True)
    (folder / "video.mp4").write_bytes(b"mp4")
    words: list[Word] = clip_words(tokens)
    clip = Transcript(name, "sv", [Segment(words[0].start, words[-1].end, " ".join(tokens), words)])
    (folder / "transcript.json").write_text(clip.to_json(), encoding="utf-8")
    meta = {"source": source, "url": f"https://x/{name}", "title": title, "views": views, "file": "video.mp4"}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def run(setup, brain) -> Path:
    return viral_analys.analyse("900", setup["work"], brain)


def read(folder: Path) -> dict:
    return json.loads((folder / "analys.json").read_text(encoding="utf-8"))


def test_two_pieces_give_the_cut_seconds_and_a_cold_open(setup) -> None:
    # slutet (8 ord vid 50) visas före början (10 ord vid 12)
    folder = add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[50:58] + VOD[12:22])
    run(setup, FakeBrain())
    tider = read(folder)["tider"]
    assert tider["langd"] == 12.0 and tider["bitar"] == 2 and tider["cold_open"] is True
    assert (tider["start"], tider["slut"]) == (t(12), t(57) + 1.0)
    assert tider["bortklippt"] == pytest.approx(t(50) - (t(21) + 1.0))  # 71,5 s mellan bitarna
    assert (tider["fore"], tider["efter"]) == (0.0, pytest.approx(t(57) + 1.0 - (t(21) + 1.0)))


def test_only_content_rewards_clips_are_sent_to_haiku(setup) -> None:
    cr = add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    tiktok = add_clip(setup["viral"], "tiktok-b", "TikTok", "B", 5000, VOD[40:52])
    brain = FakeBrain()
    run(setup, brain)
    assert len(brain.calls) == 1 and brain.calls[0]["model"] == viral_analys.MODEL
    images = [b for b in brain.calls[0]["content"] if b["type"] == "image"]
    assert len(images) == 6
    prompt = next(b["text"] for b in brain.calls[0]["content"] if b["type"] == "text")
    assert "main piece" not in prompt and " after " not in prompt  # före/efter huvudbiten mäter inte uppbyggnad
    assert setup["grabbed"] == [cr / "video.mp4"]
    assert read(cr)["bild"]["layout"] == "stacked"
    assert read(tiktok)["bild"] is None and read(tiktok)["tider"]["bitar"] == 1


def test_a_second_run_makes_no_calls(setup) -> None:
    add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    add_clip(setup["viral"], "cr-b", "contentrewards", "B", 2000, VOD[40:52])
    brain = FakeBrain()
    run(setup, brain)
    assert len(brain.calls) == 2
    run(setup, brain)
    assert len(brain.calls) == 2


def test_budget_exceeded_on_one_clip_does_not_stop_the_others(setup) -> None:
    first = add_clip(setup["viral"], "cr-a", "contentrewards", "Titel A", 1000, VOD[20:32])
    second = add_clip(setup["viral"], "cr-b", "contentrewards", "Titel B", 2000, VOD[40:52])
    brain = FakeBrain(fail=("Titel A",))
    run(setup, brain)
    assert len(brain.calls) == 2
    assert not (first / "analys.json").exists()  # nästa körning försöker igen
    assert read(second)["bild"]["rubrik_lage"] == "topp"
    run(setup, FakeBrain())
    assert read(first)["bild"] is not None


def proposal(text: str) -> list[str]:
    return [line for line in text.split("## Förslag till smakfilen")[1].splitlines() if line.startswith("- ")]


def test_monster_md_has_the_summary_and_a_proposal_and_gta_md_is_unchanged(setup) -> None:
    for n, letter in enumerate("ABCDE"):
        add_clip(setup["viral"], f"cr-{letter}", "contentrewards", letter, 1000 * (n + 1), VOD[10 * n : 10 * n + 8])
    add_clip(setup["viral"], "tiktok-f", "TikTok", "F", None, VOD[50:58] + VOD[12:22])
    out = run(setup, FakeBrain(nej=("E",)))  # E har flest visningar, 5 000 av 15 000
    assert out == setup["viral"] / "monster.md"
    text = out.read_text(encoding="utf-8")
    assert "Klipp: 6" in text and "Medianlängd: 12 s" in text
    assert "Rubrik: 5 av 5" in text and "Cold open: 1 av 6" in text
    assert "Börjar före poängen: 4 av 5 (vägt med visningar 67 %)" in text
    assert "huvudbiten" not in text
    lines = proposal(text)
    assert lines == [
        "- Aim for about 12 s; the viral clips we studied run 12–12 s.",
        "- Start with some build-up before the payoff: 4 of 5 viral clips do (67 % of their views).",
        "- Put the headline at the top of the frame; 5 of 5 viral clips have one.",
    ]
    assert not any("0 s before" in line for line in lines)
    assert (setup["root"] / "smak" / "gta.md").read_text(encoding="utf-8") == GTA


def test_two_clips_give_no_proposal(setup) -> None:
    add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    add_clip(setup["viral"], "cr-b", "contentrewards", "B", 3000, VOD[40:52])
    text = run(setup, FakeBrain()).read_text(encoding="utf-8")
    assert proposal(text) == []
    assert "(för lite data" in text.split("## Förslag till smakfilen")[1]


def test_a_content_rewards_clip_that_cannot_be_read_is_tried_again(setup, monkeypatch) -> None:
    folder = add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])

    def broken(path):
        raise RuntimeError("ffprobe kunde inte läsa filen")

    monkeypatch.setattr(viral_analys, "probe", broken)
    brain = FakeBrain()
    run(setup, brain)
    assert brain.calls == [] and not (folder / "analys.json").exists()
    monkeypatch.setattr(viral_analys, "probe", lambda path: {"duration": 12.0})
    run(setup, brain)
    assert len(brain.calls) == 1 and read(folder)["bild"] is not None


def test_a_broken_analys_json_is_made_again(setup) -> None:
    folder = add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    (folder / "analys.json").write_text("{trasig", encoding="utf-8")
    brain = FakeBrain()
    run(setup, brain)
    assert len(brain.calls) == 1 and read(folder)["bild"]["layout"] == "stacked"
