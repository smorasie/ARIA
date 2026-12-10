"""ARIA's terminal commands. ARIA only plans and records trades; it never trades."""

import argparse
import math
import sys
from datetime import datetime

from aria import account_repository as accounts
from aria import instrument_repository as instruments
from aria import journal as journals
from aria.local import database
from aria.position_calculator import position_calculator


def _number(text: str) -> int | float:
    """Convert text to a number, keeping whole numbers as ``int``."""
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"'{text}' is not a number.") from None
    if not math.isfinite(value):
        raise ValueError(f"'{text}' is not a finite number.")
    return int(value) if value.is_integer() else value


def _argument_number(text: str) -> int | float:
    try:
        return _number(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _ask_number(label: str) -> int | float:
    while True:
        try:
            return _number(input(f"{label}: ").strip())
        except ValueError as error:
            print(error)


def _ask_optional(label: str) -> str | None:
    return input(f"{label} (Enter to skip): ").strip() or None


def _ask_optional_number(label: str) -> int | float | None:
    while True:
        answer = _ask_optional(label)
        if answer is None:
            return None
        try:
            return _number(answer)
        except ValueError as error:
            print(error)


def _ask_quantity() -> int:
    while True:
        value = _ask_number("Contracts")
        if isinstance(value, int) and value >= 1:
            return value
        print("Contracts must be a whole number of at least one.")


def _ask_time(label: str, trade_date: str, not_before: datetime | None = None) -> datetime:
    while True:
        try:
            value = journals.parse_utc_time(input(f"{label}: "), trade_date)
        except ValueError as error:
            print(error)
            continue
        if not_before is not None and value < not_before:
            print("Closing time cannot be before opening time.")
            continue
        return value


def _ask_bullets(label: str) -> list[str]:
    """Collect one bullet per line until an empty line."""
    print(f"{label} (one per line, empty line to finish):")
    bullets = []
    while line := input("- ").strip():
        bullets.append(line.removeprefix("- ").strip())
    return bullets


def _ask_yes_no(label: str) -> bool | None:
    while True:
        answer = input(f"{label} [y/n, Enter to skip]: ").strip().lower()
        if not answer:
            return None
        if answer in {"y", "yes"}:
            return True
        if answer in {"n", "no"}:
            return False
        print("Please answer y or n.")


def _setup(args) -> int:
    existing = accounts.retrieve_active_account()
    risk_fraction = None if args.risk_percent is None else args.risk_percent / 100
    if existing is None:
        account = accounts.create_account(
            account_size=args.account_size or _ask_number("Account size"),
            risk_fraction=risk_fraction or _ask_number("Risk per trade (%)") / 100,
            leverage=args.leverage or 1,
            account_currency=args.currency or input("Account currency: ").strip(),
        )
        print("Account saved.")
    else:
        account = accounts.update_account(
            account_size=args.account_size,
            risk_fraction=risk_fraction,
            leverage=args.leverage,
            account_currency=args.currency,
        )
        account = accounts.confirm_account()
        print("Account updated and confirmed.")
    print(
        f"{account['account_size']:,.2f} {account['account_currency']} | "
        f"risk {account['risk_fraction'] * 100:g}% | leverage {account['leverage']:g}"
    )
    return 0


def _instrument_add(args) -> int:
    saved = instruments.save_futures_instrument(
        symbol=args.symbol,
        name=args.name,
        quote_currency=args.quote_currency,
        contract_multiplier=args.multiplier,
        tick_size=args.tick_size,
        initial_margin_quote=args.margin,
        commission_round_turn_quote=args.commission,
        slippage_ticks=args.slippage_ticks,
        max_margin_fraction=args.max_margin_fraction,
        exchange=args.exchange,
    )
    print(f"Saved {saved['symbol']} ({saved['name']}).")
    return 0


def _instrument_list(_args) -> int:
    rows = instruments.list_instruments()
    if not rows:
        print("No instruments saved. Add one with: aria instrument add")
    for row in rows:
        print(f"{row['symbol']}: {row['name']} ({row['quote_currency']})")
    return 0


def _plan(args) -> int:
    account = accounts.validate_account()
    instrument = instruments.get_instrument(args.symbol)
    if instrument["instrument_type"] != "futures":
        raise ValueError("Only futures can be planned from the terminal for now.")

    entry = args.entry if args.entry is not None else _ask_number("Entry")
    stop = args.stop if args.stop is not None else _ask_number("Stop")
    target = args.target if args.target is not None else _ask_number("Target")
    rate = args.rate
    if rate is None:
        if instrument["quote_currency"] == account["account_currency"]:
            rate = 1
        else:
            rate = _ask_number(
                f"{account['account_currency']} per 1 {instrument['quote_currency']}"
            )

    data, summary = position_calculator(
        account,
        instrument,
        {"entry": entry, "stop": stop, "target": target, "quote_to_account_rate": rate},
    )
    print(f"\n{summary}\n")

    if args.no_journal:
        print("No journal created (--no-journal).")
        return 0
    if data["contracts"] < 1:
        print("No journal created: the position size is zero.")
        return 0

    strategy = args.strategy or _ask_optional("Strategy")
    market_context = {}
    analysis = {}
    if args.notes:
        for key, label in (
            ("timeframe", "Timeframe"),
            ("market_condition", "Market condition"),
            ("trend", "Trend"),
            ("support", "Support"),
            ("resistance", "Resistance"),
        ):
            market_context[key] = _ask_optional(label)
        for key, label in (
            ("observation", "Observations"),
            ("hypothesis", "Hypothesis"),
            ("invalidation", "Invalidation"),
        ):
            analysis[key] = _ask_bullets(label)

    path = journals.create_journal(
        data,
        strategy=strategy,
        session=args.session,
        account_type=args.account_type,
        market_context=market_context,
        analysis=analysis,
    )
    print(f"Journal created: {path}")
    return 0


def _choose_open_trade() -> str:
    planned = journals.planned_journals()
    if not planned:
        raise journals.JournalNotFoundError("No planned trades are waiting to be closed.")
    if len(planned) == 1:
        return planned[0]["trade_id"]
    print("Planned trades:")
    for journal in planned:
        print(
            f"  {journal['trade_id']}  {journal['instrument']['symbol']}  "
            f"{journal['plan']['direction']}  {journal['plan']['strategy'] or ''}"
        )
    return input("Trade ID to close: ").strip()


def _close(args) -> int:
    trade_id = args.trade_id or _choose_open_trade()
    journal = journals.load_journal(trade_id)
    plan = journal["plan"]
    currency = journal["instrument"]["account_currency"]
    print(
        f"Closing {trade_id}: {journal['instrument']['symbol']} {plan['direction']}, "
        f"planned {plan['risk']['planned_position_size']} contract(s)"
    )

    date = journal["metadata"]["date"]
    actual_entry = args.entry if args.entry is not None else _ask_number("Opening price")
    exit_price = args.exit if args.exit is not None else _ask_number("Closing price")
    quantity = args.quantity if args.quantity is not None else _ask_quantity()
    # Check everything before asking for notes, so a typo never loses them.
    opened_at = (
        journals.parse_utc_time(args.opened, date)
        if args.opened
        else _ask_time("Opening time UTC (HH:MM)", date)
    )
    closed_at = (
        journals.parse_utc_time(args.closed, date)
        if args.closed
        else _ask_time("Closing time UTC (HH:MM)", date, not_before=opened_at)
    )
    pnl = args.pnl
    if pnl is None:
        pnl = _ask_optional_number(f"Realised P&L in {currency} from your platform")
    notes = _ask_bullets("Final thoughts")
    followed_plan = _ask_yes_no("Did you follow the plan?")

    closed_journal = journals.close_journal(
        trade_id,
        actual_entry=actual_entry,
        exit_price=exit_price,
        quantity=quantity,
        opened_at=opened_at,
        closed_at=closed_at,
        trader_notes=notes,
        followed_plan=followed_plan,
        quote_to_account_rate=args.rate,
        realised_pnl=pnl,
    )
    result = closed_journal["result"]
    source = "from your platform" if pnl is not None else "calculated, estimate"
    print(
        f"\nTrade closed: {result['outcome']} | "
        f"net {result['net_pnl']:.2f} {currency} ({source})"
    )
    print(f"Journal updated: {journals.journal_path(trade_id)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aria",
        description="AI Research & Investment Assistant. Analysis only: ARIA never trades.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    setup = commands.add_parser("setup", help="create or update your account profile")
    setup.add_argument("--account-size", type=_argument_number)
    setup.add_argument("--risk-percent", type=_argument_number)
    setup.add_argument("--leverage", type=_argument_number)
    setup.add_argument("--currency")
    setup.set_defaults(handler=_setup)

    instrument = commands.add_parser("instrument", help="manage instruments")
    instrument_commands = instrument.add_subparsers(dest="action", required=True)
    add = instrument_commands.add_parser("add", help="add or replace a futures contract")
    add.add_argument("symbol")
    add.add_argument("--name", required=True)
    add.add_argument("--quote-currency", required=True)
    add.add_argument("--multiplier", type=_argument_number, required=True)
    add.add_argument("--tick-size", type=_argument_number, required=True)
    add.add_argument(
        "--margin",
        type=_argument_number,
        required=True,
        help="initial margin per contract, in the quote currency",
    )
    add.add_argument("--commission", type=_argument_number, default=0)
    add.add_argument("--slippage-ticks", type=int, default=0)
    add.add_argument("--max-margin-fraction", type=_argument_number, default=0.5)
    add.add_argument("--exchange")
    add.set_defaults(handler=_instrument_add)
    list_parser = instrument_commands.add_parser("list", help="list saved instruments")
    list_parser.set_defaults(handler=_instrument_list)

    plan = commands.add_parser(
        "plan", help="calculate a position size and create a journal"
    )
    plan.add_argument("symbol")
    plan.add_argument("--entry", type=_argument_number)
    plan.add_argument("--stop", type=_argument_number)
    plan.add_argument("--target", type=_argument_number)
    plan.add_argument(
        "--rate",
        type=_argument_number,
        help="account currency per 1 unit of the contract's currency",
    )
    plan.add_argument("--strategy")
    plan.add_argument("--session")
    plan.add_argument("--account-type", default="paper")
    plan.add_argument("--notes", action="store_true", help="also ask for analysis notes")
    plan.add_argument(
        "--no-journal", action="store_true", help="calculate only, for a what-if"
    )
    plan.set_defaults(handler=_plan)

    close = commands.add_parser("close", help="record the result of a trade")
    close.add_argument("trade_id", nargs="?")
    close.add_argument("--entry", type=_argument_number, help="actual opening price")
    close.add_argument("--exit", type=_argument_number, help="actual closing price")
    close.add_argument("--quantity", type=_argument_number)
    close.add_argument("--opened", help="HH:MM or YYYY-MM-DD HH:MM, UTC")
    close.add_argument("--closed", help="HH:MM or YYYY-MM-DD HH:MM, UTC")
    close.add_argument("--pnl", type=_argument_number, help="realised P&L from your platform")
    close.add_argument(
        "--rate",
        type=_argument_number,
        help="closing conversion rate, if P&L should be calculated with a new rate",
    )
    close.set_defaults(handler=_close)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        database.initialize_database("personal")
        return args.handler(args)
    except (
        ValueError,
        LookupError,
        RuntimeError,
        OSError,
    ) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled. Nothing was changed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
