"""Check trades against the user's rules. Python only, and it never guesses.

A trade either follows a rule, breaks it, or can't be checked because its journal doesn't
record what the rule needs. Days, weeks (from Monday) and times are UTC.
"""

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from aria import journal as journals
from aria.rules import DAY_NAMES, METRICS, Rule, plain

BROKEN, UNKNOWN = "broken", "unknown"
_CENT = 0.011  # journals round money to the penny
_OPENED = ("opened_at", "entry_time_utc", "entry_time")
_CLOSED = ("closed_at", "exit_time_utc", "exit_time", "actual_exit_time")
_FULL_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}.*")


def _number(value) -> float | None:
    usable = isinstance(value, (int, float)) and not isinstance(value, bool)
    return value if usable and math.isfinite(value) else None


def _part(journal, *path):
    for name in path:
        journal = journal.get(name) if isinstance(journal, dict) else None
    return journal


def _moment(value) -> datetime | None:
    """Read a full date and time. Older journals use a few layouts, all in UTC."""
    if not isinstance(value, str):
        return None
    text = value.strip().removesuffix(" UTC")
    if not _FULL_TIME.fullmatch(text):
        return None
    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        return None
    return found.replace(tzinfo=timezone.utc) if found.tzinfo is None else found.astimezone(timezone.utc)


def _first_moment(journal: dict, names: tuple[str, ...]) -> datetime | None:
    for name in names:
        if found := _moment(_part(journal, "execution", name)):
            return found
    return None


@dataclass(frozen=True, eq=False)
class Facts:
    """What rules need from one journal. ``None`` means it wasn't recorded."""

    trade_id: str
    status: str | None
    day: date | None
    opened: datetime | None
    closed: datetime | None
    symbol: str
    strategy: str
    currency: str | None
    net: float | None
    size: float | None
    planned_size: float | None
    has_stop: bool
    risk: float | None
    risk_limit: float | None
    balance: float | None
    margin: float | None
    margin_limit: float | None
    reward_ratio: float | None
    answers: dict

    @property
    def closed_day(self) -> date | None:
        return self.closed.date() if self.closed else self.day

    @property
    def order(self) -> tuple:
        if self.opened:
            return self.opened.replace(tzinfo=None), self.trade_id
        try:
            # Without an opening time, the ID's time is the best order there is.
            return datetime.strptime(self.trade_id[:11], "%y%m%d-%H%M"), self.trade_id
        except ValueError:
            return datetime.combine(self.day or date.min, time()), self.trade_id


def _answers(journal: dict) -> dict:
    found = {}
    for section in ("plan", "review"):  # the answer at close replaces the one at plan
        saved = _part(journal, section, "rule_answers")
        for item in saved if isinstance(saved, list) else []:
            if isinstance(item, dict) and isinstance(item.get("followed"), bool):
                found[plain(item.get("rule"))] = item["followed"]
    return found


def facts(journal: dict, *, planning_at: datetime | None = None) -> Facts:
    """Read one journal. ``planning_at`` is for a plan being made now."""
    status = _part(journal, "execution", "status")
    is_plan = status == journals.STATUS_PLANNED
    opened = planning_at or _first_moment(journal, _OPENED)
    closed = None if is_plan else _first_moment(journal, _CLOSED)
    if opened and closed and closed < opened:
        opened = closed = None
    day = opened.date() if opened else None
    if day is None:
        try:
            day = date.fromisoformat(_part(journal, "metadata", "date"))
        except (TypeError, ValueError):
            pass
    currency = _part(journal, "instrument", "account_currency")
    currency = currency if isinstance(currency, str) else None
    suffix = (currency or "").lower()
    saved = journal.get("calculation") if isinstance(journal.get("calculation"), dict) else {}

    planned = _number(_part(journal, "plan", "risk", "planned_position_size"))
    size = planned if is_plan else _number(_part(journal, "execution", "quantity"))
    stop = _number(_part(journal, "plan", "stop", "price"))
    planned_risk = _number(_part(journal, "plan", "risk", "planned_risk_account_currency"))
    risk = None
    if planned and planned_risk and size:
        each = planned_risk / planned
        # A fill further from the stop than planned risks more.
        entry = _number(_part(journal, "plan", "entry", "planned_price"))
        fill = _number(_part(journal, "execution", "actual_entry"))
        multiplier = _number(saved.get("contract_multiplier"))
        rate = _number(saved.get("quote_to_account_rate"))
        if None not in (entry, fill, stop, multiplier, rate):
            each += max(0, abs(fill - stop) - abs(entry - stop)) * multiplier * rate
        risk = each * size

    margin_each = _number(saved.get(f"initial_margin_per_contract_{suffix}"))
    strategy = _part(journal, "plan", "strategy")
    return Facts(
        trade_id=str(journal.get("trade_id", "")),
        status=status,
        day=day,
        opened=opened,
        closed=closed,
        symbol=str(_part(journal, "instrument", "symbol") or ""),
        strategy=" ".join(strategy.split()) if isinstance(strategy, str) else "",
        currency=currency,
        net=None if is_plan else _number(_part(journal, "result", "net_pnl")),
        size=size,
        planned_size=planned,
        has_stop=stop is not None,
        risk=risk,
        risk_limit=_number(_part(journal, "plan", "risk", "max_risk_account_currency")),
        balance=_number(_part(journal, "plan", "risk", "account_size")),
        margin=margin_each * size if margin_each is not None and size else None,
        margin_limit=_number(saved.get(f"margin_budget_{suffix}")),
        reward_ratio=_number(_part(journal, "plan", "reward", "risk_reward_ratio")),
        answers=_answers(journal),
    )


@dataclass(frozen=True)
class Finding:
    rule: Rule
    trade: Facts
    state: str
    detail: str
    before_rule: bool = False


def _happened_before(trade: Facts, set_at: str) -> bool:
    set_moment = _moment(set_at)
    if set_moment is None:
        return False
    if moment := trade.closed or trade.opened:
        # Journals keep times to the minute.
        return moment < set_moment.replace(second=0, microsecond=0)
    return trade.day is not None and trade.day < set_moment.date()


def _matches(rule: Rule, trade: Facts) -> bool:
    symbol, strategy = rule.params.get("only_symbol"), rule.params.get("only_strategy")
    return (not symbol or plain(symbol) == plain(trade.symbol)) and (
        not strategy or plain(strategy) == plain(trade.strategy)
    )


def _limit(params: dict, trade: Facts, recorded: float | None = None) -> float | None:
    if params["unit"] == "account":
        return recorded
    if params["unit"] == "pct":
        return None if trade.balance is None else trade.balance * params["limit"] / 100
    return params["limit"] if params["currency"] == trade.currency else None


def _money(value: float, trade: Facts) -> str:
    return f"{value:,.2f} {trade.currency or ''}".rstrip()


def _over(value, limit, trade: Facts, what: str, slack: float = _CENT):
    if value is None or limit is None:
        return UNKNOWN, f"{what.lower()} or its limit isn't recorded"
    if value > limit + slack:
        return BROKEN, f"{what} {_money(value, trade)}, limit {_money(limit, trade)}"
    return None


def _one_trade(rule: Rule, trade: Facts) -> tuple[str, str] | None:
    """Check a rule that only needs the trade itself."""
    params, planning = rule.params, trade.status == journals.STATUS_PLANNED
    limit = params.get("limit")
    match rule.metric:
        case "risk":
            return _over(trade.risk, _limit(params, trade, trade.risk_limit), trade, "Risk")
        case "loss_trade":
            if trade.net is None:
                return UNKNOWN, "the result isn't recorded"
            if trade.net >= 0:
                return None
            return _over(-trade.net, _limit(params, trade, trade.risk_limit), trade, "Loss")
        case "margin":
            slack = 0.005 * (trade.size or 0) + _CENT
            return _over(
                trade.margin, _limit(params, trade, trade.margin_limit), trade, "Margin", slack
            )
        case "contracts":
            if trade.size is None:
                return UNKNOWN, "the contracts aren't recorded"
            if trade.size > limit:
                return BROKEN, f"{trade.size:g} contracts, limit {limit}"
        case "size_plan":
            if trade.size is None or trade.planned_size is None:
                return UNKNOWN, "the planned or actual size isn't recorded"
            if trade.size > trade.planned_size:
                return BROKEN, f"Traded {trade.size:g}, planned {trade.planned_size:g}"
        case "stop":
            if not trade.has_stop:
                return BROKEN, "No stop recorded"
        case "min_rr":
            if trade.reward_ratio is None:
                return UNKNOWN, "reward to risk isn't recorded"
            if trade.reward_ratio < limit - 1e-9:
                return BROKEN, f"{trade.reward_ratio:g}R planned, minimum {limit:g}R"
        case "strategy":
            if not trade.strategy:
                return BROKEN, "No strategy recorded"
            if plain(trade.strategy) not in {plain(value) for value in params["values"]}:
                name = trade.strategy if len(trade.strategy) <= 50 else f"{trade.strategy[:49]}…"
                return BROKEN, f'"{name}" isn\'t on your list'
        case "instrument":
            if plain(trade.symbol) not in {plain(value) for value in params["values"]}:
                return BROKEN, f"{trade.symbol} isn't on your list"
        case "hours":
            if trade.opened is None:
                return UNKNOWN, "the opening time isn't recorded"
            now, start, end = f"{trade.opened:%H:%M}", params["start"], params["end"]
            inside = start <= now <= end if start < end else now >= start or now <= end
            if not inside:
                return BROKEN, f"Opened {now} UTC, allowed {start} to {end}"
        case "days":
            if trade.day is None:
                return UNKNOWN, "the date isn't recorded"
            if trade.day.weekday() not in params["days"]:
                return BROKEN, f"{DAY_NAMES[trade.day.weekday()]} isn't one of your days"
        case "hold":
            if not planning:
                if trade.opened is None or trade.closed is None:
                    return UNKNOWN, "the times aren't recorded"
                minutes = (trade.closed - trade.opened).total_seconds() / 60
                if minutes > limit:
                    return BROKEN, f"Held {minutes:.0f} minutes, limit {limit}"
        case "custom":
            answer = trade.answers.get(plain(params["text"]))
            if answer is None:
                return UNKNOWN, "you weren't asked or didn't answer"
            if not answer:
                return BROKEN, "You said you didn't follow it"
    return None


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _trade_count(rule: Rule, trades: list[Facts]) -> list[tuple]:
    weekly, limit = rule.metric == "trades_week", rule.params["limit"]
    groups, found = defaultdict(list), []
    for trade in trades:
        if trade.day is None:
            found.append((trade, UNKNOWN, "the date isn't recorded"))
        else:
            groups[_monday(trade.day) if weekly else trade.day].append(trade)
    period = "week" if weekly else "day"
    for group in groups.values():
        ordered = sorted(group, key=lambda trade: trade.order)
        for number, trade in enumerate(ordered[limit:], limit + 1):
            found.append((trade, BROKEN, f"Trade {number} that {period}, limit {limit}"))
    return found


def _loss_count(rule: Rule, trades: list[Facts]) -> list[tuple]:
    """Trades opened after enough losses had already closed that day."""
    in_row, limit = rule.metric == "losses_row", rule.params["limit"]
    found = []
    by_day = defaultdict(list)
    for trade in trades:
        if trade.status == journals.STATUS_CLOSED and trade.closed_day:
            by_day[trade.closed_day].append(trade)
    for trade in trades:
        others = [other for other in by_day[trade.day] if other is not trade]
        losses = sum(1 for other in others if other.net is not None and other.net < 0)
        if losses < limit:
            continue
        if trade.opened is None:
            found.append((trade, UNKNOWN, "the opening time isn't recorded"))
            continue
        untimed = [o for o in others if o.closed is None or o.net is None]
        planning = trade.status == journals.STATUS_PLANNED  # every saved close came before now
        done = sorted(
            (
                o for o in others
                if o.closed and o.net is not None and (planning or o.closed <= trade.opened)
            ),
            key=lambda other: other.closed,
        )
        count = 0
        for other in done:
            if other.net < 0:
                count += 1
            elif in_row:
                count = 0
        if untimed and (in_row or count < limit):
            found.append((trade, UNKNOWN, "other trades that day have no closing time"))
        elif count >= limit:
            row = " in a row" if in_row else ""
            noun = "loss" if count == 1 else "losses"
            found.append((trade, BROKEN, f"Opened after {count} {noun}{row}, limit {limit}"))
    return found


def _cooldown(rule: Rule, trades: list[Facts]) -> list[tuple]:
    minutes, found = rule.params["limit"], []
    losses = [
        trade for trade in trades
        if trade.status == journals.STATUS_CLOSED and trade.net is not None and trade.net < 0
    ]
    for trade in trades:
        others = [loss for loss in losses if loss is not trade]
        if trade.opened is None:
            if any(loss.closed_day == trade.day for loss in others):
                found.append((trade, UNKNOWN, "the opening time isn't recorded"))
            continue
        waits = [
            (trade.opened - loss.closed).total_seconds() / 60
            for loss in others
            if loss.closed and loss.closed <= trade.opened
        ]
        if waits and min(waits) < minutes:
            detail = f"Opened {min(waits):.0f} minutes after a loss, wait is {minutes}"
            found.append((trade, BROKEN, detail))
        elif any(loss.closed is None and loss.day == trade.day for loss in others):
            found.append((trade, UNKNOWN, "a loss that day has no closing time"))
    return found


def _loss_total(rule: Rule, trades: list[Facts], planning: Facts | None) -> list[tuple]:
    """A day or week that lost more than the limit, and trades opened once it had."""
    weekly = rule.metric == "loss_week"
    period = "week" if weekly else "day"

    def key(day: date) -> date:
        return _monday(day) if weekly else day

    closed, found = defaultdict(list), {}
    for trade in trades:
        if trade.status != journals.STATUS_CLOSED:
            continue
        if trade.closed_day is None or trade.net is None:
            found[trade] = UNKNOWN, "the date or result isn't recorded"
        else:
            closed[key(trade.closed_day)].append(trade)

    def limit_in(group: list[Facts], fallback: Facts) -> float | None:
        first = min(group, key=lambda trade: trade.order) if group else fallback
        if len({trade.currency for trade in group} | {first.currency}) > 1:
            return None  # amounts in different currencies can't be added
        return _limit(rule.params, first, None)

    for group in closed.values():
        limit = limit_in(group, group[0])
        last = max(group, key=lambda trade: trade.order)
        if limit is None:
            found[last] = UNKNOWN, "the balance or currency doesn't fit the limit"
        elif all(trade.closed for trade in group):
            running = 0
            for trade in sorted(group, key=lambda trade: trade.closed):
                previous, running = running, running + trade.net
                if running < -limit - _CENT <= previous:
                    shown = f"{_money(-running, trade)}, limit {_money(limit, trade)}"
                    found[trade] = BROKEN, f"Took the {period}'s loss to {shown}"
        else:
            total = sum(trade.net for trade in group)
            if total < -limit - _CENT:
                shown = f"{_money(-total, last)}, limit {_money(limit, last)}"
                found[last] = BROKEN, f"The {period} lost {shown}"
            elif sum(min(0, trade.net) for trade in group) < -limit - _CENT:
                found[last] = UNKNOWN, f"that {period}'s order isn't recorded"

    for trade in trades:
        if trade.opened is None or (trade in found and found[trade][0] == BROKEN):
            continue
        group = closed[key(trade.opened.date())]
        others = [other for other in group if other is not trade]
        limit = limit_in(group, trade)
        if limit is None:
            if trade is planning:
                found[trade] = UNKNOWN, "the balance or currency doesn't fit the limit"
            continue
        if trade is planning:
            # Everything saved closed before now, with or without a recorded time.
            realised = sum(other.net for other in others)
        else:
            realised = sum(o.net for o in others if o.closed and o.closed <= trade.opened)
        if realised <= -limit + 1e-9:
            found[trade] = BROKEN, f"The {period} had already lost {_money(-realised, trade)}"
        elif trade is planning and trade.risk is not None:
            open_risk = sum(
                other.risk or 0 for other in trades if other.status == journals.STATUS_PLANNED
            )
            if realised - open_risk < -limit - _CENT:
                shown = f"{_money(open_risk - realised, trade)}, limit {_money(limit, trade)}"
                found[trade] = BROKEN, f"If stopped, the {period}'s loss could reach {shown}"
    return [(trade, *result) for trade, result in found.items()]


def evaluate(rule: Rule, trades: list[Facts], planning: Facts | None = None) -> list[Finding]:
    """Return what one rule says about one account's trades: breaks and what it can't check."""
    if rule.metric not in METRICS:
        return []
    trades = [trade for trade in trades if _matches(rule, trade)]
    match rule.metric:
        case "trades_day" | "trades_week":
            raw = _trade_count(rule, trades)
        case "losses_day" | "losses_row":
            raw = _loss_count(rule, trades)
        case "cooldown":
            raw = _cooldown(rule, trades)
        case "loss_day" | "loss_week":
            raw = _loss_total(rule, trades, planning)
        case _:
            checked = [planning] if planning else trades
            raw = [
                (trade, *result)
                for trade in checked
                if _matches(rule, trade) and (result := _one_trade(rule, trade))
            ]
    return [
        Finding(rule, trade, state, detail, _happened_before(trade, rule.set_at))
        for trade, state, detail in raw
        if planning is None or trade is planning
    ]


def closed_trades(records: list[dict]) -> list[Facts]:
    return [
        facts(record)
        for record in records
        if _part(record, "execution", "status") == journals.STATUS_CLOSED
    ]


def check_history(found: list[Rule], records: list[dict]) -> tuple[list[Facts], list[Finding]]:
    """Check every closed trade of one account against its rules."""
    trades = closed_trades(records)
    return trades, [finding for rule in found for finding in evaluate(rule, trades)]


def check_plan(found: list[Rule], records: list[dict], plan: dict, now: datetime) -> list[Finding]:
    """Check a plan being made now. Today's other open plans count as trades."""
    candidate = facts(plan, planning_at=now)
    earlier = closed_trades(records)
    for record in records:
        if _part(record, "execution", "status") == journals.STATUS_PLANNED:
            other = facts(record)
            if other.day == now.date():
                earlier.append(other)
    results = []
    for rule in found:
        if rule.metric not in METRICS or not METRICS[rule.metric].before_trade:
            continue
        trades = earlier
        if rule.metric in ("trades_day", "trades_week") and _matches(rule, candidate):
            # The new plan is always the latest, whatever times the saved trades have.
            weekly = rule.metric == "trades_week"
            period = _monday if weekly else (lambda day: day)
            count = 1 + sum(
                1 for trade in earlier
                if trade.day and _matches(rule, trade) and period(trade.day) == period(now.date())
            )
            if count > rule.params["limit"]:
                word = "week" if weekly else "day"
                detail = f"This would be trade {count} of the {word}, limit {rule.params['limit']}"
                results.append(Finding(rule, candidate, BROKEN, detail))
            continue
        results += evaluate(rule, [*trades, candidate], candidate)
    return results
