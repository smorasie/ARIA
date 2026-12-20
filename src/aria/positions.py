"""Answer "what's open?" from the journals, so the model can't misremember it."""

import re

from aria import forex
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
# Every word of a "what's open?" question is one of these. Anything else in the message,
# such as a symbol, a price or "plan me", means it is asking for something different.
_LOOKING_WORDS = frozenset(
    """a all an and any anything are aria at can check could current currently display do
    for got have hello hey hi how i in is list live many me moment my now ok okay on open
    or plan plans please pos position positions posistion posistions postion postions right
    running see show so still tell the then there these those trade trades view what
    what's whats which would you""".split()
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
    said = re.findall(r"[^\s?.!,:]+", words.casefold().replace("’", "'"))
    asks = _ABOUT.search(words) and _LOOKING_WORDS.issuperset(said)
    # "plan a position" asks for sizing; "open plans" asks what is waiting.
    if re.search(r"\bplan(?: me)?(?: a| an| the| my)?(?: new)? (?:position|trade)\b", words, re.IGNORECASE):
        return None
    return listing(account_id) if asks else None


def _line(journal: dict) -> str:
    plan, execution = journal["plan"], journal["execution"]
    live = execution["status"] == journals.STATUS_LIVE
    size = execution.get("quantity") if live else plan["risk"].get("planned_position_size")
    price = execution.get("actual_entry")
    entry = f"entry {price:g}" if price else f"planned entry {plan['entry']['planned_price']:g}"
    text = (
        f"{journal['trade_id']}  {journal['instrument']['symbol']} {plan['direction']}, "
        f"{forex.size_text(journal, size)}, {entry}, stop {plan['stop']['price']:g}, "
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
