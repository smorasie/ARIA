"""Questions ARIA asks in the terminal, shared by commands and chat.

Exchange rates are always asked for directly, so they come from the user and never
from an AI model.
"""

import math
import sqlite3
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
            value = journals.parse_trade_time(console.ask(f"{label}: "), trade_date)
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


def ask_review() -> dict:
    """Ask the review questions for a closed trade. Every one can be skipped."""
    return {
        "followed_plan": ask_yes_no("Did you follow the plan?"),
        "mistakes": ask_bullets("Any mistakes? Skip if none"),
        "emotional_state": ask_bullets("How were you feeling? Skip if you'd rather not say"),
        "lesson": ask_bullets("What is the lesson from this trade?"),
    }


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


def confirm(label: str, *, default: bool = True) -> bool:
    """Ask for a yes or no answer; pressing Enter gives the default."""
    while True:
        answer = console.ask(f"{label} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
        if not answer:
            return default
        if answer in {"y", "yes"}:
            return True
        if answer in {"n", "no"}:
            return False
        console.show("Please answer y or n.")


def _may_already_count(account: dict, closed_at: str | None) -> bool:
    """Whether the user stated the balance after this trade had closed.

    Balances updated here don't count as stated, so recording several trades late still works.
    """
    try:
        closed = datetime.fromisoformat(str(closed_at))
        stated = datetime.fromisoformat(str(account["last_confirmed_at"]))
    except ValueError:
        return False
    closed, stated = (
        moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
        for moment in (closed, stated)
    )
    return stated > closed


def offer_balance_update(account_key: str, closed: dict) -> None:
    """After a close is saved, ask before adding its result to the balance.

    The close is already saved, so nothing here may make it look as if it wasn't.
    """
    try:
        net = closed["result"]["net_pnl"]
        currency = closed["instrument"]["account_currency"]
        while True:
            account = accounts.validate_account(account_key)
            name = accounts.display_name(account)
            before = account["account_size"]
            after = round(before + net, 2)
            if currency != account["account_currency"]:
                console.show(
                    f"{name} balance not changed: the result is in {currency} and the "
                    f"account is in {account['account_currency']}."
                )
                return
            if not net:
                return
            if after <= 0:
                console.show(
                    f"{name} balance not changed: {before:,.2f} {net:+,.2f} would leave "
                    f"{after:,.2f}. Enter the real balance with F3 and Edit."
                )
                return
            default = account["kind"] != "live"
            if _may_already_count(account, closed["execution"].get("closed_at")):
                console.show(
                    "You set this balance after the trade closed, so it may already "
                    "include this result."
                )
                default = False
            question = (
                f"Update {name} balance {before:,.2f} → {after:,.2f} {currency} ({net:+,.2f})?"
            )
            if not confirm(question, default=default):
                console.show(f"{name} balance left at {before:,.2f} {currency}.")
                return
            try:
                accounts.update_account(
                    account_key=account_key, account_size=after, expected_size=before
                )
            except accounts.BalanceChangedError as error:
                console.show(f"{error} Here it is again.")
                continue
            console.show(f"{name} balance is now {after:,.2f} {currency}.")
            return
    except (EOFError, KeyboardInterrupt):
        console.show("The trade is saved. The balance was not changed.")
    except (ValueError, LookupError, RuntimeError, OSError, sqlite3.Error) as error:
        console.show(f"The trade is saved, but the balance was not changed: {error}")


def confirm_for_account(label: str, account: dict | None) -> bool:
    """Confirm a save. For a live account, pressing Enter means no."""
    return confirm(label, default=account is None or account["kind"] != "live")


def _refuse_archived(journal: dict) -> None:
    owner = journals.account_id_of(journal)
    for account in accounts.archived_accounts():
        if account["account_key"] == owner:
            raise accounts.AccountArchivedError(
                f"{accounts.display_name(account)} is archived, so its journals are read-only."
            )


def _whole_number(text: str) -> int:
    value = number(text)
    if not isinstance(value, int) or value < 1:
        raise ValueError("Enter a whole number of contracts, at least 1.")
    return value


def _price(text: str) -> int | float:
    value = number(text)
    if value <= 0:
        raise ValueError("A price must be greater than zero.")
    return value


def move_to_live(
    trade_id: str | None, account_id: str | None = None, opened: str | None = None
) -> str | None:
    """Turn a plan into a live position after a yes. Return its ID, or ``None``."""
    from aria import forex  # it imports this module

    if trade_id is None:
        hidden = {account["account_key"] for account in accounts.archived_accounts()}
        planned = [
            plan
            for plan in journals.planned_journals(account_id)
            if journals.account_id_of(plan) not in hidden
        ]
        if not planned:
            raise journals.JournalNotFoundError("There are no open plans to make live.")
        if len(planned) == 1:
            trade_id = planned[0]["trade_id"]
        else:
            console.show("Open plans")
            for plan in planned:
                console.show(
                    f"  {plan['trade_id']}  {plan['instrument']['symbol']}  "
                    f"{plan['plan']['direction']}"
                )
            trade_id = ask_optional("Trade ID to make live")
            if trade_id is None:
                return None
    journal = journals.load_journal(trade_id)
    if account_id is not None:
        journals.require_account(journal, account_id)
    _refuse_archived(journal)
    owner = journals.account_id_of(journal)
    if not owner:
        journals.require_account(journal, "")
    account = accounts.validate_account(owner)
    if journal["execution"]["status"] == journals.STATUS_PLANNED:
        journals.require_no_opposite(journal)  # say so before asking anything
    if journal["execution"]["status"] != journals.STATUS_PLANNED:
        raise journals.JournalStateError(
            f"Trade {trade_id} is '{journal['execution']['status']}', so it cannot go live."
        )
    # Don't ask anything if not even one contract can be afforded.
    if shortfall := journals.margin_shortfall(account, journals.margin_of(journal, 1) or 0):
        raise journals.JournalStateError(shortfall)
    plan = journal["plan"]
    planned = plan["risk"]["planned_position_size"]
    price = plan["entry"]["planned_price"]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    console.show(
        f"\nOpening {trade_id}: {journal['instrument']['symbol']} {plan['direction']}. "
        "Confirm what you actually did; Enter keeps the value in brackets."
    )
    # What was planned is only a suggestion: the platform may show something else.
    if forex.is_forex(journal):
        quantity = ask_with_default("Units or lots opened", forex.parse_size, f"{planned}")
    else:
        quantity = ask_with_default("Contracts opened", _whole_number, f"{planned}")
    actual_entry = ask_with_default("Opening price", _price, f"{price:g}" if price else None)
    opened_at = ask_with_default(
        "Opening time UTC (HH:MM)",
        lambda text: journals.parse_trade_time(text, today),
        opened or datetime.now(timezone.utc).strftime("%H:%M"),
    )
    margin = journals.margin_of(journal, quantity) or 0
    console.show(
        f"\nTrade {trade_id}: {journal['instrument']['symbol']} {plan['direction']}, "
        f"{forex.size_text(journal, quantity)} at {actual_entry:g}, opened {opened_at:%H:%M} UTC, "
        f"margin {margin:,.2f} {account['account_currency']}"
    )
    if quantity > planned:
        console.show(f"Note: that is more than the {forex.size_text(journal, planned)} planned.")
    question = f"Make this a live position in {accounts.display_name(account)}?"
    if shortfall := journals.margin_shortfall(account, margin):
        raise journals.JournalStateError(shortfall)
    warning = journals.margin_warning(account, margin)
    if warning:
        console.show(warning)
        # Over the cap, pressing Enter always means no.
        agreed = confirm(f"Over your margin cap. {question}", default=False)
    else:
        agreed = confirm_for_account(question, account)
    if not agreed:
        return None
    journals.go_live(
        trade_id, opened_at=opened_at, quantity=quantity, actual_entry=actual_entry
    )
    return trade_id


def move_back_to_plan(trade_id: str | None, account_id: str | None = None) -> str | None:
    """Turn a live position back into a plan after a yes. Return its ID, or ``None``."""
    from aria import forex  # it imports this module

    if trade_id is None:
        hidden = {account["account_key"] for account in accounts.archived_accounts()}
        live = [
            journal
            for journal in journals.live_journals(account_id)
            if journals.account_id_of(journal) not in hidden
        ]
        if not live:
            raise journals.JournalNotFoundError("There are no live positions to move back.")
        if len(live) == 1:
            trade_id = live[0]["trade_id"]
        else:
            console.show("Live positions")
            for journal in live:
                console.show(
                    f"  {journal['trade_id']}  {journal['instrument']['symbol']}  "
                    f"{journal['plan']['direction']}"
                )
            trade_id = ask_optional("Trade ID to move back to plan")
            if trade_id is None:
                return None
    journal = journals.load_journal(trade_id)
    if account_id is not None:
        journals.require_account(journal, account_id)
    _refuse_archived(journal)
    owner = journals.account_id_of(journal)
    if not owner:
        journals.require_account(journal, "")
    account = accounts.validate_account(owner)
    if journal["execution"]["status"] != journals.STATUS_LIVE:
        raise journals.JournalStateError(
            f"Trade {trade_id} is '{journal['execution']['status']}', not a live position."
        )
    console.show(
        f"\nTrade {trade_id}: {journal['instrument']['symbol']} {journal['plan']['direction']}, "
        f"{forex.size_text(journal, journal['execution'].get('quantity'))}. Its opening details will be "
        "cleared. This changes only ARIA's record, not anything at your broker."
    )
    if not confirm_for_account(
        f"Move it back to plans in {accounts.display_name(account)}?", account
    ):
        return None
    journals.back_to_plan(trade_id)
    return trade_id


def confirm_journal_deletion(
    trade_id: str | None, account_id: str | None = None
) -> str | None:
    """Identify and delete an open journal after an explicit yes."""
    if trade_id is None:
        hidden = {account["account_key"] for account in accounts.archived_accounts()}
        planned = [
            plan
            for plan in journals.planned_journals(account_id)
            if journals.account_id_of(plan) not in hidden
        ]
        if not planned:
            raise journals.JournalNotFoundError("There are no open plans to delete.")
        if len(planned) == 1:
            trade_id = planned[0]["trade_id"]
        else:
            console.show("Open plans")
            for plan in planned:
                console.show(
                    f"  {plan['trade_id']}  {plan['instrument']['symbol']}  "
                    f"{plan['plan']['direction']}"
                )
            trade_id = ask_optional("Trade ID to delete")
            if trade_id is None:
                return None
    journal = journals.load_journal(trade_id)
    if account_id is not None:
        journals.require_account(journal, account_id)
    journals.require_deletable_journal(trade_id, journal)
    _refuse_archived(journal)
    symbol = journal["instrument"]["symbol"]
    direction = journal["plan"]["direction"]
    owner = next(
        (
            f" from {accounts.display_name(account)}"
            for account in accounts.list_accounts()
            if account["account_key"] == journals.account_id_of(journal)
        ),
        "",
    )
    question = f"Permanently delete journal {trade_id} ({symbol} {direction}){owner}?"
    if not ask_yes_no(question):
        return None
    _refuse_archived(journal)
    journals.delete_journal(trade_id, confirmed_journal=journal)
    return trade_id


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


def resolve_margin_rate(instrument: dict, home_currency: str) -> int | float | None:
    """Return the rate needed to convert a saved margin, or ``None`` if none is.

    No extra rate is needed when the margin is in the home currency, or in the
    contract's currency, whose rate is asked for anyway.
    """
    currency = instrument.get("initial_margin_currency")
    if not currency or currency in (home_currency, instrument["quote_currency"]):
        return None
    return resolve_rate(currency, home_currency)


ACCOUNT_REMINDER_AGE = timedelta(days=7)


def ask_until_valid(label: str, convert):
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


def parse_percent(text: str) -> float:
    value = number(text.removesuffix("%").strip())
    if not 0 < value <= 100:
        raise ValueError("It must be above 0 and at most 100 percent.")
    return value / 100


DEFAULT_MARGIN_PERCENT = "50"


def ask_with_default(label: str, convert, default: str | None = None):
    if not default:
        return ask_until_valid(label, convert)
    return ask_until_valid(f"{label} [{default}]", lambda text: convert(text or default))


def ask_new_account(suggested: dict | None = None, *, label: str | None = None) -> dict:
    """Ask for everything a new account needs, then save it.

    ``suggested`` only pre-fills answers. A balance is never suggested.
    """
    values = suggested or {}
    name = accounts.saved_user_name()
    if not name:
        name = ask_until_valid("What's your name?", parse_user_name)
    kind = ask_with_default("Paper or live?", accounts.clean_kind, values.get("kind"))
    existing = accounts.list_accounts()

    def free_label(text: str) -> str:
        cleaned = accounts.clean_label(text)
        for other in existing:
            if (other["kind"], other["label"].casefold()) == (kind, cleaned.casefold()):
                raise ValueError(f"{accounts.display_name(other)} already exists.")
        return cleaned

    first_account = label is not None  # a brand new account, so it starts with today's balance
    if label is None:
        label = ask_with_default(
            "A short name for the account, such as US", free_label, values.get("label")
        )
    currency = ask_with_default(
        "Account (home) currency, such as GBP", parse_home_currency, values.get("currency")
    )
    start = None
    if not first_account:
        start = ask_until_valid(
            f"Start balance in {currency}, to track what it earns or loses",
            lambda text: parse_account_size(text.replace(",", "")),
        )
    size = ask_until_valid(
        f"Account size in {currency}, as it is now",
        lambda text: parse_account_size(text.replace(",", "")),
    )
    risk = ask_with_default(
        "How much do you risk per trade, in percent?", parse_risk_fraction, values.get("risk")
    )
    margin = ask_with_default(
        "Most of the account to use as margin, in percent",
        parse_percent,
        values.get("margin") or DEFAULT_MARGIN_PERCENT,
    )
    return accounts.create_account(
        account_size=size,
        risk_fraction=risk,
        leverage=1,
        account_currency=currency,
        user_name=name,
        kind=kind,
        label=label,
        max_margin_fraction=margin,
        start_balance=size if start is None else start,
    )


def first_run_setup() -> dict:
    """Ask for everything ARIA needs to remember, then save it."""
    console.show("Welcome to ARIA. Let's get you set up. I'll remember this for next time.\n")
    account = ask_new_account(label="Main")
    console.show(
        f"\nYou're all set, {account['user_name']}: {accounts.display_name(account)}, "
        f"{account['account_size']:,.2f} {account['account_currency']}, "
        f"risking {account['risk_fraction'] * 100:g}% per trade.\n"
    )
    return account


def choose(title: str, options: list[str], *, default: int | None = None, other=None):
    """Ask the user to pick a numbered option and return its position.

    ``other``, if given, reads an answer typed in words. It returns ``None`` if it can't.
    """
    console.show(title)
    for position, option in enumerate(options, 1):
        console.show(f"  {position}. {option}")

    def picked(text: str) -> int:
        if not text and default is not None:
            return default
        if not text.isdecimal() or not 1 <= int(text) <= len(options):
            wanted = f"Choose a number from 1 to {len(options)}"
            if other:
                if text and not text.isdecimal() and (found := other(text)) is not None:
                    return found
                wanted += ", or type it in words"
            raise ValueError(f"{wanted}.")
        return int(text) - 1

    hint = "" if default is None else f" [{default + 1}]"
    return ask_until_valid(f"Number{hint}", picked)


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
        f"{accounts.display_name(account)}: "
        f"it's been {age.days} days since your account size was last updated. "
        f"I have {account['account_size']:,.2f} {currency}."
    )
    while True:
        answer = console.ask(f"Current size in {currency} (Enter if it hasn't changed): ").strip()
        if not answer:
            break
        try:
            accounts.update_account(
                account_size=parse_account_size(answer.replace(",", "")),
                account_key=account["account_key"],
            )
        except ValueError as error:
            console.show(error)
            continue
        break
    return accounts.confirm_account(account["account_key"])
