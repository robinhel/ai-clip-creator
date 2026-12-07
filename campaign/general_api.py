"""Läget General (profiles/_ingen.yaml) i Settings: förbjudna ord, overlay av eller på, caption-stil, overlay-bilden
och toppklippen från alla kampanjer. Vägarna registreras på campaign.api.router, som importerar modulen sist."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, StringConstraints

from clipsmith.api.deps import verify_api_key

from . import profile_edit as edit
from .api import _profile, get_settings, router
from .chat_api import top_clips
from .config import Settings
from .rules import NO_CAMPAIGN

KEY = [Depends(verify_api_key)]
Word = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
HASHTAG = re.compile(r"#?\w{1,39}")
OVERLAY_FILE = f"overlays/{NO_CAMPAIGN}.png"  # Generals enda overlay-bild


class Overlay(BaseModel):
    required: bool = False
    file: str | None = None  # sparas bara när overlay är på (finish lägger på bilden när overlay.file finns)


class Caption(BaseModel):
    template: str = Field(default="{title}", max_length=500)
    hashtags: list[Word] = Field(default_factory=list, max_length=30)


class GeneralSettings(BaseModel):
    forbidden_words: list[Word] = Field(default_factory=list, max_length=200)
    overlay: Overlay = Field(default_factory=Overlay)
    caption: Caption = Field(default_factory=Caption)


def _read(settings: Settings) -> dict:
    profile = _profile(NO_CAMPAIGN, settings)
    return {"active": profile.active,  # av: General döljs bara i "Working in" (beslut 6)
            "forbidden_words": profile.forbidden_words,
            "overlay": {"required": profile.overlay_required, "file": profile.overlay_file,
                        # bilden kan finnas fast overlay är av (file null), så webben frågar inte efter en ny
                        "has_image": edit.overlay_target(settings.root, OVERLAY_FILE).is_file()},
            "caption": {"template": profile.caption_template, "hashtags": profile.hashtags}}


def _changes(body: GeneralSettings, settings: Settings) -> dict[str, object]:
    """Fälten i profilen. ValueError för en mall, hashtag eller overlay som inte går att använda."""
    # import här: profiles_api -> api -> general_api -> profiles_api är en cirkel om profiles_api importeras först
    from .profiles_api import _check_template

    _check_template(body.caption.template)
    bad = [tag for tag in body.caption.hashtags if not HASHTAG.fullmatch(tag)]
    if bad:
        raise ValueError(f"A hashtag is one word, for example #gaming. Not: {bad[0]}.")
    file = body.overlay.file
    if file not in (None, OVERLAY_FILE):  # aldrig en annan kampanjs bild
        raise ValueError(f"The overlay image must be {OVERLAY_FILE}.")
    if not body.overlay.required:
        file = None  # av: bilden ligger kvar på disken, så att overlay går att slå på igen utan ny uppladdning
    elif file is None or not edit.overlay_target(settings.root, file).is_file():
        raise ValueError("Upload an image first.")
    return {"forbidden_words": body.forbidden_words,
            "overlay.required": body.overlay.required,
            "overlay.file": edit.DELETE if file is None else file,
            "caption.template": body.caption.template,
            "caption.hashtags": [tag if tag.startswith("#") else f"#{tag}" for tag in body.caption.hashtags]}


@router.get("/general/settings", summary="General's forbidden words, overlay and caption style")
def get_general(settings: Settings = Depends(get_settings)) -> dict:
    return _read(settings)


@router.put("/general/settings", summary="Save General's settings. The rest of the profile is untouched",
            dependencies=KEY)
def put_general(body: GeneralSettings, settings: Settings = Depends(get_settings)) -> dict:
    return _save(settings, lambda text: edit.update_profile(text, _changes(body, settings)))


class ActiveBody(BaseModel):
    active: bool


@router.put("/general/active", summary="Show or hide General under Working in. The rest of the profile is untouched",
            dependencies=KEY)
def put_general_active(body: ActiveBody, settings: Settings = Depends(get_settings)) -> dict:
    # egen kommentar: set_active skriver att kampanjen döljs överallt utom under Campaigns, men General döljs bara där
    return _save(settings, lambda text: edit._set_flag(text, "active", body.active,
                                                         "false = General is hidden under Working in"))


def _save(settings: Settings, change: Callable[[str], str]) -> dict:
    from .profiles_api import _write_lock  # i funktionen, se _changes

    path = settings.profiles_dir / f"{NO_CAMPAIGN}.yaml"
    if not path.is_file():
        raise HTTPException(404, "General's settings file does not exist.")
    try:
        with _write_lock:
            text = path.read_bytes().decode("utf-8")
            new_text = change(text)
            edit.check_profile_text(new_text, NO_CAMPAIGN, settings.root)
            if new_text != text:
                edit.write_atomic(settings.profiles_dir / f".{NO_CAMPAIGN}.yaml.bak", text.encode("utf-8"))
                edit.write_atomic(path, new_text.encode("utf-8"))
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return _read(settings)


@router.post("/general/overlay", summary="Upload General's overlay image (PNG 1080x1920, at most 10 MB). "
             "The overlay is turned on with PUT /general/settings", dependencies=KEY)
def post_general_overlay(file: UploadFile = File(...), settings: Settings = Depends(get_settings)) -> dict:
    from .profiles_api import OVERLAY_MAX, _write_lock  # i funktionen, se _changes

    data = file.file.read(OVERLAY_MAX + 1)
    if len(data) > OVERLAY_MAX:
        raise HTTPException(400, "The image is larger than 10 MB.")
    size = edit.png_size(data[:24])
    if size is None:
        raise HTTPException(400, "The file is not a PNG image.")
    if size != (edit.PANEL_W, edit.PANEL_H):  # ingen banner: Generals bild är 9:16 ur mitten, utan skarv
        raise HTTPException(400, "Upload a 1080x1920 image.")
    with _write_lock:  # bara bilden, inte profilen: overlay av förblir av
        edit.write_atomic(edit.overlay_target(settings.root, OVERLAY_FILE), data)
    return _read(settings)


@router.get("/general/winners", summary="Top clips from all campaigns, most views first")
def general_winners(settings: Settings = Depends(get_settings)) -> list[dict]:
    return top_clips(settings)
