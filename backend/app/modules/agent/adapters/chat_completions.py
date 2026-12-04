# One AI call over the OpenAI "chat completions" API (AD-11). Groq and OpenAI both speak it, so
# their adapters share this code: groq.py and openai_api.py only build the client, and OpenAI
# also sets the reasoning effort. Only adapter files import the openai SDK (a unit test checks this).
import openai

from app.modules.agent.ai import AI_MAX_TOKENS, CONNECT_SECONDS, AIFailed, AIReply, Turn, as_chat_messages


def chat_completion_reply(
    client: openai.OpenAI,
    model_id: str,
    system: str,
    turns: list[Turn],
    timeout_seconds: float,
    reasoning_effort: str | None = None,
) -> AIReply:
    """The AI's answer, within timeout_seconds. Raises AIFailed like every adapter (port rules)."""
    messages = [{"role": "system", "content": system}]
    messages += as_chat_messages(turns)
    timeout = openai.Timeout(timeout_seconds, connect=min(CONNECT_SECONDS, timeout_seconds))
    # Sent only when the adapter sets it: Groq's request leaves it out.
    options = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
    try:
        response = client.chat.completions.create(
            model=model_id,
            # max_completion_tokens, not the older max_tokens: reasoning models reject the old name,
            # and their thinking counts against this limit.
            max_completion_tokens=AI_MAX_TOKENS,
            messages=messages,
            timeout=timeout,
            **options,
        )
    except openai.OpenAIError as error:
        raise AIFailed(type(error).__name__) from error  # class name only (AD-13)
    # Read the usage FIRST: a cut-off or blank reply is still billed (story 6.3).
    # Some answers carry no usage; then we count 0.
    usage = response.usage
    tokens = (usage.prompt_tokens, usage.completion_tokens) if usage is not None else (0, 0)
    if not response.choices:
        raise AIFailed("blank reply", *tokens)
    choice = response.choices[0]
    if choice.finish_reason == "length":
        raise AIFailed("length", *tokens)  # cut off at the token limit: never save half a reply
    text = (choice.message.content or "").strip()
    if not text:
        raise AIFailed("blank reply", *tokens)
    return AIReply(text, *tokens)
