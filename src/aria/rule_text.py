"""Turn plain English into a rule, without the model.

The whole sentence has to be understood. Part of a sentence is never saved as a rule:
then the user picks from the menu or keeps their words as a yes or no rule.
"""

import re
from dataclasses import dataclass, field

from aria.rules import DAY_NAMES, plain
from aria.currencies import ISO_4217

_WORDS = {
    word: number
    for number, word in enumerate(
        "one two three four five six seven eight nine ten".split(), 1
    )
}
_N = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten)"
_MAX = (
    r"(?:(?:a )?max(?:imum)?(?: of)?|no more than|not more than|at most|up to|only|limit of"
    r"|(?:take |make |do |trade |have )?more than|(?:trade )?over) "
)
_PER_DAY = r"(?:a|per|each|every|in a|in one) day"
_PER_WEEK = r"(?:a|per|each|every|in a|in one) week"
_CODES = "|".join(sorted(code.lower() for code in ISO_4217))
_AMOUNT = (
    r"(?P<sign>[£$€])?(?P<amount>\d[\d,]*(?:\.\d+)?)"
    rf"(?P<unit> ?(?:%|percent|per cent|pounds|dollars|euros|(?:{_CODES})\b))?"
)
_CURRENCIES = {code.lower(): code for code in ISO_4217} | {
    "£": "GBP", "pounds": "GBP",
    "$": "USD", "dollars": "USD",
    "€": "EUR", "euros": "EUR",
}
_SCOPES = (
    (r"(?:on|for|in|across) (?:all|every|each)(?: of)?(?: my)? accounts?", "all"),
    (r"(?:on|for|in|across) (?:(?:all|every|each) )?(?:my )?live (?:accounts|trading)", "live"),
    (r"(?:on|for|in|across) (?:(?:all|every|each) )?(?:my )?paper (?:accounts|trading)", "paper"),
    (r"(?:on|for|in|across) every live account", "live"),
    (r"(?:on|for|in|across) every paper account", "paper"),
    (r"(?:on|for|in) this account", "this"),
    (r"(?:every account|all accounts)$", "all"),
)
_POSITIVE_OPENING = re.compile(
    r"^(?:(?:please|also|that|to|can you|could you|will you|would you"
    r"|i want to|i'd like to|i should|i must|i will) )+",
    re.IGNORECASE,
)
# Slips seen in real use, such as "at most 3 loses per day".
_SPELLING = (
    (re.compile(r"\b(?:loses|looses|losess|lossess|losse|loosses)\b", re.IGNORECASE), "losses"),
    (re.compile(r"\bloosing\b", re.IGNORECASE), "losing"),
    (re.compile(r"\b(per|a|each) dat\b", re.IGNORECASE), r"\1 day"),
    (re.compile(r" ?/ ?(day|week)\b", re.IGNORECASE), r" a \1"),
)
_EVERYTHING = re.compile(
    r" (?:on|for|across) (?:all|every|any) (?:instruments?|symbols?|markets?|strateg(?:y|ies))$",
    re.IGNORECASE,
)
_KEEP_TO = re.compile(r"^(?:keep|limit|restrict|cap|hold) (?:me|myself) (?:to|at) ", re.IGNORECASE)
_NEGATIVE_OPENING = re.compile(
    r"^(?:warn me (?:if|when) i(?:'m| am)?|alert me (?:if|when) i(?:'m| am)?"
    r"|don'?t let me|do not let me|stop me(?: from)?|never|don'?t|do not"
    r"|i (?:can't|cannot|can not|mustn't|must not|shouldn't|should not|won't)) ",
    re.IGNORECASE,
)
# After "don't" only something forbidden makes sense. Otherwise "don't trade between
# 12:00 and 13:00" would be saved as "only trade between 12:00 and 13:00".
_FORBIDDEN = re.compile(
    r"\b(?:more than|more contracts|over|above|beyond|longer than|bigger|larger|without|exceed|break"
    r"|trade after|trade within|trade on|trading on|a strategy|new strategy|unknown strategy)\b"
)
_REQUIRED = re.compile(
    r"\b(?:only|always|between|from|wait|pause|stick|stay|keep to|min|minimum|max|maximum"
    r"|at most|at least|up to|no|not more|respect|follow|every trade)\b"
)
# Without "don't", these would mean the opposite of the rule they look like.
_NEEDS_NEGATION = re.compile(r"(?:trade|trading) (?:on|without|after|within)\b")


@dataclass
class Draft:
    """What was understood. A missing limit is asked for."""

    metric: str
    params: dict = field(default_factory=dict)
    scope: str | None = None


def _count(text: str) -> int:
    return _WORDS.get(text) or int(text)


def take_scope(text: str) -> tuple[str, str | None]:
    """Split "for all accounts" and the like from a rule."""
    for pattern, scope in _SCOPES:
        if match := re.search(rf"(?:^|,? ){pattern}\b", text, re.IGNORECASE):
            return " ".join(f"{text[:match.start()]} {text[match.end():]}".split()), scope
    return text, None


def names_in(text: str) -> list[str]:
    if "," in text:
        separator = r"\s*[,;]\s*(?:(?:and|or)\b\s*)?|\s+(?:and|or)\s+(?=[^,]*$)"
    else:
        separator = r"\s*(?:;|&|\band\b|\bor\b)\s*"
    parts = re.split(separator, text, flags=re.IGNORECASE)
    return [part.strip(" .'\"") for part in parts if part.strip(" .'\"")]


def weekdays_in(text: str) -> list[int] | None:
    """Return the days named, such as "Monday to Thursday", or ``None``."""
    index = {name.lower(): number for number, name in enumerate(DAY_NAMES)}
    index |= {f"{name.lower()}s": number for number, name in enumerate(DAY_NAMES)}
    index |= {name[:3].lower(): number for number, name in enumerate(DAY_NAMES)}
    lowered = text.lower().strip()
    if lowered in ("weekdays", "on weekdays"):
        return list(range(5))
    if span := re.fullmatch(r"([a-z]+) ?(?:to|through|-) ?([a-z]+)", lowered):
        first, last = index.get(span[1]), index.get(span[2])
        if first is not None and last is not None:
            return [(first + step) % 7 for step in range((last - first) % 7 + 1)]
    named = [index.get(name) for name in names_in(lowered)]
    return named if named and None not in named else None


def _amount(match: re.Match) -> dict:
    """Return a percent or money limit, or nothing if the user didn't say which."""
    value = float(match["amount"].replace(",", ""))
    value = int(value) if value.is_integer() else value
    unit = (match["unit"] or "").strip().lower()
    if unit in ("%", "percent", "per cent"):
        # "£2%" makes no sense, so it is asked for.
        return {} if match["sign"] else {"unit": "pct", "limit": value}
    if currency := _CURRENCIES.get(match["sign"] or unit):
        return {"unit": "money", "limit": value, "currency": currency}
    return {}


def _counted(low: str) -> Draft | None:
    for period, metric, per in (("day", "trades_day", _PER_DAY), ("week", "trades_week", _PER_WEEK)):
        for pattern in (
            rf"(?:{_MAX})?{_N} (?:trades?|times) {per}(?: max(?:imum)?)?",
            rf"max(?:imum)? trades {per}(?: is| of|:)? {_N}",
            rf"(?:trade )?{_MAX}{_N} times {per}",
            rf"(?:take |make )?{_MAX}{_N} trades (?:this|in the) {period}",
        ):
            if found := re.fullmatch(pattern, low):
                return Draft(metric, {"limit": _count(found[1])})
    labelled = (
        ("trades_day", "trades?", _PER_DAY),
        ("trades_week", "trades?", _PER_WEEK),
        ("losses_day", "(?:loss|losses|losing trades?)", _PER_DAY),
    )
    for metric, noun, per in labelled:
        for pattern in (
            rf"{noun} {per}(?: is| are| of)? ?[:=-]? ?(?:{_MAX})?{_N}(?: {noun}| times)?(?: {per})?(?: max(?:imum)?)?",
            rf"max(?:imum)? {noun} {per}(?: is| of)? ?:? ?{_N}",
            rf"(?:{_MAX})?{_N} {noun} {per}(?: max(?:imum)?)?",
        ):
            if found := re.fullmatch(pattern, low):
                return Draft(metric, {"limit": _count(found[1])})
    patterns = (
        ("losses_row", rf"(?:stop(?: trading)? after|no (?:new )?trad(?:es?|ing) after|{_MAX}) ?{_N} (?:loss|losses) in a row(?: {_PER_DAY}| that day)?"),
        ("losses_day", rf"(?:stop(?: trading)? after|no (?:new )?trad(?:es?|ing) after|trade after|{_MAX}) ?{_N} (?:loss|losses|losing trades?)(?: {_PER_DAY}| in the day| today)?"),
        ("cooldown", rf"(?:wait|pause|take a break(?: of| for)?|no trad(?:es?|ing) for|trade within) ?{_N} (?:minutes?|mins?) (?:after|of) (?:a|each|any|every) loss"),
        ("contracts", rf"(?:trade )?{_MAX}{_N} contracts?(?: (?:per|a|on a|in a|each) trade| at once)?"),
    )
    for metric, pattern in patterns:
        if found := re.fullmatch(pattern, low):
            return Draft(metric, {"limit": _count(found[1])})
    hold = (
        r"(?:hold|stay in|keep|be in)(?: (?:a |my )?(?:trades?|positions?))?(?: open)?"
        r"(?: for)? (?:no longer than|no more than|longer than|more than|at most|max(?:imum)?)"
    )
    if found := re.fullmatch(rf"{hold} {_N} (minutes?|mins?|hours?)", low):
        return Draft("hold", {"limit": _count(found[1]) * (60 if "hour" in found[2] else 1)})
    return None


def _amounts(low: str) -> Draft | None:
    over = r"(?:of |is |: ?|to )?"
    for word, metric, per in (("daily", "loss_day", _PER_DAY), ("weekly", "loss_week", _PER_WEEK)):
        for pattern in (
            rf"(?:max(?:imum)? )?{word} (?:loss|loss limit|drawdown)(?: limit)? {over}{_AMOUNT}",
            rf"(?:max(?:imum)? )?{_AMOUNT} {word} loss(?: limit)?",
            rf"(?:lose |losing )?{_MAX}{_AMOUNT} {per}",
            rf"lose {_MAX}{_AMOUNT} {per}",
            rf"max(?:imum)? loss {over}{_AMOUNT} {per}",
            rf"loss(?:es)? {per} ?:? ?(?:{_MAX})?{_AMOUNT}(?: {per})?",
        ):
            if (found := re.fullmatch(pattern, low)) and re.search(r"\b(?:los|drawdown)", low):
                return Draft(metric, _amount(found))
    each = r"(?:per|on a|on any|on one|a|each|in a) (?:single )?trade"
    for metric, patterns in (
        ("loss_trade", (
            rf"lose {_MAX}{_AMOUNT} {each}",
            rf"max(?:imum)? loss {over}{_AMOUNT} {each}",
            rf"max(?:imum)? loss {each} {over}{_AMOUNT}",
            rf"no (?:single )?loss (?:bigger|larger|more|over|above)(?: than)? {_AMOUNT}",
        )),
        ("risk", (
            rf"(?:risk|risking) (?:{_MAX}|above |max )?{_AMOUNT}(?: {each})?",
            rf"max(?:imum)? risk(?: {each})? {over}{_AMOUNT}(?: {each})?",
            rf"(?:{_MAX})?{_AMOUNT} (?:risk|max risk)(?: {each})?",
            rf"risk (?:{each} )?limit {over}{_AMOUNT}",
            rf"risk {each} ?:? ?(?:{_MAX})?{_AMOUNT}(?: {each})?",
        )),
        ("margin", (
            rf"(?:use )?(?:{_MAX})?{_AMOUNT} (?:of |as )?margin",
            rf"max(?:imum)? margin(?: used)? {over}{_AMOUNT}",
            rf"margin (?:{_MAX}|under |below ){_AMOUNT}",
        )),
    ):
        for pattern in patterns:
            if found := re.fullmatch(pattern, low):
                return Draft(metric, _amount(found))
    if re.fullmatch(
        r"(?:no|lose more than|no loss(?:es)?|a loss|losses?|losing)(?: loss(?:es)?)?"
        r"(?: (?:bigger|larger|more))?(?: than| over| above)? my (?:risk|risk limit|max risk)"
        r"(?: (?:on a|per|in a) trade)?",
        low,
    ):
        return Draft("loss_trade", {"unit": "account"})
    own = r"(?:stay (?:within|under|inside)|keep (?:to|within)|stick to|(?:go|going|risk|risking)?(?: ?(?:above|over|more than|beyond|no more than))|break|exceed|respect)"
    if re.fullmatch(rf"{own} (?:my|the account'?s?) (?:risk|risk limit|max risk)(?: per trade)?", low):
        return Draft("risk", {"unit": "account"})
    if re.fullmatch(rf"{own} (?:my|the account'?s?) margin(?: cap| limit)?", low):
        return Draft("margin", {"unit": "account"})
    return None


def _fixed(low: str) -> Draft | None:
    if re.fullmatch(
        r"(?:always |every trade (?:must |needs to )?)?(?:use|have|has|set|needs) a stop(?:[ -]?loss)?"
        r"(?: on every trade)?|(?:no trad(?:es?|ing)|trade) without a stop(?:[ -]?loss)?|always a stop",
        low,
    ):
        return Draft("stop")
    if re.fullmatch(
        r"(?:stick to|keep to|follow) (?:the |my )?planned (?:size|contracts)"
        r"|(?:trade |no )?more contracts than(?: i)? planned"
        r"|(?:no )?(?:siz(?:e|ing)|go(?:ing)?|trade) (?:bigger|larger|above|over)(?: than)?"
        r"(?: my| the)? plan(?:ned(?: size)?)?",
        low,
    ):
        return Draft("size_plan")
    number = r"(\d+(?:\.\d+)?)"
    for pattern in (
        rf"(?:min(?:imum)?|at least) (?:a )?{number} ?r",
        rf"(?:min(?:imum)? )?(?:reward(?: to |:|-to-| / |/)risk|r:r|rr)(?: ratio)? (?:of |at least |is )?{number}(?::1| ?r)?",
        rf"(?:min(?:imum)?|at least) {number}(?::1| to 1)(?: reward(?: to |:)risk)?",
    ):
        if found := re.fullmatch(pattern, low):
            value = float(found[1])
            return Draft("min_rr", {"limit": int(value) if value.is_integer() else value})
    return None


def _times_and_days(low: str) -> Draft | None:
    clock = r"(\d{1,2}:\d{2})"
    if found := re.fullmatch(
        rf"(?:only )?(?:trade |open trades |trading )?(?:only )?(?:between|from) {clock}"
        rf" ?(?:and|to|-|until|till) ?{clock}(?: utc)?",
        low,
    ):
        return Draft("hours", {"start": found[1], "end": found[2]})
    if found := re.fullmatch(r"only trade(?: on)? (.+)|trade only(?: on)? (.+)", low):
        if (days := weekdays_in(found[1] or found[2])) is not None:
            return Draft("days", {"days": days})
    if found := re.fullmatch(r"(?:no trad(?:es?|ing)|trade|trading) on (.+)", low):
        if (off := weekdays_in(found[1])) is not None:
            return Draft("days", {"days": [day for day in range(7) if day not in off]})
    return None


def _allowed(text: str, symbols: list[str], strategies: list[str]) -> Draft | None:
    if re.fullmatch(
        r"(?:(?:suddenly )?(?:use|using) )?a(?:n)? (?:new |unknown )?strategy"
        r"(?: (?:that(?:'s| is) )?(?:not|isn'?t) (?:mentioned|listed|on my list|allowed))?"
        r"|only (?:use |trade )?(?:my )?(?:listed|allowed|approved) strategies",
        text, re.IGNORECASE,
    ):
        return Draft("strategy")
    def named(words: str) -> list[str]:
        # "Support and resistance" can be one strategy's name.
        whole = plain(words) in {plain(name) for name in [*symbols, *strategies]}
        return [words] if whole else names_in(words)

    start = r"(?:only |allowed )(?:use |trade |take )?(?:the |these )?"
    for metric, noun in (("strategy", r"(?:strategies|strategy|setups?)"), ("instrument", r"(?:instruments?|symbols?)")):
        for pattern in (rf"{start}{noun}(?::| are)? (.+)", rf"{start}(.+) {noun}"):
            if found := re.fullmatch(pattern, text, re.IGNORECASE):
                return Draft(metric, {"values": named(found[1])})
    if found := re.fullmatch(r"(?:only (?:trade|use|take)|trade only) (.+)", text, re.IGNORECASE):
        # Without the word "strategy", it must match names ARIA already knows.
        values = named(found[1])
        for metric, known in (("instrument", symbols), ("strategy", strategies)):
            if values and {plain(value) for value in values} <= {plain(name) for name in known}:
                return Draft(metric, {"values": values})
    return None


def _rule(text: str, symbols: list[str], strategies: list[str]) -> Draft | None:
    low = text.lower()
    return (
        _counted(low)
        or _times_and_days(low)
        or _fixed(low)
        or _amounts(low)
        or _allowed(text, symbols, strategies)
    )


def parse(text: str, symbols: list[str], strategies: list[str]) -> Draft | None:
    """Return the rule in a sentence, or ``None`` if any of it wasn't understood."""
    text = " ".join(text.replace("’", "'").split()).strip(" .!?:,-")
    for pattern, right in _SPELLING:
        text = pattern.sub(right, text)
    cleaned, scope = take_scope(text)
    cleaned = _EVERYTHING.sub("", cleaned)
    said = _POSITIVE_OPENING.sub("", cleaned.strip(" .!?:,-"))
    if kept := _KEEP_TO.match(said):
        # "Keep me to 3 trades a day" sets a maximum.
        rest = said[kept.end():]
        own_limit = re.match(r"my (?:risk|margin)\b", rest, re.IGNORECASE)
        said = f"{'stay within' if own_limit else 'max'} {rest}"
    candidate = _NEGATIVE_OPENING.sub("", said)
    low, negated = candidate.lower(), candidate != said
    if negated and (not _FORBIDDEN.search(low) or _REQUIRED.search(low)):
        return None
    if not negated and _NEEDS_NEGATION.match(low):
        return None
    if draft := _rule(candidate, symbols, strategies):
        draft.scope = scope
        return draft
    if tail := re.fullmatch(r"(.+) (?:on|for|with|when i trade) (.+)", candidate, re.IGNORECASE):
        for key, known in (("only_symbol", symbols), ("only_strategy", strategies)):
            for name in known:
                if plain(name) == plain(tail[2]):
                    if draft := _rule(tail[1], symbols, strategies):
                        draft.params[key] = name
                        draft.scope = scope
                        return draft
    return None
