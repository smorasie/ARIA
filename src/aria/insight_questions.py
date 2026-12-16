"""Spot questions that insights answer, so the model never judges which is best."""

import re
from dataclasses import dataclass
from datetime import date

from aria import periods
from aria.periods import ALL_TIME, Period

OVERVIEW, ACCOUNTS, STRATEGY, TIME, INSTRUMENT, HOLDING, PATTERNS, HABITS = (
    "overview", "accounts", "strategy", "time", "instrument", "holding", "patterns", "habits",
)
SECTIONS = (ACCOUNTS, STRATEGY, TIME, INSTRUMENT, HOLDING, PATTERNS, HABITS)
SHOW_GROUPS, EDIT_GROUPS, CLEAR_GROUPS = "show groups", "edit groups", "clear groups"

_WORDS = {
    "accounts": ACCOUNTS, "account": ACCOUNTS,
    "strategy": STRATEGY, "strategies": STRATEGY,
    "time": TIME, "times": TIME,
    "instrument": INSTRUMENT, "instruments": INSTRUMENT,
    "holding": HOLDING, "hold": HOLDING,
    "patterns": PATTERNS, "correlations": PATTERNS,
    "habits": HABITS, "mistakes": HABITS,
}
WORDS_HELP = "accounts, strategy, time, instrument, holding, patterns, habits, full or groups"


@dataclass(frozen=True)
class Request:
    topics: tuple[str, ...] = (OVERVIEW,)
    period: str | None = None  # exact words, else it is looked for in ``said``
    said: str = ""
    account_key: str | None = None
    kind: str | None = None
    groups: str | None = None
    error: str | None = None

    def when(self, today: date) -> Period:
        if self.period:
            try:
                return periods.parse(self.period, today)
            except ValueError as error:
                raise ValueError(f"{error} Or name a topic: {WORDS_HELP}.") from None
        return periods.find(self.said, today) if self.said else ALL_TIME


def from_words(words: list[str]) -> Request:
    """Read a command's words: topics first, then any period."""
    left = [word.lower() for word in words]
    if left and left[0] == "groups":
        action = {(): EDIT_GROUPS, ("show",): SHOW_GROUPS, ("clear",): CLEAR_GROUPS}.get(tuple(left[1:]))
        if action:
            return Request(groups=action)
        return Request(error="Use: groups, groups show or groups clear.")
    topics = []
    while left:
        if left[0] == "full":
            topics = list(SECTIONS)
        elif (topic := _WORDS.get(left[0])) is not None:
            if topic not in topics:
                topics.append(topic)
        else:
            break
        left.pop(0)
    return Request(tuple(topics) or (OVERVIEW,), period=" ".join(left) or None)


_JUDGE = (
    r"\b(?:best|better|worst|worse|winning|winner|strongest|weakest|stronger|weaker|top"
    r"|most profitable|(?:is|are) profitable|profitable|works?|working|worked|losing|successful"
    r"|perform(?:s|ing)?|outperform\w*|doing well|edge|makes? (?:me )?(?:the )?most)\b"
)
# These only count as judging in a question about the user: "good morning" isn't one.
_JUDGE_ME = (
    r"\b(?:good|bad|lose|loses|lost|win|wins|suits?|suited|matters?|matter|hurts?|hurting"
    r"|profit|money|focus|stop using|avoid|drop|stronger|improve)\b"
)
_STRATEGY = r"\b(?:strat\w*|stategy|stategies|startegy|setups?|set-ups?)\b"
_TIMES = (
    r"\b(?:times?|hours?|mornings?|afternoons?|evenings?|sessions?|weekdays?|days?"
    r"|mondays?|tuesdays?|wednesdays?|thursdays?|fridays?)\b"
)
_INSTRUMENTS = r"\b(?:instruments?|instuments?|symbols?|markets?|tickers?|products?)\b"
_SOME_ACCOUNT = r"acc?ou?nts?"
_WHICH = r"(?:which|wich|whitch|whats?|what's|what is)"
_ACCOUNT_QUESTIONS = (
    rf"\b{_WHICH}(?: of my| one of my)?(?: \w+){{0,3}}? {_SOME_ACCOUNT}\b"
    rf".*(?:{_JUDGE}|\bahead\b|\bbehind\b|\bfocus\b)",
    rf"\b{_WHICH}(?: one)?(?: of (?:them|those|these|the (?:three|two|3|2)))"
    r" (?:is|does|performs?|are) .*\b(?:best|better|worst|worse|winning)\b",
    r"\bwho(?:'s| is|s)? (?:winning|ahead|behind)\b",
    r"\b(?:paper|live)\b.*\b(?:better|worse) than (?:my |on )?(?:paper|live)\b",
    rf"\b(?:best|worst|top|strongest|weakest|most profitable|better|winning)(?: \w+){{0,2}}? {_SOME_ACCOUNT}\b",
    rf"\bhow (?:are|is|'s)(?: all)?(?: of)?(?: my| the)? {_SOME_ACCOUNT}s? (?:doing|performing)\b",
    rf"\b(?:compare|rank) (?:all )?(?:of )?(?:my |the )?{_SOME_ACCOUNT}\b",
    rf"\b{_SOME_ACCOUNT}\b.*\b(?:doing|performing|does) (?:the )?(?:best|better|worst|worse)\b",
)
_HOLDING = (
    r"\bhow long\b.*\b(?:hold|held|holding|keep|positions?|in (?:a |my )?trades?|trades? (?:are|stay) open|stay open)\b",
    r"\b(?:holding (?:time|period|times)|hold times?|time in (?:a |the )?trades?|trade duration"
    r"|duration of (?:my )?trades|(?:hold|holding) (?:my |on to )?(?:winners|losers|winning|losing)"
    r"|(?:longer|shorter|quicker|quick) trades? (?:win|lose|work|make|better|worse|do better|pay)"
    r"|cut(?:ting)? (?:my )?winners)\b",
)
_HABITS = (
    r"\b(?:my |bad |costly |costliest |worst |biggest )(?:\w+ )?(?:habits?|mistakes?|leaks?)\b",
    r"\b(?:costs?|costing) me\b|\bwhat costs? (?:me )?(?:the )?most\b",
    r"\bwhy (?:am i|do i keep|is my account) losing\b|\bwhat am i doing wrong\b",
    r"\bwhere (?:am i|do i) los\w+ (?:money|the most|most)\b|\blosing me money\b",
    r"\bhurt(?:s|ing)? (?:my |me\b)",
    r"\b(?:what|how|where) (?:can|could|should|do|would) i (?:improve|get better)\b",
)
_PATTERNS = (
    r"\bcorr?elat\w*|\bcorelat\w*",
    r"\b(?:my|any|winning|losing|find|spot|see) (?:\w+ )?patterns?\b(?! (?:on|in) (?:the |this )?chart)",
    r"\bwhat(?:'s| is|s)? (?:working|works)(?: for me| best)?\b|\bmy edge\b",
    r"\b(?:am i|do i|are my|is my|am i any)\b.*\b(?:better|worse)\b.*\b(?:longs?|shorts?)\b",
    r"\b(?:longs? or shorts?|shorts? or longs?)\b.*(?:better|worse|best)",
    r"\b(?:win|lose) more (?:on|with|going|when) (?:i go |i'm |my )?(?:longs?|shorts?)\b",
    r"\b(?:are|is) there (?:any |a )?patterns?\b(?! (?:on|in) (?:the |this )?chart)",
)
_OVERVIEW = (
    r"\b(?:insights?|inisghts?|insigths?|insigts?|insites)\b",
    r"\boverview of (?:all )?(?:of )?(?:my |the )?accounts\b",
    r"\b(?:summari[sz]e|summary of) (?:all )?(?:of )?(?:my |the )?accounts'? "
    r"(?:performance|results|trading)\b",
    r"\b(?:my |are my )?(?:strengths?|weakness(?:es)?)\b.*\?|\bmy (?:strengths?|weakness(?:es)?)\b",
    r"\bwhat should i (?:focus|work) on\b|\bam i (?:profitable|making money)\b",
    r"\blook(?:ing)? at all(?: of)?(?: my| the)? accounts\b",
    r"\b(?:analy\w+|review)(?: \w+){0,2} (?:all|across)(?: of)?(?: my| the)? accounts\b",
    r"\b(?:overall|big) picture\b.*\b(?:trading|accounts)\b",
)
_ASKING = re.compile(
    r"(?:(?:please|hey|hi|so|and|ok|okay|aria|also|now)[, ]+)*"
    r"(?:what|which|who|how|when|where|why|do|does|did|am|is|are|can|could|would|will|has|have"
    r"|whats|what's|wich|whitch|whos|who's|hows|how's|where's|when's|summari[sz]e"
    r"|find|show|tell|give|compare|rank|analy\w*|look|looking|by looking|any|anything|best|worst|winning"
    r"|insights?|based on|i want|i'd like|i would like|check|work out|review|spot|see|my best|my winning)\b"
)
_NOT_INSIGHTS = re.compile(
    r"\b(?:stop|target|entry) (?:at |is |of )?\d"
    r"|\b\d{6}-\d{4}\b"
    r"|\b(?:closed|exited|stopped out|got out)\b.*\b\d{1,2}:\d{2}\b"
    r"|\b(?:balance|margin|exchange rate|rate for|open plans?|instruments? (?:do i have|saved))\b"
)
_GROUPS = (
    (
        EDIT_GROUPS,
        r"(?:group|regroup|organise|organize|merge|tidy(?: up)?) (?:my |the )?"
        r"(?:strateg(?:y|ies)|stategies)(?: names| groups)?(?: again)?"
        r"|(?:edit|change) (?:my |the )?strategy groups",
    ),
    (SHOW_GROUPS, r"(?:show|list|view|see|what are) (?:me )?(?:my |the )?strategy groups"),
    (
        CLEAR_GROUPS,
        r"(?:clear|delete|remove|reset) (?:my |the )?strategy groups|ungroup (?:my )?strategies",
    ),
)
# Names that are also ordinary words only count next to "account", or with paper or live.
_ORDINARY = {
    "main", "test", "new", "old", "day", "swing", "scalp", "scalping", "futures", "one",
    "two", "all", "risk", "long", "short", "demo", "trend", "open", "best",
}


def named_accounts(original: str, found: list[dict]) -> list[dict]:
    named = []
    for account in found:
        label = re.escape(account["label"])
        qualified = rf"(?<![\w-]){account['kind']}[ ·_-]+{label}(?![\w-])|(?<![\w-]){label} account\b"
        if re.search(qualified, original, re.IGNORECASE):
            named.append(account)
        elif account["label"].casefold() not in _ORDINARY:
            # A short name such as US must be in capitals, as "us" is a word.
            flags = re.IGNORECASE if len(account["label"]) > 2 else 0
            if re.search(rf"(?<![\w-]){label}(?![\w-])", original, flags):
                named.append(account)
    return named


def _topics(said: str, original: str, named: list[dict]) -> list[str]:
    def any_of(patterns: tuple[str, ...]) -> bool:
        return any(re.search(pattern, said) for pattern in patterns)

    judged = re.search(_JUDGE, said)
    if not judged and re.search(r"\b(?:i|me|my|i'm)\b", said):
        if not re.search(r"\bgood (?:morning|afternoon|evening)\b", said):
            judged = re.search(_JUDGE_ME, said)
    topics = []
    if any_of(_ACCOUNT_QUESTIONS):
        topics.append(ACCOUNTS)
    if re.search(_STRATEGY, said) and judged:
        topics.append(STRATEGY)
    one_trade = re.search(
        r"\b(?:what time|when) did\b|\b(?:best|worst|biggest|last|latest) trade\b", said
    )
    if not one_trade:
        if (
            re.search(r"\btimes? of (?:the )?day\b|\bday of (?:the )?week\b", said)
            or re.search(r"\bwhen (?:do|am) i\b.*\b(?:win|lose|best|worst|better|worse)\b", said)
            or (judged and re.search(rf"{_TIMES}|(?<!\d)\d{{1,2}}:00\b", said))
            or re.search(r"\bwhen (?:am|do) i\b.*\bprofitable\b", said)
            or (judged and re.search(r"\band when\b", said))
        ):
            topics.append(TIME)
    if re.search(_INSTRUMENTS, said) and (
        judged or re.search(r"\b(?:specific|particular) (?:trading )?instruments?\b", said)
    ):
        topics.append(INSTRUMENT)
    elif judged and not named:
        # "Is MES or FDX better for me?"
        if re.search(r"\b[A-Z]{2,6}\b (?:or|vs\.?|versus|better than|than) [A-Z]{2,6}\b", original):
            topics.append(INSTRUMENT)
    if any_of(_HOLDING):
        topics.append(HOLDING)
    if any_of(_HABITS):
        topics.append(HABITS)
    if any_of(_PATTERNS):
        topics.append(PATTERNS)
    if not topics:
        compared = re.search(r"\b(?:best|worst|better|worse|ahead|behind|winning)\b", said)
        if any_of(_OVERVIEW):
            topics.append(OVERVIEW)
        elif named and compared and not re.search(r"\btrades?\b", said):
            topics.append(ACCOUNTS)
    return list(SECTIONS) if len(topics) >= 4 else topics


def read_request(text: str, found: list[dict], current: dict | None = None) -> Request | None:
    """Return what insight is asked for, or ``None`` if the message isn't asking."""
    original = " ".join(text.replace("’", "'").split())
    said = original.casefold().rstrip(" .!?")
    if said.split()[:1] == ["/insights"]:
        return from_words(said.split()[1:])
    bare = re.sub(
        r"^(?:(?:please|can you|could you|i want to|let's|show me|show|give me|my) )+", "", said
    ).removesuffix(" please")
    for action, pattern in _GROUPS:
        if re.fullmatch(pattern, said) or re.fullmatch(pattern, bare):
            return Request(groups=action)
    if re.fullmatch(r"(?:full |my |all )?insights?|insights? full", bare):
        return Request(SECTIONS if "full" in bare else (OVERVIEW,))
    if "\n" in text.strip() or len(original) > 400 or _NOT_INSIGHTS.search(said):
        return None
    short = len(said.split()) <= 4 and not re.match(r"(?:i|i'm|i've|we|had|just|add|set)\b", said)
    if not (_ASKING.match(said) or original.endswith("?") or short):
        return None
    named = named_accounts(original, found)
    topics = _topics(said, original, named)
    if not topics:
        return None
    if re.search(r"\bfull\b", said) and topics == [OVERVIEW]:
        topics = list(SECTIONS)
    key = None
    if ACCOUNTS not in topics:  # comparing accounts needs all of them
        if len(named) == 1:
            key = named[0]["account_key"]
        elif current and re.search(r"\b(?:this account|this chat|on here)\b", said):
            key = current["account_key"]
    kinds = [kind for kind in ("live", "paper") if re.search(rf"\b{kind}\b", said)]
    kind = kinds[0] if len(kinds) == 1 and not key and not named else None
    return Request(tuple(topics), said=said, account_key=key, kind=kind)
