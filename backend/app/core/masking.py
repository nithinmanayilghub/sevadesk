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
