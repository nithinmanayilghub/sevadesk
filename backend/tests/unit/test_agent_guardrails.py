# The Agent's checks in code (Story 6.7, AD-8, FR-19, FR-20). Pure functions: no database.
# check_reply: a draft reply with a money amount, a time, or a date is rejected, in any script.
# other_script: a Customer Message in a script that is not Latin or Devanagari.
import pytest

from app.modules.agent.guardrails import check_reply, other_script


@pytest.mark.parametrize(
    "text, failure",
    [
        ("It costs 499.", "digit"),
        ("कीमत ४९९ है", "digit"),
        ("Call ９８７", "digit"),
        ("Only ₹ for the visit", "money"),
        ("It is five hundred rupees.", "money"),
        ("Rs. paanch sau lagenge", "money"),
        ("पाँच सौ रुपये लगेंगे", "money"),
        ("do hazaar", "money"),
        ("It is fifty only", "money"),
        ("पचास लगेंगे", "money"),
        ("We come at ten o'clock.", "time"),
        ("ten o’clock", "time"),
        ("das baje aayenge", "time"),
        ("दस बजे", "time"),
        ("See you at five am", "time"),
        ("Evening, around pm", "time"),
        ("We can come tomorrow.", "date"),
        ("kal aa jayenge", "date"),
        ("सोमवार को", "date"),
        ("On Monday", "date"),
        ("In December", "date"),
        ("दिसंबर में", "date"),
        ("परसों", "date"),
    ],
)
def test_check_reply_rejects(text, failure):
    # Behaviour: a draft that states money, a time, or a date fails, with the rule it broke.
    assert check_reply(text) == failure


@pytest.mark.parametrize(
    "text",
    [
        "Thank you! Please tap Accept to go on.",
        "May I have your name?",
        "One moment, please.",
        "Aapka naam kya hai? Apna address bata do.",
        "Team aapke saath baat karegi.",
        "आपका नाम क्या है?",
        "Someone from the team will confirm it soon.",
        "Please tap the time that suits you.",
        "Is it a ceiling fan? 🙂",
        "",
    ],
)
def test_normal_replies_pass(text):
    # Behaviour: polite replies in English, Hinglish, and Hindi pass (no false alarm).
    assert check_reply(text) is None


def test_devanagari_words_match_whole_words_only():
    # Behaviour: "कल" (tomorrow) alone fails; inside a longer word ("सकल") it does not.
    assert check_reply("सकल") is None
    assert check_reply("कल आएंगे") == "date"


def test_check_reply_reports_digit_first():
    assert check_reply("₹499 tomorrow") == "digit"


@pytest.mark.parametrize(
    "text, other",
    [
        ("Hello", False),
        ("नमस्ते", False),
        ("Namaste, kaise ho?", False),
        ("café 🙂 123", False),
        ("வணக்கம்", True),
        ("নমস্কার", True),
        ("مرحبا", True),
        ("Hi வணக்கம்", True),
    ],
)
def test_other_script(text, other):
    # Behaviour: a letter outside Latin and Devanagari means another language (FR-19).
    assert other_script(text) is other


@pytest.mark.parametrize(
    "text, failure",
    [
        ("The team will come this evening.", "time"),
        ("Hum aaj shaam aayenge", "time"),
        ("आज शाम", "time"),
        ("half past five", "time"),
        ("saade paanch", "time"),
        ("Next week works.", "date"),
        ("This weekend is fine.", "date"),
    ],
)
def test_check_reply_rejects_part_of_day_and_week_words(text, failure):
    # Regression (Story 6.7 review): "this evening" and "aaj shaam" are Slot promises too.
    assert check_reply(text) == failure


@pytest.mark.parametrize(
    "text",
    ["Good morning! What is your name?", "Good evening, Asha.", "We handle bees and wasps."],
)
def test_greetings_and_lookalike_words_pass(text):
    # Regression (Story 6.7 review): a greeting and pests ("bees") are not promises.
    assert check_reply(text) is None


def test_the_business_service_names_may_hold_digits():
    # Regression (Story 6.7 review): a Service named "2BHK deep clean" must be sayable; other digits still fail.
    names = ("2BHK deep clean",)
    assert check_reply("Do you need the 2BHK Deep Clean?", allowed=names) is None
    assert check_reply("The 2BHK deep clean costs 499.", allowed=names) == "digit"


@pytest.mark.parametrize(
    "text",
    ["paanch rupay lagenge", "It costs fifteen.", "pandrah sau", "सत्रह", "unnis only"],
)
def test_check_reply_rejects_rupay_and_teen_numbers(text):
    # Regression (Story 6.7 spec review): "rupay" is a Hinglish spelling of rupees, and a teen
    # number is an amount ("fifteen"). A missed amount is a promise; a false alarm only costs a Handoff.
    assert check_reply(text) == "money"


@pytest.mark.parametrize("text", ["Thode paise lagenge.", "थोड़े पैसे लगेंगे ।"])
def test_check_reply_rejects_paise(text):
    # Regression (Story 6.7 hands-on): "paise" names money.
    assert check_reply(text) == "money"


def test_check_reply_rejects_devanagari_when_customer_never_wrote_it():
    # Regression (CI eval on PR #132): a Hinglish Customer ("AC service karwani hai") got a reply in
    # Devanagari. A Customer who never wrote Devanagari must get no Devanagari.
    assert check_reply("कृपया अपना नाम बताइए।", devanagari_ok=False) == "script"
    assert check_reply("Kripya apna naam bataiye. AC service ठीक है", devanagari_ok=False) == "script"


def test_check_reply_allows_devanagari_for_a_hindi_customer_and_latin_for_all():
    assert check_reply("कृपया अपना नाम बताइए।") is None  # default: the Customer wrote Devanagari
    assert check_reply("Kripya apna naam bataiye.", devanagari_ok=False) is None


def test_check_reply_reports_a_facts_rule_before_the_script():
    # The facts rules matter more: a promise the Business may not keep.
    assert check_reply("कल आएंगे", devanagari_ok=False) == "date"


@pytest.mark.parametrize(
    "text",
    [
        "He will reach you in ten minutes.",
        "The technician will come within an hour.",
        "He will be there in half an hour.",
        "He will arrive in about two hours.",
        "In a few minutes.",
        "Technician ek ghante mein pahunch jayega.",
        "Woh aadhe ghante me aayenge.",
        "वह एक घंटे में पहुंचेंगे।",
        "दस मिनट में",
        # Story 9.3 review: ways to say the same that the first version let through.
        "He is ten minutes away.",
        "He will arrive in ten mins.",
        "In just a few minutes.",
        "He will be there within the hour.",
        "He will arrive in the next hour.",
        "In less than an hour.",
        "In one or two hours.",
        "He will arrive in five to ten minutes.",
        "He will reach you after an hour.",
        "It will take about an hour.",
        "The job takes two hours.",
        "Kuch hi minute mein aa jayega.",
        "Dedh ghante mein.",
        "Paanch min mein.",
        "Bees minute mein.",
        "दस मिनटों में",
        "कुछ ही मिनटों में",
        "एक घंटे के भीतर",
        "डेढ़ घंटे में",
    ],
)
def test_check_reply_rejects_an_arrival_promise(text):
    # Behaviour (Story 9.3, FR-20): the AI knows the technician is on the way. It must not say when.
    assert check_reply(text) == "time"


@pytest.mark.parametrize(
    "text",
    [
        "The technician is on the way.",
        "I do not know the arrival time. The team can tell you.",
        "You wrote to us an hour ago.",
        "Technician raste mein hai.",
        "Ek minute main check karta hoon.",  # "main" is "I" here
        "Does the AC stop after a few minutes?",  # the Customer's problem, said back
        "Is it the one in the hall?",
        "तकनीशियन रास्ते में है।",
    ],
)
def test_job_progress_words_pass(text):
    # Behaviour: saying what happened is fine; only a promise of a time fails.
    assert check_reply(text) is None
