"""Forex in ARIA: any ISO 4217 pair, sized and journalled in units of the base currency.

A pair needs nothing saved. Its journal has a ``base_currency``, counts size in units,
and uses a multiplier of 1, so results, margin and rules work as they do for futures.
"""

from aria import prompts
from aria.currencies import parse_pair
from aria.position_calculator import LOT_UNITS, forex_entry


def as_pair(symbol) -> str | None:
    """Return 'EURUSD' for 'eur/usd' and the like, or ``None`` if it isn't a pair."""
    text = symbol.replace(" ", "").replace("-", "") if isinstance(symbol, str) else ""
    try:
        return "".join(parse_pair(text))
    except ValueError:
        return None


def is_forex(journal: dict) -> bool:
    return bool(journal["instrument"].get("base_currency"))


def size_text(journal: dict, size) -> str:
    """Describe a size: '63,400 units (0.634 lots)' or '2 contract(s)'."""
    if size is None:
        return "size not recorded"
    if is_forex(journal):
        return f"{size:,} units ({size / LOT_UNITS:g} lots)"
    return f"{size} contract(s)"


def parse_size(text: str) -> int:
    """Read units, or lots when the word is used: '63400' or '0.5 lots'."""
    words = text.strip().lower().replace(",", "")
    lots = words.endswith(("lot", "lots"))
    number = prompts.number(words.removesuffix("s").removesuffix("lot").strip())
    units = number * LOT_UNITS if lots else number
    if units < 1 or abs(units - round(units)) > 1e-6:
        raise ValueError("Enter whole units such as 60000, or lots such as 0.6 lots.")
    return round(units)


def plan(account, pair: str, entry, stop, target, *, rate=None, spread_pips=0):
    """Size a pair for this account, asking for a rate only if one is really needed."""
    base, quote = parse_pair(pair)
    home = account["account_currency"]
    if home not in (base, quote):
        rate = prompts.resolve_rate(quote, home, rate)
    data, summary = forex_entry(
        account, entry, stop, target, base + quote, rate, spread_pips=spread_pips
    )
    return _as_position(data), summary


def close_rate(journal: dict, exit_price, override=None):
    """Return home currency per 1 unit of the quote currency at the closing price."""
    instrument = journal["instrument"]
    home = instrument["account_currency"]
    if is_forex(journal):
        if instrument["quote_currency"] == home:
            return 1
        if instrument["base_currency"] == home:
            return 1 / exit_price  # the closing price is the rate
    return prompts.resolve_rate(instrument["quote_currency"], home, override)


def _as_position(data: dict) -> dict:
    """Add the fields a journal keeps, counting one unit as one contract."""
    units, rate = data["position_size"], data["quote_to_account_rate"]
    pip = data["pip_size"]
    stop_distance = abs(data["entry"] - data["stop"])
    reward_distance = abs(data["target"] - data["entry"])
    cost = data["spread_pips"] * pip + data["commission_per_lot_quote"] / LOT_UNITS
    risk_each = data["planned_risk"] / units if units else (stop_distance + cost) * rate
    reward_each = data["potential_reward"] / units if units else (reward_distance - cost) * rate
    margin_each = data["entry"] * rate / data["leverage"]
    return {
        **data,
        "instrument_name": f"{data['base_currency']}/{data['quote_currency']}",
        "exchange": "Spot FX",
        "contract_multiplier": 1,
        "tick_size": pip,
        "tick_value_quote": pip,
        "stop_distance_points": round(stop_distance, 10),
        "stop_ticks": data["stop_pips"],
        "reward_distance_points": round(reward_distance, 10),
        "reward_ticks": data["target_pips"],
        "slippage_ticks": 0,
        "commission_round_turn_quote": data["commission_per_lot_quote"] / LOT_UNITS,
        "risk_per_contract_quote": stop_distance + cost,
        "risk_per_contract_account": risk_each,
        "potential_reward_per_contract_quote": reward_distance - cost,
        "potential_reward_per_contract_account": reward_each,
        "risk_based_max_contracts": data["risk_based_max_units"],
        "initial_margin_quote": data["entry"] / data["leverage"],
        "margin_per_contract_account": margin_each,
        "margin_based_max_contracts": data["margin_based_max_units"],
        "contracts": units,
        "can_trade_one_contract": units >= 1,
        "planned_reward": data["potential_reward"],
    }
