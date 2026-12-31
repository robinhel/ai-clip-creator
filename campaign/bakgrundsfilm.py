"""Bakgrundsfilmer för läget split: bollar som blir fler, en boll i ringar, en pendelvåg och en bil.

python -m campaign backgrounds lägger in filmerna som saknas i biblioteket (bakgrunder.folder). Filmerna i FILMS
ritas med kod. Fast frö: samma kommando ger samma film. Rörelsen räknas i 1080x960 och ritas i vald bredd. Bilen
(CAR) är en färdig film som kopieras.
"""

from __future__ import annotations

import copy
import os
import shutil
import subprocess
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import bakgrunder
from .media import need

FPS = 30
SECONDS = 60.0
W, H = 1080, 960
CENTER = np.array([W / 2, H / 2])
SHIFT = 4  # cv2 ritar med 1/16 pixel, annars hackar långsamma rörelser


@dataclass(frozen=True)
class Palette:
    """Färger i RGB: bakgrunden uppe och nere, och färgerna som bollarna går mellan."""

    top: tuple[int, int, int]
    bottom: tuple[int, int, int]
    colors: tuple[tuple[int, int, int], ...]

    def color(self, phase: float) -> np.ndarray:
        """Färgen vid phase (ett varv = 1), mjukt mellan färgerna. BGR för cv2."""
        at = phase % 1 * len(self.colors)
        i = int(at)
        a, b = self.colors[i % len(self.colors)], self.colors[(i + 1) % len(self.colors)]
        return (np.array(a) + (np.array(b) - np.array(a)) * (at - i))[::-1]


PALETTES = (
    Palette(
        (22, 24, 58),
        (44, 24, 78),
        (
            (255, 82, 119),
            (255, 176, 58),
            (255, 236, 92),
            (64, 224, 178),
            (74, 158, 255),
            (178, 108, 255),
        ),
    ),
    Palette(
        (10, 40, 52),
        (14, 26, 60),
        ((0, 229, 255), (92, 255, 170), (214, 255, 92), (255, 150, 84), (255, 96, 178)),
    ),
)
# svart botten, och en färg per ring från den innersta till den yttersta
RING_PALETTES = (
    Palette((0, 0, 0), (0, 0, 0), ((255, 92, 30), (255, 158, 40), (255, 206, 64), (255, 246, 160))),
    Palette(
        (0, 0, 0), (0, 0, 0), ((255, 40, 130), (176, 72, 255), (64, 140, 255), (120, 255, 236))
    ),
)


class Canvas:
    """En bildruta med bakgrund, spår som tonar bort, sken runt spåren och mjuka former."""

    def __init__(self, palette: Palette, width: int) -> None:
        self.palette = palette
        self.scale = width / W
        height = round(H * self.scale)
        ramp = np.linspace(0, 1, height)[:, None, None]
        top, bottom = np.array(palette.top[::-1]), np.array(palette.bottom[::-1])
        # brus på en halv nivå, annars blir övertoningen randig
        noise = np.random.default_rng(0).random((height, width, 1)) - 0.5
        self.back = np.round(top + (bottom - top) * ramp + noise).clip(0, 255).astype(np.uint8)
        self.trail = np.zeros_like(self.back)
        self.fade = np.floor(np.arange(256) * 0.84).astype(np.uint8)  # golv, så att spåret når noll
        self.frame = self.back.copy()

    def _points(self, points: np.ndarray) -> np.ndarray:
        return np.round(np.asarray(points) * self.scale * (1 << SHIFT)).astype(np.int32)

    def _width(self, value: float) -> int:
        return max(1, round(value * self.scale))

    def smear(self, a: np.ndarray, b: np.ndarray, radius: float, color: np.ndarray) -> None:
        """Spåret efter en boll som gick från a till b."""
        p, q = self._points(np.stack([a, b])).tolist()
        cv2.line(
            self.trail,
            p,
            q,
            (color * 0.42).tolist(),
            self._width(radius * 1.7),
            cv2.LINE_AA,
            SHIFT,
        )

    def flush(self) -> None:
        """Lägg bakgrund, spår och sken i frame. Det som ritas efteråt hamnar ovanpå."""
        self.frame = self.back
        for shrink, blur in ((3, 6), (8, 40)):  # suddat spår utan synliga steg, och ett brett sken
            self.frame = cv2.add(self.frame, self._blurred(shrink, blur))
        self.trail = cv2.LUT(self.trail, self.fade)

    def _blurred(self, shrink: int, blur: float) -> np.ndarray:
        """Spåret suddat, räknat i en mindre bild eftersom det går fortare."""
        height, width = self.trail.shape[:2]
        small = cv2.resize(
            self.trail, (width // shrink, height // shrink), interpolation=cv2.INTER_AREA
        )
        small = cv2.GaussianBlur(small, (0, 0), blur * self.scale / shrink + 0.3)
        return cv2.resize(small, (width, height), interpolation=cv2.INTER_LINEAR)

    def dot(self, at: np.ndarray, radius: float, color: np.ndarray) -> None:
        for offset, size, shade in (
            (0.0, 1.0, 0.0),
            (-0.3, 0.32, 0.55),
        ):  # bollen och en ljus fläck
            point = self._points(at + offset * radius).tolist()
            r = round(radius * size * self.scale * (1 << SHIFT))
            bgr = (color + (255 - color) * shade).tolist()
            cv2.circle(self.frame, point, r, bgr, -1, cv2.LINE_AA, SHIFT)

    def lines(
        self, points: np.ndarray, width: float, color: np.ndarray, closed: bool = False
    ) -> None:
        cv2.polylines(
            self.frame,
            [self._points(points)],
            closed,
            color.tolist(),
            self._width(width),
            cv2.LINE_AA,
            SHIFT,
        )

    def fill(self, shapes: list[np.ndarray], color: np.ndarray) -> None:
        """Fyllda ytor, eftersom en tjock linje i många delar blir taggig och bara kan ha hela pixlar i bredd."""
        cv2.fillPoly(
            self.frame, [self._points(p) for p in shapes], color.tolist(), cv2.LINE_AA, SHIFT
        )


# ---------- bollar som blir fler ----------


def _turned(v: np.ndarray, angle: float) -> np.ndarray:
    c, s = np.cos(angle), np.sin(angle)
    return np.array([c * v[0] - s * v[1], s * v[0] + c * v[1]])


class Balls:
    """Bollar i en ruta. En fullvuxen boll som träffar en vägg delar sig i två mindre, som växer upp igen."""

    MARGIN = 34.0
    LOW = np.array([MARGIN, MARGIN])
    HIGH = np.array([W - MARGIN, H - MARGIN])
    SPEED = 640.0
    CAP = 180
    GROW_S = 1.35  # så länge växer en ny boll innan den kan dela sig
    SUBSTEPS = 4

    def __init__(self, rng: np.random.Generator) -> None:
        self.rng = rng
        self.pos = CENTER[None].copy()
        self.vel = _turned(np.array([self.SPEED, 0.0]), rng.uniform(0.2, 0.6))[None]
        self.age = np.array([self.GROW_S])
        self.hue = np.array([rng.random()])
        self.size = self._goal()
        self.hits: list[
            tuple[np.ndarray, int, float]
        ] = []  # plats, axel, färg: senaste stegets väggträffar

    def _goal(self) -> float:
        """Fler bollar blir mindre, så att de tillsammans aldrig fyller rutan."""
        area = float(np.prod(self.HIGH - self.LOW))
        return min(48.0, float(np.sqrt(0.2 * area / (np.pi * len(self.pos)))))

    def radii(self) -> np.ndarray:
        return self.size * (0.7 + 0.3 * np.minimum(1.0, self.age / self.GROW_S))

    def step(self, dt: float) -> None:
        self.hits = []
        for _ in range(self.SUBSTEPS):
            self._substep(dt / self.SUBSTEPS)

    def _substep(self, dt: float) -> None:
        self.age += dt
        self.size += (self._goal() - self.size) * min(1.0, 2.5 * dt)
        self.pos += self.vel * dt
        self._collide()
        self._even_speed(dt)
        self._walls()

    def _even_speed(self, dt: float) -> None:
        """Krockar ändrar farten. Den går mjukt tillbaka, och ingen boll står nästan still eller rusar."""
        speed = np.linalg.norm(self.vel, axis=1, keepdims=True)
        wanted = speed + (self.SPEED - speed) * min(1.0, 3 * dt)
        self.vel *= np.clip(wanted, 0.5 * self.SPEED, 1.6 * self.SPEED) / np.maximum(speed, 1e-6)

    def _collide(self) -> None:
        """Elastisk krock mellan bollar som närmar sig varandra. Ingen knuffas i sidled, så inget darrar."""
        radii = self.radii()
        gap = self.pos[:, None] - self.pos[None]
        near = (gap**2).sum(2) < (radii[:, None] + radii[None]) ** 2
        for i, j in np.argwhere(np.triu(near, 1)):
            n = gap[i, j]
            length = np.hypot(*n)
            if length < 1e-6:
                continue
            n = n / length
            closing = float((self.vel[i] - self.vel[j]) @ n)
            if closing < 0:
                self.vel[i] -= closing * n
                self.vel[j] += closing * n

    def _walls(self) -> None:
        radii = self.radii()
        for i in range(len(self.pos)):
            for axis in (0, 1):
                low, high = self.LOW[axis] + radii[i], self.HIGH[axis] - radii[i]
                inward = 1 if self.pos[i, axis] < low else -1 if self.pos[i, axis] > high else 0
                if not inward:
                    continue
                self.pos[i, axis] = low if inward > 0 else high
                if self.vel[i, axis] * inward < 0:
                    self._bounce(i, axis, inward)

    def _bounce(self, i: int, axis: int, inward: int) -> None:
        self.vel[i, axis] *= -1
        edge = self.pos[i].copy()
        edge[axis] = self.LOW[axis] if inward > 0 else self.HIGH[axis]
        self.hits.append((edge, axis, self.hue[i]))
        if self.age[i] >= self.GROW_S and len(self.pos) < self.CAP:
            spread = self.rng.uniform(0.25, 0.6)
            child = self._away(_turned(self.vel[i], -spread), axis, inward)
            self.vel[i] = _turned(self.vel[i], spread)
            self.age[i] = 0.0
            self.pos = np.vstack([self.pos, self.pos[i]])
            self.vel = np.vstack([self.vel, child])
            self.age = np.append(self.age, 0.0)
            self.hue = np.append(self.hue, self.hue[i] + self.rng.uniform(0.06, 0.16))
        self.vel[i] = self._away(self.vel[i], axis, inward)

    @staticmethod
    def _away(v: np.ndarray, axis: int, inward: int) -> np.ndarray:
        """Riktningen bort från väggen med samma fart, aldrig nästan längs med den."""
        speed = np.hypot(*v)
        v = v.copy()
        v[axis] = inward * max(abs(v[axis]), 0.3 * speed)
        return v * speed / np.hypot(*v)


CYCLE_S = 20.0
GATHER_S = 1.5  # så länge dras bollarna ihop till en, innan det börjar om


def _draw_balls(canvas: Canvas, balls: Balls, moves: np.ndarray, radii: np.ndarray) -> None:
    """moves är varje bolls plats i förra bilden och i den här."""
    palette = canvas.palette
    colors = [palette.color(hue) for hue in balls.hue]
    for (a, b), radius, color in zip(moves, radii, colors, strict=True):
        canvas.smear(a, b, radius, color * min(1.0, radius / 30))  # svagare när det är trångt
    for edge, axis, hue in balls.hits:  # väggen lyser till där bollen slog i
        along = np.zeros(2)
        along[1 - axis] = 34
        canvas.smear(
            np.clip(edge - along, balls.LOW, balls.HIGH),
            np.clip(edge + along, balls.LOW, balls.HIGH),
            6,
            palette.color(hue) * 1.8,
        )
    canvas.flush()
    (x0, y0), (x1, y1) = balls.LOW, balls.HIGH
    canvas.lines(
        np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1)]),
        4,
        np.array([168.0, 140.0, 140.0]),
        closed=True,
    )
    for at, radius, color in zip(moves[:, 1], radii, colors, strict=True):
        canvas.dot(at, radius, color)


def balls(
    palette: Palette, seed: int, seconds: float = SECONDS, width: int = W
) -> Iterator[np.ndarray]:
    """Varven slutar med nästa varvs första boll i mitten, så att filmen går runt utan hopp."""
    rng, canvas = np.random.default_rng(seed), Canvas(palette, width)
    total = round(seconds * FPS)
    rounds = max(1, round(seconds / CYCLE_S))
    boxes = [Balls(rng) for _ in range(rounds)]
    firsts = [(box.size, palette.color(box.hue[0])) for box in boxes]
    for n, box in enumerate(boxes):
        length = total * (n + 1) // rounds - total * n // rounds
        gather = min(round(GATHER_S * FPS), length // 2)
        size, color = firsts[(n + 1) % rounds]
        shown = box.pos.copy()
        for i in range(length):
            share = max(0.0, 1 - (length - i) / gather)
            ease = share**3 * (share * (share * 6 - 15) + 10)
            c, s = np.cos(1.4 * ease), np.sin(1.4 * ease)
            radii = box.radii() * (1 - 0.4 * ease)
            before = shown
            shown = CENTER + (box.pos - CENTER) * (1 - ease) @ np.array([[c, s], [-s, c]])
            shown = np.clip(shown, box.LOW + radii[:, None], box.HIGH - radii[:, None])
            if ease:
                box.hits = []
            start = np.vstack([before, shown[len(before) :]])  # nya bollar börjar där de är
            _draw_balls(canvas, box, np.stack([start, shown], axis=1), radii)
            if ease:
                canvas.dot(CENTER, size * ease, color)
            yield canvas.frame
            box.step(1 / FPS)


# ---------- en boll i ringar ----------


RING_CENTER = np.array(
    [W / 2, H / 2 + 30]
)  # rubrikens ruta täcker det översta, så mitten ligger lågt
LAP_S = 30.0  # ett varv: från innersta ringen till fri, och ringarna byggs upp igen
BREAK_S = 2.25  # en ring går sönder ungefär så ofta
SLACK_S = 0.75  # och högst så mycket före eller efter sin tid
BUILD_S = 1.8  # så länge byggs nästa varvs ringar i slutet av varvet
SHARD_S = 0.9  # så länge syns bitarna av en trasig ring
LINES = 4  # smala linjer i varje ring, breda nog att överleva TikToks komprimering
LINE_FILL = 0.72  # så stor del av linjens plats som är färg


class Rings:
    """En boll med tyngdkraft inne i ringar som snurrar. Går den ut genom en öppning spricker ringen, och de som
    är kvar blir tjockare och kryper inåt. Platsen räknas från mitten."""

    BALL = 22.0
    COUNT = 12
    INNER = 105.0  # den innersta ringens insida
    OUTER = 552.0  # den yttersta ringens utsida, strax utanför bilden
    GRAVITY = 520.0
    SUBSTEPS = 6

    def __init__(self, seed: tuple[int, ...]) -> None:
        rng = self.rng = np.random.default_rng(seed)
        self.pos = np.zeros(2)
        self.vel = _turned(np.array([430.0, 0.0]), rng.uniform(-2.4, -0.8))
        self.broken = 0  # ringarna före den här är trasiga och står kvar där de sprack
        self.angle = rng.uniform(0, 2 * np.pi, self.COUNT)  # öppningens mitt
        self.spin = rng.uniform(0.5, 1.3, self.COUNT) * np.where(np.arange(self.COUNT) % 2, -1, 1)
        self.gap = np.linspace(1.15, 0.8, self.COUNT)  # öppningens bredd i radianer
        self.inner, self.width = self._goal()

    def _goal(self) -> tuple[np.ndarray, np.ndarray]:
        """Insida och bredd för ringarna som är kvar. De fyller bilden så länge de räcker."""
        left = self.COUNT - self.broken
        first = self.INNER + 17 * self.broken
        pitch = min(80.0, (self.OUTER - first) / (left - 0.24))
        return first + pitch * np.arange(left), np.full(left, 0.76 * pitch)

    def step(self, dt: float) -> None:
        for _ in range(self.SUBSTEPS):
            self._substep(dt / self.SUBSTEPS)

    def _substep(self, dt: float) -> None:
        self.pos = self.pos + self.vel * dt
        if self.broken == self.COUNT:
            return  # fri: rakt ut ur bilden
        self.vel = self.vel + np.array([0.0, self.GRAVITY * dt])
        left = slice(self.broken, None)
        self.angle[left] += self.spin[left] * dt
        for now, goal in zip((self.inner, self.width), self._goal(), strict=True):
            now[left] += (goal - now[left]) * 5 * dt
        self._touch()

    def _touch(self) -> None:
        i, distance = self.broken, float(np.hypot(*self.pos))
        if distance + self.BALL < self.inner[i]:
            return
        n = self.pos / distance
        off = (np.arctan2(n[1], n[0]) - self.angle[i] + np.pi) % (2 * np.pi) - np.pi
        if abs(off) < self.gap[i] / 2 - self.BALL / self.inner[i]:  # hela bollen ryms i öppningen
            self.broken += 1
            return
        self.pos = n * (self.inner[i] - self.BALL)
        if self.vel @ n > 0:
            self.vel = self._bounced(n)

    def _bounced(self, n: np.ndarray) -> np.ndarray:
        """Studsen med energin kvar och lite slump. Alltid tydligt inåt, så att bollen aldrig rullar längs ringen."""
        v = _turned(self.vel - 2 * (self.vel @ n) * n, self.rng.uniform(-0.12, 0.12))
        side = np.array([-n[1], n[0]])
        inward = max(-(v @ n), 0.45 * np.hypot(*v))
        v = side * (v @ side) - n * inward
        middle = 520.0 + 25 * self.broken  # farten i mitten, högre när rummet är större
        speed = np.sqrt(max(middle**2 + 2 * self.GRAVITY * self.pos[1], 300.0**2))
        return v * speed / np.hypot(*v)


def ring_lap(*seed: int) -> list[Rings]:
    """Ett varv, en Rings per bildruta. Slumpen prövas om tills varje ring går sönder i sin tid."""
    starts = (Rings((*seed, attempt)) for attempt in range(50))
    lap = next(filter(None, (_escape([start], seed) for start in starts)), None)
    if lap is None:
        raise RuntimeError(f"The ball never gets out with seed {seed}.")
    while len(lap) < round(LAP_S * FPS):
        lap.append(_next(lap[-1]))
    return lap


def _next(world: Rings) -> Rings:
    world = copy.deepcopy(world)
    world.step(1 / FPS)
    return world


def _escape(lap: list[Rings], seed: tuple[int, ...]) -> list[Rings] | None:
    """Varvet från lap tills bollen är ute, eller None när den inte kommer ut i tid härifrån."""
    ring = lap[-1].broken
    if ring == Rings.COUNT:
        return lap
    ways = (_way_out(lap, (*seed, ring, attempt)) for attempt in range(40))
    return next(filter(None, (_escape(way, seed) for way in ways if way)), None)


def _way_out(lap: list[Rings], seed: tuple[int, ...]) -> list[Rings] | None:
    """lap fram till att nästa ring går sönder, eller None när det sker för tidigt, för sent eller två på en gång."""
    ring = lap[-1].broken
    due = (ring + 1) * BREAK_S
    world = copy.deepcopy(lap[-1])
    world.rng = np.random.default_rng(seed)
    way = [*lap[:-1], world]
    while way[-1].broken == ring and len(way) <= (due + SLACK_S) * FPS:
        way.append(_next(way[-1]))
    in_time = len(way) > (due - SLACK_S) * FPS
    return way if in_time and way[-1].broken == ring + 1 else None


def _band(inner: float, outer: float, start: float, end: float) -> np.ndarray:
    """En bit av en ring runt origo, från vinkeln start till end, med raka ändar."""
    at = np.linspace(start, end, max(2, round((end - start) * 40)))
    way = np.stack([np.cos(at), np.sin(at)], axis=1)
    return np.vstack([way * outer, way[::-1] * inner])


def _ring_color(canvas: Canvas, i: int) -> np.ndarray:
    span = (len(canvas.palette.colors) - 1) / len(canvas.palette.colors)
    return canvas.palette.color(span * i / (Rings.COUNT - 1))


def _draw_ring(canvas: Canvas, world: Rings, i: int, share: float = 1.0) -> None:
    """Ringen som LINES smala band. share är hur stor del som är ritad när ringen byggs upp."""
    start = world.angle[i] + world.gap[i] / 2
    end = start + (2 * np.pi - world.gap[i]) * share
    pitch = world.width[i] / (LINES - 1 + LINE_FILL)
    inner = world.inner[i] + pitch * np.arange(LINES)
    bands = [RING_CENTER + _band(r, r + pitch * LINE_FILL, start, end) for r in inner]
    canvas.fill(bands, _ring_color(canvas, i))


def _draw_shards(canvas: Canvas, world: Rings, i: int, age: float) -> None:
    """Bitarna av en trasig ring: de blixtrar till, slungas ut, faller och krymper bort."""
    rng, count = np.random.default_rng(i), 16
    size = (2 * np.pi - world.gap[i]) / count
    inner, outer = world.inner[i], world.inner[i] + world.width[i]
    left = 1 - age / SHARD_S
    color = _ring_color(canvas, i)
    for n in range(count):
        at = world.angle[i] + world.gap[i] / 2 + size * (n + 0.5)
        way = np.array([np.cos(at), np.sin(at)])
        middle = way * (inner + outer) / 2
        piece = _band(inner, outer, at - size * 0.46, at + size * 0.46) - middle
        turn = rng.uniform(-3, 3) * age
        c, s = np.cos(turn), np.sin(turn)
        turned = piece * left**0.5 @ np.array([[c, s], [-s, c]])
        moved = middle + way * rng.uniform(60, 240) * age + np.array([0.0, 450 * age**2])
        canvas.fill([RING_CENTER + moved + turned], color + (255 - color) * left)


WHITE = np.array([255.0, 255.0, 255.0])


def _draw_lap(canvas: Canvas, lap: list[Rings], i: int) -> None:
    world, before = lap[i], lap[max(0, i - 1)]
    if i:
        canvas.smear(RING_CENTER + before.pos, RING_CENTER + world.pos, world.BALL, WHITE)
    canvas.flush()
    for ring in range(world.broken, world.COUNT):
        _draw_ring(canvas, world, ring)
    recent = lap[max(0, i - FPS) : i]
    for ring in range(recent[0].broken if recent else 0, world.broken):
        age = sum(w.broken > ring for w in recent) / FPS
        if age < SHARD_S:
            _draw_shards(canvas, world, ring, age)
    canvas.dot(RING_CENTER + world.pos, world.BALL, WHITE)


def _draw_build(canvas: Canvas, first: Rings, left: float) -> None:
    """Nästa varvs ringar växer fram inifrån och ut, left sekunder före varvets första bild first."""
    world = copy.copy(first)
    world.angle = first.angle - first.spin * left
    for ring in range(world.COUNT):
        share = min(1.0, (BUILD_S - left - 0.1 * ring) / 0.5)
        if share > 0:
            _draw_ring(canvas, world, ring, share)
    if left < 0.6:  # bollen växer fram sist
        canvas.dot(RING_CENTER, world.BALL * (1 - left / 0.6), WHITE)


def rings(
    palette: Palette, seed: int, seconds: float = SECONDS, width: int = W
) -> Iterator[np.ndarray]:
    """Hela varv går runt utan hopp, eftersom varvet slutar med att nästa varvs ringar byggs upp i farten."""
    canvas, length = Canvas(palette, width), round(LAP_S * FPS)
    total = round(seconds * FPS)
    count = -(-total // length)
    laps = [ring_lap(seed, n) for n in range(count)]
    for frame in range(total):
        n, i = divmod(frame, length)
        _draw_lap(canvas, laps[n], i)
        left = (length - i) / FPS
        if left <= BUILD_S:
            _draw_build(canvas, laps[(n + 1) % count][0], left)
        yield canvas.frame


# ---------- pendelvåg ----------

PENDULUMS = 22
SWINGS = 16  # den långsammaste pendelns hela svängar under filmen. Nästa gör en till, och så vidare


def pendulum_offsets(t: float, seconds: float) -> np.ndarray:
    """Pendlarnas utslag från mitten, sedda uppifrån. Alla gör ett helt antal svängar, så filmen går runt."""
    return 370 * np.cos(2 * np.pi * (SWINGS + np.arange(PENDULUMS)) * t / seconds)


def pendulums(
    palette: Palette, seed: int, seconds: float = SECONDS, width: int = W
) -> Iterator[np.ndarray]:
    canvas = Canvas(palette, width)
    shift = np.random.default_rng(seed).random()
    x = np.linspace(70, W - 70, PENDULUMS)
    colors = [palette.color(shift + 0.8 * i / PENDULUMS) for i in range(PENDULUMS)]
    grey = np.array([150.0, 125.0, 125.0])
    before = pendulum_offsets(-1 / FPS, seconds)
    for i in range(round(seconds * FPS)):
        now = pendulum_offsets(i / FPS, seconds)
        ends = np.stack([x, H / 2 + now], axis=1)
        for a, b, color in zip(np.stack([x, H / 2 + before], axis=1), ends, colors, strict=True):
            canvas.smear(a, b, 19, color)
        canvas.flush()
        for end, color in zip(ends, colors, strict=True):
            canvas.lines(np.array([(end[0], H / 2), end]), 2, 0.45 * color + 0.2 * grey)
        canvas.lines(np.array([(36, H / 2), (W - 36, H / 2)]), 5, grey)
        for end, color in zip(ends, colors, strict=True):
            canvas.dot(end, 20, color)
        yield canvas.frame
        before = now


# ---------- filerna ----------

FILMS = {
    f"{name}-{n + 1}.mp4": (draw, palette, n + 1)
    for name, draw, palettes in (
        ("bouncing-balls", balls, PALETTES),
        ("rings", rings, RING_PALETTES),
        ("pendulums", pendulums, PALETTES),
    )
    for n, palette in enumerate(palettes)
}

# gjord i Blender, källan är /Volumes/SSD/klipp.noindex/delad-skarm-bil/bil.py
CAR = Path(__file__).parent / "backgrounds" / "car-1.mp4"


@contextmanager
def _new_file(target: Path) -> Iterator[Path]:
    """En tmp-fil som blir target när allt gick bra. En fil som redan finns skrivs aldrig över."""
    tmp = target.with_name(f".film-{uuid.uuid4().hex}.mp4")  # punkt först: listas inte
    try:
        yield tmp
        with suppress(FileExistsError):
            os.link(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def write_film(target: Path, frames: Iterable[np.ndarray], width: int) -> None:
    """Skriv bildrutorna till en tyst h264-film, via en tmp-fil. En fil som redan finns skrivs aldrig över."""
    with _new_file(target) as tmp:
        cmd = [
            need("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{width}x{round(H * width / W)}", "-r", str(FPS), "-i", "-", "-an",
            "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709", "-color_primaries", "bt709",
            "-color_trc", "bt709", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-threads", "4", "-movflags", "+faststart", str(tmp),
        ]  # fmt: skip
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            assert process.stdin is not None and process.stderr is not None
            try:
                with suppress(BrokenPipeError):  # ffmpeg dog: felet läses nedan
                    for frame in frames:
                        process.stdin.write(frame.tobytes())
                with suppress(BrokenPipeError):
                    process.stdin.close()
            except BaseException:
                process.kill()
                raise
            error = process.stderr.read().decode(errors="replace")
        if process.returncode != 0:
            raise RuntimeError(f"ffmpeg failed:\n{error[-1500:]}")


def make_missing(root: Path, seconds: float = SECONDS, width: int = W) -> list[Path]:
    """Rita filmerna i FILMS och kopiera in bilen, om de saknas i biblioteket. Filer som finns rörs inte."""
    base = bakgrunder.ensure_folder(root)
    made = []
    for name, (draw, palette, seed) in FILMS.items():
        target = base / name
        if target.exists():
            continue
        print(f"Making {name} ...", flush=True)
        write_film(target, draw(palette, seed, seconds, width), width)
        made.append(target)
    car = base / CAR.name
    if not car.exists():
        with _new_file(car) as tmp:
            shutil.copyfile(CAR, tmp)
        made.append(car)
    return made
