"""Performance statistics, calculated in Python from closed trade journals."""

import calendar
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from aria import journal as journals

# Below this many trades, overall results are shown with a warning.
MIN_RELIABLE_TRADES = 30
# Below this many trades, a group is never named as the highest.
MIN_GROUP_TRADES = 5

NO_STRATEGY = "No strategy given"
_MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}


@dataclass(frozen=True)
class Period:
    """An inclusive date range; ``None`` leaves that side open."""

    label: str
    start: date | None = None
    end: date | None = None

    def contains(self, day: date) -> bool:
        return (self.start is None or day >= self.start) and (
            self.end is None or day <= self.end
        )


ALL_TIME = Period("All trades")


def month_period(year: int, month: int) -> Period:
    if not 1 <= month <= 12:
        raise ValueError("Month must be from 1 to 12.")
    last_day = calendar.monthrange(year, month)[1]
    return Period(
        f"{calendar.month_name[month]} {year}",
        date(year, month, 1),
        date(year, month, last_day),
    )


def last_month(today: date) -> Period:
    end_of_last_month = today.replace(day=1) - timedelta(days=1)
    return month_period(end_of_last_month.year, end_of_last_month.month)


def this_month(today: date) -> Period:
    return Period(f"{calendar.month_name[today.month]} {today.year} so far", today.replace(day=1), today)


def last_days(days: int, today: date) -> Period:
    if days < 1:
        raise ValueError("Number of days must be at least one.")
    return Period(f"Last {days} days", today - timedelta(days=days - 1), today)


def period_from_text(text: str | None, today: date | None = None) -> Period:
    """Find a time period in plain English; no period found means all trades."""
    today = today or datetime.now(timezone.utc).date()
    lowered = (text or "").lower()
    if "last month" in lowered or "past month" in lowered:
        return last_month(today)
    if "this month" in lowered:
        return this_month(today)
    if "last week" in lowered or "past week" in lowered:
        return last_days(7, today)
    if "today" in lowered:
        return Period("Today", today, today)
    if match := re.search(r"\b(?:last|past) (\d+) days?\b", lowered):
        return last_days(int(match.group(1)), today)
    months = "|".join(_MONTHS)
    if match := re.search(rf"\b({months})\b(?:\s+(\d{{4}}))?", lowered):
        month = _MONTHS[match.group(1)]
        if match.group(2):
            year = int(match.group(2))
        else:
            # Without a year, use the most recent time that month started.
            year = today.year if month <= today.month else today.year - 1
        return month_period(year, month)
    return ALL_TIME


@dataclass(frozen=True)
class Trade:
    """The parts of a closed journal that statistics need."""

    trade_id: str
    strategy: str
    symbol: str
    account_type: str
    currency: str
    day: date
    opened_at: datetime | None
    net_pnl: float
    r_multiple: float | None
    account_id: str | None = None
    direction: str | None = None


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _r_multiple(journal: dict, net_pnl: float) -> float | None:
    """Return net P&L divided by the planned risk for the contracts actually traded."""
    risk = journal.get("plan", {}).get("risk", {})
    planned_risk = risk.get("planned_risk_account_currency")
    planned_contracts = risk.get("planned_position_size")
    quantity = journal.get("execution", {}).get("quantity")
    if not all(_is_number(value) and value > 0 for value in (planned_risk, planned_contracts, quantity)):
        return None
    return net_pnl / (planned_risk / planned_contracts * quantity)


def _trade_from_journal(journal: dict) -> Trade:
    net_pnl = journal["result"]["net_pnl"]
    if not _is_number(net_pnl):
        raise ValueError("it has no net P&L")
    opened_text = journal["execution"].get("opened_at")
    opened_at = datetime.fromisoformat(opened_text) if opened_text else None
    day = opened_at.date() if opened_at else date.fromisoformat(journal["metadata"]["date"])
    strategy = " ".join(str(journal["plan"].get("strategy") or "").split()) or NO_STRATEGY
    return Trade(
        trade_id=journal["trade_id"],
        strategy=strategy,
        symbol=journal["instrument"]["symbol"],
        account_type=journal["metadata"].get("account_type") or "unknown",
        currency=journal["instrument"]["account_currency"],
        day=day,
        opened_at=opened_at,
        net_pnl=net_pnl,
        r_multiple=_r_multiple(journal, net_pnl),
        account_id=journals.account_id_of(journal),
        direction=journal["plan"].get("direction"),
    )


@dataclass(frozen=True)
class JournalData:
    trades: list[Trade]
    status_days: list[tuple[str, date, str | None]]  # (status, date, account) of unclosed plans
    problems: list[str]
    records: list[dict] = field(default_factory=list)  # every readable journal, for rules

    def for_account(self, account_id: str | None) -> "JournalData":
        """Return one account's records. ``None`` means those with no account."""
        return JournalData(
            [trade for trade in self.trades if trade.account_id == account_id],
            [plan for plan in self.status_days if plan[2] == account_id],
            self.problems,
            [journal for journal in self.records if journals.account_id_of(journal) == account_id],
        )

    def unassigned(self, known: set[str]) -> int:
        """Return how many readable journals belong to none of the known accounts."""
        owners = [trade.account_id for trade in self.trades]
        owners += [plan[2] for plan in self.status_days]
        return sum(owner not in known for owner in owners)


def load_journal_data() -> JournalData:
    """Read every journal, recording any that can't be used rather than guessing."""
    trades, status_days, problems, records = [], [], [], []
    for path in journals.journal_paths():
        try:
            journal = journals.read_journal(path)
            records.append(journal)
            status = journal["execution"]["status"]
            if status == journals.STATUS_CLOSED:
                trades.append(_trade_from_journal(journal))
            else:
                day = date.fromisoformat(journal["metadata"]["date"])
                status_days.append((status, day, journals.account_id_of(journal)))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            problems.append(f"{path.name}: {error}")
    return JournalData(trades, status_days, problems, records)


@dataclass(frozen=True)
class Summary:
    trades: int
    wins: int
    losses: int
    breakeven: int
    total: float
    average_win: float | None
    average_loss: float | None
    win_rate: float
    expectancy: float
    r_trades: int
    r_expectancy: float | None


def summarize(trades: list[Trade]) -> Summary:
    """Calculate statistics. Expectancy is the average net result per trade."""
    if not trades:
        raise ValueError("No trades to summarize.")
    wins = [trade.net_pnl for trade in trades if trade.net_pnl > 0]
    losses = [trade.net_pnl for trade in trades if trade.net_pnl < 0]
    r_values = [trade.r_multiple for trade in trades if trade.r_multiple is not None]
    total = sum(trade.net_pnl for trade in trades)
    return Summary(
        trades=len(trades),
        wins=len(wins),
        losses=len(losses),
        breakeven=len(trades) - len(wins) - len(losses),
        total=total,
        average_win=sum(wins) / len(wins) if wins else None,
        average_loss=sum(losses) / len(losses) if losses else None,
        win_rate=len(wins) / len(trades),
        expectancy=total / len(trades),
        r_trades=len(r_values),
        r_expectancy=sum(r_values) / len(r_values) if r_values else None,
    )


@dataclass(frozen=True)
class Overview:
    """The main figures for all closed trades in the home currency."""

    summary: Summary | None
    recent: list[float]  # net results, oldest first
    other_currencies: int


def overview(data: JournalData, home_currency: str, recent: int = 10) -> Overview:
    trades = [trade for trade in data.trades if trade.currency == home_currency]
    trades.sort(key=lambda trade: trade.trade_id)
    return Overview(
        summary=summarize(trades) if trades else None,
        recent=[trade.net_pnl for trade in trades[-recent:]],
        other_currencies=len(data.trades) - len(trades),
    )


def hour_label(trade: Trade) -> str:
    if trade.opened_at is None:
        return "Time unknown"
    return f"{trade.opened_at.hour:02d}:00-{trade.opened_at.hour:02d}:59 UTC"


def group_trades(trades: list[Trade], key) -> list[tuple[str, Summary]]:
    """Group trades and return summaries, highest expectancy first."""
    groups = defaultdict(list)
    for trade in trades:
        groups[key(trade)].append(trade)
    summaries = [(name, summarize(items)) for name, items in groups.items()]
    return sorted(summaries, key=lambda item: (-item[1].expectancy, -item[1].trades, item[0]))


def _count(number: int, singular: str, plural: str | None = None) -> str:
    return f"{number} {singular if number == 1 else plural or singular + 's'}"


def _money(value: float, currency: str) -> str:
    return f"{value:+,.2f} {currency}"


def _group_lines(title: str, groups: list[tuple[str, Summary]], currency: str) -> list[str]:
    lines = ["", f"{title}:"]
    for name, summary in groups:
        lines.append(
            f"  {name}: {_count(summary.trades, 'trade')}, {summary.win_rate:.0%} wins, "
            f"{_money(summary.expectancy, currency)} per trade"
        )
    return lines


def _highest_line(groups: list[tuple[str, Summary]], currency: str) -> str:
    qualifying = [item for item in groups if item[1].trades >= MIN_GROUP_TRADES]
    if not qualifying:
        return (
            f"Too few trades to name a best strategy and time yet: that needs at least "
            f"{MIN_GROUP_TRADES} trades in a group."
        )
    name, summary = qualifying[0]
    return (
        f"Highest expectancy with at least {MIN_GROUP_TRADES} trades: {name} "
        f"({_money(summary.expectancy, currency)} per trade over {summary.trades} trades)."
    )


def build_report(
    data: JournalData,
    period: Period = ALL_TIME,
    *,
    home_currency: str | None = None,
    account_name: str | None = None,
) -> tuple[str, int]:
    """Return a performance report and the number of trades it covers.

    ``data`` should already be one account's: see ``JournalData.for_account``.
    """
    in_period = [trade for trade in data.trades if period.contains(trade.day)]

    currencies = Counter(trade.currency for trade in in_period)
    currency = home_currency if home_currency in currencies else None
    if currency is None and currencies:
        currency = currencies.most_common(1)[0][0]
    trades = [trade for trade in in_period if trade.currency == currency]

    heading = f"{account_name}, {period.label}" if account_name else period.label
    lines = [f"Performance: {heading}"]
    if not trades:
        lines.append("No closed trades in this period.")
    else:
        summary = summarize(trades)
        lines.append(
            f"Closed trades: {summary.trades} ({_count(summary.wins, 'win')}, "
            f"{_count(summary.losses, 'loss', 'losses')}, {summary.breakeven} break-even)"
        )
        lines.append(f"Net result: {_money(summary.total, currency)}")
        lines.append(f"Win rate: {summary.win_rate:.0%}")
        if summary.average_win is not None:
            lines.append(f"Average win: {_money(summary.average_win, currency)}")
        if summary.average_loss is not None:
            lines.append(f"Average loss: {_money(summary.average_loss, currency)}")
        lines.append(f"Expectancy: {_money(summary.expectancy, currency)} per trade")
        if summary.r_expectancy is None:
            lines.append("Expectancy in R: not available, because no trade has a planned stop")
        else:
            lines.append(
                f"Expectancy in R: {summary.r_expectancy:+.2f}R "
                f"(from {summary.r_trades} of {summary.trades} trades with a planned stop)"
            )

        by_both = group_trades(trades, lambda t: f"{t.strategy}, {hour_label(t)}")
        lines += _group_lines("By strategy", group_trades(trades, lambda t: t.strategy), currency)
        lines += _group_lines("By time opened", group_trades(trades, hour_label), currency)
        lines += _group_lines("By strategy and time", by_both, currency)
        symbols = group_trades(trades, lambda t: t.symbol)
        if len(symbols) > 1:
            lines += _group_lines("By instrument", symbols, currency)

        lines.append("")
        lines.append(_highest_line(by_both, currency))
        if summary.trades < MIN_RELIABLE_TRADES:
            lines.append(
                f"Note: {_count(summary.trades, 'trade')} is a small sample, so treat these results as an "
                f"early indication. {MIN_RELIABLE_TRADES} or more would be more reliable."
            )

    other_currencies = len(in_period) - len(trades)
    if other_currencies:
        lines.append(f"Left out: {_count(other_currencies, 'trade')} in another currency.")
    statuses = Counter(status for status, day, _ in data.status_days if period.contains(day))
    if statuses:
        left_out = ", ".join(f"{count} {name.replace('_', ' ')}" for name, count in sorted(statuses.items()))
        lines.append(f"Plans not counted: {left_out}.")
    for problem in data.problems:
        lines.append(f"Could not read {problem}")
    return "\n".join(lines), len(trades)
