"""Position-calculator tests. Expected values are worked out by hand in comments."""

import math
from datetime import datetime, timedelta, timezone

import pytest

from aria import exchange_rates as rates
from aria.local import database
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
def test_dispatcher_uses_saved_margin_currency(saved_rates, margin_currency, expected):
    row = {
        "symbol": "TEST", "instrument_type": "futures", "quote_currency": "EUR",
        "contract_multiplier": 1, "tick_size": 1, "initial_margin": 900,
        "initial_margin_currency": margin_currency,
    }  # fmt: skip
    trade = {"entry": 20_000, "stop": 20_020, "target": 19_950,
             "quote_to_account_rate": 0.8}  # fmt: skip
    if expected is None:
        with pytest.raises(ValueError, match="GBP per 1 USD"):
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


@pytest.fixture
def saved_rates(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "rates.sqlite3")
    database.initialize_database("personal")


def _forex(account=None, **values):
    trade = {"entry": 1.1000, "stop": 1.0980, "target": 1.1040, "pair": "EURUSD"}
    return forex_entry(account or _account(), **{**trade, **values})


def test_forex_risk_limited_position():
    # Max risk 100 USD; stop 0.0020 -> 50,000 units. Margin 50,000 * 1.1 / 30.
    data, summary = _forex(pair="eur/usd")

    assert data["instrument"] == "EURUSD"
    assert (data["stop_pips"], data["target_pips"]) == (20, 40)
    assert data["position_size"] == 50_000
    assert data["lots"] == 0.5
    assert data["leverage"] == 30
    assert data["planned_margin"] == 1833.33
    assert data["planned_risk"] == 100
    assert data["potential_reward"] == 200
    assert data["risk_reward_ratio"] == 2
    assert data["limited_by_margin"] is False
    assert "50,000 EUR (0.5 lots)" in summary


@pytest.mark.parametrize(
    ("pair", "leverage"), [("EURUSD", 30), ("GBPJPY", 30), ("AUDUSD", 20)]
)
def test_forex_default_leverage_follows_the_pair(saved_rates, pair, leverage):
    data, _ = _forex(pair=pair, quote_to_account_rate=None if "USD" in pair else 0.0064)
    assert data["leverage"] == leverage


def test_forex_margin_cap_limits_the_size():
    # Budget 10,000 * 0.2 = 2,000; margin per unit 1.1 / 10 = 0.11 -> 18,181 units.
    account = {**_account(leverage=10), "max_margin_fraction": 0.2}
    data, _ = _forex(account)

    assert data["margin_based_max_units"] == 18_181
    assert data["position_size"] == 18_181
    assert data["limited_by_margin"] is True
    assert data["planned_margin"] <= 2_000


def test_forex_home_base_currency_uses_the_price_at_the_stop():
    # GBP account, GBPJPY: no rate needed. Stop 0.50 JPY, converted at 199.50.
    # 100 GBP * 199.5 / 0.5 = 39,900 units, so a stopped trade loses exactly 100.
    data, _ = _forex(
        _account(currency="GBP"),
        pair="GBPJPY",
        entry=200.00,
        stop=199.50,
        target=201.00,
    )

    assert data["pip_size"] == 0.01
    assert data["stop_pips"] == 50
    assert data["position_size"] == 39_900
    assert data["planned_risk"] == 100
    assert data["rate_source"] == "pair price"


def test_forex_cross_pair_reads_the_saved_rate(saved_rates):
    # GBP account, EURJPY, 0.005 GBP per JPY. Risk per unit 0.50 * 0.005 = 0.0025.
    rates.save_rate("JPY", "GBP", 0.005)
    data, summary = _forex(
        _account(currency="GBP"),
        pair="EURJPY",
        entry=170.00,
        stop=169.50,
        target=171.00,
    )

    assert data["position_size"] == 40_000
    assert data["rate_source"] == "saved JPY rate"
    assert "0.005 GBP per JPY" in summary


def test_forex_cross_pair_can_use_the_base_rate(saved_rates):
    # 0.85 GBP per EUR at a price of 170 -> 0.005 GBP per JPY.
    rates.save_rate("EUR", "GBP", 0.85)
    data, _ = _forex(
        _account(currency="GBP"),
        pair="EURJPY",
        entry=170.00,
        stop=169.50,
        target=171.00,
    )
    assert data["position_size"] == 40_000
    assert data["rate_source"] == "saved EUR rate"


@pytest.mark.parametrize("age_hours", [None, 13])
def test_forex_asks_for_a_missing_or_old_rate(saved_rates, age_hours):
    if age_hours:
        then = datetime.now(timezone.utc) - timedelta(hours=age_hours)
        rates.save_rate("USD", "GBP", 0.79, now=then)
    with pytest.raises(ValueError, match="GBP per 1 USD"):
        _forex(_account(currency="GBP"))


@pytest.mark.parametrize(
    "values",
    [
        {"pair": "GBPUSD", "quote_to_account_rate": 1.27},  # upside down
        {"pair": "EURGBP", "quote_to_account_rate": 1.27},  # should be 1
    ],
)
def test_forex_refuses_a_rate_that_contradicts_the_pair(saved_rates, values):
    with pytest.raises(ValueError, match="quote_to_account_rate"):
        _forex(
            _account(currency="GBP"), entry=1.27, stop=1.268, target=1.275, **values
        )


def test_forex_refuses_saved_rates_that_contradict_the_price(saved_rates):
    rates.save_rate("EUR", "GBP", 0.85)
    rates.save_rate("USD", "GBP", 1.27)  # typed upside down
    with pytest.raises(ValueError, match="imply a price"):
        _forex(_account(currency="GBP"))


def test_forex_costs_count_towards_risk_and_come_off_reward():
    # Per lot: 1 pip spread (10 USD) + 7 USD = 0.00017 per unit.
    # floor(100 / 0.00217) = 46,082.
    data, _ = _forex(spread_pips=1, commission_per_lot_quote=7)

    assert data["position_size"] == 46_082
    assert data["planned_risk"] == 100
    assert data["risk_reward_ratio"] == 1.76


def test_forex_rounds_down_to_the_size_step():
    data, _ = _forex(spread_pips=1, unit_step=1_000)
    assert data["position_size"] == 47_000
    assert data["lots"] == 0.47


def test_forex_exact_size_is_not_rounded_down():
    # 127 / 0.001 is exactly 127,000; float arithmetic can give 126,999.
    data, _ = _forex(_account(size=12_700), stop=1.0990)
    assert data["position_size"] == 127_000


def test_forex_zero_size_warns():
    data, _ = _forex(_account(size=1, risk=0.0001))
    assert data["position_size"] == 0
    assert data["planned_risk"] == 0
    assert "risk limit" in data["warning"]


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"pair": "EURXYZ"}, "ISO 4217"),
        ({"pair": "EUREUR"}, "two different"),
        ({"pair": "EUR"}, "two currency codes"),
        ({"quote_to_account_rate": 0}, "quote_to_account_rate"),
        ({"pip_size": 0}, "pip_size"),
        ({"leverage": 0.5}, "leverage"),
        ({"unit_step": 0}, "unit_step"),
        ({"spread_pips": -1}, "spread_pips"),
        ({"spread_pips": 40}, "does not cover"),
        ({"max_margin_fraction": 2}, "max_margin_fraction"),
        ({"stop": 1.1000}, "Stop cannot equal entry"),
        ({"target": 1.0990}, "profitable side"),
    ],
)
def test_forex_rejects_invalid_inputs(overrides, message):
    with pytest.raises(ValueError, match=message):
        _forex(**overrides)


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
    }
    trade = {"entry": 1.1000, "stop": 1.0980, "target": 1.1040}

    data, _ = position_calculator(_account(leverage=30), forex_row, trade)
    assert data["position_size"] == 50_000


def test_dispatcher_rejects_unknown_type():
    with pytest.raises(ValueError, match="instrument type"):
        position_calculator(_account(), {"type": "crypto"}, {})
