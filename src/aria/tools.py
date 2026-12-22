"""Actions the chat model can request. Python does the work and checks the request.

The model is treated as an unreliable messenger:

* Numbers and times must appear in what the user actually typed.
* Exchange rates are asked for directly, so they never pass through the model.
* Results are printed by Python, so the user sees the real figures.
* Anything saved is shown to the user and confirmed first.
"""

import inspect
import json
import re
from pathlib import Path

from aria import account_repository as accounts
from aria import agents, analysis
from aria import console
from aria import exchange_rates as rates
from aria import forex
from aria import instrument_text
from aria import instrument_repository as instruments
from aria import journal as journals
from aria import prompts
from aria import rule_book, rule_checks, rules
from aria.paths import PROJECT_ROOT
from aria.position_calculator import position_calculator

_NUMBER_PATTERN = re.compile(r"\d[\d,]*(?:\.\d+)?|\.\d+")
_TIME_PATTERN = re.compile(r"\b\d{1,2}:\d{2}\b")
_OPENING_WORDS = re.compile(r"\b(?:got in|in at|opened|entry|entered|bought at|sold at)\b")
_STRATEGY_PATTERN = re.compile(
    r"(?:--strategy[\s:=]+|\bstrategy\s*[:=]\s*)([A-Za-z][\w-]*)", re.IGNORECASE
)
# Other names people and brokers use for a tool's fields.
_ARGUMENT_ALIASES = {
    "multiplier": "contract_multiplier",
    "margin_initial": "margin",
    "initial_margin": "margin",
}
DEFAULT_TRADES_LISTED = 10
MAX_TRADES_LISTED = 50


def _function(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


TOOL_SCHEMAS = [
    _function(
        "get_status",
        "Show this chat's account, saved instruments, exchange rates, plans waiting to be closed "
        "and how many trades are closed. For past trades, use list_trades.",
        {},
        [],
    ),
    _function(
        "plan_trade",
        "Calculate a position size for a futures symbol or a currency pair such as EURUSD. "
        "Unless what_if is true, also create a journal file. "
        "Exchange rates are handled automatically; never ask for them.",
        {
            "symbol": {"type": "string"},
            "entry": {"type": "number"},
            "stop": {"type": "number"},
            "target": {"type": "number"},
            "strategy": {"type": "string"},
            "spread_pips": {"type": "number", "description": "Forex only, if the user gave it."},
            "what_if": {
                "type": "boolean",
                "description": "True when the user only wants to see the numbers.",
            },
        },
        ["symbol", "entry", "stop", "target"],
    ),
    _function(
        "close_trade",
        "Record the result of a trade in its journal. Times are UTC HH:MM.",
        {
            "trade_id": {"type": "string", "description": "YYMMDD-HHMM or YYMMDD-HHMM.2, if known"},
            "opening_price": {"type": "number"},
            "closing_price": {"type": "number"},
            "contracts": {"type": "integer"},
            "opening_time": {"type": "string"},
            "closing_time": {"type": "string"},
            "realised_pnl": {
                "type": "number",
                "description": "Only if the user stated their platform's P&L.",
            },
            "notes": {
                "type": "array",
                "items": {"type": "string"},
                "description": "The user's final thoughts, copied word for word.",
            },
        },
        ["opening_price", "closing_price", "contracts", "opening_time", "closing_time"],
    ),
    _function(
        "list_trades",
        "List this chat's account's latest closed trades, newest first.",
        {
            "count": {
                "type": "integer",
                "description": "How many trades to list, if the user said. Default 10.",
            }
        },
        [],
    ),
    _function(
        "get_journal",
        "Read one trade's journal.",
        {"trade_id": {"type": "string", "description": "YYMMDD-HHMM"}},
        ["trade_id"],
    ),
    _function(
        "mark_not_taken",
        "Record that the user decided not to take a planned trade.",
        {
            "trade_id": {"type": "string", "description": "YYMMDD-HHMM, if known"},
            "reason": {"type": "string", "description": "The user's words, if they gave a reason."},
        },
        [],
    ),
    _function(
        "show_performance",
        "Show expectancy, win rate and which strategy and time work best, from the journals.",
        {
            "period": {
                "type": "string",
                "description": "The period in the user's words, such as last month or November.",
            }
        },
        [],
    ),
    _function(
        "set_exchange_rate",
        "Save an exchange rate the user stated: home currency per 1 unit of the currency.",
        {"currency": {"type": "string"}, "rate": {"type": "number"}},
        ["currency", "rate"],
    ),
    _function(
        "setup_account",
        "Update this chat's account: size, start balance, risk or home currency. "
        "Also the user's name.",
        {
            "user_name": {"type": "string"},
            "account_size": {"type": "number", "description": "The balance now."},
            "start_balance": {"type": "number", "description": "What the account started with."},
            "risk_percent": {"type": "number"},
            "home_currency": {"type": "string"},
        },
        [],
    ),
    _function(
        "save_instrument",
        "Save a futures contract. Margin is per contract in the user's home currency.",
        {
            "symbol": {"type": "string"},
            "name": {"type": "string"},
            "quote_currency": {"type": "string"},
            "contract_multiplier": {"type": "number"},
            "tick_size": {"type": "number"},
            "margin": {"type": "number"},
            "commission": {"type": "number"},
            "slippage_ticks": {"type": "integer"},
            "exchange": {"type": "string"},
        },
        [
            "symbol",
            "quote_currency",
            "contract_multiplier",
            "tick_size",
            "margin",
        ],
    ),
]


def _normalized_text(text: str) -> str:
    return " ".join(text.casefold().split())


def _shown_path(path: Path) -> Path:
    """Shorten a path inside the project; the full path wraps badly in a chat."""
    return path.relative_to(PROJECT_ROOT) if path.is_relative_to(PROJECT_ROOT) else path


class ToolRunner:
    """Run tool requests, checking them against what the user has said."""

    def __init__(self, account_id: str | None = None) -> None:
        # Set by the app or command line. No tool takes an account, so the model can't pick one.
        self.account_id = account_id
        self._user_text: list[str] = []
        self._user_numbers: set[float] = set()
        # Prices for the next plan. Emptied once a plan is saved or a trade is closed,
        # so a new plan cannot reuse the old trade's stop and target unnoticed.
        self._plan_numbers: set[float] = set()
        self._user_times: set[str] = set()
        self._strategy: str | None = None
        # A plan waiting for its instrument, and the details given for it so far.
        self.pending_plan: dict | None = None
        self.pending_instrument: dict | None = None

    def record_user_message(self, text: str) -> None:
        self._user_text.append(_normalized_text(text))
        if strategy := _STRATEGY_PATTERN.search(text):
            self._strategy = strategy[1]
        for match in _NUMBER_PATTERN.findall(text):
            self._user_numbers.add(float(match.replace(",", "")))
            self._plan_numbers.add(float(match.replace(",", "")))
        for match in _TIME_PATTERN.findall(text):
            hours, minutes = match.split(":")
            self._user_times.add(f"{int(hours):02d}:{minutes}")

    def account(self) -> dict | None:
        """Return the account this chat works on, and stay on it from then on."""
        account = accounts.retrieve_active_account(self.account_id)
        if account is not None:
            self.account_id = account["account_key"]
        return account

    def _required_account(self) -> dict:
        account = accounts.validate_account(self.account_id)
        self.account_id = account["account_key"]
        return account

    def forget_stated(self) -> None:
        """Forget stated figures, when the chat moves to another account."""
        self.restore_stated({})

    def stated(self) -> dict:
        """Return what the user has stated, in a form that can be saved with a chat."""
        return {
            "text": self._user_text,
            "numbers": sorted(self._user_numbers),
            "plan_numbers": sorted(self._plan_numbers),
            "times": sorted(self._user_times),
            "strategy": self._strategy,
            "pending_plan": self.pending_plan,
            "pending_instrument": self.pending_instrument,
        }

    def restore_stated(self, stated: dict) -> None:
        self._user_text = [str(text) for text in stated.get("text", [])]
        self._user_numbers = set(stated.get("numbers", []))
        self._plan_numbers = set(stated.get("plan_numbers", []))
        self._user_times = set(stated.get("times", []))
        self._strategy = stated.get("strategy")
        self.pending_plan = stated.get("pending_plan")
        self.pending_instrument = stated.get("pending_instrument")

    def _forget_plan(self) -> None:
        self._plan_numbers.clear()
        self._strategy = self.pending_plan = None

    def missing_instrument_fields(self) -> list[str]:
        given = self.pending_instrument or {}
        return [field for field in instrument_text.REQUIRED if field not in given]

    def _named_instrument(self, symbol) -> bool:
        """Whether this is a saved instrument or a symbol the user actually typed."""
        word = str(symbol or "").strip().casefold()
        if not word:
            return False
        if pair := forex.as_pair(word):
            # "eur/usd", "eur usd" and "eurusd" all name the pair.
            typed = [re.sub(r"\b([a-z]{3})[/ -]([a-z]{3})\b", r"\1\2", said) for said in self._user_text]
            return any(pair.casefold() in said for said in [*typed, *self._user_text])
        if word.upper() in [row["symbol"] for row in instruments.list_instruments()]:
            return True
        pattern = rf"(?<![\w-]){re.escape(word)}(?![\w-])"
        return word != "unknown" and any(re.search(pattern, said) for said in self._user_text)

    def resume_with_symbol(self, text: str) -> str | None:
        """Size the waiting plan when the reply to "which instrument?" is just a symbol."""
        plan = self.pending_plan
        word = text.strip().strip(".\"'")
        if not plan or plan["symbol"]:
            return None
        if pair := forex.as_pair(word):
            return self.run("plan_trade", {**plan, "symbol": pair})
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,7}", word):
            return None
        saved = [row["symbol"] for row in instruments.list_instruments()]
        if not (word.isupper() or word.upper() in saved):
            return None  # an ordinary word such as "thanks"
        return self.run("plan_trade", {**plan, "symbol": word.upper()})

    def add_instrument_details(self, details: dict) -> str | None:
        """Keep what the user gave. Save once complete, else return what is still needed."""
        if (self.pending_instrument or {}).get("symbol") != details["symbol"]:
            self.pending_instrument = {}
        self.pending_instrument = {**self.pending_instrument, **details}
        if self.missing_instrument_fields():
            return None
        return self.run("save_instrument", self.pending_instrument)

    def instrument_request(self, symbol: str) -> str:
        """Say exactly what is still needed for an instrument, and nothing else."""
        home = self._required_account()["account_currency"]
        needed = [
            instrument_text.REQUIRED[field] + (f" in {home}" if field == "margin" else "")
            for field in self.missing_instrument_fields()
        ]
        listed = " and ".join([", ".join(needed[:-1]), needed[-1]]) if len(needed) > 1 else needed[0]
        reply = f"For {symbol} I still need {listed}."
        saved = [row["symbol"] for row in instruments.list_instruments()]
        if saved and symbol not in saved:
            reply += f" (Already saved: {', '.join(saved)}.)"
        if plan := self.pending_plan:
            reply += (
                f" I've kept your plan (entry {plan['entry']:g}, stop {plan['stop']:g}, "
                f"target {plan['target']:g}), so don't send it again."
            )
        return reply

    def _stated_number(self, name: str, value):
        """Return a number the user stated; refuse anything the model made up."""
        try:
            number = prompts.number(str(value).replace(",", ""))
        except ValueError:
            raise ValueError(f"{name} must be a number.") from None
        if abs(number) not in self._user_numbers:
            raise ValueError(
                f"The user has not said {name} = {value}. Ask them for it; do not guess."
            )
        return number

    def _stated_plan_price(self, name: str, value):
        """Return a price stated for this plan, not one left over from an earlier trade."""
        number = self._stated_number(name, value)
        if abs(number) not in self._plan_numbers:
            raise ValueError(
                f"{name} = {value} belongs to an earlier trade. Ask the user for the "
                "price they want for this plan; do not reuse it."
            )
        return number

    def _optional_stated_number(self, name: str, value):
        return None if value is None else self._stated_number(name, value)

    def _stated_time(self, name: str, value: str, trade_date: str):
        text = str(value).strip()
        match = _TIME_PATTERN.fullmatch(text)
        normalized = None
        if match:
            hours, minutes = text.split(":")
            normalized = f"{int(hours):02d}:{minutes}"
        if normalized not in self._user_times:
            raise ValueError(
                f"The user has not said {name} = {value}. Ask them for it as HH:MM UTC."
            )
        return journals.parse_trade_time(normalized, trade_date)

    def _stated_notes(self, notes) -> list[str]:
        """Keep only the user's own words, so notes are never rewritten by the model."""
        cleaned = []
        everything = " ".join(self._user_text)
        for note in notes or []:
            text = str(note).strip().removeprefix("- ").strip()
            if text and _normalized_text(text) not in everything:
                raise ValueError(
                    f"Note is not in the user's own words: '{text}'. Copy it word for word."
                )
            if text:
                cleaned.append(text)
        return cleaned

    def run(self, name: str, arguments: dict | None) -> str:
        """Run a tool and return its result as JSON for the model."""
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return json.dumps({"error": f"Unknown tool: {name}"})
        # Extra details are ignored, never a reason to make the user type it all again.
        accepted = inspect.signature(handler).parameters
        arguments = {
            _ARGUMENT_ALIASES.get(key, key) if key not in accepted else key: value
            for key, value in (arguments or {}).items()
        }
        try:
            result = handler(**{k: v for k, v in arguments.items() if k in accepted})
        except TypeError as error:
            result = {"error": f"Bad request for {name}: {error}"}
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            result = {"error": str(error)}
        return json.dumps(result, ensure_ascii=False)

    def _tool_get_status(self) -> dict:
        account = self.account()
        home = account["account_currency"] if account else None
        key = account["account_key"] if account else None
        return {
            "account": account
            and {
                "account": accounts.display_name(account),
                "paper_or_live": account["kind"],
                "margin_cap_percent": account["max_margin_fraction"] * 100,
                "account_size": account["account_size"],
                "start_balance": account["start_balance"],
                "earned_or_lost_since_start": accounts.change_since_start(account),
                "risk_percent": account["risk_fraction"] * 100,
                "home_currency": home,
                "name": account["user_name"],
            },
            "instruments": [
                {"symbol": row["symbol"], "name": row["name"]}
                for row in instruments.list_instruments()
            ],
            "exchange_rates": [
                {
                    "currency": record["currency"],
                    "home_per_unit": record["home_per_unit"],
                    "current": rates.is_fresh(record),
                }
                for record in (rates.list_rates(home) if home else [])
            ],
            "trades_waiting_to_close": [
                {
                    "trade_id": journal["trade_id"],
                    "symbol": journal["instrument"]["symbol"],
                    "direction": journal["plan"].get("direction"),
                    "strategy": journal["plan"].get("strategy"),
                }
                for journal in (journals.planned_journals(key) if key else [])
            ],
            "live_positions": [
                {
                    "trade_id": journal["trade_id"],
                    "symbol": journal["instrument"]["symbol"],
                    "direction": journal["plan"].get("direction"),
                    "contracts": journal["execution"].get("quantity"),
                    "entry": journal["execution"].get("actual_entry"),
                }
                for journal in (journals.live_journals(key) if key else [])
            ],
            "closed_trades": (
                len(analysis.load_journal_data().for_account(key).trades) if key else 0
            ),
        }

    def _tool_plan_trade(
        self, entry, stop, target, symbol=None, strategy=None, what_if=False, spread_pips=0
    ) -> dict:
        entry = self._stated_plan_price("entry", entry)
        stop = self._stated_plan_price("stop", stop)
        target = self._stated_plan_price("target", target)
        account = prompts.remind_if_account_is_old(self._required_account())
        plan = {
            "entry": entry,
            "stop": stop,
            "target": target,
            "strategy": strategy or self._strategy,
            "what_if": what_if,
        }
        # A small model fills in "UNKNOWN" or similar when the user named nothing.
        if not self._named_instrument(symbol):
            self.pending_plan = {**plan, "symbol": None}
            question = (
                f"Which instrument is this for? I've kept your plan (entry {entry:g}, "
                f"stop {stop:g}, target {target:g}), so just send the symbol."
            )
            return {"error": "No instrument was named.", "needs_instrument": question}
        pair = forex.as_pair(symbol)
        try:
            instrument = None if pair else instruments.get_instrument(symbol)
        except instruments.InstrumentNotFoundError as error:
            saved = [row["symbol"] for row in instruments.list_instruments()]
            symbol = instruments.normalize_symbol(symbol)
            self.pending_plan = {**plan, "symbol": symbol}
            return {
                "error": str(error),
                "saved_instruments": saved,
                "needs_instrument": self.instrument_request(symbol),
            }
        if pair:
            spread = self._stated_number("spread_pips", spread_pips) if spread_pips else 0
            data, summary = forex.plan(account, pair, entry, stop, target, spread_pips=spread)
        else:
            if instrument["instrument_type"] != "futures":
                raise ValueError("Only futures and currency pairs can be planned.")
            rate = prompts.resolve_rate(
                instrument["quote_currency"], account["account_currency"]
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
        console.show(f"\n### {accounts.display_name(account)}\n{summary}\n")
        margin_warning = journals.margin_warning(account, data["planned_margin"])
        if margin_warning:
            console.show(margin_warning)

        result = {
            "shown_to_user": True,
            "direction": data["direction"],
            "contracts": data["contracts"],
            "warning": data["warning"],
            "journal": None,
        }
        self.pending_plan = None
        if data["contracts"] < 1:
            return result
        saving = what_if is not True
        said = self._user_text[-1] if self._user_text else ""
        strategy = strategy or self._strategy
        if self._strategy:
            said = f"{said} {self._strategy}"  # given earlier, with the plan
        if saving:
            strategy = rule_book.plan_strategy(account, said, strategy)
        elif strategy and rules.plain(strategy) not in rules.plain(said):
            strategy = None  # a what-if is only judged on a strategy the user named
        answers, asks = rule_book.check_plan(account, data, strategy, saving=saving)
        if not saving:
            return result
        if asks:
            agreed = rule_book.confirm_break(asks, account)
        else:
            agreed = prompts.confirm_for_account(
                f"Create the journal for this plan in {accounts.display_name(account)}?", account
            )
        if not agreed:
            result["declined"] = "The user chose not to create a journal."
            return result
        self._required_account()  # it may have been archived while the question waited
        path = journals.create_journal(
            data, strategy=strategy, account=account, rule_answers=answers
        )
        console.show(f"Journal created: {_shown_path(path)}")
        self._forget_plan()
        result["journal"] = path.name
        result["trade_id"] = journals.read_journal(path)["trade_id"]
        return result

    def _tool_close_trade(
        self,
        closing_price,
        opening_price=None,
        contracts=None,
        opening_time=None,
        closing_time=None,
        trade_id=None,
        realised_pnl=None,
        notes=None,
    ) -> dict:
        account = self._required_account()
        if not trade_id:
            # A live position is what "closed it" means; plans only when none is live.
            key = account["account_key"]
            waiting = journals.live_journals(key) or journals.planned_journals(key)
            if len(waiting) != 1:
                return {
                    "error": "Ask the user which trade to close.",
                    "trades_waiting_to_close": [j["trade_id"] for j in waiting],
                }
            trade_id = waiting[0]["trade_id"]
        journal = journals.load_journal(trade_id)
        journals.require_account(journal, account["account_key"])
        date = journal["metadata"]["date"]
        # Only what was said about this close counts. A model once used the stop price
        # from the plan as the closing price, and picked one of two positions itself.
        recent = " ".join(self._user_text[-3:])
        live_now = journals.live_journals(account["account_key"])
        symbol = journal["instrument"]["symbol"].casefold()
        same = [j for j in live_now if j["instrument"]["symbol"].casefold() == symbol]
        if len(live_now) > 1 and trade_id not in recent and not (len(same) == 1 and symbol in recent):
            listed = ", ".join(f"{j['trade_id']} ({j['instrument']['symbol']})" for j in live_now)
            question = f"Which position? {listed}. Say: close <trade ID>."
            return {"error": "No position was named.", "ask_user": question}
        # A number never said is refused below. One said earlier for something else is asked for.
        price = self._stated_number("closing_price", closing_price)
        if price not in {float(n.replace(",", "")) for n in _NUMBER_PATTERN.findall(recent)}:
            question = f"What price did you close {trade_id} at? Or say: close {trade_id}."
            return {"error": "No closing price was given for this close.", "ask_user": question}
        closing_price = self._stated_number("closing_price", closing_price)
        live = journal["execution"]["status"] == journals.STATUS_LIVE
        opened_at = journals.trade_times(journal)[0] if live else None
        day = f"{opened_at:%Y-%m-%d}" if opened_at else date
        if day != f"{journals.now():%Y-%m-%d}":
            question = (
                f"Trade {trade_id} is from {day}, so I need dates as well as times. "
                f"Say: close {trade_id}."
            )
            return {"error": "The trade is from another day.", "ask_user": question}
        # A live position's size and opening time are known, so they aren't asked for.
        # A single time in the message is the closing time, not the opening one.
        said = self._user_text[-1] if self._user_text else ""
        if live and (
            forex.is_forex(journal)
            or contracts is None
            or float(contracts) not in self._user_numbers
        ):
            contracts = journal["execution"]["quantity"]
        else:
            contracts = self._stated_number("contracts", contracts)
            # "0.5 lots" is a size in units for a currency pair.
            if forex.is_forex(journal) and re.search(r"\blots?\b", said):
                contracts = forex.parse_size(f"{contracts} lots")
        if opened_at is None or len(_TIME_PATTERN.findall(said)) > 1:
            opened_at = self._stated_time("opening_time", opening_time, day)
        closed_at = self._stated_time("closing_time", closing_time, day)
        recorded = journal["execution"].get("actual_entry") if live else None
        # A model fills in the opening price even when the user only gave the closing one.
        if recorded is not None and not _OPENING_WORDS.search(said):
            opening_price = recorded
        else:
            opening_price = self._stated_number("opening_price", opening_price)
        realised_pnl = self._optional_stated_number("realised_pnl", realised_pnl)
        if realised_pnl is not None and f"-{abs(realised_pnl):g}" in " ".join(
            self._user_text
        ):
            realised_pnl = -abs(realised_pnl)
        cleaned_notes = self._stated_notes(notes)

        currency = journal["instrument"]["account_currency"]
        console.show(
            f"\nClosing {trade_id} in {accounts.display_name(account)} ({journal['instrument']['symbol']} "
            f"{journal['plan']['direction']}):\n"
            f"  Opened {opened_at:%d %b %H:%M} UTC at {opening_price}\n"
            f"  Closed {closed_at:%d %b %H:%M} UTC at {closing_price}\n"
            f"  Size: {forex.size_text(journal, contracts)}"
        )
        if realised_pnl is not None:
            console.show(f"  Platform P&L: {realised_pnl:.2f} {currency}")
        for note in cleaned_notes:
            console.show(f"  - {note}")
        if not cleaned_notes:
            cleaned_notes = prompts.ask_bullets("Final thoughts")
        rate = None
        if realised_pnl is None:
            rate = forex.close_rate(journal, closing_price)
        review = prompts.ask_review()
        rule_answers = rule_book.ask_at_close(account, journal)
        if not prompts.confirm_for_account(
            f"Save this to the journal for {accounts.display_name(account)}?", account
        ):
            return {"declined": "The user chose not to save this. Ask what to change."}

        self._required_account()
        closed = journals.close_journal(
            trade_id,
            actual_entry=opening_price,
            exit_price=closing_price,
            quantity=contracts,
            opened_at=opened_at,
            closed_at=closed_at,
            trader_notes=cleaned_notes,
            **review,
            quote_to_account_rate=rate,
            realised_pnl=realised_pnl,
            rule_answers=rule_answers,
        )
        self._forget_plan()
        outcome = closed["result"]
        source = "from your platform" if realised_pnl is not None else "calculated, estimate"
        console.show(
            f"Trade closed: {outcome['outcome']} | net {outcome['net_pnl']:.2f} "
            f"{currency} ({source})"
        )
        rule_book.show_after_close(account, closed)
        prompts.offer_balance_update(account["account_key"], closed)
        agents.offer_after_close(closed)
        return {"shown_to_user": True, "trade_id": trade_id, "outcome": outcome["outcome"]}

    def _tool_mark_not_taken(self, trade_id=None, reason=None) -> dict:
        account = self._required_account()
        if not trade_id:
            planned = journals.planned_journals(account["account_key"])
            if len(planned) != 1:
                return {
                    "error": "Ask the user which trade they mean."
                    if planned
                    else "No planned trades are waiting.",
                    "trades_waiting_to_close": [j["trade_id"] for j in planned],
                }
            trade_id = planned[0]["trade_id"]
        journal = journals.load_journal(trade_id)
        journals.require_account(journal, account["account_key"])
        notes = self._stated_notes([reason] if reason else [])
        console.show(
            f"\nPlan {trade_id}: {journal['instrument']['symbol']} "
            f"{journal['plan']['direction']}, {journal['plan']['strategy'] or 'no strategy given'}"
        )
        if not prompts.confirm_for_account(
            f"Mark this plan as not taken in {accounts.display_name(account)}?", account
        ):
            return {"declined": "The user chose not to change it."}
        self._required_account()
        journals.mark_not_taken(trade_id, notes[0] if notes else None)
        console.show(f"Plan {trade_id} marked as not taken.")
        return {"shown_to_user": True, "not_taken": trade_id}

    def _tool_show_performance(self, period=None) -> dict:
        # The period comes from the user's latest message: a model added "last 30 days"
        # to "full analysis please", which silently left trades out.
        period = self._user_text[-1] if self._user_text else period
        account = self._required_account()
        report, count = analysis.build_report(
            analysis.load_journal_data().for_account(account["account_key"]),
            analysis.period_from_text(period),
            home_currency=account["account_currency"],
            account_name=accounts.display_name(account),
        )
        console.show(f"\n{report}\n")
        return {"shown_to_user": True, "report": True, "trades": count}

    def _tool_list_trades(self, count=None) -> dict:
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            count = DEFAULT_TRADES_LISTED
        account = self._required_account()
        data = analysis.load_journal_data().for_account(account["account_key"])
        latest = list(reversed(data.trades))[: min(count, MAX_TRADES_LISTED)]
        rows = []
        for trade in latest:
            rows.append(
                {
                    "trade_id": trade.trade_id,
                    "date": trade.day.isoformat(),
                    "symbol": trade.symbol,
                    "direction": trade.direction,
                    "strategy": trade.strategy,
                    "net_pnl": trade.net_pnl,
                    "currency": trade.currency,
                    "r_multiple": trade.r_multiple,
                }
            )
        broken: dict[str, set[int]] = {}
        if rows and (found := rules.list_rules(account, active=True)):
            for item in rule_checks.check_history(found, data.records)[1]:
                if item.state == rule_checks.BROKEN:
                    broken.setdefault(item.trade.trade_id, set()).add(item.rule.rule_id)
        if rows:
            lines = [
                f"{accounts.display_name(account)}: "
                f"latest {len(rows)} of {len(data.trades)} closed trades:"
            ]
            for row in rows:
                r = "" if row["r_multiple"] is None else f"  {row['r_multiple']:+.2f}R"
                numbers = sorted(broken.get(row["trade_id"], ()))
                flags = "  ✗ rule " + ", ".join(f"#{n}" for n in numbers) if numbers else ""
                lines.append(
                    f"  {row['trade_id']}  {row['symbol']}  {row['direction'] or '?':5}  "
                    f"{row['net_pnl']:+.2f} {row['currency']}{r}{flags}"
                )
            console.show("\n" + "\n".join(lines) + "\n")
        result = {"shown_to_user": True, "closed_trades": len(data.trades), "trades": rows}
        if data.problems:
            result["unreadable_journals"] = len(data.problems)
        return result

    def _tool_get_journal(self, trade_id) -> dict:
        journal = journals.load_journal(trade_id)
        journals.require_account(journal, self._required_account()["account_key"])
        return journal

    def _tool_set_exchange_rate(self, currency, rate) -> dict:
        rate = self._stated_number("rate", rate)
        account = self._required_account()
        saved = rates.save_rate(currency, account["account_currency"], rate)
        console.show(
            f"Saved 1 {saved['currency']} = {saved['home_per_unit']:g} "
            f"{saved['home_currency']}."
        )
        return {"saved": True}

    def _tool_setup_account(
        self,
        account_size=None,
        risk_percent=None,
        home_currency=None,
        user_name=None,
        start_balance=None,
    ) -> dict:
        size = self._optional_stated_number("account_size", account_size)
        risk = self._optional_stated_number("risk_percent", risk_percent)
        start = self._optional_stated_number("start_balance", start_balance)
        existing = self.account()
        if existing is None and (size is None or risk is None or not home_currency):
            return {
                "error": "A new account needs its size, risk percent and home currency. "
                "Ask the user for what is missing."
            }
        changes = {
            "Account size": size,
            "Start balance": start,
            "Risk per trade": None if risk is None else f"{risk}%",
            "Home currency": home_currency and str(home_currency).upper(),
            "Name": user_name,
        }
        console.show()
        if existing is not None:
            console.show(f"### {accounts.display_name(existing)}")
        for label, value in changes.items():
            if value is not None:
                console.show(f"  {label}: {value}")
        where = "" if existing is None else f" to {accounts.display_name(existing)}"
        if not prompts.confirm_for_account(f"Save this{where}?", existing):
            return {"declined": "The user chose not to save this."}
        fraction = None if risk is None else risk / 100
        if existing is None:
            # Python asks these, so the model can never decide that an account is paper.
            kind = prompts.ask_until_valid("Is it paper or live?", accounts.clean_kind)
            margin = prompts.ask_with_default(
                "Most of the account to use as margin, in percent",
                prompts.parse_percent,
                prompts.DEFAULT_MARGIN_PERCENT,
            )
            created = accounts.create_account(
                kind=kind,
                start_balance=size if start is None else start,
                max_margin_fraction=margin,
                account_size=size,
                risk_fraction=fraction,
                leverage=1,
                account_currency=home_currency,
                user_name=user_name,
            )
            self.account_id = created["account_key"]
        else:
            accounts.update_account(
                account_key=existing["account_key"],
                start_balance=start,
                account_size=size,
                risk_fraction=fraction,
                account_currency=home_currency,
                user_name=user_name,
            )
            # Stating the account size counts as confirming it for the weekly reminder.
            if size is not None:
                accounts.confirm_account(existing["account_key"])
        console.show("Account saved.")
        return {"saved": True}

    def _tool_save_instrument(
        self,
        symbol,
        quote_currency,
        contract_multiplier,
        tick_size,
        margin,
        name=None,
        commission=0,
        slippage_ticks=0,
        exchange=None,
    ) -> dict:
        account = self._required_account()
        contract_multiplier = self._stated_number("contract_multiplier", contract_multiplier)
        if pair := forex.as_pair(str(symbol)):
            note = f"{pair} is a currency pair, so there is nothing to save. Just plan the trade."
            return {"error": note, "ask_user": note}
        name = name or str(symbol).upper()
        tick_size = self._stated_number("tick_size", tick_size)
        margin = self._stated_number("margin", margin)
        if commission:
            commission = self._stated_number("commission", commission)
        if slippage_ticks:
            slippage_ticks = self._stated_number("slippage_ticks", slippage_ticks)
        home = account["account_currency"]
        console.show(
            f"\n{str(symbol).upper()}: {name}, priced in {str(quote_currency).upper()}\n"
            f"  Multiplier {contract_multiplier}, tick size {tick_size}\n"
            f"  Margin {margin} {home} per contract, commission {commission}, "
            f"slippage {slippage_ticks} ticks"
        )
        if not prompts.confirm_for_account("Save this instrument?", account):
            return {"declined": "The user chose not to save this."}
        saved = instruments.save_futures_instrument(
            symbol=symbol,
            name=name,
            quote_currency=quote_currency,
            contract_multiplier=contract_multiplier,
            tick_size=tick_size,
            initial_margin=margin,
            initial_margin_currency=home,
            commission_round_turn_quote=commission,
            slippage_ticks=slippage_ticks,
            exchange=exchange,
        )
        console.show(f"Saved {saved['symbol']}.")
        self.pending_instrument = None
        plan = self.pending_plan
        if not plan or plan["symbol"] not in (None, saved["symbol"]):
            return {"saved": True}
        # The plan was waiting for this instrument, so size it now.
        try:
            resumed = {**plan, "symbol": saved["symbol"]}
            return {**self._tool_plan_trade(**resumed), "saved": True}
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            return {"saved": True, "error": str(error)}
