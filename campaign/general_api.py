"""Läget General (profiles/_ingen.yaml) i Settings: förbjudna ord, overlay av eller på, caption-stil, overlay-bilden
och toppklippen från alla kampanjer. Vägarna registreras på campaign.api.router, som importerar modulen sist."""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, StringConstraints

from clipsmith.api.deps import verify_api_key

from . import profile_edit as edit
from .api import _profile, get_settings, router
from .chat_api import top_clips
from .config import Settings
from .profiles_api import OVERLAY_MAX, _check_template, _write_lock, save_overlay
from .rules import NO_CAMPAIGN

KEY = [Depends(verify_api_key)]
Word = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
HASHTAG = re.compile(r"#?\w{1,39}")


class Overlay(BaseModel):
    required: bool = False
    file: str | None = None  # null: ingen overlay i klippen (finish lägger på bilden när filen finns)


class Caption(BaseModel):
    template: str = Field(default="{title}", max_length=500)
    hashtags: list[Word] = Field(default_factory=list, max_length=30)


class GeneralSettings(BaseModel):
    forbidden_words: list[Word] = Field(default_factory=list, max_length=200)
    overlay: Overlay = Field(default_factory=Overlay)
    caption: Caption = Field(default_factory=Caption)


def _read(settings: Settings) -> dict:
    profile = _profile(NO_CAMPAIGN, settings)
    return {"forbidden_words": profile.forbidden_words,
            "overlay": {"required": profile.overlay_required, "file": profile.overlay_file},
            "caption": {"template": profile.caption_template, "hashtags": profile.hashtags}}


def _changes(body: GeneralSettings, settings: Settings) -> dict[str, object]:
    """Fälten i profilen. ValueError för en mall, hashtag eller overlay som inte går att använda."""
    _check_template(body.caption.template)
    bad = [tag for tag in body.caption.hashtags if not HASHTAG.fullmatch(tag)]
    if bad:
        raise ValueError(f"A hashtag is one word, for example #gaming. Not: {bad[0]}.")
    file = body.overlay.file
    if file is not None and not edit.overlay_target(settings.root, file).is_file():
        raise ValueError(f"The overlay image {file} does not exist. Upload it first.")
    if body.overlay.required and file is None:
        raise ValueError("Upload an overlay image before you turn the overlay on.")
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
    path = settings.profiles_dir / f"{NO_CAMPAIGN}.yaml"
    try:
        with _write_lock:
            text = path.read_bytes().decode("utf-8")
            new_text = edit.update_profile(text, _changes(body, settings))
            edit.check_profile_text(new_text, NO_CAMPAIGN, settings.root)
            if new_text != text:
                edit.write_atomic(path, new_text.encode("utf-8"))
                edit.write_atomic(settings.profiles_dir / f".{NO_CAMPAIGN}.yaml.bak", text.encode("utf-8"))
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return _read(settings)


@router.post("/general/overlay", summary="Upload General's overlay image (PNG, at most 10 MB)", dependencies=KEY)
def post_general_overlay(file: UploadFile = File(...), settings: Settings = Depends(get_settings)) -> dict:
    data = file.file.read(OVERLAY_MAX + 1)
    if len(data) > OVERLAY_MAX:
        raise HTTPException(400, "The image is larger than 10 MB.")
    try:
        save_overlay(NO_CAMPAIGN, _profile(NO_CAMPAIGN, settings), data, settings)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return _read(settings)


@router.get("/general/winners", summary="Top clips from all campaigns, most views first")
def general_winners(settings: Settings = Depends(get_settings)) -> list[dict]:
    return top_clips(settings)
