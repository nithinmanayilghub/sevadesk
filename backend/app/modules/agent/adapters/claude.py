# The Claude adapter (story 6.1, AD-11): fits the Anthropic SDK to the AI port.
# The API key comes from the ANTHROPIC_API_KEY env var; the SDK reads it itself.
#
# Tools (story 6.4): our ToolSpec becomes {name, description, input_schema}. A tool call comes
# back as a "tool_use" block. A step goes back as two messages: the assistant's answer, then a
# user message with a "tool_result" block that carries the same id.
#
# Why the assistant's answer is sent back UNCHANGED (ToolCall.replay): Claude Haiku 5.5 thinks
# by default, and its answer holds "thinking" blocks. Anthropic's rule: pass thinking blocks
# back unchanged, and keep the system prompt, the tools, and the earlier messages the same in
# every call of the turn. A rebuilt answer without them can be refused (a 400) or lose the
# model's reasoning. So we keep the provider's own blocks and send them back as they came.
from collections.abc import Sequence

import anthropic

from app.modules.agent.ai import (
    AI_MAX_TOKENS,
    CONNECT_SECONDS,
    AIConfigError,
    AIFailed,
    AIReply,
    ToolCall,
    ToolSpec,
    ToolStep,
    Turn,
    as_chat_messages,
    temperature_for,
)


class ClaudeAI:
    def __init__(self, model_id: str, client: anthropic.Anthropic | None = None):
        self.model_id = model_id
        self.max_output_tokens = AI_MAX_TOKENS["claude"]
        # None for every Claude model today: they think by default and refuse a changed temperature.
        self.temperature = temperature_for(model_id)
        # max_retries=0: no auto-retry (AR-12); a retry would eat the reply's time budget.
        # The time limit is set per call, in reply().
        self.client = client or anthropic.Anthropic(max_retries=0)
        if client is None and not self.client.api_key:  # missing or blank: say so now
            raise AIConfigError("Set ANTHROPIC_API_KEY for AI_PROVIDER=claude.")

    def reply(
        self,
        system: str,
        turns: list[Turn],
        timeout_seconds: float,
        tools: Sequence[ToolSpec] = (),
        steps: Sequence[ToolStep] = (),
        may_call_tools: bool = True,
    ) -> AIReply:
        # httpx applies the limit to each step (connect, each read), not to the whole call, so a
        # slow trickle could run a little longer. The SAQ job timeout and the guard job are the
        # hard stop (story 6.2).
        timeout = anthropic.Timeout(timeout_seconds, connect=min(CONNECT_SECONDS, timeout_seconds))
        messages: list[dict] = list(as_chat_messages(turns))
        for step in steps:
            messages += _step_messages(step)
        options: dict = {}
        if self.temperature is not None:
            options["temperature"] = self.temperature
        if tools:
            options["tools"] = [
                {"name": spec.name, "description": spec.description, "input_schema": spec.parameters} for spec in tools
            ]
            # One tool call per answer (AR-13). "none": the AI must answer with text.
            options["tool_choice"] = (
                {"type": "auto", "disable_parallel_tool_use": True} if may_call_tools else {"type": "none"}
            )
        try:
            response = self.client.messages.create(
                model=self.model_id,
                max_tokens=self.max_output_tokens,
                system=system,
                messages=messages,
                timeout=timeout,
                **options,
            )
        except anthropic.AnthropicError as error:
            # Only the class name: the provider's text could quote the Customer (AD-13).
            # A connection error or timeout may come after Claude got the request: unknown bill (6.10).
            unknown = isinstance(error, anthropic.APIConnectionError)
            raise AIFailed(type(error).__name__, bill_unknown=unknown) from error
        # Read the usage FIRST: a refused, cut-off, or blank reply is still billed (story 6.3).
        tokens = (response.usage.input_tokens, response.usage.output_tokens)
        if response.stop_reason == "refusal":
            raise AIFailed("refusal", *tokens)
        if response.stop_reason == "max_tokens":
            raise AIFailed("max_tokens", *tokens)
        text = "".join(block.text for block in response.content if block.type == "text").strip()
        # A tool call is found in the content, not from stop_reason alone. Checked BEFORE the
        # blank-text check: a tool call often has no text at all.
        tool_use = next((block for block in response.content if block.type == "tool_use"), None)
        if tool_use is not None:
            if not may_call_tools:
                raise AIFailed("tool call not allowed", *tokens)
            replay = [block.model_dump(exclude_none=True) for block in response.content]
            return AIReply(text, *tokens, tool_call=ToolCall(tool_use.id, tool_use.name, tool_use.input, replay))
        if not text:
            raise AIFailed("blank reply", *tokens)
        return AIReply(text, *tokens)


def _step_messages(step: ToolStep) -> list[dict]:
    """One earlier tool call (Claude's own blocks, unchanged) and our result."""
    result = {"type": "tool_result", "tool_use_id": step.call.call_id, "content": step.result}
    if step.is_error:
        result["is_error"] = True
    return [
        {"role": "assistant", "content": step.call.replay},
        {"role": "user", "content": [result]},
    ]
