"""Textual widget shared by Aria and the standalone demo."""

from time import monotonic

from rich.text import Text
from textual import events
from textual.strip import Strip
from textual.widget import Widget

from aria.tui import lens_mascot
from aria.tui.braille_mascot import Palette, STATES, render_strips, render_text


class BrailleMascot(Widget):
    """Adapts to its slot and paints only while visible and terminal-focused."""

    DEFAULT_CSS = """
    BrailleMascot {
        width: 28;
        height: 14;
        max-width: 100%;
        max-height: 100%;
        overflow: hidden;
    }
    """

    FRAMES_PER_SECOND = (5, 15)  # idle, busy

    def __init__(self, width: int | None = None, height: int | None = None) -> None:
        super().__init__(id="braille-mascot")
        if width is not None:
            self.styles.width = width
        if height is not None:
            self.styles.height = height
        self.state = "idle"
        self._started = monotonic()
        self._last_token = None
        self._timer = None
        self._terminal_focused = True
        self._shown = True
        self._lines = None
        self._line_key = None

    def _request_frame(self) -> None:
        self._lines = None
        self.refresh()

    def on_mount(self) -> None:
        self._schedule()

    def on_hide(self, event: events.Hide) -> None:
        self._shown = False
        self._schedule()

    def on_show(self, event: events.Show) -> None:
        self._shown = True
        self._schedule()

    def set_terminal_focus(self, focused: bool) -> None:
        if self._terminal_focused != focused:
            self._terminal_focused = focused
            self._schedule()

    def set_state(self, state: str) -> None:
        if state not in STATES:
            raise ValueError(f"Unknown mascot state {state!r}")
        if state != self.state:
            self.state = state
            self._started = monotonic()
            self._last_token = None
            self._schedule()

    def token_arrived(self) -> None:
        """Pulse the candles for a short time after a token."""
        self._last_token = monotonic()

    def _schedule(self) -> None:
        if self._timer:
            self._timer.stop()
            self._timer = None
        if self.is_mounted and self._shown and self._terminal_focused:
            if self.app.animation_level == "none":
                self._request_frame()
                return
            fps = self.FRAMES_PER_SECOND[self.state != "idle"]
            self._timer = self.set_interval(1/fps, self._request_frame)
            self._request_frame()

    def _frame_time(self) -> tuple[float, bool]:
        if self.app.animation_level == "none":
            return 0.0, False
        now = monotonic()
        pulse = self._last_token is not None and now - self._last_token < 0.14
        return now - self._started, pulse

    def render(self) -> Text:
        width, height = self.content_size
        if width < 3 or height < 3:
            return Text()
        elapsed, pulse = self._frame_time()
        return render_text(elapsed, self.state, width, height,
                           Palette.from_theme(self.app.current_theme), pulse=pulse)

    def render_line(self, y: int) -> Strip:
        width, height = self.content_size
        if width < 3 or height < 3 or y >= height:
            return Strip.blank(width, self.visual_style.rich_style)
        palette = Palette.from_theme(self.app.current_theme)
        key = width, height, palette
        if self._lines is None or self._line_key != key:
            elapsed, pulse = self._frame_time()
            self._lines = render_strips(elapsed, self.state, width, height, palette, pulse=pulse)
            self._line_key = key
        return self._lines[y]


class LensMascot(BrailleMascot):
    """A black hole with lensed light, in half-blocks and three greys."""

    FRAMES_PER_SECOND = (10, 20)

    def render(self) -> Text:
        return Text()

    def render_line(self, y: int) -> Strip:
        width, height = self.content_size
        if width < 3 or height < 3 or y >= height:
            return Strip.blank(width, self.visual_style.rich_style)
        palette = Palette.from_theme(self.app.current_theme)
        key = width, height, palette
        if self._lines is None or self._line_key != key:
            elapsed, _ = self._frame_time()
            self._lines = lens_mascot.render_strips(elapsed, self.state, width, height, palette)
            self._line_key = key
        return self._lines[y]
