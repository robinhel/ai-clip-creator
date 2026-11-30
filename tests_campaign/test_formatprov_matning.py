"""Formatprov, mätningen: measure och pick läser measures.json, hooken hittas och kampanjens fasta text döljs
före mätningen. measure.py körs bara i testerna som är märkta slow (KLIPP_SLOW=1)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from campaign import formatprov
from campaign.finish import HOOK_FONTS
from campaign.profile import Profile

from .conftest import needs_ffmpeg
from .formatprov_data import GOOD, RAW, fake_measure, fake_video, make_mall


@pytest.fixture
def video(tmp_path: Path) -> Path:
    return fake_video(tmp_path)


def test_measure_runs_measure_py_as_taste_does_and_picks_the_fields(video, monkeypatch) -> None:
    """Mätningen körs av campaign.taste.measure: utan stems, med Whisper-modellen ur inställningarna
    (LOCAL_WHISPER_MODEL), i en arbetsmapp som raderas. formatprov väljer fälten."""
    calls: list = []
    monkeypatch.setenv("KLIPP_ROOT", str(video.parent))
    monkeypatch.setenv("LOCAL_WHISPER_MODEL", "medium")
    monkeypatch.setattr(subprocess, "run", fake_measure(calls=calls))
    assert formatprov.measure(video) == {**GOOD, "hook_box": None}  # låtsasvideon har ingen bild att se rutan i
    (call,) = calls
    cmd = call["cmd"]
    assert cmd[cmd.index("--stems") + 1] == "off"
    assert cmd[cmd.index("--model") + 1] == "medium"
    assert call["files"] == ["meta.json", "video.mp4"]
    assert not call["workdir"].exists()


def test_pick_gives_the_fields_of_taste_and_adds_its_own() -> None:
    from campaign import taste

    picked = formatprov.pick(RAW)
    assert {key: picked[key] for key in taste.pick(RAW)} == taste.pick(RAW)
    assert sorted(set(picked) - set(taste.pick(RAW))) == [
        "caption_caps", "caption_hold_s", "caption_size_px", "height", "hook_position", "hook_seconds",
        "hook_words", "width", "word_captions"]


def test_measure_without_captions_hook_or_cuts_gives_none_and_false(video, monkeypatch) -> None:
    raw = {"format": {"duration": 9.0}, "shots": {"first_cut_at": None, "cuts_per_min": 0.0},
           "text": None, "text_events": [], "faces": None, "speech": {"words": 0}}
    monkeypatch.setattr(subprocess, "run", fake_measure(raw))
    assert formatprov.measure(video) == {
        "length_s": 9.0, "first_cut_s": None, "cuts_per_min": 0.0, "caption_words": None,
        "caption_position": None, "hook_text": False, "has_face": None, "words_per_min": None,
        "hook_seconds": None, "hook_position": None, "hook_words": None, "caption_caps": None,
        "caption_size_px": None, "caption_hold_s": None, "width": None, "height": None,
        "word_captions": None, "hook_box": None,
    }


def test_the_hook_is_the_text_outside_the_captions_that_starts_before_3_s(video, monkeypatch) -> None:
    """Två rader hook mäts som en hook: orden läggs ihop, tiden är den sista radens slut."""
    two_lines = [
        {"kind": "title", "start": 0.0, "end": 4.0, "text": "HE DID NOT", "box": {"y0": 0.44, "y1": 0.48}},
        {"kind": "title", "start": 0.25, "end": 4.25, "text": "SEE THAT COMING",
         "box": {"y0": 0.50, "y1": 0.54}},
        {"kind": "caption", "start": 0.0, "end": 0.8, "text": "OKAY SO", "box": {"y0": 0.76, "y1": 0.80}},
    ]
    monkeypatch.setattr(subprocess, "run", fake_measure({**RAW, "text_events": two_lines}))
    measures = formatprov.measure(video)
    assert (measures["hook_seconds"], measures["hook_position"], measures["hook_words"]) == (
        4.25, "middle", 6)
    only_captions = [two_lines[2]]
    monkeypatch.setattr(subprocess, "run", fake_measure({**RAW, "text_events": only_captions}))
    measures = formatprov.measure(video)
    assert measures["hook_text"] is True  # undertexten börjar före 3 s
    assert (measures["hook_seconds"], measures["hook_position"], measures["hook_words"]) == (
        None, None, None)


def test_a_hook_line_that_ocr_reads_in_two_ways_is_counted_once() -> None:
    """Prov 2026-11-29: OCR läste samma rad som WAIT FOR IT och sedan WAITFOR IT. Det gav 5 ord."""
    events = [
        {"kind": "title", "start": 0.0, "end": 2.0, "text": "WAIT FOR IT",
         "box": {"y0": 0.125, "y1": 0.175}},
        {"kind": "title", "start": 2.0, "end": 3.0, "text": "WAITFOR IT",
         "box": {"y0": 0.126, "y1": 0.174}},
    ]
    measures = formatprov.pick({**RAW, "text_events": events})
    assert (measures["hook_seconds"], measures["hook_position"], measures["hook_words"]) == (
        3.0, "top", 3)


def test_the_hook_is_only_the_largest_text_and_not_the_streams_own_text() -> None:
    """Fynd från del F 2026-11-29: streamens chatt och HUD räknades in i hooken (22 ord där rubriken har
    7, och tiden blev hela klippet). Hooken är den största texten, med sina rader."""
    events = [
        {"kind": "title", "start": 0.2, "end": 4.5, "text": "HE DID NOT SEE",
         "box": {"y0": 0.110, "y1": 0.150}},
        {"kind": "title", "start": 0.2, "end": 4.5, "text": "THAT ONE COMING",
         "box": {"y0": 0.155, "y1": 0.195}},
        {"kind": "text", "start": 0.0, "end": 24.0, "text": "xqcfan22 no way he did that",
         "box": {"y0": 0.400, "y1": 0.422}},
        {"kind": "text", "start": 0.0, "end": 24.0, "text": "mod_anna clip it clip it",
         "box": {"y0": 0.426, "y1": 0.448}},
        {"kind": "text", "start": 0.0, "end": 24.0, "text": "AMMO 24 of 90",
         "box": {"y0": 0.530, "y1": 0.552}},
    ]
    measures = formatprov.pick({**RAW, "text_events": events})
    assert (measures["hook_seconds"], measures["hook_position"], measures["hook_words"]) == (
        4.3, "top", 7)


def test_a_smaller_line_next_to_the_hook_is_not_part_of_it() -> None:
    """En rad som är mycket mindre än rubriken hör inte till den, också när den står precis under."""
    events = [
        {"kind": "title", "start": 0.0, "end": 3.0, "text": "WAIT FOR IT",
         "box": {"y0": 0.130, "y1": 0.180}},
        {"kind": "text", "start": 0.0, "end": 24.0, "text": "follow for more clips every day",
         "box": {"y0": 0.190, "y1": 0.212}},
    ]
    measures = formatprov.pick({**RAW, "text_events": events})
    assert (measures["hook_seconds"], measures["hook_words"]) == (3.0, 3)


def test_small_text_is_not_a_hook_when_the_clip_has_no_large_text() -> None:
    """Prov 2026-11-29 (klipp R1): utan egen rubrik blev streamens chatt den största texten och räknades
    som en hook på 11 ord i 26 s. Chatten var 2,5 % av bildens höjd, en hook på 64 px är 4 %."""
    chat = [
        {"kind": "text", "start": 0.0, "end": 26.0, "text": "xqcfan22 no way he did that",
         "box": {"y0": 0.3906, "y1": 0.4167}},
        {"kind": "text", "start": 0.0, "end": 26.0, "text": "mod_anna clip it clip it",
         "box": {"y0": 0.4177, "y1": 0.4427}},
    ]
    measures = formatprov.pick({**RAW, "text_events": chat})
    assert (measures["hook_seconds"], measures["hook_position"], measures["hook_words"]) == (
        None, None, None)
    large_enough = [{"kind": "text", "start": 0.0, "end": 3.0, "text": "wait for it",
                     "box": {"y0": 0.130, "y1": 0.162}}]
    assert formatprov.pick({**RAW, "text_events": large_enough + chat})["hook_words"] == 3


def test_text_shown_shorter_than_half_a_second_or_without_letters_is_not_a_hook() -> None:
    """Granskningen 2026-11-30: OCR läste "888" i en testbild under 0,25 s, och det kostade hela hook-delen."""
    def hook(text: str, end: float) -> int | None:
        event = {"kind": "title", "start": 0.0, "end": end, "text": text, "box": {"y0": 0.13, "y1": 0.17}}
        return formatprov.pick({**RAW, "text_events": [event]})["hook_words"]

    assert hook("888", 0.25) is None
    assert hook("WAIT FOR IT", 0.25) is None  # en enda läsning
    assert hook("888 12:04", 3.0) is None  # bara siffror
    assert hook("WAIT FOR IT", 0.5) == 3
    assert hook("TOP 5 PLAYS", 3.0) == 3


def test_measure_raises_runtime_error_on_timeout(video, monkeypatch) -> None:
    def run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError):
        formatprov.measure(video)


def test_measure_raises_runtime_error_with_the_error_text_when_measure_py_fails(
    video, monkeypatch
) -> None:
    monkeypatch.setattr(subprocess, "run", fake_measure(returncode=1))
    with pytest.raises(RuntimeError, match="boom in measure"):
        formatprov.measure(video)


def test_measure_raises_runtime_error_without_measures_json(video, monkeypatch) -> None:
    monkeypatch.setattr(subprocess, "run", fake_measure(raw=None))
    with pytest.raises(RuntimeError):
        formatprov.measure(video)


def test_measure_raises_runtime_error_when_measures_json_is_broken(video, monkeypatch) -> None:
    def run(cmd, **kwargs):
        (Path(cmd[3]) / "measures.json").write_text("{halv", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError):
        formatprov.measure(video)


def test_measure_raises_runtime_error_when_the_program_cannot_start(video, monkeypatch) -> None:
    def run(cmd, **kwargs):
        raise OSError("ingen python")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError, match="ingen python"):
        formatprov.measure(video)


def test_measure_raises_runtime_error_when_the_video_is_missing(tmp_path, monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(subprocess, "run", fake_measure(calls=calls))
    with pytest.raises(RuntimeError, match="finns inte"):
        formatprov.measure(tmp_path / "saknas.mp4")
    assert calls == []


# ---------------------------------------------------------------- kampanjens fasta text döljs före mätningen
BLUE = 100  # ungefärligt ljus i testklippets blå bild; en dold ruta är svart


def _plain_clip(path: Path) -> Path:
    """En sekund enfärgad bild i 1080x1920, utan ljud."""
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-t", "1", "-i", "color=c=0x3f8fdf:s=1080x1920:r=10",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def _overlay(path: Path, box: str) -> Path:
    """En genomskinlig overlay i 1080x1920 med en täckande vit ruta (ffmpeg drawbox)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black@0.0:s=1080x1920,format=rgba",
         "-vf", f"drawbox={box}:color=white@1.0:replace=1", "-frames:v", "1", str(path)], check=True)
    return path


def _light(video: Path, x: int, y: int) -> float:
    """Medelljuset (0–255) i 16x16 px runt punkten i klippets första bild."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-frames:v", "1",
         "-vf", f"crop=16:16:{x - 8}:{y - 8},format=gray", "-f", "rawvideo", "-"],
        capture_output=True, check=True).stdout
    return sum(raw) / len(raw)


@pytest.fixture
def measured(monkeypatch, tmp_path) -> dict:
    """check mäter inte på riktigt: sparar vilken fil som mättes och ljuset i några punkter i den."""
    seen: dict = {"points": [], "light": {}}

    def measure(path: Path) -> dict:
        seen["path"] = Path(path)
        seen["light"] = {point: _light(path, *point) for point in seen["points"]}
        return GOOD

    monkeypatch.setattr(formatprov, "measure", measure)
    monkeypatch.setenv("KLIPP_ROOT", str(tmp_path))
    return seen


def _hidden_and_shown(seen: dict) -> tuple[list, list]:
    hidden = [point for point, light in seen["light"].items() if light < 30]
    shown = [point for point, light in seen["light"].items() if light > BLUE - 40]
    assert len(hidden) + len(shown) == len(seen["points"])
    return hidden, shown


@needs_ffmpeg
def test_check_hides_the_campaign_text_at_the_top_before_measuring(tmp_path, measured) -> None:
    """Kampanjens vita text ritas på safe_top (134 px) och hooken börjar 73 px under den (finish.py).
    Texten döljs på en kopia. Hookens och undertextens plats rörs inte, och inte originalet."""
    video = _plain_clip(tmp_path / "klipp.mp4")
    before = video.read_bytes()
    profile = Profile(name="prov", streamer="x", text="twitch.tv/x", text_required=True)
    measured["points"] = [(540, 160), (60, 160), (540, 100), (540, 225), (540, 1500)]
    result = formatprov.check(video, make_mall(), profile)
    assert _hidden_and_shown(measured) == ([(540, 160), (60, 160)], [(540, 100), (540, 225), (540, 1500)])
    assert measured["path"] != video and not measured["path"].exists()  # kopian raderas
    assert video.read_bytes() == before
    assert result["measures"] == GOOD


@needs_ffmpeg
def test_check_hides_the_campaign_text_at_the_bottom(tmp_path, measured) -> None:
    """Nere slutar texten vid safe_bottom: 1920 - 384 = 1536 px."""
    profile = Profile(name="prov", streamer="x", text="twitch.tv/x", text_position="bottom")
    measured["points"] = [(540, 1500), (540, 1440), (540, 1560), (540, 160)]
    formatprov.check(_plain_clip(tmp_path / "klipp.mp4"), make_mall(), profile)
    assert _hidden_and_shown(measured) == ([(540, 1500)], [(540, 1440), (540, 1560), (540, 160)])


@needs_ffmpeg
def test_check_hides_the_overlays_text_and_not_the_white_text_it_replaces(tmp_path, measured) -> None:
    """Med en overlay ritas inte den vita texten (finish.py): overlayen har redan kanalens text. Då döljs
    overlayens täckande del, här en remsa på rad 300–380 och kolumn 200–880."""
    _overlay(tmp_path / "overlays" / "prov.png", "x=200:y=300:w=680:h=80:t=fill")
    profile = Profile(name="prov", streamer="x", text="twitch.tv/x", overlay_file="overlays/prov.png")
    measured["points"] = [(540, 340), (230, 340), (100, 340), (540, 260), (540, 420), (540, 160)]
    formatprov.check(_plain_clip(tmp_path / "klipp.mp4"), make_mall(), profile)
    assert _hidden_and_shown(measured) == (
        [(540, 340), (230, 340)], [(100, 340), (540, 260), (540, 420), (540, 160)])


@needs_ffmpeg
@pytest.mark.parametrize("box", ["x=0:y=0:w=1080:h=1920:t=20", "x=0:y=0:w=1080:h=1:t=fill"],
                         ids=["en ram runt hela bilden", "en nästan tom overlay"])
def test_check_measures_the_clip_as_it_is_when_the_overlay_has_no_text_band(tmp_path, measured, box) -> None:
    """En ram runt hela bilden är inget textband: att dölja den skulle dölja hela klippet."""
    _overlay(tmp_path / "overlays" / "prov.png", box)
    video = _plain_clip(tmp_path / "klipp.mp4")
    formatprov.check(video, make_mall(), Profile(name="prov", streamer="x", overlay_file="overlays/prov.png"))
    assert measured["path"] == video


def test_check_measures_the_clip_as_it_is_without_campaign_text(video, measured) -> None:
    formatprov.check(video, make_mall(), Profile(name="prov", streamer="x"))
    assert measured["path"] == video
    formatprov.check(video, make_mall())
    assert measured["path"] == video


# ---------------------------------------------------------------- rutan bakom hooken
# Hooken som OCR läser den i _hook_clip: texten står på rad 240–290 och i mitten av bredden.
HOOK_EVENT = {"kind": "title", "start": 1.0, "end": 3.0, "text": "WAIT FOR IT",
              "box": {"x0": 0.30, "x1": 0.70, "y0": 0.12, "y1": 0.155, "h": 0.035}}


LOOSE_BOX, TIGHT_BOX = "x=240:y=200:w=600:h=130", "x=240:y=229:w=600:h=74"  # TIGHT_BOX: 1 px över HOOK_EVENT


def _hook_clip(path: Path, box: str | None = LOOSE_BOX, seconds: int = 4, shown: tuple[int, int] = (1, 3)) -> Path:
    """Mörkblå bild i 1080x1920 med WAIT FOR IT medan shown (från 1 till 3 s): svart text i en vit ruta box (som
    formatrender ritar hook.box), eller med box None vit text med svart kant. Före 1 s syns ingen text och ingen
    ruta."""
    shown = f"enable='between(t,{shown[0]},{shown[1]})'"
    text = f"drawtext=fontfile={HOOK_FONTS['sans']}:text='WAIT FOR IT':fontsize=64:x=(w-text_w)/2:y=240:{shown}"
    draws = ([f"drawbox={box}:color=white:t=fill:{shown}", f"{text}:fontcolor=black"] if box
             else [f"{text}:fontcolor=white:borderw=4:bordercolor=black"])
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-t", str(seconds), "-i", "color=c=0x1f3a5f:s=1080x1920:r=10",
         "-vf", ",".join(draws), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)],
        check=True)
    return path


@needs_ffmpeg
@pytest.mark.parametrize(("boxed", "box"), [(True, LOOSE_BOX), (True, TIGHT_BOX), (False, None)],
                         ids=["i en vit ruta", "i en vit ruta som knappt går utanför texten", "utan ruta"])
def test_measure_sees_whether_the_hook_stands_in_a_light_box(tmp_path, monkeypatch, boxed, box) -> None:
    """Rutan syns bara medan hooken syns (1–3 s). Bilden läses därför när hooken visas, inte i början.
    Granskningen 2026-11-30: formatrender ger rutan bara 18 px luft uppåt och nedåt, och OCR:s ruta kring texten
    kan gå nästan ut till den vita rutans kant. Rutan ska synas också då."""
    video = _hook_clip(tmp_path / "klipp.mp4", box)
    monkeypatch.setattr(subprocess, "run", fake_measure({**RAW, "text_events": [HOOK_EVENT]}))
    assert formatprov.measure(video)["hook_box"] is boxed


# Två rader mitt i en färgrik bild, som rubriken i D:s klipp 8, 12, 20 och 23 (matningar.json 2026-11-30).
# TIGHT_EVENT är OCR:s ruta som measure.py läste den i _tight_clip med tät ruta. Utan ruta läste den samma ruta.
TIGHT_EVENT = {"kind": "title", "start": 0.0, "end": 3.0, "text": "Millionaire breaks the iPhone of a fan",
               "box": {"x0": 0.2056, "x1": 0.7986, "y0": 0.4625, "y1": 0.5477, "h": 0.0383}}


def _tight_clip(path: Path, boxed: bool) -> Path:
    """5 s färgrik bild (testsrc) med två rader i mitten: svart text i en tät vit ruta per rad (8 px luft, som
    textrutan i appen) eller vit text med svart kant. Raderna är olika breda."""
    look = "fontcolor=black:box=1:boxcolor=white:boxborderw=8" if boxed else "fontcolor=white:borderw=4:bordercolor=black"
    draws = [f"drawtext=fontfile={HOOK_FONTS['sans']}:text='{line}':fontsize=60:x=(w-text_w)/2:y={900 + i * 90}:{look}"
             for i, line in enumerate(["Millionaire breaks", "the iPhone of a fan"])]
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-t", "5", "-i", "testsrc=size=1080x1920:rate=10",
         "-vf", ",".join(draws), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)],
        check=True)
    return path


@needs_ffmpeg
@pytest.mark.parametrize("boxed", [True, False], ids=["i en tät vit ruta per rad", "utan ruta"])
def test_a_tight_box_around_each_line_is_seen_inside_the_text(tmp_path, monkeypatch, boxed) -> None:
    """Granskningen 2026-11-30: hook_box missade en tät vit ruta i fyra av D:s klipp. OCR:s ruta är lika bred som
    den bredaste raden, så bredvid den smalare raden syns bilden. Inuti OCR:s ruta är det mest vitt."""
    video = _tight_clip(tmp_path / "klipp.mp4", boxed)
    monkeypatch.setattr(subprocess, "run", fake_measure({**RAW, "text_events": [TIGHT_EVENT]}))
    assert formatprov.measure(video)["hook_box"] is boxed


@needs_ffmpeg
def test_the_box_of_a_title_that_stands_still_is_seen_around_the_longest_caption(tmp_path, monkeypatch) -> None:
    """En rubrik som står still läses som undertext som hålls länge, och blir hooken (title_as_hook). Rutan
    letas då runt den bit undertext som syns längst. Utan rubrik och utan egen text finns ingen ruta att se."""
    video = _hook_clip(tmp_path / "klipp.mp4")
    title = {**HOOK_EVENT, "kind": "caption", "start": 0.0, "end": 4.0}
    short = {"kind": "caption", "start": 0.0, "end": 0.5, "text": "OKAY SO",
             "box": {"x0": 0.4, "x1": 0.6, "y0": 0.76, "y1": 0.80, "h": 0.04}}
    still = {"captions": {**RAW["text"]["captions"], "hold_median_s": 24.0}}
    monkeypatch.setattr(subprocess, "run", fake_measure({**RAW, "text": still, "text_events": [short, title]}))
    assert formatprov.measure(video)["hook_box"] is True
    monkeypatch.setattr(subprocess, "run", fake_measure({**RAW, "text_events": [short, title]}))
    assert formatprov.measure(video)["hook_box"] is None  # undertexten hålls 0,83 s: ingen rubrik


# ---------------------------------------------------------------- den riktiga measure.py
FONT = HOOK_FONTS["sans"]
SPOKEN = "OKAY SO WE GO IN THROUGH THE DOOR ON THE LEFT AND THEN UP THE STAIRS THE KEY SHOULD BE".split()
# Mätningen tar cirka en minut, och rapidocr hämtar sina modeller första gången. Körs med KLIPP_SLOW=1.
real_measure = pytest.mark.skipif(os.environ.get("KLIPP_SLOW") != "1", reason="kör med KLIPP_SLOW=1")


def _draw(line: str, size: int, y: int, shown: str = "") -> str:
    on = f":enable='{shown}'" if shown else ""
    return (f"drawtext=fontfile={FONT}:text='{line}':fontsize={size}:fontcolor=white:borderw=4:"
            f"bordercolor=black:x=(w-text_w)/2:y={y}{on}")


def _campaign_clip(path: Path, campaign_text: str, seconds: int = 8) -> Path:
    """Ett klipp utan ljud med texterna där finish.py ritar dem: kampanjens vita text på safe_top hela
    klippet, hooken WAIT FOR IT under den i 3 s och undertext med två ord i versaler nere. Ett hårt klipp
    i mitten."""
    top = int(1920 * 0.07)
    chunks = [" ".join(SPOKEN[i:i + 2]) for i in range(0, len(SPOKEN), 2)]
    step = seconds / len(chunks)
    draws = [_draw(campaign_text.replace(":", "\\:"), 46, top), _draw("WAIT FOR IT", 64, top + 73, "lt(t,3)")]
    draws += [_draw(chunk, 64, 1480, f"between(t,{i * step:.3f},{(i + 1) * step - 0.001:.3f})")
              for i, chunk in enumerate(chunks)]
    colours = [arg for colour in ("0x1f3a5f", "0x5f1f3a")
               for arg in ("-f", "lavfi", "-t", str(seconds / 2), "-i", f"color=c={colour}:s=1080x1920:r=30")]
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *colours,
         "-filter_complex", f"[0:v][1:v]concat=n=2:v=1:a=0,{','.join(draws)}",
         "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


@pytest.mark.slow
@real_measure
@needs_ffmpeg
def test_a_clip_with_the_campaigns_fixed_text_follows_the_mall_when_measured_for_real(
    tmp_path, monkeypatch
) -> None:
    """Granskningen 2026-11-29: kampanjens text mättes som undertext, och ett rätt renderat klipp fick 61.
    Samma klipp utan döljningen fick 50 här: texten och hooken lästes som en bit undertext uppe."""
    monkeypatch.setenv("KLIPP_ROOT", str(tmp_path))
    video = _campaign_clip(tmp_path / "klipp.mp4", "twitch.tv/skiimasktimmy")
    profile = Profile(name="prov", streamer="x", text="twitch.tv/skiimasktimmy", hook_text=True)
    result = formatprov.check(video, make_mall(length_s=(6, 10)), profile)
    measures = result["measures"]
    assert (measures["hook_seconds"], measures["hook_words"], measures["hook_position"]) == (3.0, 3, "top")
    assert measures["hook_box"] is False  # vit text med svart kant
    assert (measures["caption_words"], measures["caption_position"], measures["caption_caps"]) == (
        2.0, "bottom", True)
    assert result["parts"] == {"length": 0.0, "hook": 0.0, "captions": 0.0, "position": 0.0}
    assert result["score"] == 100


@pytest.mark.slow
@real_measure
@needs_ffmpeg
def test_a_title_in_a_white_box_is_seen_when_measured_for_real(tmp_path) -> None:
    """Som i rubrik-over-bilden: rubriken står kvar i en vit ruta hela klippet och läses som undertext som
    hålls länge, alltså som en rubrik som står still. Rutan letas runt texten som OCR läser, inte runt fasta
    mått. Ett klipp utan ruta mäts i testet ovan."""
    video = _hook_clip(tmp_path / "klipp.mp4", seconds=8, shown=(0, 8))
    mall = make_mall(length_s=(6, 10), hook={"seconds": 10, "max_words": 4, "box": True},
                     captions={"words_per_chunk": 0})
    result = formatprov.check(video, mall)
    measures = result["measures"]
    assert (measures["hook_words"], measures["hook_position"], measures["hook_box"]) == (3, "top", True)
    assert result["parts"]["hook"] == 0.0


def _stream(path: Path, seconds: int) -> Path:
    """Ett liggande råklipp (1280x720) med rörlig bild och ton, som en stream."""
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30", "-f", "lavfi",
         "-i", "sine=frequency=440:sample_rate=48000", "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast",
         "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path


@pytest.mark.slow
@real_measure
@needs_ffmpeg
@pytest.mark.parametrize(("name", "headline"), [
    ("rubrik-over-bilden", "He missed it"),  # ruta, ryms på en rad
    ("rubrik-over-bilden", "He did not see that coming"),  # ruta, två rader
    ("text-pa-bilden", "He missed it"),  # ingen ruta
])
def test_a_headline_rendered_by_formatrender_gets_the_malls_box(tmp_path, monkeypatch, name, headline) -> None:
    """Granskningen 2026-11-30: en rubrik i rubrik-over-bilden fick hook_box False. Rutan har bara 18 px luft
    uppåt och nedåt (formatrender.HOOK_BOX_PAD), så ramen ovanför texten låg på det svarta. Med två rader var
    ramen 54 % ljus i provet."""
    from campaign import formatmall, formatrender

    monkeypatch.setenv("KLIPP_ROOT", str(tmp_path))
    mall, profile = formatmall.load(name), Profile(name="prov", streamer="x")
    raw = _stream(tmp_path / "raw.mp4", int(mall.length_s[0]) + 2)
    video = formatrender.render(raw, tmp_path / "klipp.mp4", mall, words=[], payoff_s=None,
                                headline=headline, profile=profile)
    measures = formatprov.check(video, mall, profile)["measures"]
    assert (measures["hook_words"], measures["hook_box"]) == (len(headline.split()), mall.hook["box"])


def _spoken(seconds: int) -> list[dict]:
    """Ord som whisper ger dem, ett var 0,4 s genom hela klippet, ur SPOKEN."""
    return [{"start": round(0.2 + i * 0.4, 2), "end": round(0.5 + i * 0.4, 2), "word": SPOKEN[i % len(SPOKEN)].lower()}
            for i in range(int((seconds - 0.5) / 0.4))]


@pytest.mark.slow
@real_measure
@needs_ffmpeg
def test_a_title_that_stays_with_word_captions_rendered_by_formatrender_follows_its_mall(tmp_path, monkeypatch) -> None:
    """Granskningen 2026-11-30: ett klipp i rubrik-kvar-och-ordtext fick 70 mot sin mall och 88–90 mot två andra,
    med "Undertexten saknas". measure.py läste rubriken som står kvar som undertext och ordtexten som rubriker,
    och title_as_hook tog bort undertexten."""
    from campaign import formatmall, formatrender

    monkeypatch.setenv("KLIPP_ROOT", str(tmp_path))
    mall, profile = formatmall.load("rubrik-kvar-och-ordtext"), Profile(name="prov", streamer="x")
    seconds = int(mall.length_s[0]) + 2
    video = formatrender.render(_stream(tmp_path / "raw.mp4", seconds), tmp_path / "klipp.mp4", mall,
                                words=_spoken(seconds), payoff_s=None, headline="He did not see that coming",
                                profile=profile)
    own = formatprov.check(video, mall, profile)
    assert own["measures"]["caption_position"] == "bottom", own["notes"]
    assert own["score"] >= 80, own["notes"]
    others = [formatprov.distance(own["measures"], other, profile)["score"]
              for other in formatmall.all_malls() if other.name != mall.name]
    assert max(others) <= own["score"] - 10
