# The Claude adapter (story 6.1, AD-11): fits the Anthropic SDK to the AI port.
# The API key comes from the ANTHROPIC_API_KEY env var; the SDK reads it itself.
import anthropic

from app.modules.agent.ai import AI_MAX_TOKENS, CONNECT_SECONDS, AIFailed, AIReply, Turn, as_chat_messages


class ClaudeAI:
    def __init__(self, model_id: str, client: anthropic.Anthropic | None = None):
        self.model_id = model_id
        # max_retries=0: no auto-retry (AR-12); a retry would eat the reply's time budget.
        # The time limit is set per call, in reply().
        self.client = client or anthropic.Anthropic(max_retries=0)

    def reply(self, system: str, turns: list[Turn], timeout_seconds: float) -> AIReply:
        # httpx applies the limit to each step (connect, each read), not to the whole call, so a
        # slow trickle could run a little longer. The SAQ job timeout and the guard job are the
        # hard stop (story 6.2).
        timeout = anthropic.Timeout(timeout_seconds, connect=min(CONNECT_SECONDS, timeout_seconds))
        try:
            response = self.client.messages.create(
                model=self.model_id,
                max_tokens=AI_MAX_TOKENS,
                system=system,
                messages=as_chat_messages(turns),
                timeout=timeout,
            )
        except anthropic.AnthropicError as error:
            # Only the class name: the provider's text could quote the Customer (AD-13).
            raise AIFailed(type(error).__name__) from error
        # Read the usage FIRST: a refused, cut-off, or blank reply is still billed (story 6.3).
        tokens = (response.usage.input_tokens, response.usage.output_tokens)
        if response.stop_reason == "refusal":
            raise AIFailed("refusal", *tokens)
        if response.stop_reason == "max_tokens":
            raise AIFailed("max_tokens", *tokens)
        text = "".join(block.text for block in response.content if block.type == "text").strip()
        if not text:
            raise AIFailed("blank reply", *tokens)
        return AIReply(text, *tokens)
