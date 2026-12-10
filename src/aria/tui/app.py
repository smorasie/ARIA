"""ARIA's terminal app: account and results, chats, and the logo."""

import threading
from datetime import datetime, timezone

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.widgets import ContentSwitcher, Footer, OptionList, Static, TextArea
from textual.widgets.option_list import Option

from aria import account_repository as accounts
from aria import chats, prompts
from aria.assistant import OllamaClient, selected_model
from aria.tui import logo, panels
from aria.tui.dialogs import ChatNameDialog, ReminderDialog, SetupDialog
from aria.tui.session import AppConsole, ChatSession, Question
from aria.tui.theme import DIM, GREEN, RED, THEME, YELLOW

WELCOME = (
    "Ask for a position size, record a trade you've closed, or ask how you're doing. "
    "ARIA never trades, and nothing is saved until you confirm it."
)
KEYS_HINT = "Enter sends, Ctrl+J adds a line"


class Composer(TextArea):
    """The message box. Enter sends; pasted text keeps its lines."""

    class Submitted(Message):
        pass

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            self.post_message(self.Submitted())
        elif event.key in {"ctrl+j", "shift+enter"}:
            event.stop()
            event.prevent_default()
            self.insert("\n")
        else:
            await super()._on_key(event)


class ChatLog(VerticalScroll):
    """The messages of one open chat."""

    can_focus = False

    def __init__(self, session: ChatSession) -> None:
        super().__init__(id=log_id(session.chat.chat_id), classes="chat-log")
        self.session = session
        self.display = False  # shown when the chat becomes the active one

    @staticmethod
    def _message(entry: dict) -> Static:
        kind = entry["kind"]
        return Static(panels.message_text(kind, entry["text"]), classes=f"message {kind}")

    def compose(self) -> ComposeResult:
        yield Static(Text(WELCOME), classes="message notice")
        for entry in self.session.chat.transcript:
            yield self._message(entry)

    def on_mount(self) -> None:
        self.anchor()

    def add(self, kind: str, text: str) -> None:
        """Add a message; results shown one after another share a box."""
        transcript = self.session.chat.transcript
        if kind == "data" and transcript and transcript[-1]["kind"] == "data":
            transcript[-1]["text"] += f"\n{text}"
            self.query(".message").last(Static).update(
                panels.message_text(kind, transcript[-1]["text"])
            )
        elif text.strip():
            transcript.append({"kind": kind, "text": text})
            self.mount(self._message(transcript[-1]))
        self.anchor()


def log_id(chat_id: str) -> str:
    return f"chat-{chat_id}"


class AriaApp(App):
    TITLE = "ARIA"
    CSS_PATH = "aria.tcss"
    # The palette can write screenshots to other folders, and ARIA stays in its own.
    ENABLE_COMMAND_PALETTE = False
    HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (112, "-wide")]
    VERTICAL_BREAKPOINTS = [(0, "-short"), (30, "-medium"), (40, "-tall")]
    BINDINGS = [
        Binding("ctrl+n", "new_chat", "New chat", priority=True),
        Binding("ctrl+w", "close_chat", "Close chat", priority=True),
        Binding("f2", "rename_chat", "Rename", priority=True),
        Binding("ctrl+up", "switch_chat(-1)", "Previous", priority=True, show=False),
        Binding("ctrl+down", "switch_chat(1)", "Next chat", priority=True),
        Binding("ctrl+b", "swap_panel", "Panel", priority=True),
        Binding("escape", "cancel_question", "Cancel question"),
        Binding("ctrl+q", "quit", "Quit", priority=True),
    ]

    def __init__(self, model: str | None = None, client=None) -> None:
        super().__init__()
        self.register_theme(THEME)
        self.theme = THEME.name
        self.client = client or OllamaClient(selected_model(model))
        self.sessions: dict[str, ChatSession] = {}
        self.closed: dict[str, chats.Chat] = {}
        self.active_id: str | None = None
        self.offline: str | None = None

    def get_theme_variable_defaults(self) -> dict[str, str]:
        """Make ARIA's own colour names available as soon as the styles are read."""
        return THEME.variables

    # Layout

    def compose(self) -> ComposeResult:
        with Horizontal(id="main"):
            with VerticalScroll(id="left", can_focus=False):
                yield Static(id="account")
                yield Static(id="performance")
                yield Static(id="plans")
            with Vertical(id="centre"):
                with Horizontal(id="chat-bar"):
                    yield Static(id="chat-title", markup=False)
                    yield Static(id="clock", markup=False)
                with ContentSwitcher(id="chats", initial="no-chat"):
                    yield Static("No chat is open. Press Ctrl+N to start one.", id="no-chat")
                yield Static(id="question")
                yield Composer(id="composer", placeholder="Message ARIA", tab_behavior="focus")
            with Vertical(id="right"):
                yield Static(logo.render(logo.MASCOT), id="mascot")
                yield Static(logo.render(logo.MASCOT_HEAD), id="head")
                yield Static(logo.render(logo.WORDMARK), id="wordmark")
                yield Static(id="state")
                yield OptionList(id="chat-list")
        yield Footer(show_command_palette=False)

    async def on_mount(self) -> None:
        self._main("#composer", Composer).border_subtitle = KEYS_HINT
        self.refresh_panels()
        self._tick()
        self.set_interval(15, self._tick)
        self.set_interval(60, self.refresh_panels)
        await self._restore_chats()
        self._check_ollama()
        self.set_interval(30, self._check_ollama)

        account = accounts.retrieve_active_account()
        if account is None:
            self.push_screen(SetupDialog(), self._setup_finished)
            return
        age = prompts.confirmed_age(account, datetime.now(timezone.utc))
        if age >= prompts.ACCOUNT_REMINDER_AGE:
            self.push_screen(ReminderDialog(account, age.days), lambda _: self.refresh_panels())

    def on_unmount(self) -> None:
        for session in self.sessions.values():
            session.cancel_question()

    def _setup_finished(self, account: dict | None) -> None:
        if account is None:
            self.exit()
            return
        self.refresh_panels()
        if self.active_id:
            self._log(self.active_id).add(
                "aria", f"Hi {account['user_name']}, you're all set. What are you working on?"
            )
            self._save(self.sessions[self.active_id])

    # What is shown around the chat

    def refresh_panels(self) -> None:
        try:
            texts = panels.side_panels()
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            self.notify(str(error), severity="error", markup=False)
            return
        for panel_id, text in zip(("account", "performance", "plans"), texts):
            self.screen_stack[0].query_one(f"#{panel_id}", Static).update(text)

    def _main(self, selector: str, kind):
        """Find a widget on the main screen, even while a pop-up is open."""
        return self.screen_stack[0].query_one(selector, kind)

    def _tick(self) -> None:
        self._main("#clock", Static).update(f"{datetime.now(timezone.utc):%H:%M} UTC")

    def _check_ollama(self) -> None:
        def check() -> None:
            problem = self.client.problem()
            self._from_thread(self._set_offline, problem)

        threading.Thread(target=check, daemon=True).start()

    def _set_offline(self, problem: str | None) -> None:
        self.offline = problem
        self._show_state()

    def _show_state(self) -> None:
        session = self.sessions.get(self.active_id or "")
        if session and session.question:
            label, colour = "WAITING FOR YOU", YELLOW
        elif session and session.busy:
            label, colour = "THINKING...", YELLOW
        elif self.offline:
            label, colour = self.offline.upper(), RED
        else:
            label, colour = "READY", GREEN
        self._main("#state", Static).update(
            Text.assemble(("[ ", DIM), (f"ARIA: {label}" if len(label) < 20 else label, colour), (" ]", DIM))
        )
        question = self._main("#question", Static)
        pending = session.question if session else None
        question.set_class(pending is not None, "-waiting")
        if pending:
            hint = "Enter for yes, n for no, Esc to cancel" if pending.yes_by_default else (
                "Type your answer and press Enter, or Esc to cancel"
            )
            question.update(Text.assemble((pending.label, "bold"), ("\n" + hint, DIM)))
        self.refresh_bindings()

    def _show_chat_list(self) -> None:
        chat_list = self._main("#chat-list", OptionList)
        chat_list.clear_options()
        options = [Option(Text("+ New chat", style=RED), id="new")]
        options.append(Option(Text("OPEN", style=f"bold {DIM}"), disabled=True))
        for chat_id, session in self.sessions.items():
            mark = "?" if session.question else "…" if session.busy else "●"
            colour = YELLOW if session.question or session.busy else GREEN
            active = "bold" if chat_id == self.active_id else ""
            label = Text.assemble((f"{mark} ", colour), (session.chat.title, active))
            options.append(Option(label, id=chat_id))
        if self.closed:
            options.append(Option(Text("CLOSED (select to reopen)", style=f"bold {DIM}"), disabled=True))
            recent = sorted(self.closed.values(), key=lambda c: c.last_used_at, reverse=True)
            options += [Option(Text(f"○ {c.title}", style=DIM), id=c.chat_id) for c in recent]
        chat_list.add_options(options)
        if self.active_id:
            chat_list.highlighted = chat_list.get_option_index(self.active_id)

    # Opening, closing and switching chats

    async def _restore_chats(self) -> None:
        saved, problems = chats.load_chats()
        for problem in problems:
            self.notify(f"Could not read chat {problem}", severity="warning", markup=False)
        if not saved:
            saved = [chats.create_chat()]
        for chat in saved:
            if chat.is_open:
                await self._add_session(chat)
            else:
                self.closed[chat.chat_id] = chat
        latest = max((c for c in saved if c.is_open), key=lambda c: c.last_used_at, default=None)
        self._activate(latest.chat_id if latest else None)

    async def _add_session(self, chat: chats.Chat) -> None:
        session = ChatSession(chat, self.client)
        self.sessions[chat.chat_id] = session
        await self._main("#chats", ContentSwitcher).mount(ChatLog(session))

    def _log(self, chat_id: str) -> ChatLog:
        return self._main(f"#{log_id(chat_id)}", ChatLog)

    def _activate(self, chat_id: str | None) -> None:
        composer = self._main("#composer", Composer)
        if previous := self.sessions.get(self.active_id or ""):
            previous.draft = composer.text
        self.active_id = chat_id
        session = self.sessions.get(chat_id or "")
        self._main("#chats", ContentSwitcher).current = log_id(chat_id) if chat_id else "no-chat"
        self._main("#chat-title", Static).update(session.chat.title if session else "")
        composer.load_text(session.draft if session else "")
        composer.move_cursor(composer.document.end)
        composer.disabled = session is None
        if session:
            composer.focus()
        self._show_chat_list()
        self._show_state()

    def _save(self, session: ChatSession) -> None:
        chats.touch(session.chat)
        self._store(session.chat)

    def _store(self, chat: chats.Chat) -> None:
        try:
            chats.save_chat(chat)
        except OSError as error:
            self.notify(f"This chat could not be saved: {error}", severity="error", markup=False)

    async def _open_chat(self, chat: chats.Chat) -> None:
        self.closed.pop(chat.chat_id, None)
        chat.is_open = True
        await self._add_session(chat)
        self._save(self.sessions[chat.chat_id])
        self._activate(chat.chat_id)

    async def _name_chosen(self, title: str | None) -> None:
        if title is None:
            return
        try:
            chat = chats.create_chat(title)
        except OSError as error:
            self.notify(f"The chat could not be created: {error}", severity="error", markup=False)
            return
        await self._open_chat(chat)

    def action_new_chat(self) -> None:
        self.push_screen(ChatNameDialog(), self._name_chosen)

    def action_rename_chat(self) -> None:
        session = self.sessions.get(self.active_id or "")
        if session is None:
            return

        def rename(title: str | None) -> None:
            if title is None:
                return
            session.rename(title)
            self._store(session.chat)
            self._main("#chat-title", Static).update(title)
            self._show_chat_list()

        self.push_screen(ChatNameDialog(session.chat.title), rename)

    async def action_close_chat(self) -> None:
        session = self.sessions.get(self.active_id or "")
        if session is None:
            return
        if session.busy:
            self.notify("ARIA is still working in this chat. Finish or cancel that first.")
            return
        order = list(self.sessions)
        position = order.index(session.chat.chat_id)
        remaining = order[:position] + order[position + 1 :]
        session.chat.is_open = False
        self._store(session.chat)
        self.closed[session.chat.chat_id] = session.chat
        del self.sessions[session.chat.chat_id]
        self._activate(remaining[min(position, len(remaining) - 1)] if remaining else None)
        await self._log(session.chat.chat_id).remove()

    def action_switch_chat(self, step: int) -> None:
        order = list(self.sessions)
        if self.active_id in order:
            self._activate(order[(order.index(self.active_id) + step) % len(order)])

    async def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_id == "new":
            self.action_new_chat()
        elif event.option_id in self.sessions:
            self._activate(event.option_id)
        elif event.option_id in self.closed:
            await self._open_chat(self.closed[event.option_id])

    def action_swap_panel(self) -> None:
        self.screen_stack[0].toggle_class("-swapped")

    # Talking to ARIA

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if len(self.screen_stack) > 1 and action != "quit":
            return False
        if action == "cancel_question":
            session = self.sessions.get(self.active_id or "")
            return bool(session and session.question)
        return True

    def on_composer_submitted(self) -> None:
        session = self.sessions.get(self.active_id or "")
        if session is None:
            return
        composer = self._main("#composer", Composer)
        text = composer.text.strip()
        if session.question:
            self._answer(session, text)
        elif not text:
            return
        elif session.busy:
            self.notify("ARIA is still working on your last message.")
            return
        elif text.lower() in {"exit", "quit", "bye"}:
            self.exit()
            return
        else:
            self._send(session, text)
        composer.load_text("")

    def _answer(self, session: ChatSession, text: str) -> None:
        question, session.question = session.question, None
        shown = text or ("yes" if question.yes_by_default else "(no answer)")
        separator = "\n" if question.many_lines else " "
        self._log(session.chat.chat_id).add("question", f"{question.label}{separator}{shown}")
        question.answer(text)
        self._show_chat_list()
        self._show_state()

    def action_cancel_question(self) -> None:
        if session := self.sessions.get(self.active_id or ""):
            session.cancel_question()
            self._show_state()

    def _from_thread(self, callback, *arguments) -> None:
        """Run something in the app; does nothing if the app has been closed."""
        try:
            self.call_from_thread(callback, *arguments)
        except RuntimeError:
            if self.is_running:
                raise

    def _send(self, session: ChatSession, text: str) -> None:
        log = self._log(session.chat.chat_id)
        log.add("user", text)
        session.busy = True
        self._save(session)
        self._show_chat_list()
        self._show_state()

        def ask(question: Question) -> None:
            if not self.is_running:
                raise EOFError
            self._from_thread(self._question_asked, session, question)

        output = AppConsole(lambda shown: self._from_thread(log.add, "data", shown), ask)

        def work() -> None:
            kind, reply = session.take_turn(text, output)
            self._from_thread(self._turn_finished, session, kind, reply)

        # A daemon thread, so a slow reply never stops the app from closing.
        threading.Thread(target=work, daemon=True).start()

    def _question_asked(self, session: ChatSession, question: Question) -> None:
        session.question = question
        self._show_chat_list()
        self._show_state()
        if session.chat.chat_id != self.active_id:
            self.notify(f"ARIA has a question in {session.chat.title}.", markup=False)

    def _turn_finished(self, session: ChatSession, kind: str, reply: str) -> None:
        session.busy = False
        session.question = None
        self._log(session.chat.chat_id).add(kind, reply)
        self._save(session)
        self.refresh_panels()
        self._show_chat_list()
        self._show_state()


def run_app(model: str | None = None) -> int:
    AriaApp(model).run()
    return 0
