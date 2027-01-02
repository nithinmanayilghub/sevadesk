# Versioned prompts (story 6.1, AR-17). Each prompt is a file in prompts/ whose name carries
# its version: reply.v1.md. A changed prompt is a NEW file (reply.v3.md), so every reply can
# say which prompt made it (Langfuse records the version in story 6.3).
from dataclasses import dataclass
from pathlib import Path

_PROMPTS_DIR = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class Prompt:
    version: str  # e.g. "reply.v3", the file name without ".md"
    template: str  # the text, with blanks such as {business_name}

    def render(self, **blanks: str) -> str:
        """The prompt text, with each {key} replaced by its value (agent/context.py fills them)."""
        # str.replace, not str.format: a Business name with "{" in it cannot break the prompt.
        text = self.template
        for key, value in blanks.items():
            text = text.replace("{" + key + "}", value)
        return text


def _load(version: str) -> Prompt:
    return Prompt(version=version, template=(_PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8"))


# The prompt the Agent replies with. Read once, when the module loads.
# reply.v1.md to reply.v3.md stay: old Langfuse traces name them. v4 (Story 6.5): the price and
# slot steps. v5 (Story 6.6): the slot step offers time buttons; the new sent step thanks the Customer.
# v6 (Story 6.7): hand_off reasons, unknown questions, and "never write a digit".
# v7 (issue #125): start_new_booking for another job after a closed Booking (the {new_booking} blank).
# v8 (issue #114): a Service the Customer names or clearly describes is saved at once; no guess.
# v9: a price question or a goodbye is never a hand_off.
# v10 (Story 9.3): at step sent the AI goes by the {booking} blank; it never says when someone arrives.
# v11: a Price question is answered in the chat ("the Price shows here"), never sent to the team.
# Code refuses a hand_off with reason price_question (tools.py), because a prompt rule alone did not hold.
REPLY_PROMPT = _load("reply.v11")
# The note added to the system prompt for the one rewrite call (Story 6.7, AD-8): the first draft
# failed the post-check (guardrails.check_reply). Its own file, so Langfuse shows the call was a rewrite.
REWRITE_PROMPT = _load("rewrite.v1")
# The rewrite note when the draft was in Devanagari but the Customer never wrote Devanagari
# (guardrails "script" failure). The facts note would not tell the model what went wrong.
REWRITE_SCRIPT_PROMPT = _load("rewrite_script.v1")
