"""Exchange rates entered by the user, stored as home currency per 1 unit.

ARIA never fetches rates. A saved rate is used for 12 hours; after that the user
is asked for the current one.
"""

import math
import re
from datetime import datetime, timedelta, timezone

from aria.local import database

MAX_RATE_AGE = timedelta(hours=12)

_CURRENCY_PATTERN = re.compile(r"[A-Z]{3}")


def normalize_currency(value) -> str:
    currency = value.strip().upper() if isinstance(value, str) else ""
    if not _CURRENCY_PATTERN.fullmatch(currency):
        raise ValueError("Currency must be a three-letter code such as EUR.")
    return currency


def required_currencies(instrument: dict, home_currency: str) -> list[str]:
    """Return the currencies that need a rate to report an instrument in home currency.

    Futures need their quote currency. Forex pairs need both of their currencies.
    The home currency itself never needs a rate.
    """
    instrument_type = instrument.get("instrument_type", instrument.get("type"))
    if instrument_type == "forex":
        currencies = [instrument["base_currency"], instrument["quote_currency"]]
    else:
        currencies = [instrument["quote_currency"]]
    required = []
    for currency in currencies:
        if currency != home_currency and currency not in required:
            required.append(currency)
    return required


def save_rate(
    currency: str, home_currency: str, home_per_unit, *, now: datetime | None = None
) -> dict:
    """Save the current rate for a currency and return the saved record."""
    currency = normalize_currency(currency)
    home_currency = normalize_currency(home_currency)
    if currency == home_currency:
        raise ValueError(f"{currency} is the home currency, so it needs no rate.")
    if (
        isinstance(home_per_unit, bool)
        or not isinstance(home_per_unit, (int, float))
        or not math.isfinite(home_per_unit)
        or home_per_unit <= 0
    ):
        raise ValueError("Exchange rate must be a finite number greater than zero.")

    timestamp = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    with database.get_conn() as conn:
        conn.execute(
            """INSERT INTO exchange_rates (currency, home_currency, home_per_unit, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(currency, home_currency) DO UPDATE SET
                   home_per_unit = excluded.home_per_unit,
                   updated_at = excluded.updated_at""",
            (currency, home_currency, home_per_unit, timestamp),
        )
    return get_rate(currency, home_currency)


def get_rate(currency: str, home_currency: str) -> dict | None:
    """Return the saved rate record, however old it is, or ``None``."""
    with database.get_conn() as conn:
        row = conn.execute(
            """SELECT currency, home_currency, home_per_unit, updated_at
               FROM exchange_rates WHERE currency = ? AND home_currency = ?""",
            (normalize_currency(currency), normalize_currency(home_currency)),
        ).fetchone()
    return dict(row) if row else None


def list_rates(home_currency: str) -> list[dict]:
    with database.get_conn() as conn:
        rows = conn.execute(
            """SELECT currency, home_currency, home_per_unit, updated_at
               FROM exchange_rates WHERE home_currency = ? ORDER BY currency""",
            (normalize_currency(home_currency),),
        ).fetchall()
    return [dict(row) for row in rows]


def rate_age(record: dict, *, now: datetime | None = None) -> timedelta:
    current = now or datetime.now(timezone.utc)
    return current - datetime.fromisoformat(record["updated_at"])


def is_fresh(record: dict | None, *, now: datetime | None = None) -> bool:
    """Return whether a rate was updated within the last 12 hours."""
    if record is None:
        return False
    return timedelta(0) <= rate_age(record, now=now) <= MAX_RATE_AGE
