# check_words (story 10.2, FR-36): the AI's text passes only when every number in it is in the
# calculated result. Most tests use one result: 3 finished jobs, ₹1,499, and a line with 2 of them.
from datetime import date
from decimal import Decimal

import pytest

from app.modules.assistant.check_words import Allowed, allowed_in, problem_in
from app.modules.assistant.report import Line, PeriodResult, Report
from app.modules.assistant.request import DateRange, Period, ReportRequest

NOVEMBER = DateRange(date(2026, 11, 1), date(2026, 11, 30))
ALLOWED = Allowed(counts=frozenset({3, 2}), rupees=frozenset({Decimal(1499)}))
CHATS = Allowed(counts=frozenset({3}))  # a result without money


def _result(count, value=None, by_status=None, lines=(), kind="last_month"):
    return PeriodResult(Period(kind=kind), NOVEMBER, True, count, value, by_status, tuple(lines))


def _report(topic, *results, count_difference=None, value_difference=None):
    return Report(ReportRequest(topic=topic), None, results, count_difference, value_difference)


@pytest.mark.parametrize(
    "text",
    [
        "You finished 3 jobs. Their value is ₹1,499.",
        "The value is 1499.",
        "Value of finished jobs: ₹1,499.00.",
        "Value: Rs. 1,499 for 3 jobs.",
        "The value is 1499 rupees.",
        "Three jobs were finished.",
    ],
)
def test_right_numbers_pass(text):
    assert problem_in(text, ALLOWED, "en") is None


@pytest.mark.parametrize(
    "text", ["3 काम पूरे हुए। कीमत ₹१४९९ है।", "तीन काम पूरे हुए।", "पूरे हुए काम: तीन।", "कीमत १,४९९ रुपये है।"]
)
def test_right_hindi_numbers_pass(text):
    assert problem_in(text, ALLOWED, "hi") is None


@pytest.mark.parametrize(
    "text",
    [
        "You finished 4 jobs.",
        "Four jobs.",
        "Jobs: ４.",  # a full-width digit
        "Twenty-five jobs.",
        "twenty three jobs",
        "About ₹1,500.",
        "₹1,499.50 in total.",
        "₹3 in total.",  # 3 is a count, not an amount
        "They are worth 3 rupees.",
        "Rs. 3 in total.",
        "3k jobs.",
        "Jobs: ½.",
        "Up 50%.",
        "One thousand four hundred.",
        "One million jobs.",
        "Double the last week.",
        "3 times more than last week.",
        "A third of the jobs.",
        "You finished no jobs.",
        "7 jobs.",
        "30 jobs.",
    ],
)
def test_another_number_is_refused(text):
    assert problem_in(text, ALLOWED, "en") == "number"


@pytest.mark.parametrize(
    "text",
    [
        "४ काम पूरे हुए।",
        "पूरे हुए काम: पच्चीस।",  # the danda touches the word
        "पाँच काम पूरे हुए।",
        "पांच काम पूरे हुए।",
        "छः काम पूरे हुए।",
        "एक हज़ार काम।",
        "दो करोड़ काम।",
        "दोगुना काम हुआ।",
        "तीन गुना काम हुआ।",
        "ढाई गुना काम हुआ।",
        "कीमत 3 रुपये है।",
        "कोई काम पूरा नहीं हुआ।",
    ],
)
def test_another_hindi_number_is_refused(text):
    assert problem_in(text, ALLOWED, "hi") == "number"


def test_no_jobs_is_right_when_the_count_is_zero():
    zero = Allowed(counts=frozenset({0}))
    assert problem_in("You finished no jobs.", zero, "en") is None
    assert problem_in("कोई काम पूरा नहीं हुआ।", zero, "hi") is None


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("You earned ₹1,499.", "en"),
        ("Revenue: ₹1,499.", "en"),
        ("You made ₹1,499.", "en"),
        ("कमाई ₹1,499 है।", "hi"),
        ("यह आपकी कमाई।", "hi"),
        ("आपको ₹1,499 मिले।", "hi"),
    ],
)
def test_money_words_are_refused(text, language):
    # The Price is a "starting from" amount, not money received.
    assert problem_in(text, ALLOWED, language) == "money_word"


def test_received_is_fine_for_chats():
    assert problem_in("You received 3 new chats.", CHATS, "en") is None
    assert problem_in("You earned 3 new chats.", CHATS, "en") == "money_word"


@pytest.mark.parametrize("text", ["", "   ", "a" * 401, "One. Two. Three. Four.", "You finished **3** jobs."])
def test_bad_shape_is_refused(text):
    assert problem_in(text, ALLOWED, "en") == "shape"


def test_a_dot_inside_a_name_or_rs_is_not_a_sentence_end():
    allowed = Allowed(ALLOWED.counts, ALLOWED.rupees, names=("A.C. service",))
    assert problem_in("A.C. service: 3 jobs. Value: Rs. 1,499. Good.", allowed, "en") is None


def test_the_text_is_in_the_language_of_the_question():
    assert problem_in("3 काम पूरे हुए।", ALLOWED, "en") == "language"
    assert problem_in("You finished 3 jobs.", ALLOWED, "hi") == "language"
    with_name = Allowed(ALLOWED.counts, ALLOWED.rupees, names=("पंखा मरम्मत",))
    assert problem_in("You finished 3 पंखा मरम्मत jobs.", with_name, "en") is None


def test_digits_in_a_service_name_neither_hurt_nor_help():
    allowed = Allowed(ALLOWED.counts, ALLOWED.rupees, names=("2 BHK cleaning", "AC ₹499 offer", "5"))
    assert problem_in("You finished 3 2 BHK cleaning jobs.", allowed, "en") is None
    assert problem_in("AC ₹499 offer: 3 jobs.", allowed, "en") is None
    assert problem_in("You finished 499 jobs.", allowed, "en") == "number"
    assert problem_in("You finished 5 jobs.", allowed, "en") == "number"  # a name with no letter is not removed


def test_the_days_of_the_period_may_be_named():
    allowed = Allowed(ALLOWED.counts, ALLOWED.rupees, days=frozenset({7}))
    assert problem_in("In the last 7 days you finished 3 jobs.", allowed, "en") is None
    assert problem_in("पिछले 7 दिनों में 3 काम पूरे हुए।", allowed, "hi") is None
    assert problem_in("You finished 7 jobs.", allowed, "en") == "number"
    assert problem_in("In the last 30 days you finished 3 jobs.", allowed, "en") == "number"  # the wrong period


def test_allowed_in_takes_every_number_of_a_comparison():
    report = _report(
        "completed_jobs", _result(2, 54800), _result(7, 314350), count_difference=-5, value_difference=-259550
    )
    allowed = allowed_in(report)
    assert allowed.counts == {2, 7, 5}
    assert allowed.rupees == {Decimal(548), Decimal("3143.5"), Decimal("2595.5")}


def test_allowed_in_takes_lines_statuses_and_names():
    lines = [Line("AC service", 4, None, {"confirmed": 1, "cancelled": 3}), Line(None, 2, None, None)]
    report = _report("bookings_by_status", _result(6, by_status={"confirmed": 6}, lines=lines))
    allowed = allowed_in(report, names=["AC service"])
    assert allowed.counts == {6, 4, 1, 3, 2}
    assert allowed.rupees == set()
    assert allowed.names == ("AC service",)


def test_a_date_is_not_an_allowed_number_but_the_days_are_known():
    allowed = allowed_in(_report("new_conversations", _result(3, kind="last_30_days")))
    assert allowed.days == {30}
    assert problem_in("You got 30 new chats.", allowed, "en") == "number"


def test_a_currency_word_inside_another_word_is_not_money():
    assert problem_in("New customers 3 in total.", ALLOWED, "en") is None
    assert problem_in("3 रुके हुए काम।", ALLOWED, "hi") is None
    assert problem_in("Rs3 in total.", ALLOWED, "en") == "number"


# ---------------------------------------------------------------- regressions (review of story 10.2)
# Each of these texts once passed the check.


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Your total sale was ₹1,499.", "en"),
        ("Your revenues were ₹1,499.", "en"),
        ("You generated ₹1,499.", "en"),
        ("You took in ₹1,499.", "en"),
        ("आपने 3 काम करके ₹1,499 कमाये।", "hi"),
        ("कमायी ₹1,499 है।", "hi"),
        ("आपने ₹1,499 कमा लिए।", "hi"),
        ("₹1,499 प्राप्त हुए।", "hi"),
        ("Aapne ₹1,499 kamaye.", "en"),
    ],
)
def test_more_money_words_are_refused(text, language):
    assert problem_in(text, ALLOWED, language) == "money_word"


@pytest.mark.parametrize(
    "text",
    [
        "Your jobs more than doubled: 3 this week, 2 last week.",
        "Jobs tripled.",
        "Jobs halved.",
        "A threefold rise.",
        "Hundreds of jobs.",
        "Thousands of jobs.",
        "Dozens of jobs.",
        "The value is three rupees.",  # 3 is a count, not an amount
        "The value is Rs. three.",
        "You did not finish any jobs.",
        "You haven't finished any jobs.",
        "You haven’t finished any jobs.",
    ],
)
def test_more_number_words_are_refused(text):
    assert problem_in(text, ALLOWED, "en") == "number"


@pytest.mark.parametrize(
    "text",
    [
        "काम दुगुने हुए।",
        "काम दुगना हुआ।",
        "काम तिगुना हुआ।",
        "सैकड़ों काम पूरे हुए।",
        "हज़ारों काम पूरे हुए।",
        "लाखों काम पूरे हुए।",
        "चालिस काम पूरे हुए।",
        "चौतीस काम पूरे हुए।",
        "छियालिस काम पूरे हुए।",
        "उन्नासी काम पूरे हुए।",
        "छ काम पूरे हुए।",
        "छ: काम पूरे हुए।",
        "कीमत तीन रुपये है।",
        "इस हफ़्ते काम नहीं हुए।",
        "इस हफ़्ते काम पूरे नहीं हुए।",
    ],
)
def test_more_hindi_number_words_are_refused(text):
    assert problem_in(text, ALLOWED, "hi") == "number"


def test_the_new_rules_keep_right_texts():
    # "not" alone does not say 0: the facts themselves say "not finished yet".
    assert problem_in("This week is not finished yet. You finished 3 jobs.", ALLOWED, "en") is None
    assert problem_in("यह हफ़्ता अभी पूरा नहीं हुआ। तीन काम पूरे हुए।", ALLOWED, "hi") is None
    # An amount in words is fine when it is an amount of the result.
    five = Allowed(counts=frozenset({3}), rupees=frozenset({Decimal(50)}))
    assert problem_in("3 jobs, worth fifty rupees.", five, "en") is None
    zero = Allowed(counts=frozenset({0}))
    assert problem_in("You did not finish any jobs.", zero, "en") is None


@pytest.mark.parametrize(
    "text",
    [
        "Aapne bees kaam poore kiye.",  # 20
        "Aapne gyarah kaam kiye.",  # 11
        "Aapne pachchees kaam kiye.",  # 25
        "Aapne ek kaam kiya.",  # 1
        "Aapne do kaam poore kiye.",  # 2
        "Koi kaam poora nahi hua.",  # 0
        "You finished a couple of jobs.",
        "You finished a single job.",
        "You finished a pair of jobs.",
    ],
)
def test_hinglish_and_small_english_number_words_are_refused(text):
    assert problem_in(text, CHATS, "en") == "number"


def test_hinglish_number_words_of_the_result_pass():
    twenty = Allowed(counts=frozenset({20, 2}))
    assert problem_in("Aapne bees kaam poore kiye, pehle do kaam.", twenty, "en") is None
    assert problem_in("You finished a couple of jobs.", twenty, "en") is None
    # The English word "do" is not the number 2.
    assert problem_in("You do have 3 jobs.", CHATS, "en") is None


def test_sold_is_a_money_word():
    assert problem_in("You sold work worth ₹1,499.", ALLOWED, "en") == "money_word"
