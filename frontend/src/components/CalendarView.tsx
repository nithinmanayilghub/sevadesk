"use client";
// CalendarView (story 5.4, FR-26, UX-DR14): the day and week views of the Calendar.
// - The first view: day on a phone, week on a desktop (the lg breakpoint, like AppShell). The
//   server cannot know the screen, so it renders the loading placeholder; the browser then
//   picks the view and fetches ONCE (no day-then-week double fetch).
// - The anchor: the day the User moved to (null = the Business's today, from the server; the
//   browser's own date is never used, UX-DR4). Previous / Next move it by 1 or 7 days. A view
//   switch keeps it, so Wed -> Week -> Day lands on Wed again.
// - The backend decides which jobs come back: a Technician-only User gets only their own
//   (AR-7). This file only draws what it gets.
// - Each block: colored by the status rules, with an icon and a label; a requested job has a
//   dashed border (UX-DR6, UX-DR14). Every time is on the Business clock.
// - Tap a block: the Booking detail sheet (BookingDetailSheet). After Cancel / Complete, the
//   block takes the new state from the POST answer; after a 409, the view loads again.
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useState, useSyncExternalStore } from "react";
import { api } from "@/api/client";
import type { components, operations } from "@/api/schema";
import { Button } from "@/components/ui/button";
import { addDays, formatClockRange, formatDate, localDate } from "@/lib/time";
import { useLoad } from "@/lib/useLoad";
import { cn } from "@/lib/utils";
import { type BookingChange, BookingDetailSheet } from "./BookingDetailSheet";
import { BOOKING_BADGES, BookingStatusLabel } from "./BookingStatus";
import { BookingSheet } from "./BookingSheet";
import { LoadFailed } from "./LoadFailed";

// The views come from the API, and every view needs a button label here, so a new backend
// view without a label is a type error.
type View = operations["get_calendar"]["parameters"]["query"]["view"];
const VIEW_LABELS: Record<View, string> = { day: "Day", week: "Week" };
const VIEWS = Object.keys(VIEW_LABELS) as View[];
type Calendar = components["schemas"]["CalendarOut"];
type Row = components["schemas"]["CalendarBooking"];

// Is this a desktop screen? null on the server (no screen there). Read once: we never
// subscribe, so turning a tablet does not swap the view under the User's finger.
function useIsDesktop(): boolean | null {
  return useSyncExternalStore(
    () => () => {},
    () => typeof window.matchMedia === "function" && window.matchMedia("(min-width: 1024px)").matches,
    () => null,
  );
}

function Placeholder() {
  return <div aria-busy="true" aria-label="Loading calendar" className="h-40 animate-pulse rounded-xl bg-muted" />;
}

export function CalendarView() {
  const isDesktop = useIsDesktop();
  const [picked, setPicked] = useState<View | null>(null); // the User's own choice wins
  const [anchor, setAnchor] = useState<string | null>(null);
  const view: View | null = picked ?? (isDesktop === null ? null : isDesktop ? "week" : "day");

  if (view === null) {
    return (
      <div className="flex flex-col gap-4">
        <TitleRow />
        <Placeholder />
      </div>
    );
  }
  return <CalendarBody view={view} anchor={anchor} onView={setPicked} onAnchor={setAnchor} />;
}

function TitleRow({ onBooked }: { onBooked?: () => void }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h1 className="text-2xl font-semibold tracking-tight">Calendar</h1>
      {/* Shows only for Owner and Staff (BookingSheet checks the permission). */}
      <BookingSheet onBooked={onBooked} />
    </div>
  );
}

function CalendarBody({
  view,
  anchor,
  onView,
  onAnchor,
}: {
  view: View;
  anchor: string | null;
  onView: (view: View) => void;
  onAnchor: (day: string | null) => void;
}) {
  const calendar = useLoad(
    () => api.GET("/api/v1/calendar", { params: { query: { view, ...(anchor ? { day: anchor } : {}) } } }),
    [view, anchor],
  );
  // The open job, by id only: the sheet always reads the NEWEST copy from the data, so after a
  // reload it shows the real state (and closes if the job is gone).
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected =
    calendar.status === "ready" ? (calendar.data.bookings.find((row) => row.booking_id === selectedId) ?? null) : null;

  function changed(change: BookingChange) {
    if (change === "reload") {
      calendar.reload(); // the old data stays on screen until the new data comes
      return;
    }
    // The POST answered with the new state and actions: show them at once, no reload needed.
    calendar.replace((current) => ({
      ...current,
      bookings: current.bookings.map((row) =>
        row.booking_id === change.booking_id ? { ...row, state: change.state, actions: change.actions } : row,
      ),
    }));
    setSelectedId(null);
  }

  // Where Previous / Next start from: the chosen day, or the first day the server showed.
  // The asked-for day (from the server when none is chosen), NOT the week's Monday: so a
  // week jump keeps the weekday, and Day view then shows that same weekday.
  const base = anchor ?? (calendar.status === "ready" ? calendar.data.day : null);
  const step = view === "day" ? 1 : 7;
  const unit = view === "day" ? "day" : "week";
  function move(days: number) {
    if (base) onAnchor(addDays(base, days));
  }

  return (
    <div className="flex flex-col gap-4">
      <TitleRow onBooked={calendar.reload} />

      <div className="flex flex-wrap items-center gap-2">
        <Button variant="outline" className="min-h-11" aria-label={`Previous ${unit}`} onClick={() => move(-step)}>
          <ChevronLeft aria-hidden="true" />
        </Button>
        <Button variant="outline" className="min-h-11" onClick={() => onAnchor(null)}>
          Today
        </Button>
        <Button variant="outline" className="min-h-11" aria-label={`Next ${unit}`} onClick={() => move(step)}>
          <ChevronRight aria-hidden="true" />
        </Button>
        <div className="ml-auto flex gap-1" role="group" aria-label="View">
          {VIEWS.map((option) => (
            <Button
              key={option}
              variant={view === option ? "default" : "outline"}
              className="min-h-11"
              aria-pressed={view === option}
              onClick={() => onView(option)}
            >
              {VIEW_LABELS[option]}
            </Button>
          ))}
        </div>
      </div>

      {calendar.status === "loading" && <Placeholder />}
      {(calendar.status === "failed" || calendar.status === "not_found") && <LoadFailed onRetry={calendar.reload} />}
      {calendar.status === "ready" && (
        <>
          <Days calendar={calendar.data} onOpen={setSelectedId} />
          <BookingDetailSheet
            booking={selected}
            timeZone={calendar.data.timezone}
            onClose={() => setSelectedId(null)}
            onChanged={changed}
          />
        </>
      )}
    </div>
  );
}

function Days({ calendar, onOpen }: { calendar: Calendar; onOpen: (bookingId: string) => void }) {
  const days = Array.from({ length: calendar.days }, (_, index) => addDays(calendar.start, index));
  // Each job goes under the Business day it starts on (the API sends only jobs of these days).
  const byDay = new Map<string, Row[]>(days.map((day) => [day, []]));
  for (const row of calendar.bookings) byDay.get(localDate(row.starts_at, calendar.timezone))?.push(row);

  return (
    // A phone stacks the days; a desktop shows the week as 7 columns.
    <div className={cn("grid gap-3", calendar.days === 7 && "lg:grid-cols-7")}>
      {days.map((day) => (
        <section key={day} aria-labelledby={`day-${day}`} className="flex min-w-0 flex-col gap-2">
          <h2 id={`day-${day}`} className="text-sm font-medium text-muted-foreground">
            {formatDate(day)}
          </h2>
          {byDay.get(day)!.length === 0 ? (
            <p className="text-sm text-muted-foreground">No jobs.</p>
          ) : (
            byDay.get(day)!.map((row) => (
              <Block key={row.booking_id} row={row} timeZone={calendar.timezone} onOpen={onOpen} />
            ))
          )}
        </section>
      ))}
    </div>
  );
}

function Block({ row, timeZone, onOpen }: { row: Row; timeZone: string; onOpen: (bookingId: string) => void }) {
  return (
    <button
      type="button"
      onClick={() => onOpen(row.booking_id)}
      className={cn(
        "flex min-h-11 w-full flex-col items-start gap-0.5 rounded-md border border-transparent p-2 text-left text-sm",
        BOOKING_BADGES[row.state].className,
        // A request holds its Slot but is not confirmed yet (UX-DR14).
        row.state === "requested" && "border-2 border-dashed border-status-requested",
      )}
    >
      <span className="font-medium">{formatClockRange(row.starts_at, row.ends_at, timeZone)}</span>
      <span className="w-full truncate">{row.service_name}</span>
      <span className="w-full truncate">{row.customer_name ?? row.customer_phone ?? "Customer"}</span>
      <span className="inline-flex items-center gap-1 text-xs">
        <BookingStatusLabel state={row.state} progress={row.progress} />
      </span>
    </button>
  );
}
