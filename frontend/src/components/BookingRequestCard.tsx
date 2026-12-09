"use client";
// BookingRequestCard (Story 6.8, FR-25, UX-DR10/21): a Customer's Booking Request, shown in its
// chat. The team Confirms it, Changes its time (then confirms), or Declines it with a reason.
// - It loads when the chat opens, and again when the poll snapshot's Booking state changes (a
//   request arrives, someone else acts, it expires). No open request: it shows nothing.
// - The buttons show only when the SERVER lists them in `actions`, and only before the request
//   expires (an open card does not learn about expiry from the poll, so it checks the clock).
// - The backend owns every rule (UX-DR33). A 409 (someone acted first, or the time or Technician
//   is taken) shows the server's message and loads the card again. The message stays when the
//   card goes, so the User still reads why their tap did nothing.
// - The Customer learns the decision from a system Message in the chat (the backend writes it).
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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { formatRupees } from "@/lib/money";
import {
  expiresIn,
  formatClockRange,
  formatDate,
  formatSlot,
  localDate,
} from "@/lib/time";
import { useLoad } from "@/lib/useLoad";
import { AMBER } from "./BookingStatus";
import { SELECT } from "./BookingSheet";
import { LoadFailed } from "./LoadFailed";

type Card = components["schemas"]["BookingRequestCard"];
type ErrorEnvelope = components["schemas"]["ErrorEnvelope"];
// What one POST tells the card: done, someone acted first (409), or a message to show here.
type Outcome =
  | { kind: "done" }
  | { kind: "conflict"; message: string }
  | { kind: "refused"; message: string };

const FAILED = "Could not save. Try again.";
// The ready reasons (UX-DR21). The Customer reads the reason word for word.
const REASONS = [
  "No technician free at this time",
  "Outside our service area",
  "We don't do this job",
];

export function BookingRequestCard({
  conversationId,
  bookingState,
}: {
  conversationId: string;
  bookingState: string | null | undefined;
}) {
  const [message, setMessage] = useState("");
  // Always asked: the snapshot names only the chat's NEWEST Booking, and a request can stay open
  // behind a later job booked by hand. bookingState is only the trigger to load again.
  const request = useLoad<Card | null>(
    () =>
      api.GET("/api/v1/inbox/conversations/{conversation_id}/booking-request", {
        params: { path: { conversation_id: conversationId } },
      }),
    [conversationId, bookingState],
  );

  // After every POST that changed (or tried to change) the request: say why, and load again.
  function settled(why: string) {
    setMessage(why);
    request.reload();
  }

  return (
    <>
      {request.status === "ready" && request.data && (
        // key: another request starts fresh (no old picks or open dialogs).
        <RequestDetails
          key={request.data.booking_id}
          card={request.data}
          onSettled={settled}
        />
      )}
      {request.status === "failed" && <LoadFailed onRetry={request.reload} />}
      {message && (
        <p role="alert" className="text-sm text-destructive">
          {message}
        </p>
      )}
    </>
  );
}

function RequestDetails({
  card,
  onSettled,
}: {
  card: Card;
  onSettled: (why: string) => void;
}) {
  const [technicianId, setTechnicianId] = useState("");
  const [declining, setDeclining] = useState(false);
  const [changing, setChanging] = useState(false);
  const [busy, setBusy] = useState(false);
  // A ref, not only state: two quick taps can both run before React shows "busy".
  const saving = useRef(false);

  // Worked out on each render: the 5 s poll re-renders often enough for an hour-level count.
  const expiry = expiresIn(card.expires_at, new Date());
  const may = (action: Card["actions"][number]) =>
    expiry !== "Expired" && card.actions.includes(action);
  // With one Technician the server assigns them: no picker, no question (UX-DR29).
  const pickTechnician = card.technicians.length > 1;
  const path = { params: { path: { booking_id: card.booking_id } } };

  // One POST, with the double-tap guard. A 200 or a 409 tells the page; anything else is a
  // message for the place the User acted from (the card, the dialog, or the sheet).
  async function send(
    post: () => Promise<{
      data?: unknown;
      error?: unknown;
      response: Response;
    }>,
  ): Promise<Outcome | null> {
    if (saving.current) return null;
    saving.current = true;
    setBusy(true);
    try {
      const { data, error, response } = await post();
      const envelope = error as ErrorEnvelope | undefined;
      if (data) return { kind: "done" };
      // A 422 names the field: its message is the clearest one.
      const message =
        envelope?.error.fields?.[0]?.message ??
        envelope?.error.message ??
        FAILED;
      return response.status === 409
        ? { kind: "conflict", message }
        : { kind: "refused", message };
    } catch {
      return { kind: "refused", message: FAILED }; // network down
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }

  // Done or 409: close any dialog and let the page say why and load again.
  function finish(outcome: Outcome) {
    setDeclining(false);
    setChanging(false);
    onSettled(outcome.kind === "done" ? "" : outcome.message);
  }

  async function confirm() {
    const outcome = await send(() =>
      api.POST("/api/v1/inbox/booking-requests/{booking_id}/confirm", {
        ...path,
        body: {
          technician_membership_id:
            pickTechnician && technicianId ? technicianId : null,
        },
      }),
    );
    if (outcome) onSettled(outcome.kind === "done" ? "" : outcome.message); // the card shows any message
  }

  const day = formatDate(localDate(card.starts_at, card.timezone));
  return (
    <section
      aria-labelledby="booking-request-heading"
      className="flex flex-col gap-3 rounded-lg border bg-card p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="booking-request-heading" className="font-semibold">
          Booking Request
        </h3>
        <span
          className={`rounded-full px-2 py-0.5 text-xs font-medium ${AMBER}`}
        >
          {expiry}
        </span>
      </div>

      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
        <dt className="text-muted-foreground">Customer</dt>
        <dd>{card.customer_name ?? card.customer_phone ?? "New visitor"}</dd>
        {card.customer_phone && (
          <>
            <dt className="text-muted-foreground">Phone</dt>
            <dd>
              <a
                className="text-brand underline"
                href={`tel:${card.customer_phone}`}
              >
                {card.customer_phone}
              </a>
            </dd>
          </>
        )}
        <dt className="text-muted-foreground">Service</dt>
        <dd>{card.service_name}</dd>
        <dt className="text-muted-foreground">Price shown</dt>
        <dd>{formatRupees(card.price_paise)}</dd>
        <dt className="text-muted-foreground">Slot</dt>
        <dd>
          {day}, {formatClockRange(card.starts_at, card.ends_at, card.timezone)}
        </dd>
        <dt className="text-muted-foreground">Address</dt>
        <dd className="break-words">{card.address ?? "No address yet"}</dd>
        {card.problem && (
          <>
            <dt className="text-muted-foreground">Problem</dt>
            <dd className="break-words">{card.problem}</dd>
          </>
        )}
      </dl>

      {may("confirm") && pickTechnician && (
        <div className="flex flex-col gap-1">
          <Label htmlFor="confirm-technician">Technician</Label>
          <TechnicianSelect
            id="confirm-technician"
            card={card}
            value={technicianId}
            onChange={setTechnicianId}
          />
        </div>
      )}

      {(may("confirm") || may("change") || may("decline")) && (
        <div className="flex flex-wrap gap-2">
          {/* aria-disabled, not disabled: a disabled button loses keyboard focus. send() ignores taps. */}
          {may("confirm") && (
            <Button
              className="min-h-11"
              aria-disabled={busy || undefined}
              onClick={() => void confirm()}
            >
              Confirm
            </Button>
          )}
          {may("change") && (
            <Button
              variant="outline"
              className="min-h-11"
              aria-disabled={busy || undefined}
              onClick={() => setChanging(true)}
            >
              Change
            </Button>
          )}
          {may("decline") && (
            <Button
              variant="outline"
              className="min-h-11"
              aria-disabled={busy || undefined}
              onClick={() => setDeclining(true)}
            >
              Decline
            </Button>
          )}
        </div>
      )}

      <Sheet open={changing} onOpenChange={setChanging}>
        <SheetContent>
          <SheetHeader>
            <SheetTitle>Change the time</SheetTitle>
            <SheetDescription>
              Pick a new time. The booking is then confirmed.
            </SheetDescription>
          </SheetHeader>
          {/* Only rendered while open, so the free times load when it opens. */}
          {changing && (
            <ChangeForm
              card={card}
              busy={busy}
              onSubmit={(body) =>
                send(() =>
                  api.POST(
                    "/api/v1/inbox/booking-requests/{booking_id}/change",
                    { ...path, body },
                  ),
                )
              }
              onFinish={finish}
            />
          )}
        </SheetContent>
      </Sheet>

      <DeclineDialog
        open={declining}
        onOpenChange={setDeclining}
        busy={busy}
        onSubmit={(reason) =>
          send(() =>
            api.POST("/api/v1/inbox/booking-requests/{booking_id}/decline", {
              ...path,
              body: { reason },
            }),
          )
        }
        onFinish={finish}
      />
    </section>
  );
}

function TechnicianSelect({
  id,
  card,
  value,
  onChange,
}: {
  id: string;
  card: Card;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <select
      id={id}
      className={SELECT}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      <option value="">Pick a technician</option>
      {card.technicians.map((technician) => (
        <option key={technician.membership_id} value={technician.membership_id}>
          {technician.email}
        </option>
      ))}
    </select>
  );
}

// The Change sheet: the Service's free times, and a Technician when there are 2+ (like BookingSheet).
function ChangeForm({
  card,
  busy,
  onSubmit,
  onFinish,
}: {
  card: Card;
  busy: boolean;
  onSubmit: (body: {
    starts_at: string;
    technician_membership_id: string | null;
  }) => Promise<Outcome | null>;
  onFinish: (outcome: Outcome) => void;
}) {
  const [start, setStart] = useState("");
  const [technicianId, setTechnicianId] = useState("");
  const [message, setMessage] = useState("");
  const slots = useLoad(
    () =>
      api.GET("/api/v1/bookings/slots", {
        params: { query: { service_id: card.service_id } },
      }),
    [card.service_id],
  );
  const pickTechnician = card.technicians.length > 1;

  // The Slot list answers 404 for a turned-off Service: Change cannot work, so say why.
  if (slots.status === "not_found") {
    return (
      <p role="alert" className="px-4 text-sm">
        This Service is turned off. Confirm or decline instead.
      </p>
    );
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setMessage("");
    const outcome = await onSubmit({
      starts_at: start,
      technician_membership_id:
        pickTechnician && technicianId ? technicianId : null,
    });
    if (!outcome) return;
    // A 409 (time taken, or the request was decided) closes the sheet: the card says why and
    // loads again. Opening the sheet again loads fresh times.
    if (outcome.kind === "refused") setMessage(outcome.message);
    else onFinish(outcome);
  }

  return (
    <form
      onSubmit={(event) => void submit(event)}
      className="flex flex-col gap-4 px-4"
      noValidate
    >
      <div className="flex flex-col gap-1">
        <Label htmlFor="change-starts-at">New time</Label>
        <select
          id="change-starts-at"
          className={SELECT}
          value={start}
          onChange={(event) => setStart(event.target.value)}
        >
          <option value="">
            {slots.status === "loading" ? "Loading times…" : "Pick a time"}
          </option>
          {slots.status === "ready" &&
            slots.data.slots.map((slot) => (
              <option key={slot.start} value={slot.start}>
                {formatSlot(slot.start, slots.data.timezone)}
              </option>
            ))}
        </select>
      </div>
      {slots.status === "ready" && slots.data.slots.length === 0 && (
        <p className="text-sm text-muted-foreground">
          No free times in the next 7 days.
        </p>
      )}
      {slots.status === "failed" && <LoadFailed onRetry={slots.reload} />}
      {pickTechnician && (
        <div className="flex flex-col gap-1">
          <Label htmlFor="change-technician">Technician</Label>
          <TechnicianSelect
            id="change-technician"
            card={card}
            value={technicianId}
            onChange={setTechnicianId}
          />
        </div>
      )}
      {message && (
        <p role="alert" className="text-sm text-destructive">
          {message}
        </p>
      )}
      <Button
        type="submit"
        className="min-h-11 self-start"
        aria-disabled={busy || undefined}
      >
        Confirm new time
      </Button>
    </form>
  );
}

// The Decline dialog: a ready reason, or the User's own words (UX-DR21).
function DeclineDialog({
  open,
  onOpenChange,
  busy,
  onSubmit,
  onFinish,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  busy: boolean;
  onSubmit: (reason: string) => Promise<Outcome | null>;
  onFinish: (outcome: Outcome) => void;
}) {
  const [preset, setPreset] = useState("");
  const [other, setOther] = useState("");
  const [message, setMessage] = useState("");
  // Typed words win: picking a ready reason clears them, and typing clears the pick.
  const reason = other.trim() || preset;

  async function decline() {
    if (!reason) {
      setMessage("Pick or type a reason.");
      return;
    }
    setMessage("");
    const outcome = await onSubmit(reason);
    if (!outcome) return;
    if (outcome.kind === "refused") setMessage(outcome.message);
    else onFinish(outcome);
  }

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Decline this request?</AlertDialogTitle>
          <AlertDialogDescription>
            The customer sees your reason in the chat.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <fieldset
          className="flex flex-col gap-2"
          aria-describedby={message ? "decline-reason-error" : undefined}
        >
          <legend className="mb-1 text-sm font-medium">Reason</legend>
          {REASONS.map((text) => (
            <label
              key={text}
              className="flex min-h-11 items-center gap-2 text-sm"
            >
              <input
                type="radio"
                name="decline-reason"
                value={text}
                checked={preset === text && !other}
                onChange={() => {
                  setPreset(text);
                  setOther("");
                }}
              />
              {text}
            </label>
          ))}
        </fieldset>
        <div className="flex flex-col gap-1">
          <Label htmlFor="decline-other">Other reason</Label>
          <Input
            id="decline-other"
            value={other}
            maxLength={200}
            onChange={(event) => {
              setOther(event.target.value);
              setPreset("");
            }}
          />
        </div>
        {message && (
          <p
            id="decline-reason-error"
            role="alert"
            className="text-sm text-destructive"
          >
            {message}
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel className="min-h-11">
            Keep request
          </AlertDialogCancel>
          <Button
            variant="destructive"
            className="min-h-11"
            aria-disabled={busy || undefined}
            onClick={() => void decline()}
          >
            Decline request
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
