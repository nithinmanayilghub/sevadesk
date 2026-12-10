# Code guard (AD-9, AD-15): the capacity lock is taken in ONE place, bookings._locked_repository.
# Only three functions may call it:
# - _capacity_writer: every User's capacity write (Role check, THEN the lock).
# - link_customer_phone: the Agent's phone link (story 6.4). No User, so no Role check.
# - create_request: the Agent's Booking Request (Story 6.6). No User either; lock FIRST, then
#   the chat (its callback).
# So the lock order is written once, and a new write (Epic 6: confirm, decline, ...)
# cannot skip it or take the steps in the wrong order.
# The expiry sweep (bookings/expiry.py, Story 6.9) is NOT a capacity write: an overdue request
# is already not live, so expiring it frees nothing a count still sees. It takes no lock; its
# guarded UPDATE alone keeps it safe against a Confirm (test_expiry_race.py).
#
# These tests read the source code (they do not run it). Tests are not scanned.
import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
SERVICE = "app/modules/bookings/service.py"


def _callers(path: Path, called: str) -> set[tuple[str, str]]:
    """(file, enclosing function) for every call of `called` (a method or a plain function)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    relative = path.relative_to(APP.parent).as_posix()
    found = set()

    def visit(node: ast.AST, function: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name == called:
                found.add((relative, function))
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(tree, "<module>")
    return found


def _all_callers(called: str) -> set[tuple[str, str]]:
    return set().union(*(_callers(path, called) for path in sorted(APP.rglob("*.py"))))


def test_only_locked_repository_takes_the_lock():
    assert _all_callers("take_capacity_lock") == {(SERVICE, "_locked_repository")}


def test_locked_repository_has_only_the_allowed_callers():
    assert _all_callers("_locked_repository") == {
        (SERVICE, "_capacity_writer"),
        (SERVICE, "link_customer_phone"),
        (SERVICE, "create_request"),
    }
