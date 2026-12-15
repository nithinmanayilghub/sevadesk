# The reply time limits form one chain (AR-12). Change one, and the others must still fit.
# Story 7.3 found that gpt-6-luna calls take 2.5-6 s, so a 9 s turn often ran out of time;
# the turn became 15 s (sprint change 2026-12-14). These tests keep the chain in order.
from app.core.jobs import AGENT_REPLY_GUARD_DELAY_SECONDS, AGENT_REPLY_TIMEOUT_SECONDS
from app.modules.agent.reply import LOCK_TTL_SECONDS, LOCK_WAIT_SECONDS, TURN_DEADLINE_SECONDS

TOOL_OVERRUN_SECONDS = 3  # the last tool transaction may end up to 2 s after the turn deadline, + 1 s


def test_turn_has_room_for_two_slow_ai_calls():
    # Behaviour: act + speak at about 6 s each must fit.
    assert TURN_DEADLINE_SECONDS == 15.0


def test_second_message_outlasts_one_turn():
    # Behaviour: a quick second message waits for the first turn instead of getting the fallback.
    assert LOCK_WAIT_SECONDS >= TURN_DEADLINE_SECONDS


def test_job_timeout_covers_wait_turn_and_tools():
    assert AGENT_REPLY_TIMEOUT_SECONDS >= LOCK_WAIT_SECONDS + TURN_DEADLINE_SECONDS + TOOL_OVERRUN_SECONDS


def test_guard_fires_after_the_job_timed_out():
    # Behaviour: the guard's fallback never races a reply that is still being written.
    assert AGENT_REPLY_GUARD_DELAY_SECONDS > AGENT_REPLY_TIMEOUT_SECONDS


def test_lock_outlives_the_longest_job():
    # Behaviour: a live job never loses its lock to a second job.
    assert LOCK_TTL_SECONDS > AGENT_REPLY_TIMEOUT_SECONDS
