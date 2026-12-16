"""What the journals of every account say together, worked out by Python.

Accounts are ranked by results against risk, not by money, which favours the biggest
account. Paper and live trades are never put in one group. A pattern is only called one
when luck is an unlikely explanation.
"""

import math
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

from aria import analysis, dashboard, luck, rule_checks, rules
from aria.periods import Period

MIN_TRADES = analysis.MIN_GROUP_TRADES
SOLID_TRADES = 15  # on each side, before a difference is said to hold up
UNLIKELY = 0.05

BY_R, BY_PERCENT, BY_MONEY = "R", "%", "money"
STRATEGY, HOUR, DAY, INSTRUMENT, DIRECTION, HOLD = (
    "strategy", "hour", "day", "instrument", "direction", "hold",
)
DIMENSIONS = (STRATEGY, HOUR, DAY, INSTRUMENT, DIRECTION, HOLD)
KINDS = ("live", "paper")  # the order they are shown in
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_HOLDS = ((10, "Under 10 min"), (20, "10 to 19 min"), (60, "20 to 59 min"))


@dataclass(frozen=True, eq=False)
class Sample:
    """One closed trade and the things it can be grouped by."""

    account: dict
    trade: analysis.Trade
    percent: float | None  # of the balance it was traded on
    minutes: float | None
    labels: dict[str, str | None]
    past_limit: float  # how much more than its limit it lost
    extra_size: float  # the part of its result that came from trading over the plan
    over_plan: bool
    no_stop: bool

    def result(self, measure: str) -> float | None:
        if measure == BY_R:
            return self.trade.r_multiple
        return self.percent if measure == BY_PERCENT else self.trade.net_pnl

    def at_limit(self, measure: str) -> float | None:
        """The result had a loss past the limit stopped at it."""
        value = self.result(measure)
        if value is None or not self.past_limit:
            return value
        return value * (1 - self.past_limit / -self.trade.net_pnl)


@dataclass
class Group:
    dimension: str
    label: str
    samples: list[Sample]
    measure: str
    chance: float | None = None
    higher: bool = False
    compared: tuple[int, int] = (0, 0)  # trades in it and against it, where comparable

    @property
    def count(self) -> int:
        return len(self.samples)

    @property
    def wins(self) -> int:
        return sum(sample.trade.net_pnl > 0 for sample in self.samples)

    @property
    def values(self) -> list[float]:
        found = (sample.result(self.measure) for sample in self.samples)
        return [value for value in found if value is not None]

    @property
    def average(self) -> float | None:
        values = self.values
        return math.fsum(values) / len(values) if values else None

    @property
    def money(self) -> float | None:
        if len({sample.trade.currency for sample in self.samples}) != 1:
            return None
        return math.fsum(sample.trade.net_pnl for sample in self.samples)

    @property
    def owners(self) -> list[dict]:
        seen = {sample.account["account_key"]: sample.account for sample in self.samples}
        return list(seen.values())

    @property
    def swung(self) -> tuple[int, float] | None:
        """If losses past the limit alone make it negative: how many, and the average at it.

        They are capped, not left out, as leaving out losses makes anything look good.
        """
        average = self.average
        blown = sum(sample.past_limit > 0 for sample in self.samples)
        if average is None or average >= 0 or not blown:
            return None
        found = (sample.at_limit(self.measure) for sample in self.samples)
        capped = [value for value in found if value is not None]
        if math.fsum(capped) <= 0:
            return None
        return blown, math.fsum(capped) / len(capped)

    @property
    def rests_on_one(self) -> bool:
        """Whether it only makes money because of its best trade."""
        values = self.values
        return len(values) > 1 and math.fsum(values) > 0 >= math.fsum(values) - max(values)

    @property
    def stands_out(self) -> bool:
        return self.chance is not None and self.chance < UNLIKELY

    @property
    def solid(self) -> bool:
        return self.stands_out and min(self.compared) >= SOLID_TRADES


@dataclass
class Pool:
    """Every trade of one kind of account: live or paper."""

    kind: str
    accounts: list[dict]
    samples: list[Sample]
    measure: str
    groups: dict[str, list[Group]] = field(default_factory=dict)
    unknown: dict[str, int] = field(default_factory=dict)
    checked: int = 0
    twins: list[tuple[dict, list[Group]]] = field(default_factory=list)

    def judged(self, dimension: str) -> list[Group]:
        """Groups with enough trades to talk about, best first."""
        return [group for group in self.groups[dimension] if len(group.values) >= MIN_TRADES]

    def standing_out(self) -> list[Group]:
        found = [group for groups in self.groups.values() for group in groups if group.stands_out]
        return sorted(found, key=lambda group: group.chance)

    def nearest(self, dimension: str | None = None) -> Group | None:
        """The check least likely to be luck."""
        chosen = [dimension] if dimension else DIMENSIONS
        tested = [group for name in chosen for group in self.groups[name] if group.chance is not None]
        return min(tested, key=lambda group: group.chance, default=None)


@dataclass
class Score:
    account: dict
    samples: list[Sample]
    trades: int
    wins: int
    total: float
    r: float | None
    r_trades: int
    percent_return: float | None
    fall: float | None  # the biggest fall, in percent
    profit_factor: float | None
    winner_minutes: list[float]
    loser_minutes: list[float]
    rules_on: int
    broke: set[str]
    unchecked: int

    @property
    def key(self) -> str:
        return self.account["account_key"]

    @property
    def past_limit(self) -> list[Sample]:
        return [sample for sample in self.samples if sample.past_limit > 0]

    @property
    def over_plan(self) -> list[Sample]:
        return [sample for sample in self.samples if sample.over_plan]

    @property
    def no_stop(self) -> list[Sample]:
        return [sample for sample in self.samples if sample.no_stop]


@dataclass
class Report:
    period: Period
    scores: list[Score]  # best first, then those with too few trades to rank
    ranked: int
    ranked_by: str | None
    lead_chance: float | None  # that the gap between the top two is luck
    pools: list[Pool]
    outside: int  # closed trades in the period with no account
    other_currencies: int
    grouped: bool
    problems: int


def _symbol_names(records: list[dict]) -> dict[str, str]:
    """Count a contract month with its instrument, such as FDXSZ2026 with FDX."""
    named = defaultdict(set)
    for record in records:
        instrument = record.get("instrument") or {}
        symbol, name = instrument.get("symbol"), instrument.get("name")
        if isinstance(symbol, str) and isinstance(name, str) and name.strip():
            named[rules.plain(name)].add(symbol.upper())
    same = {}
    for symbols in named.values():
        shortest = min(symbols, key=lambda symbol: (len(symbol), symbol))
        for symbol in symbols:
            # Only a month and year may follow, so MNQ is never counted as MN.
            dated = re.fullmatch(r".*[FGHJKMNQUVXZ](?:\d{2}|\d{4})", symbol)
            if symbol != shortest and symbol.startswith(shortest) and dated:
                same[symbol] = shortest
    return same


def _built_in(metric: str, **params) -> rules.Rule:
    return rules.Rule(0, "all", metric, params, rules.WARN, True, "", "")


def _broken_ids(rule: rules.Rule, facts: list[rule_checks.Facts]) -> set[str]:
    return {
        item.trade.trade_id
        for item in rule_checks.evaluate(rule, facts)
        if item.state == rule_checks.BROKEN
    }


def _samples(
    account: dict,
    data: analysis.JournalData,
    period: Period,
    symbols: dict[str, str],
    group_of: Callable[[str], str],
) -> list[Sample]:
    own = data.for_account(account["account_key"])
    facts = rule_checks.closed_trades(own.records)
    by_id = {item.trade_id: item for item in facts}
    # The same definitions as the rules use, whether or not the user has those rules.
    blown = _broken_ids(_built_in("loss_trade", unit="account"), facts)
    oversized = _broken_ids(_built_in("size_plan"), facts)
    stopless = _broken_ids(_built_in("stop"), facts)
    found = []
    for trade in own.trades:
        if trade.currency != account["account_currency"] or not period.contains(trade.day):
            continue
        fact = by_id.get(trade.trade_id)
        if fact is None:
            continue
        percent = None
        if fact.balance and fact.balance > 0:
            percent = trade.net_pnl / fact.balance * 100
        minutes = None
        if trade.opened_at and trade.closed_at:
            minutes = (trade.closed_at - trade.opened_at).total_seconds() / 60
        hold = None
        if minutes is not None:
            hold = next((name for under, name in _HOLDS if minutes < under), "1 hour or more")
        strategy = None if trade.strategy == analysis.NO_STRATEGY else group_of(trade.strategy)
        symbol = trade.symbol.upper()
        direction = trade.direction.lower() if isinstance(trade.direction, str) else None
        labels = {
            STRATEGY: strategy,
            HOUR: f"{trade.opened_at.hour:02d}:00" if trade.opened_at else None,
            DAY: _DAYS[trade.day.weekday()],
            INSTRUMENT: symbols.get(symbol, symbol),
            DIRECTION: {"long": "Longs", "short": "Shorts"}.get(direction),
            HOLD: hold,
        }
        past_limit = extra = 0.0
        if trade.trade_id in blown:
            past_limit = -trade.net_pnl - fact.risk_limit
        if trade.trade_id in oversized:
            extra = trade.net_pnl * (fact.size - fact.planned_size) / fact.size
        found.append(
            Sample(
                account, trade, percent, minutes, labels, past_limit, extra,
                trade.trade_id in oversized, trade.trade_id in stopless,
            )
        )
    return sorted(
        found, key=lambda sample: (dashboard.placed_at(sample.trade, period), sample.trade.trade_id)
    )


def _score(
    account: dict,
    samples: list[Sample],
    data: analysis.JournalData,
    found_rules: list[rules.Rule],
) -> Score:
    nets = [sample.trade.net_pnl for sample in samples]
    r_values = [s.trade.r_multiple for s in samples if s.trade.r_multiple is not None]
    percent_return = fall = None
    if samples and all(sample.percent is not None for sample in samples):
        # Each result against the balance it was traded on, compounded, so money paid
        # in or out doesn't count as a gain or a loss.
        level = peak = 1.0
        fall = 0.0
        for sample in samples:
            level *= max(0.0, 1 + sample.percent / 100)
            peak = max(peak, level)
            fall = max(fall, (1 - level / peak) * 100)
        percent_return = (level - 1) * 100
    gains = math.fsum(net for net in nets if net > 0)
    losses = -math.fsum(net for net in nets if net < 0)

    active = [rule for rule in found_rules if rule.enabled and rule.covers(account)]
    broke, unclear = set(), set()
    if active and samples:
        ids = {sample.trade.trade_id for sample in samples}
        records = data.for_account(account["account_key"]).records
        for item in rule_checks.check_history(active, records)[1]:
            if item.trade.trade_id in ids:
                (broke if item.state == rule_checks.BROKEN else unclear).add(item.trade.trade_id)
    return Score(
        account=account,
        samples=samples,
        trades=len(samples),
        wins=sum(net > 0 for net in nets),
        total=math.fsum(nets),
        r=math.fsum(r_values) / len(r_values) if r_values else None,
        r_trades=len(r_values),
        percent_return=percent_return,
        fall=fall,
        profit_factor=gains / losses if losses else None,
        winner_minutes=[s.minutes for s in samples if s.minutes is not None and s.trade.net_pnl > 0],
        loser_minutes=[s.minutes for s in samples if s.minutes is not None and s.trade.net_pnl < 0],
        rules_on=len(active),
        broke=broke,
        unchecked=len(unclear - broke),
    )


def _rank(scores: list[Score]) -> tuple[list[Score], int, str | None, float | None]:
    ready = [score for score in scores if score.trades >= MIN_TRADES]
    by = None
    if ready and all(score.r_trades >= MIN_TRADES for score in ready):
        by = BY_R
        ready.sort(key=lambda score: -score.r)
    elif ready and all(score.percent_return is not None for score in ready):
        by = BY_PERCENT
        ready.sort(key=lambda score: -score.percent_return)
    else:
        ready = []
    rest = [score for score in scores if score not in ready]
    chance = None
    if by and len(ready) > 1:
        values, sides = [], []
        for side, score in enumerate(ready[:2]):
            for sample in score.samples:
                if (value := sample.result(by)) is not None:
                    values.append(value)
                    sides.append(side)
        everyone = tuple(range(len(values)))
        first = tuple(index for index, side in enumerate(sides) if side == 0)
        # Two accounts are compared directly, so they are shuffled together.
        [answer] = luck.test(values, ["both"] * len(values), [luck.Check(((first, everyone),))])
        chance = answer.chance
    return ready + rest, len(ready), by, chance


def _measure(samples: list[Sample]) -> str:
    if all(sample.trade.r_multiple is not None for sample in samples):
        return BY_R
    if all(sample.percent is not None for sample in samples):
        return BY_PERCENT
    if len({sample.trade.currency for sample in samples}) == 1:
        return BY_MONEY
    return BY_R


def _pool(kind: str, found: list[dict], samples: list[Sample]) -> Pool:
    measure = _measure(samples)
    pool = Pool(kind, found, samples, measure)
    usable = [sample for sample in samples if sample.result(measure) is not None]
    values = [sample.result(measure) for sample in usable]
    strata = [sample.account["account_key"] for sample in usable]

    checks: list[luck.Check] = []
    check_of: list[tuple[Group, int]] = []
    seen: dict[frozenset, int] = {}
    for dimension in DIMENSIONS:
        members: dict[str, list[Sample]] = defaultdict(list)
        spellings: dict[str, Counter] = defaultdict(Counter)
        for sample in samples:
            if label := sample.labels[dimension]:
                key = rules.plain(label) or label
                members[key].append(sample)
                spellings[key][label] += 1
        pool.unknown[dimension] = len(samples) - sum(map(len, members.values()))
        known = defaultdict(list)
        key_of = {}
        for index, sample in enumerate(usable):
            if label := sample.labels[dimension]:
                known[strata[index]].append(index)
                key_of[index] = rules.plain(label) or label
        groups = []
        for key, inside in members.items():
            group = Group(dimension, spellings[key].most_common(1)[0][0], inside, measure)
            groups.append(group)
            parts = []
            for everyone in known.values():
                mine = tuple(index for index in everyone if key_of[index] == key)
                # An account with only this group says nothing about it against the rest.
                if mine and len(mine) < len(everyone):
                    parts.append((mine, tuple(everyone)))
            within = sum(len(mine) for mine, _ in parts)
            against = sum(len(everyone) for _, everyone in parts) - within
            if within < MIN_TRADES or against < MIN_TRADES:
                continue
            group.compared = (within, against)
            signature = frozenset(parts)
            if signature not in seen:
                seen[signature] = len(checks)
                checks.append(luck.Check(tuple(parts)))
            check_of.append((group, seen[signature]))
        groups.sort(
            key=lambda group: (
                -(group.average if group.average is not None else -math.inf),
                -group.count,
                group.label,
            )
        )
        pool.groups[dimension] = groups

    answers = luck.test(values, strata, checks)
    for group, position in check_of:
        group.chance, group.higher = answers[position].chance, answers[position].higher
    # Two groups splitting the same trades are one comparison, not two.
    pool.checked = len(
        {
            frozenset(
                frozenset((frozenset(mine), frozenset(set(everyone) - set(mine))))
                for mine, everyone in check.parts
            )
            for check in checks
        }
    )
    pool.twins = _twins(pool)
    return pool


def _twins(pool: Pool) -> list[tuple[dict, list[Group]]]:
    """Groups that are the same trades in an account, so can't be told apart."""
    found = []
    for account in pool.accounts:
        own = [s for s in pool.samples if s.account["account_key"] == account["account_key"]]
        same: dict[frozenset, list[Group]] = defaultdict(list)
        for groups in pool.groups.values():
            for group in groups:
                inside = frozenset(s.trade.trade_id for s in group.samples if s in own)
                if MIN_TRADES <= len(inside) < len(own):
                    same[inside].append(group)
        found += [(account, groups) for groups in same.values() if len(groups) > 1]
    return found


def _count_every_pool(pools: list[Pool]) -> None:
    """A report with live and paper has two chances of a fluke, so count both."""
    tested = sum(1 for pool in pools if pool.checked)
    if tested < 2:
        return
    for pool in pools:
        for groups in pool.groups.values():
            for group in groups:
                if group.chance is not None:
                    group.chance = 1 - (1 - group.chance) ** tested


def build(
    data: analysis.JournalData,
    found_accounts: list[dict],
    period: Period,
    found_rules: list[rules.Rule],
    *,
    group_of: Callable[[str], str] | None = None,
    known_keys: set[str] | None = None,
) -> Report:
    """Work out insights for these accounts. ``group_of`` gives a strategy's group."""
    symbols = _symbol_names(data.records)
    gathered, scores = {}, []
    for account in found_accounts:
        samples = _samples(account, data, period, symbols, group_of or (lambda name: name))
        gathered[account["account_key"]] = samples
        scores.append(_score(account, samples, data, found_rules))
    ordered, ranked, by, chance = _rank(scores)
    pools = []
    for kind in KINDS:
        of_kind = [account for account in found_accounts if account["kind"] == kind]
        samples = [sample for account in of_kind for sample in gathered[account["account_key"]]]
        if samples:
            pools.append(_pool(kind, of_kind, samples))
    _count_every_pool(pools)
    currencies = {account["account_key"]: account["account_currency"] for account in found_accounts}
    known = set(currencies) if known_keys is None else known_keys
    in_period = [trade for trade in data.trades if period.contains(trade.day)]
    return Report(
        period=period,
        scores=ordered,
        ranked=ranked,
        ranked_by=by,
        lead_chance=chance,
        pools=pools,
        outside=sum(trade.account_id not in known for trade in in_period),
        other_currencies=sum(
            trade.account_id in currencies and trade.currency != currencies[trade.account_id]
            for trade in in_period
        ),
        grouped=group_of is not None,
        problems=len(data.problems),
    )


def median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None
