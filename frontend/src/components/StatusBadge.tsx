// A Conversation's status badge (UX-DR6): a pill with a label AND an icon, so the meaning
// never depends on color alone. One row per Conversation state (AD-10); a new state that is
// not in this table is a type error. BookingRequestBadge (Story 6.8) is a second pill, shown next
// to the state: a chat can be Needs Human AND have an open Booking Request.
import { Bot, CalendarClock, CircleCheck, Hand, type LucideIcon } from "lucide-react";
import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";
import { AMBER } from "./BookingStatus";

type State = components["schemas"]["InboxRow"]["state"];

const BADGES: Record<State, { label: string; icon: LucideIcon; className: string }> = {
  agent: { label: "Agent", icon: Bot, className: "bg-brand-soft text-brand" },
  handoff: { label: "Needs Human", icon: Hand, className: "bg-status-handoff/10 text-status-handoff" },
  closed: { label: "Closed", icon: CircleCheck, className: "bg-muted text-muted-foreground" },
};

// The pill shape every badge here shares.
const PILL = "inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium";

export function StatusBadge({ state }: { state: State }) {
  const { label, icon: Icon, className } = BADGES[state];
  return (
    <span className={cn(PILL, className)}>
      <Icon className="size-3.5" aria-hidden="true" />
      {label}
    </span>
  );
}

// The Inbox row's "Booking Request" pill (Story 6.8, AD-10: derived from the Booking, never
// stored). Amber like a requested Booking everywhere else: it waits for the team.
export function BookingRequestBadge() {
  return (
    <span className={cn(PILL, AMBER)}>
      <CalendarClock className="size-3.5" aria-hidden="true" />
      Booking Request
    </span>
  );
}
