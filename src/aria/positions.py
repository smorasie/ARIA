"""Answer "what's open?" from the journals, so the model can't misremember it."""

import re

from aria import journal as journals

_ASK = (
    r"(?:(?:can|could|would) you )?(?:please )?"
    r"(?:(?:show|list|view|display|see|check)(?: me)?|what(?: are|'s| is| about)?)?"
)
# Any mention of what's open. Missing one lets the model answer from memory.
_ABOUT = re.compile(
    r"\b(?:positions?|postions?|posistions?|open plans?|(?:live|open) (?:trades?|plans?)"
    r"|aria live)\b|\bwhat(?:'s| is| do i have) (?:open|live)\b",
    re.IGNORECASE,
)
# Messages that ask for something to be done, or about sizing and results, not what's open.
_NOT_A_LOOK = re.compile(
    r"\b(?:close[ds]?|closing|exit(?:ed)?|got (?:out|in)|stopped|go(?:ing)? live|back to|delete"
    r"|skip|not tak\w*|didn'?t|move|size|sizing|entry|stop|target|risk|rules?|add|save|plan a"
    r"|best|win|results?|performance|insights?|stats|should|why|what is a)\b",
    re.IGNORECASE,
)
# A reply from the model that states what is open, which only the journals can know.
CLAIM = re.compile(
    r"\b(?:you (?:have|'ve got|currently have|hold)|there (?:is|are))\b[^.\n]*"
    r"\b(?:live|open)\b[^.\n]*\b(?:positions?|trades?|plans?)\b",
    re.IGNORECASE,
)
_ONE = re.compile(
    rf"(?:{_ASK}(?: (?:my|the))?(?: [a-z]+)? )?(?P<id>{journals.TRADE_ID})\s*[?.!]*",
    re.IGNORECASE,
)


def answer(text: str, account_id: str) -> str | None:
    """Return the reply if ``text`` asks about open trades or one trade, else ``None``."""
    words = " ".join(text.split())
    if match := _ONE.fullmatch(words):
        return _one(match["id"], account_id)
    asks = _ABOUT.search(words) and not _NOT_A_LOOK.search(words) and not re.search(r"\d", words)
    return listing(account_id) if asks else None


def _line(journal: dict) -> str:
    plan, execution = journal["plan"], journal["execution"]
    live = execution["status"] == journals.STATUS_LIVE
    size = execution.get("quantity") if live else plan["risk"].get("planned_position_size")
    price = execution.get("actual_entry")
    entry = f"entry {price:g}" if price else f"planned entry {plan['entry']['planned_price']:g}"
    text = (
        f"{journal['trade_id']}  {journal['instrument']['symbol']} {plan['direction']}, "
        f"{size} contract(s), {entry}, stop {plan['stop']['price']:g}, "
        f"target {plan['target']['price']:g}"
    )
    opened = journals.trade_times(journal)[0]
    if live and opened:
        text += f", opened {opened:%d %b %H:%M} UTC"
    return text


def listing(account_id: str) -> str:
    lines = []
    for title, found in (
        ("Live positions", journals.live_journals(account_id)),
        ("Open plans (not opened yet)", journals.planned_journals(account_id)),
    ):
        lines.append(f"{title}: {len(found) or 'none'}")
        lines += [f"  {_line(journal)}" for journal in found]
    return "\n".join(lines)


def _one(trade_id: str, account_id: str) -> str:
    try:
        journal = journals.load_journal(trade_id)
        journals.require_account(journal, account_id)
        status = journal["execution"]["status"]
        word = {"planned": "Open plan", "live": "Live position"}.get(
            status, status.replace("_", " ").capitalize() + " trade"
        )
        line = _line(journal)
        net = journal.get("result", {}).get("net_pnl")
        if net is not None:
            line += f", result {net:+,.2f} {journal['instrument']['account_currency']}"
        return f"{word}: {line}"
    except (ValueError, LookupError, RuntimeError, OSError, KeyError, TypeError) as error:
        return f"I couldn't show that: {error}"
