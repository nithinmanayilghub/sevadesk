# FakeAI (story 6.1, AR-16): a deterministic stand-in for a real AI, for every test, for staging,
# and for local work. Same input -> same output, no network.
import re
import time
from collections.abc import Callable, Sequence

from app.modules.agent.ai import AIFailed, AIReply, ToolCall, ToolSpec, ToolStep, Turn

# The fake-book command (Story 8.4). FakeAI never calls a tool on its own, so a FakeAI chat could
# never reach a Booking Request. The E2E tests type one line on the Chat Page instead:
#   fake-book: name=Asha; phone=9876543210; address=12 MG Road; problem=AC not cooling; service=AC service
# and FakeAI asks for save_booking_details with those details. Only FakeAI knows this command; a
# real AI never sees special treatment, and production never runs FakeAI.
BOOKING_PREFIX = "fake-book:"
# The same for the Owner Assistant (Story 10.2): the E2E test types this line on the Ask page, and
# FakeAI fills in the report request (assistant/request.py). Only these two keys:
#   fake-ask: topic=completed_jobs; period=this_month
ASK_PREFIX = "fake-ask:"
# The text keys the save tool takes as they are. "service" is a Service NAME, turned into its id.
_TEXT_KEYS = frozenset({"name", "phone", "address", "problem"})
# The Services list in the system prompt: one "- {service_id}: {name}" line each (flow.py).
_SERVICE_LINE = re.compile(r"^- ([0-9a-f-]{36}): (.+)$", re.MULTILINE)


def _plain(text: str) -> str:
    """Lower case, single spaces: so "  ac   SERVICE " matches "AC service"."""
    return " ".join(text.split()).casefold()


def _is_command(
    prefix: str,
    tool_name: str,
    turns: list[Turn],
    tools: Sequence[ToolSpec],
    steps: Sequence[ToolStep],
    may_call_tools: bool,
) -> bool:
    """True when FakeAI should answer a command line with this tool. All must hold:
    tools are allowed now, no tool ran yet this turn (so it asks once, not in a loop), the tool is
    offered, and the NEWEST turn is the person's command line (an older one is done)."""
    newest = turns[-1] if turns else None
    return (
        may_call_tools
        and not steps
        and any(tool.name == tool_name for tool in tools)
        and newest is not None
        and newest.role == "customer"
        and newest.text.strip().startswith(prefix)
    )


def _pairs(text: str, prefix: str) -> list[tuple[str, str]]:
    """The "key=value" pairs of a command line."""
    pairs = (pair.partition("=") for pair in text.strip().removeprefix(prefix).split(";"))
    return [(key.strip(), value.strip()) for key, _, value in pairs]


def _report_arguments(text: str) -> dict[str, object]:
    """The report tool's arguments from a fake-ask line. Unknown keys are dropped."""
    given = dict(_pairs(text, ASK_PREFIX))
    arguments: dict[str, object] = {}
    if "topic" in given:
        arguments["topic"] = given["topic"]
    if "period" in given:
        arguments["period"] = {"kind": given["period"]}
    return arguments


def _booking_arguments(text: str, system: str) -> dict[str, str]:
    """The save tool's arguments from a fake-book line. Unknown keys are dropped: the tool refuses
    any key it does not know (extra="forbid"). An unknown Service name sends no service_id."""
    arguments: dict[str, str] = {}
    for key, value in _pairs(text, BOOKING_PREFIX):
        if key in _TEXT_KEYS:
            arguments[key] = value
        elif key == "service":
            for service_id, name in _SERVICE_LINE.findall(system):
                if _plain(name) == _plain(value):
                    arguments["service_id"] = service_id
    return arguments


class FakeAI:
    model_id = "fake"
    max_output_tokens = 0  # no bill, so nothing to reserve
    temperature = 0.0  # deterministic: same input, same output

    def __init__(
        self,
        delay_seconds: float = 0.0,
        on_reply: Callable[[], None] | None = None,
        script: Sequence[ToolCall] = (),
    ):
        # delay_seconds: pretend the AI is slow (the concurrency test needs a slow reply).
        # on_reply: a test hook that runs DURING the AI call, i.e. between the job's two
        # transactions (e.g. a team member takes over, or the Customer writes again).
        # script: the tool calls to ask for, in order (story 6.4). While tools are allowed, call
        # N of a turn asks for script[N]; after the script, it answers with text.
        self.delay_seconds = delay_seconds
        self.on_reply = on_reply
        self.script = list(script)

    def reply(
        self,
        system: str,
        turns: list[Turn],
        timeout_seconds: float,
        tools: Sequence[ToolSpec] = (),
        steps: Sequence[ToolStep] = (),
        may_call_tools: bool = True,
    ) -> AIReply:
        if self.on_reply is not None:
            self.on_reply()
        # Slower than the time limit: stop at the limit and fail, like a real client (story 6.2).
        if self.delay_seconds > timeout_seconds:
            time.sleep(timeout_seconds)
            raise AIFailed("timeout", bill_unknown=True)  # like a real client timeout
        time.sleep(self.delay_seconds)
        # Words stand in for tokens (story 6.3): deterministic, so tests can check the counts.
        input_words = len(system.split()) + sum(len(turn.text.split()) for turn in turns)
        # The next scripted tool call, if any is left (len(steps) = calls already made this turn).
        if may_call_tools and len(steps) < len(self.script):
            return AIReply("", input_words, 0, tool_call=self.script[len(steps)])
        # The fake-book command (Story 8.4): ask for the save tool once, at the start of the turn.
        if _is_command(BOOKING_PREFIX, "save_booking_details", turns, tools, steps, may_call_tools):
            arguments = _booking_arguments(turns[-1].text, system)
            return AIReply("", input_words, 0, tool_call=ToolCall("fake-book", "save_booking_details", arguments))
        # The fake-ask command (Story 10.2): fill in the report request.
        if _is_command(ASK_PREFIX, "make_report", turns, tools, steps, may_call_tools):
            report = _report_arguments(turns[-1].text)
            return AIReply("", input_words, 0, tool_call=ToolCall("fake-ask", "make_report", report))
        # Every Customer Message since the last Business turn: shows which Messages one reply covers.
        unanswered: list[str] = []
        for turn in turns:
            unanswered = [] if turn.role == "business" else [*unanswered, turn.text]
        # Digits become "#": FakeAI plays a model that obeys the Facts rule (Story 6.7), so the
        # post-check never hands a staging chat off just because the Customer typed a phone number.
        echo = "".join("#" if char.isdigit() else char for char in " | ".join(unanswered))
        text = "Fake reply: " + echo
        return AIReply(text, input_words, len(text.split()))
