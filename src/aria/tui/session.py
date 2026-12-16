"""One open chat: its saved file, its conversation and any question waiting for an answer."""

import re
import threading
from collections.abc import Callable

from aria import chats, console
from aria.assistant import Activity, Conversation
from aria.tools import ToolRunner


class Question:
    """A question asked from a background thread and answered in the app."""

    def __init__(self, label: str, *, many_lines: bool = False) -> None:
        self.label = label.strip().removesuffix(":")
        self.many_lines = many_lines
        self._answer: str | None = None
        self._done = threading.Event()

    @property
    def yes_by_default(self) -> bool:
        return self.label.endswith("[Y/n]")

    @property
    def no_by_default(self) -> bool:
        return self.label.endswith("[y/N]")

    @property
    def default(self) -> str | None:
        """What Enter chooses, for a question such as "Number [2]"."""
        found = re.search(r"\[([^\]/]+)\]$", self.label)
        return found[1] if found else None

    def answer(self, text: str | None) -> None:
        """Give the answer; ``None`` cancels."""
        self._answer = text
        self._done.set()

    def wait(self) -> str:
        self._done.wait()
        if self._answer is None:
            raise EOFError
        return self._answer


class AppConsole(console.Console):
    """Shows results and asks questions in a chat instead of the plain terminal."""

    def __init__(self, show: Callable[[str], None], ask: Callable[[Question], None]) -> None:
        self._show = show
        self._ask = ask

    def show(self, text: str) -> None:
        self._show(text)

    def ask(self, question: str) -> str:
        pending = Question(question)
        self._ask(pending)
        return pending.wait()

    def ask_lines(self, label: str) -> list[str]:
        pending = Question(f"{label} (one per line)", many_lines=True)
        self._ask(pending)
        return [line.strip() for line in pending.wait().splitlines() if line.strip()]


class ChatSession:
    def __init__(
        self, chat: chats.Chat, client, *, on_activity: Callable[[Activity], None] | None = None,
    ) -> None:
        self.chat = chat
        self.busy = False
        self.question: Question | None = None
        self.mascot_state = "idle"
        self.mascot_feedback: tuple[str, float] | None = None
        self.draft = ""
        runner = ToolRunner(chat.account_id)
        runner.restore_stated(chat.stated)
        self.conversation = Conversation(
            client, runner, topic=self._topic(), history=chat.history, on_activity=on_activity,
        )

    def _topic(self) -> str | None:
        return None if self.chat.title == chats.DEFAULT_TITLE else self.chat.title

    def use_account(self, account_id: str) -> bool:
        """Move the chat to an account; return whether earlier messages were forgotten.

        The model must not carry one account's figures into another, so it starts afresh.
        The user still sees the whole transcript.
        """
        if account_id == self.chat.account_id:
            return False
        self.chat.account_id = self.conversation.runner.account_id = account_id
        del self.conversation.messages[1:]
        self.conversation.runner.forget_stated()
        self.chat.history, self.chat.stated = [], {}
        return bool(self.chat.transcript)

    def rename(self, title: str) -> None:
        self.chat.title = title
        self.conversation.topic = self._topic()

    def take_turn(self, text: str, output: console.Console) -> tuple[str, str]:
        """Send a message and return the reply's kind and text. Runs in a thread."""
        messages = self.conversation.messages
        start = len(messages)
        try:
            with console.use(output):
                reply = ("aria", self.conversation.send(text) or "...")
        except EOFError:
            del messages[start:]
            reply = ("notice", "Cancelled. Anything you hadn't confirmed was not saved.")
        except Exception as error:  # noqa: BLE001 - a failed turn must not freeze the chat
            del messages[start:]
            if self.conversation.on_activity is not None:
                self.conversation.on_activity("error")
            reply = ("notice", f"That didn't work: {error}")
        self.chat.history = messages[1:]
        self.chat.stated = self.conversation.runner.stated()
        return reply

    def cancel_question(self) -> None:
        if self.question is not None:
            question, self.question = self.question, None
            question.answer(None)
