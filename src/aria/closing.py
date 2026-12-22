"""Close a position from chat by asking the user, so nothing is filled in for them."""

from datetime import datetime

from aria import account_repository as accounts
from aria import agents, console, forex, prompts, rule_book
from aria import journal as journals


def _choose(trade_id: str | None, account_id: str, symbol: str | None) -> str | None:
    if trade_id:
        return trade_id
    live = journals.live_journals(account_id)
    if symbol:
        live = [item for item in live if item["instrument"]["symbol"] == symbol.upper()]
    if not live:
        named = f" in {symbol.upper()}" if symbol else ""
        raise journals.JournalNotFoundError(
            f"You have no live position{named}. To record a plan you traded, give its trade ID."
        )
    if len(live) == 1:
        return live[0]["trade_id"]
    console.show("Live positions")
    for item in live:
        console.show(
            f"  {item['trade_id']}  {item['instrument']['symbol']}  {item['plan']['direction']}, "
            f"{forex.size_text(item, item['execution']['quantity'])}"
        )
    return prompts.ask_optional("Trade ID to close")


def close_position(
    trade_id: str | None, account_id: str, symbol: str | None = None
) -> str | None:
    """Ask for the closing details, save after a yes and return the trade ID."""
    trade_id = _choose(trade_id, account_id, symbol)
    if trade_id is None:
        return None
    journal = journals.load_journal(trade_id)
    journals.require_account(journal, account_id)
    account = accounts.validate_account(account_id)
    status = journal["execution"]["status"]
    if status not in journals.UNCLOSED:
        raise journals.JournalStateError(f"Trade {trade_id} is '{status}', so it cannot be closed.")
    plan, execution = journal["plan"], journal["execution"]
    currency = journal["instrument"]["account_currency"]
    live = status == journals.STATUS_LIVE
    console.show(
        f"\nClosing {trade_id} in {accounts.display_name(account)}: "
        f"{journal['instrument']['symbol']} {plan['direction']}"
        + (f", {forex.size_text(journal, execution['quantity'])}" if live else " (still a plan)")
    )

    entry = execution.get("actual_entry") if live else None
    if entry is None:
        entry = prompts.ask_number("Opening price")
    exit_price = prompts.ask_number("Closing price")
    if live:
        quantity = execution.get("quantity")
    elif forex.is_forex(journal):
        quantity = prompts.ask_with_default("Units or lots", forex.parse_size)
    else:
        quantity = prompts.ask_quantity()
    opened_at = journals.trade_times(journal)[0] if live else None
    if opened_at is None:
        opened_at = prompts.ask_time("Opening time UTC (HH:MM)", journal["metadata"]["date"])
    day = f"{opened_at:%Y-%m-%d}"
    from_today = day == f"{journals.now():%Y-%m-%d}"

    def closing_time(text: str) -> datetime:
        closed = journals.parse_trade_time(text, day)
        if closed < opened_at:
            raise ValueError(f"That is before it opened at {opened_at:%d %b %H:%M} UTC.")
        return closed

    closed_at = prompts.ask_with_default(
        f"Closing time UTC ({'HH:MM' if from_today else 'YYYY-MM-DD HH:MM'})",
        closing_time,
        journals.now().strftime("%H:%M" if from_today else "%Y-%m-%d %H:%M"),
    )
    pnl = prompts.ask_optional_number(f"Realised P&L in {currency} from your platform")
    rate = None
    if pnl is None:
        rate = forex.close_rate(journal, exit_price)
    notes = prompts.ask_bullets("Final thoughts")
    review = prompts.ask_review()
    rule_answers = rule_book.ask_at_close(account, journal)
    console.show(
        f"\n{trade_id}: in at {entry:g}, out at {exit_price:g}, "
        f"{forex.size_text(journal, quantity)}, "
        f"{opened_at:%d %b %H:%M} to {closed_at:%d %b %H:%M} UTC"
    )
    if not prompts.confirm_for_account(
        f"Save this to the journal for {accounts.display_name(account)}?", account
    ):
        return None

    accounts.validate_account(account_id)  # still not archived or erased
    closed = journals.close_journal(
        trade_id,
        actual_entry=entry,
        exit_price=exit_price,
        quantity=quantity,
        opened_at=opened_at,
        closed_at=closed_at,
        trader_notes=notes,
        **review,
        quote_to_account_rate=rate,
        realised_pnl=pnl,
        rule_answers=rule_answers,
    )
    result = closed["result"]
    source = "from your platform" if pnl is not None else "calculated, estimate"
    console.show(
        f"Trade closed: {result['outcome']} | net {result['net_pnl']:.2f} {currency} ({source})"
    )
    rule_book.show_after_close(account, closed)
    prompts.offer_balance_update(account_id, closed)
    agents.offer_after_close(closed)
    return trade_id
