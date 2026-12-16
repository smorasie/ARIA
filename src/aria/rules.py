"""Trading rules the user creates: what can be a rule, and how rules are saved.

A rule is a metric, its limit, the accounts it covers and what a break does. A rule never
blocks recording: at most it asks before a plan is saved.
"""

import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from aria import account_repository as accounts
from aria.local import database

WARN, ASK = "warn", "ask"
ACTIONS = (WARN, ASK)
MAX_TEXT = 160
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class RuleNotFoundError(LookupError):
    """Raised when no rule has that number."""


@dataclass(frozen=True)
class Metric:
    title: str
    limit: str  # the kind of limit it takes
    example: str
    units: tuple[str, ...] = ()
    before_trade: bool = True  # whether it can be checked when planning


METRICS = {
    "trades_day": Metric("Trades per day", "count", "max 3 trades a day"),
    "trades_week": Metric("Trades per week", "count", "max 10 trades a week"),
    "losses_day": Metric("Losing trades per day", "count", "stop after 2 losses a day"),
    "losses_row": Metric("Losses in a row, in a day", "count", "stop after 2 losses in a row"),
    "cooldown": Metric("Break after a loss", "count", "wait 15 minutes after a loss"),
    "loss_day": Metric("Loss per day", "amount", "max daily loss 2%", ("pct", "money")),
    "loss_week": Metric("Loss per week", "amount", "max weekly loss 5%", ("pct", "money")),
    "risk": Metric(
        "Risk per trade", "amount", "stay within my risk limit", ("account", "pct", "money")
    ),
    "loss_trade": Metric(
        "Loss on one trade", "amount", "no loss bigger than my risk limit",
        ("account", "pct", "money"), before_trade=False,
    ),
    "margin": Metric("Margin used", "amount", "stay within my margin cap", ("account", "pct")),
    "contracts": Metric("Contracts per trade", "count", "max 5 contracts"),
    "size_plan": Metric("Size against the plan", "none", "stick to planned size", before_trade=False),
    "stop": Metric("A stop on every trade", "none", "always use a stop"),
    "min_rr": Metric("Minimum reward to risk", "ratio", "minimum 2R"),
    "strategy": Metric("Allowed strategies", "values", "only use strategies Pullback, Breakthrough"),
    "instrument": Metric("Allowed instruments", "values", "only trade instruments MES, FDX"),
    "hours": Metric("Trading hours (UTC)", "hours", "only trade between 14:30 and 16:30"),
    "days": Metric("Trading days", "days", "no trading on Fridays"),
    "hold": Metric(
        "Longest time in a trade", "count", "hold no longer than 30 minutes", before_trade=False
    ),
    "custom": Metric("My own rule (ARIA asks yes or no)", "text", "wait for the candle to close"),
}


def plain(text) -> str:
    """Return a name without case or punctuation, for comparing strategies."""
    return " ".join(re.sub(r"[\W_]+", " ", str(text or "").casefold()).split())


_NOT_A_FILTER = {
    "", "all", "any", "every", "everything", "none", "no", "n", "skip", "all of them",
    "all instruments", "any instrument", "every instrument",
    "all strategies", "any strategy", "every strategy",
}


def means_all(text) -> bool:
    """Whether an answer to "only for one instrument?" means there is no filter."""
    return plain(text) in _NOT_A_FILTER


def _text(value, name: str) -> str:
    cleaned = " ".join(value.split()) if isinstance(value, str) else ""
    if not cleaned or not cleaned.isprintable() or len(cleaned) > MAX_TEXT:
        raise ValueError(f"{name} must be 1 to {MAX_TEXT} characters.")
    return cleaned


def clean_params(metric: str, params: dict) -> dict:
    """Return a rule's settings, refusing anything that can't be checked."""
    if metric not in METRICS:
        raise ValueError("That isn't a kind of rule.")
    kind = METRICS[metric].limit
    clean: dict = {}
    if kind in ("count", "ratio", "amount"):
        unit = params.get("unit")
        if kind == "amount":
            if unit not in METRICS[metric].units:
                raise ValueError("Say whether the limit is a percent or an amount of money.")
            clean["unit"] = unit
        if unit != "account" or kind != "amount":
            limit = params.get("limit")
            if (
                isinstance(limit, bool)
                or not isinstance(limit, (int, float))
                or not math.isfinite(limit)
                or limit <= 0
            ):
                raise ValueError("The limit must be a number above zero.")
            if kind == "count":
                if limit != int(limit) or limit > 10_000:
                    raise ValueError("The limit must be a whole number, at most 10,000.")
                limit = int(limit)
            elif unit == "pct" and limit > 100:
                raise ValueError("A percent can't be over 100.")
            clean["limit"] = limit
            if kind == "amount" and unit == "money":
                currency = params.get("currency")
                if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
                    raise ValueError("A money limit needs a currency.")
                clean["currency"] = currency
    elif kind == "values":
        values = {}
        for value in params.get("values") or []:
            name = _text(value, "Each name")
            if not plain(name):
                raise ValueError("Each name needs letters or digits.")
            values.setdefault(plain(name), name.upper() if metric == "instrument" else name)
        if not values:
            raise ValueError("Name at least one.")
        clean["values"] = list(values.values())
    elif kind == "hours":
        for side in ("start", "end"):
            found = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(params.get(side) or ""))
            if not found:
                raise ValueError("Times must look like 14:30, from 00:00 to 23:59.")
            clean[side] = f"{int(found[1]):02d}:{found[2]}"
        if clean["start"] == clean["end"]:
            raise ValueError("The start and end can't be the same time.")
    elif kind == "days":
        days = sorted(set(params.get("days") or []))
        if not days or any(day not in range(7) for day in days) or len(days) == 7:
            raise ValueError("Name between one and six days.")
        clean["days"] = days
    elif kind == "text":
        clean["text"] = _text(params.get("text"), "The rule")
    for only in ("only_symbol", "only_strategy"):
        if not means_all(params.get(only)):
            value = _text(params[only], "The filter")
            if not plain(value):
                raise ValueError("The filter needs letters or digits.")
            clean[only] = value.upper() if only == "only_symbol" else value
    return clean


def limit_text(params: dict) -> str:
    if params["unit"] == "pct":
        return f"{params['limit']:g}% of balance"
    return f"{params['limit']:,.2f} {params['currency']}"


def describe(metric: str, params: dict) -> str:
    """Say exactly what a rule checks, in words."""
    limit = params.get("limit")
    own = params.get("unit") == "account"
    plural = "" if limit == 1 else "s"
    losses = "loss" if limit == 1 else "losses"
    match metric:
        case "trades_day":
            text = f"At most {limit} trade{plural} a day"
        case "trades_week":
            text = f"At most {limit} trade{plural} a week"
        case "losses_day":
            text = f"No new trade after {limit} {losses} in a day"
        case "losses_row":
            text = f"No new trade after {limit} {losses} in a row that day"
        case "cooldown":
            text = f"Wait {limit} minute{plural} after a loss"
        case "loss_day":
            text = f"Lose at most {limit_text(params)} in a day"
        case "loss_week":
            text = f"Lose at most {limit_text(params)} in a week"
        case "risk":
            text = "Risk no more than " + (
                "the account's risk limit" if own else f"{limit_text(params)} per trade"
            )
        case "loss_trade":
            text = "Lose no more on a trade than " + (
                "the account's risk limit" if own else limit_text(params)
            )
        case "margin":
            text = "Margin within " + ("the account's cap" if own else limit_text(params))
        case "contracts":
            text = f"At most {limit} contract{plural} per trade"
        case "size_plan":
            text = "No more contracts than planned"
        case "stop":
            text = "Every trade has a stop"
        case "min_rr":
            text = f"Reward at least {limit:g} times the risk"
        case "strategy":
            text = f"Only these strategies: {', '.join(params['values'])}"
        case "instrument":
            text = f"Only these instruments: {', '.join(params['values'])}"
        case "hours":
            text = f"Open trades only {params['start']} to {params['end']} UTC"
        case "days":
            off = [name for day, name in enumerate(DAY_NAMES) if day not in params["days"]]
            text = f"No trading on {off[0]}" if len(off) == 1 else f"Trade only on {', '.join(DAY_NAMES[day] for day in params['days'])}"
        case "hold":
            text = f"In a trade for at most {limit} minute{plural}"
        case _:
            text = f'"{params["text"]}"'
    if symbol := params.get("only_symbol"):
        text += f", on {symbol}"
    if strategy := params.get("only_strategy"):
        text += f", for {strategy}"
    return text


@dataclass(frozen=True)
class Rule:
    rule_id: int
    scope: str
    metric: str
    params: dict
    action: str
    enabled: bool
    created_at: str
    set_at: str

    def covers(self, account: dict) -> bool:
        return self.scope in ("all", account["kind"], account["account_key"])

    @property
    def text(self) -> str:
        return describe(self.metric, self.params)


def scope_text(scope: str, found: list[dict] | None = None) -> str:
    if scope == "all":
        return "every account"
    if scope in accounts.KINDS:
        return f"every {scope.upper()} account"
    if found is None:
        found = accounts.list_accounts() + accounts.archived_accounts()
    for account in found:
        if account["account_key"] == scope:
            return accounts.display_name(account)
    return "an account that no longer exists"


def touches_live(scope: str) -> bool:
    if scope in ("all", "live"):
        return True
    return any(
        account["account_key"] == scope and account["kind"] == "live"
        for account in accounts.list_accounts()
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _from_row(row) -> Rule:
    params = json.loads(row["params"])
    for only in ("only_symbol", "only_strategy"):
        # An "all" typed at that question was once saved as the name of an instrument.
        if only in params and means_all(params[only]):
            del params[only]
    return Rule(
        row["id"], row["scope"], row["metric"], params,
        row["action"], bool(row["enabled"]), row["created_at"], row["set_at"],
    )


def list_rules(account: dict | None = None, *, active: bool = False) -> list[Rule]:
    """Return every rule, or those covering one account; ``active`` leaves out paused ones."""
    with database.get_conn() as conn:
        found = [_from_row(row) for row in conn.execute("SELECT * FROM trading_rules ORDER BY id")]
    return [
        rule
        for rule in found
        if (account is None or rule.covers(account)) and (rule.enabled or not active)
    ]


def get_rule(rule_id: int, account: dict | None = None) -> Rule:
    for rule in list_rules(account):
        if rule.rule_id == rule_id:
            return rule
    where = f" for {accounts.display_name(account)}" if account else ""
    raise RuleNotFoundError(f"There is no rule #{rule_id}{where}.")


def save_rule(
    metric: str, params: dict, scope: str, action: str, *, replacing: Rule | None = None
) -> Rule:
    """Create a rule, or replace one the user changed, and return it."""
    params = clean_params(metric, params)
    if action not in ACTIONS:
        raise ValueError("A rule either warns or asks.")
    if scope not in ("all", *accounts.KINDS):
        accounts.validate_account(scope)  # refuses an unknown or archived account
    stored, now = json.dumps(params, sort_keys=True), _now()
    with database.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        same = conn.execute(
            "SELECT id FROM trading_rules WHERE metric = ? AND params = ? AND scope = ?",
            (metric, stored, scope),
        ).fetchone()
        if same and (replacing is None or same["id"] != replacing.rule_id):
            raise ValueError(f"Rule #{same['id']} already says that.")
        if replacing is None:
            rule_id = conn.execute(
                """INSERT INTO trading_rules (scope, metric, params, action, created_at, set_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (scope, metric, stored, action, now, now),
            ).lastrowid
        else:
            rule_id = replacing.rule_id
            unchanged = (replacing.metric, replacing.params, replacing.scope) == (
                metric, params, scope
            )
            changed = conn.execute(
                """UPDATE trading_rules SET scope = ?, metric = ?, params = ?, action = ?,
                   set_at = ? WHERE id = ?""",
                (scope, metric, stored, action, replacing.set_at if unchanged else now, rule_id),
            )
            if not changed.rowcount:
                raise RuleNotFoundError(f"Rule #{rule_id} no longer exists.")
    return get_rule(rule_id)


def set_enabled(rule_id: int, enabled: bool) -> None:
    with database.get_conn() as conn:
        changed = conn.execute(
            "UPDATE trading_rules SET enabled = ? WHERE id = ?", (int(enabled), rule_id)
        ).rowcount
    if not changed:
        raise RuleNotFoundError(f"Rule #{rule_id} no longer exists.")


def delete_rule(rule_id: int) -> None:
    with database.get_conn() as conn:
        changed = conn.execute("DELETE FROM trading_rules WHERE id = ?", (rule_id,)).rowcount
    if not changed:
        raise RuleNotFoundError(f"Rule #{rule_id} no longer exists.")
