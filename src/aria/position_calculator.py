"""Deterministic position sizing for forex and futures trades.

One currency convention is used throughout: ``quote_to_account_rate`` is units of
the ACCOUNT currency per 1 unit of the instrument's QUOTE currency. A USD quote on
a GBP account -> ~0.79 (GBP per USD). It is 1 when the two currencies match.

Futures callers pass the rate. Forex can work it out itself, from the pair's price
or from the rates the user saved in ``aria.exchange_rates``.
"""

import math
from decimal import ROUND_FLOOR, Decimal

from aria import exchange_rates as rates
from aria.currencies import iso_currency, parse_pair

# Tolerance used when checking that a price is on the tick grid and when
# flooring sizes, so float noise (e.g. 2.9999999999) does not lose a contract.
_EPSILON = 1e-9

LOT_UNITS = 100_000
DEFAULT_MAX_MARGIN_FRACTION = 0.5
# Pairs quoted in these move in pips of 0.01, not 0.0001.
_TWO_DECIMAL_QUOTES = frozenset({"JPY", "HUF"})
# FCA retail limits: 30:1 between these currencies, 20:1 for other pairs.
_MAJOR_CURRENCIES = frozenset({"USD", "EUR", "JPY", "GBP", "CAD", "CHF"})
# How far two saved rates may disagree with the pair's price before it is refused.
_RATE_TOLERANCE = 0.05


def _is_number(value) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
    )


def _require_positive(name: str, value) -> None:
    if not _is_number(value) or value <= 0:
        raise ValueError(f"{name} must be a finite number greater than zero.")


def _require_non_negative(name: str, value) -> None:
    if not _is_number(value) or value < 0:
        raise ValueError(f"{name} must be a finite number of at least zero.")


def _floor(value: float) -> int:
    """Floor a non-negative quantity, tolerating float error just below an integer."""
    return math.floor(value + _EPSILON)


def _account_values(account: dict) -> tuple[float, float]:
    """Return validated (account_size, risk_fraction) from an account mapping.

    Accepts the database's ``risk_fraction`` key, or ``risk`` for older callers.
    """
    account_size = account.get("account_size")
    risk = account.get("risk_fraction", account.get("risk"))
    _require_positive("account_size", account_size)
    if not _is_number(risk) or not 0 < risk <= 1:
        raise ValueError("risk_fraction must be greater than 0 and at most 1.")
    return account_size, risk


def _direction_and_reward(entry, stop, target) -> tuple[str, float]:
    for name, value in (("entry", entry), ("stop", stop), ("target", target)):
        _require_positive(name, value)
    if entry > stop:
        direction, reward_distance = "long", target - entry
    elif entry < stop:
        direction, reward_distance = "short", entry - target
    else:
        raise ValueError("Stop cannot equal entry.")
    if reward_distance <= 0:
        raise ValueError("Target must be on the profitable side of entry.")
    return direction, reward_distance


def _decimal(value) -> Decimal:
    """Convert through the printed form, so 0.001 means exactly 0.001."""
    return Decimal(str(value))


def _floor_to_step(value: Decimal, step: Decimal) -> int | float:
    """Round down to a whole number of size steps."""
    # The small allowance absorbs a repeating decimal such as 1 / 3 * 3, and the float
    # error in a rate such as 1 / 1.259.
    steps = (value / step + Decimal("1e-9")).to_integral_value(rounding=ROUND_FLOOR)
    units = steps * step
    return int(units) if units == units.to_integral_value() else float(units)


def _fresh_rate(currency: str, home: str) -> float | None:
    record = rates.get_rate(currency, home)
    return record["home_per_unit"] if rates.is_fresh(record) else None


def _forex_rates(base, quote, home, entry, stop, target, supplied):
    """Return home currency per 1 quote unit at (entry, stop, target), and its source.

    When the home currency is in the pair, the pair's own prices give the rate, so
    nothing has to be asked. Otherwise a supplied rate is used, then a saved one.
    """
    if supplied is not None:
        _require_positive("quote_to_account_rate", supplied)
    if quote == home:
        if supplied is not None and not math.isclose(supplied, 1):
            raise ValueError(
                f"{quote} is the home currency, so quote_to_account_rate must be 1."
            )
        return (1.0, 1.0, 1.0), "home currency"
    if base == home:
        if supplied is not None and not math.isclose(
            supplied * entry, 1, rel_tol=_RATE_TOLERANCE
        ):
            raise ValueError(
                f"quote_to_account_rate {supplied:g} does not match the pair's price "
                f"{entry:g}. It should be {home} per 1 {quote}, about {1 / entry:g}."
            )
        return (1 / entry, 1 / stop, 1 / target), "pair price"

    base_rate = _fresh_rate(base, home)
    quote_rate, source = supplied, "supplied rate"
    if quote_rate is None:
        quote_rate, source = _fresh_rate(quote, home), f"saved {quote} rate"
    if quote_rate is None:
        if base_rate is None:
            raise ValueError(
                f"A current exchange rate is needed: {home} per 1 {quote} (or per "
                f"1 {base}). No rate under 12 hours old is saved."
            )
        quote_rate, source = base_rate / entry, f"saved {base} rate"
    elif base_rate is not None and not math.isclose(
        base_rate / quote_rate, entry, rel_tol=_RATE_TOLERANCE
    ):
        raise ValueError(
            f"The {base} and {quote} rates imply a price of "
            f"{base_rate / quote_rate:g}, not {entry:g}. Check the rates, which are "
            f"{home} per 1 unit."
        )
    return (quote_rate, quote_rate, quote_rate), source


def forex_entry(
    account: dict,
    entry,
    stop,
    target,
    pair,
    quote_to_account_rate=None,
    pip_size=None,
    leverage=None,
    unit_step=1,
    spread_pips=0,
    commission_per_lot_quote=0,
    max_margin_fraction=None,
):
    """Size a forex position in units of the base currency.

    ``pair`` is two ISO 4217 codes, such as ``GBPUSD``. Units are the lower of the
    risk limit and the margin budget (``account_size * max_margin_fraction``),
    rounded down to ``unit_step``. ``spread_pips`` and the round-turn commission per
    100,000 units count towards the risk and come off the reward.

    ``leverage`` defaults to the account's if it is above 1, otherwise to the FCA
    retail limit for the pair.
    """
    account_size, risk = _account_values(account)
    base, quote = parse_pair(pair)
    home = iso_currency(account.get("account_currency"))
    direction, reward_distance = _direction_and_reward(entry, stop, target)

    if leverage is None:
        leverage = account.get("leverage") or 1
        if leverage == 1:
            leverage = 30 if {base, quote} <= _MAJOR_CURRENCIES else 20
    _require_positive("leverage", leverage)
    if leverage < 1:
        raise ValueError("leverage must be at least 1 (1 means no leverage).")
    if max_margin_fraction is None:
        max_margin_fraction = (
            account.get("max_margin_fraction") or DEFAULT_MAX_MARGIN_FRACTION
        )
    if not _is_number(max_margin_fraction) or not 0 < max_margin_fraction <= 1:
        raise ValueError("max_margin_fraction must be greater than 0 and at most 1.")
    if pip_size is None:
        pip_size = 0.01 if quote in _TWO_DECIMAL_QUOTES else 0.0001
    _require_positive("pip_size", pip_size)
    _require_positive("unit_step", unit_step)
    _require_non_negative("spread_pips", spread_pips)
    _require_non_negative("commission_per_lot_quote", commission_per_lot_quote)

    (rate, stop_rate, target_rate), rate_source = _forex_rates(
        base, quote, home, entry, stop, target, quote_to_account_rate
    )

    stop_distance = abs(_decimal(entry) - _decimal(stop))
    reward_distance = abs(_decimal(target) - _decimal(entry))
    costs = _decimal(spread_pips) * _decimal(pip_size) + _decimal(
        commission_per_lot_quote
    ) / LOT_UNITS
    if reward_distance <= costs:
        raise ValueError("Target does not cover the spread and commission.")

    # All three are in home currency per 1 unit of the base currency.
    risk_per_unit = (stop_distance + costs) * _decimal(stop_rate)
    reward_per_unit = (reward_distance - costs) * _decimal(target_rate)
    margin_per_unit = _decimal(entry) * _decimal(rate) / _decimal(leverage)

    max_risk = _decimal(account_size) * _decimal(risk)
    margin_budget = _decimal(account_size) * _decimal(max_margin_fraction)
    step = _decimal(unit_step)
    by_risk = _floor_to_step(max_risk / risk_per_unit, step)
    by_margin = _floor_to_step(margin_budget / margin_per_unit, step)
    units = min(by_risk, by_margin)
    size = _decimal(units)

    warning = None
    if by_risk <= 0:
        warning = "The smallest size exceeds the configured risk limit."
    elif by_margin <= 0:
        warning = "The smallest size exceeds the configured margin budget."

    data = {
        "instrument": base + quote,
        "base_currency": base,
        "quote_currency": quote,
        "account_currency": home,
        "account_size": account_size,
        "risk_percent": risk * 100,
        "max_risk": round(float(max_risk), 2),
        "leverage": leverage,
        "entry": entry,
        "stop": stop,
        "target": target,
        "direction": direction,
        "pip_size": pip_size,
        "stop_pips": round(float(stop_distance / _decimal(pip_size)), 2),
        "target_pips": round(float(reward_distance / _decimal(pip_size)), 2),
        "spread_pips": spread_pips,
        "commission_per_lot_quote": commission_per_lot_quote,
        "quote_to_account_rate": rate,
        "rate_source": rate_source,
        "unit_step": unit_step,
        "risk_based_max_units": by_risk,
        "margin_based_max_units": by_margin,
        "position_size": units,
        "lots": float(size / LOT_UNITS),
        "limited_by_margin": by_margin < by_risk,
        "notional_account": round(float(size * _decimal(entry) * _decimal(rate)), 2),
        "max_margin_fraction": max_margin_fraction,
        "margin_budget": round(float(margin_budget), 2),
        "planned_margin": round(float(size * margin_per_unit), 2),
        "planned_risk": round(float(size * risk_per_unit), 2),
        "potential_reward": round(float(size * reward_per_unit), 2),
        "risk_reward_ratio": round(float(reward_per_unit / risk_per_unit), 2),
        "warning": warning,
    }
    summary = (
        f"### [{base + quote}] {base} / {quote}\n"
        f"### [ACCOUNT CURRENCY] {home}\n"
        f"### [ACCOUNT SIZE] {account_size:,.2f} | [ACCOUNT RISK] {risk * 100:g}%\n\n"
        f"### [TRADE CALCULATIONS]\n"
        f" | Direction: {direction}\n"
        f" | Entry | Stop | TP: {entry} | {stop} | {target}\n"
        f" | Stop | Target: {data['stop_pips']} | {data['target_pips']} pips\n"
        f" | Position size: {units:,} {base} ({data['lots']:g} lots)\n"
        + (f" | Exchange rate: {rate:.6g} {home} per {quote} ({rate_source})\n" if quote != home else "")
        +
        f" | Planned risk: {data['planned_risk']:.2f} {home}\n"
        f" | Planned margin: {data['planned_margin']:.2f} {home} at {leverage:g}:1\n"
        f" | Risk | Reward: {data['risk_reward_ratio']:.2f}R\n"
        f" | Limited by margin: {'yes' if data['limited_by_margin'] else 'no'}\n"
        f" | Warning: {warning or 'None'}"
    )
    return data, summary


def futures_entry(
    account: dict,
    entry,
    stop,
    target,
    contract_multiplier,
    tick_size,
    quote_currency,
    quote_to_account_rate,
    initial_margin_quote=None,
    commission_round_turn_quote=0,
    slippage_ticks=0,
    max_margin_fraction=0.5,
    instrument="CUSTOM",
    instrument_name="Custom futures instrument",
    exchange="Custom",
    initial_margin_account=None,
):
    """Calculate whole-contract futures sizing from caller-supplied specs.

    Risk per contract = (stop ticks + slippage ticks) * tick value + round-turn
    commission. Reward per contract = target ticks * tick value - commission
    (targets are assumed to fill as limit orders, without slippage). Contracts are
    the lower of the risk limit and the margin budget
    (``account_size * max_margin_fraction``), both in account currency.

    State the margin per contract as exactly one of ``initial_margin_quote`` or
    ``initial_margin_account``.
    """
    account_size, risk = _account_values(account)
    _require_positive("contract_multiplier", contract_multiplier)
    _require_positive("tick_size", tick_size)
    _require_positive("quote_to_account_rate", quote_to_account_rate)
    if (initial_margin_quote is None) == (initial_margin_account is None):
        raise ValueError(
            "Provide exactly one of initial_margin_quote or initial_margin_account."
        )
    if initial_margin_account is None:
        _require_positive("initial_margin_quote", initial_margin_quote)
        margin_per_contract_account = initial_margin_quote * quote_to_account_rate
    else:
        _require_positive("initial_margin_account", initial_margin_account)
        margin_per_contract_account = initial_margin_account
        initial_margin_quote = round(initial_margin_account / quote_to_account_rate, 4)
    _require_non_negative("commission_round_turn_quote", commission_round_turn_quote)
    _require_non_negative("slippage_ticks", slippage_ticks)
    if not _is_number(max_margin_fraction) or not 0 < max_margin_fraction <= 1:
        raise ValueError("max_margin_fraction must be greater than 0 and at most 1.")
    if not quote_currency:
        raise ValueError("quote_currency is required.")
    direction, reward_distance = _direction_and_reward(entry, stop, target)

    for label, price in (("entry", entry), ("stop", stop), ("target", target)):
        ticks = price / tick_size
        if not math.isclose(ticks, round(ticks), rel_tol=0, abs_tol=1e-7):
            raise ValueError(f"{label} must lie on the contract tick grid.")

    stop_distance = abs(entry - stop)
    stop_ticks = round(stop_distance / tick_size)
    reward_ticks = round(reward_distance / tick_size)
    commission = commission_round_turn_quote
    rate = quote_to_account_rate

    tick_value_quote = contract_multiplier * tick_size
    max_risk = account_size * risk
    risk_per_contract_quote = (stop_ticks + slippage_ticks) * tick_value_quote + commission
    reward_per_contract_quote = reward_ticks * tick_value_quote - commission
    risk_per_contract_account = risk_per_contract_quote * rate
    reward_per_contract_account = reward_per_contract_quote * rate
    if reward_per_contract_account <= 0:
        raise ValueError("Target does not cover the configured round-turn costs.")

    margin_budget = account_size * max_margin_fraction
    by_risk = _floor(max_risk / risk_per_contract_account)
    by_margin = _floor(margin_budget / margin_per_contract_account)
    contracts = min(by_risk, by_margin)

    warning = None
    if by_risk < 1:
        warning = "One contract exceeds the configured risk limit."
    elif by_margin < 1:
        warning = "One contract exceeds the configured margin budget."

    key = str(instrument).upper() if instrument else "CUSTOM"
    account_currency = account.get("account_currency")
    data = {
        "instrument": key,
        "instrument_name": instrument_name,
        "exchange": exchange,
        "quote_currency": quote_currency,
        "account_currency": account_currency,
        "account_size": account_size,
        "risk_percent": risk * 100,
        "max_risk": round(max_risk, 2),
        "entry": entry,
        "stop": stop,
        "target": target,
        "direction": direction,
        "contract_multiplier": contract_multiplier,
        "tick_size": tick_size,
        "tick_value_quote": tick_value_quote,
        "quote_to_account_rate": rate,
        "stop_distance_points": stop_distance,
        "stop_ticks": stop_ticks,
        "reward_distance_points": reward_distance,
        "reward_ticks": reward_ticks,
        "slippage_ticks": slippage_ticks,
        "commission_round_turn_quote": commission,
        "risk_per_contract_quote": round(risk_per_contract_quote, 6),
        "risk_per_contract_account": round(risk_per_contract_account, 2),
        "potential_reward_per_contract_quote": round(reward_per_contract_quote, 6),
        "potential_reward_per_contract_account": round(reward_per_contract_account, 2),
        "risk_based_max_contracts": by_risk,
        "initial_margin_quote": initial_margin_quote,
        "margin_per_contract_account": round(margin_per_contract_account, 2),
        "max_margin_fraction": max_margin_fraction,
        "margin_budget": round(margin_budget, 2),
        "margin_based_max_contracts": by_margin,
        "contracts": contracts,
        "can_trade_one_contract": contracts >= 1,
        "planned_risk": round(contracts * risk_per_contract_account, 2),
        "planned_reward": round(contracts * reward_per_contract_account, 2),
        "planned_margin": round(contracts * margin_per_contract_account, 2),
        "risk_reward_ratio": round(
            reward_per_contract_account / risk_per_contract_account, 2
        ),
        "warning": warning,
    }
    summary = (
        f"### [{key}] {instrument_name}\n"
        f"### [ACCOUNT CURRENCY] {account_currency}\n"
        f"### [ACCOUNT SIZE] {account_size:,.2f} | [ACCOUNT RISK] {risk * 100:g}%\n\n"
        f"### [TRADE CALCULATIONS]\n"
        f" | Direction: {direction}\n"
        f" | Entry | Stop | TP: {entry} | {stop} | {target}\n"
        f" | Stop | Target: {stop_ticks} | {reward_ticks} ticks\n"
        f" | Position size: {contracts} contract(s)\n"
        f" | Planned risk: {data['planned_risk']:.2f} {account_currency}\n"
        f" | Planned margin: {data['planned_margin']:.2f} {account_currency}\n"
        f" | Risk | Reward: {data['risk_reward_ratio']:.2f}R\n"
        f" | Warning: {warning or 'None'}"
    )
    return data, summary


def _margin_arguments(account: dict, instrument: dict, rate=None) -> dict:
    """Return the calculator's margin argument for a saved or custom instrument.

    An instrument is shared by accounts in different currencies, so a margin saved
    in another currency is converted. ``rate`` is home currency per 1 unit of the
    margin's currency; without it, a saved rate under 12 hours old is used.
    """
    margin = instrument.get("initial_margin")
    if margin is None:
        return {"initial_margin_quote": instrument.get("initial_margin_quote")}
    currency = instrument.get("initial_margin_currency")
    home = account.get("account_currency")
    if currency == home:
        return {"initial_margin_account": margin}
    if currency == instrument.get("quote_currency"):
        return {"initial_margin_quote": margin}
    if not currency or not home:
        raise ValueError("The margin's currency is unknown. Save the instrument's margin again.")
    if rate is None:
        rate = _fresh_rate(currency, home)
    if rate is None:
        raise ValueError(
            f"A current exchange rate is needed: {home} per 1 {currency}, to convert "
            "the margin. No rate under 12 hours old is saved."
        )
    _require_positive("margin_to_account_rate", rate)
    _require_positive("initial_margin", margin)
    return {"initial_margin_account": margin * rate}


def position_calculator(account: dict, instrument: dict, trade: dict):
    """Dispatch to the forex or futures calculator; returns ``(data, summary)``."""
    instrument_type = instrument.get("type", instrument.get("instrument_type"))
    name = instrument.get("instrument_name", instrument.get("name"))
    if instrument_type == "forex":
        pair = instrument.get("symbol")
        if instrument.get("base_currency") and instrument.get("quote_currency"):
            pair = instrument["base_currency"] + instrument["quote_currency"]
        return forex_entry(
            account,
            entry=trade.get("entry"),
            stop=trade.get("stop"),
            target=trade.get("target"),
            pair=pair,
            quote_to_account_rate=trade.get("quote_to_account_rate"),
            pip_size=instrument.get("pip_size"),
            leverage=trade.get("leverage"),
            unit_step=instrument.get("unit_step", 1),
            spread_pips=trade.get("spread_pips", 0),
            commission_per_lot_quote=instrument.get("commission_per_lot_quote", 0),
        )
    if instrument_type == "futures":
        return futures_entry(
            account,
            entry=trade.get("entry"),
            stop=trade.get("stop"),
            target=trade.get("target"),
            contract_multiplier=instrument.get("contract_multiplier"),
            tick_size=instrument.get("tick_size"),
            quote_currency=instrument.get("quote_currency"),
            quote_to_account_rate=trade.get("quote_to_account_rate"),
            commission_round_turn_quote=instrument.get("commission_round_turn_quote", 0),
            slippage_ticks=instrument.get("slippage_ticks", 0),
            # The cap belongs to the account. The instrument's is for bare calculator use.
            max_margin_fraction=account.get("max_margin_fraction")
            or instrument.get("max_margin_fraction", 0.5),
            instrument=instrument.get("symbol", "CUSTOM"),
            instrument_name=name or "Custom futures instrument",
            exchange=instrument.get("exchange") or "Custom",
            **_margin_arguments(account, instrument, trade.get("margin_to_account_rate")),
        )
    raise ValueError("instrument type must be 'forex' or 'futures'.")


if __name__ == "__main__":
    demo_account = {
        "account_size": 5000,
        "risk_fraction": 0.01,
        "leverage": 1,
        "account_currency": "GBP",
    }
    _, text = futures_entry(
        demo_account,
        entry=25100,
        stop=25118,
        target=25045,
        instrument="FDX",
        quote_currency="EUR",
        quote_to_account_rate=0.84,  # GBP per EUR; update before trade
        initial_margin_quote=915.9444,  # enter current broker margin
        commission_round_turn_quote=1.5,  # enter your actual costs
        slippage_ticks=2,
        contract_multiplier=1,
        tick_size=1,
    )
    print(text)
