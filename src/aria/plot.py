"""A line graph in braille characters, without colours or any library.

It returns cells that say what they are (gain, loss, zero line, label), and whoever shows
them picks the colours. Above or below the zero line says gain or loss without colour.
"""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

GAIN, LOSS, ZERO, LABEL, VALUE, CURSOR = "gain", "loss", "zero", "label", "value", "cursor"
MIN_WIDTH, MIN_HEIGHT = 20, 5

_BRAILLE = 0x2800
_DOTS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))


@dataclass(frozen=True)
class Cell:
    char: str = " "
    tone: str = ""
    wash: str = ""  # a light fill between the line and zero


@dataclass(frozen=True)
class Plot:
    rows: list[list[Cell]]
    columns: list[int]  # the column each value is drawn in

    def lines(self) -> list[str]:
        return ["".join(cell.char for cell in row).rstrip() for row in self.rows]

    def nearest(self, column: int) -> int | None:
        """Return which value is drawn nearest a column, the last one if several are."""
        if not self.columns:
            return None
        return min(
            range(len(self.columns)), key=lambda index: (abs(self.columns[index] - column), -index)
        )


def scale(low: float, high: float, height: int) -> tuple[float, int, int]:
    """Return a round step, and how many steps the scale goes below and above zero."""
    low, high = min(0.0, low), max(0.0, high)
    if high == low:
        low, high = -1.0, 1.0
    raw = max((high - low) / max(2, min(6, height // 3)), 1.0)
    size = 10.0 ** math.floor(math.log10(raw))
    step = next((size * part for part in (1, 2, 2.5, 5, 10) if size * part >= raw), size * 10)
    return step, math.floor(low / step), math.ceil(high / step)


def axis_money(value: float, compact: bool) -> str:
    if not value:
        return "0"
    if compact and abs(value) >= 1_000_000:
        return f"{value / 1_000_000:+g}M"
    if compact and abs(value) >= 1000:
        return f"{value / 1000:+g}K"
    return f"{value:+,.0f}" if value == int(value) else f"{value:+,.1f}"


def _sign(value: float) -> str:
    return GAIN if value > 0.004 else LOSS if value < -0.004 else ZERO


def _time_labels(left: datetime, right: datetime, width: int) -> list[tuple[int, str]]:
    """Return labels for the start, middle and end, as many as fit."""
    days = (right - left) / timedelta(days=1)
    if days <= 1.01:
        style = "%H:%M"
        names = [left, left + (right - left) / 2, right]
    else:
        # The right edge is usually the midnight after the last day.
        names = [left, left + (right - left) / 2, right - timedelta(seconds=1)]
        style = "%d %b" if names[0].year == names[2].year else "%d %b %y"
    texts = [moment.strftime(style) for moment in names]
    if days <= 1.01 and texts[2] == "00:00":
        texts[2] = "24:00"
    places = [0, (width - len(texts[1])) // 2, width - len(texts[2])]
    labels = list(zip(places, texts))
    if width < sum(map(len, texts)) + 4 or texts[1] in (texts[0], texts[2]):
        labels = [labels[0], labels[2]]
        if width < len(texts[0]) + len(texts[2]) + 2 or texts[0] == texts[2]:
            labels = labels[:1]
    return labels


def draw(
    times: list[datetime],
    values: list[float],
    left: datetime,
    right: datetime,
    width: int,
    height: int,
    *,
    cursor: int | None = None,
) -> Plot:
    """Draw ``values`` as steps from zero at ``left``. ``times`` must be in order."""
    if width < MIN_WIDTH or height < MIN_HEIGHT:
        return Plot([[Cell()] * max(width, 0) for _ in range(max(height, 0))], [])
    if right <= left:
        right = left + timedelta(minutes=1)
    plot_height = height - 1
    low, high = min([0.0, *values]), max([0.0, *values])
    step, first_step, last_step = scale(low, high, plot_height)
    bottom, top = first_step * step, last_step * step
    dot_rows = plot_height * 4

    def dot_row(value: float) -> int:
        return round((top - value) / (top - bottom) * (dot_rows - 1))

    ticks = [number * step for number in range(first_step, last_step + 1)]
    compact = max(abs(top), abs(bottom)) >= 10_000
    tick_labels = {tick: axis_money(tick, compact) for tick in ticks}
    gutter = max(map(len, tick_labels.values())) + 1
    end_text = axis_money(round(values[-1]), compact) if values else ""
    # The end value is labelled when there is room beside the line for it.
    margin = len(end_text) + 1 if end_text and width - gutter - len(end_text) >= 30 else 0
    plot_width = width - gutter - margin
    if plot_width < 4:
        return Plot([[Cell()] * width for _ in range(height)], [])
    dot_columns = plot_width * 2

    span = (right - left).total_seconds()

    def dot_column(moment: datetime) -> int:
        share = (moment - left).total_seconds() / span
        return min(dot_columns - 1, max(0, round(share * (dot_columns - 1))))

    drawn_at = [dot_column(moment) for moment in times]
    for index in range(1, len(drawn_at)):
        drawn_at[index] = max(drawn_at[index], drawn_at[index - 1])

    zero_dot = dot_row(0)
    zero_row = zero_dot // 4
    masks = [[0] * plot_width for _ in range(plot_height)]
    totals = [[0] * plot_width for _ in range(plot_height)]  # above zero counts up, below down
    ends = [0.0] * plot_width  # the value at the right of each column
    index, level = 0, 0.0
    for x in range(dot_columns):
        # A column with several trades is a vertical line through all of their values.
        reached = [level]
        while index < len(values) and drawn_at[index] <= x:
            level = values[index]
            reached.append(level)
            index += 1
        ends[x // 2] = level
        for y in range(dot_row(max(reached)), dot_row(min(reached)) + 1):
            masks[y // 4][x // 2] |= _DOTS[y % 4][x % 2]
            totals[y // 4][x // 2] += (y < zero_dot) - (y > zero_dot)

    grid = [[Cell() for _ in range(width)] for _ in range(height)]
    for row in range(plot_height):
        for column in range(plot_width):
            wash = ""
            end = ends[column]
            end_row = dot_row(end) // 4
            if end > 0 and end_row < row < zero_row:
                wash = GAIN
            elif end < 0 and zero_row < row < end_row:
                wash = LOSS
            if mask := masks[row][column]:
                total = totals[row][column]
                tone = GAIN if total > 0 else LOSS if total < 0 else ZERO
                cell = Cell(chr(_BRAILLE + mask), tone, wash)
            elif row == zero_row:
                cell = Cell("─", ZERO)
            else:
                cell = Cell(" ", "", wash)
            grid[row][gutter + column] = cell

    used: set[int] = set()
    # Zero first, so it is never the label that is left out.
    for tick in sorted(ticks, key=lambda value: value != 0):
        row = dot_row(tick) // 4
        if row in used:
            continue
        used.add(row)
        for column, char in enumerate(tick_labels[tick].rjust(gutter - 1)):
            grid[row][column] = Cell(char, LABEL)

    columns = [gutter + x // 2 for x in drawn_at]
    if values:
        last = values[-1]
        row = dot_row(last) // 4
        column = width - margin - 1
        grid[row][column] = Cell("●", _sign(last))
        if margin:
            for offset, char in enumerate(end_text, column + 2):
                grid[row][offset] = Cell(char, VALUE)
    if cursor is not None and 0 <= cursor < len(values):
        column, marked = columns[cursor], dot_row(values[cursor]) // 4
        for row in range(plot_height):
            if grid[row][column].char in (" ", "─"):
                grid[row][column] = Cell("│", CURSOR, grid[row][column].wash)
        grid[marked][column] = Cell("◆", CURSOR)

    for place, text in _time_labels(left, right, plot_width):
        for offset, char in enumerate(text, gutter + place):
            if offset < width:
                grid[plot_height][offset] = Cell(char, LABEL)
    return Plot(grid, columns)
