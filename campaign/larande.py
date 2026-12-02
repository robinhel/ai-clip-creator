"""Appen ändrar sig själv (etapp 3, beslut 13, 17-19 och 28-32).

En runda: hämta nya Apify-klipp, läs kampanjens Content Rewards-klipp och Apify-klippen, jämför toppen (övre
tredjedelen efter visningar per dygn) med låg (nedre tredjedelen) och ändra alla mönster som håller i samma
runda. Varje ändring går via profiles_api.save_change, som kontrollerar, sparar och loggar. En Mac-notis per
runda med ändringar. Ångra låser inget: nästa runda får ändra igen.

Cold open per klipp: bara Content Rewards-klipp där taste.cold_open är true eller false räknas. I dag sparar
ingen kod det fältet (viral.cold_open räknas bara i jämförelsen mot en VOD och sparas inte per klipp), så
måttet väntar tills en mätning skriver det.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter
from collections.abc import Callable
from statistics import median

from . import profile_edit as edit
from .config import Settings
from .profile import HOOK_STYLES, Profile

log = logging.getLogger(__name__)

MIN_CLIPS = 30  # ett mönster kräver så många klipp med måttet (beslut 19)
LENGTH_DIFF_S = 5  # toppens medianlängd måste skilja så mycket från lågas
LENGTH_SPAN_S = 10  # appens längd blir toppens median plus minus detta
SHARE_DIFF = 0.20  # cold open och hook-stil: skillnad i andel mellan topp och låg
MAX_TAGS = 3  # högst så många nya hashtags per runda
TAG_SHARE = 0.30  # en tagg måste finnas i minst så stor del av toppen
FIELDS = ("length_s", "cold_open", "hook_style", "hashtags")  # måtten; None = okänt för klippet
TAG = re.compile(r"#(\w+)")

Proposal = tuple[str, object, str]  # nyckel, nytt värde, varför


# ---------- klippen ----------


def _tags(values: object) -> list[str] | None:
    return [str(t).lower().lstrip("#") for t in values] if isinstance(values, list) else None


def _cr_clips(profile: Profile, settings: Settings) -> list[dict]:
    """Kampanjens Content Rewards-klipp ur klippdata/viral/<profil>.json, med måtten ur taste."""
    path = settings.data_dir / "viral" / f"{profile.name}.json"
    try:
        clips = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except (OSError, ValueError) as error:
        log.warning("%s could not be read: %s", path, error)
        return []
    out = []
    for clip in clips:
        if clip.get("source") != "content_rewards":
            continue
        taste = clip.get("taste") or {}
        cold = taste.get("cold_open")
        out.append(
            {
                "views_per_day": clip.get("views_per_day"),
                "length_s": taste.get("length_s"),
                "cold_open": cold if isinstance(cold, bool) else None,
                "hook_style": taste.get("hook_style")
                if taste.get("hook_style") in HOOK_STYLES
                else None,
                "hashtags": TAG.findall(clip["title"].lower()) if clip.get("title") else None,
            }
        )
    return out


def _general(settings: Settings) -> list[dict]:
    """Apify-klippen från samlingen. Tom lista när den inte går att läsa."""
    from . import samling

    try:
        posts = samling.general_posts(settings)
    except Exception as error:  # samlingen är en bonus; rundan går vidare med Content Rewards
        log.warning("The Apify clips could not be read: %s: %s", type(error).__name__, error)
        return []
    return [
        {
            "views_per_day": p.get("views_per_day"),
            "length_s": p.get("length_s"),
            "cold_open": None,
            "hook_style": None,
            "hashtags": _tags(p.get("hashtags")),
        }
        for p in posts
    ]


def _clips(profile: Profile, settings: Settings) -> list[dict]:
    return [
        c
        for c in _cr_clips(profile, settings) + _general(settings)
        if isinstance(c["views_per_day"], int | float)
    ]


def progress(profile: Profile, settings: Settings) -> dict:
    """Antalet klipp med minst ett mått, för "samlar, X av 30" i fliken Learning."""
    measured = sum(1 for c in _clips(profile, settings) if any(c[f] is not None for f in FIELDS))
    return {"measured": measured, "needed": MIN_CLIPS}


# ---------- mönstren ----------


def _split(clips: list[dict], field: str) -> tuple[list[dict], list[dict]] | None:
    """Topp och låg bland klippen med måttet, eller None under MIN_CLIPS."""
    have = sorted((c for c in clips if c[field] is not None), key=lambda c: -c["views_per_day"])
    if len(have) < MIN_CLIPS:
        return None
    third = len(have) // 3
    return have[:third], have[-third:]


def _share(clips: list[dict], test: Callable[[dict], bool]) -> float:
    return sum(1 for c in clips if test(c)) / len(clips)


def _pct(share: float) -> str:
    return f"{share * 100:.0f}%"


def _length(clips: list[dict], profile: Profile, settings: Settings) -> list[Proposal]:
    split = _split(clips, "length_s")
    if not split or not profile.clipsmith_config:
        return []
    top, low = (median(c["length_s"] for c in part) for part in split)
    if abs(top - low) < LENGTH_DIFF_S:
        return []
    lo = max(math.ceil(profile.min_seconds), round(top - LENGTH_SPAN_S))
    hi = min(math.floor(profile.max_seconds), round(top + LENGTH_SPAN_S))
    if lo >= hi:
        return []
    why = f"Top clips are {top:g} s long (median), low clips {low:g} s."
    proposals: list[Proposal] = [("clip.min_seconds", lo, why), ("clip.max_seconds", hi, why)]
    current = edit.read_config(edit.config_file(settings.root, profile.clipsmith_config)).clip
    # varje nyckel kontrolleras för sig: en ny min över den gamla max måste vänta tills max är ändrad
    return proposals[::-1] if lo >= current.max_seconds else proposals


# fält, nyckel, värdet när toppen har det oftare, värdet när låg har det oftare, text i varför
CHOICES = (
    ("cold_open", "edit.cold_open", True, False, "open cold"),
    ("hook_style", "on_screen_text.hook_style", "serif", "sans", "use a serif hook"),
)


def _choice(clips: list[dict], rule: tuple) -> list[Proposal]:
    """Första värdet när toppen har det minst SHARE_DIFF oftare än låg, det andra när det är tvärtom."""
    field, key, value, other, what = rule
    split = _split(clips, field)
    if not split:
        return []
    top, low = (_share(part, lambda c: c[field] == value) for part in split)
    diff = round(top - low, 6)  # 0,6 - 0,4 ska räknas som 0,2
    if abs(diff) < SHARE_DIFF:
        return []
    why = f"{_pct(top)} of top clips {what}, {_pct(low)} of low clips."
    return [(key, value if diff > 0 else other, why)]


def _counts(clips: list[dict]) -> Counter:
    return Counter(
        t for c in clips for t in dict.fromkeys(c["hashtags"])
    )  # dict: samma ordning varje gång


def _room(profile: Profile) -> int:
    """Så många taggar som får läggas till. Spelets tagg räknas också som extra i regelkontrollen."""
    if profile.caption_max_extra_hashtags is None:
        return MAX_TAGS
    extra = profile.caption_max_extra_hashtags - len(profile.hashtags) - int(profile.game_hashtag)
    return min(MAX_TAGS, extra)


def _known(profile: Profile) -> set[str]:
    """Taggar som redan står i profilen eller hör till kampanjens krav. Utan # och i gemener."""
    tags = [*profile.hashtags, *profile.caption_must_include, *profile.caption_tag_line.split()]
    return {t.lower().lstrip("#") for t in tags}


def _rises(top_share: float, low_share: float) -> bool:
    return top_share >= TAG_SHARE and top_share > low_share


def _hashtags(clips: list[dict], profile: Profile) -> list[Proposal]:
    split = _split(clips, "hashtags")
    if not split:
        return []
    top, low = split
    in_top, in_low = _counts(top), _counts(low)
    wanted = [t for t, n in in_top.most_common() if _rises(n / len(top), in_low[t] / len(low))]
    new = [t for t in wanted if t not in _known(profile)][: _room(profile)]
    if not new:
        return []
    shares = ", ".join(f"#{t} {_pct(in_top[t] / len(top))}" for t in new)
    why = f"Common in top clips and rarer in low clips: {shares}."
    return [("caption.hashtags", [*profile.hashtags, *(f"#{t}" for t in new)], why)]


def _proposals(profile: Profile, settings: Settings, clips: list[dict]) -> list[Proposal]:
    choices = [p for rule in CHOICES for p in _choice(clips, rule)]
    return [*_length(clips, profile, settings), *choices, *_hashtags(clips, profile)]


# ---------- rundan ----------


def _notify(profile: Profile, count: int, settings: Settings) -> None:
    from .scout import notify_mac

    notify_mac(
        f"The app changed {count} settings for {profile.name}. Open Learning to see or undo them.",
        f"{settings.web_url}/campaigns/{profile.name}?tab=smak",
    )  # smak är fliken Learning


def run_round(profile: Profile, settings: Settings) -> list[dict]:
    """En runda. Svarar med ändringarna som gjordes; tom lista när inget mönster höll eller allt redan stod."""
    from . import profiles_api, samling

    try:
        log.info("Apify before the learning round: %s", samling.refresh_general(settings))
    except Exception as error:  # en misslyckad hämtning stoppar inte rundan
        log.warning("Apify fetch failed, the round goes on: %s: %s", type(error).__name__, error)
    changes = []
    for key, value, why in _proposals(profile, settings, _clips(profile, settings)):
        try:
            change_id = profiles_api.save_change(profile.name, key, value, why, settings)
        except ValueError as error:
            log.warning(
                "The learning round could not change %s for %s: %s", key, profile.name, error
            )
            continue
        if change_id is not None:
            changes.append({"id": change_id, "key": key, "new_value": value, "why": why})
    if changes:
        _notify(profile, len(changes), settings)
    return changes
