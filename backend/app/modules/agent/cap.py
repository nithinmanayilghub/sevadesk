# The AI cost guards in Redis (AD-12, NFR-7): the daily AI-call cap per Business (story 6.3), and
# below it the monthly wallet for all Businesses (story 6.10).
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
import logging
import uuid
from datetime import UTC, date, datetime

from app.core.redis_client import get_redis
from app.core.settings import get_settings

logger = logging.getLogger(__name__)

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


# ---------------------------------------------------------------- the monthly wallet (story 6.10)
# One GLOBAL counter of AI spend per UTC month: spend:global:<YYYY-MM>. No business_id: the bill
# is one bill for all Businesses (an AD-3 exception). The month is the UTC month, like the UTC day
# above: in India it resets at 05:30 on the 1st.
#
# The counter holds whole MICRO-dollars (1 USD = 1_000_000). Redis INCRBY adds whole numbers
# exactly; floats would drift.
#
# Reserve first, settle after (like a hotel that holds money on your card at check-in):
#   1. reserve_spend: BEFORE the call, add the most the call can cost (INCRBY), then compare with
#      the budget. Same idea as INCR-first above: ten jobs at once get ten different totals, so
#      they can never all slip past the budget.
#   2. settle_spend: AFTER the call, add (real cost - reserve), usually a negative number.
# A job that dies between the two keeps its reserve counted: we count too much, never too little.
# Two calls at the very edge may BOTH be refused for a moment (the bigger one adds, then takes
# back). That fails safe: fewer calls, never more spend.

# 40 days: enough for the whole month, then Redis deletes the old month's keys.
SPEND_TTL_SECONDS = 40 * 24 * 3600
# At this share of the budget, one "agent budget warning" log line per month (a Grafana alert).
BUDGET_WARN_PERCENT = 80


def budget_key(month: str) -> str:
    return f"spend:global:{month}"


def utc_month() -> str:
    """This UTC month as "YYYY-MM"."""
    return datetime.now(UTC).strftime("%Y-%m")


def budget_micro_usd() -> int:
    # round, not int: int(2.01 * 1_000_000) is 2_009_999, because 2.01 is not exact as a float.
    return round(get_settings().agent_monthly_budget_usd * 1_000_000)


def reserve_spend(micro_usd: int, month: str) -> bool:
    """Hold back micro_usd from this month's wallet. True = make the call. False = the wallet is
    full: do not call (the hold is given back). Raises redis.exceptions.RedisError when Redis
    cannot answer; the caller decides what that means (it means "do not call")."""
    key = budget_key(month)
    pipe = get_redis().pipeline(transaction=True)
    pipe.incrby(key, micro_usd)
    pipe.expire(key, SPEND_TTL_SECONDS, nx=True)
    total, _ = pipe.execute()
    budget = budget_micro_usd()
    # Refuse when the spend BEFORE this call already reached the budget (this also stops a free
    # model, which reserves 0), or when this call could pass it.
    if total - micro_usd >= budget or total > budget:
        get_redis().decrby(key, micro_usd)
        return False
    if total * 100 >= budget * BUDGET_WARN_PERCENT:
        _warn_once(month, total, budget)
    return True


def settle_spend(delta_micro_usd: int, month: str) -> None:
    """Correct the wallet after the call: delta = real cost - reserve (may be negative). month is
    the one the reserve used, so a call at midnight UTC on the 1st settles into the right month."""
    key = budget_key(month)
    pipe = get_redis().pipeline(transaction=True)
    pipe.incrby(key, delta_micro_usd)
    # Redis may have lost the key since the reserve: never make one that lives forever.
    pipe.expire(key, SPEND_TTL_SECONDS, nx=True)
    pipe.execute()


def _warn_once(month: str, total: int, budget: int) -> None:
    # SET NX: only the first call past 80 % this month creates the flag, so only it logs. The flag
    # key spend:global:<YYYY-MM>:warned is listed in the AD-3 exception, next to the wallet key.
    if get_redis().set(f"{budget_key(month)}:warned", 1, nx=True, ex=SPEND_TTL_SECONDS):
        logger.warning("agent budget warning", extra={"spent_micro_usd": total, "budget_micro_usd": budget})
