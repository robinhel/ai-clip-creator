"""libx264 använder högst 4 kärnor, så att datorn går att använda medan klippen görs."""

from __future__ import annotations

from pathlib import Path

from campaign import finish, formatprov


def _threads(cmd: list[str]) -> str | None:
    return cmd[cmd.index("-threads") + 1] if "-threads" in cmd else None


def test_finish_libx264_uses_at_most_4_threads() -> None:
    assert _threads(finish.ENCODER_ARGS["libx264"]) == "4"


def test_formatprov_hide_uses_at_most_4_threads(monkeypatch, tmp_path: Path) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(formatprov, "need", lambda name: name)
    monkeypatch.setattr(formatprov, "run", lambda cmd, *a, **k: seen.append(cmd))
    formatprov._hide(tmp_path / "v.mp4", [(0, 0, 10, 10)], tmp_path / "out.mp4")
    assert _threads(seen[0]) == "4"


def test_intermediate_libx264_uses_at_most_4_threads() -> None:
    assert _threads(finish.MELLANFIL_ARGS["libx264"]) == "4"
