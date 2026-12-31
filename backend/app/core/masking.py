# The ONE masking function (AD-13, NFR-8). Logs, spans, and exports all pass through mask().
# It hides Indian phone numbers in text, and the whole value of any field named like "address" or "phone".
# Known limit (story 6.3, accepted by the owner 2026-12-02): an address typed as free text in a
# Message (e.g. "flat 4, MG Road") has no pattern, so it is NOT hidden. Langfuse holds such text
# masked only for phones. The demo uses the Langfuse Hobby plan: a 30-day view window and NO
# retention setting, so old records may stay stored (decision 2026-12-03). Before real customer
# data, move to a paid plan and set retention to 30 days. Story 6.4: tool arguments reach
# Langfuse as dicts (agent/llm_trace.py), so an argument named like "address" or "phone" is
# hidden whole by the key rule below. A name stays visible (NFR-8 allows it).
import re
import unicodedata

PHONE_PLACEHOLDER = "[PHONE]"
FIELD_PLACEHOLDER = "[MASKED]"

# One digit: Latin 0-9 or Devanagari ०-९ (U+0966 to U+096F).
# We list them on purpose; we do not use \d, which also matches many other scripts.
_DIGIT = "[0-9०-९]"
# A digit or an ASCII letter: used only to check the edges of a match.
_DIGIT_OR_LETTER = "[0-9०-९A-Za-z]"

# A phone number is (letters next to it mean it is part of an ID, like a hex request ID):
#   (?<!DIGIT|LETTER)   - not stuck to a digit or an ASCII letter on the left
#   \+?                 - an optional "+" (as in +91)
#   DIGIT(?:[ -]?DIGIT){9,12}
#                       - 10 to 13 digits; one space or hyphen may sit between two digits
#   (?!DIGIT|LETTER)    - not stuck to a digit or an ASCII letter on the right
# 10 digits = a mobile number; up to 13 covers +91, a leading 0, and landlines with an STD code.
# Shorter numbers (dates, PIN codes, counts) are left alone.
_PHONE_RE = re.compile(rf"(?<!{_DIGIT_OR_LETTER})\+?{_DIGIT}(?:[ -]?{_DIGIT}){{9,12}}(?!{_DIGIT_OR_LETTER})")


def mask(value: object, key: str | None = None) -> object:
    """Return a copy of value with personal data hidden. key is the field name, if any."""
    # A field named like "address" (e.g. "home_address") is hidden completely.
    if key is not None and "address" in key.lower() and value is not None:
        return FIELD_PLACEHOLDER
    # A field named like "phone" (e.g. "customer_phone") is hidden completely, even a number.
    if key is not None and "phone" in key.lower() and value is not None:
        return PHONE_PLACEHOLDER
    if isinstance(value, str):
        return _PHONE_RE.sub(PHONE_PLACEHOLDER, value)
    if isinstance(value, dict):
        # Each value is checked with its own key.
        return {k: mask(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        # Items in a list share the parent's key; keep the same type (list or tuple).
        return type(value)(mask(item, key=key) for item in value)
    # Numbers, None, booleans, and other types are returned unchanged.
    return value


# ---------------------------------------------------------------- hide_phones (story 10.1, FR-37)
# For the Owner's question, before the AI sees it. It differs from mask() in two ways: the last 4
# digits stay, and it hides more ways to write a number. mask() must leave an ID in a log alone;
# here a phone number that slips through is worse than a hidden ID.
#
# What may stand between two digits of one number: a space (also an invisible one, U+200B to
# U+200F and U+2060), brackets, and dashes and dots of any kind (U+2010 to U+2015 are the long
# dashes, U+2212 is the minus sign). Up to 6 of them: "(98765)  - 43210" is one number.
_GAP = r"[\s().,_/\-\u200b-\u200f\u2010-\u2015\u2060\u2212]"
_DIGIT_RUN = re.compile(rf"\+?\d(?:{_GAP}{{0,6}}\d)*")
_DAY, _MONTH = r"(?:0?[1-9]|[12]\d|3[01])", r"(?:0?[1-9]|1[0-2])"
# A real date: 1-11-2026 or 2026-11-01, with the same sign (- . /) twice.
_LONG_DATE = re.compile(rf"(?<!\d)(?:{_DAY}([-./]){_MONTH}\1(?:19|20)\d\d|(?:19|20)\d\d([-./]){_MONTH}\2{_DAY})(?!\d)")
# 1/11/26 is too short to be sure. It is a date only when the whole run is one or two of them.
_SHORT_DATE = rf"{_DAY}[-./]{_MONTH}[-./]\d\d"
_SHORT_DATES = re.compile(rf"{_SHORT_DATE}(?:{_GAP}{{1,6}}{_SHORT_DATE})?")
_MIN_PHONE_DIGITS = 10


def hide_phones(text: str) -> str:
    """Each phone number in the text becomes "******3210": only the last 4 digits stay."""
    # Every script's digits as 0-9, one for one, so a position is the same in both texts.
    plain = "".join(str(unicodedata.decimal(char, char)) for char in text)
    parts: list[str] = []
    done = 0  # text before this position is already in parts
    for run in _DIGIT_RUN.finditer(plain):
        if _SHORT_DATES.fullmatch(run.group()):
            continue
        # The pieces of the run between its real dates.
        dates = [date.span() for date in _LONG_DATE.finditer(plain, run.start(), run.end())]
        starts = [run.start(), *(end for _, end in dates)]
        ends = [*(start for start, _ in dates), run.end()]
        for start, end in zip(starts, ends, strict=True):
            digits = [i for i in range(start, end) if plain[i].isdecimal()]
            if len(digits) < _MIN_PHONE_DIGITS:
                continue
            last_four = "".join(text[i] for i in digits[-4:])
            parts += [text[done : digits[0]], "******", last_four]
            done = digits[-1] + 1
    return "".join(parts) + text[done:]
