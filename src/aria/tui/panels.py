"""Text for the side panel and chat messages. Figures come from ARIA's own records."""

import re
from datetime import datetime, timezone

from rich.text import Text

from aria import account_repository as accounts
from aria import analysis
from aria import exchange_rates as rates
from aria import journal as journals
from aria import prompts
from aria import rule_checks, rules
from aria.tui.theme import BADGE_TEXT, DIM, GREEN, PAPER, RED, YELLOW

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


def badge(account: dict | None) -> Text:
    if account is None:
        return Text("NO ACCOUNT", style=DIM)
    colour = RED if account["kind"] == "live" else PAPER
    return Text.assemble(
        (f" {account['kind'].upper()} ", f"bold {BADGE_TEXT} on {colour}"),
        (f" {account['label']}", "bold"),
    )


def chat_tag(account: dict | None, *, archived: bool = False) -> Text:
    if account is None:
        return Text("archived" if archived else "no account", style=DIM)
    live = account["kind"] == "live"
    return Text(f"{'L' if live else 'P'}·{account['label']}", style=RED if live else PAPER)


def accounts_panel(
    data: analysis.JournalData, found: list[dict], current: str | None
) -> Text:
    text = _heading("ACCOUNTS")
    if found:
        text.append(f"\n{'':10}{'now':>9}{'+/-':>9}", style=DIM)
    for kind in ("live", "paper"):
        group = [account for account in found if account["kind"] == kind]
        if not group:
            continue
        text.append(f"\n{kind.upper()}", style=f"bold {DIM}")
        for account in group:
            change = accounts.change_since_start(account)
            here = account["account_key"] == current
            text.append(f"\n{'▸' if here else ' '} ", style=RED)
            text.append(f"{account['label'][:8]:<8}", style="bold" if here else "")
            text.append(f"{account['account_size']:>9,.0f}")
            if change is None:
                text.append(f"{'-':>9}", style=DIM)
            else:
                text.append(f"{change:>+9,.0f}", style=_result_style(change))
    if not found:
        text.append("\nNone set up yet.", style=DIM)
    if archived := len(accounts.archived_accounts()):
        text.append(f"\nARCHIVED {archived} · F3 to restore", style=DIM)
    if loose := data.unassigned(accounts.known_keys()):
        text.append(f"\nUNASSIGNED {loose} · F3 to review", style=YELLOW)
    return text


def account_panel(account: dict | None) -> Text:
    text = _heading("ACCOUNT")
    if account is None:
        text.append("\nNone chosen for this chat. Press F3.", style=DIM)
        return text
    currency = account["account_currency"]
    size, risk = account["account_size"], account["risk_fraction"]
    age = prompts.confirmed_age(account, datetime.now(timezone.utc))
    _row(text, "Name", account.get("user_name") or "not given")
    _row(text, "Account", accounts.display_name(account), "bold")
    start = account["start_balance"]
    change = accounts.change_since_start(account)
    if start is None:
        _row(text, "Start", "not set (F3)", YELLOW)
    else:
        _row(text, "Start", f"{start:,.2f} {currency}")
    _row(text, "Now", f"{size:,.2f} {currency}", "bold")
    if change is not None:
        label = "Earned" if change >= 0 else "Lost"
        percent = change / start * 100
        style = _result_style(change)
        _row(text, label, f"{change:+,.2f}", f"bold {style}")
        _row(text, "Change", f"{percent:+.2f}%", style)
    _row(text, "Risk", f"{risk * 100:g}% per trade")
    _row(text, "Max risk", f"{size * risk:,.2f} {currency}")
    _row(text, "Margin cap", f"{account['max_margin_fraction'] * 100:g}%")
    try:
        used = journals.live_margin(account["account_key"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        used = 0  # the positions panel says a journal can't be read
    if used:
        over = used > size * account["max_margin_fraction"]
        _row(text, "In use", f"{used:,.2f} {currency}", f"bold {RED}" if over else "")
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
        _row(text, "All trades", f"{summary.total:+,.2f} {currency}", f"bold {_result_style(summary.total)}")
        _row(text, "Trades", f"{summary.trades} ({summary.wins}W {summary.losses}L)")
        _row(text, "Win rate", f"{summary.win_rate:.0%}")
        _row(text, "Expectancy", f"{summary.expectancy:+,.2f}", _result_style(summary.expectancy))
        if summary.r_expectancy is not None:
            _row(text, "In R", f"{summary.r_expectancy:+.2f}R ({summary.r_trades}/{summary.trades})")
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
    if view.other_currencies:
        text.append(f"\nLeft out, other currency: {view.other_currencies}", style=DIM)
    if data.problems:
        text.append(f"\nUnreadable journals: {len(data.problems)}", style=YELLOW)
    return text


def plans_panel(account: dict | None) -> Text:
    """Live positions first, then the plans not yet opened."""
    live = _waiting_list("LIVE POSITIONS", account, journals.live_journals, "None open.")
    if "None open." not in live.plain and account is not None:
        live.append("\nIn chat: back to plan <trade ID>", style=DIM)
    plans = _waiting_list("OPEN PLANS", account, journals.planned_journals, "None waiting.")
    if account is not None and plans.plain.count("\n"):
        if "None waiting." not in plans.plain:
            plans.append("\nIn chat: go live <trade ID>", style=DIM)
            plans.append("\n         delete journal <trade ID>", style=DIM)
    return Text("\n\n").join([live, plans])


def _waiting_list(title: str, account: dict | None, find, empty: str) -> Text:
    text = _heading(title)
    if account is None:
        text.append(f"\n{empty}", style=DIM)
        return text
    try:
        lines = [
            (plan["trade_id"], f"{plan['instrument']['symbol']} {plan['plan']['direction']}")
            for plan in find(account["account_key"])
        ]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        text.append("\nA journal could not be read.", style=YELLOW)
        return text
    if not lines:
        text.append(f"\n{empty}", style=DIM)
    for trade_id, description in lines[-8:]:
        _row(text, trade_id, f" {description}")
    if len(lines) > 8:
        text.append(f"\nand {len(lines) - 8} older", style=DIM)
    return text


def rules_panel(data: analysis.JournalData, account: dict | None) -> Text:
    text = _heading("RULES")
    if account is None:
        text.append("\nNo account chosen.", style=DIM)
        return text
    found = rules.list_rules(account)
    if not found:
        text.append("\nNone set. F4 to add.", style=DIM)
        return text
    active = [rule for rule in found if rule.enabled]
    paused = len(found) - len(active)
    _row(text, "On", f"{len(active)}" + (f" ({paused} paused)" if paused else ""))
    if not active:
        return text
    trades, findings = rule_checks.check_history(active, data.records)
    today = datetime.now(timezone.utc).date()
    broken = {item.trade for item in findings if item.state == rule_checks.BROKEN}
    today_broken = sum(trade.day == today for trade in broken)
    unclear = any(item.state == rule_checks.UNKNOWN for item in findings)
    # Green only when there was nothing it couldn't check.
    style = f"bold {RED}" if broken else "" if unclear else GREEN
    _row(text, "Broken", f"{len(broken)} of {len(trades)} trades", style)
    _row(text, "Today", f"{today_broken} broken", f"bold {RED}" if today_broken else "")
    if broken:
        _row(text, "Latest", max(broken, key=lambda trade: trade.order).trade_id, RED)
    caps = [
        rule.params["limit"] for rule in active
        if rule.metric == "trades_day"
        and not rule.params.get("only_symbol") and not rule.params.get("only_strategy")
    ]
    if caps:
        cap, done = min(caps), sum(trade.day == today for trade in trades)
        _row(text, "Trades", f"{done} of {cap} today", YELLOW if done >= cap else "")
    if unclear:
        text.append("\nSome trades can't be checked.", style=DIM)
    text.append("\nF4 for details", style=DIM)
    return text


def side_panels(current: str | None = None) -> tuple[Text, Text, Text, Text, Text]:
    """Return the left side's panels, for the account of the chat on screen."""
    found = accounts.list_accounts()
    account = next((item for item in found if item["account_key"] == current), None)
    data = analysis.load_journal_data()
    own = data.for_account(current) if account else analysis.JournalData([], [], data.problems)
    return (
        accounts_panel(data, found, current),
        account_panel(account),
        performance_panel(own, account),
        plans_panel(account),
        rules_panel(own, account),
    )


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
        if line.lstrip().startswith("✗"):
            text.append(line, style=RED)
            continue
        offset = len(text)
        text.append(line)
        if (flag := line.find("✗")) >= 0:
            text.stylize(RED, offset + flag, offset + len(line))
        for match in _SIGNED_MONEY.finditer(line):
            style = GREEN if match.group(1) == "+" else RED
            text.stylize(style, offset + match.start(), offset + match.end())
    return text
