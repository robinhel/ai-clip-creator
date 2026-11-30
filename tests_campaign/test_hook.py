"""Hook-text: klippets titel överst hela klippet, när kampanjen inte kräver egen text."""

from __future__ import annotations

import pytest

from campaign import editor, finish
from campaign.finish import build_filter, finish_clip, top_text_end
from campaign.media import probe
from campaign.profile import load_profile

from .conftest import PAKET, make_clip, needs_ffmpeg
from .test_editor import setup  # noqa: F401  (fixture)


@pytest.fixture
def blizzard(settings):
    import shutil

    shutil.copy(PAKET / "profiles" / "blizzard_nordics.yaml", settings.profiles_dir)
    return load_profile("blizzard_nordics", settings.profiles_dir)


def test_hook_is_on_when_no_text_is_required_and_off_otherwise(settings, blizzard) -> None:
    assert blizzard.hook_text is True
    assert load_profile("skiimasktimmy", settings.profiles_dir).hook_text is False


def test_the_profile_can_turn_the_hook_off(settings, blizzard) -> None:
    path = settings.profiles_dir / "blizzard_nordics.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "on_screen_text:\n", "on_screen_text:\n  hook_text: false\n"
        ),
        encoding="utf-8",
    )
    assert load_profile("blizzard_nordics", settings.profiles_dir).hook_text is False


def test_hook_is_drawn_the_whole_clip(blizzard) -> None:
    graph = build_filter(
        blizzard, has_overlay=False, has_audio=True, font=None, title="Huge clutch"
    )
    assert "drawtext" in graph and "enable=" not in graph
    assert "Huge clutch" in graph


def test_no_title_or_no_hook_gives_no_drawtext(settings, blizzard) -> None:
    assert "drawtext" not in build_filter(
        blizzard, has_overlay=False, has_audio=True, font=None, title=""
    )
    timmy = load_profile("skiimasktimmy", settings.profiles_dir)
    with_title = build_filter(
        timmy, has_overlay=True, has_audio=True, font=None, title="Huge clutch"
    )
    assert with_title == build_filter(timmy, has_overlay=True, has_audio=True, font=None)


def test_a_long_title_is_split_into_lines(blizzard) -> None:
    graph = build_filter(
        blizzard,
        has_overlay=False,
        has_audio=False,
        font=None,
        title="This boss fight went completely sideways for everyone",
    )
    assert graph.count("drawtext") >= 2


@needs_ffmpeg
def test_special_characters_render(tmp_path, blizzard, monkeypatch) -> None:
    monkeypatch.setitem(finish.ENCODER_ARGS, "libx264", ["-c:v", "libx264", "-preset", "ultrafast"])
    src = make_clip(tmp_path / "clip_01.mp4", seconds=4)
    out = tmp_path / "klara" / "clip_01.mp4"
    manifest = finish_clip(src, out, blizzard, tmp_path, title="He's back: 100% [live], wow; \\o/")
    assert manifest["hook_text"] == "He's back: 100% [live], wow; \\o/"
    assert probe(out)["duration"] > 3


@needs_ffmpeg
def test_new_title_renders_the_hook_again(setup, settings, monkeypatch) -> None:  # noqa: F811
    client, _log, clip_id = setup
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "on_screen_text:\n", "on_screen_text:\n  hook_text: true\n"
        ),
        encoding="utf-8",
    )
    titles = []
    real = editor.finish_clip

    def spy(*args, **kwargs):
        titles.append(kwargs.get("title"))
        return real(*args, **kwargs)

    monkeypatch.setattr(editor, "finish_clip", spy)
    response = client.post(f"/campaign/clips/{clip_id}/edit", json={"title": "Huge clutch"})
    assert response.status_code == 200, response.text
    assert titles == ["Huge clutch"]


@needs_ffmpeg
def test_finish_vod_sends_the_pick_title(setup, settings, monkeypatch) -> None:  # noqa: F811
    from campaign import workflow

    _client, log, clip_id = setup
    titles = []
    real = workflow.finish_clip

    def spy(*args, **kwargs):
        titles.append(kwargs.get("title"))
        return real(*args, **kwargs)

    monkeypatch.setattr(workflow, "finish_clip", spy)
    log.update(clip_id, status="underkand")
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    workflow.finish_vod("123", profile, settings, log, game="Bodycam", review=False)
    assert titles == ["No way"]


def test_control_characters_in_the_title_become_spaces(blizzard) -> None:
    graph = build_filter(
        blizzard, has_overlay=False, has_audio=False, font=None, title="Huge\x00clutch\nnow"
    )
    assert "\x00" not in graph and "\n" not in graph
    assert "Huge clutch now" in graph


@needs_ffmpeg
def test_no_hook_from_the_file_name_when_there_is_no_title(setup, settings, monkeypatch) -> None:  # noqa: F811
    from campaign import workflow

    _client, log, clip_id = setup
    titles = []
    real = workflow.finish_clip

    def spy(*args, **kwargs):
        titles.append(kwargs.get("title"))
        return real(*args, **kwargs)

    monkeypatch.setattr(workflow, "finish_clip", spy)
    monkeypatch.setattr(workflow, "load_picks", lambda path: [{}])
    log.update(clip_id, status="underkand")
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    workflow.finish_vod("123", profile, settings, log, game="Bodycam", review=False)
    assert titles == [""]


@needs_ffmpeg
def test_no_hook_from_the_signals_placeholder_title(setup, settings, monkeypatch) -> None:  # noqa: F811
    from campaign import workflow

    _client, log, clip_id = setup
    titles = []
    real = workflow.finish_clip
    monkeypatch.setattr(workflow, "finish_clip", lambda *a, **k: titles.append(k.get("title")) or real(*a, **k))
    monkeypatch.setattr(workflow, "load_picks", lambda path: [{"title": "Moment 0:01:40"}])
    log.update(clip_id, status="underkand")
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    workflow.finish_vod("123", profile, settings, log, game="Bodycam", review=False)
    assert titles == [""]


def test_a_title_of_only_control_characters_gives_no_hook(blizzard) -> None:
    graph = build_filter(blizzard, has_overlay=False, has_audio=False, font=None, title="\x00\n")
    assert "withhook" not in graph and "drawtext" not in graph


@needs_ffmpeg
def test_no_hook_from_the_file_name_when_the_clip_is_edited_in_the_app(
    setup,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    from campaign import workflow

    _client, log, clip_id = setup
    titles = []
    real = workflow.finish_clip

    def spy(*args, **kwargs):
        titles.append(kwargs.get("title"))
        return real(*args, **kwargs)

    monkeypatch.setattr(workflow, "finish_clip", spy)
    monkeypatch.setattr(workflow, "load_picks", lambda path: [{}])
    monkeypatch.setattr(workflow, "edit_meta", lambda raw: {"edited": True})
    log.update(
        clip_id, status="underkand", title="No way"
    )  # filnamnsreserven för clip_01_no_way.mp4
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    workflow.finish_vod("123", profile, settings, log, game="Bodycam", review=False)
    assert titles == [""]


# Emoji i rubriken: högst två, ritade i färg som en PNG (movie + overlay). Rader utan emoji ritas som förut.
# Filtren nedan är tagna ur den gamla koden (före emoji), med fontmappen som FONTS.
_BAR = "[0:v]setsar=1[base];[base]drawbox=x=0:y=216:w=iw:h={h}:color=black:t=fill[hookbar];"
_LINE = "drawtext=fontfile='FONTS/Montserrat-ExtraBold.ttf':expansion=none:text={text}:x=(w-text_w)/2:y={y}:fontsize=64:"
_END = "[withhook];[withhook]format=yuv420p[vout];[0:a]loudnorm=I=-14.0:TP=-1.5:LRA=11[aout]"
_BORDER = ":borderw=5:bordercolor=black@0.9:enable='lt(t,3)'"
_LONG = "This boss fight went completely sideways for everyone, ok?"
OLD_FILTERS = [
    ("", "Bro really did that",
     _BAR.format(h=104) + "[hookbar]" + _LINE.format(text="Bro really did that", y=240) + "fontcolor=white" + _END),
    ("", _LONG,
     _BAR.format(h=264) + "[hookbar]" + _LINE.format(text="This boss fight went", y=240) + "fontcolor=white[hook0];"
     "[hook0]" + _LINE.format(text="completely sideways for", y=320) + "fontcolor=white[hook1];"
     "[hook1]" + _LINE.format(text="everyone\\, ok?", y=400) + "fontcolor=white" + _END),
    ("stacked", "Bro really did that",
     "[0:v]setsar=1[base];[base]" + _LINE.format(text="Bro really did that", y=240) + "fontcolor=white" + _BORDER
     + _END),
    ("stacked", _LONG,
     "[0:v]setsar=1[base];[base]" + _LINE.format(text="This boss fight went", y=240) + "fontcolor=white" + _BORDER
     + "[hook0];[hook0]" + _LINE.format(text="completely sideways for", y=320) + "fontcolor=white" + _BORDER
     + "[hook1];[hook1]" + _LINE.format(text="everyone\\, ok?", y=400) + "fontcolor=white" + _BORDER + _END),
    ("zoom", "Bro really did that",
     "[0:v]setsar=1[base];[base]" + _LINE.format(text="Bro really did that", y=328) + "fontcolor=white" + _END),
    ("zoom", _LONG,
     "[0:v]setsar=1[base];[base]" + _LINE.format(text="This boss fight went", y=248) + "fontcolor=white[hook0];"
     "[hook0]" + _LINE.format(text="completely sideways for…", y=328) + "fontcolor=white" + _END),
]


@pytest.mark.parametrize("case", OLD_FILTERS)
def test_a_title_without_emoji_gives_the_same_filter_as_before(tmp_path, blizzard, case) -> None:
    frame, title, old = case
    folder = tmp_path / "hook"
    folder.mkdir()
    for hook_dir in (None, folder):
        graph = build_filter(blizzard, False, True, None, title, frame=frame, hook_dir=hook_dir)
        assert graph.replace(str(finish.FONTS), "FONTS") == old
    assert list(folder.iterdir()) == []  # inga filer utan emoji


@pytest.mark.parametrize(
    "title, clean",
    [
        ("Bro 😭 really 💀 did 😂 that", "Bro 😭 really 💀 did that"),
        ("Facepalm 🤦‍♂️ 👍🏽 😭", "Facepalm 🤦‍♂️ 👍🏽"),  # ZWJ och hudton räknas som en emoji
        ("Love it ❤️ now", "Love it ❤️ now"),
        ("Up ↑ and ✓ away", "Up and away"),  # tecken som varken fonterna eller Noto har tas bort som förut
        ("Top 1️⃣ play", "Top 1 play"),
        ("WOW 🇸🇪 GO 🔥", "WOW 🇸🇪 GO 🔥"),  # en flagga är två regional indicators men en emoji
    ],
)
def test_the_title_keeps_the_first_two_emoji(title, clean) -> None:
    assert finish.hook_clean(title) == clean


def test_a_flag_counts_as_one_emoji() -> None:
    from campaign.rubrik import EMOJI, headline_problems

    assert EMOJI.findall("WOW 🇸🇪 GO 🔥") == ["🇸🇪", "🔥"]
    assert not [p for p in headline_problems("WOW 🇸🇪 GO 🔥 now", "") if "emoji" in p]
    assert "too many emoji: 3 (at most 2)" in headline_problems("WOW 🇸🇪 GO 🔥 now 😭", "")


@pytest.mark.parametrize("title", ["😭💀", " 🔥 😂 ", "👨‍👩‍👧", "😭\x00💀"])
def test_a_title_of_only_emoji_is_still_empty(title) -> None:
    assert finish.hook_clean(title) == ""


def test_emoji_count_in_the_width(blizzard, tmp_path) -> None:
    fonts = [finish._style_font(blizzard).name]
    title = "abcd"
    while finish._line_px(title + " a", fonts) <= finish.HOOK_LINE_PX - 100:
        title += " a"  # ryms på en rad med mindre än 100 px kvar, två emoji är bredare
    assert finish._hook_lines(blizzard, title) == [title]
    assert finish._hook_lines(blizzard, title + " 😭💀") == [title, "😭💀"]
    end = top_text_end(blizzard, tmp_path, title)
    assert top_text_end(blizzard, tmp_path, title + " 😭💀") == end + finish.HOOK_LINE_H


def test_a_line_with_emoji_is_a_png_on_top_of_the_frame(blizzard, tmp_path) -> None:
    (tmp_path / "hook").mkdir()
    for frame in ("", "stacked", "zoom"):
        graph = build_filter(blizzard, False, True, None, "Bro really did that 😭💀", frame=frame,
                             hook_dir=tmp_path / "hook")
        assert "drawtext" not in graph and "movie=" in graph and "overlay=x=(W-w)/2:" in graph
    assert [p.name for p in (tmp_path / "hook").iterdir()] == ["hook0.png"]


def test_without_a_folder_the_emoji_are_left_out(blizzard) -> None:
    graph = build_filter(blizzard, False, True, None, "Bro really did that 😭💀")
    assert "movie=" not in graph and "text=Bro really did that:" in graph


@needs_ffmpeg
def test_the_emoji_are_drawn_in_colour(tmp_path, blizzard, monkeypatch) -> None:
    import subprocess

    from PIL import Image

    monkeypatch.setitem(finish.ENCODER_ARGS, "libx264", ["-c:v", "libx264", "-preset", "ultrafast", "-qp", "0"])
    folders = []
    real = finish.build_filter

    def spy(*args, **kwargs):
        folders.append(kwargs["hook_dir"])
        return real(*args, **kwargs)

    monkeypatch.setattr(finish, "build_filter", spy)
    src = make_clip(tmp_path / "clip_01.mp4", seconds=2)
    out = tmp_path / "klara" / "clip_01.mp4"
    manifest = finish_clip(src, out, blizzard, tmp_path, title="Huge clutch 😭💀😂")
    assert manifest["hook_text"] == "Huge clutch 😭💀"
    assert not folders[0].exists()  # PNG-mappen tas bort efter renderingen
    png = tmp_path / "frame.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", str(out), "-frames:v", "1", str(png)], check=True)
    bar = Image.open(png).convert("RGB").crop((0, 220, 1080, 316))  # det svarta fältet med rubriken
    coloured = [p for p in bar.get_flattened_data() if max(p) - min(p) > 80]
    assert len(coloured) > 500  # emojin i färg, inte bara vit text på svart
