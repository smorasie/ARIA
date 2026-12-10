"""Questions ARIA asks in the terminal, shared by commands and chat.

Exchange rates are always asked for directly, so they come from the user and never
from an AI model.
"""

import math
from datetime import datetime, timedelta, timezone

from aria import account_repository as accounts
from aria import console
from aria import exchange_rates as rates
from aria import journal as journals


def number(text: str) -> int | float:
    """Convert text to a number, keeping whole numbers as ``int``."""
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"'{text}' is not a number.") from None
    if not math.isfinite(value):
        raise ValueError(f"'{text}' is not a finite number.")
    return int(value) if value.is_integer() else value


def ask_number(label: str) -> int | float:
    while True:
        try:
            return number(console.ask(f"{label}: ").strip())
        except ValueError as error:
            console.show(error)


def ask_optional(label: str) -> str | None:
    return console.ask(f"{label} (Enter to skip): ").strip() or None


def ask_optional_number(label: str) -> int | float | None:
    while True:
        answer = ask_optional(label)
        if answer is None:
            return None
        try:
            return number(answer)
        except ValueError as error:
            console.show(error)


def ask_quantity() -> int:
    while True:
        value = ask_number("Contracts")
        if isinstance(value, int) and value >= 1:
            return value
        console.show("Contracts must be a whole number of at least one.")


def ask_time(label: str, trade_date: str, not_before: datetime | None = None) -> datetime:
    while True:
        try:
            value = journals.parse_utc_time(console.ask(f"{label}: "), trade_date)
        except ValueError as error:
            console.show(error)
            continue
        if not_before is not None and value < not_before:
            console.show("Closing time cannot be before opening time.")
            continue
        return value


def ask_bullets(label: str) -> list[str]:
    """Collect one bullet per line until an empty line."""
    return [line.removeprefix("- ").strip() for line in console.ask_lines(label)]


def ask_yes_no(label: str) -> bool | None:
    while True:
        answer = console.ask(f"{label} [y/n, Enter to skip]: ").strip().lower()
        if not answer:
            return None
        if answer in {"y", "yes"}:
            return True
        if answer in {"n", "no"}:
            return False
        console.show("Please answer y or n.")


def confirm(label: str) -> bool:
    """Ask for a yes or no answer; pressing Enter means yes."""
    while True:
        answer = console.ask(f"{label} [Y/n]: ").strip().lower()
        if answer in {"", "y", "yes"}:
            return True
        if answer in {"n", "no"}:
            return False
        console.show("Please answer y or n.")


def _describe_age(record: dict) -> str:
    hours = rates.rate_age(record).total_seconds() / 3600
    if hours < 1:
        return "under an hour ago"
    if hours < 48:
        return f"{hours:.0f} hours ago"
    return f"{hours / 24:.0f} days ago"


def resolve_rate(currency: str, home_currency: str, override=None) -> int | float:
    """Return home currency per 1 unit, asking the user if no rate is 12 hours fresh."""
    if currency == home_currency:
        return 1
    if override is not None:
        rates.save_rate(currency, home_currency, override)
        return override

    record = rates.get_rate(currency, home_currency)
    if rates.is_fresh(record):
        console.show(
            f"Using 1 {currency} = {record['home_per_unit']:g} {home_currency} "
            f"(updated {_describe_age(record)})."
        )
        return record["home_per_unit"]

    last = ""
    if record is not None:
        last = f" (last: {record['home_per_unit']:g}, {_describe_age(record)})"
    while True:
        value = ask_number(f"How many {home_currency} is 1 {currency} right now?{last}")
        try:
            rates.save_rate(currency, home_currency, value)
        except ValueError as error:
            console.show(error)
            continue
        return value


ACCOUNT_REMINDER_AGE = timedelta(days=7)


def _ask_until_valid(label: str, convert):
    """Ask until ``convert`` accepts the answer, showing why it did not."""
    while True:
        try:
            return convert(console.ask(f"{label}: ").strip())
        except ValueError as error:
            console.show(error)


def parse_account_size(text: str) -> int | float:
    value = number(text)
    if value <= 0:
        raise ValueError("Account size must be greater than zero.")
    return value


def parse_risk_fraction(text: str) -> float:
    value = number(text.removesuffix("%").strip())
    if not 0 < value <= 100:
        raise ValueError("Risk must be above 0 and at most 100 percent.")
    return value / 100


def parse_home_currency(text: str) -> str:
    return rates.normalize_currency(text)


def parse_user_name(text: str) -> str:
    if not text:
        raise ValueError("Please enter a name.")
    return text


def first_run_setup() -> dict:
    """Ask for everything ARIA needs to remember, then save it."""
    console.show("Welcome to ARIA. Let's get you set up. I'll remember this for next time.\n")
    name = _ask_until_valid("What's your name?", parse_user_name)
    currency = _ask_until_valid("Your account (home) currency, such as GBP", parse_home_currency)
    size = _ask_until_valid(f"Your account size in {currency}", parse_account_size)
    risk = _ask_until_valid("How much do you risk per trade, in percent?", parse_risk_fraction)
    account = accounts.create_account(
        account_size=size,
        risk_fraction=risk,
        leverage=1,
        account_currency=currency,
        user_name=name,
    )
    console.show(f"\nYou're all set, {name}: {size:,.2f} {currency}, risking {risk * 100:g}% per trade.\n")
    return account


def confirmed_age(account: dict, now: datetime) -> timedelta:
    try:
        confirmed = datetime.fromisoformat(str(account["last_confirmed_at"]))
    except ValueError:
        return ACCOUNT_REMINDER_AGE
    if confirmed.tzinfo is None:
        confirmed = confirmed.replace(tzinfo=timezone.utc)
    return now - confirmed


def remind_if_account_is_old(account: dict, *, now: datetime | None = None) -> dict:
    """Ask for the current account size if it was last confirmed a week or more ago."""
    current = now or datetime.now(timezone.utc)
    age = confirmed_age(account, current)
    if age < ACCOUNT_REMINDER_AGE:
        return account

    currency = account["account_currency"]
    console.show(
        f"It's been {age.days} days since your account size was last updated. "
        f"I have {account['account_size']:,.2f} {currency}."
    )
    while True:
        answer = console.ask(f"Current size in {currency} (Enter if it hasn't changed): ").strip()
        if not answer:
            break
        try:
            accounts.update_account(account_size=parse_account_size(answer.replace(",", "")))
        except ValueError as error:
            console.show(error)
            continue
        break
    return accounts.confirm_account()
