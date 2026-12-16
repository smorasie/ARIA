"""Where ARIA shows results and asks questions: the plain terminal or the app.

Tools and prompts use these functions instead of ``print`` and ``input``, so the same
checks and confirmations run wherever the user is talking to ARIA.
"""

from contextlib import contextmanager
from contextvars import ContextVar


class Console:
    """The plain terminal."""

    def show(self, text: str) -> None:
        print(text)

    def ask(self, question: str) -> str:
        """Return the user's answer. Raises ``EOFError`` if they cancel."""
        return input(question)

    def ask_lines(self, label: str) -> list[str]:
        self.show(f"{label} (one per line, empty line to finish):")
        lines = []
        while line := self.ask("- ").strip():
            lines.append(line)
        return lines


_current: ContextVar[Console] = ContextVar("aria_console", default=Console())


@contextmanager
def use(console: Console):
    """Use another console inside this block, in this thread only."""
    token = _current.set(console)
    try:
        yield console
    finally:
        _current.reset(token)


def show(text: object = "") -> None:
    _current.get().show(str(text))


def ask(question: str) -> str:
    return _current.get().ask(question)


def ask_lines(label: str) -> list[str]:
    return _current.get().ask_lines(label)
