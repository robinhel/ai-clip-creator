"""Bakgrundsvideorna för delad skärm: biblioteket (bakgrunder) och filmerna som görs med kod (bakgrundsfilm)."""

from __future__ import annotations

import io
import os
import subprocess
from pathlib import Path

import pytest

from campaign import bakgrunder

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
    assert not (tmp_path / "ssd").exists()
