// The Chat Page's own view of the chat's Booking (Story 6.9, FR-18a).
//
// Why the page works out "expired" itself: a poll with no change is answered from Redis only
// (AD-7), so it never tells the page that a request passed its 12 h. The snapshot carries
// booking_expires_at instead, and the page flips at that moment. Same idea as the Inbox card's
// countdown (time.ts expiresIn).
import { useEffect, useState } from "react";
import type { components } from "@/api/schema";

type BookingState = components["schemas"]["BookingOut"]["state"];

// The server's state, unless an open request has passed its expiry: then "expired".
export function chatBookingState(
  state: BookingState | null,
  expiresAtIso: string | null,
  now: Date,
): BookingState | null {
  if (state === "requested" && expiresAtIso !== null && new Date(expiresAtIso) <= now) return "expired";
  return state;
}

// "Now", plus ONE timer that re-renders the page at expires_at. Not a poll (usePoll stays the
// only poller): nothing is fetched, the page only draws again. No timer when there is no
// expiry or it has already passed.
// A sleeping phone pauses timers, so the timer can fire late. So the page also draws again
// when it is shown again (visibilitychange): the Customer sees the right copy at once.
export function useExpiryFlip(expiresAtIso: string | null): Date {
  const [, setFlips] = useState(0);
  useEffect(() => {
    if (expiresAtIso === null) return;
    const msLeft = new Date(expiresAtIso).getTime() - Date.now();
    if (msLeft <= 0) return;
    const flip = () => setFlips((count) => count + 1);
    const timer = setTimeout(flip, msLeft);
    document.addEventListener("visibilitychange", flip);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", flip);
    };
  }, [expiresAtIso]);
  return new Date();
}
