"""Punkt 6: mellanfilen (råklippet som finish, redigeraren och versionerna kodar om) kodas nästan förlustfritt,
med kodaren i KLIPP_ENCODER. Påhittad ffmpeg: inga riktiga kodningar."""

from __future__ import annotations

from pathlib import Path

import pytest

from campaign import editor, finish, formatjobb, pipeline
from campaign.cliplog import ClipLog
from campaign.finish import MELLANFIL_ARGS, mellanfil_args
from campaign.profile import load_profile

from .test_bildlage import blizzard  # noqa: F401  (fixture)
from .test_natt_korning import FakePicker, _make, _no, _yes, vod  # noqa: F401  (fixture)


def _video_args(cmd: list[str]) -> list[str]:
    start = cmd.index("-c:v")
    return cmd[start:cmd.index("-c:a")]


def test_every_encoder_has_an_intermediate_row_and_an_unknown_one_gives_libx264() -> None:
    assert MELLANFIL_ARGS.keys() == finish.ENCODER_ARGS.keys()
    assert mellanfil_args("h264_videotoolbox") == MELLANFIL_ARGS["h264_videotoolbox"]
    assert mellanfil_args("okänd") == MELLANFIL_ARGS["libx264"]


def test_the_intermediate_keeps_more_quality_than_the_final_clip() -> None:
    crf = MELLANFIL_ARGS["libx264"][MELLANFIL_ARGS["libx264"].index("-crf") + 1]
    final = finish.ENCODER_ARGS["libx264"][finish.ENCODER_ARGS["libx264"].index("-crf") + 1]
    assert int(crf) < int(final)


@pytest.mark.parametrize("encoder", ["libx264", "h264_videotoolbox", "h264_nvenc"])
def test_trim_codes_the_intermediate_with_the_chosen_encoder(monkeypatch, tmp_path: Path, encoder) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(editor, "need", lambda name: name)
    monkeypatch.setattr(editor, "run", lambda cmd, *a, **k: seen.append(cmd))
    editor._trim(tmp_path / "a.mp4", tmp_path / "b.mp4", 1.0, 5.0, encoder)
    assert _video_args(seen[0]) == MELLANFIL_ARGS[encoder]


@pytest.mark.parametrize("encoder", ["libx264", "h264_videotoolbox"])
def test_the_viral_formats_cut_the_intermediate_with_the_chosen_encoder(monkeypatch, tmp_path: Path,
                                                                         encoder) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(formatjobb, "need", lambda name: name)
    monkeypatch.setattr(formatjobb, "run", lambda cmd, *a, **k: seen.append(cmd))
    formatjobb._cut_raw(tmp_path / "vod.mp4", (10.0, 30.0), tmp_path / "raw.mp4", encoder)
    assert _video_args(seen[0]) == MELLANFIL_ARGS[encoder]


def test_the_run_gives_clipsmith_the_intermediate_rows_of_the_chosen_encoder(settings, vod) -> None:  # noqa: F811
    settings.encoder = "h264_videotoolbox"
    vod.picker = FakePicker([_yes("clutch"), _no()])
    _make(settings, vod)
    assert vod.cut_cfg.reframe.video_args == MELLANFIL_ARGS["h264_videotoolbox"]


def test_cut_picks_without_encoder_gives_the_libx264_intermediate(monkeypatch, tmp_path: Path) -> None:
    from clipsmith.config.models import AppConfig

    seen = {}
    monkeypatch.setattr(pipeline, "cut_all_clips", lambda mp4, t, picks, out, cfg: seen.update(cfg=cfg) or [])
    pipeline.cut_picks(tmp_path / "v.mp4", None, [], tmp_path, AppConfig())
    assert seen["cfg"].reframe.video_args == MELLANFIL_ARGS["libx264"]


class _Stop(Exception):
    pass


def test_reframe_clip_cuts_the_new_raw_clip_with_the_chosen_encoder(settings, blizzard, monkeypatch) -> None:  # noqa: F811
    settings.encoder = "h264_videotoolbox"
    (settings.work_dir / "vid").mkdir(parents=True)
    (settings.work_dir / "vid" / "vid.mp4").touch()
    raw = settings.out_dir / "vid" / "run_1" / "clip_01_x.mp4"
    raw.parent.mkdir(parents=True)
    raw.touch()
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(vod_id="vid", profile="blizzard_nordics", file=str(raw.parent / "klara" / raw.name),
                      title="T", caption="c", start_s=2.0, end_s=14.0, status="renderad")
    seen = {}

    def build(video, start, end, ass, reframe, out):
        seen["reframe"] = reframe
        raise _Stop

    monkeypatch.setattr(editor, "probe", lambda path: {"duration": 12.0})
    monkeypatch.setattr(editor, "_build_ffmpeg_cmd", build)
    with pytest.raises(_Stop):
        editor.reframe_clip(log.get(clip_id), blizzard, settings, log)
    assert seen["reframe"].video_args == MELLANFIL_ARGS["h264_videotoolbox"]
    assert seen["reframe"].mode == "zoom"  # kampanjens bildläge är kvar


def _cut_cfg_spy(monkeypatch) -> dict:
    """clipsmith_config ger standardconfigen, och cut_all_clips sparar configen och stoppar körningen."""
    from clipsmith.config.models import AppConfig

    seen: dict = {}

    def cut_all(mp4, transcript, picks, out, cfg):
        seen["cfg"] = cfg
        raise _Stop

    monkeypatch.setattr(pipeline, "clipsmith_config", lambda profile, settings: AppConfig())
    monkeypatch.setattr(pipeline, "cut_all_clips", cut_all)
    return seen


def test_the_chat_cuts_the_intermediate_with_the_chosen_encoder(settings, monkeypatch) -> None:
    from campaign import chat

    settings.encoder = "h264_videotoolbox"
    (settings.work_dir / "vid").mkdir(parents=True)
    (settings.work_dir / "vid" / "vid.mp4").touch()
    seen = _cut_cfg_spy(monkeypatch)
    monkeypatch.setattr(chat, "_transcript", lambda settings, vod_id: None)
    monkeypatch.setattr(chat, "_emit", lambda *a, **k: None)
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    hits = [{"start_s": 2.0, "end_s": 14.0, "title": "T", "reason": "r", "grade": 8}]
    with pytest.raises(_Stop):
        chat._clip_vod(None, 1, "vid", hits, None, profile, settings, None)
    assert seen["cfg"].reframe.video_args == MELLANFIL_ARGS["h264_videotoolbox"]


def test_efterlikna_cuts_the_intermediate_with_the_chosen_encoder(settings, monkeypatch) -> None:
    from campaign import efterlikna

    settings.encoder = "h264_videotoolbox"
    (settings.work_dir / "vid").mkdir(parents=True)
    (settings.work_dir / "vid" / "vid.mp4").touch()
    (settings.work_dir / "vid" / "transcript.json").write_text("{}", encoding="utf-8")
    seen = _cut_cfg_spy(monkeypatch)
    monkeypatch.setattr(efterlikna.Transcript, "from_json", staticmethod(lambda text: None))
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    with pytest.raises(_Stop):
        efterlikna._default_cut("vid", profile, settings)([], settings.out_dir)
    assert seen["cfg"].reframe.video_args == MELLANFIL_ARGS["h264_videotoolbox"]


@pytest.mark.parametrize("encoder", ["libx264", "h264_videotoolbox"])
def test_a_version_cuts_the_raw_clip_as_an_intermediate_with_the_chosen_encoder(monkeypatch, tmp_path: Path,
                                                                                encoder) -> None:
    from types import SimpleNamespace

    from campaign import drafts

    seen: list[list[str]] = []
    monkeypatch.setattr(drafts, "need", lambda name: name)
    monkeypatch.setattr(drafts, "run", lambda cmd, *a, **k: seen.append(cmd))
    plan = SimpleNamespace(start=1.0, raw_length=10.0, choices=SimpleNamespace(end_s=11.0, framing="fit"),
                           settings=SimpleNamespace(encoder=encoder))
    drafts.make_raw(tmp_path / "a.mp4", tmp_path / "b.mp4", plan)
    assert _video_args(seen[0]) == MELLANFIL_ARGS[encoder]
