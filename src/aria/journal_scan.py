"""Find journals that don't belong to an account, and record the account the user picks.

Nothing here decides which account a journal belongs to. Labels are only used to put
journals into groups, so the user answers once per group, and to suggest a new account.
"""

import json
import os
import re
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from aria import account_repository as accounts
from aria import journal as journals

# A label saying any of these is asked about separately, not grouped with plain "paper".
_DOUBT = re.compile(r"\b(?:not|unconfirmed|unclear|unknown|live|maybe|possibly)\b|\?")
_NAMED_LABEL = re.compile(r"live[-_ :/·]+([^\W_][\w -]{0,15})")


@dataclass(frozen=True)
class Found:
    path: Path
    journal: dict
    raw: bytes


@dataclass(frozen=True)
class Group:
    title: str
    items: list[Found]
    kind: str | None = None  # suggested for a new account, never applied by itself
    label: str | None = None

    @property
    def count(self) -> str:
        return f"{len(self.items)} journal{'' if len(self.items) == 1 else 's'}"

    def suggested_account(self, existing: list[dict]) -> dict | None:
        for account in existing:
            if account["kind"] == self.kind and (
                account["label"].casefold() == (self.label or "").casefold()
            ):
                return account
        return None

    def starting_values(self) -> dict:
        """Values to pre-fill for a new account. Never the balance: it goes out of date."""
        journal = self.items[-1].journal
        plan, calculation = journal["plan"], journal.get("calculation")
        risk = plan.get("risk") if isinstance(plan.get("risk"), dict) else {}
        calculation = calculation if isinstance(calculation, dict) else {}
        values = {"kind": self.kind, "label": self.label}
        if isinstance(currency := journal["instrument"].get("account_currency"), str):
            values["currency"] = currency
        for name, value in (
            ("risk", risk.get("risk_percent")),
            ("margin", calculation.get("max_margin_fraction")),
        ):
            if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
                values[name] = f"{value * 100 if name == 'margin' else value:g}"
        return values


@dataclass(frozen=True)
class Scan:
    read: int = 0
    groups: list[Group] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def unassigned(self) -> int:
        return sum(len(group.items) for group in self.groups)


def classify(label: str | None) -> tuple[str, str | None, str | None]:
    """Return a group's title and the account kind and name it suggests, if any."""
    text = " ".join((label or "").split())
    lowered = text.lower()
    if not text:
        return "no account label", None, None
    if lowered == "live":
        return 'labelled "live"', "live", "Main"
    if lowered.startswith("paper") and not _DOUBT.search(lowered):
        if (match := re.fullmatch(r"paper-([a-z0-9][a-z0-9-]{0,15})", lowered)) is None:
            return 'labelled "paper", in any spelling', "paper", "Main"
        name = match[1].replace("-", " ")
        if name == "main":
            return 'labelled "paper", in any spelling', "paper", "Main"
        return f'labelled "{lowered}"', "paper", name.title()
    if (match := _NAMED_LABEL.fullmatch(lowered)) and not _DOUBT.search(match[1]):
        name = match[1].replace("-", " ")
        # Short names are nearly always abbreviations, such as US or TWR.
        name = name.upper() if len(name) <= 3 else name.title()
        return f'labelled "{lowered}"', "live", name
    return f'labelled "{text}"', None, None


def scan(known: set[str] | None = None) -> Scan:
    """Read every file in the journal folder and group those without a known account."""
    if known is None:
        known = accounts.known_keys()
    paths = journals.journal_paths()
    problems = [
        f"{path.name}: the name must look like YYMMDD-HHMM-symbol.json"
        for path in sorted(Path(journals.JOURNAL_DIR).glob("*.json"))
        if path not in paths
    ]
    read, seen, waiting = 0, {}, defaultdict(list)
    for path in paths:
        try:
            raw = path.read_bytes()
            journal = journals.read_journal(path)
        except (OSError, ValueError) as error:
            problems.append(f"{path.name}: {error}")
            continue
        read += 1
        if other := seen.get(journal["trade_id"]):
            problems.append(f"{path.name}: has the same trade ID as {other}")
        seen[journal["trade_id"]] = path.name
        account_id = journals.account_id_of(journal)
        if account_id in known:
            continue
        title, kind, name = classify(journal["metadata"].get("account_type"))
        if account_id:
            title += ", from an account ARIA no longer has"
        waiting[(title, kind, name)].append(Found(path, journal, raw))
    groups = [Group(title, items, kind, name) for (title, kind, name), items in waiting.items()]
    order = {"live": 0, "paper": 1}
    groups.sort(
        key=lambda group: (
            order.get(group.kind, 2 if group.title.startswith("no account label") else 3),
            -len(group.items),
            group.title,
        )
    )
    return Scan(read, groups, problems)


def describe(group: Group) -> str:
    """Return the evidence shown when asking which account a group belongs to."""
    symbols, sizes, days, closed = set(), set(), [], []
    statuses = defaultdict(int)
    currency = ""
    for item in group.items:
        journal = item.journal
        symbols.add(journal["instrument"]["symbol"])
        currency = str(journal["instrument"].get("account_currency") or "")
        risk = journal["plan"].get("risk")
        size = risk.get("account_size") if isinstance(risk, dict) else None
        if isinstance(size, int | float):
            sizes.add(size)
        try:
            days.append(date.fromisoformat(journal["metadata"].get("date")))
        except (TypeError, ValueError):
            pass
        status = str(journal["execution"].get("status"))
        statuses[status] += 1
        result = journal.get("result")
        net = result.get("net_pnl") if isinstance(result, dict) else None
        if status == journals.STATUS_CLOSED and isinstance(net, int | float):
            closed.append(net)
    facts = [", ".join(sorted(symbols))]
    if sizes:
        facts.append("sized on " + ", ".join(f"{size:,.0f}" for size in sorted(sizes)) + f" {currency}")
    if days:
        first, last = min(days), max(days)
        facts.append(f"{first:%d %b}" + (f" to {last:%d %b}" if first != last else ""))
    counts = []
    for status, count in sorted(statuses.items()):
        if status == journals.STATUS_PLANNED:
            counts.append(f"{count} open plan{'' if count == 1 else 's'}")
        elif status == journals.STATUS_LIVE:
            counts.append(f"{count} live position{'' if count == 1 else 's'}")
        elif status == journals.STATUS_CLOSED:
            counts.append(f"{count} closed ({sum(closed):+,.2f} {currency})")
        else:
            counts.append(f"{count} {status.replace('_', ' ')}")
    return f"{' · '.join(facts)}\n{' · '.join(counts)}"


def describe_one(item: Found) -> str:
    journal = item.journal
    plan = journal["plan"]

    def price(section: str, name: str):
        values = plan.get(section)
        value = values.get(name) if isinstance(values, dict) else None
        return "?" if value is None else value

    return (
        f"{journal['trade_id']}  {journal['instrument']['symbol']} {plan.get('direction') or '?'}\n"
        f"entry {price('entry', 'planned_price')}, stop {price('stop', 'price')}, "
        f"target {price('target', 'price')}\n"
        f"{describe(Group('', [item]))}"
    )


def _with_account(item: Found, account_key: str) -> bytes:
    """Return the file with the account recorded, changing nothing else in it."""
    expected = {
        **item.journal,
        "metadata": {**item.journal["metadata"], "account_id": account_key},
    }
    text = item.raw.decode("utf-8")
    if "account_id" not in item.journal["metadata"]:
        # Add a line instead of rewriting, so the user's formatting and numbers stay as typed.
        edited, count = re.subn(
            r'("metadata"\s*:\s*\{)(\s*)(?=")',
            lambda match: f'{match[1]}{match[2]}"account_id": "{account_key}",{match[2] or " "}',
            text,
        )
        if count == 1:
            try:
                if json.loads(edited) == expected:
                    return edited.encode("utf-8")
            except ValueError:
                pass
    return journals.dump(expected).encode("utf-8")


def assign(items: list[Found], account_key: str) -> tuple[int, list[str]]:
    """Record the account in each file, keeping a copy of the original first.

    Returns how many were saved and why any were left alone.
    """
    accounts.retrieve_active_account(account_key)  # refuses an account that doesn't exist
    saved, problems = 0, []
    folder = Path(journals.JOURNAL_DIR)
    stamp = datetime.now(timezone.utc).strftime("%y%m%d-%H%M%S-%f")
    backup = folder / "backups" / f"{stamp}-assign"
    with journals.write_lock():
        for item in items:
            try:
                if item.path.read_bytes() != item.raw:
                    problems.append(f"{item.path.name}: it changed, so it was left alone")
                    continue
                updated = _with_account(item, account_key)
                backup.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item.path, backup / item.path.name)
                temporary = item.path.with_name(f".{item.path.name}.tmp")
                temporary.write_bytes(updated)
                shutil.copymode(item.path, temporary)
                os.replace(temporary, item.path)
            except (OSError, ValueError) as error:
                problems.append(f"{item.path.name}: {error}")
                continue
            saved += 1
    return saved, problems
