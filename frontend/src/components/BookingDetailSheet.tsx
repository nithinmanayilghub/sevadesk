"use client";
// BookingDetailSheet (story 5.4, FR-27, UX-DR27): one job's details, opened from a Calendar block.
// - Everyone who can see the job sees its details (the API sent only jobs they may see).
// - Cancel and Complete show only when the job's `actions` list them. The SERVER works those out
//   (bookings/status.py: the state, and the Role of who asked), so this sheet holds no rules.
//   Hiding them is only for show: the backend checks the Role again on every request (AD-5).
// - Cancel asks first (it frees the Slot and cannot be undone). Complete does not.
// - A 409 (someone changed the job first, story 5.3) shows the server's message and asks the
//   Calendar to load again. The page passes the FRESH job back in, so the sheet then shows the
//   real state and no buttons.
//
// Controlled: open while `booking` is not null. The page owns which job is open.
import { useRef, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { formatRupees } from "@/lib/money";
import { formatClockRange, formatDate, localDate } from "@/lib/time";
import { BookingStatus, type BookingState } from "./BookingStatus";

type Row = components["schemas"]["CalendarBooking"];
type ErrorEnvelope = components["schemas"]["ErrorEnvelope"];
type BookingAction = Row["actions"][number];
// A change carries the new state AND the new actions, so the page can show both at once.
export type BookingChange = { booking_id: string; state: BookingState; actions: BookingAction[] } | "reload";

const FAILED = "Could not change the booking. Try again.";

export function BookingDetailSheet({
  booking,
  timeZone,
  onClose,
  onChanged,
}: {
  booking: Row | null;
  timeZone: string;
  onClose: () => void;
  onChanged: (change: BookingChange) => void;
}) {
  return (
    <Sheet open={booking !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent>
        <SheetHeader>
          <SheetTitle>{booking?.service_name ?? "Booking"}</SheetTitle>
          <SheetDescription>Booking details</SheetDescription>
        </SheetHeader>
        {/* key: another job starts fresh (no old message). The same job keeps its message
            when the page passes in its newer copy after a reload. */}
        {booking && <Details key={booking.booking_id} booking={booking} timeZone={timeZone} onChanged={onChanged} />}
      </SheetContent>
    </Sheet>
  );
}

function Details({
  booking,
  timeZone,
  onChanged,
}: {
  booking: Row;
  timeZone: string;
  onChanged: (change: BookingChange) => void;
}) {
  const may = (action: BookingAction) => booking.actions.includes(action);
  const [message, setMessage] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  // A ref, not only state: two quick taps can both run before React shows "busy".
  const saving = useRef(false);

  async function change(action: "cancel" | "complete") {
    if (saving.current) return;
    saving.current = true;
    setBusy(true);
    setMessage("");
    setConfirming(false);
    try {
      const path =
        action === "cancel" ? "/api/v1/bookings/{booking_id}/cancel" : "/api/v1/bookings/{booking_id}/complete";
      const { data, error, response } = await api.POST(path, { params: { path: { booking_id: booking.booking_id } } });
      if (data) {
        onChanged({ booking_id: data.booking_id, state: data.state, actions: data.actions });
        return;
      }
      if (response.status === 409) {
        // Someone changed it first: say why, and get the real state.
        setMessage((error as ErrorEnvelope | undefined)?.error.message ?? FAILED);
        onChanged("reload");
        return;
      }
      setMessage(FAILED);
    } catch {
      setMessage(FAILED); // network down
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }

  const day = formatDate(localDate(booking.starts_at, timeZone));
  return (
    <div className="flex flex-col gap-4 px-4">
      <BookingStatus state={booking.state} progress={booking.progress} />
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
        <dt className="text-muted-foreground">When</dt>
        <dd>
          {day}, {formatClockRange(booking.starts_at, booking.ends_at, timeZone)}
        </dd>
        <dt className="text-muted-foreground">Customer</dt>
        <dd>{booking.customer_name ?? "No name yet"}</dd>
        <dt className="text-muted-foreground">Phone</dt>
        <dd>
          {booking.customer_phone ? (
            <a className="text-brand underline" href={`tel:${booking.customer_phone}`}>
              {booking.customer_phone}
            </a>
          ) : (
            "No phone yet"
          )}
        </dd>
        <dt className="text-muted-foreground">Technician</dt>
        <dd className="break-all">{booking.technician_email ?? "Not assigned"}</dd>
        <dt className="text-muted-foreground">Price</dt>
        <dd>{formatRupees(booking.price_paise)}</dd>
      </dl>

      {message && (
        <p role="alert" className="text-sm text-destructive">
          {message}
        </p>
      )}

      {/* Only Cancel and Complete live here. A request's confirm, change and decline are acted on
          from its chat (Story 6.8), so a requested job shows no empty button row. */}
      {(may("cancel") || may("complete")) && (
        <div data-testid="booking-actions" className="flex flex-wrap gap-2">
          {/* aria-disabled, not disabled: a disabled button loses keyboard focus. change() ignores taps. */}
          {may("complete") && (
            <Button className="min-h-11" aria-disabled={busy || undefined} onClick={() => void change("complete")}>
              Mark completed
            </Button>
          )}
          {may("cancel") && (
            <Button
              variant="destructive"
              className="min-h-11"
              aria-disabled={busy || undefined}
              onClick={() => setConfirming(true)}
            >
              Cancel booking
            </Button>
          )}
        </div>
      )}

      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Cancel this booking?</AlertDialogTitle>
            <AlertDialogDescription>
              The time becomes free for other jobs. This cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="min-h-11">Keep booking</AlertDialogCancel>
            <Button variant="destructive" className="min-h-11" onClick={() => void change("cancel")}>
              Yes, cancel it
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
