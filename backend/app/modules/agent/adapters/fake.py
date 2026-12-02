# FakeAI (story 6.1, AR-16): a deterministic stand-in for a real AI, for every test and for
# demo/staging until the daily cost cap exists (story 6.3). Same input -> same output, no network.
import time
from collections.abc import Callable

from app.modules.agent.ai import AIFailed, Turn


class FakeAI:
    model_id = "fake"

    def __init__(self, delay_seconds: float = 0.0, on_reply: Callable[[], None] | None = None):
        # delay_seconds: pretend the AI is slow (the concurrency test needs a slow reply).
        # on_reply: a test hook that runs DURING the AI call, i.e. between the job's two
        # transactions (e.g. a team member takes over, or the Customer writes again).
        self.delay_seconds = delay_seconds
        self.on_reply = on_reply

    def reply(self, system: str, turns: list[Turn], timeout_seconds: float) -> str:
        if self.on_reply is not None:
            self.on_reply()
        # Slower than the time limit: stop at the limit and fail, like a real client (story 6.2).
        if self.delay_seconds > timeout_seconds:
            time.sleep(timeout_seconds)
            raise AIFailed("timeout")
        time.sleep(self.delay_seconds)
        # Every Customer Message since the last Business turn: shows which Messages one reply covers.
        unanswered: list[str] = []
        for turn in turns:
            unanswered = [] if turn.role == "business" else [*unanswered, turn.text]
        return "Fake reply: " + " | ".join(unanswered)
