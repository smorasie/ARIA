"""ARIA's terminal app: account and results, chats, and the logo."""

import asyncio
import threading
from datetime import datetime, timezone
from time import monotonic

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.widgets import ContentSwitcher, Footer, OptionList, Static, TextArea
from textual.widgets.option_list import Option

from aria import account_admin
from aria import account_repository as accounts
from aria import agents, chats, dashboard, journal_scan, periods, prompts, rules
from aria.assistant import ACCOUNT_COMMANDS, Activity, OllamaClient, selected_model
from aria.tui import panels
from aria.tui.dialogs import (
    AccountDialog,
    AgentNameDialog,
    ChatNameDialog,
    ChoiceDialog,
    ConfirmResetDialog,
    EditAccountDialog,
    ReminderDialog,
    SelectDialog,
    SetupDialog,
    UserNameDialog,
)
from aria.tui.dashboard import DashboardScreen
from aria.tui.loading import LOADING_SECONDS, LoadingScreen
from aria.tui.mascot_widget import BrailleMascot
from aria.tui.session import AppConsole, ChatSession, Question
from aria.tui.theme import DIM, ERROR, GREEN, RED, THEME, YELLOW

WELCOME = Text.assemble(
    ("What are you working on?\n", "bold"),
    "Ask for a position size, record a closed trade, or review your performance.",
)
KEYS_HINT = "Enter send · Ctrl+J newline"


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
        if not self.session.chat.transcript:
            yield Static(WELCOME, classes="message notice")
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
            if not transcript:
                self.query(".notice").remove()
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
    HORIZONTAL_BREAKPOINTS = [(0, "-compact"), (72, "-narrow"), (112, "-wide")]
    VERTICAL_BREAKPOINTS = [(0, "-tiny"), (22, "-short"), (30, "-medium"), (40, "-tall")]
    BINDINGS = [
        Binding("ctrl+b", "swap_panel", "Panels", priority=True),
        Binding("ctrl+n", "new_chat", "New chat", priority=True),
        Binding("ctrl+q", "quit", "Quit", priority=True),
        Binding("escape", "cancel_question", "Cancel question"),
        Binding("ctrl+w", "close_chat", "Close chat", priority=True),
        Binding("f2", "rename_chat", "Rename", priority=True),
        Binding("f3", "accounts", "Account", priority=True),
        Binding("f4", "rules", "Rules", priority=True),
        Binding("f5", "dashboard", "Dashboard", priority=True),
        Binding("ctrl+up", "switch_chat(-1)", "Previous", priority=True, show=False),
        Binding("ctrl+down", "switch_chat(1)", "Next chat", priority=True, show=False),
    ]

    def __init__(
        self, model: str | None = None, client=None, loading_seconds: float = LOADING_SECONDS
    ) -> None:
        super().__init__()
        self.loading_seconds = loading_seconds
        self.starting = True  # nothing can be sent until the account questions are done
        self.register_theme(THEME)
        self.theme = THEME.name
        self.client = client or OllamaClient(selected_model(model))
        self.sessions: dict[str, ChatSession] = {}
        self.closed: dict[str, chats.Chat] = {}
        self.active_id: str | None = None
        self.offline: str | None = None
        self.connection_checked = False
        self.mascot = BrailleMascot()

    def get_theme_variable_defaults(self) -> dict[str, str]:
        """Make ARIA's own colour names available as soon as the styles are read."""
        return THEME.variables

    # Layout

    def compose(self) -> ComposeResult:
        with Horizontal(id="masthead"):
            yield Static("ARIA", id="brand")
            yield Static(id="account-badge")
            yield Static(id="account-balance", markup=False)
            yield Static(f"Ollama · {self.client.model}", id="model", markup=False)
            yield Static(id="state")
            yield Static(id="clock", markup=False)
        with Horizontal(id="main"):
            with VerticalScroll(id="left"):
                yield Static(id="accounts")
                yield Static(id="account")
                yield Static(id="rules")
                yield Static(id="performance")
                yield Static(id="plans")
            with Vertical(id="centre"):
                yield Static(id="chat-title", markup=False)
                with ContentSwitcher(id="chats", initial="no-chat"):
                    yield Static("No chat is open. Press Ctrl+N to start one.", id="no-chat")
                yield Static(id="question")
                yield Composer(id="composer", placeholder="Message ARIA", tab_behavior="focus")
            with Vertical(id="right"):
                yield self.mascot
                yield OptionList(id="chat-list")
        yield Footer(show_command_palette=False, compact=True)

    async def on_mount(self) -> None:
        self.watch(self, "app_focus", self.mascot.set_terminal_focus)
        composer = self._main("#composer", Composer)
        composer.border_title = " Message "
        composer.border_subtitle = KEYS_HINT
        self._main("#chat-list", OptionList).border_title = " Chats "
        self.refresh_panels()
        self._tick()
        self.set_interval(15, self._tick)
        self.set_interval(60, self.refresh_panels)
        await self._restore_chats()
        self._check_ollama()
        self.set_interval(30, self._check_ollama)

        self.run_worker(self._start(), group="accounts")

    def on_unmount(self) -> None:
        for session in self.sessions.values():
            session.cancel_question()

    # Starting up, and the account questions

    async def _start(self) -> None:
        found = await self.push_screen_wait(LoadingScreen(self.loading_seconds))
        await self._offer_agents()
        try:
            if not await self._set_up_accounts(found):
                self.exit()
                return
            self._bind_to_only_account()
            self._accounts_changed()
            for account in accounts.list_accounts():
                age = prompts.confirmed_age(account, datetime.now(timezone.utc))
                if age >= prompts.ACCOUNT_REMINDER_AGE:
                    await self.push_screen_wait(ReminderDialog(account, age.days))
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            self.notify(str(error), severity="error", markup=False)
        self.starting = False
        self._accounts_changed()
        if self.active_id:
            self._main("#composer", Composer).focus()

    async def _offer_agents(self) -> None:
        """Offer to connect Claude Code or Codex, once each, if they are installed."""
        for key in agents.to_offer():
            program = agents.title(key)
            answer = await self.push_screen_wait(ChoiceDialog(
                f" Connect {program}? ",
                f"{program} is installed on this computer. ARIA can send a closed trade's journal "
                "to it for review and comments, only when you say yes each time. It gets a copy of "
                "that one journal in an empty folder." + agents.CAUTION[key],
                [("yes", f"Yes, connect {program}"), ("no", "No, and don't ask again")],
                preselect="no",
            ))
            if answer != "yes":
                if answer == "no":
                    agents.decline(key)
                continue  # Escape asks again next time
            name = await self.push_screen_wait(AgentNameDialog(key))
            if not name:
                continue
            self.notify(f"Checking that {name} can work in ARIA's review folder...")
            try:
                await asyncio.to_thread(agents.check_connection, key)
                self.notify(f"{name} is connected.", markup=False)
            except agents.AgentError as error:
                await self.push_screen_wait(ChoiceDialog(
                    f" {name} is saved, but the check failed ",
                    f"{error}\n\nOnce that is sorted, ARIA will use it. Nothing was sent.",
                    [("ok", "OK")], preselect="ok",
                ))

    async def _set_up_accounts(self, found: journal_scan.Scan) -> bool:
        """Ask what is needed before chatting. ``False`` means the user chose to quit."""
        name = accounts.saved_user_name()
        if found.groups:
            if not name:
                name = await self.push_screen_wait(UserNameDialog())
                if not name:
                    return False
            await self._review(found, name)
        if accounts.list_accounts() or accounts.archived_accounts():
            return True  # if all are archived, F3 restores one
        account = await self.push_screen_wait(SetupDialog())
        if account is None:
            return False
        if self.active_id:
            self._log(self.active_id).add(
                "aria", f"Hi {account['user_name']}, you're all set. What are you working on?"
            )
            self._save(self.sessions[self.active_id])
        return True

    async def _review(self, found: journal_scan.Scan, name: str | None = None) -> None:
        """Ask which account each group of unassigned journals belongs to."""
        for number, group in enumerate(found.groups, 1):
            title = f" Whose are these? {number}/{len(found.groups)} "
            intro = f"{group.count}, {group.title}\n{journal_scan.describe(group)}"
            answer = await self._ask_owner(title, intro, group, name, one_by_one=True)
            if answer == "each":
                for item in group.items:
                    single = journal_scan.Group(group.title, [item], group.kind, group.label)
                    detail = journal_scan.describe_one(item)
                    if owner := await self._ask_owner(title, detail, single, name):
                        self._assign([item], owner)
            elif answer:
                self._assign(group.items, answer)
            self._accounts_changed()

    async def _ask_owner(
        self, title: str, intro: str, group: journal_scan.Group, name: str | None,
        *, one_by_one: bool = False,
    ) -> dict | str | None:
        """Return an account, "each" to go one by one, or ``None`` for not now."""
        while True:
            known = accounts.list_accounts()
            options = [(a["account_key"], accounts.display_name(a)) for a in known]
            suggested = group.suggested_account(known)
            preselect = suggested["account_key"] if suggested else None
            new = "+ New account"
            if group.kind and not suggested:
                new += f": {group.kind.upper()} · {group.label}"
                preselect = "new"
            options.append(("new", new))
            if one_by_one and len(group.items) > 1:
                options.append(("each", "Review one by one"))
            options.append(("later", "Not now"))
            answer = await self.push_screen_wait(ChoiceDialog(title, intro, options, preselect))
            if answer in (None, "later"):
                return None
            if answer == "each":
                return answer
            if answer != "new":
                return accounts.retrieve_active_account(answer)
            dialog = AccountDialog(group.starting_values(), name)
            if created := await self.push_screen_wait(dialog):
                return created
            # Cancelling the form goes back to the question.

    def _assign(self, items: list[journal_scan.Found], account: dict) -> None:
        try:
            saved, problems = journal_scan.assign(items, account["account_key"])
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            self.notify(str(error), severity="error", markup=False)
            return
        self.notify(f"{saved} assigned to {accounts.display_name(account)}.", markup=False)
        for problem in problems:
            self.notify(f"Not changed: {problem}", severity="warning", markup=False)

    def _account_for(self, session: ChatSession | None) -> dict | None:
        if session is None or not session.chat.account_id:
            return None
        try:
            return accounts.retrieve_active_account(session.chat.account_id)
        except LookupError:
            return None  # the account is gone, so the user is asked again

    def _bind_to_only_account(self) -> None:
        """With one account there is nothing to choose, so chats use it."""
        found = accounts.list_accounts()
        if len(found) != 1:
            return
        key = found[0]["account_key"]
        for session in self.sessions.values():
            if session.chat.account_id is None:
                session.chat.account_id = session.conversation.runner.account_id = key
                self._store(session.chat)

    def _use_account(self, session: ChatSession, account: dict) -> None:
        if session.use_account(account["account_key"]):
            self._log(session.chat.chat_id).add(
                "notice",
                f"From here this chat is {accounts.display_name(account)}. "
                "ARIA no longer uses the messages above.",
            )
        self._store(session.chat)
        self._accounts_changed()

    def _is_archived(self, session: ChatSession | None) -> bool:
        key = session.chat.account_id if session else None
        return bool(key) and any(a["account_key"] == key for a in accounts.archived_accounts())

    async def _pick_account(self, session: ChatSession, preselect: str | None = None) -> dict | None:
        options = [(a["account_key"], accounts.display_name(a)) for a in accounts.list_accounts()]
        options.append(("new", "+ New account"))
        intro = f'Which account is "{session.chat.title}" for?'
        answer = await self.push_screen_wait(ChoiceDialog(" Account ", intro, options, preselect))
        if answer == "new":
            account = await self.push_screen_wait(AccountDialog())
        elif answer:
            account = accounts.retrieve_active_account(answer)
        else:
            return None
        if account:
            self._use_account(session, account)
        return account

    def action_accounts(self) -> None:
        self.run_worker(self._accounts_menu(), group="accounts")

    def action_dashboard(self) -> None:
        self._open_dashboard(dashboard.Request())

    def _open_dashboard(self, request: dashboard.Request) -> None:
        """Show an account's dashboard: the one named, or else this chat's."""
        if request.help:
            self.notify(dashboard.HOW, markup=False)
            return
        try:
            if not accounts.list_accounts():
                self.notify("No account is set up.")
                return
            account = request.account or self._account_for(self.sessions.get(self.active_id or ""))
            spec = request.period or "all"
            try:
                periods.parse(spec, datetime.now(timezone.utc).date())
            except ValueError as error:
                self.notify(f"{error} Showing all trades: press / to type another.", markup=False)
                spec = "all"
        except (LookupError, RuntimeError, OSError) as error:
            self.notify(str(error), severity="error", markup=False)
            return
        key = account["account_key"] if account else None
        self.push_screen(DashboardScreen(key, spec), lambda _: self.refresh_panels())

    def action_rules(self) -> None:
        self.run_worker(self._rules_menu(), group="accounts")

    async def _rules_menu(self) -> None:
        """Pick what to do. The questions and answers then appear in the chat."""
        session = self.sessions.get(self.active_id or "")
        if session is None:
            self.notify("Open a chat first: rules are shown in it.")
            return
        if session.busy:
            self.notify("ARIA is still working in this chat. Finish or cancel that first.")
            return
        if self._is_archived(session):
            self.notify("This chat's account is archived, so it is read-only. Restore it with F3.")
            return
        try:
            account = self._account_for(session) or await self._pick_account(session)
            if account is None:
                return
            found = rules.list_rules(account)
            options = [("show my rules", "Show rules and what broke them"), ("add a rule", "+ Add a rule")]
            if found:
                options += [("change", "Change a rule"), ("delete", "Delete a rule")]
            if any(rule.enabled for rule in found):
                options.append(("pause", "Pause a rule"))
            if not all(rule.enabled for rule in found):
                options.append(("resume", "Resume a rule"))
            intro = f"Rules for {accounts.display_name(account)}."
            message = await self.push_screen_wait(
                ChoiceDialog(" Rules ", intro, options, "show my rules")
            )
            if message in ("change", "delete", "pause", "resume"):
                listed = [
                    (str(rule.rule_id), f"#{rule.rule_id} {rule.text}")
                    for rule in found
                    if not (message == "pause" and not rule.enabled)
                    and not (message == "resume" and rule.enabled)
                ]
                intro = f"Which rule do you want to {message}?"
                number = await self.push_screen_wait(ChoiceDialog(" Rules ", intro, listed))
                message = f"{message} rule {number}" if number else None
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            self.notify(str(error), severity="error", markup=False)
            return
        # It must still be this chat and account, as both can change while a menu is open.
        same_account = session.chat.account_id == account["account_key"]
        if message and not session.busy and same_account:
            self._send(session, message)

    async def _account_command(self, command: str) -> None:
        """Run a command the user typed on its own. It never reaches the model."""
        action = {
            "/archive": self._archive_accounts,
            "/restore": self._restore_accounts,
            "/reset": self._reset_accounts,
        }.get(command, self._accounts_menu)
        try:
            await action()
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            self.notify(str(error), severity="error", markup=False)
        self._accounts_changed()

    def _any_chat_busy(self) -> bool:
        if not any(session.busy for session in self.sessions.values()):
            return False
        self.notify("A chat is still working or waiting for your answer. Finish or cancel it first.")
        return True

    async def _archive_accounts(self) -> None:
        if self._any_chat_busy():
            return
        found = accounts.list_accounts()
        if not found:
            self.notify("There is no account to archive.")
            return
        options = [(a["account_key"], accounts.display_name(a)) for a in found]
        keys = await self.push_screen_wait(SelectDialog(" Archive accounts ", options))
        if not keys:
            return
        question = account_admin.archive_question([a for a in found if a["account_key"] in keys])
        answer = await self.push_screen_wait(
            ChoiceDialog(" Archive ", question, [("no", "No"), ("yes", "Yes, archive")], "no")
        )
        if answer == "yes":
            await self._retire_chats(account_admin.archive(keys), deleted=False)
            self.notify("Archived. Restore with F3 at any time.")

    async def _restore_accounts(self) -> None:
        found = accounts.archived_accounts()
        kept = await asyncio.to_thread(account_admin.returnable_journals)
        if not found and not kept:
            self.notify("No account is archived, and no journals from a reset are waiting to come back.")
            return
        options = [(a["account_key"], accounts.display_name(a)) for a in found]
        options += [(folder.ref, folder.title) for folder in kept]
        title = " Restore " if kept else " Restore accounts "
        if not (chosen := await self.push_screen_wait(SelectDialog(title, options))):
            return
        refs = {folder.ref for folder in kept}
        if keys := [value for value in chosen if value not in refs]:
            account_admin.restore(keys)
            self.notify("Restored. Its chats are under Closed: select one to reopen it.")
        if folders := [value for value in chosen if value in refs]:
            result = account_admin.bring_back(folders)
            self._accounts_changed()
            self.notify(result.text, markup=False)
            if result.to_assign:
                found_back = journal_scan.Scan(read=result.moved, groups=result.to_assign)
                await self._review(found_back, accounts.saved_user_name())

    async def _ask_fate(
        self, title: str, intro: str, keep: str, delete: str
    ) -> str | None:
        options = [("keep", keep), ("delete", delete)]
        return await self.push_screen_wait(ChoiceDialog(title, intro, options))

    async def _reset_accounts(self) -> None:
        if self._any_chat_busy():
            return
        options = [(a["account_key"], accounts.display_name(a)) for a in accounts.list_accounts()]
        options += [
            (a["account_key"], f"{accounts.display_name(a)} (archived)")
            for a in accounts.archived_accounts()
        ]
        options.append(("all", "EVERYTHING, including unassigned journals"))
        chosen = await self.push_screen_wait(SelectDialog(" Reset: what to erase ", options))
        if not chosen:
            return
        plan = account_admin.plan_reset(None if "all" in chosen else chosen)

        fates = {"journals": "keep", "chats": "keep", "backups": "keep"}
        questions = (
            (
                "journals", plan.journals,
                f"What about the {len(plan.journals)} journals (JSON files)?",
                "Keep them in the archive folder", "Delete them",
            ),
            (
                "chats", plan.chat_files,
                f"What about these chats: {', '.join(plan.chat_titles)}?\n"
                "They can show balances and P&L, including other accounts'.",
                "Keep them, closed", "Delete them",
            ),
            (
                "backups", plan.backup_files,
                f"What about the {len(plan.backup_files)} backup files?\n"
                "They hold copies of every account, so it's all or none.",
                "Keep all backups", "Delete all backups",
            ),
        )
        for name, affected, intro, keep, delete in questions:
            if affected:
                answer = await self._ask_fate(f" Reset: {name} ", intro, keep, delete)
                if answer is None:
                    return
                fates[name] = answer
        choices = (fates["journals"] == "keep", fates["chats"] == "delete", fates["backups"] == "delete")
        summary = account_admin.preview(plan, *choices)
        typed = await self.push_screen_wait(ConfirmResetDialog(plan, summary))
        if not typed:
            return
        result = account_admin.reset(
            plan, typed=typed,
            keep_journals=choices[0], delete_chats=choices[1], delete_backups=choices[2],
        )
        await self._retire_chats(list(result.chat_ids), deleted=result.chats_deleted)
        self.notify(account_admin.result_text(plan, result), markup=False)
        if not accounts.list_accounts() and not accounts.archived_accounts():
            if not self.sessions:
                await self._open_chat(chats.create_chat())
            if not await self._set_up_accounts(await asyncio.to_thread(journal_scan.scan)):
                self.exit()
                return
            self._bind_to_only_account()

    async def _retire_chats(self, chat_ids: list[str], *, deleted: bool) -> None:
        """Take archived or erased accounts' chats off the open list."""
        going = [chat_id for chat_id in chat_ids if chat_id in self.sessions]
        for chat_id in chat_ids:
            if deleted:
                self.closed.pop(chat_id, None)
        for chat_id in going:
            chat = self.sessions.pop(chat_id).chat
            if not deleted:
                chat.is_open = False
                self.closed[chat_id] = chat
        if self.active_id not in self.sessions:
            self._activate(next(iter(self.sessions), None))
        for chat_id in going:
            await self._log(chat_id).remove()
        self._show_chat_list()

    async def _accounts_menu(self) -> None:
        session = self.sessions.get(self.active_id or "")
        current = self._account_for(session)
        found = await asyncio.to_thread(journal_scan.scan)
        options = []
        read_only = self._is_archived(session)
        if session and not read_only:
            for account in accounts.list_accounts():
                verb = "This chat:" if account == current else "Switch to:"
                options.append((account["account_key"], f"{verb} {accounts.display_name(account)}"))
        options.append(("new", "+ New account"))
        if current:
            options.append(("edit", f"Edit {accounts.display_name(current)}"))
        if found.groups:
            options.append(("review", f"Review unassigned journals ({found.unassigned})"))
        if accounts.list_accounts():
            options.append(("/archive", "Archive accounts"))
        kept = await asyncio.to_thread(account_admin.returnable_journals)
        if accounts.archived_accounts():
            label = "Restore archived accounts" + (" or reset journals" if kept else "")
            options.append(("/restore", label))
        elif kept:
            options.append(("/restore", "Bring back journals kept by a reset"))
        options.append(("/reset", "Reset: erase accounts"))
        preselect = current["account_key"] if current else None
        intro = "Each chat works on one account."
        answer = await self.push_screen_wait(ChoiceDialog(" Accounts ", intro, options, preselect))
        if answer and answer.startswith("/"):
            await self._account_command(answer)
            return
        try:
            if answer == "review":
                await self._review(found)
            elif answer == "new":
                created = await self.push_screen_wait(AccountDialog())
                if created and session and not current and not read_only and not session.busy:
                    self._use_account(session, created)
            elif answer == "edit":
                await self.push_screen_wait(EditAccountDialog(current))
            elif answer and session:
                if session.busy:
                    self.notify("ARIA is still working in this chat. Finish or cancel that first.")
                else:
                    self._use_account(session, accounts.retrieve_active_account(answer))
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            self.notify(str(error), severity="error", markup=False)
        self._accounts_changed()

    def _accounts_changed(self) -> None:
        self.refresh_panels()
        self._show_chat_list()

    # What is shown around the chat

    def refresh_panels(self) -> None:
        session = self.sessions.get(self.active_id or "")
        try:
            account = self._account_for(session)
            texts = panels.side_panels(account["account_key"] if account else None)
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            self.notify(str(error), severity="error", markup=False)
            return
        panel_ids = ("accounts", "account", "performance", "plans", "rules")
        for panel_id, text in zip(panel_ids, texts):
            self._main(f"#{panel_id}", Static).update(text)
        self._main("#account-badge", Static).update(panels.badge(account))
        balance = f"{account['account_size']:,.0f} {account['account_currency']}" if account else ""
        self._main("#account-balance", Static).update(balance)

    def _main(self, selector: str, kind):
        """Find a widget on the main screen, even while a pop-up is open."""
        return self.screen_stack[0].query_one(selector, kind)

    def _tick(self) -> None:
        self._main("#clock", Static).update(f"{datetime.now(timezone.utc):%H:%M} UTC")

    def _show_mascot(self) -> None:
        session = self.sessions.get(self.active_id or "")
        if session and session.question:
            pose = "idle"
        elif session and session.mascot_feedback and monotonic() < session.mascot_feedback[1]:
            pose = session.mascot_feedback[0]
        elif session and session.busy:
            pose = session.mascot_state
        else:
            pose = "error" if self.offline else "idle"
        self.mascot.set_state(pose)

    def _mascot_activity(self, chat_id: str, activity: Activity) -> None:
        session = self.sessions[chat_id]
        active = chat_id == self.active_id
        if activity in ("error", "success"):
            feedback = session.mascot_feedback = (activity, monotonic() + 2)

            def ended() -> None:
                # A timer can fire just before its time, so this can't rely on the clock.
                if session.mascot_feedback is feedback:
                    session.mascot_feedback = None
                self._show_mascot()

            self.set_timer(2, ended)
            if active:
                self._show_mascot()
            return
        previous = session.mascot_state
        session.mascot_state = "working" if activity == "token" else "thinking"
        if active:
            if session.mascot_state != previous:
                self._show_state()
            if activity == "token" and self.mascot.state == "working":
                self.mascot.token_arrived()

    def _check_ollama(self) -> None:
        def check() -> None:
            problem = self.client.problem()
            self._from_thread(self._set_offline, problem)

        threading.Thread(target=check, daemon=True).start()

    def _set_offline(self, problem: str | None) -> None:
        self.offline = problem
        self.connection_checked = True
        self._show_state()

    def _show_state(self) -> None:
        session = self.sessions.get(self.active_id or "")
        if session and session.question:
            label, colour = "WAITING FOR YOU", YELLOW
        elif session and session.busy:
            label, colour = session.mascot_state.upper(), YELLOW
        elif self.offline:
            label, colour = self.offline.upper(), ERROR
        elif not self.connection_checked:
            label, colour = "CHECKING OLLAMA", DIM
        else:
            label, colour = "READY", GREEN
        state = self._main("#state", Static)
        state.update(Text(f"● {label}", style=f"bold {colour}"))
        state.tooltip = Text(label)
        question = self._main("#question", Static)
        pending = session.question if session else None
        question.set_class(pending is not None, "-waiting")
        self._main("#composer", Composer).set_class(pending is not None, "-waiting")
        if pending:
            if pending.yes_by_default:
                hint = "Enter for yes, n for no, Esc to cancel"
            elif pending.no_by_default:
                hint = "Enter for no, y for yes, Esc to cancel"
            elif pending.default:
                hint = f"Enter for {pending.default}, or type another · Esc to cancel"
            else:
                hint = "Enter to answer · Esc to cancel"
            question.update(Text.assemble((pending.label, "bold"), ("\n" + hint, DIM)))
        self._show_mascot()
        self.refresh_bindings()

    def _show_chat_list(self) -> None:
        chat_list = self._main("#chat-list", OptionList)
        chat_list.clear_options()
        options = [Option(Text("+ New chat", style=RED), id="new")]
        options.append(Option(Text("OPEN", style=f"bold {DIM}"), disabled=True))
        by_key = {account["account_key"]: account for account in accounts.list_accounts()}
        archived = {account["account_key"] for account in accounts.archived_accounts()}
        for chat_id, session in self.sessions.items():
            active = chat_id == self.active_id
            mark = "?" if session.question else "…" if session.busy else "●" if active else "○"
            colour = YELLOW if session.question or session.busy else RED if active else DIM
            label = Text.assemble((f"{mark} ", colour), (session.chat.title, "bold" if active else ""))
            label.append("  ")
            key = session.chat.account_id
            label.append_text(panels.chat_tag(by_key.get(key), archived=key in archived))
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
        session = ChatSession(
            chat, self.client,
            on_activity=lambda activity: self._from_thread(self._mascot_activity, chat.chat_id, activity),
        )
        self.sessions[chat.chat_id] = session
        await self._main("#chats", ContentSwitcher).mount(ChatLog(session))

    def _log(self, chat_id: str) -> ChatLog:
        return self._main(f"#{log_id(chat_id)}", ChatLog)

    def _activate(self, chat_id: str | None) -> None:
        self.screen_stack[0].remove_class("-compact-chats", "-compact-overview")
        composer = self._main("#composer", Composer)
        if previous := self.sessions.get(self.active_id or ""):
            previous.draft = composer.text
        self.active_id = chat_id
        session = self.sessions.get(chat_id or "")
        self._main("#chats", ContentSwitcher).current = log_id(chat_id) if chat_id else "no-chat"
        self._main("#chat-title", Static).update(session.chat.title if session else "Chat")
        composer.load_text(session.draft if session else "")
        composer.move_cursor(composer.document.end)
        composer.disabled = session is None
        if session:
            composer.focus()
        self._show_chat_list()
        self.refresh_panels()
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
        self._bind_to_only_account()
        self._save(self.sessions[chat.chat_id])
        self._activate(chat.chat_id)

    async def _name_chosen(self, title: str | None) -> None:
        if title is None:
            return
        previous = self._account_for(self.sessions.get(self.active_id or ""))
        try:
            chat = chats.create_chat(title)
        except OSError as error:
            self.notify(f"The chat could not be created: {error}", severity="error", markup=False)
            return
        await self._open_chat(chat)
        if len(accounts.list_accounts()) > 1:
            session = self.sessions[chat.chat_id]
            preselect = previous["account_key"] if previous else None
            self.run_worker(self._pick_account(session, preselect), group="accounts")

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
        screen = self.screen_stack[0]
        if not screen.has_class("-compact"):
            screen.toggle_class("-swapped")
        elif screen.has_class("-compact-overview"):
            screen.remove_class("-compact-overview")
            self._main("#composer", Composer).focus()
        elif screen.has_class("-compact-chats"):
            screen.remove_class("-compact-chats")
            screen.add_class("-compact-overview")
            self._main("#left", VerticalScroll).focus()
        else:
            screen.add_class("-compact-chats")
            self._main("#chat-list", OptionList).focus()

    # Talking to ARIA

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if len(self.screen_stack) > 1 and action != "quit":
            return False
        if action in ("accounts", "rules", "dashboard"):
            return not self.starting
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
        elif self.starting:
            return
        elif text.lower() == "/dashboard":
            self.action_dashboard()
        elif request := dashboard.read_request(text, accounts.list_accounts()):
            self._open_dashboard(request)
        elif text.lower() == "/rules":
            self.action_rules()
        elif text.lower() in ACCOUNT_COMMANDS:
            self.run_worker(self._account_command(text.lower()), group="accounts")
        elif self._is_archived(session):
            self.notify("This chat's account is archived, so it is read-only. Restore it with F3.")
            return
        elif self._account_for(session) is None:
            self.run_worker(self._choose_then_send(session, text), group="accounts")
            return
        else:
            self._send(session, text)
        composer.load_text("")

    async def _choose_then_send(self, session: ChatSession, text: str) -> None:
        # The message stays in the box until an account is chosen.
        if await self._pick_account(session) and not session.busy:
            self._send(session, text)
            self._main("#composer", Composer).load_text("")

    def _answer(self, session: ChatSession, text: str) -> None:
        question, session.question = session.question, None
        default = "no" if question.no_by_default else question.default or "(no answer)"
        shown = text or ("yes" if question.yes_by_default else default)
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
        session.mascot_state = "thinking"
        session.mascot_feedback = None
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
        session.mascot_state = "thinking"
        self._show_chat_list()
        self._show_state()
        if session.chat.chat_id != self.active_id or isinstance(self.screen, DashboardScreen):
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
