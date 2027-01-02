# The check of the AI's words (story 10.2, FR-36): every number in the text must be in the result that
# our code calculated. A text that fails is dropped, and the Owner sees the plain result.
#
#   "You finished 3 jobs."  + the result has 3  -> None (fine)
#   "You finished 4 jobs."  + the result has 3  -> "number"
#
# The check is strict on purpose. A wrong drop costs only nice words; a wrong number costs trust.
# So a word for a big or a calculated number ("thousand", "double") is always refused: the prompt
# tells the AI to copy the digits.
#
# Known limit: this proves that a number EXISTS in the result, not that it stands in the right place.
# "5 more" instead of "5 fewer" passes. The numbers that code wrote are always right below the text.
#
# Pure code: no database, no AI, no clock.
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.core.text import has_devanagari
from app.modules.assistant.report import Report
from app.modules.assistant.schemas import Language

Problem = Literal["shape", "language", "money_word", "number"]

MAX_CHARACTERS = 400
MAX_SENTENCES = 3


@dataclass(frozen=True)
class Allowed:
    """What the text may say."""

    counts: frozenset[int]
    rupees: frozenset[Decimal] = frozenset()
    names: tuple[str, ...] = ()  # names with digits ("2 BHK cleaning") are not numbers of the result
    days: frozenset[int] = frozenset()  # 7 when the period is "last 7 days"


def allowed_in(report: Report, names: Iterable[str] = ()) -> Allowed:
    """Every number of this result. Dates are not in it: the 30 of "30 Nov" must not excuse "30 jobs"."""
    counts: set[int] = set()
    paise: set[int] = set()
    for part in (part for result in report.results for part in (result, *result.lines)):
        counts.add(part.count)
        counts.update((part.by_status or {}).values())
        if part.value_paise is not None:
            paise.add(part.value_paise)
    if report.count_difference is not None:
        counts.add(abs(report.count_difference))
    if report.value_difference_paise is not None:
        paise.add(abs(report.value_difference_paise))
    days = {"last_7_days": 7, "last_30_days": 30}
    return Allowed(
        counts=frozenset(counts),
        rupees=frozenset(Decimal(amount) / 100 for amount in paise),
        names=tuple(names),
        days=frozenset(days[r.period.kind] for r in report.results if r.period and r.period.kind in days),
    )


def problem_in(text: str, allowed: Allowed, language: Language) -> Problem | None:
    """Why this text may not be shown. None = it is fine."""
    if not text.strip() or len(text) > MAX_CHARACTERS:
        return "shape"
    # Names and "last 7 days" go first, so no later rule sees their digits, dots, or script.
    text = _without_names(_plain(text), allowed)
    if _MARKDOWN.search(text):
        return "shape"
    if len(_SENTENCE_END.findall(text.replace("rs.", "rs "))) > MAX_SENTENCES:
        return "shape"
    if has_devanagari(text) != (language == "hi"):
        return "language"
    if _MONEY_WORD.search(text) or (allowed.rupees and _GOT_MONEY.search(text)):
        return "money_word"
    if _has_wrong_digits(text, allowed) or _has_wrong_number_word(text, allowed):
        return "number"
    return None


# ---------------------------------------------------------------- reading the text

# A word "edge": no letter, digit, or Devanagari sign beside it. The danda (U+0964, U+0965) IS an edge,
# so "पच्चीस।" is seen. Python's \b does not work here: it finds false edges at vowel signs.
_SIGN = r"[\w\u0900-\u0963\u0966-\u097f]"
_BEFORE, _AFTER = rf"(?<!{_SIGN})", rf"(?!{_SIGN})"

_SENTENCE_END = re.compile(r"[.!?।]+(?=\s|$)")
_MARKDOWN = re.compile(r"[*#`]")
_INVISIBLE = re.compile(r"[\u200b-\u200f\u2060]")


def _plain(text: str) -> str:
    """One way to write each word. Hindi has several: "हज़ार" and "हजार", "पाँच" and "पांच"."""
    text = _INVISIBLE.sub("", unicodedata.normalize("NFC", text)).lower()
    return text.replace("\u093c", "").replace("\u0901", "\u0902")  # no nukta; chandrabindu -> anusvara


def _words(words: Iterable[str]) -> str:
    """A pattern for any of these words, as whole words. The longest first: "twenty-five" before "twenty"."""
    parts = [re.escape(_plain(word)).replace(r"\ ", r"[\s-]+") for word in sorted(words, key=len, reverse=True)]
    return rf"{_BEFORE}(?:{'|'.join(parts)}){_AFTER}"


def _without_names(text: str, allowed: Allowed) -> str:
    # A name with no letter ("5") stays: removing it would hide a real number.
    names = [name for name in allowed.names if any(char.isalpha() for char in name)]
    if names:
        text = re.sub(_words(names), " ", text)
    for days in allowed.days:
        text = _DAYS[days].sub(" ", text)
    return text


_DAYS = {
    days: re.compile(rf"{_BEFORE}(?:(?:last|past)\s+(?:{number})\s+days|पिछले\s+(?:{number})\s+(?:दिनों|दिन)){_AFTER}")
    for days, number in {7: "7|७|seven|सात", 30: "30|३०|thirty|तीस"}.items()
}


# ---------------------------------------------------------------- words for money received

# The Price is a "starting from" amount, and nobody has paid in this app. So never "earned" (FR-36).
_MONEY_WORD = re.compile(
    _words(
        "earn earns earned earning earnings revenue income profit profits sales turnover paid payment payments "
        "revenues incomes sale pay paying कमाई कमायी कमाया कमाये कमाए कमा आय आमदनी मुनाफा राजस्व बिक्री भुगतान "
        "sell selling sold kamai kamayi kamaya kamaye".split()
    )
)
# Fine for chats ("You received 3 new chats"), but with an amount they also mean "earned".
_GOT_MONEY = re.compile(
    _words(
        [
            "brought in",
            "took in",
            *"made got receive received collect collected generate generated मिले मिला मिली प्राप्त वसूल".split(),
        ]
    )
)


# ---------------------------------------------------------------- numbers in digits

_CURRENCY = r"(?:₹|rs\.?|inr|rupees?|रुपये|रुपए|रुपया|रु\.?)"  # "customers 3" is not "rs 3"
# Any script: \d also matches "१". Commas are only for reading, so "1,499" is one number.
_DIGITS = re.compile(
    rf"(?P<before>{_BEFORE}{_CURRENCY}\s*)?(?P<number>\d+(?:,\d+)*(?:\.\d+)?)(?P<after>\s*{_CURRENCY}{_AFTER})?"
)


def _has_wrong_digits(text: str, allowed: Allowed) -> bool:
    # "½" and "②" are numbers but not digits. A percent is always a number that the AI worked out.
    if any(char in "%٪" or (char.isnumeric() and not char.isdecimal()) for char in text):
        return True
    for match in _DIGITS.finditer(text):
        # Stuck to a letter ("3k", "1st") or to a dot (".5"): not a number that our code wrote.
        start, end = match.span("number")
        if re.match(_SIGN, text[end : end + 1]) or (
            not match["before"] and re.match(rf"{_SIGN}|\.", text[start - 1 : start])
        ):
            return True
        number = Decimal(match["number"].replace(",", ""))
        is_money = match["before"] or match["after"]
        if number not in allowed.rupees and (is_money or number not in allowed.counts):
            return True
    return False


# ---------------------------------------------------------------- numbers in words


def _number_words() -> dict[str, int]:
    """0 to 99 in English, in Hindi, and in Hinglish (Hindi in English letters)."""
    small = (
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen"
    ).split()
    words = {word: number for number, word in enumerate(small)}
    for ten, name in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2):
        words[name] = ten * 10
        words |= {f"{name} {small[unit]}": ten * 10 + unit for unit in range(1, 10)}
    words |= {_plain(word): number for number, spellings in enumerate(_HINDI.split()) for word in _spellings(spellings)}
    words |= {word: number for number, spellings in enumerate(_HINGLISH.split()) for word in spellings.split("/")}
    # "do" is also an English word, so it is the number 2 only before a thing that we count.
    words |= {f"do {thing}": 2 for thing in "kaam booking bookings chat chats".split()}
    return words | {"single": 1, "couple": 2, "pair": 2}


def _spellings(entry: str) -> set[str]:
    """The spellings of one entry, and two common short forms of each: "चालिस" for "चालीस", and a
    word without its dot: "चौतीस" for "चौंतीस". A spelling that is missing would pass unseen."""
    words = {_plain(word) for word in entry.split("/")}
    words |= {word.replace("लीस", "लिस") for word in words}
    return words | {word.replace("\u0902", "") for word in words}


# One entry for each number from 0 to 99, in order; "/" between two spellings.
_HINDI = """
शून्य एक दो तीन चार पांच छह/छः/छे/छ सात आठ नौ
दस ग्यारह बारह तेरह चौदह पंद्रह/पन्द्रह सोलह सत्रह/सतरह अठारह/अट्ठारह उन्नीस
बीस इक्कीस बाईस/बाइस तेईस/तेइस चौबीस पच्चीस छब्बीस सत्ताईस/सत्ताइस अट्ठाईस/अट्ठाइस/अठाईस उनतीस/उन्तीस
तीस इकतीस/इकत्तीस बत्तीस तैंतीस/तेंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस/उन्तालीस
चालीस इकतालीस बयालीस/बयालिस तैंतालीस/तेंतालीस चौवालीस/चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास/उन्चास
पचास इक्यावन बावन तिरपन/तिरेपन चौवन पचपन छप्पन सत्तावन अट्ठावन/अठावन उनसठ
साठ इकसठ बासठ तिरसठ/तिरेसठ चौंसठ/चौसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर/उनहतर
सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी/उन्यासी/उन्नासी
अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी/सतासी अट्ठासी/अठासी नवासी
नब्बे इक्यानवे/इक्यानबे बानवे/बानबे तिरानवे/तिरानबे चौरानवे/चौरानबे पचानवे/पंचानवे/पचानबे छियानवे/छियानबे सत्तानवे/सत्तानबे अट्ठानवे/अठानवे/अट्ठानबे निन्यानवे/निन्यानबे
"""  # noqa: E501 - one line for each ten, so a missing word is easy to see
# The same for Hinglish. People spell it freely, so this holds only the common spellings. "-" = no word here.
_HINGLISH = """
shunya ek - teen char/chaar paanch/panch chhe/chhah/chah/che saat aath/aanth nau
das/dus gyarah/gyara barah/baarah terah chaudah/chauda pandrah/pandra solah satrah/satra atharah/athara unnis/unnees
bees/bis ikkis/ikkees bais/baees teis/tees/teees chaubis/chaubees pachis/pachees/pachchis/pachchees chhabbis/chabbis/chhabbees sattais/sattaees atthais/athais untis/unatis
tis ikattis/iktis battis/battees taintis chauntis paintis chhattis/chattis saintis adtis/artis untalis/unchalis
chalis/chaalis/chalees iktalis bayalis taintalis/tetalis chauvalis/chavalis paintalis chhiyalis/chiyalis saintalis adtalis/artalis unchas
pachas/pachaas ikyavan/ikyawan bavan/bawan tirpan chauvan/chauwan pachpan chhappan/chappan sattavan/sattawan atthavan/athavan/athawan unsath
saath/sath iksath basath tirsath chaunsath paisath/painsath chhiyasath/chiyasath sadsath/sarsath adsath/arsath unhattar
sattar ikhattar bahattar tihattar chauhattar pachhattar/pachattar chhihattar/chihattar satahattar/sathattar athhattar/athattar unasi/unyasi
assi ikyasi bayasi tirasi chaurasi pachasi chhiyasi/chiyasi sattasi/satasi atthasi/athasi navasi/nawasi
nabbe ikyanve/ikyanave banve/banave tiranve/tiranave chauranve/chauranave pachanve/panchanve chhiyanve/chiyanve sattanve/sattanave atthanve/athanve ninyanve/ninyanave
"""  # noqa: E501
_NUMBER_WORDS = _number_words()
_NUMBER_WORD = re.compile(
    rf"(?P<before>{_BEFORE}{_CURRENCY}\s*)?(?P<word>{_words(_NUMBER_WORDS)})(?P<after>\s*{_CURRENCY}{_AFTER})?"
)

# Too big for the list above, or worked out by the AI.
_NEVER = re.compile(
    _words(
        "hundred hundreds thousand thousands million millions billion billions lakh lakhs crore crores dozen dozens "
        "half halves halved halving third thirds quarter quarters double doubled doubles doubling twice twofold "
        "triple tripled triples tripling threefold quadrupled times percent "
        "सैकड़ा सैकड़ों हजारों लाखों करोड़ों अरबों दर्जनों दुगुना दुगुने दुगुनी दुगना दुगने दुगनी तिगुना तिगुने तिगुनी चौगुना चौगुने चौगुनी "
        "सौ हजार लाख करोड़ अरब दर्जन आधा आधे आधी डेढ़ ढाई सवा साढ़े पौने तिहाई चौथाई गुना दोगुना दोगुने दोगुनी "
        "प्रतिशत फीसदी sau hazaar hazar hazaron lakhon dugna duguna dugni tiguna tigna aadha aadhe adha".split()
    )
)
# "No jobs" says 0, and so does "did not finish any jobs". In Hindi: "कोई काम पूरा नहीं हुआ", "काम नहीं हुए".
# A "not" alone is fine: "this week is not finished yet".
_NOTHING = re.compile(
    "|".join(
        [
            _words(["no", "none", "nothing"]),
            rf"(?:{_BEFORE}not|n['’]t){_AFTER}[^.!?।]*{_BEFORE}any{_AFTER}",
            rf"{_BEFORE}कोई{_AFTER}[^.!?।]*{_BEFORE}नहीं{_AFTER}",
            rf"{_BEFORE}koi{_AFTER}[^.!?।]*{_BEFORE}nahin?{_AFTER}",
            rf"{_BEFORE}(?:काम|बुकिंग|चैट)\s+(?:(?:पूरा|पूरे|पूरी)\s+)?नहीं{_AFTER}",
        ]
    )
)


def _has_wrong_number_word(text: str, allowed: Allowed) -> bool:
    if _NEVER.search(text) or (_NOTHING.search(text) and 0 not in allowed.counts):
        return True
    for match in _NUMBER_WORD.finditer(text):
        number = _NUMBER_WORDS[re.sub(r"[\s-]+", " ", match["word"])]
        # "three rupees" is an amount, as "₹3" is: a count of 3 does not excuse it.
        if number not in (allowed.rupees if match["before"] or match["after"] else allowed.counts):
            return True
    return False
