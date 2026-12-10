"""Persistence operations for instrument specifications."""

import math
import re

from aria.local import database

_SYMBOL_PATTERN = re.compile(r"[A-Z0-9][A-Z0-9_-]*")
_CURRENCY_PATTERN = re.compile(r"[A-Z]{3}")


class InstrumentNotFoundError(LookupError):
    """Raised when an operation requires an instrument that is not saved."""


def _is_number(value) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
    )


def _require_positive(name: str, value) -> None:
    if not _is_number(value) or value <= 0:
        raise ValueError(f"{name} must be a finite number greater than zero.")


def _normalize_currency(name: str, value) -> str:
    currency = value.strip().upper() if isinstance(value, str) else ""
    if not _CURRENCY_PATTERN.fullmatch(currency):
        raise ValueError(f"{name} must be a three-letter currency code.")
    return currency


def normalize_symbol(symbol: str) -> str:
    """Return an upper-case symbol that is also safe to use in a file name."""
    normalized = symbol.strip().upper() if isinstance(symbol, str) else ""
    if not _SYMBOL_PATTERN.fullmatch(normalized):
        raise ValueError(
            "symbol must contain only letters, digits, '-' or '_', "
            "and start with a letter or digit."
        )
    return normalized


def save_futures_instrument(
    symbol: str,
    name: str,
    quote_currency: str,
    contract_multiplier: int | float,
    tick_size: int | float,
    initial_margin: int | float,
    initial_margin_currency: str,
    commission_round_turn_quote: int | float = 0,
    slippage_ticks: int = 0,
    max_margin_fraction: int | float = 0.5,
    exchange: str | None = None,
) -> dict[str, object]:
    """Create or replace a futures specification and return the saved row.

    Margins and commissions change over time, so saving an existing symbol
    replaces its values rather than failing.
    """
    symbol = normalize_symbol(symbol)
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name is required.")
    currency = _normalize_currency("quote_currency", quote_currency)
    margin_currency = _normalize_currency(
        "initial_margin_currency", initial_margin_currency
    )
    _require_positive("contract_multiplier", contract_multiplier)
    _require_positive("tick_size", tick_size)
    _require_positive("initial_margin", initial_margin)
    if not _is_number(commission_round_turn_quote) or commission_round_turn_quote < 0:
        raise ValueError("commission_round_turn_quote must be at least zero.")
    if (
        isinstance(slippage_ticks, bool)
        or not isinstance(slippage_ticks, int)
        or slippage_ticks < 0
    ):
        raise ValueError("slippage_ticks must be a whole number of at least zero.")
    if not _is_number(max_margin_fraction) or not 0 < max_margin_fraction <= 1:
        raise ValueError("max_margin_fraction must be greater than 0 and at most 1.")

    with database.get_conn() as conn:
        conn.execute(
            """INSERT INTO instruments (
                   symbol, name, instrument_type, base_currency, quote_currency,
                   pip_size, whole_units, contract_multiplier, tick_size,
                   initial_margin, initial_margin_currency,
                   commission_round_turn_quote, slippage_ticks,
                   max_margin_fraction, exchange, is_active
               ) VALUES (?, ?, 'futures', NULL, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, 1)
               ON CONFLICT(symbol) DO UPDATE SET
                   name = excluded.name,
                   instrument_type = excluded.instrument_type,
                   base_currency = NULL,
                   quote_currency = excluded.quote_currency,
                   pip_size = NULL,
                   whole_units = NULL,
                   contract_multiplier = excluded.contract_multiplier,
                   tick_size = excluded.tick_size,
                   initial_margin = excluded.initial_margin,
                   initial_margin_currency = excluded.initial_margin_currency,
                   commission_round_turn_quote = excluded.commission_round_turn_quote,
                   slippage_ticks = excluded.slippage_ticks,
                   max_margin_fraction = excluded.max_margin_fraction,
                   exchange = excluded.exchange,
                   is_active = 1,
                   updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')""",
            (
                symbol,
                name.strip(),
                currency,
                contract_multiplier,
                tick_size,
                initial_margin,
                margin_currency,
                commission_round_turn_quote,
                slippage_ticks,
                max_margin_fraction,
                exchange,
            ),
        )
    return get_instrument(symbol)


def get_instrument(symbol: str) -> dict[str, object]:
    """Return an active instrument by symbol, ignoring case."""
    symbol = normalize_symbol(symbol)
    with database.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM instruments WHERE symbol = ? AND is_active = 1", (symbol,)
        ).fetchone()
    if row is None:
        raise InstrumentNotFoundError(f"No saved instrument named {symbol}.")
    return dict(row)


def list_instruments() -> list[dict[str, object]]:
    """Return all active instruments ordered by symbol."""
    with database.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM instruments WHERE is_active = 1 ORDER BY symbol"
        ).fetchall()
    return [dict(row) for row in rows]
