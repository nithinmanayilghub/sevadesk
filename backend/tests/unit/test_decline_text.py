# The Customer's decline line (Story 6.8 review fix): exactly one end mark, whatever the team typed.
import pytest

from app.modules.inbox.service import decline_text


@pytest.mark.parametrize(
    ("reason", "line"),
    [
        ("Busy", "Test Shop can't take this request. Reason: Busy."),
        ("Busy.", "Test Shop can't take this request. Reason: Busy."),
        ("We are closed..", "Test Shop can't take this request. Reason: We are closed."),
        ("Closed today!", "Test Shop can't take this request. Reason: Closed today!"),
        ("Can you call us?", "Test Shop can't take this request. Reason: Can you call us?"),
    ],
)
def test_decline_line_has_one_end_mark(reason, line):
    # Behaviour: the copy adds a period only when the reason has no end mark of its own.
    assert decline_text("Test Shop", reason) == line
