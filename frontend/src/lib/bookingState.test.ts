// Tests for chatBookingState (Story 6.9): the Chat Page works out "expired" itself, at expires_at.
import { expect, test } from "vitest";
import { chatBookingState } from "./bookingState";

const NOW = new Date("2026-11-30T06:30:00Z");
const LATER = "2026-11-30T06:31:00Z";
const EARLIER = "2026-11-30T06:29:00Z";

test("an open request before its expiry is still requested", () => {
  expect(chatBookingState("requested", LATER, NOW)).toBe("requested");
});

test("an open request at or after its expiry is expired", () => {
  expect(chatBookingState("requested", NOW.toISOString(), NOW)).toBe("expired");
  expect(chatBookingState("requested", EARLIER, NOW)).toBe("expired");
});

test("other states and no Booking stay as the server said", () => {
  expect(chatBookingState("confirmed", EARLIER, NOW)).toBe("confirmed");
  expect(chatBookingState("expired", null, NOW)).toBe("expired");
  expect(chatBookingState(null, null, NOW)).toBeNull();
});
