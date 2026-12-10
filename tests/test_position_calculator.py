"""Position-calculator tests. Expected values are worked out by hand in comments."""

import math

import pytest

from aria.position_calculator import forex_entry, futures_entry, position_calculator

# Micro E-mini S&P 500 style spec: $5 multiplier, 0.25 tick -> $1.25 per tick.
MES = {
    "contract_multiplier": 5,
    "tick_size": 0.25,
    "quote_currency": "USD",
    "initial_margin_quote": 1500,
}
# E-mini S&P 500 style spec: $50 multiplier, 0.25 tick -> $12.50 per tick.
ES = {
    "contract_multiplier": 50,
    "tick_size": 0.25,
    "quote_currency": "USD",
    "initial_margin_quote": 15000,
}


def _account(size=10_000, risk=0.01, currency="USD", leverage=1):
    return {
        "account_size": size,
        "risk_fraction": risk,
        "leverage": leverage,
        "account_currency": currency,
    }


# --------------------------------------------------------------------- futures


def test_futures_long_with_costs_matches_hand_calculation():
    # Max risk 10,000 * 1% = 100 USD.
    # Stop 5 points = 20 ticks, target 10 points = 40 ticks.
    # Risk/contract = (20 + 1 slippage) * 1.25 + 1.24 commission = 27.49
    # By risk = floor(100 / 27.49) = 3. By margin = floor(5,000 / 1,500) = 3.
    # Reward/contract = 40 * 1.25 - 1.24 = 48.76 -> R:R = 48.76 / 27.49 = 1.77
    data, summary = futures_entry(
        _account(),
        entry=5000.00,
        stop=4995.00,
        target=5010.00,
        quote_to_account_rate=1,
        commission_round_turn_quote=1.24,
        slippage_ticks=1,
        instrument="mes",
        **MES,
    )

    assert data["instrument"] == "MES"
    assert data["direction"] == "long"
    assert data["tick_value_quote"] == 1.25
    assert (data["stop_ticks"], data["reward_ticks"]) == (20, 40)
    assert data["risk_per_contract_account"] == 27.49
    assert data["potential_reward_per_contract_account"] == 48.76
    assert data["risk_based_max_contracts"] == 3
    assert data["margin_based_max_contracts"] == 3
    assert data["contracts"] == 3
    assert data["planned_risk"] == 82.47
    assert data["planned_reward"] == 146.28
    assert data["planned_margin"] == 4500
    assert data["risk_reward_ratio"] == 1.77
    assert data["warning"] is None
    assert "3 contract(s)" in summary


def test_futures_short_converts_risk_and_margin_to_account_currency():
    # GBP account, USD contract, 0.75 GBP per USD.
    # Max risk 20,000 * 2% = 400 GBP.
    # Short: stop 4 points above = 16 ticks -> 16 * 12.50 = 200 USD = 150 GBP.
    # By risk = floor(400 / 150) = 2.
    # Margin 15,000 USD = 11,250 GBP; budget 20,000 * 0.6 = 12,000 GBP -> 1.
    # (Comparing 12,000 GBP to 15,000 USD unconverted would wrongly give 0.)
    data, summary = futures_entry(
        _account(size=20_000, risk=0.02, currency="GBP"),
        entry=5000.00,
        stop=5004.00,
        target=4990.00,
        quote_to_account_rate=0.75,
        max_margin_fraction=0.6,
        **ES,
    )

    assert data["direction"] == "short"
    assert data["risk_per_contract_account"] == 150
    assert data["margin_per_contract_account"] == 11_250
    assert data["risk_based_max_contracts"] == 2
    assert data["margin_based_max_contracts"] == 1
    assert data["contracts"] == 1
    assert data["planned_risk"] == 150
    assert data["planned_margin"] == 11_250
    assert data["risk_reward_ratio"] == 2.5
    assert "Planned margin: 11250.00 GBP" in summary


def test_futures_floor_tolerates_float_error():
    # 11,000 * 0.5% = 55. Risk/contract = 5 ticks * 1.25 * 1.1 = 6.875.
    # 55 / 6.875 is exactly 8, but plain float division gives 7.999999999999999.
    assert math.floor(11_000 * 0.005 / (5 * 1.25 * 1.1)) == 7  # the trap

    data, _ = futures_entry(
        _account(size=11_000, risk=0.005),
        entry=5000.00,
        stop=4998.75,
        target=5002.50,
        quote_to_account_rate=1.1,
        max_margin_fraction=1,
        **{**MES, "initial_margin_quote": 1},
    )

    assert data["risk_based_max_contracts"] == 8
    assert data["contracts"] == 8


def test_futures_margin_in_home_currency_is_not_converted():
    # Margin stated as 900 GBP. Budget 5,000 GBP -> floor(5,000 / 900) = 5 contracts.
    # Risk/contract = 20 EUR * 0.8 = 16 GBP -> floor(100 / 16) = 6, so margin decides.
    # In EUR the same margin is 900 / 0.8 = 1,125.
    data, _ = futures_entry(
        _account(currency="GBP"),
        entry=20_000,
        stop=20_020,
        target=19_950,
        contract_multiplier=1,
        tick_size=1,
        quote_currency="EUR",
        quote_to_account_rate=0.8,
        initial_margin_account=900,
    )

    assert data["margin_per_contract_account"] == 900
    assert data["initial_margin_quote"] == 1125
    assert data["margin_based_max_contracts"] == 5
    assert data["contracts"] == 5
    assert data["planned_margin"] == 4500


def test_futures_requires_exactly_one_margin_value():
    values = {
        "entry": 20_000, "stop": 20_020, "target": 19_950, "contract_multiplier": 1,
        "tick_size": 1, "quote_currency": "EUR", "quote_to_account_rate": 0.8,
    }  # fmt: skip
    with pytest.raises(ValueError, match="exactly one"):
        futures_entry(_account(), **values)
    with pytest.raises(ValueError, match="exactly one"):
        futures_entry(
            _account(), initial_margin_quote=1, initial_margin_account=1, **values
        )


@pytest.mark.parametrize(
    ("margin_currency", "expected"), [("GBP", 900), ("EUR", 720), ("USD", None)]
)
def test_dispatcher_uses_saved_margin_currency(margin_currency, expected):
    row = {
        "symbol": "TEST", "instrument_type": "futures", "quote_currency": "EUR",
        "contract_multiplier": 1, "tick_size": 1, "initial_margin": 900,
        "initial_margin_currency": margin_currency,
    }  # fmt: skip
    trade = {"entry": 20_000, "stop": 20_020, "target": 19_950,
             "quote_to_account_rate": 0.8}  # fmt: skip
    if expected is None:
        with pytest.raises(ValueError, match="neither"):
            position_calculator(_account(currency="GBP"), row, trade)
        return

    data, _ = position_calculator(_account(currency="GBP"), row, trade)
    assert data["margin_per_contract_account"] == expected


def test_futures_warns_when_one_contract_exceeds_risk():
    # Max risk 1,000 * 1% = 10; one ES contract with a 4-tick stop risks 50.
    data, summary = futures_entry(
        _account(size=1_000),
        entry=5000.00,
        stop=4999.00,
        target=5002.00,
        quote_to_account_rate=1,
        **ES,
    )

    assert data["contracts"] == 0
    assert data["can_trade_one_contract"] is False
    assert data["warning"] == "One contract exceeds the configured risk limit."
    assert "Warning: One contract exceeds" in summary


def test_futures_warns_when_one_contract_exceeds_margin_budget():
    data, _ = futures_entry(
        _account(size=10_000, risk=0.1),
        entry=5000.00,
        stop=4999.00,
        target=5002.00,
        quote_to_account_rate=1,
        **ES,
    )

    assert data["risk_based_max_contracts"] == 20
    assert data["contracts"] == 0
    assert data["warning"] == "One contract exceeds the configured margin budget."


def test_futures_handles_fine_tick_grids():
    # Euro FX style: 125,000 multiplier, 0.00005 tick -> 6.25 USD per tick.
    # Stop 20 ticks = 125 USD; max risk 50,000 * 1% = 500 -> 4 contracts.
    data, _ = futures_entry(
        _account(size=50_000),
        entry=1.08500,
        stop=1.08400,
        target=1.08750,
        contract_multiplier=125_000,
        tick_size=0.00005,
        quote_currency="USD",
        quote_to_account_rate=1,
        initial_margin_quote=2_500,
    )

    assert (data["stop_ticks"], data["reward_ticks"]) == (20, 50)
    assert data["contracts"] == 4


def test_futures_accepts_legacy_risk_key():
    account = {"account_size": 10_000, "risk": 0.01, "account_currency": "USD"}
    data, _ = futures_entry(
        account,
        entry=5000.00,
        stop=4995.00,
        target=5010.00,
        quote_to_account_rate=1,
        **MES,
    )
    assert data["max_risk"] == 100


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"entry": 5000.10}, "tick grid"),
        ({"stop": 5000.00}, "Stop cannot equal entry"),
        ({"target": 4990.00}, "profitable side"),
        ({"entry": float("nan")}, "entry"),
        ({"entry": True}, "entry"),
        ({"tick_size": 0}, "tick_size"),
        ({"contract_multiplier": -5}, "contract_multiplier"),
        ({"quote_to_account_rate": None}, "quote_to_account_rate"),
        ({"initial_margin_quote": 0}, "initial_margin_quote"),
        ({"commission_round_turn_quote": -1}, "commission"),
        ({"slippage_ticks": -1}, "slippage_ticks"),
        ({"max_margin_fraction": 1.5}, "max_margin_fraction"),
        ({"quote_currency": ""}, "quote_currency"),
        # One 0.25-point tick (1.25) does not cover 2.00 round-turn commission.
        ({"target": 5000.25, "commission_round_turn_quote": 2}, "round-turn costs"),
    ],
)
def test_futures_rejects_invalid_inputs(overrides, message):
    values = {
        "entry": 5000.00,
        "stop": 4995.00,
        "target": 5010.00,
        "quote_to_account_rate": 1,
        **MES,
        **overrides,
    }
    with pytest.raises(ValueError, match=message):
        futures_entry(_account(), **values)


@pytest.mark.parametrize(
    "account",
    [
        {"account_size": 0, "risk_fraction": 0.01},
        {"account_size": float("inf"), "risk_fraction": 0.01},
        {"account_size": 10_000, "risk_fraction": 0},
        {"account_size": 10_000, "risk_fraction": 1.5},
        {"account_size": 10_000},
    ],
)
def test_futures_rejects_invalid_accounts(account):
    with pytest.raises(ValueError):
        futures_entry(
            account,
            entry=5000.00,
            stop=4995.00,
            target=5010.00,
            quote_to_account_rate=1,
            **MES,
        )


# ----------------------------------------------------------------------- forex


def test_forex_risk_limited_position():
    # EURUSD on a USD account (quote_per_account = 1), leverage 30.
    # Max risk 10,000 * 1% = 100 USD; stop 0.0020 -> 50,000 units.
    # Leverage cap = 10,000 * 30 / 1.1000 = 272,727 units.
    data, summary = forex_entry(
        _account(leverage=30),
        entry=1.1000,
        stop=1.0980,
        target=1.1040,
        quote_per_account=1,
        instrument="eurusd",
        base_currency="EUR",
        quote_currency="USD",
    )

    assert data["direction"] == "long"
    assert (data["stop_pips"], data["target_pips"]) == (20, 40)
    assert data["position_size"] == 50_000
    assert data["leverage_based_max_units"] == 272_727
    assert data["limited_by_leverage"] is False
    assert data["planned_risk"] == 100
    assert data["potential_reward"] == 200
    assert data["risk_reward_ratio"] == 2
    assert "Planned risk: 100.00 USD" in summary


def test_forex_leverage_cap_uses_notional_in_account_currency():
    # GBPJPY on a GBP account, 209.45 JPY per GBP, no leverage.
    # By risk: 50 GBP * 209.45 / 0.22 = 47,602 units.
    # Leverage cap: 5,000 GBP * 1 * 209.45 / 209.52 = 4,998 units.
    # Planned risk: 4,998 * 0.22 / 209.45 = 5.25 GBP.
    data, summary = forex_entry(
        _account(size=5_000, currency="GBP", leverage=1),
        entry=209.520,
        stop=209.300,
        target=209.590,
        quote_per_account=209.45,
        pip_size=0.01,
        instrument="GBPJPY",
        base_currency="GBP",
        quote_currency="JPY",
    )

    assert data["risk_based_max_units"] == 47_602
    assert data["leverage_based_max_units"] == 4_998
    assert data["position_size"] == 4_998
    assert data["limited_by_leverage"] is True
    assert data["planned_risk"] == 5.25
    assert data["notional_account"] <= 5_000
    assert data["risk_reward_ratio"] == 0.32
    assert "Planned risk: 5.25 GBP" in summary


def test_forex_short_and_explicit_leverage_override():
    data, _ = forex_entry(
        _account(leverage=1),
        entry=1.1000,
        stop=1.1020,
        target=1.0960,
        quote_per_account=1,
        leverage=30,
    )
    assert data["direction"] == "short"
    assert data["position_size"] == 50_000


def test_forex_zero_size_does_not_divide_by_zero():
    data, _ = forex_entry(
        _account(size=1, risk=0.0001),
        entry=1.1000,
        stop=1.0980,
        target=1.1040,
        quote_per_account=1,
    )
    assert data["position_size"] == 0
    assert data["planned_risk"] == 0
    assert data["risk_reward_ratio"] == 2


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"quote_per_account": 0}, "quote_per_account"),
        ({"pip_size": 0}, "pip_size"),
        ({"leverage": 0.5}, "leverage"),
        ({"stop": 1.1000}, "Stop cannot equal entry"),
        ({"target": 1.0990}, "profitable side"),
    ],
)
def test_forex_rejects_invalid_inputs(overrides, message):
    values = {
        "entry": 1.1000,
        "stop": 1.0980,
        "target": 1.1040,
        "quote_per_account": 1,
        **overrides,
    }
    with pytest.raises(ValueError, match=message):
        forex_entry(_account(), **values)


# ------------------------------------------------------------------ dispatcher


def test_dispatcher_accepts_database_style_instrument_rows():
    futures_row = {
        "symbol": "MES",
        "name": "Micro E-mini S&P 500",
        "instrument_type": "futures",
        "commission_round_turn_quote": 1.24,
        "slippage_ticks": 1,
        "max_margin_fraction": 0.5,
        "exchange": "CME",
        **MES,
    }
    trade = {"entry": 5000.00, "stop": 4995.00, "target": 5010.00,
             "quote_to_account_rate": 1}

    data, _ = position_calculator(_account(), futures_row, trade)

    assert data["instrument_name"] == "Micro E-mini S&P 500"
    assert data["exchange"] == "CME"
    assert data["contracts"] == 3

    forex_row = {
        "symbol": "EURUSD",
        "instrument_type": "forex",
        "base_currency": "EUR",
        "quote_currency": "USD",
        "pip_size": 0.0001,
        "whole_units": 1,
    }
    trade = {"entry": 1.1000, "stop": 1.0980, "target": 1.1040,
             "quote_per_account": 1}

    data, _ = position_calculator(_account(leverage=30), forex_row, trade)
    assert data["position_size"] == 50_000


def test_dispatcher_rejects_unknown_type():
    with pytest.raises(ValueError, match="instrument type"):
        position_calculator(_account(), {"type": "crypto"}, {})
