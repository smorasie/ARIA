"""Pop-up windows: first-run questions, the weekly reminder and chat names."""

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static

from aria import account_repository as accounts
from aria import chats, prompts


def _amount(text: str) -> int | float:
    return prompts.parse_account_size(text.strip().lstrip("£$€").replace(",", ""))


class Dialog(ModalScreen):
    """A form where each field explains its own problem."""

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


class SetupDialog(Dialog):
    """First-run questions. Dismissed with the saved account, or ``None`` to leave."""

    title_text = " Welcome to ARIA "
    intro = "Let's get you set up. You'll only be asked this once."
    fields = [
        ("name", "What's your name?", "Alex", prompts.parse_user_name),
        ("currency", "Account (home) currency", "GBP", prompts.parse_home_currency),
        ("size", "Account size", "10000", _amount),
        ("risk", "Risk per trade, in percent", "1", prompts.parse_risk_fraction),
    ]
    save_label = "Start"
    cancel_label = "Quit"

    def key_escape(self) -> None:
        """Escape does nothing here, so answers aren't lost by accident."""

    def save(self, values: dict) -> dict:
        return accounts.create_account(
            account_size=values["size"],
            risk_fraction=values["risk"],
            leverage=1,
            account_currency=values["currency"],
            user_name=values["name"],
        )


class ReminderDialog(Dialog):
    """Weekly check that the saved account size is still right."""

    title_text = " Weekly check "
    save_label = "Confirm"
    cancel_label = "Later"

    def __init__(self, account: dict, days: int) -> None:
        super().__init__()
        self.account = account
        self.intro = f"Your account size was last updated {days} days ago. Is it still right?"
        self.fields = [("size", f"Account size in {account['account_currency']}", "", _amount)]

    def initial(self, field_id: str) -> str:
        return f"{self.account['account_size']:.15g}"

    def save(self, values: dict) -> dict:
        if values["size"] != self.account["account_size"]:
            accounts.update_account(account_size=values["size"])
        return accounts.confirm_account()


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
