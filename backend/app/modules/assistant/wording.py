# The words of an answer (story 10.1, FR-35, FR-36): fixed sentences, filled in by code. No AI writes
# here, so an answer can never hold a number that the code did not calculate.
#
# Two languages: Hindi when the question has a Devanagari letter, else English. A Hinglish question
# gets English: a person who types in Roman letters may not read Devanagari.
# "Value of finished jobs", never "earned": a Price is a "starting from" amount (FR-36).
# "Label: number", not "3 jobs": no plural rules. Pure code: no database, no clock.
from dataclasses import dataclass
from datetime import date

from app.core.text import format_rupees, has_devanagari
from app.modules.assistant.report import Line, PeriodResult, Report
from app.modules.assistant.request import PeriodKind, ReportRequest, Split, Topic
from app.modules.assistant.schemas import AnswerLine, AnswerOut, AnswerPart, Language
from app.modules.assistant.understand import Refusal
from app.modules.bookings.schemas import BookingState


@dataclass(frozen=True)
class _Words:
    """Every fixed text of one language."""

    stop: str  # the end of a sentence
    counts: dict[Topic, str]  # the label before the number
    value: str
    nothing: str
    difference: str
    value_difference: str
    note: str
    refusals: dict[Refusal, str]  # the page shows example questions below it
    no_technician: str
    all_time: str
    waiting_now: str
    not_finished: str
    counted: dict[Topic, str]
    splits: dict[Split, str]
    states: dict[BookingState, str]
    periods: dict[PeriodKind, str]  # "dates" has none: it shows only its dates
    months: tuple[str, ...]


_WORDS: dict[Language, _Words] = {
    "en": _Words(
        stop=".",
        counts={
            "completed_jobs": "Finished jobs",
            "bookings_by_status": "Bookings",
            "new_conversations": "New chats",
            "waiting_requests": "Waiting booking requests",
        },
        value="Value of finished jobs",
        nothing="Nothing found for this period",
        difference="Difference",
        value_difference="Difference in value",
        note='The final amount can differ: each Price is a "starting from" amount',
        refusals={
            "cannot_answer": "I can't answer that question. Try one of these:",
            "needs_full_question": "Please ask the full question. For example:",
        },
        no_technician="No Technician",
        all_time="All time",
        waiting_now="Waiting now",
        not_finished="not finished yet",
        counted={
            "completed_jobs": "Finished jobs",
            "bookings_by_status": "Bookings by status",
            "new_conversations": "New chats",
            "waiting_requests": "Waiting booking requests",
        },
        splits={"service": "by Service", "technician": "by Technician"},
        states={
            "requested": "Requested",
            "confirmed": "Confirmed",
            "declined": "Declined",
            "expired": "Expired",
            "completed": "Completed",
            "cancelled": "Cancelled",
        },
        periods={
            "today": "Today",
            "yesterday": "Yesterday",
            "tomorrow": "Tomorrow",
            "this_week": "This week",
            "last_week": "Last week",
            "next_week": "Next week",
            "this_month": "This month",
            "last_month": "Last month",
            "this_year": "This year",
            "last_year": "Last year",
            "last_7_days": "Last 7 days",
            "last_30_days": "Last 30 days",
        },
        months=("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    ),
    "hi": _Words(
        stop="।",
        counts={
            "completed_jobs": "पूरे हुए काम",
            "bookings_by_status": "बुकिंग",
            "new_conversations": "नई चैट",
            "waiting_requests": "इंतज़ार में बुकिंग अनुरोध",
        },
        value="पूरे हुए कामों की कीमत",
        nothing="इस अवधि में कुछ नहीं मिला",
        difference="अंतर",
        value_difference="कीमत में अंतर",
        note="अंतिम रकम अलग हो सकती है: हर कीमत शुरुआती कीमत है",
        refusals={
            "cannot_answer": "इस सवाल का जवाब नहीं मिल सकता। इनमें से कोई पूछें:",
            "needs_full_question": "कृपया पूरा सवाल पूछें। जैसे:",
        },
        no_technician="कोई तकनीशियन नहीं",
        all_time="अब तक का कुल",
        waiting_now="अभी इंतज़ार में",
        not_finished="अभी पूरा नहीं हुआ",
        counted={
            "completed_jobs": "पूरे हुए काम",
            "bookings_by_status": "बुकिंग की स्थिति",
            "new_conversations": "नई चैट",
            "waiting_requests": "इंतज़ार में बुकिंग अनुरोध",
        },
        splits={"service": "सर्विस के हिसाब से", "technician": "तकनीशियन के हिसाब से"},
        states={
            "requested": "अनुरोध",
            "confirmed": "पक्की",
            "declined": "मना की गई",
            "expired": "समय निकल गया",
            "completed": "पूरी हुई",
            "cancelled": "रद्द",
        },
        periods={
            "today": "आज",
            "yesterday": "कल (बीता हुआ)",
            "tomorrow": "कल (आने वाला)",
            "this_week": "इस हफ़्ते",
            "last_week": "पिछले हफ़्ते",
            "next_week": "अगले हफ़्ते",
            "this_month": "इस महीने",
            "last_month": "पिछले महीने",
            "this_year": "इस साल",
            "last_year": "पिछले साल",
            "last_7_days": "पिछले 7 दिन",
            "last_30_days": "पिछले 30 दिन",
        },
        months=(
            "जनवरी",
            "फ़रवरी",
            "मार्च",
            "अप्रैल",
            "मई",
            "जून",
            "जुलाई",
            "अगस्त",
            "सितंबर",
            "अक्टूबर",
            "नवंबर",
            "दिसंबर",
        ),  # fmt: skip
    ),
}


def language_of(question: str) -> Language:
    return "hi" if has_devanagari(question) else "en"


def refuse(refusal: Refusal, language: Language) -> AnswerOut:
    """The answer when we count nothing: we cannot answer, or we need the full question. No number in it."""
    text = _WORDS[language].refusals[refusal]
    return AnswerOut(answered=False, language=language, text=text, counted=None, parts=[], note=None)


def write_answer(report: Report, language: Language) -> AnswerOut:
    """The report in words."""
    words = _WORDS[language]
    topic = report.request.topic
    found = any(result.count > 0 for result in report.results)
    parts = [
        AnswerPart(
            period=_period(result, topic, words),
            text=_numbers(result, report.request, words, found),
            lines=_lines(result, words, found),
        )
        for result in report.results
    ]
    # A comparison leads with the difference. With nothing on either side there is none to show.
    text = _difference(report, words) if found and report.count_difference is not None else parts[0].text
    counted = [words.counted[topic] if report.request.status is None else _label(report.request, words)]
    if report.service_name is not None:
        counted.append(report.service_name)
    if report.request.split_by is not None:
        counted.append(words.splits[report.request.split_by])
    return AnswerOut(
        answered=True,
        language=language,
        text=text,
        counted=" · ".join(counted),
        parts=parts,
        note=words.note + words.stop if topic == "completed_jobs" and found else None,
    )


def about(answer: AnswerOut) -> str:
    """What an answer counted and when: its line in the list of Saved Answers.
    "New chats · This week (…) / Last week (…)" for a comparison."""
    return f"{answer.counted} · {' / '.join(part.period for part in answer.parts)}"


def _label(request: ReportRequest, words: _Words) -> str:
    """What the number counts: "Finished jobs", or with one status "Bookings (Cancelled)"."""
    label = words.counts[request.topic]
    return label if request.status is None else f"{label} ({words.states[request.status]})"


def _numbers(result: PeriodResult, request: ReportRequest, words: _Words, found: bool) -> str:
    """One period's numbers: "Finished jobs: 3. Value of finished jobs: ₹4,497."

    found: False = no period of this answer has anything. In a comparison with one empty period, that
    period says 0, because the Owner asked for both numbers (FR-36)."""
    if not found:
        return words.nothing + words.stop
    text = f"{_label(request, words)}: {result.count}{words.stop}"
    if result.value_paise is not None:
        text += f" {words.value}: {format_rupees(result.value_paise)}{words.stop}"
    return text


def _difference(report: Report, words: _Words) -> str:
    text = f"{words.difference}: {_signed(report.count_difference or 0, str)}{words.stop}"
    if report.value_difference_paise is not None:
        text += f" {words.value_difference}: {_signed(report.value_difference_paise, format_rupees)}{words.stop}"
    return text


def _signed(number: int, write) -> str:
    """+2, -₹998, or 0. The sign goes in front here: format_rupees is only right from 0 up."""
    sign = "+" if number > 0 else "-" if number < 0 else ""
    return sign + write(abs(number))


def _lines(result: PeriodResult, words: _Words, found: bool) -> list[AnswerLine]:
    if not found:
        return []
    if result.lines:  # a split: one line per Service or Technician
        return [AnswerLine(label=line.label or words.no_technician, text=_line(line, words)) for line in result.lines]
    statuses = result.by_status or {}
    return [AnswerLine(label=words.states[state], text=str(count)) for state, count in statuses.items()]


def _line(line: Line, words: _Words) -> str:
    """ "2 · ₹2,998", "3 · Confirmed: 2, Cancelled: 1", or "2"."""
    text = str(line.count)
    if line.value_paise is not None:
        text += f" · {format_rupees(line.value_paise)}"
    if line.by_status:
        text += " · " + ", ".join(f"{words.states[state]}: {count}" for state, count in line.by_status.items())
    return text


def _period(result: PeriodResult, topic: Topic, words: _Words) -> str:
    """ "This week (30 Nov 2026 – 6 Dec 2026, not finished yet)". The dates are always there, so the
    Owner can see exactly which days were counted."""
    if result.period is None or result.dates is None:
        return words.waiting_now if topic == "waiting_requests" else words.all_time
    first, last = _day(result.dates.first, words), _day(result.dates.last, words)
    days = first if first == last else f"{first} – {last}"
    unfinished = [] if result.finished else [words.not_finished]
    name = words.periods.get(result.period.kind)
    if name is None:  # the Owner gave the dates
        return " ".join([days, *(f"({text})" for text in unfinished)])
    return f"{name} ({', '.join([days, *unfinished])})"


def _day(day: date, words: _Words) -> str:
    return f"{day.day} {words.months[day.month - 1]} {day.year}"
