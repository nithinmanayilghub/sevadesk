# Code guard (AD-9, AD-15): every capacity write gets its repository from ONE place,
# bookings._capacity_writer, which runs the Role check and THEN takes the capacity lock.
# So the lock order is written once, and a new write (Epic 6: confirm, decline, expire, ...)
# cannot skip it or take the steps in the wrong order.
#
# This test reads the source code (it does not run it): the only call of take_capacity_lock()
# in the app must sit inside _capacity_writer. Tests are not scanned.
import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
ALLOWED = {("app/modules/bookings/service.py", "_capacity_writer")}


def _lock_callers(path: Path) -> set[tuple[str, str]]:
    """(file, enclosing function) for every call of .take_capacity_lock() in one file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    relative = path.relative_to(APP.parent).as_posix()
    found = set()

    def visit(node: ast.AST, function: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "take_capacity_lock"
        ):
            found.add((relative, function))
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(tree, "<module>")
    return found


def test_only_the_capacity_writer_takes_the_lock():
    callers = set().union(*(_lock_callers(path) for path in sorted(APP.rglob("*.py"))))
    assert callers == ALLOWED
