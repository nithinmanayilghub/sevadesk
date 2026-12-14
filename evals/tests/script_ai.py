# ScriptAI: a test double for the AI port (Story 7.2). It plays a well-behaved model, so the
# eval tests can drive the REAL agent loop (collect -> price -> slot) with no network and no cost.
#
# On the first call of a turn, when tools are allowed:
# - the newest Customer text contains `hand_off_on`  -> it asks for the hand_off tool;
# - the newest Customer text contains the phone       -> it asks to save every detail at once;
# - otherwise it answers with `reply_text`.
# The Service id is read from the system prompt's Services list ("- <id>: <name>", agent/flow.py),
# because each test database makes new ids.
import re
import uuid
from collections.abc import Sequence

from app.modules.agent.ai import AIReply, ToolCall, ToolSpec, ToolStep, Turn


class ScriptAI:
    model_id = "script"
    max_output_tokens = 0  # no bill, so nothing to reserve
    temperature = 0.0

    def __init__(
        self,
        details: dict[str, str] | None = None,
        service_name: str | None = None,
        hand_off_on: str | None = None,
        reply_text: str = "Thank you.",
    ):
        self.details = details or {}
        self.service_name = service_name
        self.hand_off_on = hand_off_on
        self.reply_text = reply_text

    def reply(
        self,
        system: str,
        turns: list[Turn],
        timeout_seconds: float,
        tools: Sequence[ToolSpec] = (),
        steps: Sequence[ToolStep] = (),
        may_call_tools: bool = True,
    ) -> AIReply:
        offered = {spec.name for spec in tools}
        newest = next((turn.text for turn in reversed(turns) if turn.role == "customer"), "")
        if may_call_tools and not steps:
            if self.hand_off_on and self.hand_off_on in newest and "hand_off" in offered:
                return self._call("hand_off", {"reason": "asked_for_person"})
            if self.details.get("phone") and self.details["phone"] in newest and "save_booking_details" in offered:
                arguments = dict(self.details)
                if self.service_name:
                    arguments["service_id"] = self._service_id(system)
                return self._call("save_booking_details", arguments)
        return AIReply(self.reply_text, 0, 0)

    def _service_id(self, system: str) -> str:
        found = re.search(rf"^- (\S+): {re.escape(self.service_name or '')}$", system, re.MULTILINE)
        assert found, f"Service {self.service_name!r} is not in the prompt's Services list"
        return found.group(1)

    @staticmethod
    def _call(name: str, arguments: dict) -> AIReply:
        return AIReply("", 0, 0, tool_call=ToolCall(str(uuid.uuid4()), name, arguments))
