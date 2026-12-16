"""ARIA's orbiting mascot in ANSI-colored terminal half-blocks."""

from functools import lru_cache
from math import atan2, cos, hypot, sin, tau

from rich.style import Style
from rich.text import Text
from textual.color import Color
from textual.widgets import Static

from aria.tui.theme import DIM, GREEN, LINE, RED, SURFACE, THEME

ACCENT = Color.parse(RED)
FOREGROUND = Color.parse(THEME.foreground)
PANEL = Color.parse(SURFACE)
SLATE = Color.parse(THEME.secondary)
LENS = SLATE.blend(Color.parse(GREEN), 0.42)

PALETTE = {
    "K": THEME.background,
    "a": PANEL.blend(SLATE, 0.22).hex6,
    "b": PANEL.blend(SLATE, 0.50).hex6,
    "c": PANEL.blend(ACCENT, 0.52).hex6,
    "R": RED,
    "H": ACCENT.blend(FOREGROUND, 0.64).hex6,
    "L": LENS.hex6,
    "W": THEME.foreground,
    "D": DIM,
    "s": LINE,
}

MASCOT_WIDTH = 31
FULL_HEIGHT = 30
MEDIUM_HEIGHT = 24
SHORT_HEIGHT = 18
INFALL_FRAMES = 36

DISK_TILT = 0.32
TILT_COS, TILT_SIN = cos(DISK_TILT), sin(DISK_TILT)
DISK_DEPTH = 0.29


def _infall(pixels: list[list[str]], centre_y: float, scale: float, frame: int) -> None:
    """Draw staggered particles that accelerate and curve toward the shadow."""
    centre_x = MASCOT_WIDTH // 2
    particle_count = {SHORT_HEIGHT: 16, MEDIUM_HEIGHT: 24, FULL_HEIGHT: 32}[len(pixels)]
    for index in range(particle_count):
        offset = (index * 13 % particle_count) / particle_count
        progress = (frame / INFALL_FRAMES + offset) % 1
        heading = index * 2.39996
        outer_radius = 1 + (index % 5) * 0.08

        # A faint dot behind the brighter head makes the direction of travel visible.
        for lag, colour in ((0.07, "s"), (0.0, "W" if index % 3 else "D")):
            life = progress - lag
            if life < 0:
                continue
            distance = outer_radius * (1 - life ** 1.55)
            angle = heading + 4.6 * life ** 1.8
            dx = cos(angle) * centre_x * distance
            dy = sin(angle) * (len(pixels) / 2) * distance
            x, y = round(centre_x + dx), round(centre_y + dy)
            if not (0 <= x < MASCOT_WIDTH and 0 <= y < len(pixels)):
                continue
            if hypot(dx, dy) < 7.5 * scale or pixels[y][x] in {"K", "W", "H"}:
                continue
            pixels[y][x] = colour


def _mascot(height: int, *, blink: bool = False, lift: int = 0, infall: int | None = None) -> list[str]:
    """Draw the photon ring and the near side of the disk over the shadow."""
    phase = 0.0 if infall is None else tau * infall / INFALL_FRAMES
    scale = height / 29
    horizontal_scale = 0.24 + 0.76 * scale
    centre_x = MASCOT_WIDTH // 2
    centre_y = (height - 1) / 2 - lift
    pixels = [["."] * MASCOT_WIDTH for _ in range(height)]

    for row in range(height):
        y = (row - centre_y) / scale
        for column in range(MASCOT_WIDTH):
            x = (column - centre_x) / horizontal_scale
            shell_radius = hypot(x, y * 0.94)
            u = x * TILT_COS - y * TILT_SIN
            v = x * TILT_SIN + y * TILT_COS
            disk_radius = hypot(u, v / DISK_DEPTH)

            colour = "."
            if shell_radius < 6.9:
                colour = "K"
            elif shell_radius < 7.9:
                colour = "H" if y < 2.2 else "R"
            elif shell_radius < 8.8:
                colour = "c" if y > -1 else "b"
            elif shell_radius < 9.7:
                colour = "D" if x < 4 and y < -4 else "a"
            elif shell_radius < 10.35 and y > 0:
                colour = "a"

            # Pad the headset near the horizon. The near side of the disk
            # crosses in front of both the face and the headset.
            if hypot((abs(x) - 8.0) * 1.45, (y + 0.1) * 0.78) < 2.05:
                colour = "D" if x < 0 or y < -0.7 else "b"

            if (v > 0 or shell_radius > 9.5) and 7.7 < disk_radius < 15.1:
                twist = 0.55 * cos(3 * atan2(v / DISK_DEPTH, u) - phase)
                band = abs(disk_radius - (11.5 + twist))
                if band < 1.25:
                    colour = "H" if v > 0 or u > 0 else "c"
                elif band < 2.35:
                    colour = "R" if v > 0 else "c"
                elif band < 3.25:
                    colour = "b"
                elif colour == ".":
                    colour = "a"
            pixels[row][column] = colour

    antenna_x = round(centre_x + 7.8 * horizontal_scale)
    antenna_top = round(centre_y - 12.2 * scale)
    antenna_base = round(centre_y - 3.3 * scale)
    for row in range(antenna_top + 1, antenna_base + 1):
        if pixels[row][antenna_x] in {".", "a", "b"}:
            pixels[row][antenna_x] = "b"
    pixels[antenna_top][antenna_x] = "L"

    if infall is None:
        _face(pixels, centre_y, scale, horizontal_scale, blink)
        if height == FULL_HEIGHT:
            for x, y in ((4, 8), (8, 4), (28, 6), (27, 23), (5, 24)):
                if pixels[y][x] == ".":
                    pixels[y][x] = "s"
    else:
        _infall(pixels, centre_y, scale, infall)

    return ["".join(row) for row in pixels]


def _face(
    pixels: list[list[str]], centre_y: float, scale: float, horizontal_scale: float, blink: bool
) -> None:
    centre_x = MASCOT_WIDTH // 2
    eye_row = round(centre_y - 1.6 * scale)
    offset = round(3.0 * horizontal_scale)
    for x in (centre_x - offset, centre_x + offset):
        if blink:
            pixels[eye_row][x - 1 : x + 1] = "LL"
        elif len(pixels) >= MEDIUM_HEIGHT:
            pixels[eye_row - 1][x - 1 : x + 1] = "WL"
            pixels[eye_row][x - 2 : x + 2] = "LKaL"
            pixels[eye_row + 1][x - 1 : x + 1] = "LL"
        else:
            pixels[eye_row][x - 1 : x + 1] = "WL"
            pixels[eye_row + 1][x] = "L"

    mouth_row = round(centre_y + 1.8 * scale)
    if len(pixels) == FULL_HEIGHT:
        pixels[mouth_row][centre_x - 2] = "L"
        pixels[mouth_row][centre_x + 2] = "L"
        pixels[mouth_row + 1][centre_x - 1 : centre_x + 2] = "LLL"
    else:
        pixels[mouth_row][centre_x] = "L"


@lru_cache(maxsize=None)
def _pixel_style(upper: str, lower: str) -> Style:
    return Style(color=PALETTE.get(upper), bgcolor=PALETTE.get(lower))


def render(pixels: list[str]) -> Text:
    """Draw an even number of pixel rows as half-block text."""
    text = Text(no_wrap=True)
    for upper_row, lower_row in zip(pixels[::2], pixels[1::2], strict=True):
        if text:
            text.append("\n")
        for upper, lower in zip(upper_row, lower_row, strict=True):
            if upper != ".":
                text.append("▀", _pixel_style(upper, lower))
            elif lower != ".":
                text.append("▄", _pixel_style(lower, "."))
            else:
                text.append(" ")
    return text


@lru_cache(maxsize=128)
def _frame(height: int, blink: bool = False, lift: int = 0, infall: int | None = None) -> Text:
    return render(_mascot(height, blink=blink, lift=lift, infall=infall))


class Mascot(Static):
    def __init__(self, height: int, *, id: str) -> None:
        super().__init__(_frame(height), id=id)
        self._pixel_height = height
        self._pose = (False, 0, None)

    def animate(self, elapsed: float, working: bool, *, motion: bool) -> None:
        if working:
            pose = (False, 0, int(elapsed * 10) % INFALL_FRAMES if motion else 0)
        else:
            cycle = elapsed % 4.8
            pose = (motion and 4.2 <= cycle < 4.4, int(motion and 4.0 <= cycle < 4.6), None)
        if pose != self._pose:
            self._pose = pose
            self.update(_frame(self._pixel_height, *pose), layout=False)
