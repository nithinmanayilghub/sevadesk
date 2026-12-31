# core/text.py: small text helpers that more than one module uses.
import pytest

from app.core.text import format_rupees, has_devanagari


@pytest.mark.parametrize(
    ("paise", "text"),
    [(49900, "₹499"), (149900, "₹1,499"), (10000000, "₹1,00,000"), (49950, "₹499.50"), (12345678900, "₹12,34,56,789")],
)
def test_format_rupees(paise, text):
    # Behaviour: Indian digit groups (last 3, then 2s), no ".00" for whole rupees.
    assert format_rupees(paise) == text


@pytest.mark.parametrize(("text", "found"), [("How many jobs?", False), ("AC के jobs", True), ("।", True), ("", False)])
def test_has_devanagari(text, found):
    assert has_devanagari(text) is found
