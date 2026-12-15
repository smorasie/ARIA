"""Everything the user sees and answers about rules, in the app and in the terminal."""

import re
import sqlite3
from datetime import datetime, timezone

from aria import account_repository as accounts
from aria import analysis, console, prompts, rule_checks, rule_text, rules
from aria import instrument_repository as instruments
from aria import journal as journals

MAX_BROKEN_LISTED = 30
HELP = (
    "I check your rules when you plan, when you close, and over your past trades. "
    'Add one with "add a rule: max 3 trades a day", see them with "show my rules", or '
    "press F4. I can only check what you record: I can't see prices or your broker."
)


def _records(account: dict) -> list[dict]:
    return analysis.load_journal_data().for_account(account["account_key"]).records


def _known_names(records: list[dict]) -> tuple[list[str], list[str]]:
    """Return the instrument and strategy names ARIA already knows."""
    trades = [rule_checks.facts(record) for record in records]
    symbols = {row["symbol"] for row in instruments.list_instruments()}
    symbols |= {trade.symbol for trade in trades if trade.symbol}
    strategies = {trade.strategy for trade in trades if trade.strategy}
    for rule in rules.list_rules():
        if rule.metric == "strategy":
            strategies |= set(rule.params["values"])
    return sorted(symbols), sorted(strategies)


# Reports


def report(
    account: dict,
    period: analysis.Period = analysis.ALL_TIME,
    *,
    listed: int | None = MAX_BROKEN_LISTED,
) -> str:
    name = accounts.display_name(account)
    lines = [f"### Rules: {name}"]
    found = rules.list_rules(account)
    if not found:
        lines.append('None yet. Say "add a rule: max 3 trades a day", or press F4.')
        return "\n".join(lines)
    data = analysis.load_journal_data().for_account(account["account_key"])
    active = [rule for rule in found if rule.enabled]
    trades, findings = rule_checks.check_history(active, data.records)

    def in_period(trade) -> bool:
        if period is analysis.ALL_TIME:
            return True
        return trade.day is not None and period.contains(trade.day)

    trades = [trade for trade in trades if in_period(trade)]
    findings = [finding for finding in findings if in_period(finding.trade)]
    names = [account]
    known = _known_names(data.records)
    for rule in found:
        lines.append(f"#{rule.rule_id} {rule.text}")
        if not rule.enabled:
            lines.append(f"   paused | {rules.scope_text(rule.scope, names)}")
            continue
        own = [item for item in findings if item.rule is rule]
        broken = sum(item.state == rule_checks.BROKEN for item in own)
        unknown = sum(item.state == rule_checks.UNKNOWN for item in own)
        details = [rules.scope_text(rule.scope, names)]
        if rules.METRICS[rule.metric].before_trade:
            details.append("asks first" if rule.action == rules.ASK else "warns")
        else:
            details.append("checked at close")
        applicable = sum(rule_checks.applies(rule, trade) for trade in trades)
        if broken:
            details.append(f"broken {broken}")
        elif trades and not applicable:
            details.append("no trades it applies to")
        elif not unknown or unknown < applicable:
            # Never "no breaks" when none of them could be checked.
            details.append("no breaks found")
        if unknown:
            details.append(f"can't check {unknown}")
        lines.append(f"   {' | '.join(details)}")
        if rule.metric == "custom":
            if draft := _checkable(rule.params["text"], known):
                command = f"change rule {rule.rule_id} to {_in_words(draft, rule.params['text'])}"
                lines.append(f"   I can check this myself. Say: {command}")
    if not active:
        lines.append("Every rule is paused, so nothing is checked.")
        return "\n".join(lines)

    broken_by_trade: dict = {}
    for item in findings:
        if item.state == rule_checks.BROKEN:
            broken_by_trade.setdefault(item.trade, []).append(item)
    headline = f"{period.label}: {len(broken_by_trade)} of {len(trades)} closed trades broke a rule"
    unclear = {item.trade for item in findings if item.state == rule_checks.UNKNOWN}
    if unclear := len(unclear - set(broken_by_trade)):
        headline += f", {unclear} couldn't be fully checked"
    lines += ["", headline]
    ordered = sorted(broken_by_trade, key=lambda trade: trade.order, reverse=True)
    shown = ordered[:listed]
    for trade in shown:
        money = "" if trade.net is None else f"  {trade.net:+,.2f} {trade.currency or ''}"
        lines.append(f"{trade.trade_id}  {trade.symbol}{money}")
        for item in broken_by_trade[trade]:
            mark = "*" if item.before_rule else ""
            lines.append(f"  ✗ #{item.rule.rule_id} {item.detail}{mark}")
    if len(ordered) > len(shown):
        lines.append(f"and {len(ordered) - len(shown)} older. All of them: aria rules")
    if broken_by_trade:
        currency = account["account_currency"]
        counted = [t for t in trades if t.net is not None and t.currency == currency]
        bad = [trade.net for trade in counted if trade in broken_by_trade]
        rest = [trade.net for trade in counted if trade not in broken_by_trade]
        lines.append("")
        lines.append(f"Trades that broke a rule ({len(bad)}): {sum(bad):+,.2f} {currency}")
        lines.append(f"The other trades ({len(rest)}): {sum(rest):+,.2f} {currency}")
        if any(item.before_rule for items in broken_by_trade.values() for item in items):
            lines.append("* Happened before you set that rule.")
    if any(item.state == rule_checks.UNKNOWN for item in findings):
        lines.append("Can't check means the journal doesn't record what that rule needs.")
    lines.append("Days and times are UTC.")
    for problem in data.problems:
        lines.append(f"Could not read {problem}")
    return "\n".join(lines)


def _checkable(text: str, known: tuple[list[str], list[str]]) -> rule_text.Draft | None:
    """Return the rule ARIA could check itself in words the user kept as their own."""
    draft = rule_text.parse(text, *known)
    if draft:
        try:
            rules.clean_params(draft.metric, draft.params)
        except ValueError:
            return None
    return draft


def _in_words(draft: rule_text.Draft, original: str) -> str:
    """Return words that make that rule, without the user's typing slips where possible."""
    metric = rules.METRICS[draft.metric]
    if metric.limit == "count" and draft.metric != "hold" and len(draft.params) == 1:
        return re.sub(r"\d+", str(draft.params["limit"]), metric.example, count=1)
    return original


def show_report(account: dict, period: analysis.Period = analysis.ALL_TIME) -> None:
    console.show(f"\n{report(account, period)}\n")


# Creating and changing


def _positive(text: str) -> int | float:
    value = prompts.number(text.replace(",", ""))
    if value <= 0:
        raise ValueError("It must be above zero.")
    return value


def _ask_amount(metric: str, account: dict) -> dict:
    currency = account["account_currency"]
    units = rules.METRICS[metric].units
    labels = {
        "account": "The account's own risk limit" if metric != "margin" else "The account's margin cap",
        "pct": "A percent of the balance",
        "money": f"An amount in {currency}",
    }
    unit = units[prompts.choose("What is the limit?", [labels[unit] for unit in units])]
    if unit == "account":
        return {"unit": unit}

    def amount(text: str) -> dict:
        value = _positive(text.removesuffix("%").lstrip("£$€").strip())
        params = {"unit": unit, "limit": value}
        if unit == "money":
            params["currency"] = currency
        return rules.clean_params(metric, params)

    return prompts.ask_until_valid("Percent" if unit == "pct" else f"Amount in {currency}", amount)


def _ask_params(metric: str, account: dict, records: list[dict]) -> dict:
    kind = rules.METRICS[metric].limit

    def checked(build):
        return lambda text: rules.clean_params(metric, build(text))

    if kind == "amount":
        return _ask_amount(metric, account)
    if kind == "count":
        label = "How many minutes?" if metric in ("cooldown", "hold") else "The most allowed"
        if metric in ("losses_day", "losses_row"):
            label = "Stop after how many losses?"
        return prompts.ask_until_valid(label, checked(lambda text: {"limit": _positive(text)}))
    if kind == "ratio":
        return prompts.ask_until_valid(
            "Lowest reward to risk, such as 2", checked(lambda text: {"limit": _positive(text)})
        )
    if kind == "values":
        symbols, strategies = _known_names(records)
        seen = symbols if metric == "instrument" else strategies
        if seen:
            shorter = [name if len(name) <= 60 else f"{name[:59]}…" for name in seen]
            console.show("Seen so far: " + "; ".join(shorter))
        return prompts.ask_until_valid(
            "Which are allowed? Separate with commas",
            checked(lambda text: {"values": [part for part in text.split(",") if part.strip()]}),
        )
    if kind == "hours":
        def window(text: str) -> dict:
            times = re.findall(r"\d{1,2}:\d{2}", text)
            if len(times) != 2:
                raise ValueError("Give two times, such as 14:30-16:30.")
            return {"start": times[0], "end": times[1]}

        return prompts.ask_until_valid("Between which times, UTC?", checked(window))
    if kind == "days":
        return prompts.ask_until_valid(
            "Which days, such as Monday to Thursday?",
            checked(lambda text: {"days": rule_text.weekdays_in(text) or []}),
        )
    if kind == "text":
        return prompts.ask_until_valid("Your rule, in your words", checked(lambda text: {"text": text}))
    return {}


def _ask_filters(metric: str, records: list[dict]) -> dict:
    symbols, strategies = _known_names(records)
    found = {}

    def known_symbol(text: str) -> str:
        if rules.means_all(text):
            return ""
        for name in symbols:
            if rules.plain(name) == rules.plain(text):
                return name
        listed = ", ".join(symbols) or "none yet"
        raise ValueError(f'I don\'t know "{text}". I know: {listed}. Press Enter for all.')

    if metric != "instrument":
        if symbol := prompts.ask_with_default("Only for one instrument?", known_symbol, "all"):
            found["only_symbol"] = symbol
    while metric != "strategy":
        answer = prompts.ask_with_default("Only for one strategy?", str, "all")
        if rules.means_all(answer):
            break
        if any(rules.plain(name) == rules.plain(answer) for name in strategies) or prompts.confirm(
            f'No trade uses "{answer}" yet, so the rule won\'t apply until one does. Use it?',
            default=False,
        ):
            found["only_strategy"] = answer
            break
    return found


def _from_menu(records: list[dict]) -> tuple[rule_text.Draft, bool]:
    """Return the rule picked or typed at the menu, and whether it was picked."""
    keys = list(rules.METRICS)
    options = [f"{item.title}: {item.example}" for item in rules.METRICS.values()]
    known = _known_names(records)
    picked = prompts.choose(
        "What should the rule check? Pick a number, or type the rule.",
        options,
        other=lambda text: rule_text.parse(text, *known),
    )
    if isinstance(picked, int):
        return rule_text.Draft(keys[picked]), True
    return picked, False


def _draft(text: str, records: list[dict]) -> tuple[rule_text.Draft | None, bool]:
    """Return the rule, and whether it came from the menu."""
    words, scope = rule_text.take_scope(text.strip(" .:"))
    if not words:
        draft, from_menu = _from_menu(records)
        draft.scope = draft.scope or scope
        return draft, from_menu
    if draft := rule_text.parse(text, *_known_names(records)):
        return draft, False
    console.show(f'I can\'t check "{words}" by myself.')
    picked = prompts.choose(
        "What would you like?",
        [
            "Keep it in my words: ARIA asks me yes or no",
            "Build it from the list",
            "Cancel",
        ],
    )
    if picked == 2:
        return None, False
    if picked == 1:
        draft, from_menu = _from_menu(records)
        draft.scope = draft.scope or scope
        return draft, from_menu
    return rule_text.Draft("custom", {"text": words}, scope), False


def _ask_scope(account: dict, current: str | None = None) -> str:
    choices = [
        (account["account_key"], f"Only {accounts.display_name(account)}"),
        ("live", "Every LIVE account, including new ones"),
        ("paper", "Every PAPER account, including new ones"),
        ("all", "Every account, including new ones"),
    ]
    keys = [key for key, _ in choices]
    default = keys.index(current) if current in keys else 0
    picked = prompts.choose("Which accounts is it for?", [label for _, label in choices], default=default)
    return keys[picked]


def _ask_action(scope: str, current: str | None = None) -> str:
    default = current or (rules.ASK if rules.touches_live(scope) else rules.WARN)
    options = ["Just warn me", "Warn me, and ask before saving the plan"]
    return rules.ACTIONS[
        prompts.choose("If a plan breaks it?", options, default=rules.ACTIONS.index(default))
    ]


def _show_past(proposed: rules.Rule) -> None:
    data = analysis.load_journal_data()
    for account in accounts.list_accounts():
        if not proposed.covers(account):
            continue
        trades, findings = rule_checks.check_history(
            [proposed], data.for_account(account["account_key"]).records
        )
        broken = sum(item.state == rule_checks.BROKEN for item in findings)
        unknown = sum(item.state == rule_checks.UNKNOWN for item in findings)
        extra = f", can't check {unknown}" if unknown else ""
        console.show(
            f"  {accounts.display_name(account)}: would flag {broken} of "
            f"{len(trades)} past trades{extra}"
        )


def add_rule(account: dict, text: str = "", *, replacing: rules.Rule | None = None) -> str:
    """Show the rule that was understood and save it once the user agrees."""
    records = _records(account)
    draft, from_menu = _draft(text, records)
    if draft is None:
        return "OK, no rule was saved."
    metric, filters = draft.metric, {}
    params = dict(draft.params)
    try:
        params = rules.clean_params(metric, params)
    except ValueError:
        filters = {key: value for key, value in params.items() if key.startswith("only_")}
        params = _ask_params(metric, account, records)
        if metric == "custom" and (better := _offer_to_check(params["text"], records)):
            metric, params = better.metric, dict(better.params)
            draft.scope = draft.scope or better.scope
    if from_menu:
        filters |= _ask_filters(metric, records)
    params = rules.clean_params(metric, params | filters)
    if params.get("unit") == "money" and params["currency"] != account["account_currency"]:
        raise ValueError(
            f"This account is in {account['account_currency']}, so give the limit in that or as a percent."
        )

    if draft.scope:
        scope = account["account_key"] if draft.scope == "this" else draft.scope
    elif replacing and not from_menu:
        scope = replacing.scope
    else:
        scope = _ask_scope(account, replacing.scope if replacing else None)
    if not rules.METRICS[metric].before_trade:
        action = rules.WARN
    elif replacing and not from_menu:
        action = replacing.action
    else:
        action = _ask_action(scope, replacing.action if replacing else None)

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    proposed = rules.Rule(0, scope, metric, params, action, True, now, now)
    console.show(f"\n### {f'Rule #{replacing.rule_id}, changed' if replacing else 'New rule'}")
    console.show(f"  {proposed.text}\n  For {rules.scope_text(scope)}")
    if rules.METRICS[metric].before_trade:
        console.show("  A break asks first" if action == rules.ASK else "  A break warns")
    else:
        console.show("  Checked when the trade closes")
    _show_past(proposed)
    live = rules.touches_live(scope) or bool(replacing and rules.touches_live(replacing.scope))
    if not prompts.confirm("Save this rule?", default=not live):
        return "OK, no rule was saved."
    accounts.validate_account(account["account_key"])
    saved = rules.save_rule(metric, params, scope, action, replacing=replacing)
    return f"Rule #{saved.rule_id} saved: {saved.text}."


def _offer_to_check(text: str, records: list[dict]) -> rule_text.Draft | None:
    draft = _checkable(text, _known_names(records))
    if draft is None:
        return None
    params = rules.clean_params(draft.metric, draft.params)
    console.show(
        f"I can check that myself: {rules.describe(draft.metric, params)}. "
        "In your words, I could only ask you yes or no."
    )
    return draft if prompts.confirm("Shall I check it myself?", default=True) else None


def change_rule(account: dict, rule_id: int, text: str = "") -> str:
    rule = rules.get_rule(rule_id, account)
    if text:
        return add_rule(account, text, replacing=rule)
    console.show(f"Rule #{rule_id}: {rule.text}, for {rules.scope_text(rule.scope)}")
    first = "The words" if rule.metric == "custom" else "The limit"
    options = [first, "Which accounts", "What a break does", "All of it", "Nothing"]
    records = _records(account)
    known = _known_names(records)
    picked = prompts.choose(
        "What do you want to change? Pick a number, or type the new rule.",
        options,
        other=lambda typed: typed if rule_text.parse(typed, *known) else None,
    )
    if not isinstance(picked, int):
        return add_rule(account, picked, replacing=rule)
    if picked == 4:
        return "OK, I left it as it was."
    if picked == 3:
        return add_rule(account, replacing=rule)
    params, scope, action = rule.params, rule.scope, rule.action
    if picked == 0:
        if rules.METRICS[rule.metric].limit == "none":
            return "That rule has no limit. Change all of it, or delete it."
        kept = {key: value for key, value in params.items() if key.startswith("only_")}
        asked = _ask_params(rule.metric, account, records)
        if rule.metric == "custom" and _offer_to_check(asked["text"], records):
            return add_rule(account, asked["text"], replacing=rule)
        params = rules.clean_params(rule.metric, asked | kept)
    elif picked == 1:
        scope = _ask_scope(account, scope)
    elif not rules.METRICS[rule.metric].before_trade:
        return "That rule is checked after the trade, so it can only warn."
    else:
        action = _ask_action(scope, action)
    console.show(f"  {rules.describe(rule.metric, params)}\n  For {rules.scope_text(scope)}")
    live = rules.touches_live(rule.scope) or rules.touches_live(scope)
    if not prompts.confirm("Save this change?", default=not live):
        return "OK, I left it as it was."
    accounts.validate_account(account["account_key"])
    rules.save_rule(rule.metric, params, scope, action, replacing=rule)
    return f"Rule #{rule_id} changed."


def pause_rule(account: dict, rule_id: int) -> str:
    rule = rules.get_rule(rule_id, account)
    if not rule.enabled:
        return f"Rule #{rule_id} is already paused."
    question = f"Pause rule #{rule_id} ({rule.text}) for {rules.scope_text(rule.scope)}?"
    if not prompts.confirm(question, default=False):
        return "OK, it stays on."
    rules.set_enabled(rule_id, False)
    return f"Rule #{rule_id} is paused. It isn't checked until you resume it."


def resume_rule(account: dict, rule_id: int) -> str:
    rule = rules.get_rule(rule_id, account)
    if rule.enabled:
        return f"Rule #{rule_id} is already on."
    rules.set_enabled(rule_id, True)
    return f"Rule #{rule_id} is on again: {rule.text}."


def delete_rule(account: dict, rule_id: int) -> str:
    rule = rules.get_rule(rule_id, account)
    question = f"Delete rule #{rule_id} ({rule.text}) for {rules.scope_text(rule.scope)}?"
    if not prompts.confirm(question, default=False):
        return "OK, I kept it."
    rules.delete_rule(rule_id)
    return f"Rule #{rule_id} deleted. Your journals are unchanged."


# Planning and closing


def plan_strategy(account: dict, said: str, proposed: str | None) -> str | None:
    """When rules depend on the strategy, it must come from the user, not the model."""
    found = rules.list_rules(account, active=True)
    names = set()
    for rule in found:
        if rule.metric == "strategy":
            names |= set(rule.params["values"])
        if only := rule.params.get("only_strategy"):
            names.add(only)
    if not names:
        return proposed
    words = f" {rules.plain(said)} "
    if proposed and f" {rules.plain(proposed)} " in words:
        return proposed
    named = [name for name in names if f" {rules.plain(name)} " in words]
    if len(named) == 1:
        return named[0]
    return prompts.ask_optional("Which strategy is this?")


def check_plan(
    account: dict, data: dict, strategy: str | None, *, saving: bool
) -> tuple[list[dict], list[int]]:
    """Warn about a plan. Return the user's answers and the rules that want a confirmation."""
    found = rules.list_rules(account, active=True)
    if not found:
        return [], []
    now = datetime.now(timezone.utc)
    plan = journals.build_planned_journal(data, now=now, strategy=strategy, account=account)
    candidate, answers = rule_checks.facts(plan), []
    if saving:
        for rule in found:
            if rule.metric != "custom" or not rule_checks.applies(rule, candidate):
                continue
            text = rule.params["text"]
            followed = prompts.ask_yes_no(f'Your rule #{rule.rule_id}: "{text}". Are you following it?')
            if followed is not None:
                answers.append({"rule": text, "followed": followed})
        plan["plan"]["rule_answers"] = answers
    else:
        # A what-if has no strategy or answers yet, so those aren't breaks.
        found = [
            rule for rule in found
            if rule.metric != "custom" and (strategy or rule.metric != "strategy")
        ]
    results = rule_checks.check_plan(found, _records(account), plan, now)
    broken = [item for item in results if item.state == rule_checks.BROKEN]
    if broken:
        lines = ["### Rule warning"]
        for item in broken:
            lines += [f"  ✗ #{item.rule.rule_id} {item.rule.text}", f"    {item.detail}"]
        console.show("\n".join(lines))
    for item in results:
        if item.state == rule_checks.UNKNOWN:
            console.show(f"  Rule #{item.rule.rule_id} couldn't be checked: {item.detail}.")
    return answers, [item.rule.rule_id for item in broken if item.rule.action == rules.ASK]


def confirm_break(broken: list[int], account: dict) -> bool:
    noun = "rule" if len(broken) == 1 else "rules"
    numbers = ", ".join(f"#{rule_id}" for rule_id in broken)
    return prompts.confirm(
        f"This breaks {noun} {numbers}. Create the journal in "
        f"{accounts.display_name(account)} anyway?",
        default=False,
    )


def ask_at_close(account: dict, journal: dict) -> list[dict]:
    trade, answers = rule_checks.facts(journal), []
    for rule in rules.list_rules(account, active=True):
        if rule.metric != "custom" or not rule_checks.applies(rule, trade):
            continue
        text = rule.params["text"]
        followed = prompts.ask_yes_no(f'Your rule #{rule.rule_id}: "{text}". Did you follow it?')
        if followed is not None:
            answers.append({"rule": text, "followed": followed})
    return answers


def show_after_close(account: dict, closed: dict) -> None:
    """The close is already saved, so a problem here only means it wasn't checked."""
    try:
        found = rules.list_rules(account, active=True)
        if not found:
            return
        _, findings = rule_checks.check_history(found, _records(account))
        own = [item for item in findings if item.trade.trade_id == closed["trade_id"]]
        broken = [item for item in own if item.state == rule_checks.BROKEN]
        unknown = [item for item in own if item.state == rule_checks.UNKNOWN]
        lines = []
        if broken:
            lines.append("### This trade broke your rules")
            for item in broken:
                lines += [f"  ✗ #{item.rule.rule_id} {item.rule.text}", f"    {item.detail}"]
        elif not unknown:
            lines.append("No rules broken.")
        for item in unknown:
            lines.append(f"  Rule #{item.rule.rule_id} couldn't be checked: {item.detail}.")
        console.show("\n".join(lines))
    except (ValueError, LookupError, RuntimeError, OSError, sqlite3.Error) as error:
        console.show(f"The trade is saved, but your rules weren't checked: {error}")


# What the user typed in chat

_POLITE = r"(?:(?:please|can you|could you|i want to|i'd like to|i would like to|let's|aria,?) )*"
_ADD = re.compile(
    rf"{_POLITE}(?:(?:add|create|make|set up|set|save|new)(?: (?:a|an|another|new|trading|me a))*"
    r" rules?\b|(?:new |add |my new )?rule ?:"
    r"|(?:i have|i've got|i got|here's|here is|i need|i want) (?:a |an |another )?(?:new )?rule\b)"
    r"\s*[:,-]?\s*(?:(?:that|to|of|where|saying|called|which says|is)\b\s*)?(.*)",
    re.IGNORECASE | re.DOTALL,
)
_CHANGE = re.compile(
    rf"{_POLITE}(change|edit|update|set|delete|remove|erase|pause|turn off|resume|unpause|turn on)"
    r"(?: the)? rule(?: number)? ?#?(\d{1,9})(?: ?(?:to|:) ?(.+?))?(?: please)?[.!?]?",
    re.IGNORECASE | re.DOTALL,
)
_SHOW = re.compile(
    rf"{_POLITE}(?:(?:show|list|check|see|view|display)(?: me)?|what are|what's|what is|which are)"
    r"?(?: ?(?:my|the|all|trading|current))* ?(?:rules|rule breaks|broken rules)"
    r"(?: do i have| are broken| i(?:'ve| have)? (?:broke|broken|set))?"
    r"(?: (?:for|on|in|across) (?:this account|all(?: my)? accounts|every account))?"
    r"(?: today| last week| last month| this month)?(?: please)?[.!?]?"
    r"|(?:did i|have i|am i|do i|has any|were any|tell me (?:if|whether) i(?:'ve| have|'m)?"
    r"|which (?:trades|of my)|(?:did|have) any)\b[^.!\n]*\b(?:break|broke|broken|breaking|follow"
    r"|following|followed|breaches)\b[^.!\n]*\brules?\b[^.!\n]*"
    r"|(?:which|what|any) (?:rules|rule)\b[^.!\n]*\b(?:break|broke|broken|breaking)\b[^.!\n]*"
    r"|(?:what|which) rules (?:do i have|are (?:on|set)|have i (?:got|set))[.!?]?"
    r"|/rules",
    re.IGNORECASE,
)
_HOW = re.compile(
    r"(?:how (?:do|does|can)(?: i (?:use|add|set|create|make|change|delete))?|explain"
    r"|can i (?:set|add|create|have))"
    r"(?: (?:my|the|trading|up|a|own))* rules?(?: work)?[.!?]?"
    r"|(?:delete|remove|change|edit|pause) (?:a |my |the |all (?:my )?)?rules?[.!?]?"
    r"|(?:can|could|will|would|do) you (?:track|watch|monitor|check|flag|notice|tell me|warn me|stop me)"
    r"\b[^.!\n]*\b(?:overtrad\w*|over-trad\w*|break\w*[^.!\n]*\brules?)\b[^.!\n]*",
    re.IGNORECASE,
)
# "Can you set rules for my trading?" names no rule.
_NO_RULE_NAMED = re.compile(
    r"(?:(?:for|on|in|to|around|about) )?(?:(?:my|me|our|the) ?)?"
    r"(?:trading|trades|myself|account)?(?: ?please)?[ .!?]*",
    re.IGNORECASE,
)
_STATED = re.compile(
    rf"{_POLITE}(?:(?:will|would) you )?(?:(?:warn|alert) me (?:if|when) i\b.+"
    r"|(?:don'?t|do not) let me .+|stop me from .+"
    r"|(?:keep|limit|restrict|cap|hold) (?:me|myself) (?:to|at) (?:.*\d"
    r"|.*\b(?:one|two|three|four|five|six|seven|eight|nine|ten)\b|my (?:risk|margin)\b).*)",
    re.IGNORECASE | re.DOTALL,
)


def is_rule_message(text: str) -> bool:
    text = " ".join(text.replace("’", "'").split())
    patterns = (_ADD, _CHANGE, _SHOW, _HOW, _STATED)
    return any(pattern.fullmatch(text) for pattern in patterns)


def _without_own_name(account: dict, text: str) -> str:
    """In its own chat, "for live US" and "for my paper account" mean this account."""
    label = re.escape(account["label"])
    kind = account["kind"]
    named = rf"(?:{kind}[ ·-]+)?{label}(?: account)?|(?:my |the )?{kind} account"
    return re.sub(rf" (?:on|for|in) (?:{named})(?=[.!?:,]?$|:)", " for this account", text, flags=re.I)


def answer(account: dict, text: str) -> str:
    """Handle a message about rules. The model is never involved."""
    text = " ".join(text.replace("’", "'").split())
    text = _without_own_name(account, text)
    if found := _CHANGE.fullmatch(text):
        verb, rule_id, words = found[1].lower(), int(found[2]), found[3] or ""
        if verb in ("change", "edit", "update", "set"):
            return change_rule(account, rule_id, words)
        if verb in ("delete", "remove", "erase"):
            return delete_rule(account, rule_id)
        if verb in ("pause", "turn off"):
            return pause_rule(account, rule_id)
        return resume_rule(account, rule_id)
    if _HOW.fullmatch(text):
        return HELP
    if found := _ADD.fullmatch(text):
        words, asking = found[1], text.endswith("?")
        if _NO_RULE_NAMED.fullmatch(words):
            return HELP if asking else add_rule(account)
        # A question is only a rule if it states one.
        if asking and rule_text.parse(words, *_known_names(_records(account))) is None:
            return HELP
        return add_rule(account, words)
    if _STATED.fullmatch(text):
        # "warn me if I break my rules" is what rules already do.
        if re.search(r"\bbreak\w* (?:a |my |the |any )?rules?\b", text, re.IGNORECASE):
            return HELP
        return add_rule(account, text)
    period = analysis.period_from_text(text)
    everyone = re.search(r"\b(?:all(?: my)? accounts|every account)\b", text, re.IGNORECASE)
    for shown in accounts.list_accounts() if everyone else [account]:
        show_report(shown, period)
    return "Those are checked by Python from your journals."
