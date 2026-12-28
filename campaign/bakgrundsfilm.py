"""Bakgrundsfilmer ritade med kod, för läget split: bollar som blir fler, en boll i ringar och en pendelvåg.

python -m campaign backgrounds gör filmerna i FILMS som saknas i biblioteket (bakgrunder.folder). Fast frö: samma
kommando ger samma film. Rörelsen räknas i 1080x960 och ritas i vald bredd.
"""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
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

    def arc(self, ring: Ring, width: float, color: np.ndarray) -> None:
        """En ring med öppning och runda ändar. Som fylld yta, eftersom en tjock linje i många delar blir taggig."""
        at = ring.angle + np.linspace(ring.gap / 2, 2 * np.pi - ring.gap / 2, 240)
        way = np.stack([np.cos(at), np.sin(at)], axis=1)
        inner, outer = (
            CENTER + way * (ring.radius - width / 2),
            CENTER + way * (ring.radius + width / 2),
        )
        shape = self._points(np.vstack([outer, inner[::-1]]))
        cv2.fillPoly(self.frame, [shape], color.tolist(), cv2.LINE_AA, SHIFT)
        for end in (0, -1):
            point = self._points((inner[end] + outer[end]) / 2).tolist()
            r = round(width / 2 * self.scale * (1 << SHIFT))
            cv2.circle(self.frame, point, r, color.tolist(), -1, cv2.LINE_AA, SHIFT)

    def toward_back(self, share: float) -> np.ndarray:
        """Bilden tonad mot tom bakgrund. share 1 är bara bakgrund."""
        return cv2.addWeighted(self.frame, 1 - share, self.back, share, 0)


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


@dataclass
class Ring:
    radius: float
    angle: float  # öppningens mitt
    spin: float  # radianer per sekund
    hue: float
    gap: float = 0.95  # öppningens bredd i radianer
    age: float = 0.0  # tid sedan ringen sprack


@dataclass
class Rings:
    """En boll med tyngdkraft inne i ringar som snurrar. Når den en öppning spricker ringen, de andra kryper
    inåt och en ny kommer till ytterst. Platsen räknas från mitten."""

    rng: np.random.Generator
    rings: list[Ring] = field(default_factory=list)
    burst: list[Ring] = field(default_factory=list)

    BALL = 20.0
    COUNT = 7
    INNER = 170.0
    STEP = 44.0
    GRAVITY = 520.0
    ENERGY = 0.5 * 640.0**2  # farten i mitten är 640
    SUBSTEPS = 6
    BURST_S = 0.6

    def __post_init__(self) -> None:
        self.pos = np.zeros(2)
        self.vel = _turned(np.array([500.0, 0.0]), self.rng.uniform(-2.4, -0.8))
        self.made = 0
        for i in range(self.COUNT):
            self._add(self.INNER + i * self.STEP)

    def _add(self, radius: float) -> None:
        spin = self.rng.uniform(0.7, 1.3) * (-1 if self.made % 2 else 1)
        self.rings.append(Ring(radius, self.rng.uniform(0, 2 * np.pi), spin, self.made * 0.09))
        self.made += 1

    def step(self, dt: float) -> None:
        for _ in range(self.SUBSTEPS):
            self._substep(dt / self.SUBSTEPS)

    def _substep(self, dt: float) -> None:
        for i, ring in enumerate(self.rings):
            ring.angle += ring.spin * dt
            ring.radius = max(self.INNER + i * self.STEP, ring.radius - 80 * dt)
        for ring in self.burst:
            ring.age += dt
            ring.radius += 90 * dt
        self.burst = [r for r in self.burst if r.age < self.BURST_S]
        self.vel[1] += self.GRAVITY * dt
        self.pos += self.vel * dt
        self._touch()

    def _touch(self) -> None:
        ring, distance = self.rings[0], float(np.hypot(*self.pos))
        if distance + self.BALL < ring.radius:
            return
        n = self.pos / distance
        off = (np.arctan2(n[1], n[0]) - ring.angle + np.pi) % (2 * np.pi) - np.pi
        if abs(off) < ring.gap / 2 - self.BALL / ring.radius:  # hela bollen går genom öppningen
            self.burst.append(self.rings.pop(0))
            self._add(self.rings[-1].radius + self.STEP)
            return
        self.pos = n * (ring.radius - self.BALL)
        if self.vel @ n > 0:
            self.vel = self._bounced(n)

    def _bounced(self, n: np.ndarray) -> np.ndarray:
        """Studsen med energin kvar och lite slump. Alltid tydligt inåt, så att bollen aldrig rullar längs ringen."""
        v = _turned(self.vel - 2 * (self.vel @ n) * n, self.rng.uniform(-0.12, 0.12))
        side = np.array([-n[1], n[0]])
        along = v @ side
        inward = max(-(v @ n), 0.45 * np.hypot(*v))
        v = side * along - n * inward
        speed = np.sqrt(max(2 * (self.ENERGY + self.GRAVITY * self.pos[1]), 300.0**2))
        return v * speed / np.hypot(*v)


def rings(
    palette: Palette, seed: int, seconds: float = SECONDS, width: int = W
) -> Iterator[np.ndarray]:
    world, canvas = Rings(np.random.default_rng(seed)), Canvas(palette, width)
    total, white = round(seconds * FPS), np.array([255.0, 255.0, 255.0])
    fade = min(FPS // 2, total // 2)  # slutet tonar ut, eftersom ringarna inte står som i början
    before = world.pos.copy()
    for i in range(total):
        color = palette.color(world.rings[0].hue + 0.5)
        canvas.smear(CENTER + before, CENTER + world.pos, world.BALL, color)
        canvas.flush()
        for ring in world.burst:
            left = 1 - ring.age / world.BURST_S
            back = canvas.back[0, 0].astype(float)
            canvas.arc(ring, 1 + 13 * left, back + (white - back) * left**2 * 0.8)
        for ring in world.rings:
            canvas.arc(ring, 11, palette.color(ring.hue))
        canvas.dot(CENTER + world.pos, world.BALL, 0.35 * color + 0.65 * white)
        yield canvas.toward_back(max(0.0, 1 - (total - i) / fade))
        before = world.pos.copy()
        world.step(1 / FPS)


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
    for name, draw in (("bouncing-balls", balls), ("rings", rings), ("pendulums", pendulums))
    for n, palette in enumerate(PALETTES)
}


def write_film(target: Path, frames: Iterable[np.ndarray], width: int) -> None:
    """Skriv bildrutorna till en tyst h264-film, via en tmp-fil. En fil som redan finns skrivs aldrig över."""
    tmp = target.with_name(f".film-{uuid.uuid4().hex}.mp4")  # punkt först: listas inte
    cmd = [
        need("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
        "-s", f"{width}x{round(H * width / W)}", "-r", str(FPS), "-i", "-", "-an",
        "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709", "-color_primaries", "bt709",
        "-color_trc", "bt709", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-threads", "4", "-movflags", "+faststart", str(tmp),
    ]  # fmt: skip
    try:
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
        with suppress(FileExistsError):
            os.link(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def make_missing(root: Path, seconds: float = SECONDS, width: int = W) -> list[Path]:
    """Gör filmerna i FILMS som saknas i biblioteket. Filer som finns rörs inte."""
    base = bakgrunder.ensure_folder(root)
    made = []
    for name, (draw, palette, seed) in FILMS.items():
        target = base / name
        if target.exists():
            continue
        print(f"Making {name} ...", flush=True)
        write_film(target, draw(palette, seed, seconds, width), width)
        made.append(target)
    return made
