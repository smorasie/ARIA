"""Text for the side panel and chat messages. Figures come from ARIA's own records."""

import re
from datetime import datetime, timezone

from rich.text import Text

from aria import account_repository as accounts
from aria import analysis
from aria import exchange_rates as rates
from aria import journal as journals
from aria import prompts
from aria.tui.theme import DIM, GREEN, RED, YELLOW

LABEL_WIDTH = 12


def _heading(title: str) -> Text:
    return Text.assemble((title, f"bold {RED}"))


def _row(text: Text, label: str, value: str, style: str = "") -> None:
    text.append(f"\n{label:<{LABEL_WIDTH}}", style=DIM)
    text.append(value, style=style)


def _result_style(value: float) -> str:
    return GREEN if value > 0 else RED if value < 0 else ""


def _days_ago(days: int) -> str:
    return "today" if days < 1 else "yesterday" if days == 1 else f"{days} days ago"


def account_panel(account: dict | None) -> Text:
    text = _heading("ACCOUNT")
    if account is None:
        text.append("\nNot set up yet.", style=DIM)
        return text
    currency = account["account_currency"]
    size, risk = account["account_size"], account["risk_fraction"]
    age = prompts.confirmed_age(account, datetime.now(timezone.utc))
    _row(text, "Name", account.get("user_name") or "not given")
    _row(text, "Size", f"{size:,.2f} {currency}", "bold")
    _row(text, "Risk", f"{risk * 100:g}% per trade")
    _row(text, "Max risk", f"{size * risk:,.2f} {currency}")
    old = age >= prompts.ACCOUNT_REMINDER_AGE
    _row(text, "Updated", _days_ago(age.days), YELLOW if old else "")
    for record in rates.list_rates(currency):
        fresh = rates.is_fresh(record)
        value = f"{record['home_per_unit']:g} {currency}" + ("" if fresh else " (old)")
        _row(text, f"1 {record['currency']}", value, "" if fresh else DIM)
    return text


def performance_panel(data: analysis.JournalData, account: dict | None) -> Text:
    text = _heading("PERFORMANCE")
    if account is None:
        text.append("\nNo results yet.", style=DIM)
        return text
    currency = account["account_currency"]
    view = analysis.overview(data, currency)
    summary = view.summary
    if summary is None:
        text.append("\nNo closed trades yet.", style=DIM)
    else:
        _row(text, "Net", f"{summary.total:+,.2f} {currency}", f"bold {_result_style(summary.total)}")
        _row(text, "Trades", f"{summary.trades} ({summary.wins}W {summary.losses}L)")
        _row(text, "Win rate", f"{summary.win_rate:.0%}")
        _row(text, "Expectancy", f"{summary.expectancy:+,.2f}", _result_style(summary.expectancy))
        if summary.r_expectancy is not None:
            _row(text, "In R", f"{summary.r_expectancy:+.2f}R ({summary.r_trades} of {summary.trades})")
        if summary.average_win is not None:
            _row(text, "Avg win", f"{summary.average_win:+,.2f}")
        if summary.average_loss is not None:
            _row(text, "Avg loss", f"{summary.average_loss:+,.2f}")
        text.append(f"\n{'Latest':<{LABEL_WIDTH}}", style=DIM)
        for result in view.recent:
            symbol = "▲" if result > 0 else "▼" if result < 0 else "■"
            text.append(symbol, style=_result_style(result))
        if summary.trades < analysis.MIN_RELIABLE_TRADES:
            text.append("\nSmall sample: early indication.", style=f"italic {DIM}")
        if len(view.account_types) > 1:
            text.append(f"\nMixes {', '.join(view.account_types)}.", style=f"italic {DIM}")
    if view.other_currencies:
        text.append(f"\nLeft out, other currency: {view.other_currencies}", style=DIM)
    if data.problems:
        text.append(f"\nUnreadable journals: {len(data.problems)}", style=YELLOW)
    return text


def plans_panel() -> Text:
    text = _heading("OPEN PLANS")
    try:
        planned = journals.planned_journals()
        lines = [
            (plan["trade_id"], f"{plan['instrument']['symbol']} {plan['plan']['direction']}")
            for plan in planned
        ]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        text.append("\nA journal could not be read.", style=YELLOW)
        return text
    if not lines:
        text.append("\nNone waiting.", style=DIM)
    for trade_id, description in lines[-8:]:
        _row(text, trade_id, f" {description}")
    if len(lines) > 8:
        text.append(f"\nand {len(lines) - 8} older", style=DIM)
    return text


def side_panels() -> tuple[Text, Text, Text]:
    account = accounts.retrieve_active_account()
    data = analysis.load_journal_data()
    return account_panel(account), performance_panel(data, account), plans_panel()


_SIGNED_MONEY = re.compile(r"(?<![\w.])([+-])[\d,]+\.\d+R?")


def message_text(kind: str, body: str) -> Text:
    """Style one chat message. ``body`` is never treated as markup."""
    if kind == "user":
        return Text.assemble(("You\n", f"bold {RED}"), body)
    if kind == "aria":
        return Text.assemble(("ARIA\n", f"bold {GREEN}"), body)
    if kind != "data":
        return Text(body)
    text = Text()
    for number, line in enumerate(body.strip("\n").split("\n")):
        if number:
            text.append("\n")
        if line.startswith("### "):
            text.append(line.removeprefix("### "), style=f"bold {RED}")
            continue
        line = line.removeprefix(" | ")
        offset = len(text)
        text.append(line)
        for match in _SIGNED_MONEY.finditer(line):
            style = GREEN if match.group(1) == "+" else RED
            text.stylize(style, offset + match.start(), offset + match.end())
    return text
