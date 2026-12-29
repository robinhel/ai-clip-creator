"""b-roll: bilder ur TJR:s egna videor som passar i ett montage (campaign/broll.py)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from campaign import broll
from campaign.brain import Brain
from campaign.budget import Budget
from campaign.config import Settings

from .conftest import FakeClient, needs_ffmpeg

VOD = "link_test"
COLORS = ["black", "white", "blue", "yellow"]  # fyra skott, 2 s vardera


def _video(settings: Settings) -> Path:
    """Fyra färgrutor som byts var 2:a sekund: scenbyten vid 2, 4 och 6 s."""
    mp4 = settings.work_dir / VOD / f"{VOD}.mp4"
    mp4.parent.mkdir(parents=True)
    args = ["ffmpeg", "-y", "-v", "error"]
    for color in COLORS:
        args += ["-f", "lavfi", "-i", f"color=c={color}:size=640x360:rate=24:d=2"]
    concat = "".join(f"[{i}:v]" for i in range(len(COLORS))) + f"concat=n={len(COLORS)}:v=1:a=0[v]"
    args += [
        "-filter_complex",
        concat,
        "-map",
        "[v]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(mp4),
    ]
    subprocess.run(args, check=True)
    return mp4


def _answer(talking: set[int] = frozenset()) -> dict:
    return {
        "tiles": [
            {"n": n, "score": 90 - n * 10, "label": f"bild {n}", "talking_to_camera": n in talking}
            for n in range(1, len(COLORS) + 1)
        ]
    }


def _brain(settings: Settings, budget: Budget, answer: dict) -> Brain:
    return Brain(settings, budget, client=FakeClient(answer))


@needs_ffmpeg
def test_scenbyten_ger_en_kandidat_mitt_i_varje_skott(settings, budget):
    _video(settings)
    brain = _brain(settings, budget, _answer())

    result = broll.find(VOD, brain=brain, settings=settings)

    assert sorted(item["t_s"] for item in result) == pytest.approx([1.0, 3.0, 5.0, 7.0], abs=0.3)
    assert all(item["dur_s"] == pytest.approx(2.0, abs=0.3) for item in result)


@needs_ffmpeg
def test_prat_i_kameran_kommer_inte_med(settings, budget):
    _video(settings)
    brain = _brain(settings, budget, _answer(talking={2}))

    result = broll.find(VOD, brain=brain, settings=settings)

    assert len(result) == 3
    assert "bild 2" not in {item["label"] for item in result}


@needs_ffmpeg
def test_resultatet_foljer_kontraktet_och_ar_sorterat(settings, budget):
    _video(settings)
    brain = _brain(settings, budget, _answer())

    result = broll.find(VOD, brain=brain, settings=settings)

    assert all(set(item) == {"vod_id", "t_s", "dur_s", "score", "label"} for item in result)
    assert all(item["vod_id"] == VOD and 0 <= item["score"] <= 100 for item in result)
    assert [item["score"] for item in result] == sorted(
        (item["score"] for item in result), reverse=True
    )
    saved = json.loads((settings.work_dir / VOD / "broll.json").read_text(encoding="utf-8"))
    assert saved == result


@needs_ffmpeg
def test_cache_lases_utan_avkodning_och_anrop_force_gor_om(settings, budget, monkeypatch):
    _video(settings)
    first = _brain(settings, budget, _answer())
    broll.find(VOD, brain=first, settings=settings)

    def no_decode(*args, **kwargs):
        raise AssertionError("avkodning trots cache")

    monkeypatch.setattr(broll, "_decode", no_decode)
    cached = _brain(settings, budget, _answer())
    again = broll.find(VOD, brain=cached, settings=settings)
    assert len(again) == 4
    assert cached._client.messages.calls == []

    monkeypatch.undo()
    monkeypatch.setenv("KLIPP_AI_ENGINE", "api")
    forced = _brain(settings, budget, _answer(talking={1}))
    assert len(broll.find(VOD, brain=forced, settings=settings, force=True)) == 3
    assert len(forced._client.messages.calls) == 1


@needs_ffmpeg
def test_anropet_gar_via_brain_med_bild_och_loggas_i_budgeten(settings, budget):
    _video(settings)
    brain = _brain(settings, budget, _answer())

    broll.find(VOD, brain=brain, settings=settings)

    call = brain._client.messages.calls[0]
    kinds = [block["type"] for block in call["messages"][0]["content"]]
    assert "image" in kinds
    assert call["model"] == settings.review_model
    assert budget.summary()["by_purpose"]["broll"]["calls"] == 1


def test_stort_ansikte_i_mitten_sanker_poangen():
    assert broll._face_penalty([(140, 60, 60, 80)], width=320, height=180) > broll._face_penalty(
        [(10, 10, 15, 15)], width=320, height=180
    )
    assert broll._face_penalty([], width=320, height=180) == 0


def test_lika_poang_sprids_over_hela_videon():
    """Fler kandidater än rutor och samma förpoäng: urvalet tar inte bara början av videon."""
    candidates = [broll._Candidate(t_s=float(t), dur_s=1.0) for t in range(1000)]
    candidates[999].prescore = 50  # sämre poäng kommer inte med före de bättre
    picked = broll._pick(candidates, 10)
    times = sorted(c.t_s for c in picked)
    assert len(picked) == 10
    assert times[0] < 100 and times[-1] > 800
    assert 999.0 not in times


# Fixrunda 1


def test_en_dalig_vod_id_vagras(settings, budget):
    with pytest.raises(ValueError):
        broll.find("../x", brain=_brain(settings, budget, _answer()), settings=settings)


def test_prompten_utesluter_spel_chatt_och_sponsorer():
    text = broll.SYSTEM.lower()
    for word in ("gambling", "casino", "chat", "donation", "sponsor", "logo"):
        assert word in text, word
    assert "unsafe" in broll.SCHEMA["properties"]["tiles"]["items"]["required"]


def test_osakra_rutor_slapps():
    picked = [broll._Candidate(t_s=1.0, dur_s=2.0), broll._Candidate(t_s=3.0, dur_s=2.0)]
    answer = {
        "tiles": [
            {"n": 1, "score": 90, "label": "kasino", "talking_to_camera": False, "unsafe": True},
            {"n": 2, "score": 80, "label": "bil", "talking_to_camera": False, "unsafe": False},
        ]
    }
    assert [r["label"] for r in broll._merge(VOD, picked, answer)] == ["bil"]


def test_max_tokens_ar_60_per_ruta(monkeypatch):
    monkeypatch.setattr(broll, "_sheets", lambda tiles: [b"jpg"])
    calls: list[dict] = []

    class Spy:
        def ask(self, **kwargs):
            calls.append(kwargs)
            return {"tiles": []}

    broll._ask(Spy(), "modell", [Path("a.jpg")] * 10)
    assert calls[0]["max_tokens"] == 60 * 10 + 200


def test_ett_tomt_svar_cachas_inte(settings, budget, monkeypatch):
    folder = settings.work_dir / VOD
    folder.mkdir(parents=True)
    monkeypatch.setattr(broll, "_decode", lambda mp4, tmp: ([], [Path("a.jpg")] * 4))
    monkeypatch.setattr(broll, "_faces_penalty", lambda frame, cascade: 0.0)
    monkeypatch.setattr(broll, "_ask", lambda brain, model, tiles: {"tiles": []})

    assert broll.find(VOD, brain=_brain(settings, budget, _answer()), settings=settings) == []
    assert not (folder / "broll.json").exists()


# Fixrunda 3


def _jpg(path: Path, bgr: tuple[int, int, int], noise: int = 0) -> Path:
    import cv2
    import numpy as np

    image = np.full((180, 320, 3), bgr, dtype=np.uint8)
    if noise:  # en person i rummet: lite annat i mitten
        image[60:120, 140:180] = (noise, noise, noise)
    cv2.imwrite(str(path), image)
    return path


def test_bilder_ur_samma_rum_som_poangen_slapps(tmp_path):
    """D2: en kandidat vars bild liknar poängens inspelning (talking head) räknas som prat i kameran."""
    talk = [broll._hist(_jpg(tmp_path / "talk.jpg", (40, 90, 160), noise=200))]
    same_room = broll._hist(_jpg(tmp_path / "same.jpg", (40, 90, 160), noise=120))
    car = broll._hist(_jpg(tmp_path / "car.jpg", (200, 200, 30)))
    assert broll._like_talk(same_room, talk)
    assert not broll._like_talk(car, talk)
    assert not broll._like_talk(car, [])


@needs_ffmpeg
def test_poangens_inspelning_slapps_fore_claude(settings, budget):
    """D2: med poanger.json i mappen kommer bilder som liknar poängens tid inte till Claude eller i listan."""
    _video(settings)
    (settings.work_dir / VOD / "poanger.json").write_text(
        json.dumps([{"vod_id": VOD, "start_s": 2.2, "end_s": 3.8, "text": "x"}]), encoding="utf-8"
    )
    brain = _brain(settings, budget, _answer())
    result = broll.find(VOD, brain=brain, settings=settings)
    times = sorted(item["t_s"] for item in result)
    assert len(times) == 3 and all(
        abs(t - 3.0) > 0.5 for t in times
    )  # den vita rutan (2-4 s) är borta


def test_prompten_raknar_varje_blick_in_i_kameran_som_prat():
    text = broll.SYSTEM.lower()
    assert "looks into the camera" in text and "talking_to_camera" in text


# Fixrunda 4


def test_talking_head_i_rummet_slapps_men_inte_bilder_i_bilen(tmp_path):
    """F4: stort ansikte i mitten och ett rum som liknar poängens (0.7-0.9) räknas som talking head.
    Ett ansikte i bilen eller ute, eller ett litet ansikte i rummet, får vara kvar."""
    talk = [broll._hist(_jpg(tmp_path / "talk.jpg", (40, 90, 160), noise=200))]
    import cv2
    import numpy as np

    close = np.full((180, 320, 3), (40, 90, 160), dtype=np.uint8)
    close[20:170, 80:240] = (120, 120, 120)  # närbild i samma rum: korrelation cirka 0.83
    cv2.imwrite(str(tmp_path / "close.jpg"), close)
    close_hist = broll._hist(tmp_path / "close.jpg")
    car = broll._hist(_jpg(tmp_path / "car.jpg", (200, 200, 30), noise=120))
    full = broll._face_penalty([(110, 10, 100, 160)], width=320, height=180)
    assert full >= broll.FULL_PENALTY
    assert not broll._like_talk(close_hist, talk)  # SAME_ROOM 0.9 är som förut
    assert broll._drop(close_hist, talk, full)
    assert not broll._drop(close_hist, talk, full / 2)
    assert not broll._drop(car, talk, full)
    assert broll._drop(broll._hist(_jpg(tmp_path / "same.jpg", (40, 90, 160), noise=120)), talk, 0)
