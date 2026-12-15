"""Procedural braille black hole, shared by the widget and ANSI renderer."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby
from math import atan2, cos, hypot, sin, sqrt, tau

from rich.style import Style
from rich.segment import Segment
from rich.text import Span, Text
from textual.color import Color
from textual.strip import Strip

from aria.tui.theme import THEME

STATES = ("idle", "thinking", "working", "success", "error")
SPEED = dict(zip(STATES, (0.25, 2.45, 1.34, 0.78, 0.91), strict=True))
INFALL_SPEED = 1.4
# Two columns by four rows, in Unicode braille bit order.
DOTS = ((0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2), (0, 3), (1, 3))
DITHER = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
RING_RADIUS = 1.38
TUBE_RADIUS = 0.105
HORIZON = 1.015
TILT = 0.30
U_X, U_Y = cos(TILT), sin(TILT)
# v points toward the viewer and projects below the sphere at the near side.
OPENING = 0.41
V_X, V_Y, V_Z = OPENING * U_Y, -OPENING * U_X, sqrt(1 - OPENING**2)
N_X, N_Y, N_Z = -U_Y * V_Z, U_X * V_Z, OPENING
LIGHT = (-0.515, 0.626, 0.586)
RIM, RING, GREEN, RED, WHITE = range(1, 6)
SHADES = 5


@dataclass(frozen=True)
class Palette:
    background: str
    success: str
    error: str
    foreground: str

    @classmethod
    def from_theme(cls, theme=THEME) -> "Palette":
        return cls(theme.surface, theme.success, theme.error, theme.foreground)


DEFAULT_PALETTE = Palette.from_theme()


@lru_cache(maxsize=8)
def _colors(palette: Palette) -> tuple[Color, ...]:
    bg = Color.parse(palette.background)
    green, red, white = map(Color.parse, (palette.success, palette.error, palette.foreground))
    targets = (bg.blend(white, 0.76), white, green, red, white)
    return (bg,) + tuple(
        bg.blend(target, strength)
        for target in targets
        for strength in (0.36, 0.52, 0.68, 0.84, 1.0)
    )


def _shade(group: int, level: float) -> int:
    return (group - 1) * SHADES + 1 + min(SHADES - 1, int(max(0, level) * SHADES))


def _fall(progress: float, heading: float, outer: float, lift: float = 0.0) -> tuple[float, float, float]:
    """Wind rapidly inward and settle into the disk as the horizon approaches."""
    radius = outer - (outer - HORIZON) * progress**1.55
    angle = heading + 4.2 * progress**1.75
    along, across = radius * cos(angle), radius * sin(angle)
    lift *= (1 - progress)**1.6
    return (
        U_X*along + V_X*across + N_X*lift,
        U_Y*along + V_Y*across + N_Y*lift,
        V_Z*across + N_Z*lift,
    )


def _ray_torus(x: float, y: float, sphere_z: float) -> tuple[float, float, float] | None:
    """March an orthographic ray through the analytic torus distance field."""
    xy = x*x + y*y
    extent = (RING_RADIUS + TUBE_RADIUS)**2 - xy
    if extent <= 0:
        return None
    z = sqrt(extent)
    bound = max(-z, sphere_z)
    for _ in range(42):
        if z < bound:
            return None
        plane = x*N_X + y*N_Y + z*N_Z
        radial = sqrt(max(0, xy + z*z - plane*plane))
        distance = hypot(radial - RING_RADIUS, plane) - TUBE_RADIUS
        if distance < 0.003:
            # The torus normal points from its centerline to the hit.
            factor = 1 - RING_RADIUS / radial
            normal = (
                (x - plane*N_X)*factor + plane*N_X,
                (y - plane*N_Y)*factor + plane*N_Y,
                (z - plane*N_Z)*factor + plane*N_Z,
            )
            lambert = max(0.0, sum(a*b for a, b in zip(normal, LIGHT, strict=True))
                          / max(TUBE_RADIUS, hypot(*normal)))
            azimuth = atan2(x*V_X + y*V_Y + z*V_Z, x*U_X + y*U_Y)
            return z, lambert, azimuth
        z -= distance
    return None


def _mask(dot_colors: bytes | bytearray) -> tuple[int, int]:
    # Foreground color is shared by all dots in a braille cell. Bright small
    # features take priority when a cell straddles the ring or a candle.
    shade = max(dot_colors)
    if not shade:
        return 0, 0
    low = ((shade - 1) // SHADES) * SHADES + 1
    if shade >= _shade(WHITE, 0):
        low = _shade(GREEN, 0)
    bits = 0
    for dot, value in enumerate(dot_colors):
        if value >= low:
            bits |= 1 << dot
    return bits, shade


@dataclass(frozen=True)
class Raster:
    dots: bytes
    cells: tuple[tuple[int, int], ...]


class Scene:
    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        self.dot_w, self.dot_h = 2*w, 4*h
        self.step = 3.34 / min(self.dot_w, self.dot_h)
        self.origin_x = (self.dot_w - 1) / 2
        self.origin_y = (self.dot_h - 1) / 2
        self.depth = [-2.0] * (w*h*8)
        self.surface = bytearray(w*h*8)
        self.ring_cells: dict[int, float] = {}
        for row in range(h):
            for column in range(w):
                for bit, (dx, dy) in enumerate(DOTS):
                    px, py = column*2 + dx, row*4 + dy
                    x, y = (px - self.origin_x)*self.step, (self.origin_y - py)*self.step
                    self._project((row*w + column)*8 + bit, x, y, DITHER[py % 4][px % 4] / 16)
        self.raster = Raster(
            bytes(self.surface),
            tuple(_mask(self.surface[i:i+8]) for i in range(0, len(self.surface), 8)),
        )

    def _project(self, index: int, x: float, y: float, threshold: float) -> None:
        radius_sq = x*x + y*y
        z = sqrt(1 - radius_sq) if radius_sq < 1 else -2.0
        depth, color = z, 0
        if z >= 0:
            lambert = max(0, x*LIGHT[0] + y*LIGHT[1] + z*LIGHT[2])
            rim = (1-z)**1.7
            if rim > 0.49:
                if threshold < 0.45 + lambert*0.55 + rim*0.12:
                    color = _shade(RIM, 0.27 + 0.43*lambert + 0.33*rim)
        ring = _ray_torus(x, y, depth)
        if ring:
            depth, light, angle = ring
            if threshold < 0.66 + 0.34*light:
                color = _shade(RING, 0.38 + light*0.61)
                self.ring_cells[index//8] = angle
        self.depth[index] = depth
        self.surface[index] = color

    @staticmethod
    def _bit(px: int, py: int) -> int:
        if py % 4 == 3:
            return 6 + px % 2
        return py % 4 + 3*(px % 2)

    def _paint(self, raster: Raster, touched: dict[int, bytearray],
               px: int, py: int, z: float, color: int) -> None:
        if not (0 <= px < self.dot_w and 0 <= py < self.dot_h):
            return
        cell = (py//4)*self.w + px//2
        bit = self._bit(px, py)
        if z < self.depth[cell*8 + bit]:
            return
        if cell not in touched:
            touched[cell] = bytearray(raster.dots[cell*8:cell*8+8])
        touched[cell][bit] = color

    def _dust(self, t: float, raster: Raster, touched: dict[int, bytearray]) -> None:
        # Scatter points above and below the orbital plane, with uneven lifetimes.
        count = min(54, self.w + 14)
        for index in range(count):
            life = 1.30 + (index % 5)*0.17
            progress = (t/life + (index*0.618034)) % 1
            heading = index*2.399963
            outer = 1.6 + (index % 7)*0.11
            lift = (-1 if index % 2 else 1) * (0.43 + (index % 6)*0.14)
            for lag, brightness in ((0.105, 0.27), (0.052, 0.47), (0.0, 0.91)):
                sample = progress - lag
                if sample < 0 or progress > 0.985:
                    continue
                x, y, z = _fall(sample, heading, outer, lift)
                self._paint(
                    raster, touched, round(self.origin_x + x/self.step),
                    round(self.origin_y - y/self.step), z, _shade(WHITE, brightness),
                )

    def _candles(self, t: float, phase: float, state: str, pulse: bool,
                 raster: Raster, touched: dict[int, bytearray]) -> None:
        for number in range(6):
            heading = -number*tau/6
            size = 1.0
            if state == "thinking":
                progress = (t/(1.5 + 0.10*(number % 3)) + number/6) % 1
                if progress > 0.97:
                    continue
                world_x, world_y, world_z = _fall(progress, heading + t*0.18, 1.82)
                size = min(1.0, (1 - progress) * 2.8)
            else:
                angle = phase + heading
                along, across = cos(angle), sin(angle)
                world_x = RING_RADIUS*(U_X*along + V_X*across)
                world_y = RING_RADIUS*(U_Y*along + V_Y*across) + 0.08
                world_z = RING_RADIUS*V_Z*across
            x = round(self.origin_x + world_x/self.step)
            y = round(self.origin_y - world_y/self.step)
            wick = round(size * max(2, round(0.16/self.step)))
            body = round(size * max(2, round((0.10 + 0.025*(number % 3))/self.step)))
            half_width = round(size * max(1, round(0.043/self.step)))
            group = RED if number in (1, 4) else GREEN
            high = _shade(group, 1 if state == "working" and pulse else 0.44 + 0.35*size)
            low = _shade(group, 0.80 if state == "working" and pulse else 0.28 + 0.29*size)
            near_z = world_z if state == "thinking" else world_z + 0.13
            for py in range(max(0, y - body - wick), min(self.dot_h, y + wick + 1)):
                filled = y - body <= py <= y
                width = half_width if filled else 0
                for px in range(max(0, x - width), min(self.dot_w, x + width + 1)):
                    self._paint(raster, touched, px, py, near_z, high if filled else low)

    def frame(self, t: float, state: str, pulse: bool | None = None) -> list[tuple[int, int]]:
        if state not in STATES:
            raise ValueError(f"Unknown mascot state {state!r}")
        t = max(0.0, t)
        if pulse is None:
            pulse = state == "working" and int(t*11) % 5 in (0, 2)
        raster = self.raster
        cells = list(raster.cells)
        phase = SPEED[state]*t + 0.38
        low, high = _shade(RING, 0), _shade(RING, 1)
        glow = 2 if state == "success" else 1
        touched: dict[int, bytearray] = {}
        if state == "thinking":
            t *= INFALL_SPEED
            self._dust(t, raster, touched)
        self._candles(t, phase, state, pulse, raster, touched)
        for cell, dots in touched.items():
            cells[cell] = _mask(dots)
        for cell, angle in self.ring_cells.items():
            bits, color = cells[cell]
            if low <= color < high and cos(2*(angle - phase)) > 0.46:
                cells[cell] = bits, min(high, color + glow)
        if state == "error" and t < 0.44:
            offset = round(sin(t*57)*1.55*(1 - t/0.48))
            if offset:
                for i in range(0, len(cells), self.w):
                    row = cells[i:i+self.w]
                    blank = [(0, 0)] * abs(offset)
                    cells[i:i+self.w] = blank + row[:-offset] if offset > 0 else row[-offset:] + blank
        return cells


@lru_cache(maxsize=5)
def _scene(w: int, h: int) -> Scene:
    if w < 3 or h < 3:
        raise ValueError("Mascot needs at least 3 columns and 3 rows")
    return Scene(w, h)


def _glyph(bits: int) -> str:
    return chr(0x2800 + bits) if bits else " "


def render_text(t: float, state: str, w: int, h: int, palette: Palette = DEFAULT_PALETTE,
                *, pulse: bool | None = None) -> Text:
    """Return the same frame as a Rich renderable for a Textual widget."""
    cells = _scene(w, h).frame(t, state, pulse)
    styles = _styles(palette)
    lines = []
    spans = []
    for y in range(h):
        row = cells[y*w:(y+1)*w]
        lines.append("".join(_glyph(bits) for bits, _ in row))
        row_start = y*(w+1)
        run_start, previous = 0, 0
        for x, (_, color) in enumerate(row):
            if color != previous:
                if previous:
                    spans.append(Span(row_start + run_start, row_start + x, styles[previous]))
                run_start, previous = x, color
        if previous:
            spans.append(Span(row_start + run_start, row_start + w, styles[previous]))
    return Text("\n".join(lines), style=styles[0], spans=spans, no_wrap=True)


@lru_cache(maxsize=8)
def _styles(palette: Palette) -> tuple[Style, ...]:
    bg, *colors = _colors(palette)
    return (Style(bgcolor=bg.hex6),) + tuple(Style(color=color.hex6) for color in colors)


@lru_cache(maxsize=1024)
def _strip(row: tuple[tuple[int, int], ...], palette: Palette) -> Strip:
    styles = _styles(palette)
    segments = [
        Segment("".join(_glyph(bits) for bits, _ in run), styles[0] + styles[color])
        for color, run in groupby(row, key=lambda cell: cell[1])
    ]
    return Strip(segments, len(row))


def render_strips(t: float, state: str, w: int, h: int, palette: Palette, *, pulse: bool) -> list[Strip]:
    """Fast path for Textual, reusing unchanged rows without wrapping or parsing text."""
    cells = _scene(w, h).frame(t, state, pulse)
    return [_strip(tuple(cells[i:i+w]), palette) for i in range(0, len(cells), w)]


def _xterm_rgb(value: int) -> tuple[int, int, int]:
    if value >= 232:
        return (8 + (value - 232)*10,) * 3
    steps = (0, 95, 135, 175, 215, 255)
    index = value - 16
    return steps[index//36], steps[(index//6) % 6], steps[index % 6]


@lru_cache(maxsize=96)
def _ansi(color: Color, layer: int, use_256: bool) -> str:
    rgb = color.r, color.g, color.b
    if not use_256:
        return f"\x1b[{layer};2;{rgb[0]};{rgb[1]};{rgb[2]}m"
    closest = min(range(16, 256), key=lambda i: sum((a-b)**2 for a, b in zip(rgb, _xterm_rgb(i))))
    return f"\x1b[{layer};5;{closest}m"


def render(t: float, state: str, w: int, h: int) -> list[str]:
    """Pure truecolor ANSI frame with one string per terminal row."""
    return render_ansi(t, state, w, h)


def render_ansi(t: float, state: str, w: int, h: int, *, use_256: bool = False) -> list[str]:
    cells = _scene(w, h).frame(t, state)
    bg, *colors = _colors(DEFAULT_PALETTE)
    background = _ansi(bg, 48, use_256)
    foreground = [""] + [_ansi(color, 38, use_256) for color in colors]
    lines = []
    for i in range(0, len(cells), w):
        prev = 0
        row = [background]
        for bits, color in cells[i:i+w]:
            if color and color != prev:
                row.append(foreground[color])
                prev = color
            row.append(_glyph(bits))
        lines.append("".join(row) + "\x1b[0m")
    return lines
