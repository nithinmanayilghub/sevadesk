// Tests for chatBookingState (Stories 6.9, refactor): the Chat Page works out "expired" itself,
// at expires_at, from the snapshot's one booking value.
import { expect, test } from "vitest";
import { chatBookingState } from "./bookingState";

const NOW = new Date("2026-11-30T06:30:00Z");
const LATER = "2026-11-30T06:31:00Z";
const EARLIER = "2026-11-30T06:29:00Z";

test("an open request before its expiry is still requested", () => {
  expect(chatBookingState({ state: "requested", expires_at: LATER }, NOW)).toBe("requested");
});

test("an open request at or after its expiry is expired", () => {
  expect(chatBookingState({ state: "requested", expires_at: NOW.toISOString() }, NOW)).toBe("expired");
  expect(chatBookingState({ state: "requested", expires_at: EARLIER }, NOW)).toBe("expired");
});

test("other states and no Booking stay as the server said", () => {
  expect(chatBookingState({ state: "confirmed", expires_at: EARLIER }, NOW)).toBe("confirmed");
  expect(chatBookingState({ state: "expired", expires_at: null }, NOW)).toBe("expired");
  expect(chatBookingState(null, NOW)).toBeNull();
  expect(chatBookingState(undefined, NOW)).toBeNull(); // no snapshot yet
});
