"""Appen ändrar sig själv (etapp 3, beslut 13, 17-19 och 28-32).

En runda: hämta nya Apify-klipp, läs kampanjens Content Rewards-klipp och Apify-klippen, jämför toppen (övre
tredjedelen efter visningar per dygn) med låg (nedre tredjedelen) och ändra alla mönster som håller i samma
runda. Ett mönster håller när det är tydligt nog och slumpen sällan ger ett lika starkt (campaign/statistik.py).
Virala klipp räknas när de var minst en vecka gamla vid mätningen. Varje ändring går via
profiles_api.save_change, som kontrollerar, sparar och loggar. En Mac-notis per runda med ändringar.

Rundan ändrar bara värden som appen själv har satt. Det Robin har satt, eller ångrat till, står kvar och blir ett
förslag i fliken Learning (suggestions), som Robin kan använda med ett klick (use). Hashtags läggs alltid till,
eftersom inget skrivs över.

Cold open per klipp: bara Content Rewards-klipp där taste.cold_open är true eller false räknas (taste skriver
fältet när klippet hittas i VOD:ens transkript).
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from functools import lru_cache, partial
from itertools import chain
from operator import eq
from statistics import median

import numpy as np

from . import profile_edit as edit
from .config import Settings
from .profile import HOOK_STYLES, Profile, load_profile
from .rubrik import SWEAR
from .statistik import MATURE_DAYS, ROUNDS, adjust, percent

log = logging.getLogger(__name__)

# hårdare än statistik.ALPHA: rundan provar om varje vecka, så falska ändringar samlas
CHANGE_ALPHA = 0.05
MIN_CLIPS = 30  # ett mönster kräver så många klipp med måttet (beslut 19)
ACCOUNT_CLIPS = 6  # ett konto med så många klipp jämförs bara med sig självt
LENGTH_DIFF_S = 5  # toppens medianlängd måste skilja så mycket från lågas
LENGTH_SPAN_S = 10  # appens längd blir toppens median plus minus detta
SHARE_DIFF = 0.20  # cold open och hook-stil: skillnad i andel mellan topp och låg
MAX_TAGS = 3  # högst så många nya hashtags per runda
TAG_SHARE = 0.30  # en tagg måste finnas i minst så stor del av toppen
FIELDS = ("length_s", "cold_open", "hook_style", "hashtags")  # måtten; None = okänt för klippet
TAG = re.compile(r"#(\w+)")
WORD = re.compile(r"^\w+$")
SOURCES = ("content_rewards", "apify", "own")  # topp och låg räknas per källa, plattform och konto

Proposal = tuple[str, object, str]  # nyckel, nytt värde, varför


# ---------- klippen ----------


def _mature(clip: dict) -> bool:
    """Klippet var minst MATURE_DAYS dygn när det mättes; nya klipp har för hög fart. Båda källorna räknar farten
    som visningar delat med åldern, så åldern är visningar delat med farten. Okänd ålder räknas inte."""
    speed = clip.get("views_per_day")
    return bool(speed) and round((clip.get("views") or 0) / speed, 6) >= MATURE_DAYS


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
        if clip.get("source") != "content_rewards" or not _mature(clip):
            continue
        taste = clip.get("taste") or {}
        cold = taste.get("cold_open")
        out.append(
            {
                "source": "content_rewards",
                "platform": clip.get("platform"),
                "account": clip.get("creator"),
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
            "source": "apify",
            "platform": p.get("platform"),
            "account": p.get("account"),
            "views_per_day": p.get("views_per_day"),
            "length_s": p.get("length_s"),
            "cold_open": None,
            "hook_style": None,
            "hashtags": _tags(p.get("hashtags")),
        }
        for p in posts
        if _mature(p)
    ]


def _own(profile: Profile, settings: Settings) -> list[dict]:
    """Kampanjens egna klipp med en dom: högsta kvoten (mot kampanjens median) bland klippets inlägg, med längd och
    cold open ur features. Hook-stil och hashtags finns inte per inlägg. Läser bara: vinnare.check fyller i
    features."""
    from . import vinnare
    from .cliplog import ClipLog

    posts = ClipLog(settings.data_dir / "klipp.db")
    best: dict[int, dict] = {}  # ett klipp med två inlägg räknas en gång
    for row in vinnare.measure(posts, profile.name):
        if (
            row["ratio"] is not None
            and row["ratio"] > best.get(row["clip_id"], {"ratio": -1.0})["ratio"]
        ):
            best[row["clip_id"]] = row
    out = []
    for row in best.values():
        features = posts.post_features(row["post_id"]) or {}
        cold = features.get("cold_open")
        out.append(
            {
                "source": "own",
                "ratio": row["ratio"],
                "length_s": features.get("length_s"),
                "cold_open": cold if isinstance(cold, bool) else None,
                "hook_style": None,
                "hashtags": None,
            }
        )
    return out


def _clips(profile: Profile, settings: Settings) -> list[dict]:
    return _cr_clips(profile, settings) + _general(settings) + _own(profile, settings)


def _rank(clip: dict) -> float:
    """Egna inlägg rangordnas efter kvoten, virala klipp efter visningar per dygn."""
    return clip["ratio"] if clip["source"] == "own" else clip["views_per_day"]


def progress(profile: Profile, settings: Settings) -> dict:
    """Flest klipp som jämförs för ett och samma mått, högst MIN_CLIPS, för "samlar, X av 30" i fliken Learning."""
    clips = _clips(profile, settings)
    most = max(_size(_compared(clips, f)) for f in FIELDS)
    return {"measured": min(most, MIN_CLIPS), "needed": MIN_CLIPS}


def base(profile: Profile, settings: Settings) -> dict | None:
    """Genrens grund för fliken Learning: {genre, label, rules} när kampanjen har färre än MIN_CLIPS egna mätta
    klipp och genren har regler, annars None."""
    from . import grund, viral

    try:
        clips = viral.load(profile)
    except (OSError, ValueError):
        clips = []
    own = sum(1 for c in clips if isinstance(c, dict) and c.get("taste"))
    return grund.base(profile.genre, settings.data_dir) if own < MIN_CLIPS else None


# ---------- mönstren ----------


def _joined(parts: list[list]) -> list:
    return list(chain(*parts))


def _thirds(groups: Sequence, join: Callable = _joined) -> tuple:
    """Den första och den sista tredjedelen av varje grupp, hopslagna till topp och låg."""
    ends = [(part[: len(part) // 3], part[-(len(part) // 3) :]) for part in groups]
    return join([top for top, _ in ends]), join([low for _, low in ends])


def _place(clip: dict) -> tuple:
    return clip["source"], clip.get("platform"), clip.get("account")


def _compared(clips: list[dict], field: str) -> list[list[dict]]:
    """Klippen med måttet per källa och plattform, snabbast först. Ett konto med minst ACCOUNT_CLIPS klipp blir en
    egen grupp. Varje grupp delas för sig: längd och fart skiljer mellan plattformar och konton, och det är inget
    mönster. Egna inlägg är en grupp, eftersom kvoten redan jämför med det egna kontot. En grupp under 3 klipp har
    varken topp eller låg och räknas inte."""
    have = [c for c in clips if c[field] is not None]
    sizes = Counter(_place(c) for c in have)
    groups: dict[tuple, list[dict]] = {}
    for clip in sorted(have, key=lambda c: (SOURCES.index(c["source"]), -_rank(c))):
        source, platform, account = place = _place(clip)
        alone = account and sizes[place] >= ACCOUNT_CLIPS
        groups.setdefault((source, platform, account if alone else None), []).append(clip)
    return [part for part in groups.values() if len(part) >= 3]


def _size(groups: list[list[dict]]) -> int:
    return sum(len(part) for part in groups)


def _groups(clips: list[dict], field: str) -> list[list[dict]] | None:
    """Grupperna som jämförs, eller None under MIN_CLIPS klipp."""
    groups = _compared(clips, field)
    return groups if _size(groups) >= MIN_CLIPS else None


def _split(clips: list[dict], field: str) -> tuple[list[dict], list[dict]] | None:
    """Topp och låg bland klippen med måttet, eller None under MIN_CLIPS."""
    groups = _groups(clips, field)
    return _thirds(groups) if groups else None


def _names(top: list[dict]) -> tuple[str, str]:
    """Vad toppen och låg kallas i varför-texten, efter källan: egna inlägg, virala klipp eller båda."""
    own = {c["source"] == "own" for c in top}
    if own == {True}:
        return "your fastest posts", "your slowest posts"
    if True in own:
        return "top clips and your fastest posts", "low clips and your slowest posts"
    return "top clips", "low clips"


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
    high, slow = _names(split[0])
    why = f"{high.capitalize()} are {top:g} s long (median), {slow} {low:g} s."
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
    high, slow = _names(split[0])
    why = f"{_pct(top)} of {high} {what}, {_pct(low)} of {slow}."
    return [(key, value if diff > 0 else other, why)]


# måttet som tal, och hur topp och låg sammanfattas: samma skillnad som reglerna _length och _choice ser
MEASURES: dict[str, tuple[Callable, Callable]] = {
    "length_s": (float, np.median),
    **{field: (partial(eq, value), np.mean) for field, _, value, _, _ in CHOICES},
}


def _shuffled(groups: Sequence) -> list[np.ndarray]:
    """Varje grupp blandad ROUNDS gånger, en kolumn per gång, alltså när farten inte spelar någon roll. Fast frö:
    samma klipp ger samma svar."""
    rng = np.random.default_rng(42)
    return [rng.permuted(np.tile(part, (ROUNDS, 1)), axis=1).T for part in groups]


def _p(seen: float, draws: np.ndarray) -> float:
    """Andelen blandningar som är minst lika starka som det vi ser, räknat som statistik.p_value."""
    return (int((draws >= seen - 1e-12).sum()) + 1) / (len(draws) + 1)


@lru_cache(maxsize=64)  # Learning räknar om vid varje visning, oftast med samma klipp
def _chance(groups: tuple[tuple, ...], middle: Callable) -> float:
    """Risken för slump när måttet skiljer så här mycket mellan topp och låg."""

    def diff(parts: Sequence) -> np.ndarray:
        top, low = _thirds(parts, np.concatenate)
        return np.abs(middle(top, axis=0) - middle(low, axis=0))

    return _p(diff(groups), diff(_shuffled(groups)))


def _luck(clips: list[dict]) -> dict[str, float]:
    """Risken för slump per mått i MEASURES med nog många klipp, justerad för att måtten provas samtidigt. Alla
    räknas, också de med liten skillnad: annars väljer man ut de starkaste först, och risken ser för låg ut."""
    found = {}
    for field, (read, middle) in MEASURES.items():
        groups = _groups(clips, field)
        if groups:
            values = tuple(tuple(read(c[field]) for c in part) for part in groups)
            found[field] = _chance(values, middle)
    return dict(zip(found, adjust(list(found.values())), strict=True))


def _risk(p: float) -> str:
    return f" Risk that this is luck: {percent(p)}."


def _count(tags: Iterable[list[str]]) -> Counter:
    return Counter(t for clip_tags in tags for t in clip_tags)


def _room(profile: Profile) -> int:
    """Så många taggar som får läggas till. Spelets tagg räknas också som extra i regelkontrollen."""
    if profile.caption_max_extra_hashtags is None:
        return MAX_TAGS
    own = {t.lower() for t in profile.caption_tag_line.split()}
    must = [
        t
        for m in profile.caption_must_include
        for t in re.findall(r"#\w+", m)
        if t.lower() not in own
    ]
    extra = (
        profile.caption_max_extra_hashtags
        - len(profile.hashtags)
        - int(profile.game_hashtag)
        - len(must)
    )
    return max(0, min(MAX_TAGS, extra))


def _known(profile: Profile) -> set[str]:
    """Taggar som redan står i profilen eller hör till kampanjens krav. Utan # och i gemener."""
    tags = [*profile.hashtags, *profile.caption_must_include, *profile.caption_tag_line.split()]
    return {t.lower().lstrip("#") for t in tags}


def _added_before(profile: Profile, settings: Settings) -> set[str]:
    """Taggar som appen någon gång har lagt till. Saknas de i profilen har Robin ångrat eller tagit bort dem."""
    from . import profiles_api as api

    rows = [
        c for c in api._change_log(settings).list(profile.name) if c["key"] == "caption.hashtags"
    ]
    return {t.lower().lstrip("#") for c in rows for t in set(c["new_value"]) - set(c["old_value"])}


def _rises(top_share: float, low_share: float) -> bool:
    return top_share >= TAG_SHARE and top_share > low_share


def _usable(tag: str) -> bool:
    """Ett ord, ingen svordom och inte en tagg som finns på nästan allt (fyp, viral, shorts)."""
    from .samling import COMMON_TAGS

    return bool(WORD.match(tag)) and not SWEAR.search(tag) and tag not in COMMON_TAGS


def _new_tags(tags: list[str], known: set[str]) -> list[str]:
    """Klippets taggar som kan läggas till, var och en en gång. dict: samma ordning varje gång."""
    return [t for t in dict.fromkeys(tags) if _usable(t) and t not in known]


def _rising(top: list[list[str]], low: list[list[str]]) -> dict[str, float]:
    """Taggarna som är vanliga i toppen och ovanligare i låg, vanligast först, med skillnaden i andel."""
    in_low = _count(low)
    shares = {t: (n / len(top), in_low[t] / len(low)) for t, n in _count(top).most_common()}
    return {t: high - slow for t, (high, slow) in shares.items() if _rises(high, slow)}


def _tag_luck(groups: list[list[list[str]]], diffs: dict[str, float]) -> dict[str, float]:
    """Risken för slump per tagg i diffs. Många taggar provas, så varje skillnad jämförs med den största bland alla
    taggar i varje blandning. Taggar på för få klipp för att nå den minsta skillnaden hoppas över: snabbare, samma svar."""
    thirds = [len(part) // 3 for part in groups]
    least = min(diffs.values()) * sum(thirds) - 1e-6
    clips = _joined(groups)
    tags = [t for t, n in _count(clips).items() if n >= least]
    has = np.array([[t in clip for clip in clips] for t in tags], dtype=np.float32)
    places = [
        [1] * n + [0] * (len(part) - 2 * n) + [-1] * n
        for n, part in zip(thirds, groups, strict=True)
    ]
    # per tagg och blandning: antal klipp i topp minus antal i låg
    counts = has @ np.concatenate(_shuffled(places)).astype(np.float32)
    largest = counts.max(axis=0).astype(float) / sum(thirds)
    return {tag: _p(diff, largest) for tag, diff in diffs.items()}


def _hashtags(clips: list[dict], profile: Profile, settings: Settings) -> list[Proposal]:
    groups = _groups(clips, "hashtags")
    known = _known(profile) | _added_before(profile, settings)
    return _tag_proposal(groups, profile, known) if groups else []


def _tag_proposal(groups: list[list[dict]], profile: Profile, known: set[str]) -> list[Proposal]:
    tags = [[_new_tags(c["hashtags"], known) for c in part] for part in groups]
    top, low = _thirds(tags)
    in_top, diffs = _count(top), _rising(top, low)
    luck = _tag_luck(tags, diffs) if diffs else {}
    new = [t for t, p in luck.items() if p <= CHANGE_ALPHA][: _room(profile)]
    if not new:
        return []
    listed = ", ".join(f"#{t} {_pct(in_top[t] / len(top))}" for t in new)
    why = f"Common in top clips and rarer in low clips: {listed}."
    why += _risk(max(luck[t] for t in new))
    return [("caption.hashtags", [*profile.hashtags, *(f"#{t}" for t in new)], why)]


def _patterns(profile: Profile, settings: Settings, clips: list[dict]) -> dict[str, list[Proposal]]:
    """Ändringarna per mått i MEASURES som slumpen sällan ger, vem som än har satt värdet i dag."""
    rules = {"length_s": lambda: _length(clips, profile, settings)}
    rules |= {rule[0]: partial(_choice, clips, rule) for rule in CHOICES}
    return {
        field: [(key, value, why + _risk(p)) for key, value, why in rules[field]()]
        for field, p in _luck(clips).items()
        if p <= CHANGE_ALPHA
    }


# ---------- appens värden och Robins ----------


def _is_apps(profile: Profile, key: str, value: object, settings: Settings) -> bool:
    """Dagens värde är appens: loggen säger att appen skrev det, eller nyckeln saknas så att standardvärdet gäller.
    Alla andra värden är Robins."""
    from . import profiles_api as api

    rows = api._change_log(settings).list(profile.name)
    # shortcut: ändrar Robin värdet och sedan tillbaka till exakt appens tal räknas det som appens. Behöver det bli
    # Robins måste formuläret också logga vem som skrev.
    active = [c["new_value"] for c in rows if c["key"] == key and c["status"] == "active"]
    if any(api._same(new, value) for new in active):  # högst en rad per nyckel är aktiv
        return True
    if key in api.CONFIG_KEYS:  # står alltid i config-filen
        return False
    text = (settings.profiles_dir / f"{profile.name}.yaml").read_text(encoding="utf-8")
    return api._same(api._current(api._as_dict(edit.parse_yaml(text)), key), None)


def _differing(found: list[Proposal], profile: Profile, settings: Settings) -> list[dict]:
    """Ändringarna vars värde inte redan gäller, i samma ordning."""
    from . import profiles_api as api

    olds = [api._read_value(profile.name, profile, key, settings) for key, _, _ in found]
    return [
        {"key": key, "old_value": old, "new_value": value}
        for (key, value, _), old in zip(found, olds, strict=True)
        if not api._same(old, value)
    ]


def _sorted_out(
    profile: Profile, settings: Settings, clips: list[dict]
) -> tuple[list[Proposal], list[dict]]:
    """Mönstren som ändringar rundan får göra, och som förslag. Ett mått delas aldrig: är en av längderna Robins blir
    båda ett förslag, annars kan längden bli halv."""
    own: list[Proposal] = []
    suggested: list[dict] = []
    for field, found in _patterns(profile, settings, clips).items():
        changes = _differing(found, profile, settings)
        if all(_is_apps(profile, c["key"], c["old_value"], settings) for c in changes):
            own += [(c["key"], c["new_value"], found[0][2]) for c in changes]
        else:
            count = _size(_compared(clips, field))
            name = field.removesuffix("_s")  # length_s heter length i appen
            suggested.append(
                {"field": name, "changes": changes, "why": found[0][2], "clips": count}
            )
    return own, suggested


def suggestions(profile: Profile, settings: Settings) -> list[dict]:
    """Förslagen för värden som Robin har satt, ur sparade klipp utan hämtning: {field, changes, why, clips}."""
    from fastapi import HTTPException

    try:
        return _sorted_out(profile, settings, _clips(profile, settings))[1]
    except (OSError, ValueError, HTTPException) as error:  # Learning ska gå att öppna ändå
        detail = getattr(error, "detail", error)
        log.warning("No suggestions for %s: %s", profile.name, detail)
        return []


def _save_all(profile: Profile, suggestion: dict, settings: Settings) -> int:
    """Sparar förslagets nycklar. Går en fel läggs de som hann sparas tillbaka, så att inget blir halvt."""
    from . import profiles_api as api

    saved: list[int | None] = []
    try:
        for c in suggestion["changes"]:
            why = suggestion["why"]
            saved.append(api.save_change(profile.name, c["key"], c["new_value"], why, settings))
    except Exception:
        for change_id in filter(None, reversed(saved)):
            api.undo_change(profile.name, change_id, settings)
        raise
    return len(saved) - saved.count(None)  # None: värdet var redan det nya


def use(profile: Profile, field: str, changes: list[dict], settings: Settings) -> int:
    """Sparar förslaget för field, räknat på nytt. Svarar med antalet ändringar. LookupError när det inte finns längre,
    eller när det har andra värden än changes, som Robin såg."""
    for suggestion in suggestions(profile, settings):
        if suggestion["field"] == field:
            if suggestion["changes"] != changes:
                raise LookupError("This suggestion has new values. Reload the page.")
            return _save_all(profile, suggestion, settings)
    raise LookupError("This suggestion is no longer there. Reload the page.")


KEYS = {
    "length": ("clip.min_seconds", "clip.max_seconds"),
    **{field: (key,) for field, key, *_ in CHOICES},
}


def owned(profile: Profile, field: str, settings: Settings) -> bool:
    """Alla förslagets nycklar är appens, så att en runda får ändra dem själv."""
    from . import profiles_api as api

    values = {key: api._read_value(profile.name, profile, key, settings) for key in KEYS[field]}
    return all(_is_apps(profile, key, value, settings) for key, value in values.items())


# ---------- rundan ----------


def _notify(profile: Profile, count: int, settings: Settings) -> None:
    from .scout import notify_mac

    notify_mac(
        f"The app changed {count} settings for {profile.name}. Open Learning to see or undo them.",
        f"{settings.web_url}/campaigns/{profile.name}?tab=smak",
    )  # smak är fliken Learning


_base_locks: dict[str, threading.Lock] = {}


def refresh_base(profile: Profile, settings: Settings) -> None:
    """Veckans kontroll av genrens grund (grund.refresh går bara en gång i veckan per genre). Körs efter att
    smakens lås har släppts, eftersom Apify och mätningen tar minuter. Är genren redan i gång hoppas den över."""
    from . import grund
    from .brain import Brain
    from .budget import budget_from_settings

    if profile.genre not in grund.GENRES:
        return
    lock = _base_locks.setdefault(profile.genre, threading.Lock())
    if not lock.acquire(blocking=False):
        log.info("The %s base is already running. Skipped.", profile.genre)
        return
    try:
        brain = Brain(settings, budget_from_settings(settings))
        log.info("Viral base: %s", grund.refresh(settings, profile.genre, brain=brain))
    except Exception as error:  # grunden stoppar inget annat
        log.warning("The viral base failed: %s: %s", type(error).__name__, error)
    finally:
        lock.release()


def run_round(profile: Profile, settings: Settings) -> list[dict]:
    """En runda. Svarar med ändringarna som gjordes; tom lista när inget mönster höll, allt redan stod eller värdena är
    Robins."""
    from fastapi import HTTPException

    from . import profiles_api, samling

    try:
        log.info("Apify before the learning round: %s", samling.refresh_general(settings))
    except Exception as error:  # en misslyckad hämtning stoppar inte rundan
        log.warning("Apify fetch failed, the round goes on: %s: %s", type(error).__name__, error)
    try:  # Robin kan ha ändrat profilen medan Apify hämtade
        profile = load_profile(profile.name, settings.profiles_dir)
    except SystemExit as error:
        log.warning("The learning round skips %s: %s", profile.name, error)
        return []
    changes: list[dict] = []
    try:
        clips = _clips(profile, settings)
        # långsamt, så före Robins värden läses: de ska vara färska när rundan sparar
        tags = _hashtags(clips, profile, settings)
        own, _ = _sorted_out(profile, settings, clips)
        for key, value, why in [*own, *tags]:
            try:
                change_id = profiles_api.save_change(profile.name, key, value, why, settings)
            except (ValueError, HTTPException) as error:
                detail = getattr(error, "detail", error)
                log.warning(
                    "The learning round could not change %s for %s: %s", key, profile.name, detail
                )
                continue
            if change_id is not None:
                changes.append({"id": change_id, "key": key, "new_value": value, "why": why})
    finally:  # det som hann sparas ska synas, även när en senare ändring gick fel
        if changes:
            _notify(profile, len(changes), settings)
    return changes
