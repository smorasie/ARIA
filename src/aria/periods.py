"""Date periods in plain English, such as "last 2 weeks" or "1 to 14 Dec".

Days are UTC. A date without a year is the most recent one. Day comes before month in
numbers such as 14/12.
"""

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

MAX_COUNT = 10_000


@dataclass(frozen=True)
class Period:
    """An inclusive date range; ``None`` leaves that side open."""

    label: str
    start: date | None = None
    end: date | None = None

    def contains(self, day: date) -> bool:
        return (self.start is None or day >= self.start) and (
            self.end is None or day <= self.end
        )


ALL_TIME = Period("All trades")
# (key, name, what it means to ``parse``), for pickers.
PRESETS = (
    ("1", "7 days", "last 7 days"),
    ("2", "2 weeks", "last 2 weeks"),
    ("3", "1 month", "last 1 month"),
    ("4", "3 months", "last 3 months"),
    ("5", "6 months", "last 6 months"),
    ("6", "1 year", "last 1 year"),
    ("0", "All", "all"),
)
EXAMPLES = "10 days, 6 weeks, since 1 Dec, 1 to 14 Dec, November"

_MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}
_MONTHS |= {name.lower(): number for number, name in enumerate(calendar.month_abbr) if name}
_MONTHS["sept"] = 9
_WEEKDAYS = {name.lower(): number for number, name in enumerate(calendar.day_name)}
_WORDS = {
    word: number
    for number, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve".split(), 1
    )
} | {"a": 1, "an": 1, "couple of": 2, "a couple of": 2}

_MON = rf"(?:{'|'.join(sorted(_MONTHS, key=len, reverse=True))})\b"
_FULL_MON = rf"(?:{'|'.join(name.lower() for name in calendar.month_name if name)})\b"
_TH = r"(?:st|nd|rd|th)?"
_NAMED_DAY = (
    rf"(?:\d{{1,2}}{_TH}(?: of)? ?{_MON}(?: \d{{4}}\b)?"
    rf"|{_MON} \d{{1,2}}{_TH}(?!\d)(?: \d{{4}}\b)?)"
)
_ISO = r"\d{4}-\d{2}-\d{2}"
_POINT = (
    rf"(?:{_ISO}|\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?|{_NAMED_DAY}|today|now|yesterday"
    rf"|{'|'.join(_WEEKDAYS)}|{_MON}(?: \d{{4}}\b)?)"
)
_TO = r" ?(?:-|–|—|\bto\b|\band\b|\buntil\b|\btill\b|\bthrough\b) ?"
_END = r"(?![\w/])"
_COUNT = r"(\d+|a couple of|couple of|" + "|".join(sorted(_WORDS.keys() - {"a", "an"}, key=len, reverse=True)) + r"|an|a)"
_UNIT = r"(days?|weeks?|wks?|fortnights?|months?|moths?|mths?|quarters?|years?|yrs?)"


def month_period(year: int, month: int) -> Period:
    if not 1 <= month <= 12:
        raise ValueError("Month must be from 1 to 12.")
    last_day = calendar.monthrange(year, month)[1]
    return Period(
        f"{calendar.month_name[month]} {year}",
        date(year, month, 1),
        date(year, month, last_day),
    )


def last_month(today: date) -> Period:
    end_of_last_month = today.replace(day=1) - timedelta(days=1)
    return month_period(end_of_last_month.year, end_of_last_month.month)


def this_month(today: date) -> Period:
    return Period(f"{calendar.month_name[today.month]} {today.year} so far", today.replace(day=1), today)


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def last_days(days: int, today: date) -> Period:
    if days < 1:
        raise ValueError("Number of days must be at least one.")
    if days > MAX_COUNT * 10:
        raise ValueError("That period is too long.")
    return Period(f"Last {_plural(days, 'day')}", today - timedelta(days=days - 1), today)


def last_months(months: int, today: date, label: str | None = None) -> Period:
    """Return the months up to today: the day after this date, that many months ago."""
    if not 1 <= months <= MAX_COUNT:
        raise ValueError("That period is too long or too short.")
    year, month = divmod(today.year * 12 + today.month - 1 - months, 12)
    if year < 1:
        raise ValueError("That period is too long.")
    same_day = min(today.day, calendar.monthrange(year, month + 1)[1])
    start = date(year, month + 1, same_day) + timedelta(days=1)
    return Period(label or f"Last {_plural(months, 'month')}", start, today)


def _relative(count: str, unit: str, today: date) -> Period:
    number = _WORDS.get(count) or int(count)
    if not 1 <= number <= MAX_COUNT:
        raise ValueError(f"Use a number from 1 to {MAX_COUNT:,}.")
    if unit.startswith("d"):
        return last_days(number, today)
    if unit.startswith("w"):
        period = last_days(number * 7, today)
        return Period(f"Last {_plural(number, 'week')}", period.start, today)
    if unit.startswith("f"):
        period = last_days(number * 14, today)
        return Period(f"Last {_plural(number * 2, 'week')}", period.start, today)
    if unit.startswith("y"):
        return last_months(number * 12, today, f"Last {_plural(number, 'year')}")
    return last_months(number * 3 if unit.startswith("q") else number, today)


def _year_in(text: str) -> int | None:
    found = re.search(r"\b(\d{4})$", text)
    return int(found[1]) if found else None


def _span(text: str, near: date, *, later: bool = False) -> tuple[date, date]:
    """Return the first and last day meant by one date, day name or month.

    Without a year it is the latest up to ``near``, or with ``later`` the first from it.
    """
    if text in ("today", "now"):
        return near, near
    if text == "yesterday":
        return near - timedelta(days=1), near - timedelta(days=1)
    if text in _WEEKDAYS:
        wanted = _WEEKDAYS[text]
        if later:
            day = near + timedelta(days=(wanted - near.weekday()) % 7)
        else:
            day = near - timedelta(days=(near.weekday() - wanted) % 7)
        return day, day
    year = day_number = None
    if found := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", text):
        year, month, day_number = map(int, found.groups())
    elif found := re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2}|\d{4}))?", text):
        day_number, month = int(found[1]), int(found[2])
        if found[3]:
            year = int(found[3]) + (2000 if len(found[3]) == 2 else 0)
    elif found := re.fullmatch(rf"(\d{{1,2}}){_TH}(?: of)? ?({_MON})(?: (\d{{4}}))?", text):
        day_number, month = int(found[1]), _MONTHS[found[2]]
        year = int(found[3]) if found[3] else None
    elif found := re.fullmatch(rf"({_MON}) (\d{{1,2}}){_TH}(?: (\d{{4}}))?", text):
        day_number, month = int(found[2]), _MONTHS[found[1]]
        year = int(found[3]) if found[3] else None
    elif found := re.fullmatch(rf"({_MON})(?: (\d{{4}}))?", text):
        month = _MONTHS[found[1]]
        year = int(found[2]) if found[2] else None
    else:
        raise ValueError(f'I can\'t read "{text}" as a date.')

    # Eight years, so 29 February is always found.
    step = 1 if later else -1
    years = [year] if year else [near.year + step * offset for offset in range(9)]
    for candidate in years:
        try:
            if day_number is None:
                whole = month_period(candidate, month)
                first, last = whole.start, whole.end
            else:
                first = last = date(candidate, month, day_number)
        except ValueError:
            continue
        if year or (last >= near if later else first <= near):
            return first, last
    raise ValueError(f'"{text}" isn\'t a date that exists.')


def _shown(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def _range_label(start: date, end: date) -> str:
    if start.year == end.year:
        return f"{start.day} {start:%b} to {_shown(end)}"
    return f"{_shown(start)} to {_shown(end)}"


def _between(first: str, second: str, today: date) -> Period:
    if _year_in(second) and not _year_in(first):
        end = _span(second, today)[1]
        start = _span(first, end)[0]
    else:
        start = _span(first, today)[0]
        # "today" and "yesterday" count from today, not from the start.
        fixed = second in ("today", "now", "yesterday")
        end = _span(second, today if fixed else start, later=not fixed)[1]
        if not _year_in(second) and end > today and (end - start).days > 180:
            # "14 Dec to 1 Dec" is backwards, not most of a year into the future.
            raise ValueError("That period ends before it starts. Add the years if you meant that.")
    if end < start:
        raise ValueError("That period ends before it starts.")
    return Period(_range_label(start, end), start, end)


def _days_then_month(match: re.Match, today: date) -> Period:
    """1 to 14 Dec: the month is only said once."""
    named = match[2]
    month = re.search(_MON, named)[0]
    year = _year_in(named)
    high = re.search(r"\d{1,2}", named)[0]
    return _within_month(match[1], high, month, year, today)


def _month_then_days(match: re.Match, today: date) -> Period:
    """Dec 1 to 14."""
    year = int(match[4]) if match[4] else None
    return _within_month(match[2], match[3], match[1], year, today)


def _within_month(low: str, high: str, month: str, year: int | None, today: date) -> Period:
    start = _span(f"{low} {month}" + (f" {year}" if year else ""), today)[0]
    end = _span(f"{high} {month} {start.year}", today)[0]
    if end < start:
        raise ValueError("That period ends before it starts.")
    return Period(_range_label(start, end), start, end)


_DAY_RANGES = (
    (
        rf"(?:from |between )?(\d{{1,2}}){_TH}{_TO}({_NAMED_DAY})",
        _days_then_month,
    ),
    (
        rf"(?:from |between )?({_MON}) (\d{{1,2}}){_TH}{_TO}(\d{{1,2}}){_TH}(?!\d)(?: (\d{{4}}))?",
        _month_then_days,
    ),
)


def _since(text: str, today: date) -> Period:
    start = _span(text, today)[0]
    if start > today:
        raise ValueError("That period hasn't started yet.")
    return Period(f"Since {_shown(start)}", start, today)


def _until(text: str, today: date) -> Period:
    end = _span(text, today)[1]
    return Period(f"Up to {_shown(end)}", None, end)


def _one_point(text: str, today: date) -> Period:
    start, end = _span(text, today)
    if start == end:
        return Period(_shown(start), start, end)
    return month_period(start.year, start.month)


def _quarter(today: date, back: int) -> Period:
    year, quarter = divmod(today.year * 4 + (today.month - 1) // 3 - back, 4)
    start = date(year, quarter * 3 + 1, 1)
    end = today if not back else month_period(year, quarter * 3 + 3).end
    return Period(f"Q{quarter + 1} {year}" + ("" if back else " so far"), start, end)


_START = r"(?:the |my )?(?:start|beginning|earliest(?: date| trade)?|first trade)"
_NAMED = (
    (r"(?:last|past|previous) month", last_month),
    (r"this month|month to date|mtd", this_month),
    (r"(?:last|past) week", lambda today: last_days(7, today)),
    (
        r"this week|week to date",
        lambda today: Period("This week", today - timedelta(days=today.weekday()), today),
    ),
    (r"today", lambda today: Period("Today", today, today)),
    (
        r"yesterday",
        lambda today: Period("Yesterday", today - timedelta(days=1), today - timedelta(days=1)),
    ),
    (
        r"this year|year to date|ytd",
        lambda today: Period(f"{today.year} so far", date(today.year, 1, 1), today),
    ),
    (
        r"(?:last|previous) year",
        lambda today: Period(str(today.year - 1), date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)),
    ),
    (r"past year", lambda today: last_months(12, today, "Last 1 year")),
    (r"past quarter", lambda today: last_months(3, today)),
    (r"(?:half a|last half|past half) year|last six months", lambda today: last_months(6, today)),
    (r"this quarter", lambda today: _quarter(today, 0)),
    (r"(?:last|previous) quarter", lambda today: _quarter(today, 1)),
    (r"(?:last|past) fortnight", lambda today: _relative("1", "fortnight", today)),
)


def _tidy(text: str) -> str:
    return " ".join(text.casefold().replace(",", " ").replace("’", "'").split())


def parse(text: str, today: date) -> Period:
    """Return the period that is the whole of ``text``, or say it can't be read."""
    said = re.sub(r"^(?:(?:for|over|in|during|on|the|show|me) )+", "", _tidy(text).strip(" .!?"))
    everything = rf"all(?: time| trades| of it)?|everything|(?:since|from) {_START}|{_START}"
    try:
        if re.fullmatch(everything, said):
            return ALL_TIME
        for pattern, build in _NAMED:
            if re.fullmatch(pattern, said):
                return build(today)
        if found := re.fullmatch(rf"(?:(?:last|past|previous) )?(?:{_COUNT} )?{_UNIT}", said):
            # "month" alone is too vague; "a month" and "last 1 month" aren't.
            if found[1] or found[2].startswith("fortnight"):
                return _relative(found[1] or "1", found[2], today)
        if found := re.fullmatch(rf"(?:(?:last|past) )?(\d+) ?({_UNIT[1:-1]}|[dwmy]|mo)", said):
            return _relative(found[1], "months" if found[2] == "mo" else found[2], today)
        for pattern, build in _DAY_RANGES:
            if found := re.fullmatch(pattern, said):
                return build(found, today)
        if found := re.fullmatch(rf"(?:from |between )?({_POINT}){_TO}({_POINT})", said):
            return _between(found[1], found[2], today)
        if found := re.fullmatch(rf"(?:since|from|starting(?: from)?) ({_POINT})(?: onwards)?", said):
            return _since(found[1], today)
        if found := re.fullmatch(rf"(?:until|till|up to|up until) ({_POINT})", said):
            return _until(found[1], today)
        if found := re.fullmatch(rf"last ({_MON})", said):
            month = _MONTHS[found[1]]
            return month_period(today.year - (month >= today.month), month)
        if found := re.fullmatch(r"(20\d\d|19\d\d)", said):
            year = int(found[1])
            return Period(found[1], date(year, 1, 1), date(year, 12, 31))
        if re.fullmatch(_POINT, said):
            return _one_point(said, today)
    except OverflowError:
        raise ValueError("That period is too long.") from None
    raise ValueError(f'I can\'t read "{text.strip()}" as a period. Try: {EXAMPLES}.')


def find(text: str | None, today: date) -> Period:
    """Find a period mentioned in a sentence. None mentioned means all trades."""
    said = _tidy(text or "")
    try:
        for pattern, build in _DAY_RANGES:
            if found := re.search(rf"(?<![\w/-]){pattern}{_END}", said):
                return build(found, today)
        if found := re.search(rf"\b(?:from|between) ({_POINT}){_TO}({_POINT}){_END}", said):
            return _between(found[1], found[2], today)
        if found := re.search(rf"(?<![\w/-])({_POINT}){_TO}({_POINT}){_END}", said):
            if all(re.search(r"\d", side) for side in found.groups()):
                return _between(found[1], found[2], today)
        if found := re.search(rf"\b(?:since|from) ({_POINT}){_END}", said):
            return _since(found[1], today)
        if found := re.search(rf"\b(?:until|up to|up until) ({_POINT}){_END}", said):
            return _until(found[1], today)
        if found := re.search(rf"\b(?:last|past|previous) {_COUNT} ?{_UNIT}\b", said):
            return _relative(found[1], found[2], today)
        for pattern, build in _NAMED:
            if re.search(rf"\b(?:{pattern})\b", said):
                return build(today)
        if found := re.search(rf"(?<![\w/-])({_NAMED_DAY}|{_ISO}){_END}", said):
            return _one_point(found[1], today)
        for found in re.finditer(rf"(?:\b(in|for|of|during) )?\b({_FULL_MON})(?: (\d{{4}}))?", said):
            # "May I see my stats" and "march" aren't months unless said like one.
            if found[2] in ("may", "march") and not (found[1] or found[3] or said == found[2]):
                continue
            return _one_point(f"{found[2]} {found[3]}" if found[3] else found[2], today)
        if found := re.search(rf"\b(?:in|for|during) ({_MON})(?: (\d{{4}}))?{_END}", said):
            return _one_point(f"{found[1]} {found[2]}" if found[2] else found[1], today)
        if found := re.search(r"\b(?:in|for|during) (20\d\d)\b", said):
            return parse(found[1], today)
    except OverflowError:
        raise ValueError("That period is too long.") from None
    return ALL_TIME
