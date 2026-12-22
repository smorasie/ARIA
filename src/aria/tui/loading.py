"""The screen shown while ARIA reads the user's files."""

import asyncio

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Static

from aria import journal_scan
from aria.tui.mascot_widget import LensMascot
from aria.tui.theme import DIM, GREEN, YELLOW

# 0 skips the wait for a key (tests); otherwise ARIA waits for a key or click.
LOADING_SECONDS = 1.2
PROBLEMS_SHOWN = 8


class LoadingScreen(Screen):
    """Scans the journals and is dismissed with what it found.

    It always waits for a key or click, so problems are never missed.
    """

    def __init__(self, seconds: float = LOADING_SECONDS) -> None:
        super().__init__()
        self.seconds = seconds
        self.found: journal_scan.Scan | None = None
        self._left = False

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="loading") as box:
            box.border_title = " Starting ARIA "
            box.can_focus = False
            yield LensMascot()
            yield Static(id="loading-steps")

    def on_mount(self) -> None:
        self.query_one(LensMascot).set_state("working")
        self._show(Text("✓ Database\n", GREEN) + Text("… Reading your journals", DIM))
        self.run_worker(self._read())

    def _show(self, text: Text) -> None:
        self.query_one("#loading-steps", Static).update(text)

    async def _read(self) -> None:
        try:
            found = await asyncio.to_thread(journal_scan.scan)
        except (OSError, ValueError, LookupError, RuntimeError) as error:
            found = journal_scan.Scan(problems=[f"your journals: {error}"])
        text = Text("✓ Database\n", GREEN)
        text.append(f"✓ {found.read} journals read", GREEN)
        if found.unassigned:
            needs = "journal needs" if found.unassigned == 1 else "journals need"
            text.append(f"\n! {found.unassigned} {needs} an account", YELLOW)
        if found.problems:
            text.append(f"\n! {len(found.problems)} couldn't be read or used", YELLOW)
            for problem in found.problems[:PROBLEMS_SHOWN]:
                text.append(f"\n  {problem}", DIM)
            if len(found.problems) > PROBLEMS_SHOWN:
                text.append(f"\n  and {len(found.problems) - PROBLEMS_SHOWN} more", DIM)
            text.append("\n")
        if self.seconds or found.problems:
            text.append("\nCLICK ANY BUTTON", "bold " + (YELLOW if found.problems else GREEN))
        self._show(text)
        self.found = found
        if found.problems:
            self.query_one(LensMascot).set_state("error")
        elif not self.seconds:
            self._leave()

    def _leave(self) -> None:
        if self.found is not None and not self._left:
            self._left = True
            self.dismiss(self.found)

    def on_click(self, event: events.Click) -> None:
        event.stop()
        self._leave()

    def on_key(self, event: events.Key) -> None:
        if event.key != "ctrl+q":
            event.stop()
            self._leave()
