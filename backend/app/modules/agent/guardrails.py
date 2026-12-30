# The Agent's checks in code (Story 6.7, AD-8, FR-19, FR-20). Pure functions: no database, no logs.
#
# Why in code: the prompt already says "never write a price, a time, or a date". But a model can
# ignore a prompt rule. A check in code cannot be ignored. So every draft reply is checked here
# before it is sent (turn.py): a draft that fails is written once more, then a person takes over.
#
# check_reply: the post-check. It rejects a draft that states money, a time, or a date, in any
#   script (English, Devanagari, Hinglish) or wording (digits or words). It also rejects a draft
#   in Devanagari when the Customer never wrote Devanagari (an English or Hinglish Customer).
# other_script: a Customer Message with letters that are not Latin or Devanagari (e.g. Tamil,
#   Bengali, Arabic). The Agent speaks only English and Hindi, so a person takes over (FR-19).
#
# The trade-off: a false alarm costs one more AI call (the rewrite), then a Handoff. A missed
# amount or date is a promise the Business may not keep. So the lists below lean strict, but they
# skip very common words with a second meaning ("may", Hinglish "saath" = with, "do" = give,
# "bees" = the insects). "rupay" stays: it is a Hinglish spelling of rupees, and a missed amount
# costs more than a rare false alarm on the RuPay card.
import re
import unicodedata
from typing import Literal

Failure = Literal["digit", "money", "time", "date", "script"]

# A word "edge": not next to a letter, a digit, "_", or any Devanagari character. Python's \b is
# not used: it does not count Devanagari vowel signs as word characters, so it finds false edges.
_EDGE_BEFORE = r"(?<![\wऀ-ॿ])"
_EDGE_AFTER = r"(?![\wऀ-ॿ])"


def _words(*words: str) -> str:
    """A regex that matches any of the words as a whole word. Words are NFC-normalised, like the
    text, so both spellings of a nukta letter (ज़ as one or two code points) match."""
    alternatives = "|".join(re.escape(unicodedata.normalize("NFC", word)) for word in words)
    return f"{_EDGE_BEFORE}(?:{alternatives}){_EDGE_AFTER}"


_MONEY = re.compile(
    "₹|"
    + _words(
        # currency words
        "rs",
        "inr",
        "rupee",
        "rupees",
        "rupaye",
        "rupaiye",
        "rupay",
        "रुपये",
        "रुपए",
        "रुपया",
        "रुपयों",
        "रु",
        "paise",
        "पैसे",
        # big numbers
        "hundred",
        "thousand",
        "lakh",
        "lakhs",
        "crore",
        "crores",
        "sau",
        "hazaar",
        "hazar",
        "hajar",
        "सौ",
        "हज़ार",
        "हजार",
        "लाख",
        "करोड़",
        # tens (not Hinglish "saath" = sixty: it also means "with")
        "twenty",
        "thirty",
        "forty",
        "fifty",
        "sixty",
        "seventy",
        "eighty",
        "ninety",
        "tees",
        "chalis",
        "chaalis",
        "pachas",
        "pachaas",
        "assi",
        "nabbe",
        "बीस",
        "तीस",
        "चालीस",
        "पचास",
        "साठ",
        "सत्तर",
        "अस्सी",
        "नब्बे",
        # teens: an amount too ("fifteen")
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
        "gyarah",
        "barah",
        "terah",
        "chaudah",
        "pandrah",
        "solah",
        "satrah",
        "atharah",
        "unnis",
        "ग्यारह",
        "बारह",
        "तेरह",
        "चौदह",
        "पंद्रह",
        "सोलह",
        "सत्रह",
        "अठारह",
        "उन्नीस",
    )  # fmt: skip
)

# Clock numbers, for "five am". Alone they are too common ("one moment"), so only before "am".
_CLOCK_NUMBERS = _words(
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "ek", "do", "teen", "char", "chaar", "paanch", "panch", "chhe", "che", "saat", "aath", "nau", "das",
    "gyarah", "barah",
    "एक", "दो", "तीन", "चार", "पांच", "पाँच", "छह", "छः", "सात", "आठ", "नौ", "दस", "ग्यारह", "बारह",
)  # fmt: skip
_TIME = re.compile(
    _words("o'clock", "o’clock", "oclock", "baje", "बजे", "pm", "a.m.", "p.m.")
    + "|"
    + _CLOCK_NUMBERS
    + r"\s+am"
    + _EDGE_AFTER
)

_DATE = re.compile(
    _words(
        "tomorrow",
        "kal",
        "parso",
        "parson",
        "कल",
        "परसों",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "somvar",
        "mangalvar",
        "budhvar",
        "guruvar",
        "shukravar",
        "shanivar",
        "ravivar",
        "सोमवार",
        "मंगलवार",
        "बुधवार",
        "गुरुवार",
        "बृहस्पतिवार",
        "शुक्रवार",
        "शनिवार",
        "रविवार",
        # not "may": "May I ..." is common; "15 May" fails the digit rule anyway
        "january",
        "february",
        "march",
        "april",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "जनवरी",
        "फ़रवरी",
        "फरवरी",
        "मार्च",
        "अप्रैल",
        "मई",
        "जून",
        "जुलाई",
        "अगस्त",
        "सितंबर",
        "सितम्बर",
        "अक्टूबर",
        "नवंबर",
        "नवम्बर",
        "दिसंबर",
        "दिसम्बर",
    )  # fmt: skip
)


# Parts of the day and clock phrases (Story 6.7 review): "this evening", "aaj shaam", "half past".
# A greeting ("Good morning") is not a promise, so "good " just before the word is allowed.
# Not "today" / "aaj" alone: "How can I help you today?" is too common.
_PART_OF_DAY = re.compile(
    r"(?<!good )"
    + _words(
        "morning",
        "afternoon",
        "evening",
        "tonight",
        "noon",
        "midnight",
        "half past",
        "quarter past",
        "quarter to",
        "subah",
        "dopahar",
        "shaam",
        "sham",
        "raat",
        "saade",
        "sawa",
        "paune",
        "सुबह",
        "दोपहर",
        "शाम",
        "रात",
        "साढ़े",
        "सवा",
        "पौने",
    )  # fmt: skip
)
_WEEK = re.compile(_words("next week", "this week", "weekend", "agle hafte", "is hafte", "अगले हफ्ते", "इस हफ्ते"))

# A promise of "how soon" (Story 9.3, FR-20): "in ten minutes", "ek ghante mein", "ten minutes away",
# "it takes an hour". The AI knows that the technician is on the way, so a Customer asks when.
# An amount alone is fine: "an hour ago" is not a promise.
_SOME = _words(
    "a", "an", "half an", "a few", "few", "a couple of",
    "aadhe", "adhe", "kuch", "dedh", "dhai", "pandrah", "bees", "tees",
    "आधे", "कुछ", "डेढ़", "ढाई", "पंद्रह", "बीस", "तीस",
)  # fmt: skip
_ONE_AMOUNT = f"(?:{_CLOCK_NUMBERS}|{_SOME})"
# Also two joined numbers: "five to ten", "one or two", "das se pandrah". (_MONEY refuses "fifteen", "twenty" and up.)
_AMOUNT = rf"{_ONE_AMOUNT}(?:(?:\s*[-–]\s*|\s+{_words('or', 'to', 'ya', 'se', 'या', 'से')}\s+){_ONE_AMOUNT})?"
# Small words between "in" / "takes" and the amount: "in just about ten minutes", "in less than an hour".
_ABOUT = rf"(?:{_words('just', 'only', 'about', 'around', 'less than', 'under', 'another', 'the next', 'the')}\s+)*"
_UNIT = _words("minute", "minutes", "min", "mins", "hour", "hours")
_UNIT_HINDI = _words(
    "minute", "minutes", "min", "ghanta", "ghante", "ghanton", "मिनट", "मिनटों", "घंटा", "घंटे", "घंटों"
)  # fmt: skip
_COMES = _words("come", "comes", "coming", "reach", "arrive", "arrives", "be there", "be here")
_HOW_SOON = re.compile(
    "|".join(
        [
            # "in ten minutes", "within the hour"
            rf"{_words('in', 'within')}\s+{_ABOUT}(?:{_AMOUNT}\s+)?{_UNIT}",
            # "he will come after an hour". Not every "after": "does the AC stop after an hour?"
            rf"{_COMES}[^.?!]*\s{_words('after')}\s+{_ABOUT}{_AMOUNT}\s+{_UNIT}",
            # "ten minutes away"
            rf"{_AMOUNT}\s+{_UNIT}\s+{_words('away')}",
            # "it will take about an hour"
            rf"{_words('take', 'takes')}\s+{_ABOUT}{_AMOUNT}\s+{_UNIT}",
            # "kuch hi minute mein". Not "main": it is also "I" ("ek minute main check karta hoon").
            rf"{_AMOUNT}\s+(?:{_words('hi', 'ही')}\s+)?{_UNIT_HINDI}\s+"
            + _words("mein", "me", "ke andar", "ke bheetar", "में", "के अंदर", "के भीतर"),
        ]
    )
)


def check_reply(text: str, allowed: tuple[str, ...] = (), devanagari_ok: bool = True) -> Failure | None:
    """The first rule the draft breaks, or None when it may be sent. Order: digit, money, time, date,
    script. allowed: the Business's own Service names. They are taken out before the check, so a
    Service named "2BHK deep clean" can be said (Story 6.7 review). Any other digit still fails.
    devanagari_ok: False when the Customer never wrote Devanagari. A Hinglish Customer writes Hindi
    in Roman letters, and the model sometimes answers in Devanagari anyway (CI eval on PR #132)."""
    text = unicodedata.normalize("NFC", text).casefold()
    for name in allowed:
        text = text.replace(unicodedata.normalize("NFC", name).casefold(), " ")
    # Any digit, in any script: ASCII, Devanagari (४९९), full-width, and so on.
    if any(char.isdigit() for char in text):
        return "digit"
    if _MONEY.search(text):
        return "money"
    if _TIME.search(text) or _PART_OF_DAY.search(text) or _HOW_SOON.search(text):
        return "time"
    if _DATE.search(text) or _WEEK.search(text):
        return "date"
    if not devanagari_ok and has_devanagari(text):
        return "script"
    return None


def has_devanagari(text: str) -> bool:
    """True when the text has any Devanagari character (a letter, a vowel sign, or a danda)."""
    return any(_is_devanagari(char) for char in text)


def other_script(text: str) -> bool:
    """True when the text has a letter that is not Latin or Devanagari. Emoji, digits, and
    punctuation are not letters, so they never count."""
    return any(unicodedata.category(char).startswith("L") and not _known_letter(char) for char in text)


def _known_letter(char: str) -> bool:
    code = ord(char)
    return (
        code < 0x0250  # Latin, with accents (é)
        or 0x1E00 <= code <= 0x1EFF  # Latin Extended Additional
        or _is_devanagari(char)
    )


def _is_devanagari(char: str) -> bool:
    code = ord(char)
    return 0x0900 <= code <= 0x097F or 0xA8E0 <= code <= 0xA8FF  # Devanagari, Devanagari Extended
