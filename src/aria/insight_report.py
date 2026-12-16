"""Insights in words and tables. Every figure and verdict comes from Python."""

from datetime import datetime, timezone

from aria import account_repository as accounts
from aria import analysis, insights, rules, strategy_groups
from aria import insight_questions as questions

MORE = (
    'More: ask "which account is best", "winning strategy", "best time of day", '
    '"best instrument", "how long do I hold", "what costs me most", or type /insights full.'
)
_FEW_SHOWN = 4


def _count(number: int, noun: str, plural: str | None = None) -> str:
    return f"{number} {noun if number == 1 else plural or noun + 's'}"


def _name(account: dict) -> str:
    return accounts.display_name(account)


def _money(value: float) -> str:
    return f"{0 if abs(value) < 0.005 else value:+,.2f}"


def _result(value: float | None, measure: str) -> str:
    if value is None:
        return "n/a"
    value = 0 if abs(value) < 0.005 else value
    if measure == insights.BY_R:
        return f"{value:+.2f}R"
    return f"{value:+.2f}%" if measure == insights.BY_PERCENT else f"{value:+,.2f}"


def _often(chance: float) -> str:
    if chance < 0.01:
        return "less than 1% of the time"
    if chance > 0.9:
        return "over 90% of the time"
    return f"about {chance * 100:.0f}% of the time"


def _minutes(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value / 60:.1f} h" if value >= 120 else f"{value:g} min"


def _short(text: str, width: int) -> str:
    return text if len(text) <= width else f"{text[: width - 1]}…"


def _why_negative(group: insights.Group) -> str:
    blown, capped = group.swung
    return (
        f"{group.label}: negative only because "
        f"{_count(blown, 'loss', 'losses')} went past the risk limit. "
        f"Stopped at the limit, the average would be {_result(capped, group.measure)}."
    )


def _same_trades(account: dict, groups: list[insights.Group]) -> str:
    names = " and ".join(group.label for group in groups)
    count = sum(sample.account is account for sample in groups[0].samples)
    return (
        f"In {_name(account)}, {names} are the same {count} trades, "
        "so they can't be told apart."
    )


# Accounts


def _best_account(report: insights.Report) -> list[str]:
    traded = [score for score in report.scores if score.trades]
    if not report.ranked:
        if not traded:
            return ["No closed trades to compare in this period."]
        return [
            f"Can't rank yet. An account needs {insights.MIN_TRADES} closed trades, "
            "with stops or the balance recorded."
        ]
    ranked = report.scores[: report.ranked]
    best = ranked[0]
    by_r = report.ranked_by == insights.BY_R

    def main(score: insights.Score) -> str:
        if by_r:
            return f"{_result(score.r, insights.BY_R)} a trade"
        return f"{_result(score.percent_return, insights.BY_PERCENT)} return"

    losing = (best.r if by_r else best.percent_return) <= 0
    if len(report.scores) == 1:
        lead = f"{_name(best.account)}: {main(best)} over {_count(best.trades, 'trade')}."
    elif report.ranked == 1:
        lead = (
            f"{_name(best.account)} is the only one with enough trades to rank: "
            f"{main(best)} over {_count(best.trades, 'trade')}."
        )
    else:
        verdict = "is the least bad" if losing else "is doing best"
        lead = f"{_name(best.account)} {verdict}: {main(best)} over {_count(best.trades, 'trade')}."
    lines = [lead]
    if losing:
        lines.append("  It is still losing.")
    if report.ranked < 2:
        return lines

    also = []
    comparable = all(score.percent_return is not None for score in ranked)
    if comparable:
        if by_r and best.percent_return == max(score.percent_return for score in ranked):
            also.append(f"best return ({_result(best.percent_return, insights.BY_PERCENT)})")
        if best.fall == min(score.fall for score in ranked):
            also.append(f"smallest fall ({best.fall:.2f}%)")
    if also:
        lines.append(f"  It also has the {' and the '.join(also)}.")
    if comparable and by_r:
        top = max(ranked, key=lambda score: score.percent_return)
        if top.percent_return > best.percent_return:
            lines.append(
                f"  {_name(top.account)} has the higher return ({_result(top.percent_return, insights.BY_PERCENT)}), "
                "but less against the risk taken on each trade."
            )
    if not by_r:
        lines.append(
            f"  Ranked on return, as not every account has {insights.MIN_TRADES} trades with a stop."
        )
    second = ranked[1]
    lines.append(f"  Next is {_name(second.account)}, {main(second)}.")
    if (chance := report.lead_chance) is not None:
        if chance >= insights.UNLIKELY:
            lines.append(f"  Not proven: luck alone makes a gap that big {_often(chance)}.")
        elif min(best.trades, second.trades) < insights.SOLID_TRADES:
            lines.append(
                f"  Unlikely to be luck ({_often(chance)}), but there are still few trades."
            )
        else:
            lines.append(f"  The gap holds up: luck makes one that big {_often(chance)}.")
    if len(ranked) > 2:
        lines.append(f"  Last is {_name(ranked[-1].account)}, {main(ranked[-1])}.")
    if best.account["kind"] == "paper":
        if live := next((s for s in ranked if s.account["kind"] == "live"), None):
            lines.append(f"  Paper is practice. The best live account is {_name(live.account)}.")
    return lines


def _accounts(report: insights.Report) -> list[str]:
    lines = ["### Which account is doing best", *_best_account(report)]
    for number, score in enumerate(report.scores):
        place = f"{number + 1}. " if number < report.ranked else "-  "
        lines += ["", f"{place}{_name(score.account)}"]
        if not score.trades:
            lines.append("   No closed trades in this period.")
            continue
        wins = score.wins / score.trades
        lines.append(
            f"   {_count(score.trades, 'trade')}, {wins:.0%} wins, "
            f"{_money(score.total)} {score.account['account_currency']}"
        )
        if score.r is not None:
            lines.append(
                f"   {_result(score.r, insights.BY_R)} a trade, "
                f"from {score.r_trades} of {score.trades} with a stop"
            )
        if score.percent_return is not None:
            change = _result(score.percent_return, insights.BY_PERCENT)
            lines.append(f"   Return {change}, biggest fall {score.fall:.2f}%")
        if score.profit_factor is not None:
            lines.append(f"   Profit factor {score.profit_factor:.2f}")
    if any(score.trades for score in report.scores):
        lines += [
            "",
            "R is the result against the money risked, so a big and a small account compare "
            "fairly. Return is each result against the balance it was traded on, so deposits "
            "and withdrawals don't count.",
        ]
    return lines


# Strategy, time, instrument and time in a trade


def _winning_strategy(report: insights.Report, pool: insights.Pool) -> list[str]:
    kind = pool.kind.upper()
    groups = pool.groups[insights.STRATEGY]
    judged = pool.judged(insights.STRATEGY)
    if not groups:
        return [f"{kind}: can't tell, as no strategy is recorded."]
    crowded = len(groups) >= 6 and len(judged) < 2
    hint = '  Say "group my strategies" to make a short list you approve.'
    if not judged:
        lines = [
            f"{kind}: can't tell yet. {_count(len(groups), 'strategy', 'strategies')} over "
            f"{_count(len(pool.samples), 'trade')}, none with {insights.MIN_TRADES}."
        ]
        return lines + ([hint] if crowded else [])

    leader = judged[0]
    figure = f"{_result(leader.average, pool.measure)} a trade over {_count(leader.count, 'trade')}"
    where = ""
    if len(pool.accounts) > 1:
        owners = leader.owners
        where = f", only in {_name(owners[0])}" if len(owners) == 1 else f", in {len(owners)} accounts"
    if leader.average <= 0:
        lines = [f"{kind}: none is winning. The best, {leader.label}, averages {figure}{where}."]
    elif leader.solid and leader.higher:
        lines = [f"{kind}: {leader.label} is winning, and it holds up: {figure}{where}."]
        lines.append(f"  Luck alone makes a gap that big {_often(leader.chance)}.")
    elif leader.stands_out and leader.higher:
        lines = [f"{kind}: {leader.label} looks like a winner: {figure}{where}."]
        lines.append("  Unlikely to be luck, but there are too few trades to rely on it yet.")
    else:
        lines = [f"{kind}: {leader.label} leads, but isn't proven: {figure}{where}."]
        if leader.chance is not None:
            lines.append(
                f"  Counting everything checked, luck alone makes a gap that big {_often(leader.chance)}."
            )
        elif len(groups) == 1:
            lines.append("  It's the only strategy recorded, so there's nothing to compare it with.")
        else:
            lines.append(
                f"  There's nothing with {insights.MIN_TRADES} trades in the same account "
                "to compare it with."
            )
    if leader.rests_on_one:
        lines.append("  Without its best trade it wouldn't be making money.")
    for other in report.pools:
        if other is pool or leader.average <= 0:
            continue
        for group in other.groups[insights.STRATEGY]:
            if rules.plain(group.label) == rules.plain(leader.label):
                lines.append(
                    f"  On {other.kind.upper()}, {leader.label} averages "
                    f"{_result(group.average, other.measure)} over {_count(group.count, 'trade')}."
                )
    for group in judged:
        if group.swung:
            lines.append(f"  {_why_negative(group)}")
    return lines + ([hint] if crowded else [])


def _rows(pool: insights.Pool, dimension: str) -> list[str]:
    """One line a group, which still reads when a narrow chat wraps it. Tables don't."""

    def row(group: insights.Group, indent: str = "  ") -> str:
        money = "" if group.money is None else f", {_money(group.money)}"
        return (
            f"{indent}{_short(group.label, 32)}: {_result(group.average, pool.measure)} a trade "
            f"over {group.count}, {group.wins / group.count:.0%} won{money}"
        )

    judged = pool.judged(dimension)
    lines = [row(group) for group in judged]
    few = sorted(
        (group for group in pool.groups[dimension] if group not in judged),
        key=lambda group: (-group.count, group.label),
    )
    if few:
        lines.append(f"  Under {insights.MIN_TRADES} trades, too few to judge:")
        lines += [row(group, "   ") for group in few[:_FEW_SHOWN]]
        if len(few) > _FEW_SHOWN:
            lines.append(f"   and {len(few) - _FEW_SHOWN} more")
    return lines


def _verdict(pool: insights.Pool, dimension: str) -> str:
    kind = pool.kind.upper()
    closest = pool.nearest(dimension)
    if closest is None:
        groups = pool.groups[dimension]
        if len(groups) == 1 and not pool.unknown[dimension]:
            return f"{kind}: only {groups[0].label}, so there's nothing to compare."
        return (
            f"{kind}: can't judge yet. A comparison needs {insights.MIN_TRADES} trades "
            f"on each side in the same account."
        )
    if closest.stands_out:
        side = "better" if closest.higher else "worse"
        trust = "and it holds up" if closest.solid else "but there are few trades"
        return (
            f"{kind}: {closest.label} does {side} than the rest, {trust}. "
            f"Luck alone makes a gap that big {_often(closest.chance)}."
        )
    return (
        f"{kind}: no clear pattern. Luck alone makes the biggest gap here "
        f"{_often(closest.chance)}."
    )


def _compared(report: insights.Report, dimension: str, missing: str = "") -> list[str]:
    lines = []
    for pool in report.pools:
        lines += ["", _verdict(pool, dimension), *_rows(pool, dimension)]
        for group in pool.judged(dimension):
            if group.swung:
                lines.append(f"  {_why_negative(group)}")
        for account, groups in pool.twins:
            if any(group.dimension == dimension for group in groups):
                lines.append(f"  {_same_trades(account, groups)}")
        if missing and (unknown := pool.unknown[dimension]):
            lines.append(f"  {_count(unknown, 'trade')} without {missing} left out.")
    return lines


def _strategy(report: insights.Report) -> list[str]:
    lines = ["### Winning strategy so far"]
    for pool in report.pools:
        lines += ["", *_winning_strategy(report, pool), *_rows(pool, insights.STRATEGY)]
        for account, groups in pool.twins:
            if any(group.dimension == insights.STRATEGY for group in groups):
                lines.append(f"  {_same_trades(account, groups)}")
        if unknown := pool.unknown[insights.STRATEGY]:
            lines.append(f"  {_count(unknown, 'trade')} without a strategy left out.")
    if report.grouped:
        lines += ["", "Names are grouped as you approved. Journals and rules keep the exact names."]
    return lines


def _time(report: insights.Report) -> list[str]:
    lines = ["### Time of day, by the hour opened (UTC)"]
    lines += _compared(report, insights.HOUR, "an opening time")
    lines += ["", "### Day of the week", *_compared(report, insights.DAY)]
    return lines


def _instrument(report: insights.Report) -> list[str]:
    lines = ["### Instrument", *_compared(report, insights.INSTRUMENT)]
    traded = [{group.label for group in pool.groups[insights.INSTRUMENT]} for pool in report.pools]
    if len(traded) == 2 and all(traded) and not traded[0] & traded[1]:
        lines += [
            "",
            f"{', '.join(sorted(traded[0]))} is only traded live and "
            f"{', '.join(sorted(traded[1]))} only on paper, so the journals can't separate "
            "the instrument from the account.",
        ]
    return lines


def _holding(report: insights.Report) -> list[str]:
    lines = ["### How long positions are open", "Typical (median) time:"]
    for score in report.scores:
        winners, losers = score.winner_minutes, score.loser_minutes
        if not winners and not losers:
            continue
        won, lost = insights.median(winners), insights.median(losers)
        lines.append(
            f"  {_name(score.account)}: winners {_minutes(won)} ({len(winners)}), "
            f"losers {_minutes(lost)} ({len(losers)})"
        )
        if min(len(winners), len(losers)) >= 3 and lost > won:
            small = ", on few trades" if len(winners) + len(losers) < insights.SOLID_TRADES else ""
            lines.append(f"    It holds losers longer than winners{small}.")
    lines += _compared(report, insights.HOLD, "both times")
    lines += [
        "",
        "Time in a trade is partly caused by the result, as a stop can end a trade quickly, "
        "so holding longer isn't a strategy by itself.",
    ]
    return lines


# Patterns and habits


def _closest(pool: insights.Pool) -> list[str]:
    kind = pool.kind.upper()
    if found := pool.standing_out():
        lines, shown = [], set()
        for group in found:
            # With two groups, one doing better is the other doing worse.
            if len(pool.groups[group.dimension]) == 2:
                if group.dimension in shown:
                    continue
                shown.add(group.dimension)
            trust = "holds up" if group.solid else "few trades"
            side = "better" if group.higher else "worse"
            lines.append(
                f"{kind}: {group.label} does {side} than the rest ({trust}). "
                f"Luck makes a gap that big {_often(group.chance)}."
            )
            if group.dimension == insights.HOLD:
                lines.append("  Time in a trade can be the effect of the result, not its cause.")
        return lines
    if (closest := pool.nearest()) is None:
        return [f"{kind}: too few trades to check for patterns."]
    return [
        f"{kind}: none beyond luck, in {_count(pool.checked, 'check')}.",
        f"  The closest is {closest.label}, which luck alone matches {_often(closest.chance)}.",
    ]


def _patterns(report: insights.Report) -> list[str]:
    lines = ["### Patterns"]
    for pool in report.pools:
        lines += _closest(pool)
    misleading, same = [], []
    for pool in report.pools:
        for dimension in insights.DIMENSIONS:
            for group in pool.judged(dimension):
                if group.swung:
                    misleading.append(f"  {pool.kind.upper()}: {_why_negative(group)}")
        same += [f"  {_same_trades(account, groups)}" for account, groups in pool.twins]
    if misleading:
        lines += ["", "Looks like a pattern, but isn't:", *misleading]
    if same:
        lines += ["", "Can't be separated:", *same]
    lines += ["", "### Long or short", *_compared(report, insights.DIRECTION)]
    lines += [
        "",
        "A pattern needs luck to explain it less than 5% of the time, counting everything "
        "checked. It's a link in past trades, not proof of a cause.",
    ]
    return lines


def _biggest_cost(report: insights.Report) -> list[str]:
    costs = []
    for score in report.scores:
        if beyond := sum(sample.past_limit for sample in score.past_limit):
            costs.append((beyond, "limit", score))
        if score.over_plan and (extra := -sum(s.extra_size for s in score.over_plan)) > 0:
            costs.append((extra, "size", score))
    if not costs:
        return ["No losses past a limit and no costly oversizing recorded."]
    lines = []
    # Amounts in different currencies can't be compared, so each has its own.
    for currency in dict.fromkeys(score.account["account_currency"] for _, _, score in costs):
        cost, cause, score = max(
            (item for item in costs if item[2].account["account_currency"] == currency),
            key=lambda item: item[0],
        )
        name = _name(score.account)
        if cause == "size":
            count = _count(len(score.over_plan), "trade")
            lines.append(f"{name}: trading over the planned size on {count} cost {cost:,.2f} {currency}.")
            continue
        count = len(score.past_limit)
        lines.append(
            f"{name}: {_count(count, 'loss', 'losses')} went past the risk limit, "
            f"by {cost:,.2f} {currency} in all."
        )
        lines.append(
            f"  Had {'it' if count == 1 else 'they'} stopped at the limit, with everything else "
            f"the same, the total would be {_money(score.total + cost)} "
            f"instead of {_money(score.total)}."
        )
    return lines


def _habits(report: insights.Report) -> list[str]:
    lines = ["### What costs you", *_biggest_cost(report)]
    for score in report.scores:
        if not score.trades:
            continue
        currency = score.account["account_currency"]
        found = []
        if not (score.past_limit or score.over_plan or score.no_stop or score.broke):
            found.append("  Nothing costly recorded")
        if blown := score.past_limit:
            total = sum(sample.trade.net_pnl for sample in blown)
            beyond = sum(sample.past_limit for sample in blown)
            found.append(
                f"  Lost past the risk limit: {len(blown)}, {_money(total)} {currency}, "
                f"{beyond:,.2f} of it beyond the limit"
            )
        if over := score.over_plan:
            extra = sum(sample.extra_size for sample in over)
            found.append(
                f"  Over the planned size: {len(over)} of {score.trades}, "
                f"the extra size made {_money(extra)} {currency}"
            )
        if stopless := score.no_stop:
            total = sum(sample.trade.net_pnl for sample in stopless)
            found.append(
                f"  No stop recorded: {len(stopless)} of {score.trades}, {_money(total)} {currency}"
            )
        if score.broke:
            bad = [s.trade.net_pnl for s in score.samples if s.trade.trade_id in score.broke]
            found.append(f"  Broke your rules: {len(bad)}, {_money(sum(bad))} {currency}")
            found.append(
                f"  Kept them or can't tell: {score.trades - len(bad)}, "
                f"{_money(score.total - sum(bad))} {currency}"
            )
        elif score.unchecked:
            found.append(f"  Your rules couldn't be checked on {_count(score.unchecked, 'trade')}")
        lines += ["", _name(score.account), *found]
    lines += ["", "These overlap, so don't add them up."]
    return lines


def _overview(report: insights.Report) -> list[str]:
    lines = ["### Best account", *_best_account(report), "", "### Winning strategy"]
    for pool in report.pools:
        lines += _winning_strategy(report, pool)
    lines += ["", "### Patterns"]
    for pool in report.pools:
        lines += _closest(pool)
        # Times and instruments are the patterns most easily believed.
        for dimension in (insights.HOUR, insights.INSTRUMENT):
            for group in pool.judged(dimension):
                if group.swung:
                    lines.append(f"  {_why_negative(group)}")
        for account, groups in pool.twins:
            lines.append(f"  {_same_trades(account, groups)}")
    lines += ["", "### What costs most", *_biggest_cost(report)]
    for score in report.scores:
        winners, losers = score.winner_minutes, score.loser_minutes
        if min(len(winners), len(losers)) >= 3:
            won, lost = insights.median(winners), insights.median(losers)
            if lost > won:
                lines.append(
                    f"{_name(score.account)} also holds losers longer: "
                    f"{_minutes(lost)} against {_minutes(won)} for winners."
                )
    return lines


_SECTION = {
    questions.OVERVIEW: _overview,
    questions.ACCOUNTS: _accounts,
    questions.STRATEGY: _strategy,
    questions.TIME: _time,
    questions.INSTRUMENT: _instrument,
    questions.HOLDING: _holding,
    questions.PATTERNS: _patterns,
    questions.HABITS: _habits,
}


def as_text(
    report: insights.Report,
    topics: tuple[str, ...],
    *,
    problem: str | None = None,
    archived: int = 0,
) -> str:
    covered = [_name(score.account) for score in report.scores]
    scope = covered[0] if len(covered) == 1 else f"{len(covered)} accounts"
    lines = [f"### Insights: {scope}, {report.period.label}"]
    if report.pools:
        for topic in topics:
            lines += ["", *_SECTION[topic](report)]
    else:
        lines.append("No closed trades in this period.")
    lines.append("")
    uses_averages = set(topics) - {questions.ACCOUNTS, questions.HABITS}
    if uses_averages and any(pool.measure == insights.BY_PERCENT for pool in report.pools):
        lines.append("A % is the result against the balance, used where some trades have no stop.")
    if archived:
        lines.append(f"Not compared: {_count(archived, 'archived account')}.")
    if len(report.pools) > 1:
        lines.append("Paper and live are compared, never added together.")
    if report.outside:
        trades = _count(report.outside, "closed trade")
        lines.append(f"Not counted, as they have no account: {trades}.")
    if report.other_currencies:
        lines.append(f"Not counted, as in another currency: {_count(report.other_currencies, 'trade')}.")
    if report.problems:
        lines.append(f"Couldn't read {_count(report.problems, 'journal file')}.")
    if problem:
        lines.append(problem)
    if topics == (questions.OVERVIEW,) and report.pools:
        lines.append(MORE)
    lines.append("This describes past trades. It isn't advice.")
    return "\n".join(lines)


def for_request(request: questions.Request, *, now: datetime | None = None) -> str:
    """Read every account's journals and answer one request."""
    today = (now or datetime.now(timezone.utc)).date()
    period = request.when(today)
    found = accounts.list_accounts()
    if request.account_key:
        found = [account for account in found if account["account_key"] == request.account_key]
    elif request.kind:
        found = [account for account in found if account["kind"] == request.kind]
    if not found:
        raise accounts.AccountNotFoundError("There is no account to look at.")
    problem, saved = None, {}
    try:
        saved = strategy_groups.load()
    except strategy_groups.GroupsUnreadableError as error:
        problem = f"{error} Names aren't grouped."
    report = insights.build(
        analysis.load_journal_data(),
        found,
        period,
        rules.list_rules(),
        group_of=strategy_groups.grouping(saved),
        known_keys=accounts.known_keys(),
    )
    everyone = not (request.account_key or request.kind)
    archived = len(accounts.archived_accounts()) if everyone else 0
    return as_text(report, request.topics, problem=problem, archived=archived)


def answer(request: questions.Request) -> tuple[str | None, str]:
    """Return what to show and what to reply."""
    if request.error:
        return None, request.error
    if request.groups:
        action = {
            questions.SHOW_GROUPS: strategy_groups.show,
            questions.EDIT_GROUPS: strategy_groups.arrange,
            questions.CLEAR_GROUPS: strategy_groups.clear,
        }[request.groups]
        return None, action()
    return for_request(request), "Those are worked out by Python from the journals."
