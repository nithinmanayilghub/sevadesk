# One AI call over the OpenAI "chat completions" API (AD-11). Groq and OpenAI both speak it, so
# their adapters share this code: groq.py and openai_api.py only build the client, and OpenAI
# also sets the reasoning effort. Only adapter files import the openai SDK (a unit test checks this).
#
# Tools (story 6.4): the API calls them "functions". Our ToolSpec becomes
# {"type": "function", "function": {name, description, parameters}}. A tool call comes back in
# message.tool_calls with its arguments as a JSON STRING; a step goes back as two messages:
# the assistant's tool call, then a "tool" message with our result and the same call id.
import json
import re
from collections.abc import Sequence

import openai

from app.modules.agent.ai import (
    CONNECT_SECONDS,
    AIFailed,
    AIReply,
    ToolCall,
    ToolSpec,
    ToolStep,
    Turn,
    as_chat_messages,
)


def chat_completion_reply(
    client: openai.OpenAI,
    model_id: str,
    system: str,
    turns: list[Turn],
    timeout_seconds: float,
    max_output_tokens: int,
    reasoning_effort: str | None = None,
    temperature: float | None = None,
    tools: Sequence[ToolSpec] = (),
    steps: Sequence[ToolStep] = (),
    may_call_tools: bool = True,
) -> AIReply:
    """The AI's answer, within timeout_seconds. Raises AIFailed like every adapter (port rules)."""
    messages: list[dict] = [{"role": "system", "content": system}]
    messages += as_chat_messages(turns)
    for step in steps:
        messages += _step_messages(step)
    timeout = openai.Timeout(timeout_seconds, connect=min(CONNECT_SECONDS, timeout_seconds))
    # Sent only when the adapter sets it: Groq's request leaves it out.
    options: dict = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
    # Sent only for a model that accepts it (ai.temperature_for); None = the provider's default.
    if temperature is not None:
        options["temperature"] = temperature
    if tools:
        options["tools"] = [_function(spec) for spec in tools]
        # One tool call per answer (AR-13): we run tools one at a time.
        options["parallel_tool_calls"] = False
        # "none": the AI must answer with text (the turn's tool calls are used up).
        options["tool_choice"] = "auto" if may_call_tools else "none"
    try:
        response = client.chat.completions.create(
            model=model_id,
            # max_completion_tokens, not the older max_tokens: reasoning models reject the old name,
            # and their thinking counts against this limit.
            max_completion_tokens=max_output_tokens,
            messages=messages,
            timeout=timeout,
            **options,
        )
    except openai.OpenAIError as error:
        # Class name only (AD-13). A connection error or timeout (APITimeoutError is one) may come after
        # the provider got the request: its bill is unknown (story 6.10).
        unknown = isinstance(error, openai.APIConnectionError)
        raise AIFailed(type(error).__name__, bill_unknown=unknown) from error
    # Read the usage FIRST: a cut-off or blank reply is still billed (story 6.3).
    # Some answers carry no usage; then we count 0.
    usage = response.usage
    tokens = (usage.prompt_tokens, usage.completion_tokens) if usage is not None else (0, 0)
    if not response.choices:
        raise AIFailed("blank reply", *tokens)
    choice = response.choices[0]
    # A tool call is found in the message itself, not from finish_reason: some providers say
    # "stop" even when they called a tool. Checked BEFORE the blank-text check: a tool call
    # often has no text at all.
    if choice.message.tool_calls:
        if not may_call_tools:
            raise AIFailed("tool call not allowed", *tokens)
        call = _tool_call(choice.message.tool_calls[0], tokens)  # one at a time: the first only
        return AIReply((choice.message.content or "").strip(), *tokens, tool_call=call)
    if choice.finish_reason == "length":
        raise AIFailed("length", *tokens)  # cut off at the token limit: never save half a reply
    text = _once((choice.message.content or "").strip())
    if not text:
        raise AIFailed("blank reply", *tokens)
    return AIReply(text, *tokens)


# The whole text again (one or more times), each copy on a new line.
_WRITTEN_TWICE = re.compile(r"(.+?)(?:\s*\n\s*\1)+", re.DOTALL)


def _once(text: str) -> str:
    """gpt-6-luna sometimes writes its whole answer twice in one message (7 of 68 calls, 2027-01-02).
    Keep one copy. Only a copy of the WHOLE text counts, so a normal answer never changes."""
    match = _WRITTEN_TWICE.fullmatch(text)
    return match[1] if match else text


def _function(spec: ToolSpec) -> dict:
    return {
        "type": "function",
        "function": {"name": spec.name, "description": spec.description, "parameters": spec.parameters},
    }


def _step_messages(step: ToolStep) -> list[dict]:
    """One earlier tool call and our result, as the API wants them back."""
    call = step.call
    return [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": call.call_id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                }
            ],
        },
        {"role": "tool", "tool_call_id": call.call_id, "content": step.result},
    ]


def _tool_call(raw, tokens: tuple[int, int]) -> ToolCall:
    """The SDK's tool call as our ToolCall. The arguments must be a JSON object."""
    try:
        arguments = json.loads(raw.function.arguments or "{}")
    except json.JSONDecodeError:
        raise AIFailed("bad tool arguments", *tokens) from None
    if not isinstance(arguments, dict):
        raise AIFailed("bad tool arguments", *tokens)
    return ToolCall(raw.id, raw.function.name, arguments)
