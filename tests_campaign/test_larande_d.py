"""Del D: nej-orsak. Robin trycker på en orsak efter Nej, den sparas i klipploggen och når Claudes val."""

from __future__ import annotations

import sqlite3

from campaign.cliplog import ClipLog
from campaign.memory import selection_memory

from .test_no_campaign import KEY, client, hidden  # noqa: F401  (fixtures)


def _clip(log: ClipLog, title: str = "Menu talk", status: str = "renderad") -> int:
    return log.add(
        vod_id="1",
        profile="skiimasktimmy",
        file=f"/x/{title}.mp4",
        title=title,
        caption="c",
        status=status,
    )


def test_an_old_log_gets_the_column_and_keeps_its_clips(tmp_path) -> None:
    path = tmp_path / "klipp.db"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE clips (id INTEGER PRIMARY KEY AUTOINCREMENT, vod_id TEXT, profile TEXT,
            start_s REAL, end_s REAL, title TEXT, format TEXT, signals TEXT, file TEXT, caption TEXT, status TEXT,
            problems TEXT, warnings TEXT, review TEXT, platform TEXT, url TEXT, views INTEGER, likes INTEGER,
            comments INTEGER, shares INTEGER, note TEXT, created TEXT, updated TEXT)""")
        db.execute(
            "INSERT INTO clips (vod_id, profile, title, status) VALUES ('1', 'skiimasktimmy', 'Old', 'nekad')"
        )
    clip = ClipLog(path).get(1)
    assert clip["title"] == "Old" and clip["status"] == "nekad"
    assert clip["reject_reason"] is None


def test_the_reason_is_saved_and_cleared_when_the_clip_leaves_rejected(tmp_path) -> None:
    log = ClipLog(tmp_path / "klipp.db")
    clip_id = _clip(log, status="nekad")
    log.update(clip_id, reject_reason="Slow start")
    assert log.get(clip_id)["reject_reason"] == "Slow start"
    log.update(
        clip_id, status="renderad"
    )  # Undo no: en gammal orsak följer inte med till nästa nej
    assert log.get(clip_id)["reject_reason"] is None


def test_the_api_saves_a_reason_after_no(client, hidden) -> None:  # noqa: F811
    log = ClipLog(hidden.data_dir / "klipp.db")
    clip_id = _clip(log)
    assert (
        client.patch(
            f"/campaign/clips/{clip_id}", json={"status": "nekad"}, headers=KEY
        ).status_code
        == 200
    )
    answer = client.patch(
        f"/campaign/clips/{clip_id}", json={"reject_reason": "No payoff"}, headers=KEY
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["reject_reason"] == "No payoff"
    other = client.patch(
        f"/campaign/clips/{clip_id}", json={"reject_reason": "Other: too quiet"}, headers=KEY
    )
    assert other.json()["reject_reason"] == "Other: too quiet"
    assert (
        client.patch(
            f"/campaign/clips/{clip_id}", json={"reject_reason": None}, headers=KEY
        ).status_code
        == 200
    )
    assert log.get(clip_id)["reject_reason"] is None


def test_no_and_the_reason_can_come_together(client, hidden) -> None:  # noqa: F811
    log = ClipLog(hidden.data_dir / "klipp.db")
    clip_id = _clip(log)
    body = {"status": "nekad", "reject_reason": "Too long"}
    assert client.patch(f"/campaign/clips/{clip_id}", json=body, headers=KEY).status_code == 200
    assert log.get(clip_id)["reject_reason"] == "Too long"


def test_only_the_six_reasons_and_a_short_text_are_accepted(client, hidden) -> None:  # noqa: F811
    log = ClipLog(hidden.data_dir / "klipp.db")
    clip_id = _clip(log, status="nekad")
    for bad in ("Boring", "No payoff: and more", "Other: " + "x" * 200, ""):
        answer = client.patch(
            f"/campaign/clips/{clip_id}", json={"reject_reason": bad}, headers=KEY
        )
        assert answer.status_code == 422, bad
    for good in (
        "Slow start",
        "No payoff",
        "Too long",
        "Bad picture",
        "Needs context",
        "Other",
        "Other: meh",
    ):
        assert (
            client.patch(
                f"/campaign/clips/{clip_id}", json={"reject_reason": good}, headers=KEY
            ).status_code
            == 200
        )
    assert log.get(clip_id)["reject_reason"] == "Other: meh"


def test_a_reason_needs_a_rejected_clip(client, hidden) -> None:  # noqa: F811
    log = ClipLog(hidden.data_dir / "klipp.db")
    clip_id = _clip(log)
    answer = client.patch(
        f"/campaign/clips/{clip_id}", json={"reject_reason": "Slow start"}, headers=KEY
    )
    assert answer.status_code == 400
    assert log.get(clip_id)["reject_reason"] is None


def test_claude_sees_the_reason_for_a_rejected_clip(tmp_path) -> None:
    log = ClipLog(tmp_path / "klipp.db")
    log.update(_clip(log, "Menu talk", "nekad"), reject_reason="Slow start")
    log.update(_clip(log, "Loading screen", "nekad"), reject_reason="Other: " + "y" * 100)
    _clip(log, "Quiet part", "nekad")  # utan orsak, som förut
    text = selection_memory(log, "skiimasktimmy")
    assert "'Menu talk' (slow start)" in text
    assert "'Quiet part'," in text or "'Quiet part'." in text
    assert "y" * 50 not in text  # fritexten hålls kort
    assert len(text) < 450


def test_a_reason_with_extra_spaces_and_line_breaks_is_joined_before_the_length_check() -> None:
    from campaign.cliplog import check_reject_reason

    note = "Other:  " + "a\n" * 50  # 100 tecken text med radbrytningar, 99 efter rensning
    assert check_reject_reason(note) == "Other: " + " ".join(["a"] * 50)
    assert check_reject_reason("  Slow   start ") == "Slow start"
