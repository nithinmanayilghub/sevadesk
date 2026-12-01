# The Claude adapter (story 6.1, AD-11): fits the Anthropic SDK to the AI port.
# The API key comes from the ANTHROPIC_API_KEY env var; the SDK reads it itself.
import anthropic

from app.modules.agent.ai import AI_MAX_TOKENS, AI_TIMEOUT_SECONDS, AIFailed, Turn, as_chat

_ROLES = {"customer": "user", "business": "assistant"}


class ClaudeAI:
    def __init__(self, model_id: str, client: anthropic.Anthropic | None = None):
        self.model_id = model_id
        # max_retries=0: no auto-retry (AR-12); a retry would eat the reply's time budget.
        self.client = client or anthropic.Anthropic(
            max_retries=0, timeout=anthropic.Timeout(AI_TIMEOUT_SECONDS, connect=2.0)
        )

    def reply(self, system: str, turns: list[Turn]) -> str:
        try:
            response = self.client.messages.create(
                model=self.model_id,
                max_tokens=AI_MAX_TOKENS,
                system=system,
                messages=[{"role": _ROLES[turn.role], "content": turn.text} for turn in as_chat(turns)],
            )
        except anthropic.AnthropicError as error:
            # Only the class name: the provider's text could quote the Customer (AD-13).
            raise AIFailed(type(error).__name__) from error
        if response.stop_reason == "refusal":
            raise AIFailed("refusal")
        if response.stop_reason == "max_tokens":
            raise AIFailed("max_tokens")
        text = "".join(block.text for block in response.content if block.type == "text").strip()
        if not text:
            raise AIFailed("blank reply")
        return text
