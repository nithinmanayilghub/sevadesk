# Versioned prompts (story 6.1, AR-17). Each prompt is a file in prompts/ whose name carries
# its version: reply.v1.md. A changed prompt is a NEW file (reply.v2.md), so every reply can
# say which prompt made it (Langfuse records the version in story 6.3).
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_PROMPTS_DIR = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class Prompt:
    version: str  # e.g. "reply.v1", the file name without ".md"
    template: str  # the text, with the blanks {business_name} and {missing_details}

    def render(self, business_name: str, missing_details: Sequence[str] = ()) -> str:
        """The prompt text. missing_details: the booking details still to collect (story 6.4),
        e.g. ["phone", "address"]; none -> "none"."""
        # str.replace, not str.format: a Business name with "{" in it cannot break the prompt.
        missing = ", ".join(missing_details) or "none"
        return self.template.replace("{missing_details}", missing).replace("{business_name}", business_name)


def _load(version: str) -> Prompt:
    return Prompt(version=version, template=(_PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8"))


# The prompt the Agent replies with. Read once, when the module loads.
# reply.v1.md stays: old Langfuse traces name it.
REPLY_PROMPT = _load("reply.v2")
