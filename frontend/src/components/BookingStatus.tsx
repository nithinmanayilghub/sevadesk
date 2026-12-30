// A Booking's status badge (story 5.4, UX-DR6): a pill with a label AND an icon, so the meaning
// never depends on color alone. Emerald = confirmed (filled) or done (outline), amber = requested (waiting for the
// team), zinc = no longer happening. One row per Booking state: the type comes from the API, so
// a new backend state that is missing here is a type error.
// While a job is confirmed, its progress takes the place of "Confirmed" (Story 9.3): "On the way" or
// "Started", in the same green. Leave progress out where a Booking has none to show.
// The Calendar blocks use the same colors (BOOKING_BADGES), so a block and its badge match.
import { Ban, CheckCheck, CircleCheck, CircleX, Clock, TimerOff, Truck, Wrench, type LucideIcon } from "lucide-react";
import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";

export type BookingState = components["schemas"]["CalendarBooking"]["state"];
export type JobProgress = components["schemas"]["CalendarBooking"]["progress"];

const EMERALD = "bg-brand-soft text-brand";
// Done: still green, but an outline on a plain background, so it does not look like a coming job.
const EMERALD_OUTLINE = "border border-brand bg-transparent text-brand";
export const AMBER = "bg-status-requested/10 text-status-requested";
const ZINC = "bg-muted text-muted-foreground";

export const BOOKING_BADGES: Record<BookingState, { label: string; icon: LucideIcon; className: string }> = {
  confirmed: { label: "Confirmed", icon: CircleCheck, className: EMERALD },
  completed: { label: "Completed", icon: CheckCheck, className: EMERALD_OUTLINE },
  requested: { label: "Requested", icon: Clock, className: AMBER },
  cancelled: { label: "Cancelled", icon: CircleX, className: ZINC },
  declined: { label: "Declined", icon: Ban, className: ZINC },
  expired: { label: "Expired", icon: TimerOff, className: ZINC },
};

// Also the words of the Jobs page (JobsView).
export const PROGRESS_BADGES: Record<Exclude<JobProgress, "not_started">, { label: string; icon: LucideIcon }> = {
  on_the_way: { label: "On the way", icon: Truck },
  started: { label: "Started", icon: Wrench },
};

// The one rule: progress counts only while the job is confirmed. After that the state says it all.
function labelOf(state: BookingState, progress: JobProgress): { label: string; icon: LucideIcon } {
  return state === "confirmed" && progress !== "not_started" ? PROGRESS_BADGES[progress] : BOOKING_BADGES[state];
}

type StatusProps = { state: BookingState; progress?: JobProgress };

// The icon and the label of a state, drawn once: the pill below and the Calendar block both use it.
export function BookingStatusLabel({ state, progress = "not_started" }: StatusProps) {
  const { label, icon: Icon } = labelOf(state, progress);
  return (
    <>
      <Icon className="size-3.5" aria-hidden="true" />
      {label}
    </>
  );
}

export function BookingStatus({ state, progress }: StatusProps) {
  return (
    <span
      className={cn(
        // self-start: a pill keeps its own width, also inside a flex column (the detail sheet).
        "inline-flex shrink-0 items-center gap-1 self-start whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium",
        BOOKING_BADGES[state].className,
      )}
    >
      <BookingStatusLabel state={state} progress={progress} />
    </span>
  );
}
