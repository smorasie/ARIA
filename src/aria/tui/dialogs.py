"""Pop-up windows: first-run questions, the weekly reminder and chat names."""

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList, SelectionList, Static
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from aria import account_repository as accounts
from aria import agents, chats, prompts


def _amount(text: str) -> int | float:
    return prompts.parse_account_size(text.strip().lstrip("£$€").replace(",", ""))


class Dialog(ModalScreen):
    """A form where each field explains its own problem."""

    # No focus until mounted, so a fast key can't land in the wrong field.
    AUTO_FOCUS = ""
    title_text = ""
    intro = ""
    # (id, label, placeholder, converter)
    fields: list[tuple] = []
    save_label = "Save"
    cancel_label = "Cancel"

    def initial(self, field_id: str) -> str:
        return ""

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog") as dialog:
            dialog.border_title = self.title_text
            dialog.can_focus = False
            if self.intro:
                yield Static(self.intro, classes="intro", markup=False)
            for field_id, label, placeholder, _ in self.fields:
                yield Label(label, markup=False)
                yield Input(self.initial(field_id), placeholder=placeholder, id=field_id)
                yield Static("", id=f"{field_id}-error", classes="error", markup=False)
            with Horizontal(classes="buttons"):
                yield Button(self.cancel_label, id="cancel")
                yield Button(self.save_label, id="save", variant="primary")

    def on_mount(self) -> None:
        # Textual runs every class's on_mount, so subclasses override this instead.
        self.focus_first()

    def focus_first(self) -> None:
        self.query(Input).first().focus()

    def _show_error(self, field_id: str, message: str) -> None:
        error = self.query_one(f"#{field_id}-error", Static)
        error.update(message)
        error.set_class(bool(message), "-shown")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter moves to the next field, and saves from the last one."""
        ids = [field[0] for field in self.fields]
        position = ids.index(event.input.id)
        if position + 1 < len(ids):
            self.query_one(f"#{ids[position + 1]}", Input).focus()
        else:
            self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self._submit()
        else:
            self.cancel()

    def key_escape(self) -> None:
        self.cancel()

    def cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        values, first_wrong = {}, None
        for field_id, _, _, convert in self.fields:
            entry = self.query_one(f"#{field_id}", Input)
            try:
                values[field_id] = convert(entry.value.strip())
                self._show_error(field_id, "")
            except ValueError as error:
                self._show_error(field_id, str(error))
                first_wrong = first_wrong or entry
        if first_wrong:
            first_wrong.focus()
            return
        try:
            result = self.save(values)
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            self._show_error(self.fields[-1][0], str(error))
            return
        self.dismiss(result)

    def save(self, values: dict):
        return values


class ChoiceDialog(ModalScreen):
    """Pick one option. Dismissed with its id, or ``None`` for Escape."""

    # No focus until the highlight is set, so a fast key can't pick the wrong option.
    AUTO_FOCUS = ""

    def __init__(
        self, title: str, intro: str, options: list[tuple[str, str]],
        preselect: str | None = None,
    ) -> None:
        super().__init__()
        self.title_text = title
        self.intro = intro
        self.options = options
        self.preselect = preselect

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog") as dialog:
            dialog.border_title = self.title_text
            dialog.can_focus = False
            yield Static(self.intro, classes="intro", markup=False)
            yield OptionList(
                *(Option(Text(label), id=option_id) for option_id, label in self.options),
                id="choices",
            )

    def on_mount(self) -> None:
        choices = self.query_one("#choices", OptionList)
        ids = [option_id for option_id, _ in self.options]
        choices.highlighted = ids.index(self.preselect) if self.preselect in ids else None
        choices.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(event.option_id)

    def key_escape(self) -> None:
        self.dismiss(None)


class SelectDialog(ModalScreen):
    """Pick one or more. Nothing starts selected. Dismissed with the chosen ids."""

    AUTO_FOCUS = ""
    BINDINGS = [Binding("enter", "done", "Continue", priority=True)]

    def __init__(self, title: str, options: list[tuple[str, str]]) -> None:
        super().__init__()
        self.title_text = title
        self.options = options

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog") as dialog:
            dialog.border_title = self.title_text
            dialog.can_focus = False
            intro = "Space selects, Enter continues, Esc cancels."
            yield Static(intro, classes="intro", markup=False)
            yield SelectionList(
                *(Selection(Text(label), value) for value, label in self.options), id="choices"
            )
            yield Static("Select at least one.", classes="error", id="select-error")

    def on_mount(self) -> None:
        choices = self.query_one("#choices", SelectionList)
        choices.highlighted = 0
        choices.focus()

    def action_done(self) -> None:
        if chosen := list(self.query_one("#choices", SelectionList).selected):
            self.dismiss(chosen)
        else:
            self.query_one("#select-error").add_class("-shown")

    def key_escape(self) -> None:
        self.dismiss(None)


_SIZE_FIELD = ("size", "Balance now", "as it is today", _amount)
_START_FIELD = ("start", "Start balance", "what it began with", _amount)
_RISK_FIELD = ("risk", "Risk per trade, in percent", "1", prompts.parse_risk_fraction)
_MARGIN_FIELD = ("margin", "Margin cap, in percent of balance", "50", prompts.parse_percent)


class SetupDialog(Dialog):
    """First-run questions. Dismissed with the saved account, or ``None`` to leave."""

    title_text = " Welcome to ARIA "
    intro = "Let's set up your first account."
    fields = [
        ("name", "What's your name?", "Alex", prompts.parse_user_name),
        ("kind", "Paper or live?", "paper or live", accounts.clean_kind),
        ("currency", "Account (home) currency", "GBP", prompts.parse_home_currency),
        _SIZE_FIELD,
        _RISK_FIELD,
        _MARGIN_FIELD,
    ]
    save_label = "Start"
    cancel_label = "Quit"

    def __init__(self) -> None:
        super().__init__()
        self.saved = accounts.unfinished_profile()

    def initial(self, field_id: str) -> str:
        if field_id == "margin":
            return prompts.DEFAULT_MARGIN_PERCENT
        if self.saved is None or field_id == "kind":
            return ""
        return {
            "name": self.saved["user_name"] or "",
            "currency": self.saved["account_currency"],
            "size": f"{self.saved['account_size']:.15g}",
            "risk": f"{self.saved['risk_fraction'] * 100:g}",
        }[field_id]

    def key_escape(self) -> None:
        """Escape does nothing here, so answers aren't lost by accident."""

    def save(self, values: dict) -> dict:
        return accounts.create_account(
            account_size=values["size"],
            risk_fraction=values["risk"],
            leverage=1,
            account_currency=values["currency"],
            user_name=values["name"],
            kind=values["kind"],
            max_margin_fraction=values["margin"],
            start_balance=values["size"],
        )


class ConfirmResetDialog(Dialog):
    """The preview. Dismissed with what was typed, only if it is the account's name."""

    title_text = " Reset: erase for good "
    save_label = "Erase"

    def __init__(self, plan, preview: str) -> None:
        super().__init__()
        self.intro = preview

        def typed(text: str) -> str:
            if not plan.confirms(text):
                raise ValueError(f"Type {plan.phrase} exactly.")
            return text

        self.fields = [("phrase", f"Type {plan.phrase} to confirm", "", typed)]

    def save(self, values: dict) -> str:
        return values["phrase"]


class UserNameDialog(Dialog):
    """Asked once, when journals exist before any account does."""

    title_text = " Welcome to ARIA "
    intro = "Next, I'll ask which account your journals belong to."
    fields = [("name", "What's your name?", "Alex", prompts.parse_user_name)]
    save_label = "Next"
    cancel_label = "Quit"

    def save(self, values: dict) -> str:
        return values["name"]


class AccountDialog(Dialog):
    """Add an account. ``suggested`` pre-fills everything except the balance."""

    title_text = " New account "
    fields = [
        ("kind", "Paper or live?", "paper or live", accounts.clean_kind),
        ("label", "Short name", "US", accounts.clean_label),
        ("currency", "Account currency", "GBP", prompts.parse_home_currency),
        _START_FIELD,
        _SIZE_FIELD,
        _RISK_FIELD,
        _MARGIN_FIELD,
    ]

    def __init__(self, suggested: dict | None = None, user_name: str | None = None) -> None:
        super().__init__()
        self.suggested = suggested or {}
        self.user_name = user_name

    def initial(self, field_id: str) -> str:
        if field_id in ("size", "start"):
            return ""  # a balance from an old journal would be out of date
        fallback = prompts.DEFAULT_MARGIN_PERCENT if field_id == "margin" else ""
        return self.suggested.get(field_id) or fallback

    def focus_first(self) -> None:
        empty = [entry for entry in self.query(Input) if not entry.value]
        (empty or list(self.query(Input)))[0].focus()

    def save(self, values: dict) -> dict:
        return accounts.create_account(
            account_size=values["size"],
            risk_fraction=values["risk"],
            leverage=1,
            account_currency=values["currency"],
            user_name=self.user_name,
            kind=values["kind"],
            label=values["label"],
            max_margin_fraction=values["margin"],
            start_balance=values["start"],
        )


class EditAccountDialog(Dialog):
    """Change an account. Paper stays paper and live stays live."""

    fields = [
        ("label", "Short name", "US", accounts.clean_label),
        _START_FIELD,
        _SIZE_FIELD,
        _RISK_FIELD,
        _MARGIN_FIELD,
    ]

    def __init__(self, account: dict) -> None:
        super().__init__()
        self.account = account
        self.title_text = f" Edit {accounts.display_name(account)} "

    def initial(self, field_id: str) -> str:
        account = self.account
        return {
            "label": account["label"],
            "start": f"{account['start_balance']:.15g}" if account["start_balance"] else "",
            "size": f"{account['account_size']:.15g}",
            "risk": f"{account['risk_fraction'] * 100:g}",
            "margin": f"{account['max_margin_fraction'] * 100:g}",
        }[field_id]

    def save(self, values: dict) -> dict:
        key = self.account["account_key"]
        accounts.update_account(
            account_key=key,
            label=values["label"],
            account_size=values["size"],
            start_balance=values["start"],
            risk_fraction=values["risk"],
            max_margin_fraction=values["margin"],
        )
        return accounts.confirm_account(key)


class ReminderDialog(Dialog):
    """Weekly check that the saved account size is still right."""

    title_text = " Weekly check "
    save_label = "Confirm"
    cancel_label = "Later"

    def __init__(self, account: dict, days: int) -> None:
        super().__init__()
        self.account = account
        name = accounts.display_name(account)
        self.intro = f"{name}: the balance was last updated {days} days ago. Is it still right?"
        self.fields = [("size", f"Account size in {account['account_currency']}", "", _amount)]

    def initial(self, field_id: str) -> str:
        return f"{self.account['account_size']:.15g}"

    def save(self, values: dict) -> dict:
        key = self.account["account_key"]
        if values["size"] != self.account["account_size"]:
            accounts.update_account(account_size=values["size"], account_key=key)
        return accounts.confirm_account(key)


class ChatNameDialog(Dialog):
    """Name a new chat or rename one. Dismissed with the name."""

    def __init__(self, current: str | None = None) -> None:
        super().__init__()
        self.current = current
        self.title_text = " New chat " if current is None else " Rename chat "
        self.save_label = "Open" if current is None else "Save"
        self.intro = "ARIA uses the name as the subject of the chat."
        self.fields = [("name", "Name", "DAX, USDGBP, Revision...", chats.clean_title)]

    def initial(self, field_id: str) -> str:
        return self.current or ""

    def save(self, values: dict) -> str:
        return values["name"]


class AgentNameDialog(Dialog):
    """Asked after the user agrees to connect an agent. Dismissed with the name, or ``None``."""

    title_text = " Name it "
    save_label = "Connect"
    cancel_label = "Back"

    def __init__(self, key: str) -> None:
        super().__init__()
        self.key = key
        self.intro = f"What should ARIA call {agents.title(key)}? You can use it when you ask for a review."
        self.fields = [("name", "Name", agents.default_name(key), self._clean_name)]

    def _clean_name(self, text: str) -> str:
        return " ".join(text.split()) or agents.default_name(self.key)

    def initial(self, field_id: str) -> str:
        return agents.default_name(self.key)

    def save(self, values: dict) -> str:
        agents.connect(self.key, values["name"])
        return values["name"]
