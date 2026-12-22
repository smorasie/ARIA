"""ARIA's terminal commands. ARIA only plans and records trades; it never trades."""

import argparse
import dataclasses
import shutil
import sys
from datetime import datetime, timezone

from aria import account_repository as accounts
from aria import account_admin, account_scope, account_setup
from aria import agents, analysis
from aria import assistant
from aria import exchange_rates as rates
from aria import forex
from aria import instrument_repository as instruments
from aria import journal as journals
from aria import dashboard, insight_questions, insight_report, journal_scan, periods, prompts
from aria import rule_book, rule_text, rules
from aria.local import database
from aria.paths import require_project_folder
from aria.position_calculator import position_calculator


def _argument_number(text: str) -> int | float:
    try:
        return prompts.number(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _selected(args) -> dict | None:
    """Return the account named with ``--account``, or the only one."""
    if name := getattr(args, "account", None):
        return accounts.find_account(name)
    try:
        return accounts.retrieve_active_account()
    except accounts.AccountChoiceError as error:
        raise ValueError(f"{error} Add --account NAME.") from None


def _required(args) -> dict:
    account = _selected(args)
    return accounts.validate_account(account["account_key"] if account else None)


def _confirm_live(label: str, account: dict) -> bool:
    """Commands only ask before saving to a live account, where Enter means no."""
    name = accounts.display_name(account)
    if account["kind"] == "live" and not prompts.confirm_for_account(f"{label} {name}?", account):
        print(f"Nothing was saved to {name}.")
        return False
    accounts.validate_account(account["account_key"])  # still not archived or erased
    return True


def _account_of(args, journal: dict) -> dict:
    """Return a journal's account, checking it against ``--account`` if given."""
    chosen = accounts.find_account(args.account) if args.account else None
    key = chosen["account_key"] if chosen else journals.account_id_of(journal)
    journals.require_account(journal, key or "")
    return accounts.validate_account(key)


def _setup(args) -> int:
    existing = _selected(args)
    risk_fraction = None if args.risk_percent is None else args.risk_percent / 100
    margin = None if args.margin_cap is None else args.margin_cap / 100
    if existing is None:
        name = args.name
        if not name and not (args.account_size and risk_fraction and args.currency):
            name = input("Your name: ").strip() or None
        size = args.account_size or prompts.ask_number("Account size")
        account = accounts.create_account(
            start_balance=args.start_balance or size,
            kind=args.kind or prompts.ask_until_valid("Paper or live?", accounts.clean_kind),
            label=args.label or "Main",
            max_margin_fraction=(
                float(prompts.DEFAULT_MARGIN_PERCENT) / 100 if margin is None else margin
            ),
            user_name=name,
            account_size=size,
            risk_fraction=risk_fraction or prompts.ask_number("Risk per trade (%)") / 100,
            leverage=args.leverage or 1,
            account_currency=args.currency or input("Home currency: ").strip(),
        )
        print("Account saved.")
    else:
        if args.kind and args.kind != existing["kind"]:
            raise ValueError(
                "An account can't change between paper and live. "
                "Add another with: aria account add"
            )
        if not _confirm_live("Save these changes to", existing):
            return 0
        key = existing["account_key"]
        account = accounts.update_account(
            account_key=key,
            label=args.label,
            start_balance=args.start_balance,
            max_margin_fraction=margin,
            account_size=args.account_size,
            risk_fraction=risk_fraction,
            leverage=args.leverage,
            account_currency=args.currency,
            user_name=args.name,
        )
        # Stating the account size counts as confirming it for the weekly reminder.
        if args.account_size is not None:
            account = accounts.confirm_account(key)
        print("Account updated.")
    print(
        f"{accounts.display_name(account)} | "
        f"margin cap {account['max_margin_fraction'] * 100:g}% | "
        f"{accounts.change_text(account)} since the start"
    )
    print(
        f"{account['account_size']:,.2f} {account['account_currency']} | "
        f"risk {account['risk_fraction'] * 100:g}% | leverage {account['leverage']:g}"
    )
    return 0


def _account_list(_args) -> int:
    print(account_scope.accounts_summary().replace("### ", ""))
    for account in accounts.archived_accounts():
        print(f"Restore with: aria account restore {accounts.slug(account)}")
    for account in accounts.list_accounts():
        print(f"Use --account {accounts.slug(account)} for {accounts.display_name(account)}")
    return 0


def _account_add(_args) -> int:
    account = prompts.ask_new_account()
    print(f"{accounts.display_name(account)} saved as {accounts.slug(account)}.")
    return 0


def _account_assign(_args) -> int:
    if not account_setup.review().groups:
        print("Every readable journal has an account.")
    return 0


def _named(names: list[str], found: list[dict]) -> list[dict]:
    chosen = {}
    for name in names:
        account = accounts.find_account(name, found)
        chosen[account["account_key"]] = account
    return list(chosen.values())


def _account_archive(args) -> int:
    chosen = _named(args.names, accounts.list_accounts())
    if not prompts.confirm(account_admin.archive_question(chosen), default=False):
        print("Nothing was changed.")
        return 0
    account_admin.archive([account["account_key"] for account in chosen])
    print("Archived. Undo with: aria account restore NAME")
    return 0


def _account_restore(args) -> int:
    chosen = _named(args.names, accounts.archived_accounts())
    account_admin.restore([account["account_key"] for account in chosen])
    print(f"Restored {', '.join(accounts.display_name(account) for account in chosen)}.")
    return 0


def _account_restore_journals(_args) -> int:
    waiting = account_admin.returnable_journals()
    if not waiting:
        print("No journals kept by a reset are waiting to come back.")
        return 0
    options = [folder.title for folder in waiting] + ["All of them"]
    picked = prompts.choose("Which journals should come back?", options)
    chosen = waiting if picked == len(waiting) else [waiting[picked]]
    if not prompts.confirm(f"Bring back {sum(len(f.ready) for f in chosen)}?", default=False):
        print("Nothing was changed.")
        return 0
    result = account_admin.bring_back([folder.ref for folder in chosen])
    print(result.text)
    if result.to_assign:
        account_setup.review(journal_scan.Scan(read=result.moved, groups=result.to_assign))
    return 0


def _account_reset(args) -> int:
    if bool(args.names) == args.all:
        raise ValueError("Name the accounts to reset, or use --all for everything.")
    keys = None
    if args.names:
        found = accounts.list_accounts() + accounts.archived_accounts()
        keys = [account["account_key"] for account in _named(args.names, found)]
    plan = account_admin.plan_reset(keys)

    keep = True
    if plan.journals:
        options = ["Keep them in the archive folder", "Delete them"]
        keep = prompts.choose(f"What about the {len(plan.journals)} journals?", options) == 0
    drop_chats = False
    if plan.chat_files:
        title = (
            f"What about these chats: {', '.join(plan.chat_titles)}? "
            "They can show balances and P&L, including other accounts'."
        )
        drop_chats = prompts.choose(title, ["Keep them, closed", "Delete them"]) == 1
    drop_backups = False
    if plan.backup_files:
        title = "What about the backups? They hold copies of every account, so it's all or none."
        drop_backups = prompts.choose(title, ["Keep all backups", "Delete all backups"]) == 1

    print("\n" + account_admin.preview(plan, keep, drop_chats, drop_backups))
    typed = input(f"Type {plan.phrase} to erase, or press Enter to cancel: ").strip()
    if not plan.confirms(typed):
        print("Nothing was changed.")
        return 0
    result = account_admin.reset(
        plan, typed=typed, keep_journals=keep, delete_chats=drop_chats, delete_backups=drop_backups
    )
    print(account_admin.result_text(plan, result))
    return 0


def _home_currency(args) -> str | None:
    """Rates and margins are shared, so accounts in one currency don't need choosing."""
    if not args.account:
        currencies = {account["account_currency"] for account in accounts.list_accounts()}
        if len(currencies) == 1:
            return currencies.pop()
    account = _selected(args)
    return account["account_currency"] if account else None


def _rate(args) -> int:
    home = _home_currency(args)
    if home is None:
        raise accounts.AccountNotFoundError("No account profile exists to validate.")
    if args.currency:
        if args.value is None:
            raise ValueError("Give the rate too, for example: aria rate EUR 0.84")
        saved = rates.save_rate(args.currency, home, args.value)
        print(f"Saved 1 {saved['currency']} = {saved['home_per_unit']:g} {home}.")
        return 0
    saved_rates = rates.list_rates(home)
    if not saved_rates:
        print("No exchange rates saved.")
    for record in saved_rates:
        status = "current" if rates.is_fresh(record) else "older than 12 hours"
        print(f"1 {record['currency']} = {record['home_per_unit']:g} {home} ({status})")
    return 0


def _instrument_add(args) -> int:
    if pair := forex.as_pair(args.symbol):
        raise ValueError(f"{pair} is a currency pair, so there is nothing to save. Just plan it.")
    margin_currency = args.margin_currency
    if margin_currency is None:
        margin_currency = _home_currency(args)
        if margin_currency is None:
            raise accounts.AccountNotFoundError(
                "Set your home currency first with: aria setup"
            )
    saved = instruments.save_futures_instrument(
        symbol=args.symbol,
        name=args.name,
        quote_currency=args.quote_currency,
        contract_multiplier=args.multiplier,
        tick_size=args.tick_size,
        initial_margin=args.margin,
        initial_margin_currency=margin_currency,
        commission_round_turn_quote=args.commission,
        slippage_ticks=args.slippage_ticks,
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
    account = prompts.remind_if_account_is_old(_required(args))
    pair = forex.as_pair(args.symbol)
    instrument = None if pair else instruments.get_instrument(args.symbol)
    if instrument and instrument["instrument_type"] != "futures":
        raise ValueError("Only futures and currency pairs can be planned.")
    if args.spread and not pair:
        raise ValueError("--spread is for currency pairs.")

    entry = args.entry if args.entry is not None else prompts.ask_number("Entry")
    stop = args.stop if args.stop is not None else prompts.ask_number("Stop")
    target = args.target if args.target is not None else prompts.ask_number("Target")
    if pair:
        data, summary = forex.plan(
            account, pair, entry, stop, target, rate=args.rate, spread_pips=args.spread or 0
        )
    else:
        rate = prompts.resolve_rate(
            instrument["quote_currency"], account["account_currency"], args.rate
        )

        margin_rate = prompts.resolve_margin_rate(instrument, account["account_currency"])

        data, summary = position_calculator(
            account,
            instrument,
            {
                "entry": entry,
                "stop": stop,
                "target": target,
                "quote_to_account_rate": rate,
                "margin_to_account_rate": margin_rate,
            },
        )
    print(f"\n### {accounts.display_name(account)}\n{summary}\n")
    if warning := journals.margin_warning(account, data["planned_margin"]):
        print(warning)

    if args.no_journal:
        if data["contracts"] >= 1:
            rule_book.check_plan(account, data, args.strategy, saving=False)
        print("No journal created (--no-journal).")
        return 0
    if data["contracts"] < 1:
        print("No journal created: the position size is zero.")
        return 0

    strategy = args.strategy or prompts.ask_optional("Strategy")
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
            market_context[key] = prompts.ask_optional(label)
        for key, label in (
            ("observation", "Observations"),
            ("hypothesis", "Hypothesis"),
            ("invalidation", "Invalidation"),
        ):
            analysis[key] = prompts.ask_bullets(label)

    answers, asks = rule_book.check_plan(account, data, strategy, saving=True)
    if asks:
        if not rule_book.confirm_break(asks, account):
            print("No journal created.")
            return 0
        accounts.validate_account(account["account_key"])  # still not archived or erased
    elif not _confirm_live("Create this journal in", account):
        return 0
    path = journals.create_journal(
        data,
        strategy=strategy,
        session=args.session,
        account=account,
        market_context=market_context,
        analysis=analysis,
        rule_answers=answers,
    )
    print(f"Journal created: {path}")
    return 0


def _live(args) -> int:
    key = accounts.find_account(args.account)["account_key"] if args.account else None
    trade_id = prompts.move_to_live(args.trade_id, key, args.opened)
    print(f"Trade {trade_id} is now live." if trade_id else "Nothing was changed.")
    return 0


def _back_to_plan(args) -> int:
    key = accounts.find_account(args.account)["account_key"] if args.account else None
    trade_id = prompts.move_back_to_plan(args.trade_id, key)
    print(f"Trade {trade_id} is a plan again." if trade_id else "Nothing was changed.")
    return 0


def _choose_open_trade(args, *, include_live: bool = False) -> str:
    chosen = accounts.find_account(args.account) if args.account else None
    hidden = {account["account_key"] for account in accounts.archived_accounts()}
    planned = [
        plan
        for plan in [
            *(journals.live_journals(chosen["account_key"] if chosen else None) if include_live else []),
            *journals.planned_journals(chosen["account_key"] if chosen else None),
        ]
        if journals.account_id_of(plan) not in hidden
    ]
    if not planned:
        raise journals.JournalNotFoundError("No planned trades are waiting to be closed.")
    if len(planned) == 1:
        return planned[0]["trade_id"]
    names = {a["account_key"]: accounts.display_name(a) for a in accounts.list_accounts()}
    print("Planned trades:")
    for journal in planned:
        print(
            f"  {journal['trade_id']}  {journal['instrument']['symbol']}  "
            f"{journal['plan'].get('direction')}  {journal['plan'].get('strategy') or ''}  "
            f"{names.get(journals.account_id_of(journal), 'no account')}"
        )
    return input("Trade ID to close: ").strip()


def _close(args) -> int:
    trade_id = args.trade_id or _choose_open_trade(args, include_live=True)
    journal = journals.load_journal(trade_id)
    account = _account_of(args, journal)
    plan = journal["plan"]
    currency = journal["instrument"]["account_currency"]
    print(
        f"Closing {trade_id} in {accounts.display_name(account)}: {journal['instrument']['symbol']} {plan['direction']}, "
        f"planned {forex.size_text(journal, plan['risk']['planned_position_size'])}"
    )

    date = journal["metadata"]["date"]
    # A live position already has its opening price, size and time.
    live = journal["execution"]["status"] == journals.STATUS_LIVE
    recorded = journal["execution"].get("actual_entry") if live else None
    if args.entry is not None:
        actual_entry = args.entry
    else:
        actual_entry = recorded if recorded is not None else prompts.ask_number("Opening price")
    exit_price = args.exit if args.exit is not None else prompts.ask_number("Closing price")
    if args.quantity is not None:
        quantity = args.quantity
    else:
        if live:
            quantity = journal["execution"]["quantity"]
        elif forex.is_forex(journal):
            quantity = prompts.ask_with_default("Units or lots", forex.parse_size)
        else:
            quantity = prompts.ask_quantity()
    # Check everything before asking for notes, so a typo never loses them.
    opened_at = (
        journals.parse_trade_time(args.opened, date)
        if args.opened
        else journals.trade_times(journal)[0]
        if live
        else prompts.ask_time("Opening time UTC (HH:MM)", date)
    )
    day = f"{opened_at:%Y-%m-%d}"
    closed_at = (
        journals.parse_trade_time(args.closed, day)
        if args.closed
        else prompts.ask_time("Closing time UTC (HH:MM)", day, not_before=opened_at)
    )
    pnl = args.pnl
    if pnl is None:
        pnl = prompts.ask_optional_number(f"Realised P&L in {currency} from your platform")
    rate = None
    if pnl is None:
        # P&L is reported in home currency, so it needs a current rate.
        rate = forex.close_rate(journal, exit_price, args.rate)
    notes = prompts.ask_bullets("Final thoughts")
    review = prompts.ask_review()
    rule_answers = rule_book.ask_at_close(account, journal)
    if not _confirm_live("Save this closed trade to", account):
        return 0

    closed_journal = journals.close_journal(
        trade_id,
        actual_entry=actual_entry,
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
    result = closed_journal["result"]
    source = "from your platform" if pnl is not None else "calculated, estimate"
    print(
        f"\nTrade closed: {result['outcome']} | "
        f"net {result['net_pnl']:.2f} {currency} ({source})"
    )
    print(f"Journal updated: {journals.journal_path(trade_id)}")
    rule_book.show_after_close(account, closed_journal)
    prompts.offer_balance_update(account["account_key"], closed_journal)
    agents.offer_after_close(closed_journal)
    return 0


def _skip(args) -> int:
    trade_id = args.trade_id or _choose_open_trade(args)
    account = _account_of(args, journals.load_journal(trade_id))
    note = args.reason or prompts.ask_optional("Why not? ")
    if not _confirm_live("Mark this plan as not taken in", account):
        return 0
    journals.mark_not_taken(trade_id, note)
    print(f"Trade {trade_id} marked as not taken. It won't count in your results.")
    return 0


def _delete(args) -> int:
    key = accounts.find_account(args.account)["account_key"] if args.account else None
    trade_id = prompts.confirm_journal_deletion(args.trade_id, key)
    print(f"Journal {trade_id} deleted." if trade_id else "Deletion cancelled.")
    return 0


def _insights(args) -> int:
    """Compare every account, or look at the one named."""
    request = insight_questions.from_words(args.words)
    if request.error:
        raise ValueError(request.error)
    if args.account:
        key = accounts.find_account(args.account)["account_key"]
        request = dataclasses.replace(request, account_key=key)
    shown, reply = insight_report.answer(request)
    print(shown.replace("### ", "") if shown else reply)
    return 0


def _dashboard(args) -> int:
    """Show each account's dashboard, or the one named."""
    found = [accounts.find_account(args.account)] if args.account else accounts.list_accounts()
    if not found:
        raise accounts.AccountNotFoundError("No account exists.")
    today = datetime.now(timezone.utc).date()
    if args.period:
        period = periods.parse(" ".join(args.period), today)
    elif _in_terminal():
        period = dashboard.ask_period(today)
    else:
        period = periods.ALL_TIME
    width = min(100, max(40, shutil.get_terminal_size((72, 24)).columns - 2))
    for position, account in enumerate(found):
        text = dashboard.as_text(dashboard.for_account(account, period), width).replace("### ", "")
        print(("\n" if position else "") + text)
    return 0


def _rules(args) -> int:
    """Report each account's rules, every break included."""
    found = [accounts.find_account(args.account)] if args.account else accounts.list_accounts()
    if not found:
        raise accounts.AccountNotFoundError("No account exists.")
    for position, account in enumerate(found):
        text = rule_book.report(account, listed=None).replace("### ", "")
        print(("\n" if position else "") + text)
    return 0


def _rule_account(args, rule: rules.Rule | None = None) -> dict:
    """Return the account to work from: the one named, or the first one the rule covers."""
    if args.account:
        return accounts.find_account(args.account)
    found = accounts.list_accounts()
    if not found:
        raise accounts.AccountNotFoundError("No account exists.")
    if rule:
        for account in found:
            if rule.covers(account):
                return account
        raise ValueError("That rule's account is archived. Restore it to change the rule.")
    if len(found) == 1:
        return found[0]
    names = [accounts.display_name(account) for account in found]
    return found[prompts.choose("Which account are you setting it from?", names)]


def _rule_add(args) -> int:
    words = " ".join(args.words)
    found = accounts.list_accounts()
    scope = rule_text.take_scope(words)[1]
    shared = scope in ("all", *accounts.KINDS) and len({a["account_currency"] for a in found}) == 1
    # "For all accounts" already says who it covers, so there's nothing to choose.
    account = found[0] if shared and not args.account else _rule_account(args)
    print(rule_book.add_rule(account, words))
    return 0


def _rule_change(args) -> int:
    account = _rule_account(args, rules.get_rule(args.number))
    print(rule_book.change_rule(account, args.number, " ".join(args.words)))
    return 0


def _rule_switch(args) -> int:
    account = _rule_account(args, rules.get_rule(args.number))
    action = {
        "pause": rule_book.pause_rule,
        "resume": rule_book.resume_rule,
        "delete": rule_book.delete_rule,
    }[args.action]
    print(action(account, args.number))
    return 0


def _report_period(args) -> analysis.Period:
    today = datetime.now(timezone.utc).date()
    if args.last_month:
        return analysis.last_month(today)
    if args.month:
        try:
            parsed = datetime.strptime(args.month, "%Y-%m")
        except ValueError:
            raise ValueError("Month must look like YYYY-MM, such as 2026-11.") from None
        return analysis.month_period(parsed.year, parsed.month)
    if args.days:
        return analysis.last_days(args.days, today)
    return analysis.ALL_TIME


def _stats(args) -> int:
    """Report each account on its own: paper and live are never added together."""
    period = _report_period(args)
    found = [accounts.find_account(args.account)] if args.account else accounts.list_accounts()
    if args.account_type:
        found = [account for account in found if account["kind"] == args.account_type]
    if not found:
        wanted = f"{args.account_type} " if args.account_type else ""
        raise accounts.AccountNotFoundError(f"No {wanted}account exists.")
    data = analysis.load_journal_data()
    for position, account in enumerate(found):
        report, _ = analysis.build_report(
            data.for_account(account["account_key"]),
            period,
            home_currency=account["account_currency"],
            account_name=accounts.display_name(account),
        )
        print(("\n" if position else "") + report)
    if waiting := journal_scan.scan().unassigned:
        print(
            f"\nJournals with no account, not counted: {waiting}. "
            "Run: aria account assign"
        )
    return 0


def _agents(args) -> int:
    found = agents.installed()
    connected = agents.connected()
    if args.action == "connect":
        pending = [key for key in found if key not in connected]
        if not pending:
            print("Nothing to connect." if found else "Neither Claude Code nor Codex is installed.")
            return 0
        agents.connect_in_terminal(pending)
        return 0
    if args.action == "forget":
        key = agents.forget(args.name)
        print(f"{agents.title(key)} will start a new conversation at its next review.")
        return 0
    if args.action == "disconnect":
        key = agents.disconnect(args.name)
        print(f"{agents.title(key)} is disconnected. Nothing more will be sent to it.")
        return 0
    if not found:
        print("Neither Claude Code nor Codex is installed on this computer.")
    for key in found:
        state = f"connected as {connected[key]}" if key in connected else "not connected"
        print(f"{agents.title(key)}: {state}")
    if found and len(connected) < len(found):
        print("Run: aria agents connect")
    return 0


def _ask(args) -> int:
    print(agents.ask(agents.find(args.name), " ".join(args.question)))
    return 0


def _review(args) -> int:
    account = _selected(args)
    if account is None:
        raise accounts.AccountNotFoundError("No account exists.")
    journal = agents.journal_to_review(args.trade_id, account["account_key"])
    agents.run_review(agents.find(args.agent), journal)
    return 0


def _in_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _chat(args) -> int:
    name = getattr(args, "account", None)
    if _in_terminal() and not getattr(args, "plain", False):
        if name:
            raise ValueError("--account is for aria chat --plain. In the app, press F3.")
        from aria.tui.app import run_app  # imported here so commands start quickly

        return run_app(getattr(args, "model", None))
    found = account_setup.review()
    if not accounts.list_accounts():
        if accounts.archived_accounts():
            raise ValueError(
                "Every account is archived. Run: aria account restore NAME, or aria account add"
            )
        if found.unassigned:
            print("ARIA needs an account before it can chat.")
        prompts.first_run_setup()
        # They may not all belong to the first account, so they are still asked about next time.
    account = accounts.find_account(name) if name else account_setup.choose_chat_account()
    account = prompts.remind_if_account_is_old(account)
    return assistant.run_chat(getattr(args, "model", None), account["account_key"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aria",
        description="AI Research & Investment Assistant. Analysis only: ARIA never trades.",
    )
    parser.set_defaults(handler=_chat)
    commands = parser.add_subparsers(dest="command")

    chat = commands.add_parser("chat", help="open ARIA and talk in plain English (the default)")
    chat.add_argument("--model", help="Ollama model; defaults to ARIA_MODEL")
    chat.add_argument("--account", help="the account for a plain chat, such as live-us")
    chat.add_argument("--plain", action="store_true", help="simple text chat, without the app")
    chat.set_defaults(handler=_chat)

    agent_parser = commands.add_parser(
        "agents", help="connect Claude Code or Codex to review your closed journals"
    )
    agent_parser.set_defaults(handler=_agents, action=None)  # no action lists them
    agent_commands = agent_parser.add_subparsers(dest="action")
    agent_commands.add_parser("connect", help="connect the ones found on this computer")
    leaving = agent_commands.add_parser("disconnect", help="stop sending journals to one")
    leaving.add_argument("name")
    forgetting = agent_commands.add_parser(
        "forget", help="make one start a new conversation, forgetting earlier reviews"
    )
    forgetting.add_argument("name")
    asking = commands.add_parser("ask", help="ask a connected agent a question")
    asking.add_argument("name", help="the name you gave it")
    asking.add_argument("question", nargs="+")
    asking.set_defaults(handler=_ask)
    reviewing = commands.add_parser("review", help="send a closed journal to a connected agent")
    reviewing.add_argument("trade_id", nargs="?", help="defaults to the latest closed trade")
    reviewing.add_argument("--agent", help="the name you gave it, if more than one is connected")
    reviewing.add_argument("--account", help="the account, such as live-us")
    reviewing.set_defaults(handler=_review)

    account = commands.add_parser("account", help="list, add, assign, archive or reset accounts")
    account_commands = account.add_subparsers(dest="action", required=True)
    listing = account_commands.add_parser("list", help="show every account")
    listing.set_defaults(handler=_account_list)
    new = account_commands.add_parser("add", help="add a paper or live account")
    new.set_defaults(handler=_account_add)
    assign = account_commands.add_parser("assign", help="give unassigned journals an account")
    assign.set_defaults(handler=_account_assign)
    archiving = account_commands.add_parser("archive", help="hide accounts, keeping their data")
    archiving.add_argument("names", nargs="+", metavar="NAME")
    archiving.set_defaults(handler=_account_archive)
    restoring = account_commands.add_parser("restore", help="bring back archived accounts")
    restoring.add_argument("names", nargs="+", metavar="NAME")
    restoring.set_defaults(handler=_account_restore)
    returning = account_commands.add_parser(
        "restore-journals", help="bring back journals that a reset kept"
    )
    returning.set_defaults(handler=_account_restore_journals)
    resetting = account_commands.add_parser("reset", help="permanently erase accounts")
    resetting.add_argument("names", nargs="*", metavar="NAME")
    resetting.add_argument("--all", action="store_true", help="every account and journal")
    resetting.set_defaults(handler=_account_reset)

    # Every command that works on one account takes the same option.
    scoped = argparse.ArgumentParser(add_help=False)
    scoped.add_argument("--account", help="the account, such as live-us")

    setup = commands.add_parser(
        "setup", parents=[scoped], help="create your first account or update one"
    )
    setup.add_argument("--kind", choices=accounts.KINDS, help="paper or live, for a new account")
    setup.add_argument("--label", help="the account's short name, such as US")
    setup.add_argument(
        "--margin-cap", type=_argument_number, help="most of the account to use as margin, in %%"
    )
    setup.add_argument("--name", help="your name")
    setup.add_argument("--account-size", type=_argument_number, help="the balance now")
    setup.add_argument(
        "--start-balance", type=_argument_number, help="what the account started with"
    )
    setup.add_argument("--risk-percent", type=_argument_number)
    setup.add_argument("--leverage", type=_argument_number)
    setup.add_argument(
        "--currency", "--home-currency", dest="currency", help="your home currency"
    )
    setup.set_defaults(handler=_setup)

    board = commands.add_parser(
        "dashboard", parents=[scoped], help="show a graph of your gains and a short summary"
    )
    board.add_argument(
        "period", nargs="*", help="any period, such as: last 2 weeks, since 1 dec, all"
    )
    board.set_defaults(handler=_dashboard)

    looking = commands.add_parser(
        "insights",
        parents=[scoped],
        help="compare your accounts: best account, winning strategy and patterns",
    )
    looking.add_argument(
        "words", nargs="*",
        help=f"{insight_questions.WORDS_HELP.replace('%', '%%')}, then any period",
    )
    looking.set_defaults(handler=_insights)

    rule = commands.add_parser(
        "rules", parents=[scoped], help="show, add or change your trading rules"
    )
    rule.set_defaults(handler=_rules)
    rule_commands = rule.add_subparsers(dest="action")
    # SUPPRESS keeps an --account given before the subcommand.
    rule_scoped = argparse.ArgumentParser(add_help=False)
    rule_scoped.add_argument(
        "--account", default=argparse.SUPPRESS, help="the account, such as live-us"
    )
    adding = rule_commands.add_parser("add", parents=[rule_scoped], help="add a rule")
    adding.add_argument("words", nargs="*", help="the rule in English, or nothing for a menu")
    adding.set_defaults(handler=_rule_add)
    changing = rule_commands.add_parser("change", parents=[rule_scoped], help="change a rule")
    changing.add_argument("number", type=int)
    changing.add_argument("words", nargs="*", help="the new rule in English")
    changing.set_defaults(handler=_rule_change)
    for action in ("pause", "resume", "delete"):
        switching = rule_commands.add_parser(
            action, parents=[rule_scoped], help=f"{action} a rule"
        )
        switching.add_argument("number", type=int)
        switching.set_defaults(handler=_rule_switch)

    rate = commands.add_parser("rate", parents=[scoped], help="show or set exchange rates")
    rate.add_argument("currency", nargs="?")
    rate.add_argument(
        "value", nargs="?", type=_argument_number, help="home currency per 1 unit"
    )
    rate.set_defaults(handler=_rate)

    instrument = commands.add_parser("instrument", help="manage instruments")
    instrument_commands = instrument.add_subparsers(dest="action", required=True)
    add = instrument_commands.add_parser(
        "add", parents=[scoped], help="add or replace a futures contract"
    )
    add.add_argument("symbol")
    add.add_argument("--name", required=True)
    add.add_argument("--quote-currency", required=True)
    add.add_argument("--multiplier", type=_argument_number, required=True)
    add.add_argument("--tick-size", type=_argument_number, required=True)
    add.add_argument(
        "--margin",
        type=_argument_number,
        required=True,
        help="initial margin per contract",
    )
    add.add_argument(
        "--margin-currency", help="currency of the margin; defaults to your home currency"
    )
    add.add_argument("--commission", type=_argument_number, default=0)
    add.add_argument("--slippage-ticks", type=int, default=0)
    add.add_argument("--exchange")
    add.set_defaults(handler=_instrument_add)
    list_parser = instrument_commands.add_parser("list", help="list saved instruments")
    list_parser.set_defaults(handler=_instrument_list)

    plan = commands.add_parser(
        "plan", parents=[scoped], help="calculate a position size and create a journal"
    )
    plan.add_argument("symbol")
    plan.add_argument("--entry", type=_argument_number)
    plan.add_argument("--stop", type=_argument_number)
    plan.add_argument("--target", type=_argument_number)
    plan.add_argument(
        "--rate",
        type=_argument_number,
        help="home currency per 1 unit of the contract's currency",
    )
    plan.add_argument("--spread", type=_argument_number, help="forex spread in pips")
    plan.add_argument("--strategy")
    plan.add_argument("--session")
    plan.add_argument("--notes", action="store_true", help="also ask for analysis notes")
    plan.add_argument(
        "--no-journal", action="store_true", help="calculate only, for a what-if"
    )
    plan.set_defaults(handler=_plan)

    live = commands.add_parser("live", parents=[scoped], help="mark a plan as an open position")
    live.add_argument("trade_id", nargs="?")
    live.add_argument("--opened", help="HH:MM or YYYY-MM-DD HH:MM, UTC; default now")
    live.set_defaults(handler=_live)

    back = commands.add_parser(
        "back-to-plan", parents=[scoped], help="undo going live by mistake"
    )
    back.add_argument("trade_id", nargs="?")
    back.set_defaults(handler=_back_to_plan)

    close = commands.add_parser("close", parents=[scoped], help="record the result of a trade")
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
        help="home currency per 1 unit of the contract's currency",
    )
    close.set_defaults(handler=_close)

    skip = commands.add_parser("skip", parents=[scoped], help="mark a plan as not taken")
    skip.add_argument("trade_id", nargs="?")
    skip.add_argument("--reason")
    skip.set_defaults(handler=_skip)

    delete = commands.add_parser("delete", parents=[scoped], help="permanently delete an open journal")
    delete.add_argument("trade_id", nargs="?")
    delete.set_defaults(handler=_delete)

    stats = commands.add_parser("stats", parents=[scoped], help="show expectancy and what works best")
    period = stats.add_mutually_exclusive_group()
    period.add_argument("--last-month", action="store_true")
    period.add_argument("--month", help="a month such as 2026-11")
    period.add_argument("--days", type=int, help="the last number of days")
    stats.add_argument("--account-type", choices=accounts.KINDS, help="only paper or only live")
    stats.set_defaults(handler=_stats)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        require_project_folder()
        database.initialize_database("personal")
        return args.handler(args)
    except accounts.AccountNotFoundError as error:
        print(f"Error: {error} Run aria to set up.", file=sys.stderr)
        return 1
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
