"""Deterministic position sizing for forex and futures trades.

Currency conversion conventions (both are trade-time inputs, never stored):

* Forex ``quote_per_account``: units of the pair's QUOTE currency per 1 unit of
  the ACCOUNT currency. GBPJPY on a GBP account -> ~209 (JPY per GBP).
* Futures ``quote_to_account_rate``: units of the ACCOUNT currency per 1 unit of
  the contract's QUOTE currency. A USD contract on a GBP account -> ~0.79
  (GBP per USD). Use 1 when the contract and account currencies match.
"""

import math

# Tolerance used when checking that a price is on the tick grid and when
# flooring sizes, so float noise (e.g. 2.9999999999) does not lose a contract.
_EPSILON = 1e-9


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


def forex_entry(
    account: dict,
    entry,
    stop,
    target,
    quote_per_account,
    pip_size=0.0001,
    whole_units=True,
    leverage=None,
    instrument="CUSTOM",
    base_currency="BASE",
    quote_currency="QUOTE",
):
    """Size a forex position in units of the base currency.

    ``leverage`` defaults to the account's leverage (or 1 if absent). The position
    is capped so its notional value never exceeds ``account_size * leverage``.
    """
    account_size, risk = _account_values(account)
    if leverage is None:
        leverage = account.get("leverage", 1)
    _require_positive("leverage", leverage)
    if leverage < 1:
        raise ValueError("leverage must be at least 1 (1 means no leverage).")
    _require_positive("quote_per_account", quote_per_account)
    _require_positive("pip_size", pip_size)
    direction, reward_per_unit_quote = _direction_and_reward(entry, stop, target)

    risk_per_unit_quote = abs(entry - stop)
    max_risk = account_size * risk
    by_risk = max_risk * quote_per_account / risk_per_unit_quote

    # Notional of one base unit in account currency is entry / quote_per_account.
    by_leverage = account_size * leverage * quote_per_account / entry

    if whole_units:
        by_risk, by_leverage = _floor(by_risk), _floor(by_leverage)
    position_size = min(by_risk, by_leverage)

    planned_risk = position_size * risk_per_unit_quote / quote_per_account
    potential_reward = position_size * reward_per_unit_quote / quote_per_account
    account_currency = account.get("account_currency")

    data = {
        "instrument": str(instrument).upper(),
        "base_currency": base_currency,
        "quote_currency": quote_currency,
        "account_currency": account_currency,
        "account_size": account_size,
        "risk_percent": risk * 100,
        "max_risk": round(max_risk, 2),
        "leverage": leverage,
        "entry": entry,
        "stop": stop,
        "target": target,
        "direction": direction,
        "stop_pips": round(risk_per_unit_quote / pip_size, 2),
        "target_pips": round(reward_per_unit_quote / pip_size, 2),
        "risk_based_max_units": by_risk,
        "leverage_based_max_units": by_leverage,
        "position_size": position_size,
        "limited_by_leverage": by_leverage < by_risk,
        "notional_account": round(position_size * entry / quote_per_account, 2),
        "planned_risk": round(planned_risk, 2),
        "potential_reward": round(potential_reward, 2),
        "risk_reward_ratio": round(reward_per_unit_quote / risk_per_unit_quote, 2),
    }
    summary = (
        f"### [{data['instrument']}] {base_currency} / {quote_currency}\n"
        f"### [ACCOUNT CURRENCY] {account_currency}\n"
        f"### [ACCOUNT SIZE] {account_size:,.2f} | [ACCOUNT RISK] {risk * 100:g}%\n\n"
        f"### [TRADE CALCULATIONS]\n"
        f" | Direction: {direction}\n"
        f" | Entry | Stop | TP: {entry} | {stop} | {target}\n"
        f" | Stop | Target: {data['stop_pips']} | {data['target_pips']} pips\n"
        f" | Position size: {position_size} {base_currency}\n"
        f" | Planned risk: {data['planned_risk']:.2f} {account_currency}\n"
        f" | Risk | Reward: {data['risk_reward_ratio']:.2f}R\n"
        f" | Limited by leverage: {'yes' if data['limited_by_leverage'] else 'no'}"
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


def _margin_arguments(account: dict, instrument: dict) -> dict:
    """Return the calculator's margin argument for a saved or custom instrument."""
    margin = instrument.get("initial_margin")
    if margin is None:
        return {"initial_margin_quote": instrument.get("initial_margin_quote")}
    currency = instrument.get("initial_margin_currency")
    if currency == account.get("account_currency"):
        return {"initial_margin_account": margin}
    if currency == instrument.get("quote_currency"):
        return {"initial_margin_quote": margin}
    raise ValueError(
        f"Margin is saved in {currency}, which is neither the home currency nor the "
        "contract's currency. Save the instrument's margin again."
    )


def position_calculator(account: dict, instrument: dict, trade: dict):
    """Dispatch to the forex or futures calculator; returns ``(data, summary)``."""
    instrument_type = instrument.get("type", instrument.get("instrument_type"))
    name = instrument.get("instrument_name", instrument.get("name"))
    if instrument_type == "forex":
        return forex_entry(
            account,
            entry=trade.get("entry"),
            stop=trade.get("stop"),
            target=trade.get("target"),
            quote_per_account=trade.get("quote_per_account"),
            pip_size=instrument.get("pip_size"),
            whole_units=bool(instrument.get("whole_units", True)),
            leverage=trade.get("leverage"),
            instrument=instrument.get("symbol", "CUSTOM"),
            base_currency=instrument.get("base_currency", "BASE"),
            quote_currency=instrument.get("quote_currency", "QUOTE"),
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
            **_margin_arguments(account, instrument),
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
        quote_currency="GBP",
        quote_to_account_rate=0.84,  # GBP per EUR; update before trade
        initial_margin_quote=915.9444,  # enter current broker margin
        commission_round_turn_quote=1.5,  # enter your actual costs
        slippage_ticks=2,
        contract_multiplier=1,
        tick_size=1,
    )
    print(text)
