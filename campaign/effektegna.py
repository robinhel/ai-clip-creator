"""Det i receptet som är Robins eget: effekterna läggs runt det, aldrig ovanpå. Ändrar han en text eller ett ljud som
effekterna har lagt in tar webben bort group, och då är det hans."""

from __future__ import annotations

from . import effekter, effektljud, recipe, recipe_ass

SOUND_S = 0.5  # så nära ett eget effektljud läggs inget nytt


def _out(r: dict, t: float | None) -> float:
    """Färdig tid. None: klippets slut."""
    if t is None:
        return recipe.length(r)
    return recipe_ass.out_time(float(t), recipe.kept_pieces(r), bool(r.get("cold_open")))


def _whole(r: dict, t: dict) -> bool:
    """Textlagret syns genom hela klippet, som en rubrik."""
    begins = _out(r, t.get("start") or 0) <= effekter._begin(r) + 0.5
    return begins and _out(r, t.get("end")) >= recipe.length(r) - 0.5


def _texts(r: dict) -> list[dict]:
    """Rubriken och kampanjens lager har en role."""
    texts = (t for t in r["tracks"] if t.get("type") == "text" and not t.get("role"))
    return [t for t in texts if t.get("group") != effekter.GROUP]


def headlines(r: dict) -> list[dict]:
    return [t for t in _texts(r) if _whole(r, t)]


def times(r: dict) -> list[tuple[float, float]]:
    """När de korta texterna syns, i färdig tid. Då poppar inget annat upp."""
    short = (t for t in _texts(r) if not _whole(r, t))
    return [(_out(r, t.get("start") or 0), _out(r, t.get("end"))) for t in short]


def sounds(r: dict) -> list[tuple[str, float]]:
    """Effektljuden: filen och starten i färdig tid."""
    folder = f"{effektljud.FOLDER}/"
    own = (t for t in r["tracks"] if t["type"] == "sfx" and t.get("group") != effekter.GROUP)
    return [
        (t["src"].removeprefix(folder), _out(r, t.get("start") or 0))
        for t in own
        if t["src"].startswith(folder)
    ]


def without_copies(r: dict, new: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Ljuden i new (starten från source.in) som inte ligger intill ett eget: hans ändrade ljud blir aldrig två."""
    own = [at for _, at in sounds(r)]
    return [s for s in new if all(abs(_out(r, s[1]) - at) > SOUND_S for at in own)]
