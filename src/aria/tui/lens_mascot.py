"""A black hole with gravitational lensing, drawn in ASCII and greys.

The light paths are traced once per size (Schwarzschild geometry, M = 1). That
gives, for every pixel, where on the accretion disk the ray came from, both the
direct image and the one bent over the hole. Each frame then only rotates the
disk texture, which is cheap.
"""

from functools import lru_cache
from math import cos, radians, sin

import numpy as np
from rich.segment import Segment
from rich.style import Style
from textual.color import Color
from textual.strip import Strip

from aria.tui.braille_mascot import SPEED, Palette

RAMP = " .:-=+*#%@"  # from dark to bright
SHADE_EDGES = (0.28, 0.62)  # brightness where dark grey gives way to light grey, then white
STAR_SHARE = 0.025

INCLINATION = radians(84)  # from the disk's axis; 90 is edge-on
ROLL = radians(-7)
HALF_HEIGHT = 15.0  # how many M the picture covers from the middle to the top
DISK_INNER, DISK_OUTER = 4.5, 44.0
STEP = 0.02
MAX_ANGLE = 2.6 * np.pi
SPIN = 10.0  # turns the relative state speeds into radians per second



class Lens:
    """What every pixel sees, found by following light backwards from the viewer."""

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        scale = 2 * HALF_HEIGHT / height
        x = (np.arange(width) - (width - 1) / 2) * scale
        y = ((height - 1) / 2 - np.arange(height)) * scale
        x, y = np.meshgrid(x, y)
        # Turn the picture a little so the disk isn't ruler-straight.
        x, y = x * cos(ROLL) - y * sin(ROLL), x * sin(ROLL) + y * cos(ROLL)
        self.hits = self._trace(x.ravel(), y.ravel())
        self.distance = np.hypot(x, y).ravel()

    @staticmethod
    def _trace(x: np.ndarray, y: np.ndarray) -> list[dict[str, np.ndarray]]:
        sin_i, cos_i = sin(INCLINATION), cos(INCLINATION)
        b = np.hypot(x, y)
        b = np.where(b == 0, 1e-6, b)
        tilt = y / b * sin_i  # height of the ray's sideways direction above the disk
        n = x.size

        u = np.zeros(n)  # 1 / radius
        w = 1 / b  # du / d(angle)
        active = np.ones(n, bool)
        slots = [
            {"radius": np.full(n, np.nan), "azimuth": np.full(n, np.nan)} for _ in range(2)
        ]
        crossings = np.zeros(n, int)

        def pull(u_, w_):  # the orbit equation u'' = -u + 3u^2
            return w_, -u_ + 3 * u_ * u_

        previous_side = np.full(n, cos_i)
        angle = 0.0
        while angle < MAX_ANGLE and active.any():
            k1 = pull(u, w)
            k2 = pull(u + STEP / 2 * k1[0], w + STEP / 2 * k1[1])
            k3 = pull(u + STEP / 2 * k2[0], w + STEP / 2 * k2[1])
            k4 = pull(u + STEP * k3[0], w + STEP * k3[1])
            new_u = u + STEP / 6 * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0])
            new_w = w + STEP / 6 * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1])
            new_u = np.where(active, new_u, u)
            new_w = np.where(active, new_w, w)
            new_angle = angle + STEP

            side = np.cos(new_angle) * cos_i + np.sin(new_angle) * tilt
            crossed = active & (side * previous_side < 0) & (new_u > 0)
            if crossed.any():
                at = np.flatnonzero(crossed)
                f = previous_side[at] / (previous_side[at] - side[at])
                phi = angle + f * STEP
                radius = 1 / np.maximum(u[at] + f * (new_u[at] - u[at]), 1e-9)
                px = radius * (np.cos(phi) * sin_i - np.sin(phi) * y[at] / b[at] * cos_i)
                py = radius * np.sin(phi) * x[at] / b[at]
                azimuth = np.arctan2(py, px)
                for number, slot in enumerate(slots):
                    pick = crossings[at] == number
                    slot["radius"][at[pick]] = radius[pick]
                    slot["azimuth"][at[pick]] = azimuth[pick]
                crossings[at] += 1

            previous_side = np.where(active, side, previous_side)
            u, w, angle = new_u, new_w, new_angle
            # Swallowed by the hole, or gone back out to space.
            active &= (u < 0.5) & (u > 0)
        return slots

    def intensity(self, t: float, speed: float) -> np.ndarray:
        """Brightness 0..1 for every pixel at time t."""
        light = np.zeros(self.width * self.height)
        for strength, slot in zip((1.0, 0.75), self.hits, strict=True):
            r, psi = slot["radius"], slot["azimuth"]
            seen = (r >= DISK_INNER) & (r <= DISK_OUTER)
            r, psi = r[seen], psi[seen]
            turn = psi - SPIN * speed * t * r**-1.5  # inner gas orbits faster
            streaks = 0.5 * np.sin(3 * turn + 2.1 * np.log(r)) + 0.5 * np.sin(5 * turn - 4 * np.log(r) + 1.3)
            texture = (0.72 + 0.28 * streaks) * (0.85 + 0.15 * np.sin(9 * r))
            falloff = (DISK_INNER / r) ** 1.5
            edge = np.clip((DISK_OUTER - r) / 10, 0, 1)
            speed_around = 1 / np.sqrt(r - 2)
            toward = -np.sin(psi) * sin(INCLINATION) * speed_around
            beam = np.sqrt(1 - speed_around**2) / (1 - toward)
            redshift = (1 - 2 / r) ** 0.8
            light[seen] += strength * texture * falloff * edge * redshift * beam**1.4
        return self._finish(light)

    def _finish(self, light: np.ndarray) -> np.ndarray:
        """Add a faint glow round the hole and the thin ring of light at the shadow's edge."""
        glow = 0.07 / (1 + (self.distance / 7) ** 2)
        ring = 0.55 * np.exp(-(((self.distance - 5.25) / 0.45) ** 2)) * (light < 0.05)
        disk = (1 - np.exp(-7.0 * light)) ** 1.4
        return np.clip(disk + glow + ring, 0, 1).reshape(self.height, self.width)


@lru_cache(maxsize=4)
def _lens(width: int, height: int) -> Lens:
    return Lens(width, 2 * height)


@lru_cache(maxsize=4)
def _speckle(width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    """Fixed per-cell jitter, so the picture looks stippled, and a few faint stars."""
    random = np.random.default_rng(7)
    jitter = (random.random((height, width)) - 0.5) * 0.14
    stars = np.where(random.random((height, width)) < STAR_SHARE, 0.12, 0.0)
    return jitter, stars


def frame(t: float, state: str, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    """Per cell, an index into RAMP and a shade 0 (dark grey) to 2 (white)."""
    rows = _lens(width, height).intensity(t, SPEED[state])
    brightness = rows.reshape(height, 2, width).mean(axis=1)
    jitter, stars = _speckle(width, height)
    brightness = np.maximum(brightness, stars)
    index = np.clip(np.floor((brightness + jitter) * (len(RAMP) - 1) + 0.5), 0, len(RAMP) - 1)
    shade = np.searchsorted(SHADE_EDGES, brightness)
    return index.astype(np.uint8), shade.astype(np.uint8)


def text(t: float, state: str, width: int, height: int) -> list[str]:
    """The frame without colour, one string per row."""
    index, _ = frame(t, state, width, height)
    return ["".join(RAMP[i] for i in row) for row in index]


@lru_cache(maxsize=8)
def _styles(palette: Palette) -> tuple[Style, ...]:
    bg, white = Color.parse(palette.background), Color.parse(palette.foreground)
    return tuple(
        Style(color=bg.blend(white, share).hex6, bgcolor=bg.hex6) for share in (0.30, 0.62, 1.0)
    )


def render_strips(t: float, state: str, width: int, height: int, palette: Palette) -> list[Strip]:
    index, shade = frame(t, state, width, height)
    styles = _styles(palette)
    strips = []
    for row in range(height):
        starts = np.flatnonzero(np.diff(shade[row], prepend=shade[row][0] + 1))
        ends = [*starts[1:], width]
        letters = "".join(RAMP[i] for i in index[row])
        segments = [
            Segment(letters[start:end], styles[shade[row][start]])
            for start, end in zip(starts, ends, strict=True)
        ]
        strips.append(Strip(segments, width))
    return strips
