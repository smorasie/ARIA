"""One account's dashboard: its gains over a period and a short summary.

Python works out every figure from the journals. The app and the terminal show the
same ones.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from aria import account_repository as accounts
from aria import analysis, periods, plot, prompts, rule_checks, rules
from aria.periods import Period

UP, DOWN = "up", "down"
HOW = (
    'Type "show my dashboard", or add a period such as "show my dashboard for the last '
    '2 weeks". In the app F5 opens it, and in a terminal so does: aria dashboard'
)


@dataclass(frozen=True)
class Point:
    trade: analysis.Trade
    at: datetime
    running: float  # the gain so far in this period


@dataclass(frozen=True)
class View:
    account: dict
    period: Period
    first: date | None  # the days drawn
    last: date | None
    left: datetime | None
    right: datetime | None
    points: list[Point]
    summary: analysis.Summary | None
    total: float
    profit_factor: float | None
    drawdown: float
    broken: frozenset[str]
    unchecked: int
    rules_on: int
    difference: float | None  # balance change since start, less the journals' total
    untimed: int
    other_currencies: int
    earliest: date | None
    latest: date | None
    problems: int

    @property
    def currency(self) -> str:
        return self.account["account_currency"]


def _placed_at(trade: analysis.Trade, period: Period) -> datetime:
    """Return when a trade's result goes on the graph, inside the period counting it."""
    moment = trade.closed_at or trade.opened_at
    if moment is None:
        moment = datetime.combine(trade.day, time(12), timezone.utc)
        try:
            # Without times, the ID's time is the best there is.
            planned = datetime.strptime(trade.trade_id[:11], "%y%m%d-%H%M")
            if planned.date() == trade.day:
                moment = planned.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    if period.end and moment.date() > period.end:
        # Opened on the period's last day and closed after it, so it counts at the end.
        return datetime.combine(period.end, time(23, 59), timezone.utc)
    return moment


def build(
    data: analysis.JournalData,
    account: dict,
    period: Period,
    found_rules: list[rules.Rule],
    now: datetime,
) -> View:
    """Work out one account's dashboard. ``data`` can hold every account's journals."""
    own = data.for_account(account["account_key"])
    currency = account["account_currency"]
    trades = [trade for trade in own.trades if trade.currency == currency]
    chosen = [trade for trade in trades if period.contains(trade.day)]
    placed = sorted(
        ((_placed_at(trade, period), trade) for trade in chosen),
        key=lambda pair: (pair[0], pair[1].trade_id),
    )
    points, running, peak, drawdown = [], 0.0, 0.0, 0.0
    for moment, trade in placed:
        running += trade.net_pnl
        peak = max(peak, running)
        drawdown = max(drawdown, peak - running)
        points.append(Point(trade, moment, running))

    earliest = min((trade.day for trade in trades), default=None)
    latest = max((trade.day for trade in trades), default=None)
    first = last = left = right = None
    if points:
        # Never starts before the earliest trade, so a long period isn't mostly empty.
        first = max(period.start, earliest) if period.start else earliest
        newest = max(latest, now.date())
        last = min(period.end, newest) if period.end else newest
        last = max(last, *(trade.day for trade in chosen))
        left = datetime.combine(first, time(), timezone.utc)
        right = datetime.combine(last, time(), timezone.utc) + timedelta(days=1)
        if first == last == now.date():
            # Today's line stops now, rather than running on into tonight.
            right = max(now, points[-1].at, left + timedelta(hours=1))

    active = [rule for rule in found_rules if rule.enabled and rule.covers(account)]
    in_period = {trade.trade_id for trade in chosen}
    broken, unclear = set(), set()
    if active and chosen:
        # All of history is checked, as counts depend on trades outside the period.
        for item in rule_checks.check_history(active, own.records)[1]:
            if item.trade.trade_id in in_period:
                where = broken if item.state == rule_checks.BROKEN else unclear
                where.add(item.trade.trade_id)

    gains = sum(trade.net_pnl for trade in chosen if trade.net_pnl > 0)
    lost = -sum(trade.net_pnl for trade in chosen if trade.net_pnl < 0)
    change = accounts.change_since_start(account)
    difference = None
    if period.start is None and period.end is None and trades and change is not None:
        gap = change - sum(trade.net_pnl for trade in trades)
        difference = gap if abs(gap) >= 0.01 else None
    return View(
        account=account,
        period=period,
        first=first,
        last=last,
        left=left,
        right=right,
        points=points,
        summary=analysis.summarize(chosen) if chosen else None,
        total=running,
        profit_factor=gains / lost if lost else None,
        drawdown=drawdown,
        broken=frozenset(broken),
        unchecked=len(unclear - broken),
        rules_on=len(active),
        difference=difference,
        untimed=sum(trade.closed_at is None for trade in chosen),
        other_currencies=sum(
            period.contains(trade.day) for trade in own.trades if trade.currency != currency
        ),
        earliest=earliest,
        latest=latest,
        problems=len(data.problems),
    )


def _sign(value: float) -> str:
    return UP if value > 0.004 else DOWN if value < -0.004 else ""


def money(value: float) -> str:
    return f"{0 if abs(value) < 0.005 else value:+,.2f}"


def heading(view: View) -> str:
    if view.first is None:
        return view.period.label
    label = view.period.label
    if view.period.start and view.period.end == view.last and label[0].isdigit():
        # A typed range already says its dates.
        if view.first == view.period.start:
            return label
        return f"{label} · from the first trade, {view.first.day} {view.first:%b}"
    if view.first == view.last:
        return f"{view.period.label} · {view.first:%d %b %Y}"
    if view.first.year == view.last.year:
        days = f"{view.first:%d %b} to {view.last:%d %b %Y}"
    else:
        days = f"{view.first:%d %b %Y} to {view.last:%d %b %Y}"
    return f"{view.period.label} · {days}"


def headline(view: View) -> str:
    word = {UP: "Gained", DOWN: "Lost"}.get(_sign(view.total), "Level")
    return f"{word} {money(view.total)} {view.currency}"


def account_line(account: dict) -> str:
    currency = account["account_currency"]
    line = f"Balance now {account['account_size']:,.2f} {currency}"
    if account["start_balance"] is not None:
        line += f" · start {account['start_balance']:,.2f} · {accounts.change_text(account)}"
    return line


def summary_rows(view: View) -> list[tuple[str, str, str]]:
    """Return (label, value, up or down). Every figure is for the chosen period."""
    summary = view.summary
    if summary is None:
        return []
    results = [point.trade.net_pnl for point in view.points]
    counts = f"{summary.wins}W {summary.losses}L"
    if summary.breakeven:
        counts += f" {summary.breakeven}BE"
    factor = "no losses" if view.profit_factor is None else f"{view.profit_factor:.2f}"
    rows = [
        ("Trades", f"{summary.trades} ({counts})", ""),
        ("Win rate", f"{summary.win_rate:.0%}", ""),
        ("Profit factor", factor, ""),
        ("Per trade", money(summary.expectancy), _sign(summary.expectancy)),
    ]
    if summary.r_expectancy is not None:
        covered = f"({summary.r_trades}/{summary.trades})"
        rows.append(("In R", f"{summary.r_expectancy:+.2f}R {covered}", _sign(summary.r_expectancy)))
    else:
        rows.append(("In R", "no planned stops", ""))
    if summary.average_win is not None:
        rows.append(("Average win", money(summary.average_win), UP))
    if summary.average_loss is not None:
        rows.append(("Average loss", money(summary.average_loss), DOWN))
    rows.append(("Best", money(max(results)), _sign(max(results))))
    rows.append(("Worst", money(min(results)), _sign(min(results))))
    fall = money(-view.drawdown) if view.drawdown >= 0.005 else "none"
    rows.append(("Biggest fall", fall, DOWN if view.drawdown >= 0.005 else ""))
    if not view.rules_on:
        rows.append(("Rules", "none set", ""))
    elif view.broken:
        total = sum(p.trade.net_pnl for p in view.points if p.trade.trade_id in view.broken)
        rows.append(("Rules broken", f"{len(view.broken)} of {summary.trades}", DOWN))
        rows.append(("Those trades", money(total), _sign(total)))
    elif view.unchecked:
        rows.append(("Rules", f"can't check {view.unchecked}", ""))
    else:
        rows.append(("Rules", "none broken", UP))
    return rows


def notes(view: View) -> list[str]:
    found = []
    if view.difference is not None:
        change = accounts.change_since_start(view.account)
        found.append(
            f"The balance changed {money(change)} since its start, but the journals total "
            f"{money(change - view.difference)}. The {abs(view.difference):,.2f} gap can be "
            "an earlier balance, money paid in or out, or a balance not updated."
        )
    if view.untimed:
        noun = "trade has" if view.untimed == 1 else "trades have"
        found.append(
            f"{view.untimed} {noun} no closing time, so the order within a day is estimated."
        )
    if view.unchecked:
        noun = "trade" if view.unchecked == 1 else "trades"
        found.append(
            f"{view.unchecked} {noun} couldn't be checked against your rules. "
            'Say "show my rules" to see why.'
        )
    if view.summary and view.summary.trades < analysis.MIN_RELIABLE_TRADES:
        found.append("Under 30 trades is a small sample: an early indication only.")
    if view.other_currencies:
        noun = "trade" if view.other_currencies == 1 else "trades"
        found.append(f"Left out: {view.other_currencies} {noun} in another currency.")
    if view.problems:
        noun = "file" if view.problems == 1 else "files"
        found.append(f"{view.problems} journal {noun} couldn't be read.")
    return found


def empty_text(view: View) -> str:
    if view.earliest is None:
        return "No closed trades in this account yet."
    return (
        "No closed trades in this period. They run from "
        f"{view.earliest:%d %b %Y} to {view.latest:%d %b %Y}."
    )


def graph(view: View, width: int, height: int, cursor: int | None = None) -> plot.Plot:
    return plot.draw(
        [point.at for point in view.points],
        [point.running for point in view.points],
        view.left,
        view.right,
        width,
        height,
        cursor=cursor,
    )


def point_text(view: View, index: int) -> str:
    point = view.points[index]
    trade = point.trade
    if trade.closed_at:
        when = f"{trade.closed_at:%d %b %H:%M}"
    else:
        when = f"{trade.day:%d %b}"
    flag = " ✗ broke a rule" if trade.trade_id in view.broken else ""
    return (
        f"{when}  {trade.symbol}  {money(trade.net_pnl)}  →  {money(point.running)}  "
        f"{trade.trade_id}{flag}"
    )


def as_text(view: View, width: int = 64, height: int = 13) -> str:
    """The dashboard as plain text, for chat and commands."""
    lines = [f"### Dashboard: {accounts.display_name(view.account)}"]
    lines += account_line(view.account).split(" · ")
    lines += ["", heading(view)]
    if not view.points:
        lines.append(empty_text(view))
        return "\n".join(lines)
    lines.append(headline(view))
    lines += ["", *graph(view, width, height).lines(), ""]
    lines += [f"  {label:<15}{value}" for label, value, _ in summary_rows(view)]
    if found := notes(view):
        lines += ["", *found]
    return "\n".join(lines)


def for_account(account: dict, period: Period, now: datetime | None = None) -> View:
    """Read the journals and rules, then build one account's dashboard."""
    moment = now or datetime.now(timezone.utc)
    return build(analysis.load_journal_data(), account, period, rules.list_rules(), moment)


def ask_period(today: date) -> Period:
    options = [name if key != "0" else "All, from the first trade" for key, name, _ in periods.PRESETS]
    options.append("Other: type any period")

    def typed(text: str) -> Period | None:
        try:
            return periods.parse(text, today)
        except ValueError:
            return None

    picked = prompts.choose(
        "Which period do you want to see?",
        options,
        default=len(periods.PRESETS) - 1,
        other=typed,
    )
    if isinstance(picked, Period):
        return picked
    if picked < len(periods.PRESETS):
        return periods.parse(periods.PRESETS[picked][2], today)
    return prompts.ask_until_valid(
        f"Any period, such as {periods.EXAMPLES}", lambda text: periods.parse(text, today)
    )


# What the user typed

_NOUN = (
    r"(?:dash ?board|dashbord|dashobard|dahsboard|equity curve"
    r"|(?:graph|chart) (?:of|for|showing) (?:my |the )?(?:trading )?"
    r"(?:gains?|results|trades|profits?|p&l|pnl|performance|equity)"
    r"|(?:gains|p&l|pnl|equity|profit) (?:graph|chart))"
)
_REQUEST = re.compile(
    r"(?:(?:please|aria|can you|could you|i want to|i'd like to|can i|let me|let's) )*"
    r"(?:(?:show|open|see|view|display|give|draw|plot|bring up|pull up|go to|what's on|/)"
    r" ?(?:me )?)?(?:(?:a|an|the|my) )*"
    rf"(?P<before>.{{0,40}}?)\b{_NOUN}s?\b(?P<after>.{{0,80}})"
)
_HOW_QUESTION = re.compile(r"(?:how|where)\b.*\bdash ?board\b.*")
_FILLER = (
    r"(?:for|of|on|over|in|during|the|my|this (?:account|chat)|accounts?|trading|please|with|me"
    r"|all(?: of)?(?: my)? accounts|(?:each|every) account|per account|'s|:|-)"
)


@dataclass(frozen=True)
class Request:
    account: dict | None = None  # one the words name
    period: str | None = None  # the period in the user's words
    help: bool = False


def _named_account(words: str, found: list[dict]) -> tuple[dict | None, str]:
    """Take an account's name out of the words."""
    for qualified in (True, False):
        for account in sorted(found, key=lambda item: -len(item["label"])):
            label = re.escape(account["label"].casefold())
            kind = account["kind"]
            pattern = rf"\b{kind}[ ·_-]+{label}\b" if qualified else rf"(?<![\w-]){label}(?![\w-])"
            if match := re.search(pattern, words):
                return account, f"{words[:match.start()]} {words[match.end():]}"
    for kind in accounts.KINDS:
        of_kind = [account for account in found if account["kind"] == kind]
        if len(of_kind) == 1 and (match := re.search(rf"\b{kind}\b", words)):
            return of_kind[0], f"{words[:match.start()]} {words[match.end():]}"
    return None, words


def read_request(text: str, found: list[dict]) -> Request | None:
    """Return what dashboard is asked for, or ``None`` if the message isn't asking."""
    if len(text) > 160 or "\n" in text.strip():
        return None
    said = " ".join(text.casefold().replace("’", "'").split()).rstrip(" .!?")
    if _HOW_QUESTION.fullmatch(said):
        return Request(help=True)
    if not (match := _REQUEST.fullmatch(said)):
        return None
    account, words = _named_account(f"{match['before']} {match['after']}", found)
    words = " ".join(words.split())
    previous = None
    while previous != words:
        previous = words
        words = re.sub(rf"^{_FILLER}(?= |$)|(?:^| ){_FILLER}$", "", words).strip()
    if not words:
        return Request(account)
    try:
        periods.parse(words, datetime.now(timezone.utc).date())
    except ValueError:
        # Only words that are trying to be a period. "The dashboard is broken" isn't asking.
        trying = re.match(r"(?:last|past|previous|since|from|between|until|\d)", words)
        # "Dashboard for FDX" is told that FDX isn't a period, rather than left to the model.
        if trying or re.match(r"for ", match["after"].lstrip()):
            return Request(account, words)
        return None
    return Request(account, words)
