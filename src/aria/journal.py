"""Trade journal files: one JSON file per trade, named YYMMDD-HHMM-{symbol}.json.

If that minute's ID is taken, the next plan gets YYMMDD-HHMM.2, then .3 and so on, so
an ID means one trade across every account. ``metadata.account_id`` names the account.

A journal is created as ``planned`` when a position is sized. It becomes ``live`` once
the user says the position is open, ``closed`` when the trade's results are recorded
(from either of those), or ``not_taken`` if the user decides against a plan. ``live``
here is a state of one trade, not a live account: paper accounts have them too. One
account can't hold a long and a short live on the same instrument. All times are UTC.
"""

import fcntl
import json
import math
import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from aria import account_repository as accounts
from aria.account_repository import slug as account_slug
from aria.paths import DATA_DIR

JOURNAL_DIR = DATA_DIR

STATUS_PLANNED = "planned"
STATUS_LIVE = "live"
# Trades that still await a result.
UNCLOSED = (STATUS_PLANNED, STATUS_LIVE)
STATUS_CLOSED = "closed"
STATUS_NOT_TAKEN = "not_taken"

TRADE_ID = r"\d{6}-\d{4}(?:\.\d{1,3})?"
_TRADE_ID_PATTERN = re.compile(TRADE_ID)
# Older journals recorded times under other names and in a few layouts, all in UTC.
_OPENED_FIELDS = ("opened_at", "entry_time_utc", "entry_time")
_CLOSED_FIELDS = ("closed_at", "exit_time_utc", "exit_time", "actual_exit_time")
_FULL_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}.*")
_FILE_NAME_PATTERN = re.compile(rf"{TRADE_ID}-.+\.json")


class JournalExistsError(RuntimeError):
    """Raised when a journal would replace an existing file."""


class JournalNotFoundError(LookupError):
    """Raised when no journal matches a trade ID."""


class JournalStateError(RuntimeError):
    """Raised when a journal's state prevents an operation."""


def _calculation_section(data: dict) -> dict:
    """Return the calculator output using the journal's field names."""
    suffix = str(data["account_currency"]).lower()
    return {
        "instrument": data["instrument"],
        "instrument_name": data["instrument_name"],
        "exchange": data["exchange"],
        "quote_currency": data["quote_currency"],
        "account_currency": data["account_currency"],
        f"account_size_{suffix}": data["account_size"],
        "risk_percent": round(data["risk_percent"], 6),
        f"max_risk_{suffix}": data["max_risk"],
        "entry": data["entry"],
        "stop": data["stop"],
        "target": data["target"],
        "direction": data["direction"],
        "contract_multiplier": data["contract_multiplier"],
        "tick_size": data["tick_size"],
        "tick_value_quote": data["tick_value_quote"],
        "quote_to_account_rate": data["quote_to_account_rate"],
        "stop_distance_points": data["stop_distance_points"],
        "stop_ticks": data["stop_ticks"],
        "reward_distance_points": data["reward_distance_points"],
        "reward_ticks": data["reward_ticks"],
        "slippage_ticks_allowed": data["slippage_ticks"],
        "commission_round_turn_quote": data["commission_round_turn_quote"],
        "risk_per_contract_quote": data["risk_per_contract_quote"],
        f"risk_per_contract_{suffix}": data["risk_per_contract_account"],
        "potential_reward_per_contract_quote": data[
            "potential_reward_per_contract_quote"
        ],
        f"potential_reward_per_contract_{suffix}": data[
            "potential_reward_per_contract_account"
        ],
        "risk_based_max_contracts": data["risk_based_max_contracts"],
        "initial_margin_quote": data["initial_margin_quote"],
        f"initial_margin_per_contract_{suffix}": data["margin_per_contract_account"],
        "max_margin_fraction": data["max_margin_fraction"],
        f"margin_budget_{suffix}": data["margin_budget"],
        "margin_based_max_contracts": data["margin_based_max_contracts"],
        "contracts": data["contracts"],
        "can_trade_one_contract": data["can_trade_one_contract"],
        f"planned_risk_{suffix}": data["planned_risk"],
        f"planned_margin_{suffix}": data["planned_margin"],
        "risk_reward_ratio": data["risk_reward_ratio"],
        "warning": data["warning"],
    }


def build_planned_journal(
    data: dict,
    *,
    now: datetime,
    strategy: str | None = None,
    session: str | None = None,
    account: dict | None = None,
    trade_id: str | None = None,
    market_context: dict | None = None,
    analysis: dict | None = None,
    rule_answers: list[dict] | None = None,
) -> dict:
    """Build a planned journal from ``futures_entry`` output."""
    contracts = data["contracts"]
    context = market_context or {}
    notes = analysis or {}
    journal = {
        "trade_id": trade_id or now.strftime("%y%m%d-%H%M"),
        "metadata": {
            "date": now.strftime("%Y-%m-%d"),
            "session": session,
            "account_id": account["account_key"] if account else None,
            "account_type": account_slug(account) if account else None,
        },
        "instrument": {
            "symbol": data["instrument"],
            "name": data["instrument_name"],
            "base_currency": data.get("base_currency"),
            "quote_currency": data["quote_currency"],
            "account_currency": data["account_currency"],
        },
        "market_context": {
            "timeframe": context.get("timeframe"),
            "market_condition": context.get("market_condition"),
            "trend": context.get("trend"),
            "support": context.get("support"),
            "resistance": context.get("resistance"),
            "indicators": {
                "vwap": context.get("vwap"),
                "ema_20": context.get("ema_20"),
                "ema_200": context.get("ema_200"),
                "rsi": context.get("rsi"),
            },
        },
        "analysis": {
            "observation": list(notes.get("observation", [])),
            "hypothesis": list(notes.get("hypothesis", [])),
            "invalidation": list(notes.get("invalidation", [])),
        },
        "plan": {
            "strategy": strategy,
            "direction": data["direction"],
            "entry": {"planned_price": data["entry"], "order_type": None},
            "stop": {"price": data["stop"]},
            "target": {"price": data["target"]},
            "risk": {
                "account_size": data["account_size"],
                "account_currency": data["account_currency"],
                "risk_percent": round(data["risk_percent"], 6),
                "max_risk_account_currency": data["max_risk"],
                "stop_distance": data["stop_distance_points"],
                "stop_distance_pips": data.get("stop_pips"),
                "planned_position_size": contracts,
                "planned_risk_quote_currency": round(
                    contracts * data["risk_per_contract_quote"], 2
                ),
                "planned_risk_account_currency": data["planned_risk"],
                "position_size_for_max_risk": data["risk_based_max_contracts"],
                "stop_distance_ticks": data["stop_ticks"],
            },
            "reward": {
                "target_distance": data["reward_distance_points"],
                "target_distance_pips": data.get("target_pips"),
                "reward_per_unit_quote_currency": data[
                    "potential_reward_per_contract_quote"
                ],
                "potential_profit_quote_currency": round(
                    contracts * data["potential_reward_per_contract_quote"], 2
                ),
                "potential_profit_account_currency": data["planned_reward"],
                "risk_reward_ratio": data["risk_reward_ratio"],
                "target_distance_ticks": data["reward_ticks"],
            },
        },
        "execution": {
            "status": STATUS_PLANNED,
            "opened_at": None,
            "closed_at": None,
            "actual_entry": None,
            "quantity": None,
            "slippage": None,
            "actual_stop_distance": None,
            "actual_stop_distance_pips": None,
        },
        "result": {
            "exit_price": None,
            "gross_pnl": None,
            "fees": None,
            "net_pnl": None,
            "outcome": None,
        },
        "review": {
            "followed_plan": None,
            "trader_notes": [],
            "mistakes": [],
            "lesson": [],
            "emotional_state": [],
        },
        "calculation": _calculation_section(data),
    }
    if rule_answers:
        journal["plan"]["rule_answers"] = list(rule_answers)
    return journal


def dump(journal: dict) -> str:
    return json.dumps(journal, indent=2, ensure_ascii=False) + "\n"


@contextmanager
def write_lock():
    """Serialize journal writes across chats and CLI processes."""
    try:
        directory = os.open(JOURNAL_DIR, os.O_RDONLY | os.O_DIRECTORY)
    except FileNotFoundError:
        raise JournalNotFoundError("No journal directory found.") from None
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        yield
    finally:
        os.close(directory)


def _replace_file(path: Path, journal: dict) -> None:
    """Replace a file in one step so a crash cannot leave a half-written journal."""
    temporary_path = path.with_name(f".{path.name}.tmp")
    temporary_path.write_text(dump(journal), encoding="utf-8")
    os.replace(temporary_path, path)


def account_id_of(journal: dict) -> str | None:
    metadata = journal.get("metadata")
    return metadata.get("account_id") if isinstance(metadata, dict) else None


def require_account(journal: dict, account_id: str) -> None:
    """Refuse a journal that isn't this account's."""
    owner = account_id_of(journal)
    if owner == account_id:
        return
    if not owner:
        raise JournalStateError(
            f"Trade {journal['trade_id']} has no account yet. Assign it first: "
            "F3 in the app, or aria account assign."
        )
    raise JournalStateError(f"Trade {journal['trade_id']} belongs to another account.")


def _account_id_in(path: Path) -> str | None:
    try:
        return account_id_of(read_journal(path))
    except (OSError, ValueError):
        return None


def read_journal(path: Path) -> dict:
    """Read one file, raising ``ValueError`` if it isn't a usable journal."""
    journal = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(journal, dict):
        raise ValueError("it is not a journal")
    trade_id = journal.get("trade_id")
    if not isinstance(trade_id, str):
        raise ValueError("it has no trade_id")
    if not path.name.startswith(f"{trade_id}-"):
        raise ValueError(f"trade_id {trade_id} does not match the file name")
    for section in ("metadata", "instrument", "plan", "execution"):
        if not isinstance(journal.get(section), dict):
            raise ValueError(f"its {section} section is missing")
    for field in ("account_id", "account_type"):
        if not isinstance(journal["metadata"].get(field), str | None):
            raise ValueError(f"its {field} must be text")
    if not isinstance(journal["instrument"].get("symbol"), str):
        raise ValueError("it has no instrument symbol")
    return journal


def create_journal(data: dict, *, now: datetime | None = None, **details) -> Path:
    """Write a new planned journal and return its path; never replaces a file."""
    if data.get("contracts", 0) < 1:
        raise ValueError("A journal needs a position of at least one contract.")
    now = now or datetime.now(timezone.utc)
    journal = build_planned_journal(data, now=now, **details)
    symbol = journal["instrument"]["symbol"].lower()
    folder = Path(JOURNAL_DIR)

    folder.mkdir(parents=True, exist_ok=True)
    try:
        with write_lock():
            base, number = journal["trade_id"], 1
            while taken := list(folder.glob(f"{journal['trade_id']}-*.json")):
                # The same account planning the same symbol in the same minute is a repeat.
                for other in taken:
                    if other.name == f"{journal['trade_id']}-{symbol}.json" and (
                        _account_id_in(other) == journal["metadata"]["account_id"]
                    ):
                        raise JournalExistsError(f"{other.name} already exists.")
                number += 1
                journal["trade_id"] = f"{base}.{number}"
            path = folder / f"{journal['trade_id']}-{symbol}.json"
            with path.open("x", encoding="utf-8") as file:
                file.write(dump(journal))
    except FileExistsError:
        raise JournalExistsError(f"{path.name} already exists.") from None
    return path


def journal_path(trade_id: str) -> Path:
    """Return the only journal file for a trade ID such as ``261201-0930``."""
    if not isinstance(trade_id, str) or not _TRADE_ID_PATTERN.fullmatch(trade_id):
        raise ValueError("Trade ID must look like YYMMDD-HHMM.")
    matches = sorted(Path(JOURNAL_DIR).glob(f"{trade_id}-*.json"))
    if not matches:
        raise JournalNotFoundError(f"No journal found for trade {trade_id}.")
    if len(matches) > 1:
        names = ", ".join(path.name for path in matches)
        raise JournalStateError(f"Trade ID {trade_id} matches several files: {names}.")
    return matches[0]


def read_moment(value) -> datetime | None:
    """Read a full date and time as UTC, or ``None``."""
    if not isinstance(value, str):
        return None
    text = value.strip().removesuffix(" UTC")
    if not _FULL_TIME.fullmatch(text):
        return None
    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        return None
    if found.tzinfo is None:
        return found.replace(tzinfo=timezone.utc)
    return found.astimezone(timezone.utc)


def trade_times(journal: dict) -> tuple[datetime | None, datetime | None]:
    """Return when a trade opened and closed. Times that contradict are not used."""
    execution = journal.get("execution")
    if not isinstance(execution, dict):
        return None, None

    def first(fields: tuple[str, ...]) -> datetime | None:
        return next((found for name in fields if (found := read_moment(execution.get(name)))), None)

    opened, closed = first(_OPENED_FIELDS), first(_CLOSED_FIELDS)
    if opened and closed and closed < opened:
        return None, None
    return opened, closed


def id_in_name(file_name: str) -> str | None:
    """Return the trade ID a journal's file name starts with, if it is a journal's name."""
    if not _FILE_NAME_PATTERN.fullmatch(file_name):
        return None
    found = re.match(rf"({TRADE_ID})-", file_name)
    return found[1] if found else None


def load_journal(trade_id: str) -> dict:
    return read_journal(journal_path(trade_id))


def journal_paths() -> list[Path]:
    """Return every journal file, oldest first. Subfolders are not included."""
    return sorted(
        path
        for path in Path(JOURNAL_DIR).glob("*.json")
        if _FILE_NAME_PATTERN.fullmatch(path.name)
    )


def planned_journals(account_id: str | None = None) -> list[dict]:
    """Return plans not yet opened, oldest first; for one account if given.

    A file that can't be read is skipped here: the loading screen and reports name it.
    """
    return _with_status(STATUS_PLANNED, account_id)


def closed_journals(account_id: str | None = None) -> list[dict]:
    """Return closed trades, oldest first; for one account if given."""
    return _with_status(STATUS_CLOSED, account_id)


def live_journals(account_id: str | None = None) -> list[dict]:
    """Return open positions, oldest first; for one account if given."""
    return _with_status(STATUS_LIVE, account_id)


def _with_status(status: str, account_id: str | None) -> list[dict]:
    journals = []
    for path in journal_paths():
        try:
            journal = read_journal(path)
        except (OSError, ValueError):
            continue  # Unreadable, or another chat or CLI process deleted the plan.
        if journal["execution"].get("status") != status:
            continue
        if account_id is None or account_id_of(journal) == account_id:
            journals.append(journal)
    return journals


def margin_of(journal: dict, quantity: int | None = None) -> float | None:
    """Return the margin a trade needs, in its account's currency.

    ``quantity`` defaults to the contracts actually opened, else the planned size.
    """
    calculation = journal.get("calculation")
    currency = str(journal["instrument"].get("account_currency") or "").lower()
    if not isinstance(calculation, dict):
        return None
    each = calculation.get(f"initial_margin_per_contract_{currency}")
    size = quantity or journal["execution"].get("quantity")
    if isinstance(each, int | float) and isinstance(size, int | float):
        return round(each * size, 2)
    value = calculation.get(f"planned_margin_{currency}")
    return value if isinstance(value, int | float) else None


def live_margin(account_id: str) -> float:
    """Return the margin held by an account's live positions."""
    return sum(margin_of(journal) or 0 for journal in live_journals(account_id))


def margin_shortfall(account: dict, adding: float) -> str | None:
    """Say why a position needing ``adding`` margin can't be opened, or ``None``.

    The balance not already held as margin has to cover it. Unlike the margin cap,
    this can't be overridden: only the user can correct a wrong balance.
    """
    used = live_margin(account["account_key"])
    balance, currency = account["account_size"], account["account_currency"]
    free = balance - used
    if adding <= free + 0.005:
        return None
    return (
        f"BLOCKED: not enough balance. This needs {adding:,.2f} {currency} of margin, but "
        f"only {max(free, 0):,.2f} is free ({balance:,.2f} balance, {used:,.2f} held by live "
        f"positions). It can't go live. If the balance is wrong, update it with F3 and Edit, "
        "or aria setup --account NAME --account-size AMOUNT."
    )


def margin_warning(account: dict, adding: float) -> str | None:
    """Warn if ``adding`` this margin to the live positions passes the account's cap."""
    if shortfall := margin_shortfall(account, adding):
        return shortfall
    used = live_margin(account["account_key"])
    cap = account["max_margin_fraction"]
    limit = account["account_size"] * cap
    if used + adding <= limit + 0.005:
        return None
    currency = account["account_currency"]
    return (
        f"WARNING: margin would be {used + adding:,.2f} {currency} ({used:,.2f} in live "
        f"positions + {adding:,.2f} for this one), over your {cap * 100:g}% cap of "
        f"{limit:,.2f} {currency}."
    )


def parse_utc_time(text: str, trade_date: str) -> datetime:
    """Parse ``HH:MM`` on the trade's date, or a full ``YYYY-MM-DD HH:MM``, as UTC."""
    value = text.strip()
    try:
        if len(value) <= 5:
            parsed = datetime.strptime(f"{trade_date} {value}", "%Y-%m-%d %H:%M")
        else:
            parsed = datetime.strptime(value, "%Y-%m-%d %H:%M")
    except ValueError:
        raise ValueError(
            f"Could not read time '{text}'. Use HH:MM or YYYY-MM-DD HH:MM (UTC)."
        ) from None
    return parsed.replace(tzinfo=timezone.utc)


def now() -> datetime:
    """The current time in UTC. Tests replace it."""
    return datetime.now(timezone.utc)


def parse_trade_time(text: str, trade_date: str) -> datetime:
    """Parse a time given for a trade. ``HH:MM`` alone is only clear for a trade from today."""
    today = f"{now():%Y-%m-%d}"
    moment = parse_utc_time(text, today)
    if len(text.strip()) <= 5 and trade_date != today:
        raise ValueError(
            f"This trade is from {trade_date}, so include the date, "
            f"such as {trade_date} {text.strip()}."
        )
    if moment > now():
        raise ValueError(f"{moment:%Y-%m-%d %H:%M} UTC hasn't happened yet.")
    return moment


def _require_positive(name: str, value) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{name} must be a finite number greater than zero.")


@write_lock()
def go_live(
    trade_id: str, *, opened_at: datetime, quantity: int | None = None, actual_entry=None
) -> dict:
    """Record that a plan is now an open position, and return the updated journal."""
    path = journal_path(trade_id)
    journal = json.loads(path.read_text(encoding="utf-8"))
    status = journal["execution"]["status"]
    if status != STATUS_PLANNED:
        raise JournalStateError(f"Trade {trade_id} is '{status}', so it cannot go live.")
    require_no_opposite(journal)
    if quantity is None:
        quantity = journal["plan"]["risk"]["planned_position_size"]
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
        raise ValueError("quantity must be a whole number of at least one.")
    if actual_entry is not None:
        _require_positive("actual_entry", actual_entry)
    if owner := account_id_of(journal):
        account = accounts.validate_account(owner)
        if shortfall := margin_shortfall(account, margin_of(journal, quantity) or 0):
            raise JournalStateError(shortfall)
    journal["execution"].update(
        status=STATUS_LIVE,
        opened_at=opened_at.strftime("%Y-%m-%dT%H:%MZ"),
        quantity=quantity,
        actual_entry=actual_entry,
    )
    _replace_file(path, journal)
    return journal


@write_lock()
def back_to_plan(trade_id: str) -> dict:
    """Undo going live: the trade is a plan again, with nothing recorded as opened."""
    path = journal_path(trade_id)
    journal = json.loads(path.read_text(encoding="utf-8"))
    status = journal["execution"]["status"]
    if status != STATUS_LIVE:
        raise JournalStateError(f"Trade {trade_id} is '{status}', not a live position.")
    journal["execution"].update(
        status=STATUS_PLANNED, opened_at=None, quantity=None, actual_entry=None
    )
    _replace_file(path, journal)
    return journal


def require_no_opposite(journal: dict) -> None:
    """Refuse a position against one already live on this instrument and account."""
    symbol = journal["instrument"]["symbol"]
    direction = journal["plan"]["direction"]
    for other in live_journals():
        if (
            account_id_of(other) == account_id_of(journal)
            and other["instrument"]["symbol"] == symbol
            and other["plan"].get("direction") != direction
        ):
            raise JournalStateError(
                f"You already have a live {other['plan'].get('direction')} {symbol} position "
                f"(trade {other['trade_id']}), so this {direction} can't go live. "
                "Close that one first."
            )


@write_lock()
def close_journal(
    trade_id: str,
    *,
    actual_entry,
    exit_price,
    quantity: int,
    opened_at: datetime,
    closed_at: datetime,
    trader_notes: list[str] | None = None,
    followed_plan: bool | None = None,
    mistakes: list[str] | None = None,
    emotional_state: list[str] | None = None,
    lesson: list[str] | None = None,
    quote_to_account_rate=None,
    realised_pnl=None,
    rule_answers: list[dict] | None = None,
) -> dict:
    """Record a closed trade and return the updated journal.

    If ``realised_pnl`` (account currency, from the platform) is given it becomes
    the net P&L, and gross P&L and fees stay unknown. Otherwise P&L is calculated
    from the prices, the saved commission and the conversion rate.
    """
    path = journal_path(trade_id)
    journal = json.loads(path.read_text(encoding="utf-8"))
    execution = journal["execution"]
    if execution["status"] not in UNCLOSED:
        raise JournalStateError(
            f"Trade {trade_id} is '{execution['status']}', so it cannot be closed."
        )

    _require_positive("actual_entry", actual_entry)
    _require_positive("exit_price", exit_price)
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
        raise ValueError("quantity must be a whole number of at least one.")
    if closed_at < opened_at:
        raise ValueError("Closing time cannot be before opening time.")

    plan = journal["plan"]
    calculation = journal["calculation"]
    is_long = plan["direction"] == "long"

    if realised_pnl is not None:
        if (
            isinstance(realised_pnl, bool)
            or not isinstance(realised_pnl, (int, float))
            or not math.isfinite(realised_pnl)
        ):
            raise ValueError("realised_pnl must be a finite number.")
        gross = fees = None
        net = round(realised_pnl, 2)
    else:
        rate = (
            quote_to_account_rate
            if quote_to_account_rate is not None
            else calculation["quote_to_account_rate"]
        )
        _require_positive("quote_to_account_rate", rate)
        points = exit_price - actual_entry if is_long else actual_entry - exit_price
        gross_exact = points * calculation["contract_multiplier"] * quantity * rate
        fees_exact = (calculation["commission_round_turn_quote"] or 0) * quantity * rate
        gross = round(gross_exact, 2)
        fees = round(fees_exact, 2)
        net = round(gross_exact - fees_exact, 2)

    planned_entry = plan["entry"]["planned_price"]
    planned_stop = plan["stop"]["price"]
    # Positive slippage means the fill was worse than planned.
    slippage = None
    if planned_entry is not None:
        difference = actual_entry - planned_entry
        slippage = round(difference if is_long else -difference, 10)
    actual_stop_distance = None
    if planned_stop is not None:
        actual_stop_distance = round(abs(actual_entry - planned_stop), 10)

    execution.update(
        status=STATUS_CLOSED,
        opened_at=opened_at.strftime("%Y-%m-%dT%H:%MZ"),
        closed_at=closed_at.strftime("%Y-%m-%dT%H:%MZ"),
        actual_entry=actual_entry,
        quantity=quantity,
        slippage=slippage,
        actual_stop_distance=actual_stop_distance,
    )
    journal["result"].update(
        exit_price=exit_price,
        gross_pnl=gross,
        fees=fees,
        net_pnl=net,
        outcome="win" if net > 0 else "loss" if net < 0 else "breakeven",
    )
    journal["review"]["followed_plan"] = followed_plan
    journal["review"]["trader_notes"] = list(trader_notes or [])
    journal["review"]["mistakes"] = list(mistakes or [])
    journal["review"]["emotional_state"] = list(emotional_state or [])
    journal["review"]["lesson"] = list(lesson or [])
    if rule_answers:
        journal["review"]["rule_answers"] = list(rule_answers)

    _replace_file(path, journal)
    return journal


@write_lock()
def mark_not_taken(trade_id: str, note: str | None = None) -> dict:
    """Record that a planned trade was not opened, so results leave it out."""
    path = journal_path(trade_id)
    journal = json.loads(path.read_text(encoding="utf-8"))
    status = journal["execution"]["status"]
    if status != STATUS_PLANNED:
        raise JournalStateError(
            f"Trade {trade_id} is '{status}', so it cannot be marked as not taken."
        )
    journal["execution"]["status"] = STATUS_NOT_TAKEN
    if note and note.strip():
        journal["review"]["trader_notes"].append(note.strip())
    _replace_file(path, journal)
    return journal


def require_deletable_journal(trade_id: str, journal: dict) -> None:
    """Only journals listed under Open Plans can be deleted."""
    status = journal["execution"]["status"]
    if status != STATUS_PLANNED:
        raise JournalStateError(f"Trade {trade_id} is '{status}'. Only open plans can be deleted.")


@write_lock()
def delete_journal(trade_id: str, *, confirmed_journal: dict) -> None:
    """Permanently remove the open plan the user confirmed."""
    path = journal_path(trade_id)
    journal = json.loads(path.read_text(encoding="utf-8"))
    require_deletable_journal(trade_id, journal)
    if journal != confirmed_journal:
        raise JournalStateError(f"Trade {trade_id} changed. Review it again before deleting.")
    path.unlink()
