"""A6.2 - relative dates become absolute dates, and every note carries the day it was said.

A session transcript says "yesterday the build failed", "2 weeks ago it passed". Written to the
store as-is, the note means something different on every day it is read, and it is unanswerable
three weeks later: the reader has no anchor, and the model that reads the memory has no way to
recover one. That is the temporal arm of the A6 report - langmem answered 20% of the Temporal
questions and mem0 reported "28 days" where the session had said "29", both because the day a
relative phrase was spoken never survived extraction.

Two mechanisms, both deterministic and both applied at WRITE time, so a read never has to guess:

* `resolve_relative_dates` - rewrites the transcript the extractor is shown, keeping the phrase
  and appending the date it resolved to: `yesterday` -> `yesterday [2023-05-19]`. Both
  representations stay in the text on purpose - the requirement asks for that - so the note can
  quote the user's own words and still carry the absolute date. A6.5 extends the same contract
  to calendar phrases: weekdays resolve to their ISO day, months to `[March 2023]`, years to
  `[2022]`, and the negative lookahead is widened with them so a resolved phrase is final.
* `stamp_date_anchor` - appends `[Date: YYYY-MM-DD]` to an extracted description, the same tag
  the episodic chunks carry, so a note read on its own says when it was true.

Idempotence is part of the contract, not a nicety: extraction runs twice on a grown transcript
(`process_session` re-mines the tail), and a pass that re-annotated its own annotations would
turn `yesterday [2023-05-19]` into `yesterday [2023-05-19] [2023-05-19]` on every retry.

Standard library only (`re`, `datetime`): imported lazily through `_sibling("temporal")`.
"""
from __future__ import annotations

import calendar
import re
from datetime import datetime, timedelta, timezone

__all__ = [
    "MONTH_NAMES",
    "parse_timestamp",
    "normalize_iso_day",
    "normalize_iso_timestamp",
    "parse_temporal_query",
    "extract_event_dates",
    "score_temporal_match",
    "resolve_relative_dates",
    "stamp_date_anchor",
]

#: Locale-independent ISO, slash/LME, LoCoMo, and BEAM date/timestamp patterns.
#: Ambiguous numeric slash dates (e.g. ``05/06/2023``) are intentionally excluded.
_ISO_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"(?:[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?(?:([Zz])|([+-])(\d{2}):(\d{2}))?)?$"
)
_SLASH_TS_RE = re.compile(
    r"^(\d{4})/(\d{2})/(\d{2})"
    r"(?:\s+(?:\((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\)\s+)?(\d{2}):(\d{2})(?::(\d{2}))?)?$",
    re.I,
)
_LOCOMO_TS_RE = re.compile(
    r"^(\d{1,2}):(\d{2})\s+(am|pm)\s+on\s+(\d{1,2})\s+([A-Za-z]+),\s+(\d{4})$",
    re.I,
)
_BEAM_DATE_RE = re.compile(r"^([A-Za-z]+)-(\d{1,2})-(\d{4})$")

#: "not already annotated". The negative lookahead is what makes the whole module idempotent:
#: the second pass sees what the first pass wrote and declines to write it again. It accepts
#: ANY bracketed annotation, not only an ISO day: A6.5 resolves month and year phrases to
#: `[March 2023]` / `[2022]`, and a pass that only recognised `[YYYY-MM-DD]` would annotate its
#: own output again on every re-mine.
_NOT_ANNOTATED = r"(?!\s*\[[^\]]+\])"

_YESTERDAY_RE = re.compile(r"\b((?:day\s+before\s+)?yesterday)\b" + _NOT_ANNOTATED, re.I)
_TOMORROW_RE = re.compile(r"\b((?:day\s+after\s+)?tomorrow)\b" + _NOT_ANNOTATED, re.I)
_AGO_RE = re.compile(r"\b(\d+)\s+(day|days|week|weeks)\s+ago\b" + _NOT_ANNOTATED, re.I)

#: A6.5 - calendar phrases whose answer is a weekday, a month name or a year rather than a day.
#: Resolved against the same anchor and carrying the same "keep the phrase, append the answer"
#: contract as the day offsets above, so a reader sees both what was said and what it meant.
_WEEKDAY_RE = re.compile(
    r"\b(last|next)\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
    + _NOT_ANNOTATED, re.I)
_MONTH_RE = re.compile(r"\b(last|next)\s+month\b" + _NOT_ANNOTATED, re.I)
_WEEK_RE = re.compile(r"\b(last|next)\s+week\b" + _NOT_ANNOTATED, re.I)
_YEAR_RE = re.compile(r"\b(last|next)\s+year\b" + _NOT_ANNOTATED, re.I)
_YEARS_AGO_RE = re.compile(r"\b(\d+)\s+(year|years)\s+ago\b" + _NOT_ANNOTATED, re.I)

#: 0=Monday .. 6=Sunday, the order `date.weekday()` answers in - mapping through this dict is
#: what keeps the weekday arithmetic below a direct comparison rather than an off-by-one.
_WEEKDAYS = {name: i for i, name in enumerate(
    ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"))}

#: English month names, indexed `month - 1`. A month phrase resolves to a NAME, not a day: the
#: transcript said "last month", and the honest annotation is the month it named, not a date
#: the speaker never gave.
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December")
_MONTH_NUM = {name.lower(): idx for idx, name in enumerate(MONTH_NAMES, start=1)}


def _parse_timestamp_with_precision(ts: object) -> tuple[datetime, bool] | None:
    """Parse an unambiguous date/timestamp string into ``(datetime, has_time)`` or ``None``.

    Locale-independent and strict: accepts ISO dates/timestamps (``YYYY-MM-DD``,
    ``YYYY-MM-DD[T ]HH:MM(:SS(.fff...)?)?(Z|±HH:MM)?``), slash ISO and LME timestamps
    (``YYYY/MM/DD``, ``YYYY/MM/DD HH:MM(:SS)?``, ``YYYY/MM/DD (Mon) HH:MM(:SS)?``),
    LoCoMo (``%I:%M %p on %d %B, %Y``), and BEAM (``%B-%d-%Y``). Rejects invalid
    calendar dates, ambiguous numeric slash dates (e.g. ``05/06/2023``), trailing
    garbage, and non-strings. Never fabricates today's date.
    """
    if not isinstance(ts, str):
        return None
    raw = ts.strip()
    if not raw:
        return None

    m_iso = _ISO_TS_RE.match(raw)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if m_iso.group(4) is None:
            try:
                return datetime(y, mo, d), False
            except ValueError:
                return None
        hh, mm = int(m_iso.group(4)), int(m_iso.group(5))
        ss = int(m_iso.group(6)) if m_iso.group(6) is not None else 0
        frac = m_iso.group(7)
        us = int(frac[:6].ljust(6, "0")) if frac is not None else 0
        tz = None
        if m_iso.group(8) is not None:
            tz = timezone.utc
        elif m_iso.group(9) is not None:
            tz_h, tz_m = int(m_iso.group(10)), int(m_iso.group(11))
            if tz_h >= 24 or tz_m >= 60:
                return None
            offset = timedelta(hours=tz_h, minutes=tz_m)
            tz = timezone(-offset if m_iso.group(9) == "-" else offset)
        try:
            return datetime(y, mo, d, hh, mm, ss, us, tzinfo=tz), True
        except ValueError:
            return None

    m_slash = _SLASH_TS_RE.match(raw)
    if m_slash:
        y, mo, d = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
        if m_slash.group(4) is None:
            try:
                return datetime(y, mo, d), False
            except ValueError:
                return None
        hh, mm = int(m_slash.group(4)), int(m_slash.group(5))
        ss = int(m_slash.group(6)) if m_slash.group(6) is not None else 0
        try:
            return datetime(y, mo, d, hh, mm, ss), True
        except ValueError:
            return None

    m_locomo = _LOCOMO_TS_RE.match(raw)
    if m_locomo:
        hh12, mm = int(m_locomo.group(1)), int(m_locomo.group(2))
        ampm = m_locomo.group(3).lower()
        d = int(m_locomo.group(4))
        mo = _MONTH_NUM.get(m_locomo.group(5).lower())
        y = int(m_locomo.group(6))
        if mo is None or not (1 <= hh12 <= 12):
            return None
        hh24 = (hh12 % 12) + (12 if ampm == "pm" else 0)
        try:
            return datetime(y, mo, d, hh24, mm), True
        except ValueError:
            return None

    m_beam = _BEAM_DATE_RE.match(raw)
    if m_beam:
        mo = _MONTH_NUM.get(m_beam.group(1).lower())
        d = int(m_beam.group(2))
        y = int(m_beam.group(3))
        if mo is None:
            return None
        try:
            return datetime(y, mo, d), False
        except ValueError:
            return None

    return None


def parse_timestamp(ts: object) -> datetime | None:
    """Parse an unambiguous date or timestamp string into a ``datetime``, or ``None``."""
    parsed = _parse_timestamp_with_precision(ts)
    return parsed[0] if parsed is not None else None


def normalize_iso_day(ts: object) -> str | None:
    """Normalize an unambiguous date or timestamp string to ``YYYY-MM-DD``, or ``None``."""
    dt = parse_timestamp(ts)
    return dt.date().isoformat() if dt is not None else None


def normalize_iso_timestamp(ts: object) -> str | None:
    """Normalize an unambiguous date or timestamp string to an ISO-8601 timestamp, or ``None``.

    A date without a time component formats at midnight (``YYYY-MM-DDT00:00:00``).
    Explicit timezone offsets (including ``Z`` normalized to ``+00:00``) are preserved.
    """
    dt = parse_timestamp(ts)
    return dt.isoformat() if dt is not None else None


def resolve_relative_dates(text: str, anchor_date: str | None) -> str:
    """`text` with relative phrases resolved against `anchor_date`.

    Day offsets (`yesterday`, `tomorrow`, their `day before/after` compounds,
    `N days|weeks ago`) resolve to a full ISO day; A6.5
    adds `last|next <weekday>` (the nearest such weekday strictly past the anchor, as ISO),
    `last|next month` (`[March 2023]`), `last|next year` and `N years ago` (`[2022]`).

    The phrase is KEPT and the resolved value is appended in brackets (`yesterday [2023-05-19]`):
    the requirement wants both representations, and keeping the original words means the
    extractor can still quote the speaker. An already-annotated phrase is left alone, so
    resolving twice changes nothing the second time.

    Returns `text` unchanged when there is no text, no usable anchor (`YYYY-MM-DD`), or no
    relative phrase - the common case, and the cheap one.
    """
    if not text or not anchor_date:
        return text
    dt = parse_timestamp(anchor_date)
    if dt is None:
        return text
    base = dt.date()

    def _relative_day(match: "re.Match", direction: int) -> str:
        phrase = match.group(1)
        days = 2 if phrase.lower().startswith("day") else 1
        try:
            target = base + timedelta(days=direction * days)
        except OverflowError:
            # Preserve an unrepresentable whole phrase; never fall back to its
            # inner yesterday/tomorrow and silently attach a different date.
            return match.group(0)
        return f"{phrase} [{target.isoformat()}]"

    out = _YESTERDAY_RE.sub(lambda match: _relative_day(match, -1), text)
    out = _TOMORROW_RE.sub(lambda match: _relative_day(match, 1), out)

    def _ago(m: "re.Match") -> str:
        n = int(m.group(1))
        days = n * 7 if m.group(2).lower().startswith("week") else n
        return f"{m.group(0)} [{(base - timedelta(days=days)).isoformat()}]"

    out = _AGO_RE.sub(_ago, out)
    out = _YEARS_AGO_RE.sub(
        lambda m: f"{m.group(0)} [{base.year - int(m.group(1))}]", out)

    def _weekday(m: "re.Match") -> str:
        target_wd = _WEEKDAYS[m.group(2).lower()]
        if m.group(1).lower() == "last":
            delta = (base.weekday() - target_wd) % 7 or 7
            target = (base - timedelta(days=delta)).isoformat()
        else:
            delta = (target_wd - base.weekday()) % 7 or 7
            target = (base + timedelta(days=delta)).isoformat()
        return f"{m.group(0)} [{target}]"

    out = _WEEKDAY_RE.sub(_weekday, out)

    def _month(m: "re.Match") -> str:
        if m.group(1).lower() == "last":
            m_num, yr = (12, base.year - 1) if base.month == 1 else (base.month - 1, base.year)
        else:
            m_num, yr = (1, base.year + 1) if base.month == 12 else (base.month + 1, base.year)
        return f"{m.group(0)} [{MONTH_NAMES[m_num - 1]} {yr}]"

    out = _MONTH_RE.sub(_month, out)
    out = _WEEK_RE.sub(
        lambda m: (f"{m.group(0)} [the week before {base.isoformat()}]"
                   if m.group(1).lower() == "last"
                   else f"{m.group(0)} [the week after {base.isoformat()}]"),
        out)
    return _YEAR_RE.sub(
        lambda m: f"{m.group(0)} "
                  f"[{base.year - 1 if m.group(1).lower() == 'last' else base.year + 1}]",
        out)


def stamp_date_anchor(desc: str, anchor_date: str | None) -> str:
    """`desc` with `[Date: YYYY-MM-DD]` appended once, or `desc` itself when there is nothing
    to stamp with (not a string, no anchor, a malformed anchor).

    Appends at the END and only when that exact tag is absent: idempotent on its own output, so
    the grown-transcript re-mine cannot stack the same day twice. A description already carrying
    ANOTHER day's tag gains this one as well - each tag is the record of a pass that extracted
    the statement, and dropping either would be a claim about history nobody made.
    """
    if not isinstance(desc, str) or not anchor_date:
        return desc
    day = normalize_iso_day(anchor_date)
    if day is None:
        return desc
    tag = f"[Date: {day}]"
    if tag in desc:
        return desc
    return f"{desc.rstrip()} {tag}" if desc.strip() else tag


_DURATION_QUERY_RE = re.compile(
    r"\b(?:how\s+many\s+(?:days|weeks|months|years)|how\s+long|between\b.*\band\b|"
    r"chronolog\w*|first\b.*\blast|since\b|сколько\s+(?:дней|недель|месяцев|лет)|"
    r"как\s+долго|между\b.*\bи\b)\b",
    re.I,
)
_RELATIVE_CUE_RE = re.compile(
    r"\b(?:(?:day\s+before\s+)?yesterday|(?:day\s+after\s+)?tomorrow|"
    r"\d+\s+(?:day|days|week|weeks|year|years)\s+ago|"
    r"(?:last|next)\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|week|month|year))\b",
    re.I,
)
_BETWEEN_RE = re.compile(r"\bbetween\s+([A-Za-z0-9,/\-\s]+?)\s+and\s+([A-Za-z0-9,/\-\s]+?)(?=[?.!,;]|$|\s+(?:for|in|when|did|was|were|that)\b)", re.I)
_BEFORE_RE = re.compile(r"\bbefore\s+(\d{4}[-/]\d{2}[-/]\d{2}|[A-Za-z]+-\d{1,2}-\d{4})\b", re.I)
_AFTER_RE = re.compile(r"\bafter\s+(\d{4}[-/]\d{2}[-/]\d{2}|[A-Za-z]+-\d{1,2}-\d{4})\b", re.I)
_MONTH_YEAR_RE = re.compile(
    r"\b(?:in\s+)?(" + "|".join(MONTH_NAMES) + r")\s+(\d{4})\b",
    re.I,
)
_ISO_DAY_TOKEN_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_BRACKET_DAY_RE = re.compile(r"\[(\d{4}-\d{2}-\d{2})\]")
_YEAR_IN_QUERY_RE = re.compile(r"\bin\s+((?:19|20)\d{2})\b", re.I)
_DMY_MONTH_RE = re.compile(
    r"\b(\d{1,2})\s+(" + "|".join(MONTH_NAMES) + r"),?\s+(\d{4})\b",
    re.I,
)
_MDY_MONTH_RE = re.compile(
    r"\b(" + "|".join(MONTH_NAMES) + r")\s+(\d{1,2}),?\s+(\d{4})\b",
    re.I,
)


def _month_range(year: int, month: int) -> tuple[str, str]:
    last = calendar.monthrange(year, month)[1]
    return (f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{last:02d}")


def parse_temporal_query(query: str | None, question_date: str | None = None) -> dict:
    """Parse explicit and anchor-relative temporal constraints from a query (D4).

    Pure stdlib, zero LLM. Never fabricates today's date when ``question_date`` is
    omitted, invalid, or ambiguous.
    """
    text = (query or "").strip()
    anchor_day = normalize_iso_day(question_date) if question_date else None
    is_duration = bool(_DURATION_QUERY_RE.search(text))
    ranges: list[tuple[str, str]] = []
    target_days: list[str] = []
    has_relative = bool(_RELATIVE_CUE_RE.search(text))
    unresolved_relative = has_relative and anchor_day is None

    for raw_day in _ISO_DAY_TOKEN_RE.findall(text):
        day = normalize_iso_day(raw_day)
        if day and day not in target_days:
            target_days.append(day)

    for m_bet in _BETWEEN_RE.finditer(text):
        d1 = normalize_iso_day(m_bet.group(1).strip())
        d2 = normalize_iso_day(m_bet.group(2).strip())
        if d1 and d2:
            pair = (min(d1, d2), max(d1, d2))
            if pair not in ranges:
                ranges.append(pair)

    for m_bef in _BEFORE_RE.finditer(text):
        dt = parse_timestamp(m_bef.group(1))
        if dt is not None and dt.date().toordinal() > 1:
            ranges.append(("0001-01-01", (dt.date() - timedelta(days=1)).isoformat()))

    for m_aft in _AFTER_RE.finditer(text):
        dt = parse_timestamp(m_aft.group(1))
        if dt is not None and dt.date().year < 9999:
            ranges.append(((dt.date() + timedelta(days=1)).isoformat(), "9999-12-31"))

    for m_my in _MONTH_YEAR_RE.finditer(text):
        mo = _MONTH_NUM.get(m_my.group(1).lower())
        yr = int(m_my.group(2))
        if mo:
            pair = _month_range(yr, mo)
            if pair not in ranges:
                ranges.append(pair)

    for m_yr in _YEAR_IN_QUERY_RE.finditer(text):
        yr = int(m_yr.group(1))
        pair = (f"{yr:04d}-01-01", f"{yr:04d}-12-31")
        if pair not in ranges:
            ranges.append(pair)

    if anchor_day is not None:
        base = datetime.strptime(anchor_day, "%Y-%m-%d").date()
        resolved = resolve_relative_dates(text, anchor_day)
        for day in _BRACKET_DAY_RE.findall(resolved):
            if day not in target_days:
                target_days.append(day)
        if re.search(r"\blast\s+month\b", text, re.I):
            yr, mo = (base.year - 1, 12) if base.month == 1 else (base.year, base.month - 1)
            pair = _month_range(yr, mo)
            if pair not in ranges:
                ranges.append(pair)
        if re.search(r"\bnext\s+month\b", text, re.I):
            yr, mo = (base.year + 1, 1) if base.month == 12 else (base.year, base.month + 1)
            pair = _month_range(yr, mo)
            if pair not in ranges:
                ranges.append(pair)
        if re.search(r"\blast\s+week\b", text, re.I):
            pair = ((base - timedelta(days=7)).isoformat(), (base - timedelta(days=1)).isoformat())
            if pair not in ranges:
                ranges.append(pair)
        if re.search(r"\blast\s+year\b", text, re.I):
            yr = base.year - 1
            pair = (f"{yr:04d}-01-01", f"{yr:04d}-12-31")
            if pair not in ranges:
                ranges.append(pair)
        for m_ya in _YEARS_AGO_RE.finditer(text):
            yr = base.year - int(m_ya.group(1))
            if 1 <= yr <= 9999:
                pair = (f"{yr:04d}-01-01", f"{yr:04d}-12-31")
                if pair not in ranges:
                    ranges.append(pair)

    return {
        "anchor_day": anchor_day,
        "is_duration": is_duration,
        "ranges": ranges,
        "target_days": target_days,
        "unresolved_relative": unresolved_relative,
    }


def extract_event_dates(text: str | None, statement_day: str | None = None) -> set[str]:
    """Extract event dates referenced inside text, kept separate from ``statement_day``."""
    raw = str(text or "")
    out: set[str] = set()
    # Strip generated outer [Date: ...] frame before scanning event prose.
    prose = re.sub(r"\A\[Date: [^\]\r\n]+\]\s*(?:\[Assistant context[^\]\r\n]*\]\s*)?", "", raw.lstrip())
    for cand in _ISO_DAY_TOKEN_RE.findall(prose):
        day = normalize_iso_day(cand)
        if day:
            out.add(day)
    for m_dmy in _DMY_MONTH_RE.finditer(prose):
        mo = _MONTH_NUM.get(m_dmy.group(2).lower())
        if mo:
            try:
                out.add(datetime(int(m_dmy.group(3)), mo, int(m_dmy.group(1))).date().isoformat())
            except ValueError:
                pass
    for m_mdy in _MDY_MONTH_RE.finditer(prose):
        mo = _MONTH_NUM.get(m_mdy.group(1).lower())
        if mo:
            try:
                out.add(datetime(int(m_mdy.group(3)), mo, int(m_mdy.group(2))).date().isoformat())
            except ValueError:
                pass
    norm_stmt = normalize_iso_day(statement_day) if statement_day else None
    if norm_stmt is not None:
        resolved = resolve_relative_dates(prose, norm_stmt)
        for day in _BRACKET_DAY_RE.findall(resolved):
            out.add(day)
    return out


def score_temporal_match(
    parsed_query: dict | None,
    statement_day: str | None,
    event_days: set[str] | None,
) -> float:
    """Soft additive boost (0.0..0.15) for matching dates/intervals; never penalizes unknown."""
    if not isinstance(parsed_query, dict):
        return 0.0
    ranges = parsed_query.get("ranges") or ()
    target_days = set(parsed_query.get("target_days") or ())
    if not ranges and not target_days:
        return 0.0
    stmt = normalize_iso_day(statement_day) if statement_day else None
    events = {d for d in (event_days or ()) if normalize_iso_day(d)}

    def _matches(day: str) -> bool:
        if day in target_days:
            return True
        return any(lo <= day <= hi for lo, hi in ranges)

    boost = 0.0
    if any(_matches(d) for d in events):
        boost = 0.12
    if stmt is not None and _matches(stmt):
        boost = max(boost, 0.08)
    return min(0.15, boost)
