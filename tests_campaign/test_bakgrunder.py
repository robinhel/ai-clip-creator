"""Bakgrundsvideorna för delad skärm: biblioteket (bakgrunder) och filmerna som följer med appen (bakgrundsfilm)."""

from __future__ import annotations

import io
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest

from campaign import bakgrunder, bakgrundsfilm, cli
from campaign.media import probe

from .conftest import needs_ffmpeg

pytestmark = needs_ffmpeg


def make_video(path: Path, seconds: float = 0.4) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s=64x64:r=10:d={seconds}"]
        + ["-threads", "4", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )
    return path


@pytest.fixture
def library(tmp_path: Path) -> Path:
    """Roten till en app med två filmer, a och b, i biblioteket."""
    for name in ("b_film.mp4", "a-film.mp4"):
        make_video(tmp_path / "bakgrunder" / name)
    return tmp_path


def test_folder_is_beside_the_folder_work_points_to(tmp_path: Path) -> None:
    real = tmp_path / "ssd" / "work"
    real.mkdir(parents=True)
    app = tmp_path / "app"
    app.mkdir()
    (app / "work").symlink_to(real)
    assert bakgrunder.folder(app) == (tmp_path / "ssd" / "bakgrunder").resolve()


def test_a_file_dropped_in_the_folder_is_listed_and_broken_files_are_not(library: Path) -> None:
    base = bakgrunder.folder(library)
    make_video(base / "Min film åäö.mov")
    (base / "trasig.mp4").write_bytes(b"inte en video")
    (base / "text.txt").write_text("hej")
    (base / ".dold.mp4").write_bytes(b"")
    found = bakgrunder.listing(library)
    assert [f["file"] for f in found] == ["Min film åäö.mov", "a-film.mp4", "b_film.mp4"]
    assert found[1] == {
        "file": "a-film.mp4",
        "title": "a film",
        "duration_s": 0.4,
        "url": "/campaign/backgrounds/a-film.mp4/file",
    }
    assert found[0]["url"].isascii() and " " not in found[0]["url"]


def test_path_never_leaves_the_folder(library: Path) -> None:
    make_video(library / "utanfor.mp4")
    (bakgrunder.folder(library) / "lank.mp4").symlink_to(library / "utanfor.mp4")
    assert bakgrunder.path(library, "a-film.mp4") is not None
    for name in (
        "../utanfor.mp4",
        "lank.mp4",
        "finns-inte.mp4",
        "a\x00.mp4",
        "",
        str(library / "utanfor.mp4"),
    ):
        assert bakgrunder.path(library, name) is None


def test_resolve_takes_the_file_or_the_first_that_can_be_read(library: Path) -> None:
    base = bakgrunder.folder(library)
    (base / "0-trasig.mp4").write_bytes(b"x")
    assert bakgrunder.resolve(library, "b_film.mp4").name == "b_film.mp4"
    for name in (None, "borta.mp4", "0-trasig.mp4"):
        assert bakgrunder.resolve(library, name).name == "a-film.mp4"


def test_an_empty_library_has_a_clear_error(tmp_path: Path) -> None:
    assert bakgrunder.listing(tmp_path) == []
    assert bakgrunder.next_file(tmp_path) is None
    with pytest.raises(
        ValueError, match="There are no background videos.*python -m campaign backgrounds"
    ):
        bakgrunder.resolve(tmp_path, None)


def test_next_file_takes_turns_and_survives_a_broken_state_file(library: Path) -> None:
    assert [bakgrunder.next_file(library) for _ in range(3)] == [
        "a-film.mp4",
        "b_film.mp4",
        "a-film.mp4",
    ]
    state = library / "klippdata" / "senaste_bakgrund.json"
    state.write_text("{trasig")
    assert bakgrunder.next_file(library) == "a-film.mp4"
    (bakgrunder.folder(library) / "a-film.mp4").unlink()  # den senaste är borttagen
    assert bakgrunder.next_file(library) == "b_film.mp4"


def test_save_keeps_the_old_file_and_refuses_what_is_not_a_video(
    library: Path, monkeypatch
) -> None:
    data = (bakgrunder.folder(library) / "a-film.mp4").read_bytes()
    saved = bakgrunder.save(library, io.BytesIO(data), "../../a-film.mp4")
    assert saved["file"] == "a-film-2.mp4" and saved in bakgrunder.listing(library)
    before = sorted(os.listdir(bakgrunder.folder(library)))
    with pytest.raises(ValueError, match="not supported"):
        bakgrunder.save(library, io.BytesIO(data), "bild.png")
    with pytest.raises(ValueError, match="can be read"):
        bakgrunder.save(library, io.BytesIO(b"x"), "film.mp4")
    monkeypatch.setattr(bakgrunder, "MAX_BYTES", 10)
    with pytest.raises(ValueError, match="larger than"):
        bakgrunder.save(library, io.BytesIO(data), "film.mp4")
    assert sorted(os.listdir(bakgrunder.folder(library))) == before


def test_save_does_not_make_the_ssd_folder_when_the_ssd_is_missing(tmp_path: Path) -> None:
    app = tmp_path / "app"
    app.mkdir()
    (app / "work").symlink_to(tmp_path / "ssd" / "work")
    with pytest.raises(ValueError, match="SSD"):
        bakgrunder.save(app, io.BytesIO(b"x"), "film.mp4")
    for name in (None, "a.mp4"):
        with pytest.raises(bakgrunder.NoBackground, match="Connect the SSD"):
            bakgrunder.resolve(app, name)
    assert not (tmp_path / "ssd").exists()


# ---------- filmerna som görs med kod ----------


def test_balls_multiply_to_the_cap_and_stay_smooth_inside_the_box() -> None:
    dt = 1 / bakgrundsfilm.FPS
    for seed in (1, 2, 3):
        balls = bakgrundsfilm.Balls(np.random.default_rng(seed))
        counts = []
        for _ in range(int(17 * bakgrundsfilm.FPS)):
            before = balls.pos.copy()
            balls.step(dt)
            counts.append(len(balls.pos))
            moved = np.linalg.norm(balls.pos[: len(before)] - before, axis=1)
            assert moved.max() < balls.SPEED * dt * 2.5  # inget hopp
            radius = balls.radii()[:, None]
            assert (balls.pos - radius >= balls.LOW - 0.01).all()
            assert (balls.pos + radius <= balls.HIGH + 0.01).all()
        assert counts[0] == 1 and counts == sorted(counts)
        assert counts[5 * bakgrundsfilm.FPS] >= 4  # tillväxten syns tidigt
        assert counts[10 * bakgrundsfilm.FPS] < balls.CAP  # och varar
        assert balls.CAP * 0.6 < counts[-1] <= balls.CAP


def test_no_ball_gets_stuck() -> None:
    balls = bakgrundsfilm.Balls(np.random.default_rng(4))
    for _ in range(16 * bakgrundsfilm.FPS):
        balls.step(1 / bakgrundsfilm.FPS)
    speed = np.linalg.norm(balls.vel, axis=1)
    assert speed.min() > balls.SPEED * 0.3 and speed.max() < balls.SPEED * 2


@pytest.fixture(scope="module", params=[(1, 0), (1, 1), (2, 0), (2, 1)])
def lap(request) -> list[bakgrundsfilm.Rings]:
    """Varven i rings-1 och rings-2, en Rings per bildruta."""
    return bakgrundsfilm.ring_lap(*request.param)


def test_the_ball_only_leaves_a_ring_through_its_opening(lap) -> None:
    for before, now in zip(lap, lap[1:], strict=False):
        assert now.broken - before.broken in (0, 1)
        if before.broken == now.COUNT:
            continue
        i = before.broken
        out = np.hypot(*now.pos) + now.BALL > now.inner[i] + 0.01
        assert out == (now.broken > i)
        if out:
            ball = np.arctan2(now.pos[1], now.pos[0])
            off = (ball - now.angle[i] + np.pi) % (2 * np.pi) - np.pi
            half = np.arcsin(now.BALL / np.hypot(*now.pos))
            assert abs(off) + half < now.gap[i] / 2 + 0.05  # hela bollen är i öppningen


def test_every_ring_breaks_in_the_lap_without_dead_time(lap) -> None:
    fps = bakgrundsfilm.FPS
    assert len(lap) == bakgrundsfilm.LAP_S * fps
    breaks = [next(n for n, w in enumerate(lap) if w.broken > i) for i in range(lap[0].COUNT)]
    built = len(lap) - bakgrundsfilm.BUILD_S * fps  # då börjar nästa varvs ringar synas
    assert np.diff([0, *breaks, built]).max() <= 4 * fps
    assert breaks[-1] > 0.85 * len(lap)  # ute först sent
    assert (
        np.abs(lap[-1].pos).max() > bakgrundsfilm.W / 2 + lap[0].BALL
    )  # och borta när det börjar om


def test_the_ball_moves_evenly_and_never_stops(lap) -> None:
    steps = [np.hypot(*(b.pos - a.pos)) for a, b in zip(lap, lap[1:], strict=False)]
    assert max(steps) < 40
    five = np.convolve(steps, np.ones(5), "valid")  # i en studs kan en enda bildruta vara kort
    assert five.min() > 30


def test_the_rings_film_starts_over_without_a_jump() -> None:
    seconds = bakgrundsfilm.LAP_S
    film = bakgrundsfilm.rings(bakgrundsfilm.RING_PALETTES[0], 1, seconds, width=216)
    frames = [frame.astype(int) for frame in film]
    seam = np.abs(frames[-1] - frames[0]).mean()
    usual = [np.abs(a - b).mean() for a, b in zip(frames[:60], frames[1:61], strict=True)]
    assert seam < 1.5 * max(usual)
    assert np.abs(frames[0] - frames[450]).mean() > 5 * seam


def test_pendulum_film_starts_over_without_a_jump() -> None:
    ends = [bakgrundsfilm.pendulum_offsets(t, 60.0) for t in (0.0, 60.0)]
    assert np.allclose(*ends)
    assert not np.allclose(ends[0], bakgrundsfilm.pendulum_offsets(20.5, 60.0))


@pytest.mark.parametrize("kind", ["balls", "rings", "pendulums"])
def test_the_same_seed_gives_the_same_pictures(kind: str) -> None:
    draw = getattr(bakgrundsfilm, kind)
    films = [list(draw(bakgrundsfilm.PALETTES[0], 7, seconds=1.0, width=216)) for _ in range(2)]
    assert len(films[0]) == bakgrundsfilm.FPS and films[0][0].shape == (192, 216, 3)
    assert all(np.array_equal(a, b) for a, b in zip(*films, strict=True))
    assert not np.array_equal(films[0][0], films[0][-1])


def test_make_missing_makes_the_silent_films_and_leaves_what_is_there(tmp_path: Path) -> None:
    base = tmp_path / "bakgrunder"
    base.mkdir()
    (base / "rings-1.mp4").write_bytes(b"Robins egen fil")
    made = bakgrundsfilm.make_missing(tmp_path, seconds=0.5, width=216)
    assert len(made) == 6 and len(bakgrundsfilm.FILMS) == 6  # fem ritade och bilen
    assert (base / "rings-1.mp4").read_bytes() == b"Robins egen fil"
    assert sorted(os.listdir(base)) == sorted([*bakgrundsfilm.FILMS, "car-1.mp4"])
    info = probe(made[0])
    assert (info["width"], info["height"], info["fps"], info["has_audio"]) == (
        216,
        192,
        30.0,
        False,
    )
    assert info["duration"] == pytest.approx(0.5, abs=0.02)
    assert bakgrundsfilm.make_missing(tmp_path, seconds=0.5, width=216) == []


def test_make_missing_adds_the_car_and_leaves_a_car_that_is_there(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(bakgrundsfilm, "FILMS", {})
    car = tmp_path / "bakgrunder" / "car-1.mp4"
    assert bakgrundsfilm.make_missing(tmp_path) == [car]
    info = probe(car)
    assert (info["width"], info["height"], info["has_audio"]) == (1080, 960, False)
    assert info["duration"] == pytest.approx(10, abs=0.02)
    assert [f["file"] for f in bakgrunder.listing(tmp_path)] == ["car-1.mp4"]
    car.write_bytes(b"Robins egen fil")
    assert bakgrundsfilm.make_missing(tmp_path) == []
    assert car.read_bytes() == b"Robins egen fil"


def test_an_interrupted_copy_leaves_no_file(tmp_path: Path, monkeypatch) -> None:
    def half(_source, target):
        Path(target).write_bytes(b"halv")
        raise OSError("disken är full")

    monkeypatch.setattr(bakgrundsfilm, "FILMS", {})
    monkeypatch.setattr("shutil.copyfile", half)
    with pytest.raises(OSError, match="disken är full"):
        bakgrundsfilm.make_missing(tmp_path)
    assert os.listdir(tmp_path / "bakgrunder") == []


def test_a_failed_film_leaves_no_file(tmp_path: Path) -> None:
    def broken():
        yield np.zeros((192, 216, 3), np.uint8)
        raise RuntimeError("trasig ritning")

    with pytest.raises(RuntimeError, match="trasig ritning"):
        bakgrundsfilm.write_film(tmp_path / "film.mp4", broken(), 216)
    assert os.listdir(tmp_path) == []


def test_the_command_makes_the_films(tmp_path: Path, settings, monkeypatch, capsys) -> None:
    seen = []
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(bakgrundsfilm, "make_missing", lambda root: seen.append(root) or [])
    assert cli.main(["backgrounds"]) == 0
    assert seen == [settings.root]
    assert str(bakgrunder.folder(settings.root)) in capsys.readouterr().out
