# The daily AI-call cap per Business (story 6.3, AD-12, NFR-7): a cost guard.
#
# One Redis counter per Business per day: cap:<business_id>:<YYYY-MM-DD>. Each AI call first
# adds 1 (INCR), THEN compares the new count with the cap.
#
# Why INCR first: INCR is atomic (Redis runs it as one step; no other command can run in the
# middle). Ten jobs at once get ten different counts: 199, 200, 201, ... so only the calls up to
# the cap go through. "Read the count, then call, then add 1" would let all ten read 199 and
# all ten call the AI.
#
# Every call counts, also one that then fails: the provider may still bill it.
# The day is the UTC date (all our times are UTC). In India the count resets at 05:30.
import uuid
from datetime import UTC, date, datetime

from app.core.redis_client import get_redis
from app.core.settings import get_settings

# The key lives 2 days, then Redis deletes it: enough for the whole UTC day in every time zone,
# and Redis never fills with old counters.
CAP_TTL_SECONDS = 2 * 24 * 3600


def cap_key(business_id: uuid.UUID, day: date) -> str:
    # Purpose first, then the Business (AD-3 key rule).
    return f"cap:{business_id}:{day.isoformat()}"


def utc_today() -> date:
    return datetime.now(UTC).date()


def take_ai_call(business_id: uuid.UUID, today: date | None = None) -> bool:
    """Count one AI call for this Business today. True = under or at the cap: make the call.
    False = over the cap: do not call. Raises redis.exceptions.RedisError when Redis cannot
    answer; the caller decides what that means (it means "do not call")."""
    key = cap_key(business_id, today or utc_today())
    # One round trip, run as one transaction. nx=True: set the expiry only on the day's first
    # call, so later calls do not push it further.
    pipe = get_redis().pipeline(transaction=True)
    pipe.incr(key)
    pipe.expire(key, CAP_TTL_SECONDS, nx=True)
    count, _ = pipe.execute()
    return count <= get_settings().agent_daily_cap
