// The Chat Page's own view of the chat's Booking (Story 6.9, FR-18a).
//
// Why the page works out "expired" itself: a poll with no change is answered from Redis only
// (AD-7), so it never tells the page that a request passed its 12 h. The snapshot's booking value
// carries expires_at instead, and the page flips at that moment. Same idea as the Inbox card's
// countdown (time.ts expiresIn).
//
// The page calls ONE thing: useChatBooking(snapshot.booking). The pair (state, expires_at) stays
// one value from the server to here, so no caller unpacks it by hand.
import { useEffect, useState } from "react";
import type { components } from "@/api/schema";

type ChatBooking = components["schemas"]["ChatBooking"];
type BookingState = ChatBooking["state"];

// The server's state, unless an open request has passed its expiry: then "expired".
export function chatBookingState(booking: ChatBooking | null | undefined, now: Date): BookingState | null {
  if (!booking) return null;
  const expiresAt = booking.expires_at;
  if (booking.state === "requested" && expiresAt && new Date(expiresAt) <= now) return "expired";
  return booking.state;
}

// The state to show now, drawn again at expires_at by ONE timer. Not a poll (usePoll stays the
// only poller): nothing is fetched, the page only draws again. No timer when there is no expiry
// or it has already passed.
// A sleeping phone pauses timers, so the timer can fire late. So the page also draws again when
// it is shown again (visibilitychange): the Customer sees the right copy at once.
export function useChatBooking(booking: ChatBooking | null | undefined): BookingState | null {
  const expiresAt = booking?.expires_at ?? null;
  const [, setFlips] = useState(0);
  useEffect(() => {
    if (expiresAt === null) return;
    const msLeft = new Date(expiresAt).getTime() - Date.now();
    if (msLeft <= 0) return;
    const flip = () => setFlips((count) => count + 1);
    const timer = setTimeout(flip, msLeft);
    document.addEventListener("visibilitychange", flip);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", flip);
    };
  }, [expiresAt]);
  return chatBookingState(booking, new Date());
}
