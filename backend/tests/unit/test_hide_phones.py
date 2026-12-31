# hide_phones (story 10.1, FR-37): a phone number in the Owner's question never reaches the AI.
# Only its last 4 digits stay. Dates and short numbers stay whole: the AI needs them.
import re

import pytest

from app.core.masking import hide_phones


@pytest.mark.parametrize(
    "phone",
    [
        "9876543210",
        "+91 98765 43210",
        "+91-98765-43210",
        "098765 43210",
        "080-2345-3210",
        "+91 (98765) 43210",
        "98765.43210",
        "98765 - 43210",
        "98765, 43210",
        "98765_43210",
        "98765\u00a043210",  # a space that does not break the line, from a web page
        "98765\u201143210",  # a dash that does not break the line
        "98765\u200b43210",  # an invisible space, from a copied contact
        "९८७६५४३२१०",
        "call9876543210",
        # Regression (review of story 10.1): more than 3 signs between two digits.
        "+91 (98765) - 43210",
        "(080) - 2345 3210",
        "98765 -- 43210",
        "98765    43210",
        "98765\u221243210",  # a real minus sign
        "98765\u206043210",  # an invisible "do not break here"
    ],
)
def test_phone_keeps_only_the_last_4_digits(phone):
    hidden = hide_phones(f"Did {phone} book?")

    assert hidden.endswith(("******3210 book?", "******३२१० book?"))
    assert len(re.findall(r"\d", hidden)) == 4


def test_two_phones_are_both_hidden():
    assert hide_phones("9876543210 and 9123456789") == "******3210 and ******6789"


@pytest.mark.parametrize(
    "text",
    [
        "from 01-11-2026 to 05-11-2026",
        "2026-11-01 2026-11-30",
        "1/11/2026 - 7/11/2026",
        "01/11/26 - 07/11/26",
        "01/11/26  -  07/11/26",
        "01-11-2026  --  05-11-2026",
        "०१-११-२०२६ - ०५-११-२०२६",
        "jobs over 1499",
        "pin 560001",
        "",
    ],
)
def test_dates_and_short_numbers_stay(text):
    assert hide_phones(text) == text


def test_phone_beside_a_date_is_hidden_and_the_date_stays():
    assert hide_phones("on 01-11-2026 9876543210") == "on 01-11-2026 ******3210"


def test_digits_that_only_look_like_a_date_are_hidden():
    # Day 98 and month 76 do not exist, so this is a phone number.
    assert hide_phones("98-76-2026 3210") == "******3210"
