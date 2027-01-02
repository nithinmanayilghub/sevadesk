# The words of an answer (story 10.1, FR-35, FR-36): fixed sentences in English or Hindi, filled in
# by code. No AI writes here, so these tests check the exact text.
from datetime import date

import pytest

from app.modules.assistant.report import Line, PeriodResult, Report
from app.modules.assistant.request import DateRange, Period, ReportRequest
from app.modules.assistant.wording import about, language_of, refuse, write_answer

WEEK = DateRange(date(2026, 11, 30), date(2026, 12, 6))
LAST_WEEK = DateRange(date(2026, 11, 23), date(2026, 11, 29))
TOPICS = ("completed_jobs", "bookings_by_status", "new_conversations", "waiting_requests")


def _result(count=0, value=None, by_status=None, lines=(), kind="this_week", dates=WEEK, finished=False):
    period = Period(kind=kind) if kind else None
    return PeriodResult(period, dates if kind else None, finished, count, value, by_status, tuple(lines))


def _report(
    topic, *results, service_name=None, split_by=None, status=None, count_difference=None, value_difference=None
):
    request = ReportRequest(topic=topic, split_by=split_by, status=status)
    return Report(request, service_name, results, count_difference, value_difference)


@pytest.mark.parametrize(
    ("question", "language"),
    [("How many jobs?", "en"), ("kitne kaam hue?", "en"), ("कितने काम हुए?", "hi"), ("AC के jobs?", "hi")],
)
def test_language_follows_the_script_of_the_question(question, language):
    assert language_of(question) == language


@pytest.mark.parametrize(
    ("topic", "count", "value", "en", "hi"),
    [
        (
            "completed_jobs", 3, 449700,
            "Finished jobs: 3. Value of finished jobs: ₹4,497.",
            "पूरे हुए काम: 3। पूरे हुए कामों की कीमत: ₹4,497।",
        ),
        ("bookings_by_status", 5, None, "Bookings: 5.", "बुकिंग: 5।"),
        ("new_conversations", 7, None, "New chats: 7.", "नई चैट: 7।"),
        ("waiting_requests", 2, None, "Waiting booking requests: 2.", "इंतज़ार में बुकिंग अनुरोध: 2।"),
    ],
)  # fmt: skip
def test_main_sentence(topic, count, value, en, hi):
    report = _report(topic, _result(count, value, {"confirmed": 5} if topic == "bookings_by_status" else None))
    assert write_answer(report, "en").text == en
    assert write_answer(report, "hi").text == hi


@pytest.mark.parametrize("topic", TOPICS)
def test_no_answer_says_earned_or_revenue(topic):
    # The Price is a "starting from" amount, not money received (FR-36).
    text = write_answer(_report(topic, _result(1, 49900)), "en").model_dump_json().lower()
    assert "earn" not in text
    assert "revenue" not in text


def test_note_is_only_for_finished_jobs():
    note = write_answer(_report("completed_jobs", _result(1, 49900)), "en").note
    assert note == 'The final amount can differ: each Price is a "starting from" amount.'
    assert (
        write_answer(_report("completed_jobs", _result(1, 49900)), "hi").note
        == "अंतिम रकम अलग हो सकती है: हर कीमत शुरुआती कीमत है।"
    )
    assert write_answer(_report("new_conversations", _result(1)), "en").note is None


def test_status_lines_are_shown():
    report = _report("bookings_by_status", _result(3, by_status={"confirmed": 2, "expired": 1}))
    [part] = write_answer(report, "en").parts
    assert [(line.label, line.text) for line in part.lines] == [("Confirmed", "2"), ("Expired", "1")]
    [part] = write_answer(report, "hi").parts
    assert [line.label for line in part.lines] == ["पक्की", "समय निकल गया"]


def test_split_lines_say_their_own_numbers():
    jobs = [Line("AC service", 2, 299800, None), Line("Fan repair", 0, 0, None)]
    answer = write_answer(
        _report("completed_jobs", _result(2, 299800, lines=jobs), service_name=None, split_by="service"), "en"
    )
    assert [(line.label, line.text) for line in answer.parts[0].lines] == [
        ("AC service", "2 · ₹2,998"),
        ("Fan repair", "0 · ₹0"),
    ]

    people = [Line("a@example.com", 3, None, {"confirmed": 2, "cancelled": 1}), Line(None, 1, None, {"requested": 1})]
    report = _report("bookings_by_status", _result(4, by_status={}, lines=people), split_by="technician")
    assert [(line.label, line.text) for line in write_answer(report, "en").parts[0].lines] == [
        ("a@example.com", "3 · Confirmed: 2, Cancelled: 1"),
        ("No Technician", "1 · Requested: 1"),
    ]
    assert write_answer(report, "hi").parts[0].lines[1].label == "कोई तकनीशियन नहीं"


def test_counted_says_what_the_code_counted():
    report = _report("completed_jobs", _result(1, 49900), service_name="AC service", split_by="technician")
    assert write_answer(report, "en").counted == "Finished jobs · AC service · by Technician"
    assert write_answer(report, "hi").counted == "पूरे हुए काम · AC service · तकनीशियन के हिसाब से"
    assert write_answer(_report("waiting_requests", _result(1)), "en").counted == "Waiting booking requests"


@pytest.mark.parametrize(
    ("kind", "dates", "finished", "en", "hi"),
    [
        (
            "this_week", WEEK, False,
            "This week (30 Nov 2026 – 6 Dec 2026, not finished yet)",
            "इस हफ़्ते (30 नवंबर 2026 – 6 दिसंबर 2026, अभी पूरा नहीं हुआ)",
        ),
        (
            "last_week", LAST_WEEK, True,
            "Last week (23 Nov 2026 – 29 Nov 2026)",
            "पिछले हफ़्ते (23 नवंबर 2026 – 29 नवंबर 2026)",
        ),
        (
            "yesterday", DateRange(date(2026, 11, 29), date(2026, 11, 29)), True,
            "Yesterday (29 Nov 2026)",
            "कल (बीता हुआ) (29 नवंबर 2026)",
        ),
        (None, None, True, "All time", "अब तक का कुल"),
    ],
)  # fmt: skip
def test_period_label(kind, dates, finished, en, hi):
    report = _report("new_conversations", _result(1, kind=kind, dates=dates, finished=finished))
    assert write_answer(report, "en").parts[0].period == en
    assert write_answer(report, "hi").parts[0].period == hi


@pytest.mark.parametrize(
    ("finished", "label"),
    [(True, "5 Nov 2026 – 7 Nov 2026"), (False, "5 Nov 2026 – 7 Nov 2026 (not finished yet)")],
)
def test_given_dates_show_only_the_dates(finished, label):
    period = Period(kind="dates", start_date=date(2026, 11, 5), end_date=date(2026, 11, 7))
    dates = DateRange(date(2026, 11, 5), date(2026, 11, 7))
    result = PeriodResult(period, dates, finished, 1, None, None, ())
    assert write_answer(_report("new_conversations", result), "en").parts[0].period == label


def test_waiting_requests_without_a_period_are_waiting_now():
    report = _report("waiting_requests", _result(2, kind=None))
    assert write_answer(report, "en").parts[0].period == "Waiting now"
    assert write_answer(report, "hi").parts[0].period == "अभी इंतज़ार में"


def test_zero_result_says_nothing_found_and_has_no_lines():
    lines = [Line("AC service", 0, 0, None)]
    report = _report("completed_jobs", _result(0, 0, lines=lines), split_by="service")
    answer = write_answer(report, "en")
    assert answer.answered is True  # we understood the question; there is just nothing to count
    assert answer.text == "Nothing found for this period."
    assert answer.parts[0].lines == []
    assert answer.note is None
    assert write_answer(report, "hi").text == "इस अवधि में कुछ नहीं मिला।"


def _comparison(first: int, second: int, value_difference: int):
    results = (_result(first, first * 49900), _result(second, second * 49900, kind="last_week", dates=LAST_WEEK))
    return _report("completed_jobs", *results, count_difference=first - second, value_difference=value_difference)


def test_comparison_says_the_difference_and_both_numbers():
    answer = write_answer(_comparison(3, 1, 99800), "en")
    assert answer.text == "Difference: +2. Difference in value: +₹998."
    assert [part.text for part in answer.parts] == [
        "Finished jobs: 3. Value of finished jobs: ₹1,497.",
        "Finished jobs: 1. Value of finished jobs: ₹499.",
    ]
    assert write_answer(_comparison(1, 3, -99800), "hi").text == "अंतर: -2। कीमत में अंतर: -₹998।"


@pytest.mark.parametrize(
    ("paise", "text"), [(-99800, "-₹998"), (-149800, "-₹1,498"), (99800, "+₹998"), (0, "₹0"), (-50, "-₹0.50")]
)
def test_signed_money(paise, text):
    assert write_answer(_comparison(1, 1, paise), "en").text == f"Difference: 0. Difference in value: {text}."


def test_comparison_with_one_empty_side_shows_the_difference():
    answer = write_answer(_comparison(0, 2, -99800), "en")
    assert answer.text == "Difference: -2. Difference in value: -₹998."
    # Both numbers (FR-36): with one empty side the Owner still sees its 0.
    assert answer.parts[0].text == "Finished jobs: 0. Value of finished jobs: ₹0."


def test_comparison_with_one_empty_side_keeps_its_split():
    # "Who did more than last week?": in the empty week each Technician still has a line, with 0.
    results = (
        _result(0, 0, lines=[Line("a@example.com", 0, 0, None)]),
        _result(1, 49900, lines=[Line("a@example.com", 1, 49900, None)], kind="last_week", dates=LAST_WEEK),
    )
    report = _report("completed_jobs", *results, split_by="technician", count_difference=-1, value_difference=-49900)
    assert [part.lines[0].text for part in write_answer(report, "en").parts] == ["0 · ₹0", "1 · ₹499"]


def test_comparison_with_two_empty_sides_says_nothing_found():
    assert write_answer(_comparison(0, 0, 0), "en").text == "Nothing found for this period."


def test_one_status_is_named_in_every_line():
    # Regression (review of story 10.1): "how many were cancelled?" must not get a number about all
    # Bookings. The answer names the status, so the Owner sees what was counted.
    results = (_result(0), _result(1, kind="last_week", dates=LAST_WEEK, finished=True))
    report = _report("bookings_by_status", *results, status="cancelled", count_difference=-1)
    answer = write_answer(report, "en")
    assert (answer.text, answer.counted) == ("Difference: -1.", "Bookings (Cancelled)")
    assert [part.text for part in answer.parts] == ["Bookings (Cancelled): 0.", "Bookings (Cancelled): 1."]
    hindi = write_answer(report, "hi")
    assert (hindi.counted, hindi.parts[1].text) == ("बुकिंग (रद्द)", "बुकिंग (रद्द): 1।")


def test_cannot_answer_has_no_number():
    answer = refuse("cannot_answer", "en")
    assert answer.answered is False
    assert answer.text == "I can't answer that question. Try one of these:"
    assert (answer.counted, answer.parts, answer.note) == (None, [], None)
    assert refuse("cannot_answer", "hi").text == "इस सवाल का जवाब नहीं मिल सकता। इनमें से कोई पूछें:"


def test_a_follow_up_with_nothing_before_it_asks_for_the_full_question():
    answer = refuse("needs_full_question", "en")
    assert answer.answered is False
    assert answer.text == "Please ask the full question. For example:"
    assert refuse("needs_full_question", "hi").text == "कृपया पूरा सवाल पूछें। जैसे:"


def test_about_says_what_was_counted_and_when():
    # The line in the list of Saved Answers. Code writes it, so it is there also without the AI's words.
    last_week = _result(1, kind="last_week", dates=LAST_WEEK, finished=True)
    one = write_answer(_report("completed_jobs", last_week, service_name="AC service"), "en")
    assert about(one) == "Finished jobs · AC service · Last week (23 Nov 2026 – 29 Nov 2026)"

    two = write_answer(_report("new_conversations", _result(2), last_week, count_difference=1), "en")
    assert about(two) == (
        "New chats · This week (30 Nov 2026 – 6 Dec 2026, not finished yet) / Last week (23 Nov 2026 – 29 Nov 2026)"
    )

    assert about(write_answer(_report("new_conversations", _result(1, kind=None)), "hi")) == "नई चैट · अब तक का कुल"
