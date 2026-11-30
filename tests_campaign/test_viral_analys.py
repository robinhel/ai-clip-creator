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

    def __init__(
        self,
        fail: tuple[str, ...] = (),
        nej: tuple[str, ...] = (),
        lage: str = "topp",
        lagen: dict | None = None,
        extra: dict | None = None,
    ):
        self.calls: list[dict] = []
        self.fail = fail
        self.nej = nej
        self.lage = lage
        self.lagen = lagen or {}  # rubrikens läge per titel
        self.extra = extra or {}  # fält som skrivs över i alla svar

    def ask(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        text = next(b["text"] for b in kwargs["content"] if b["type"] == "text")
        if any(title in text for title in self.fail):
            raise BudgetExceeded("taket är nått")
        return {
            **{
            "rubrik": "\"I can't even shoot\"",
            "rubrik_lage": next(
                (lage for title, lage in self.lagen.items() if f"Title: {title}." in text), self.lage
            ),
            "layout": "stacked",
            "facecam": True,
            "facecam_lage": "topp",
            "undertext": True,
            "effekter": ["zoom"],
            "fore_poangen": "nej" if any(f"Title: {title}." in text for title in self.nej) else "ja",
            "varfor": "Han erkänner något pinsamt.",
            },
            **self.extra,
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
    assert "Klipp: 6" in text and "Medianlängd (klipp i VOD:en): 12 s" in text
    assert "Rubrik: 5 av 5 (vägt med visningar 100 %)" in text
    assert "Cold open: 1 av 6\n" in text  # F saknar visningar: ingen viktning
    assert "Bortklippt mellan bitar, median (klipp med fler än en bit): 71,5 s" in text  # bara klipp med fler än en bit
    assert "Börjar före poängen: 4 av 5 (vägt med visningar 67 %)" in text
    assert "huvudbiten" not in text
    lines = proposal(text)
    assert lines == [
        "- Aim for about 12 s; most viral clips we studied run about 12 s.",
        "- Start with some build-up before the payoff: 4 of 5 viral clips do (67 % of the known views).",
        "- Put the headline at the top of the frame; 5 of 5 viral clips have one (100 % of the known views).",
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


def test_missing_views_give_counts_and_the_count_decides(setup) -> None:
    for n, letter in enumerate("ABCDE"):
        views = 5000 if letter == "E" else None
        add_clip(setup["viral"], f"cr-{letter}", "contentrewards", letter, views, VOD[10 * n : 10 * n + 8])
    text = run(setup, FakeBrain(nej=("E",))).read_text(encoding="utf-8")
    assert "vägt med visningar" not in text and "% of the known views" not in text
    assert "Börjar före poängen: 4 av 5 (oklart: 0)" in text
    lines = proposal(text)
    # bara E har visningar: för få klipp med kända visningar, så antalet avgör
    assert (
        "- Start with some build-up before the payoff: 4 of 5 viral clips do "
        "(counted by clips; known views point the other way)." in lines
    )
    assert not any("payoff fast" in line or "only" in line for line in lines)
    assert "- Put the headline at the top of the frame; 5 of 5 viral clips have one (counted by clips)." in lines


def test_each_proposal_needs_five_clips_in_its_own_group(setup) -> None:
    for n, letter in enumerate("ABCD"):
        add_clip(setup["viral"], f"cr-{letter}", "contentrewards", letter, 1000, VOD[10 * n : 10 * n + 8])
    for n, letter in enumerate("EF", 4):
        add_clip(setup["viral"], f"tiktok-{letter}", "TikTok", letter, 1000, VOD[10 * n : 10 * n + 8])
    lines = proposal(run(setup, FakeBrain()).read_text(encoding="utf-8"))
    assert lines == ["- Aim for about 12 s; most viral clips we studied run about 12 s."]


def test_an_unknown_headline_place_is_not_named(setup) -> None:
    for n, letter in enumerate("ABCDE"):
        add_clip(setup["viral"], f"cr-{letter}", "contentrewards", letter, 1000, VOD[10 * n : 10 * n + 8])
    lines = proposal(run(setup, FakeBrain(lage="hörn")).read_text(encoding="utf-8"))
    assert "- Put the headline on screen; 5 of 5 viral clips have one (100 % of the known views)." in lines


def test_a_broken_meta_or_transcript_is_skipped_and_the_others_are_read(setup) -> None:
    good = add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    bad_meta = add_clip(setup["viral"], "cr-b", "contentrewards", "B", 1000, VOD[40:52])
    (bad_meta / "meta.json").write_text("{trasig", encoding="utf-8")
    bad_transcript = add_clip(setup["viral"], "cr-c", "contentrewards", "C", 1000, VOD[50:60])
    (bad_transcript / "transcript.json").write_text('{"video_id": "c"}', encoding="utf-8")
    brain = FakeBrain()
    text = run(setup, brain).read_text(encoding="utf-8")
    assert len(brain.calls) == 1 and read(good)["bild"] is not None
    assert "Klipp: 1 " in text


def test_an_old_version_of_analys_json_is_made_again(setup) -> None:
    folder = add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    tider = {"langd": 12.0, "bitar": 1, "cold_open": False, "start": 1050.0, "slut": 1080.0, "bortklippt": 0.0,
             "fore": 0.0, "efter": 0.0}  # fullständiga tider: bara versionen gör att analysen görs om
    (folder / "analys.json").write_text(json.dumps({"version": 0, "tider": tider, "bild": None}), encoding="utf-8")
    brain = FakeBrain()
    run(setup, brain)
    assert len(brain.calls) == 1 and read(folder)["version"] == viral_analys.VERSION


def add_five(setup, views: dict[str, int | None]) -> None:
    for n, letter in enumerate("ABCDE"):
        add_clip(setup["viral"], f"cr-{letter}", "contentrewards", letter, views[letter], VOD[10 * n : 10 * n + 8])


@pytest.mark.parametrize(
    ("views", "expected"),
    [
        ({"A": 100, "B": 100, "C": 100, "D": 5000, "E": 5000}, None),  # 3 av 5 men 3 % av visningarna
        (
            {"A": 5000, "B": 5000, "C": 100, "D": 100, "E": 100},
            "- Put the headline at the top of the frame; 3 of 5 viral clips have one (98 % of the known views).",
        ),
    ],
)
def test_the_headline_line_needs_half_of_the_views_too(setup, views, expected) -> None:
    add_five(setup, views)
    lines = proposal(run(setup, FakeBrain(lagen={"D": "ingen", "E": "ingen"})).read_text(encoding="utf-8"))
    assert [line for line in lines if "headline" in line] == ([expected] if expected else [])


def test_zero_views_are_unknown_and_the_clips_are_counted(setup) -> None:
    add_five(setup, {"A": 0, "B": 0, "C": 0, "D": 0, "E": 1000})
    text = run(setup, FakeBrain(nej=("A", "B", "C", "D"))).read_text(encoding="utf-8")
    assert "Börjar före poängen: 1 av 5 (oklart: 0)" in text
    lines = proposal(text)
    # bara E har kända visningar: för få, så antalet avgör
    assert not any("build-up" in line for line in lines)
    assert (
        "- Get to the payoff fast: only 1 of 5 viral clips start before it "
        "(counted by clips; known views point the other way)." in lines
    )


def test_a_transcript_of_the_wrong_type_is_skipped(setup) -> None:
    good = add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    for name, body in (("cr-b", "[]"), ("cr-c", '{"video_id": "c", "language": "sv", "segments": null}')):
        folder = add_clip(setup["viral"], name, "contentrewards", name, 1000, VOD[40:52])
        (folder / "transcript.json").write_text(body, encoding="utf-8")
    brain = FakeBrain()
    text = run(setup, brain).read_text(encoding="utf-8")
    assert len(brain.calls) == 1 and read(good)["bild"] is not None and "Klipp: 1 " in text


def test_a_tie_between_headline_places_names_no_place(setup) -> None:
    add_five(setup, {letter: 1000 for letter in "ABCDE"})
    brain = FakeBrain(lagen={"A": "topp", "B": "topp", "C": "botten", "D": "botten", "E": "ingen"})
    lines = proposal(run(setup, brain).read_text(encoding="utf-8"))
    assert "- Put the headline on screen; 4 of 5 viral clips have one (80 % of the known views)." in lines


def test_no_line_when_the_count_and_the_views_disagree(setup) -> None:
    add_five(setup, {"A": 100, "B": 100, "C": 100, "D": 5000, "E": 5000})
    lines = proposal(run(setup, FakeBrain(nej=("D", "E"))).read_text(encoding="utf-8"))
    assert not any("payoff" in line for line in lines)  # 3 av 5 med uppbyggnad men 3 % av visningarna


def test_a_cold_open_line_needs_half_of_the_clips(setup) -> None:
    clips = [VOD[50:58] + VOD[12:22], VOD[40:48] + VOD[0:8], VOD[20:28], VOD[30:38], VOD[58:66]]
    for n, tokens in enumerate(clips):
        add_clip(setup["viral"], f"tiktok-{n}", "TikTok", f"T{n}", 1000, tokens)
    text = run(setup, FakeBrain()).read_text(encoding="utf-8")
    assert "Cold open: 2 av 5" in text
    assert not any("cold open" in line.lower() for line in proposal(text))


def test_analys_json_without_tider_is_made_again(setup) -> None:
    folder = add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    old = {"version": viral_analys.VERSION, "tider": None, "bild": None}
    (folder / "analys.json").write_text(json.dumps(old), encoding="utf-8")
    brain = FakeBrain()
    run(setup, brain)
    assert len(brain.calls) == 1 and read(folder)["tider"]["bitar"] == 1


def test_a_headline_place_needs_a_majority_of_the_views_too(setup) -> None:
    add_five(setup, {"A": 10, "B": 10, "C": 10, "D": 10, "E": 100_000})
    lines = proposal(run(setup, FakeBrain(lagen={"E": "botten"})).read_text(encoding="utf-8"))
    assert [line for line in lines if "headline" in line] == [
        "- Put the headline on screen; 5 of 5 viral clips have one (100 % of the known views)."
    ]  # topp i 4 av 5 klipp, botten i nästan alla visningar


@pytest.mark.parametrize(
    "views",
    [
        {"A": 1000, "B": 1000, "C": 1000, "D": 1000, "E": 1000, "F": 1000},  # 3 av 6
        {"A": 1000, "B": 1000, "C": 1000, "D": 1500, "E": 1500},  # 3 av 5 men exakt hälften av visningarna
    ],
)
def test_exactly_half_gives_no_line(setup, views) -> None:
    for n, letter in enumerate(views):
        add_clip(setup["viral"], f"cr-{letter}", "contentrewards", letter, views[letter], VOD[10 * n : 10 * n + 8])
    nej = ("D", "E", "F") if len(views) == 6 else ("D", "E")
    lines = proposal(run(setup, FakeBrain(nej=nej)).read_text(encoding="utf-8"))
    assert not any("payoff" in line for line in lines)


def test_the_share_of_known_views_must_agree_with_the_count(setup) -> None:
    add_five(setup, {"A": None, "B": 1, "C": 1, "D": 1_000_000, "E": 1_000_000})
    lines = proposal(run(setup, FakeBrain(nej=("D", "E"))).read_text(encoding="utf-8"))
    assert not any("payoff" in line for line in lines)  # 3 av 5 ja, men nej har nästan alla kända visningar


def test_the_summary_and_the_proposal_count_headlines_the_same_way(setup) -> None:
    add_five(setup, {letter: 1000 for letter in "ABCDE"})
    text = run(setup, FakeBrain(lagen={"E": None})).read_text(encoding="utf-8")
    assert "Rubrik: 4 av 5 (vägt med visningar 80 %)" in text
    assert "Rubrikens läge: topp 4, ingen 1" in text
    assert "- Put the headline at the top of the frame; 4 of 5 viral clips have one (80 % of the known views)." in text


def test_odd_types_in_the_answer_do_not_break_the_summary(setup) -> None:
    add_five(setup, {letter: 1000 for letter in "ABCDE"})
    text = run(setup, FakeBrain(extra={"layout": ["stacked"], "rubrik": 5})).read_text(encoding="utf-8")
    assert "Rubrik: 0 av 5 (vägt med visningar 0 %)" in text
    assert "Layout: ['stacked'] 5" in text
    assert not any("headline" in line for line in proposal(text))


def test_a_cold_open_line_is_written_when_most_clips_use_one(setup) -> None:
    clips = [VOD[50:58] + VOD[12:22], VOD[40:48] + VOD[0:8], VOD[30:38] + VOD[20:28], VOD[10:18], VOD[44:52]]
    for n, tokens in enumerate(clips):
        add_clip(setup["viral"], f"tiktok-{n}", "TikTok", f"T{n}", 1000, tokens)
    text = run(setup, FakeBrain()).read_text(encoding="utf-8")
    assert "Cold open: 3 av 5" in text
    assert proposal(text) == [
        "- Aim for about 12 s; most viral clips we studied run about 12 s.",
        "- A cold open (payoff first, then the build-up) works: 3 of 5 viral clips use one (60 % of the known views).",
    ]


def test_the_length_line_needs_most_of_the_views_too(setup, monkeypatch) -> None:
    lengths = {"cr-A": 10.0, "cr-B": 10.0, "cr-C": 10.0, "cr-D": 60.0, "cr-E": 60.0}
    monkeypatch.setattr(viral_analys, "probe", lambda path: {"duration": lengths[path.parent.name]})
    add_five(setup, {"A": 10, "B": 10, "C": 10, "D": 1_000_000, "E": 1_000_000})
    lines = proposal(run(setup, FakeBrain()).read_text(encoding="utf-8"))
    assert not any(line.startswith("- Aim for") for line in lines)  # 10 s i 3 av 5 klipp men nästan inga visningar


def test_the_get_to_the_payoff_fast_line(setup) -> None:
    add_five(setup, {letter: 1000 for letter in "ABCDE"})
    lines = proposal(run(setup, FakeBrain(nej=("A", "B", "C", "D"))).read_text(encoding="utf-8"))
    assert "- Get to the payoff fast: only 1 of 5 viral clips start before it (20 % of the known views)." in lines


def test_views_decide_only_when_enough_clips_have_views(setup) -> None:
    letters = "ABCDEFGHIJ"
    for n, letter in enumerate(letters):
        views = 500 if letter == "J" else 0
        add_clip(setup["viral"], f"cr-{letter}", "contentrewards", letter, views, VOD[6 * n : 6 * n + 8])
    lines = proposal(run(setup, FakeBrain(nej=("J",))).read_text(encoding="utf-8"))
    assert (
        "- Start with some build-up before the payoff: 9 of 10 viral clips do "
        "(counted by clips; known views point the other way)." in lines
    )


def test_analys_json_with_tider_missing_keys_is_made_again(setup) -> None:
    folder = add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    old = {"version": viral_analys.VERSION, "tider": {}, "bild": None}
    (folder / "analys.json").write_text(json.dumps(old), encoding="utf-8")
    brain = FakeBrain()
    text = run(setup, brain).read_text(encoding="utf-8")
    assert len(brain.calls) == 1 and read(folder)["tider"]["bitar"] == 1 and "Klipp: 1 " in text


def test_at_most_three_lines_when_all_four_apply(setup) -> None:
    clips = [VOD[50:58] + VOD[12:22], VOD[40:48] + VOD[0:8], VOD[30:38] + VOD[20:28], VOD[10:18], VOD[44:52]]
    for letter, tokens in zip("ABCDE", clips, strict=True):
        add_clip(setup["viral"], f"cr-{letter}", "contentrewards", letter, 1000, tokens)
    text = run(setup, FakeBrain()).read_text(encoding="utf-8")
    assert "Cold open: 3 av 5" in text
    assert proposal(text) == [
        "- Aim for about 12 s; most viral clips we studied run about 12 s.",
        "- Start with some build-up before the payoff: 5 of 5 viral clips do (100 % of the known views).",
        "- Put the headline at the top of the frame; 5 of 5 viral clips have one (100 % of the known views).",
    ]


def test_cold_open_in_the_summary_counts_only_clips_found_in_the_vod(setup) -> None:
    add_clip(setup["viral"], "tiktok-a", "TikTok", "A", 1000, VOD[50:58] + VOD[12:22])
    other = "helt andra ord som ingen sa i streamen alls någon gång".split()
    add_clip(setup["viral"], "tiktok-b", "TikTok", "B", 1000, other)
    text = run(setup, FakeBrain()).read_text(encoding="utf-8")
    assert "Hittade i VOD:en: 1 av 2" in text
    assert "Cold open: 1 av 1 (vägt med visningar 100 %)" in text


def test_known_views_that_point_the_other_way_are_named_when_too_few_to_decide(setup) -> None:
    letters = "ABCDEFGHIJ"
    for n, letter in enumerate(letters):
        views = 1000 if letter in "HIJ" else None  # 3 av 10 har kända visningar: under hälften
        add_clip(setup["viral"], f"cr-{letter}", "contentrewards", letter, views, VOD[6 * n : 6 * n + 8])
    lines = proposal(run(setup, FakeBrain(nej=("H", "I", "J"))).read_text(encoding="utf-8"))
    assert (
        "- Start with some build-up before the payoff: 7 of 10 viral clips do "
        "(counted by clips; known views point the other way)." in lines
    )


def test_without_known_views_the_line_is_counted_by_clips(setup) -> None:
    add_five(setup, {letter: None for letter in "ABCDE"})
    lines = proposal(run(setup, FakeBrain(nej=("E",))).read_text(encoding="utf-8"))
    assert "- Start with some build-up before the payoff: 4 of 5 viral clips do (counted by clips)." in lines


def test_the_length_line_names_the_shortest_span_with_most_clips(setup, monkeypatch) -> None:
    lengths = {"cr-A": 8.0, "cr-B": 10.0, "cr-C": 12.0, "cr-D": 30.0, "cr-E": 60.0}
    monkeypatch.setattr(viral_analys, "probe", lambda path: {"duration": lengths[path.parent.name]})
    add_five(setup, {letter: 1000 for letter in "ABCDE"})
    lines = proposal(run(setup, FakeBrain()).read_text(encoding="utf-8"))
    assert "- Aim for about 12 s; most viral clips we studied run 8–12 s." in lines


def test_one_build_up_clip_with_almost_all_views_gives_no_fast_line(setup) -> None:
    add_five(setup, {"A": 1_000_000, "B": 10, "C": 10, "D": 10, "E": 10})
    lines = proposal(run(setup, FakeBrain(nej=("B", "C", "D", "E"))).read_text(encoding="utf-8"))
    assert not any("payoff" in line for line in lines)  # 1 av 5 med uppbyggnad, men nästan alla visningar


def test_the_headline_place_in_the_summary_counts_only_clips_with_a_headline(setup) -> None:
    add_five(setup, {letter: 1000 for letter in "ABCDE"})
    text = run(setup, FakeBrain(extra={"rubrik": "  "})).read_text(encoding="utf-8")  # läge topp, men ingen text
    assert "Rubrik: 0 av 5 (vägt med visningar 0 %)" in text
    assert "Rubrikens läge: ingen 5" in text


def test_the_length_counts_only_clips_found_in_the_vod(setup, monkeypatch) -> None:
    lengths = {f"cr-{letter}": 12.0 for letter in "ABCDE"} | {f"tiktok-{n}": 60.0 for n in range(6)}
    monkeypatch.setattr(viral_analys, "probe", lambda path: {"duration": lengths[path.parent.name]})
    add_five(setup, {letter: 1000 for letter in "ABCDE"})
    other = "helt andra ord som ingen sa i streamen alls någon gång".split()
    for n in range(6):  # andras klipp som inte finns i VOD:en, längre och fler
        add_clip(setup["viral"], f"tiktok-{n}", "TikTok", f"T{n}", 1000, other)
    text = run(setup, FakeBrain()).read_text(encoding="utf-8")
    assert "Hittade i VOD:en: 5 av 11" in text
    assert "Medianlängd (klipp i VOD:en): 12 s" in text
    assert "- Aim for about 12 s; most viral clips we studied run about 12 s." in proposal(text)


def test_the_picture_analysis_is_reused_from_another_vod_and_the_times_are_its_own(setup) -> None:
    add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    other_vod = setup["work"] / "901"
    other_vod.mkdir()
    words = clip_words("helt andra ord som ingen sa i streamen alls någon gång".split())
    transcript = Transcript("901", "sv", [Segment(words[0].start, words[-1].end, "x", words)])
    (other_vod / "transcript.json").write_text(transcript.to_json(), encoding="utf-8")
    folder = add_clip(other_vod / "viral", "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    brain = FakeBrain()
    run(setup, brain)
    assert len(brain.calls) == 1
    viral_analys.analyse("901", setup["work"], brain)
    assert len(brain.calls) == 1  # samma video: ingen ny bildanalys
    first, reused = read(setup["viral"] / "cr-a")["bild"], read(folder)["bild"]
    assert first["fore_poangen"] in ("ja", "nej") and first["varfor"]
    # fore_poangen och varfor bygger på den första VOD:ens tider, så de blir okända; resten av bilden är kvar
    assert reused == {**first, "fore_poangen": "oklart", "varfor": ""}
    assert read(folder)["tider"]["bitar"] == 0  # tiderna räknas mot 901:s transkript


def set_url(folder: Path, url: str | None) -> None:
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    meta["url"] = url
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def test_the_same_video_from_tiktok_and_content_rewards_is_counted_once(setup) -> None:
    url = "https://www.tiktok.com/@laurenhamdenclipzx/video/7710484911202880789"
    # TikTok-raden kommer först i ordningen, men Content Rewards-raden har bild och behålls
    set_url(add_clip(setup["viral"], "a-tiktok", "TikTok", "Från TikTok", 1000, VOD[20:32]), f" {url}/?lang=sv ")
    set_url(add_clip(setup["viral"], "cr-b", "contentrewards", "Från CR", 1000, VOD[20:32]), url)
    for name in ("utan-1", "utan-2"):  # rader utan url är aldrig dubbletter
        set_url(add_clip(setup["viral"], name, "TikTok", name, 500, VOD[40:52]), None)
    text = run(setup, FakeBrain()).read_text(encoding="utf-8")
    assert "Klipp: 3 (1 med bilder analyserade" in text
    assert "- Från CR, 1 000 visningar" in text and "Från TikTok" not in text


def test_two_youtube_videos_are_not_duplicates(setup) -> None:
    set_url(add_clip(setup["viral"], "yt-a", "YouTube", "A", 1000, VOD[20:32]), "https://www.youtube.com/watch?v=aaa")
    set_url(add_clip(setup["viral"], "yt-b", "YouTube", "B", 1000, VOD[40:52]),
            "https://www.youtube.com/watch?v=bbb&t=12#x")
    text = run(setup, FakeBrain()).read_text(encoding="utf-8")
    assert "Klipp: 2 " in text


def test_an_unreadable_analys_json_in_another_vod_is_skipped(setup) -> None:
    folder = add_clip(setup["viral"], "cr-a", "contentrewards", "A", 1000, VOD[20:32])
    (setup["work"] / "901" / "viral" / "cr-a" / "analys.json").mkdir(parents=True)  # går inte att läsa som fil
    brain = FakeBrain()
    run(setup, brain)
    assert len(brain.calls) == 1 and read(folder)["bild"] is not None
