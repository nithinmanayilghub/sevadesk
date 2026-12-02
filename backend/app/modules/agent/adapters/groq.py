# The Groq adapter (story 6.1, AD-11): free-tier AI for local development only.
# Groq speaks the OpenAI API, so this file uses the openai SDK with Groq's address.
# It refuses to start outside local/dev (NFR-7): Groq's free tier must never see real data.
import openai

from app.core.settings import get_settings
from app.modules.agent.ai import AI_MAX_TOKENS, CONNECT_SECONDS, AIConfigError, AIFailed, Turn, as_chat_messages

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
ALLOWED_ENVS = frozenset({"local", "dev"})


class GroqAI:
    def __init__(self, model_id: str, client: openai.OpenAI | None = None):
        settings = get_settings()
        # First, before anything else: a missing APP_ENV is "not allowed" too (fail closed).
        if settings.app_env not in ALLOWED_ENVS:
            raise AIConfigError("The Groq adapter runs only when APP_ENV is local or dev.")
        self.model_id = model_id
        api_key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else None
        # No auto-retry (AR-12). The time limit is set per call, in reply().
        self.client = client or openai.OpenAI(api_key=api_key, base_url=GROQ_BASE_URL, max_retries=0)

    def reply(self, system: str, turns: list[Turn], timeout_seconds: float) -> str:
        messages = [{"role": "system", "content": system}]
        messages += as_chat_messages(turns)
        timeout = openai.Timeout(timeout_seconds, connect=min(CONNECT_SECONDS, timeout_seconds))
        try:
            response = self.client.chat.completions.create(
                model=self.model_id, max_tokens=AI_MAX_TOKENS, messages=messages, timeout=timeout
            )
        except openai.OpenAIError as error:
            raise AIFailed(type(error).__name__) from error  # class name only (AD-13)
        if not response.choices:
            raise AIFailed("blank reply")
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise AIFailed("length")  # cut off at the token limit: never save half a reply
        text = (choice.message.content or "").strip()
        if not text:
            raise AIFailed("blank reply")
        return text
