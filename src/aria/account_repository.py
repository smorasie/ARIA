"""Persistence operations for the user's accounts.

Each account is paper or live and has its own balance, risk and margin cap. Journals
and chats refer to an account by ``account_key``, which is random and never reused.
"""

import math
import re
import secrets
from datetime import datetime, timezone

from aria.local import database

KINDS = ("paper", "live")
MAX_LABEL_LENGTH = 16

_LABEL_PATTERN = re.compile(r"[^\W_][\w -]*")
_COLUMNS = """id, account_key, label, kind, user_name, account_size, start_balance, risk_fraction,
              max_margin_fraction, leverage, account_currency,
              created_at, updated_at, last_confirmed_at, archived_at"""


class AccountAlreadyExistsError(RuntimeError):
    """Raised when an account would have the same kind and name as another."""


class AccountNotFoundError(LookupError):
    """Raised when an operation requires an account but none exists."""


class AccountArchivedError(AccountNotFoundError):
    """Raised when an operation would use an archived account."""


class BalanceChangedError(RuntimeError):
    """Raised when a balance moved after the user was shown it."""


class AccountChoiceError(RuntimeError):
    """Raised when several accounts exist and none was chosen."""


def clean_label(text) -> str:
    label = " ".join(text.split()) if isinstance(text, str) else ""
    if len(label) > MAX_LABEL_LENGTH or not _LABEL_PATTERN.fullmatch(label):
        raise ValueError(
            f"Account name must be 1 to {MAX_LABEL_LENGTH} letters, digits, spaces or '-'."
        )
    return label


def clean_kind(text) -> str:
    kind = text.strip().lower() if isinstance(text, str) else ""
    if kind not in KINDS:
        raise ValueError("Say whether it is paper or live.")
    return kind


def display_name(account: dict) -> str:
    return f"{account['kind'].upper()} · {account['label']}"


def change_since_start(account: dict) -> float | None:
    """Return what the account earned or lost: the balance now minus the start balance."""
    if account.get("start_balance") is None:
        return None
    return round(account["account_size"] - account["start_balance"], 2)


def change_text(account: dict) -> str:
    change = change_since_start(account)
    if change is None:
        return "no start balance set"
    percent = change / account["start_balance"] * 100
    word = "earned" if change > 0 else "lost" if change < 0 else "unchanged"
    return f"{word} {change:+,.2f} {account['account_currency']} ({percent:+.2f}%)"


def slug(account: dict) -> str:
    """Return the short name used in commands and journals, such as ``live-us``."""
    return f"{account['kind']}-{'-'.join(account['label'].lower().split())}"


def _validated_profile_fields(
    *,
    account_size: int | float | None = None,
    risk_fraction: int | float | None = None,
    leverage: int | float | None = None,
    account_currency: str | None = None,
    user_name: str | None = None,
    max_margin_fraction: int | float | None = None,
    label: str | None = None,
    start_balance: int | float | None = None,
) -> dict[str, int | float | str]:
    """Validate supplied profile values and return their normalized fields."""
    fields: dict[str, int | float | str] = {}

    for field, amount in (("account_size", account_size), ("start_balance", start_balance)):
        if amount is not None:
            if (
                isinstance(amount, bool)
                or not isinstance(amount, (int, float))
                or not math.isfinite(amount)
                or amount <= 0
            ):
                raise ValueError(f"{field} must be a finite number greater than zero.")
            fields[field] = amount

    for field, fraction in (
        ("risk_fraction", risk_fraction),
        ("max_margin_fraction", max_margin_fraction),
    ):
        if fraction is not None:
            if (
                isinstance(fraction, bool)
                or not isinstance(fraction, (int, float))
                or not math.isfinite(fraction)
                or not 0 < fraction <= 1
            ):
                raise ValueError(f"{field} must be greater than 0 and at most 1.")
            fields[field] = fraction

    if leverage is not None:
        if (
            isinstance(leverage, bool)
            or not isinstance(leverage, (int, float))
            or not math.isfinite(leverage)
            or leverage < 1
        ):
            raise ValueError("leverage must be a finite number of at least 1.")
        fields["leverage"] = leverage

    if account_currency is not None:
        if not isinstance(account_currency, str):
            raise ValueError("account_currency must be a three-letter currency code.")
        normalized_currency = account_currency.strip().upper()
        if (
            len(normalized_currency) != 3
            or not normalized_currency.isascii()
            or not normalized_currency.isalpha()
        ):
            raise ValueError("account_currency must be a three-letter currency code.")
        fields["account_currency"] = normalized_currency

    if user_name is not None:
        if not isinstance(user_name, str) or not user_name.strip():
            raise ValueError("user_name must not be empty.")
        fields["user_name"] = user_name.strip()

    if label is not None:
        fields["label"] = clean_label(label)

    return fields


def _utc_timestamp() -> str:
    """Return an ISO 8601 UTC timestamp with millisecond precision."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _every_account(conn) -> list[dict]:
    rows = conn.execute(
        f"""SELECT {_COLUMNS} FROM account_profiles
            WHERE kind IS NOT NULL AND account_key IS NOT NULL ORDER BY id"""
    ).fetchall()
    return [dict(row) for row in rows]


def _accounts(conn) -> list[dict]:
    return [account for account in _every_account(conn) if not account["archived_at"]]


def _by_key(conn, account_key: str) -> dict:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM account_profiles WHERE account_key = ? AND kind IS NOT NULL",
        (account_key,),
    ).fetchone()
    if row is None:
        raise AccountNotFoundError("That account no longer exists.")
    account = dict(row)
    if account["archived_at"]:
        raise AccountArchivedError(
            f"{display_name(account)} is archived, so it is read-only until restored."
        )
    return account


def _chosen(conn, account_key: str | None) -> dict | None:
    """Return the account named, or the only one. Never pick one of several."""
    if account_key is not None:
        return _by_key(conn, account_key)
    found = _accounts(conn)
    if len(found) > 1:
        names = ", ".join(slug(account) for account in found)
        raise AccountChoiceError(f"Several accounts exist, so choose one: {names}.")
    return found[0] if found else None


def list_accounts() -> list[dict]:
    """Return the accounts in use, oldest first. Archived ones are left out."""
    with database.get_conn() as conn:
        return _accounts(conn)


def archived_accounts() -> list[dict]:
    with database.get_conn() as conn:
        return [account for account in _every_account(conn) if account["archived_at"]]


def known_keys() -> set[str]:
    """Return every account's key, so an archived account's journals keep their owner."""
    with database.get_conn() as conn:
        return {account["account_key"] for account in _every_account(conn)}


def set_archived(keys: list[str], archived: bool) -> None:
    """Archive or restore several accounts at once: all of them or none."""
    with database.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        found = {account["account_key"]: account for account in _every_account(conn)}
        for key in keys:
            if key not in found or bool(found[key]["archived_at"]) == archived:
                state = "in use" if archived else "archived"
                raise AccountNotFoundError(f"That account isn't {state}.")
        now = _utc_timestamp()
        for key in keys:
            conn.execute(
                "UPDATE account_profiles SET archived_at = ?, updated_at = ? WHERE account_key = ?",
                (now if archived else None, now, key),
            )


def erase_accounts(keys: list[str] | None) -> None:
    """Permanently erase accounts; ``None`` erases every profile."""
    with database.get_conn() as conn:
        # Overwrite the rows, so balances don't stay readable inside the database file.
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute("BEGIN IMMEDIATE")
        if keys is None:
            conn.execute("DELETE FROM account_profiles")
            conn.execute("DELETE FROM trading_rules")
        for key in keys or []:
            conn.execute("DELETE FROM trading_rules WHERE scope = ?", (key,))
            conn.execute("DELETE FROM account_profiles WHERE account_key = ?", (key,))
        conn.commit()
        conn.execute("VACUUM")  # also clears older copies left behind by earlier updates


def unfinished_profile() -> dict | None:
    """Return a profile saved before accounts were paper or live, if there is one."""
    with database.get_conn() as conn:
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM account_profiles WHERE kind IS NULL ORDER BY id LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def saved_user_name() -> str | None:
    with database.get_conn() as conn:
        row = conn.execute(
            "SELECT user_name FROM account_profiles WHERE user_name IS NOT NULL ORDER BY id LIMIT 1"
        ).fetchone()
    return row[0] if row else None


def find_account(selector: str, found: list[dict] | None = None) -> dict:
    """Return the account the user named: ``live-us``, ``LIVE · US`` or just ``us``."""

    def simple(text: str) -> str:
        return re.sub(r"[\W_]+", "-", text.casefold()).strip("-")

    found = list_accounts() if found is None else found
    wanted = simple(selector)
    exact = [a for a in found if wanted in (simple(slug(a)), simple(a["account_key"]))]
    matches = exact or [a for a in found if wanted == simple(a["label"])]
    if len(matches) != 1:
        names = ", ".join(slug(account) for account in found) or "none"
        raise ValueError(f"No single account is called '{selector}'. Accounts: {names}.")
    return matches[0]


def retrieve_active_account(account_key: str | None = None) -> dict[str, object] | None:
    """Return the account named, the only account, or ``None`` if none is set up.

    Several accounts are never resolved to an arbitrary one: callers pass the key.
    """
    with database.get_conn() as conn:
        return _chosen(conn, account_key)


def delete_account(account_id: int) -> bool:
    """Delete a profile by ID; return whether a matching profile was found."""
    if (
        isinstance(account_id, bool)
        or not isinstance(account_id, int)
        or account_id < 1
    ):
        raise ValueError("account_id must be a positive integer.")

    with database.get_conn() as conn:
        cursor = conn.execute(
            "DELETE FROM account_profiles WHERE id = ?", (account_id,)
        )
        return cursor.rowcount == 1


def create_account(
    account_size: int | float | None = None,
    risk_fraction: float | None = None,
    leverage: int | float | None = None,
    account_currency: str | None = None,
    user_name: str | None = None,
    *,
    kind: str | None = None,
    label: str = "Main",
    max_margin_fraction: float | None = None,
    start_balance: int | float | None = None,
) -> dict[str, object]:
    """Create and return an account.

    A profile saved before accounts had a kind becomes the first account created, so
    the user's name is kept and no half-configured account is left behind.
    """
    required_fields = {
        "account_size": account_size,
        "risk_fraction": risk_fraction,
        "leverage": leverage,
        "account_currency": account_currency,
        "kind": kind,
        "max_margin_fraction": max_margin_fraction,
    }
    missing_fields = [name for name, value in required_fields.items() if value is None]
    if missing_fields:
        missing = ", ".join(missing_fields)
        raise ValueError(f"Required account field(s) missing: {missing}.")

    fields = _validated_profile_fields(
        account_size=account_size,
        risk_fraction=risk_fraction,
        leverage=leverage,
        account_currency=account_currency,
        user_name=user_name,
        max_margin_fraction=max_margin_fraction,
        label=label,
        start_balance=start_balance,
    )
    fields["kind"] = clean_kind(kind)

    with database.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for other in _every_account(conn):
            if (other["kind"], other["label"].casefold()) == (
                fields["kind"], fields["label"].casefold()
            ):
                hint = " It is archived: restore it instead." if other["archived_at"] else ""
                raise AccountAlreadyExistsError(f"{display_name(other)} already exists.{hint}")

        # New values are treated as confirmed at account creation.
        now = _utc_timestamp()
        key = f"acct-{secrets.token_hex(4)}"
        fields.update(account_key=key, updated_at=now, last_confirmed_at=now)
        unfinished = conn.execute(
            "SELECT id FROM account_profiles WHERE kind IS NULL ORDER BY id LIMIT 1"
        ).fetchone()
        # Column names come only from the fixed, validated mappings above.
        if unfinished is not None:
            assignments = ", ".join(f"{name} = ?" for name in fields)
            conn.execute(
                f"UPDATE account_profiles SET {assignments} WHERE id = ?",
                [*fields.values(), unfinished["id"]],
            )
        else:
            if "user_name" not in fields:
                named = conn.execute(
                    "SELECT user_name FROM account_profiles WHERE user_name IS NOT NULL LIMIT 1"
                ).fetchone()
                fields["user_name"] = named[0] if named else None
            fields["created_at"] = now
            conn.execute(
                f"INSERT INTO account_profiles ({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)})",
                list(fields.values()),
            )
        return _by_key(conn, key)


def update_account(
    account_size: int | float | None = None,
    risk_fraction: int | float | None = None,
    leverage: int | float | None = None,
    account_currency: str | None = None,
    user_name: str | None = None,
    *,
    account_key: str | None = None,
    max_margin_fraction: float | None = None,
    label: str | None = None,
    start_balance: int | float | None = None,
    expected_size: int | float | None = None,
) -> dict[str, object]:
    """Update supplied fields on one account and return it.

    Omitted values (``None``) remain unchanged. Updating profile data advances
    ``updated_at`` but leaves ``last_confirmed_at`` as the last explicit confirmation.
    The user's name is the same on every account. ``expected_size`` makes the update
    fail if the balance is no longer the one the user was shown.
    """
    fields = _validated_profile_fields(
        account_size=account_size,
        risk_fraction=risk_fraction,
        leverage=leverage,
        account_currency=account_currency,
        user_name=user_name,
        max_margin_fraction=max_margin_fraction,
        label=label,
        start_balance=start_balance,
    )

    with database.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        account = _chosen(conn, account_key)
        if account is None:
            raise AccountNotFoundError("No account profile exists to update.")
        if expected_size is not None and account["account_size"] != expected_size:
            raise BalanceChangedError("The balance changed while the question waited.")
        if "label" in fields:
            for other in _every_account(conn):
                if other["id"] != account["id"] and (
                    other["kind"], other["label"].casefold()
                ) == (account["kind"], fields["label"].casefold()):
                    raise AccountAlreadyExistsError(f"{display_name(other)} already exists.")
        if fields:
            # Column names come only from the fixed, validated field mapping above;
            # values remain SQL parameters.
            assignments = ", ".join(f"{name} = ?" for name in fields)
            values = [*fields.values(), _utc_timestamp(), account["id"]]
            conn.execute(
                f"UPDATE account_profiles SET {assignments}, updated_at = ? WHERE id = ?",
                values,
            )
            if "user_name" in fields:
                conn.execute("UPDATE account_profiles SET user_name = ?", (fields["user_name"],))
        return _by_key(conn, account["account_key"])


def confirm_account(account_key: str | None = None) -> dict[str, object]:
    """Record that the user has confirmed one account's values.

    This updates ``last_confirmed_at`` only. Whether confirmation is due (for
    example, after seven days) is a separate policy decision for the caller.
    """
    with database.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        account = _chosen(conn, account_key)
        if account is None:
            raise AccountNotFoundError("No account profile exists to confirm.")
        conn.execute(
            "UPDATE account_profiles SET last_confirmed_at = ? WHERE id = ?",
            (_utc_timestamp(), account["id"]),
        )
        return _by_key(conn, account["account_key"])


def validate_account(account_key: str | None = None) -> dict[str, object]:
    """Validate and return an account without changing it.

    The database schema also enforces these constraints. This check provides a
    repository-level validation step for callers before they use the profile.
    """
    account = retrieve_active_account(account_key)
    if account is None:
        raise AccountNotFoundError("No account profile exists to validate.")

    _validated_profile_fields(
        account_size=account["account_size"],
        risk_fraction=account["risk_fraction"],
        leverage=account["leverage"],
        account_currency=account["account_currency"],
        max_margin_fraction=account["max_margin_fraction"],
    )
    return account
