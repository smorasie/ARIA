"""Read instrument details from a message, so the model can't lose or reject any.

Accepts plain words ("tick size 0.25"), ``key: value`` lists and pasted JSON.
Anything that isn't needed is ignored.
"""

import re

from aria.currencies import ISO_4217

# What must be known before a futures contract can be saved, in the order it is asked.
REQUIRED = {
    "quote_currency": "the currency it is priced in",
    "contract_multiplier": "the contract multiplier",
    "tick_size": "the tick size",
    "margin": "the margin per contract",
}
_NUMBER = r"[$£€]?\s*(\d+(?:,\d{3})*(?:\.\d+)?)"
# Between a label and its value: quotes, colons, "is", "of" and the like.
_GAP = r"[\s\"':=]*(?:(?:is|of)\s+)?"
_FIELDS = {
    "quote_currency": rf"(?:quote[ _]currency|priced in){_GAP}([A-Za-z]{{3}})\b",
    "contract_multiplier": rf"multiplier{_GAP}{_NUMBER}",
    "tick_size": rf"\btick(?:[ _]size)?{_GAP}{_NUMBER}",
    "margin": (
        r"(?:initial[ _]margin|margin[ _]initial|margin[ _]details|\bmargin)"
        rf"(?: per contract)?{_GAP}{_NUMBER}"
    ),
    "commission": rf"commission{_GAP}{_NUMBER}",
    "slippage_ticks": rf"slippage(?:[ _]ticks)?{_GAP}(\d+)",
    "name": r"\bname\b[\"']?\s*[:=]?\s*[\"']?([A-Za-z][^\",\n}]*)",
    "exchange": rf"\bexchange[\"']?\s*[:=]{_GAP}([A-Za-z]+)",
}
_SYMBOL_FIELD = re.compile(r"[\"']symbol[\"']\s*:\s*[\"']([A-Za-z0-9_-]+)[\"']")
_LEADING_SYMBOL = re.compile(
    r"^\s*(?:(?:add|save)\s+(?:instrument\s+)?)?[\"']?([A-Z][A-Z0-9]{0,7})[\"']?(?=\s*[:,{]|\s)"
)
_BARE = re.compile(rf"\s*(?:{_NUMBER}|([A-Za-z]{{3}}))\s*")


def read(text: str, expected: str | None = None, missing: list[str] | None = None) -> dict | None:
    """Return the instrument details in ``text``, or ``None`` if it isn't giving any.

    ``expected`` is the symbol ARIA is waiting to hear about. When only one field is
    ``missing``, a bare value answers it.
    """
    if text.rstrip().endswith("?"):
        return None
    found = {}
    for field, pattern in _FIELDS.items():
        if match := re.search(pattern, text, re.IGNORECASE):
            found[field] = match[1].strip()
    if not found and missing and len(missing) == 1 and (bare := _BARE.fullmatch(text)):
        value = bare[2] if missing[0] == "quote_currency" else bare[1]
        if value:
            found[missing[0]] = value
    core = [field for field in found if field in REQUIRED]
    named = _SYMBOL_FIELD.search(text) or _LEADING_SYMBOL.search(text)
    symbol = named[1].upper() if named and named[1].upper() not in ISO_4217 else expected
    if not symbol or not core or (not expected and len(core) < 2):
        return None
    return {"symbol": symbol.upper(), **found}
