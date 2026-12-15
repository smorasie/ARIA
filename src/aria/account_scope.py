"""Which account a message is about, and the summary of every account.

A chat works on one account. Python decides that from the chat, never from the model:
this module only spots when the user's own words point at a different account.
"""

import re

from aria import account_repository as accounts
from aria import analysis

_ABOUT = (
    r"(?:account|balance|expectancy|performance|stats|statistics|win ?rate|p&l|pnl"
    r"|profit|trades?|results|plans?|journals?)"
)
# Names that are also everyday trading words only count next to a word like "account".
_EVERYDAY = {
    "main", "test", "new", "old", "day", "swing", "scalp", "scalping", "futures",
    "forex", "one", "two", "all", "risk", "long", "short", "demo", "trend", "open",
}
_ACCOUNTS_QUESTION = re.compile(
    r"\b(?:what|which|list|show|compare|how many)\b[^.!?\n]*\baccounts\b"
    r"|\b(?:per|each|every|by|across all|all(?: my)?) accounts?\b"
    r"|\bcompare\b[^.!?\n]*\b(?:paper|live)\b"
    r"|\b(?:paper or live|live or paper)\b",
    re.IGNORECASE,
)
_NEW_ACCOUNT = re.compile(
    r"\b(?:add|create|set ?up|make|register|open(?= (?:a |an )?(?:new|another)\b))"
    r"(?: (?:my|the))?(?: (?:a|an|another|new|second|live|paper))+ account\b(?! (?:size|balance|is)\b)",
    re.IGNORECASE,
)


_ADMIN_REQUEST = re.compile(
    r"\b(?:remove|delete|erase|wipe|archive|unarchive|restore|reset|get rid of)"
    r"(?: (?!journals?\b|plans?\b|trades?\b)[\w-]+){0,4} accounts?\b"
    r"|\b(?:restore|unarchive|bring back|get back)(?: (?:my|the|reset|archived|old))* journals\b",
    re.IGNORECASE,
)


def is_admin_request(text: str) -> bool:
    return bool(_ADMIN_REQUEST.search(text))


def is_accounts_question(text: str) -> bool:
    return bool(_ACCOUNTS_QUESTION.search(text))


def is_new_account_request(text: str) -> bool:
    return bool(_NEW_ACCOUNT.search(text))


def other_account_named(text: str, own: dict, found: list[dict]) -> str | None:
    """Return the other account the text names, or ``None`` if it's about this one."""
    # Bullet points are trade notes, and may mention any account.
    words = "\n".join(
        line for line in text.casefold().splitlines() if not re.match(r"\s*[-*•]\s", line)
    )
    own_name = own["label"].casefold()
    own_named = False
    for account in found:
        label = account["label"].casefold()
        name = r"[\W_]+".join(map(re.escape, re.split(r"[\W_]+", label)))
        is_own = account["account_key"] == own["account_key"]
        matched = re.search(rf"\b{account['kind']}[\W_]+{name}\b", words)
        if not matched and (is_own or label != own_name):
            matched = re.search(rf"\b{name} {_ABOUT}\b|\baccount {name}\b", words)
            if not matched and len(label) >= 3 and label not in _EVERYDAY:
                matched = re.search(rf"\b{name}\b", words)
        if not matched:
            continue
        if not is_own:
            return accounts.display_name(account)
        own_named = True
    if own_named:
        return None
    for match in re.finditer(rf"\b(live|paper)(?: trading)? {_ABOUT}\b", words):
        if match[1] != own["kind"]:
            return f"a {match[1].upper()} account"
    return None


def accounts_summary(current: str | None = None) -> str:
    """List every account with its own results. Paper and live are never added together."""
    found = accounts.list_accounts()
    if not found and not accounts.archived_accounts():
        return "No accounts are set up yet."
    data = analysis.load_journal_data()
    lines = ["### Accounts"]
    for account in sorted(found, key=lambda item: item["kind"] != "live"):
        currency = account["account_currency"]
        view = analysis.overview(data.for_account(account["account_key"]), currency)
        here = "  (this chat)" if account["account_key"] == current else ""
        lines.append(f"{accounts.display_name(account)}{here}")
        lines.append(
            f"  Balance {account['account_size']:,.2f} {currency}, "
            f"risk {account['risk_fraction'] * 100:g}%, "
            f"margin cap {account['max_margin_fraction'] * 100:g}%"
        )
        start = account["start_balance"]
        started = "" if start is None else f"Started {start:,.2f} {currency}, "
        lines.append(f"  {started}{accounts.change_text(account)}")
        if view.summary:
            lines.append(
                f"  {view.summary.trades} closed, all-time trade net {view.summary.total:+,.2f} {currency}"
            )
        else:
            lines.append("  No closed trades")
    if archived := accounts.archived_accounts():
        names = ", ".join(accounts.display_name(account) for account in archived)
        lines.append(f"Archived, not counted: {names}")
    if loose := data.unassigned(accounts.known_keys()):
        noun = "journal" if loose == 1 else "journals"
        lines.append(f"Unassigned: {loose} {noun}, not counted in any account")
    return "\n".join(lines)
